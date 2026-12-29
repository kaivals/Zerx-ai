/**
 * API client — all fetch calls to the ZERX backend.
 * Access tokens are stored in memory only (not localStorage).
 */

const BASE = '/api'

// ─── Server reachability ─────────────────────────────────────────────────────
// The UI shows a banner while the server can't be reached (offline, sleeping on
// free hosting, or down). The Pages proxy marks its own failures with
// x-zerx-proxy: unreachable; 52x are Cloudflare's origin errors.

export const SERVER_EVENT = 'zerx:server'

function reportServer(reachable: boolean) {
  window.dispatchEvent(new CustomEvent(SERVER_EVENT, { detail: reachable }))
}

async function apiFetch(url: string, init: RequestInit): Promise<Response> {
  let res: Response
  try {
    res = await fetch(url, init)
  } catch {
    reportServer(false)
    throw new ServerUnreachableError(0, "Can't reach the ZERX server. Check your connection and try again.")
  }
  const unreachable = res.headers.get('x-zerx-proxy') === 'unreachable' || (res.status >= 520 && res.status <= 524)
  reportServer(!unreachable)
  if (unreachable) throw new ServerUnreachableError(res.status, 'The ZERX server is starting up or unavailable. Please try again shortly.')
  return res
}

// In-memory token storage
let accessToken: string | null = null

export function setAccessToken(token: string | null) {
  accessToken = token
}

export function getAccessToken(): string | null {
  return accessToken
}

async function request<T>(
  method: string,
  path: string,
  body?: unknown,
  options?: RequestInit
): Promise<T> {
  const headers: Record<string, string> = {
    'Content-Type': 'application/json',
  }
  if (accessToken) {
    headers['Authorization'] = `Bearer ${accessToken}`
  }

  const res = await apiFetch(`${BASE}${path}`, {
    method,
    headers,
    credentials: 'include', // needed for refresh token cookie
    body: body ? JSON.stringify(body) : undefined,
    ...options,
  })

  if (res.status === 401 && path !== '/auth/login' && path !== '/auth/refresh') {
    // Try to refresh
    const refreshed = await tryRefresh()
    if (refreshed) {
      // Retry original request with new token
      headers['Authorization'] = `Bearer ${accessToken}`
      const retry = await apiFetch(`${BASE}${path}`, {
        method,
        headers,
        credentials: 'include',
        body: body ? JSON.stringify(body) : undefined,
      })
      if (!retry.ok) {
        const err = await retry.json().catch(() => ({ detail: retry.statusText }))
        throw new ApiError(retry.status, errorText(err.detail))
      }
      return retry.json()
    } else {
      setAccessToken(null)
      throw new ApiError(401, 'Session expired. Please log in again.')
    }
  }

  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }))
    throw new ApiError(res.status, errorText(err.detail))
  }

  if (res.status === 204) return undefined as T
  return res.json()
}

async function tryRefresh(): Promise<boolean> {
  try {
    const res = await apiFetch(`${BASE}/auth/refresh`, {
      method: 'POST',
      credentials: 'include',
    })
    if (res.ok) {
      const data = await res.json()
      setAccessToken(data.access_token)
      return true
    }
  } catch {}
  return false
}

// FastAPI sends a string for HTTPException and an array of {msg} for validation errors.
function errorText(detail: unknown): string {
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail)) return detail.map((d: any) => String(d?.msg ?? d).replace(/^Value error, /, '')).join('; ')
  return 'Request failed'
}

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message)
    this.name = 'ApiError'
  }
}

/** Offline, or the server is asleep/deploying (not an application error). */
export class ServerUnreachableError extends ApiError {}

// ─── Auth ────────────────────────────────────────────────────────────────────

export interface AuthResponse {
  access_token: string
  token_type: string
}

export interface UserProfile {
  id: number
  email: string
  display_name: string | null
  role: string
  created_at: string
}

export const auth = {
  register: (email: string, password: string, display_name?: string) =>
    request<AuthResponse>('POST', '/auth/register', { email, password, display_name }),

  login: (email: string, password: string) =>
    request<AuthResponse>('POST', '/auth/login', { email, password }),

  refresh: () =>
    request<AuthResponse>('POST', '/auth/refresh'),

  logout: () =>
    request<void>('POST', '/auth/logout'),

  me: () =>
    request<UserProfile>('GET', '/auth/me'),
}

// ─── Chat ────────────────────────────────────────────────────────────────────

export interface MessageOut {
  id: number
  role: string
  content: string
  model_id: string | null
  provider: string | null
}

export interface SendMessageResponse {
  conversation_id: number
  message: MessageOut
}

export interface Conversation {
  id: number
  title: string | null
  updated_at: string
}

export interface ConversationDetail {
  id: number
  title: string | null
  agent_id?: number | null
  messages: Array<{ id: number; role: string; content: string; model_id: string | null }>
}

export const chat = {
  send: (message: string, conversation_id?: number) =>
    request<SendMessageResponse>('POST', '/chat/send', { message, conversation_id }),

  listConversations: () =>
    request<Conversation[]>('GET', '/chat/conversations'),

  getConversation: (id: number) =>
    request<ConversationDetail>('GET', `/chat/conversations/${id}`),

  deleteConversation: (id: number) =>
    request<void>('DELETE', `/chat/conversations/${id}`),
}

// ─── Streaming ───────────────────────────────────────────────────────────────

export interface StreamEvent {
  type: 'meta' | 'delta' | 'done' | 'error' | 'memory' | 'task' | 'step'
  content?: string
  id?: number; label?: string; done?: boolean  // 'step': the agent using a tool (detail = its input)
  saved?: string[]
  created?: Task[]
  conversation_id?: number
  detail?: string
}

export async function streamMessage(
  message: string,
  conversation_id: number | undefined,
  attachment_ids: number[],
  onChunk: (event: StreamEvent) => void,
  onDone: () => void,
  onError: (msg: string) => void,
  search: 'web' | 'owl' | null = null,  // the Web (Tavily) or Owl button
  agent_id: number | null = null,  // for a new chat: which agent runs it
): Promise<void> {
  const headers: Record<string, string> = {
    'Content-Type': 'application/json',
  }
  if (accessToken) {
    headers['Authorization'] = `Bearer ${accessToken}`
  }

  const send = () => apiFetch(`${BASE}/chat/stream`, {
    method: 'POST',
    headers,
    credentials: 'include',
    body: JSON.stringify({ message, conversation_id, attachment_ids, timezone: TZ, web_search: search === 'web', owl_search: search === 'owl', agent_id }),
  })
  let res: Response
  try {
    res = await send()
    if (res.status === 401 && await tryRefresh()) {  // access token expired while the app was idle
      headers['Authorization'] = `Bearer ${accessToken}`
      res = await send()
    }
  } catch (e: any) {
    onError(e.message || 'Network error')
    return
  }

  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }))
    onError(err.detail || 'Stream request failed')
    return
  }

  const reader = res.body?.getReader()
  if (!reader) {
    onError('No stream body')
    return
  }

  const decoder = new TextDecoder()
  let buffer = ''

  let finished = false
  while (true) {
    let chunk: ReadableStreamReadResult<Uint8Array>
    try {
      chunk = await reader.read()
    } catch {
      break  // connection dropped mid-stream (e.g. phone switched networks)
    }
    const { done, value } = chunk
    if (done) break

    buffer += decoder.decode(value, { stream: true })
    const lines = buffer.split('\n')
    buffer = lines.pop() ?? ''

    for (const line of lines) {
      if (!line.startsWith('data: ')) continue
      const payload = line.slice(6).trim()
      if (!payload) continue
      try {
        const event: StreamEvent = JSON.parse(payload)
        if (event.type === 'done') {
          finished = true
          onDone()
        } else if (event.type === 'error') {
          finished = true
          onError(event.detail || 'Unknown error')
        } else {
          onChunk(event)
        }
      } catch {}
    }
  }
  if (!finished) onError('Connection lost before the response finished. Please try again.')
}

// ─── Usage ───────────────────────────────────────────────────────────────────

export interface MyUsage {
  requests_today: number; requests_today_limit: number | null
  requests_this_month: number; requests_month_limit: number
  daily_reset_at: string; monthly_reset_at: string
  own_today: { used: number; limit: number; remaining: number } | null
  web_search?: boolean  // Tavily is on: show the Web button
  owl_search?: boolean  // Owl is on: show the Owl button
}

export const usage = {
  me: () => request<MyUsage>('GET', '/usage/me'),
}

// ─── Files ───────────────────────────────────────────────────────────────────

export interface Attachment {
  id: number
  filename: string
  content_type: string
  size_bytes: number
  conversation_id: number | null
  created_at: string
}

export const MAX_UPLOAD_BYTES = 50 * 1024 * 1024

function xhrUpload(
  file: File,
  conversation_id: number | undefined,
  onProgress: (fraction: number) => void,
): Promise<{ status: number; body: any }> {
  return new Promise((resolve, reject) => {
    const form = new FormData()
    form.append('file', file)
    if (conversation_id) form.append('conversation_id', String(conversation_id))
    const xhr = new XMLHttpRequest()
    xhr.open('POST', `${BASE}/files/upload`)
    xhr.withCredentials = true
    if (accessToken) xhr.setRequestHeader('Authorization', `Bearer ${accessToken}`)
    xhr.upload.onprogress = e => e.lengthComputable && onProgress(e.loaded / e.total)
    xhr.onload = () => {
      let body: any = {}
      try { body = JSON.parse(xhr.responseText) } catch {}
      resolve({ status: xhr.status, body })
    }
    xhr.onerror = () => { reportServer(false); reject(new ApiError(0, 'Network error during upload')) }
    xhr.send(form)
  })
}

export const files = {
  // XHR rather than fetch: fetch has no upload progress events.
  async upload(file: File, conversation_id: number | undefined, onProgress: (f: number) => void): Promise<Attachment> {
    let res = await xhrUpload(file, conversation_id, onProgress)
    if (res.status === 401 && await tryRefresh()) {
      res = await xhrUpload(file, conversation_id, onProgress)
    }
    if (res.status < 200 || res.status >= 300) {
      throw new ApiError(res.status, res.body.detail ? errorText(res.body.detail) : 'Upload failed')
    }
    return res.body.attachment
  },

  list: (conversation_id?: number) =>
    request<{ files: Attachment[] }>('GET', `/files/list${conversation_id ? `?conversation_id=${conversation_id}` : ''}`),

  url: (id: number) => request<{ url: string }>('GET', `/files/${id}/url`),

  remove: (id: number) => request<void>('DELETE', `/files/${id}`),
}

// ─── API tokens ──────────────────────────────────────────────────────────────

export interface ApiToken {
  id: number
  name: string
  token_prefix: string
  scopes: string[]
  rate_limit_per_minute: number
  expires_at: string | null
  last_used_at: string | null
  created_at: string
}

export interface ApiTokenCreated {
  token: ApiToken
  api_token: string
}

export const TOKEN_SCOPES = ['chat', 'files', 'usage', 'search'] as const

export const tokens = {
  list: () => request<ApiToken[]>('GET', '/tokens'),
  create: (name: string, scopes: string[], expires_in_days: number) =>
    request<ApiTokenCreated>('POST', '/tokens', { name, scopes, expires_in_days }),
  regenerate: (id: number) => request<ApiTokenCreated>('POST', `/tokens/${id}/regenerate`),
  revoke: (id: number) => request<void>('DELETE', `/tokens/${id}`),
}

// ─── Own provider connections ─────────────────────────────────────────────────

export interface Connection { provider: string; key_hint: string; model_id: string | null; connected_at: string | null }
export interface ProviderModel { id: string; name: string; context: number | null }

export const connections = {
  list: () => request<{ enabled: boolean; connections: Connection[] }>('GET', '/connections'),
  startOpenRouter: (callback_url: string) =>
    request<{ url: string }>('POST', '/connections/openrouter/start', { callback_url }),
  finishOpenRouter: (code: string, state: string) =>
    request<Connection>('POST', '/connections/openrouter/finish', { code, state }),
  disconnect: (provider: string) => request<void>('DELETE', `/connections/${provider}`),
  models: (provider: string, key?: string) =>
    request<{ models: ProviderModel[] }>('POST', `/connections/${provider}/models`, { key: key || null }),
  save: (provider: string, model: string, key?: string) =>
    request<Connection>('PUT', `/connections/${provider}`, { model, key: key || null }),
}

export const gmail = {
  status: () => request<{ available: boolean; connected: boolean; email: string | null }>('GET', '/gmail'),
  start: () => request<{ url: string }>('POST', '/gmail/start'),
  disconnect: () => request<void>('DELETE', '/gmail'),
}

// ─── Agents and skills ───────────────────────────────────────────────────────
export interface AgentDef {
  id: number; name: string; icon: string; description: string; instructions: string; skills: string[]
  builtin: boolean; shared: boolean; can_edit: boolean
}
export interface SkillDef {
  id: number; slug: string; name: string; description: string; keywords: string; instructions: string
  tools: string[]; builtin: boolean; shared: boolean; can_edit: boolean
}
export type AgentIn = Pick<AgentDef, 'name' | 'icon' | 'description' | 'instructions' | 'skills'> & { shared?: boolean }
export type SkillIn = Pick<SkillDef, 'name' | 'description' | 'keywords' | 'instructions' | 'tools'> & { shared?: boolean }

export const agentsApi = {
  list: () => request<{ agents: AgentDef[]; skills: SkillDef[]; tools: Record<string, string> }>('GET', '/agents'),
  create: (a: AgentIn) => request<AgentDef>('POST', '/agents', a),
  update: (id: number, a: AgentIn) => request<AgentDef>('PUT', `/agents/${id}`, a),
  remove: (id: number) => request<void>('DELETE', `/agents/${id}`),
  generate: (description: string) => request<AgentIn>('POST', '/agents/generate', { description }),
  createSkill: (s: SkillIn) => request<SkillDef>('POST', '/skills', s),
  updateSkill: (id: number, s: SkillIn) => request<SkillDef>('PUT', `/skills/${id}`, s),
  removeSkill: (id: number) => request<void>('DELETE', `/skills/${id}`),
}

// ─── Scheduled tasks ─────────────────────────────────────────────────────────

export const TZ = Intl.DateTimeFormat().resolvedOptions().timeZone

export interface Task {
  id: number; title: string; prompt: string; interval_minutes: number | null; timezone: string
  next_run_at: string | null; enabled: boolean; conversation_id: number | null
  last_run_at: string | null; last_status: string | null
}

export const tasks = {
  list: () => request<Task[]>('GET', '/tasks'),
  add: (t: { title: string; prompt: string; first_run: string; repeat: string }) =>
    request<Task>('POST', '/tasks', { ...t, timezone: TZ }),
  setEnabled: (id: number, enabled: boolean) => request<Task>('PATCH', `/tasks/${id}`, { enabled }),
  runNow: (id: number) => request<Task>('POST', `/tasks/${id}/run`),
  remove: (id: number) => request<void>('DELETE', `/tasks/${id}`),
}

/** "in 33 min", "Today at 9:20", "Tomorrow at 9:20", "Mon 30 Dec at 9:20". */
export function when(iso: string): string {
  const d = new Date(iso), now = new Date()
  const mins = Math.round((d.getTime() - now.getTime()) / 60000)
  if (mins < 1) return 'any moment'
  if (mins < 60) return `in ${mins} min`
  const time = d.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })
  const day = new Date(now); day.setHours(0, 0, 0, 0)
  const diff = Math.floor((d.getTime() - day.getTime()) / 86400000)
  if (diff === 0) return `Today at ${time}`
  if (diff === 1) return `Tomorrow at ${time}`
  return `${d.toLocaleDateString([], { weekday: 'short', day: 'numeric', month: 'short' })} at ${time}`
}

export function repeatLabel(m: number | null): string {
  if (!m) return 'Once'
  if (m === 1440) return 'Daily'
  if (m === 10080) return 'Weekly'
  if (m % 1440 === 0) return `Every ${m / 1440} days`
  if (m === 60) return 'Every hour'
  return m % 60 === 0 ? `Every ${m / 60} hours` : `Every ${m} min`
}

// ─── Memory ──────────────────────────────────────────────────────────────────

export interface Memory { id: number; content: string; created_at: string | null }

export const memory = {
  list: () => request<Memory[]>('GET', '/memory'),
  add: (content: string) => request<Memory>('POST', '/memory', { content }),
  remove: (id: number) => request<void>('DELETE', `/memory/${id}`),
  forgetAll: () => request<void>('DELETE', '/memory'),
}

// ─── Admin ───────────────────────────────────────────────────────────────────

export interface AdminStat {
  requests: number; input_tokens: number; output_tokens: number
  errors: number; avg_latency_ms: number; fallbacks: number
}
export interface AdminDashboard {
  generated_at: string
  ai_available: boolean
  providers: Record<string, {
    configured: boolean; connected: boolean; key_hint: string | null; docs: string; warning?: string
    healthy?: boolean; requests_today?: number; daily_budget?: number | null; budget_left?: number | null
    last_error?: string | null; models_routable: number; models_awaiting_review: number
  }>
  models: {
    id: string; provider: string; display_name: string; status: string; free_status: string
    available: boolean | null; routable: boolean; requests_today: number; quota_per_day: number | null
    admin_notes: string | null
  }[]
  users: { total: number; active_today: number; active_30d: number }
  usage_today: {
    requests: number; tokens: number
    by_provider: (AdminStat & { provider: string })[]
    by_model: (AdminStat & { model_id: string })[]
  }
  per_user: {
    user_id: number; email: string; role: string; is_active: boolean
    requests_today: number; requests_month: number; tokens_month: number; last_request: string
  }[]
  recent_errors: { at: string; user_id: number; provider: string; model_id: string; error: string }[]
  limits: Record<string, number>
}

export interface TraceStep { name: string; kind: string; start_ms: number; ms: number; ok: boolean; detail: string }
export interface TraceRow {
  id: number; created_at: string; user: string | null; user_id: number; conversation_id: number | null
  status: 'ok' | 'error'; input: string; model: string | null; provider: string | null; task_type: string | null
  input_tokens: number; output_tokens: number; latency_ms: number; ttft_ms: number | null; neurons: number
  steps: number; tools: string[]
}
export interface TraceDetail extends Omit<TraceRow, 'steps'> {
  output: string; error: string | null; request_id: string | null; steps: TraceStep[]; meta: Record<string, any>
}
export interface TraceSummary {
  turns: number; errors: number; users: number; p50_ms: number | null; p95_ms: number | null; ttft_p50_ms: number | null
  input_tokens: number; output_tokens: number; neurons: number; neuron_budget: number; models: [string, number][]
}

export interface LimitField { key: string; label: string; help: string; value: number; default: number; min: number; max: number }
export interface LimitGroups { groups: { name: string; fields: LimitField[] }[] }

export const admin = {
  limits: () => request<LimitGroups>('GET', '/admin/limits'),
  saveLimits: (values: Record<string, number>) => request<LimitGroups>('PUT', '/admin/limits', { values }),
  traces: (status = '', q = '') =>
    request<{ summary: TraceSummary; traces: TraceRow[] }>('GET', `/admin/traces?${new URLSearchParams({ status, q, limit: '100' })}`),
  trace: (id: number) => request<TraceDetail>('GET', `/admin/traces/${id}`),
  dashboard: () => request<AdminDashboard>('GET', '/admin/dashboard'),
  setRole: (email: string, role: 'admin' | 'user') =>
    request<{ email: string; role: string }>('POST', '/admin/users/role', { email, role }),
  refreshProviders: () => request<unknown>('POST', '/admin/providers/refresh'),
  updateModel: (id: string, changes: Record<string, unknown>) =>
    request<unknown>('PATCH', `/admin/models/${encodeURI(id)}`, changes),
}
