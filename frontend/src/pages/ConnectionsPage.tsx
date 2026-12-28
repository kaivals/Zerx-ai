import React, { useEffect, useState } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import { connections, Connection, ProviderModel, gmail } from '../utils/api'
import s from './ConnectionsPage.module.css'

type Kind = 'oauth' | 'key'
interface Connector {
  id: string; name: string; company: string; tagline: string; kind: Kind
  free: boolean; color: string; letter: string; keyUrl?: string; keyHelp?: string; note?: string
}

// Only providers ZERX can really talk to. Each "Get key" link is the provider's own key page.
const CONNECTORS: Connector[] = [
  { id: 'openrouter', name: 'OpenRouter', company: 'OpenRouter', kind: 'oauth', free: true, color: '#6467f2', letter: 'OR',
    tagline: 'Hundreds of models from many AI labs. Free models included, about 50 requests a day.' },
  { id: 'gemini', name: 'Gemini', company: 'Google', kind: 'key', free: true, color: '#1a73e8', letter: 'G',
    tagline: "Google's Gemini models. Free tier with daily limits.",
    keyUrl: 'https://aistudio.google.com/apikey', keyHelp: 'Sign in to Google AI Studio, click Create API key, copy it.',
    note: "On Google's free tier, Google may use your prompts to improve its products." },
  { id: 'groq', name: 'Groq', company: 'Groq', kind: 'key', free: true, color: '#f55036', letter: 'GQ',
    tagline: 'Very fast open models (Llama, Qwen and more). Free tier with rate limits.',
    keyUrl: 'https://console.groq.com/keys', keyHelp: 'Sign in to GroqCloud, click Create API Key, copy it.' },
  { id: 'anthropic', name: 'Claude', company: 'Anthropic', kind: 'key', free: false, color: '#d97757', letter: 'C',
    tagline: "Anthropic's Claude models. Paid per use: billed to your Anthropic account.",
    keyUrl: 'https://platform.claude.com/keys/api-keys', keyHelp: 'Sign in to the Claude Console, add credit, click Create Key, copy it.' },
  { id: 'openai', name: 'OpenAI', company: 'OpenAI', kind: 'key', free: false, color: '#10a37f', letter: 'AI',
    tagline: 'GPT models. Paid per use: billed to your OpenAI account.',
    keyUrl: 'https://platform.openai.com/api-keys', keyHelp: 'Sign in to the OpenAI Platform, add credit, click Create new secret key, copy it.' },
]

const CALLBACK = () => `${location.origin}/connect/openrouter`

// A code works once. Effects can run twice (React StrictMode in dev, remounts), so finish each code only once.
const finishing = new Map<string, Promise<unknown>>()

async function connectOpenRouter() {
  const { url } = await connections.startOpenRouter(CALLBACK())
  location.assign(url) // OpenRouter asks the user to approve, then returns to /connect/openrouter
}

function Logo({ c, big }: { c: Connector; big?: boolean }) {
  return <span className={`${s.logo} ${big ? s.logoBig : ''}`} style={{ background: c.color }} aria-hidden="true">{c.letter}</span>
}

const GMAIL_RESULT: Record<string, [boolean, string]> = {
  connected: [true, 'Gmail connected. Ask ZERX things like "summarise my unread emails" or "draft a reply to …".'],
  cancelled: [false, 'Gmail was not connected.'],
  scopes: [false, 'Please allow both Gmail permissions (read and drafts) on Google\'s screen.'],
  expired: [false, 'That Gmail sign-in expired. Please click Connect again.'],
  failed: [false, "Couldn't connect Gmail. Please try again."],
}

/** Gmail: read recent mail and save drafts from chat. ZERX never sends email. */
function GmailCard({ onNotice, onError }: { onNotice: (m: string) => void; onError: (m: string) => void }) {
  const [st, setSt] = useState<{ available: boolean; connected: boolean; email: string | null } | null>(null)
  const [busy, setBusy] = useState(false)
  const load = () => gmail.status().then(setSt).catch(e => onError(e.message))
  useEffect(() => { load() }, []) // eslint-disable-line react-hooks/exhaustive-deps
  if (st && !st.available) return null // Google isn't set up on this server

  async function click() {
    setBusy(true)
    try {
      if (st?.connected) {
        if (!confirm('Disconnect Gmail? ZERX deletes its access and can no longer read your mail.')) return
        await gmail.disconnect(); onNotice('Gmail disconnected.'); await load()
      } else {
        location.assign((await gmail.start()).url) // Google asks the user, then comes back here
      }
    } catch (e: any) { onError(e.message) } finally { setBusy(false) }
  }

  return (
    <article className={`${s.card} ${st?.connected ? s.cardOn : ''}`}>
      <div className={s.cardTop}>
        <img className={s.logo} src="https://www.gstatic.com/images/branding/product/1x/gmail_2020q4_48dp.png" alt="" style={{ background: 'var(--on-brand)', objectFit: 'contain', padding: 4 }} />
        <div className={s.cardName}><strong>Gmail</strong><span className={s.muted}>Google</span></div>
        <span className={`${s.badge} ${s.badgeFree}`}>Free</span>
      </div>
      <p className={s.tagline}>ZERX reads your latest emails to summarise and find things, and saves replies as drafts. It never sends mail.</p>
      <div className={s.cardFoot}>
        {st === null ? <span className={s.muted}>…</span> : st.connected
          ? <span className={s.status}><i className={s.dot} />Connected<span className={s.muted}> · {st.email}</span></span>
          : <span className={s.muted}>Sign in with Google</span>}
        <button className={st?.connected ? s.ghostBtn : s.primaryBtn} disabled={busy || st === null} onClick={click}>
          {st?.connected ? 'Disconnect' : 'Connect'}
        </button>
      </div>
    </article>
  )
}

/** One-line nudge on the empty chat screen, until the user connects something or dismisses it. */
export function ConnectHint() {
  const [show, setShow] = useState(false)
  useEffect(() => {
    if (localStorage.getItem('zerx:connect-dismissed')) return
    connections.list().then(r => setShow(r.enabled && r.connections.length === 0)).catch(() => {})
  }, [])
  if (!show) return null
  return (
    <p className={s.hint}>
      Bring your own AI: <Link to="/connections">connect OpenRouter, Gemini, Groq, Claude or OpenAI</Link>.{' '}
      <button className={s.textBtn} aria-label="Dismiss"
        onClick={() => { localStorage.setItem('zerx:connect-dismissed', '1'); setShow(false) }}>✕</button>
    </p>
  )
}

/** Side sheet: get key → paste → check → pick model → save. Also change model / replace key / disconnect. */
function KeySheet({ c, conn, onClose, onSaved }: {
  c: Connector; conn?: Connection; onClose: () => void; onSaved: (msg: string) => void
}) {
  const [key, setKey] = useState('')
  const [reveal, setReveal] = useState(false)
  const [models, setModels] = useState<ProviderModel[] | null>(null)
  const [model, setModel] = useState(conn?.model_id ?? '')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    const esc = (e: KeyboardEvent) => e.key === 'Escape' && onClose()
    addEventListener('keydown', esc)
    if (conn) check(true) // already connected: load this key's models for "change model"
    return () => removeEventListener('keydown', esc)
  }, []) // eslint-disable-line react-hooks/exhaustive-deps

  async function check(stored = false) {
    setBusy(true); setError('')
    try {
      const r = await connections.models(c.id, stored ? undefined : key.trim())
      setModels(r.models)
      if (!r.models.some(m => m.id === model)) setModel(r.models[0]?.id ?? '')
      if (!r.models.length) setError('This key works, but it has no chat models available.')
    } catch (e: any) { setError(e.message || 'Check failed') } finally { setBusy(false) }
  }

  async function save() {
    setBusy(true); setError('')
    try {
      await connections.save(c.id, model, key.trim() || undefined)
      onSaved(`${c.name} connected. Your chats now use ${model} first.`)
    } catch (e: any) { setError(e.message || 'Save failed'); setBusy(false) }
  }

  async function disconnect() {
    if (!confirm(`Disconnect ${c.name}? ZERX deletes its copy of your key.`)) return
    setBusy(true)
    try { await connections.disconnect(c.id); onSaved(`${c.name} disconnected. You can also delete the key on ${c.company}'s site.`) }
    catch (e: any) { setError(e.message); setBusy(false) }
  }

  return (
    <div className={s.scrim} onClick={onClose}>
      <aside className={s.sheet} role="dialog" aria-modal="true" aria-label={`Connect ${c.name}`} onClick={e => e.stopPropagation()}>
        <header className={s.sheetHead}>
          <Logo c={c} big />
          <div>
            <h2 className={s.sheetTitle}>{c.name}</h2>
            <span className={s.muted}>{c.company} · {c.free ? 'Free tier' : 'Paid per use'}</span>
          </div>
          <button className={s.close} onClick={onClose} aria-label="Close">✕</button>
        </header>

        {!c.free && <p className={s.warn}>Every message you send through {c.name} is billed to <strong>your</strong> {c.company} account. ZERX never adds charges.</p>}
        {c.note && <p className={s.note}>{c.note}</p>}

        <ol className={s.steps}>
          <li>
            <span className={s.stepTitle}>Get your key</span>
            <span className={s.muted}>{c.keyHelp}</span>
            <a className={s.ghostBtn} href={c.keyUrl} target="_blank" rel="noreferrer noopener">Open {c.company} keys ↗</a>
          </li>
          <li>
            <span className={s.stepTitle}>{conn ? 'Replace key (optional)' : 'Paste it here'}</span>
            <div className={s.keyRow}>
              <input className={s.input} type={reveal ? 'text' : 'password'} value={key} autoComplete="off" spellCheck={false}
                placeholder={conn ? `Current key ${conn.key_hint}` : 'Paste your API key'} onChange={e => { setKey(e.target.value); setModels(conn ? models : null) }} />
              <button className={s.iconBtn} onClick={() => setReveal(r => !r)} aria-label={reveal ? 'Hide key' : 'Show key'}>{reveal ? 'Hide' : 'Show'}</button>
            </div>
            {key.trim() && <button className={s.ghostBtn} disabled={busy} onClick={() => check()}>{busy ? 'Checking…' : 'Check key'}</button>}
          </li>
          <li>
            <span className={s.stepTitle}>Choose the model</span>
            {models === null ? <span className={s.muted}>Check your key to see the models it can use.</span> : (
              <select className={s.input} value={model} onChange={e => setModel(e.target.value)}>
                {models.map(m => <option key={m.id} value={m.id}>{m.name === m.id ? m.id : `${m.name} (${m.id})`}</option>)}
              </select>
            )}
          </li>
        </ol>

        {error && <p className={s.error}>{error}</p>}

        <footer className={s.sheetFoot}>
          {conn && <button className={s.dangerBtn} disabled={busy} onClick={disconnect}>Disconnect</button>}
          <button className={s.primaryBtn} disabled={busy || !model || models === null} onClick={save}>
            {busy ? 'Saving…' : conn ? 'Save changes' : `Connect ${c.name}`}
          </button>
        </footer>
        <p className={s.fine}>Your key is checked with {c.company}, stored encrypted, used only for your chats, and never shown again in full.</p>
      </aside>
    </div>
  )
}

export default function ConnectionsPage() {
  const [params] = useSearchParams()
  const navigate = useNavigate()
  const [list, setList] = useState<Connection[] | null>(null)
  const [enabled, setEnabled] = useState(true)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [open, setOpen] = useState<Connector | null>(null)
  const [busy, setBusy] = useState(false)

  const load = () => connections.list()
    .then(r => { setEnabled(r.enabled); setList(r.connections) })
    .catch(e => setError(e.message))

  useEffect(() => {
    const g = GMAIL_RESULT[params.get('gmail') ?? '']
    if (g) { (g[0] ? setNotice : setError)(g[1]); navigate('/connections', { replace: true }) }
    const code = params.get('code'), state = params.get('state')
    if (!code || !state) { load(); return }
    // Back from OpenRouter: finish the connection, then drop code/state from the address bar.
    if (!finishing.has(code)) finishing.set(code, connections.finishOpenRouter(code, state))
    finishing.get(code)!
      .then(() => setNotice('OpenRouter connected. Your chats now use your own free quota first.'))
      .catch(e => setError(e.message))
      .finally(() => { navigate('/connections', { replace: true }); load() })
  }, []) // eslint-disable-line react-hooks/exhaustive-deps

  const byId = new Map((list ?? []).map(c => [c.provider, c]))
  const order = (list ?? []).map(c => c.provider) // newest first: the order ZERX tries them

  async function oauth(c: Connector) {
    setError(''); setNotice('')
    if (byId.has(c.id)) {
      if (!confirm('Disconnect OpenRouter? ZERX deletes its copy of your key.')) return
      setBusy(true)
      try { await connections.disconnect(c.id); setNotice('OpenRouter disconnected. To delete the key itself, remove "ZERX" at openrouter.ai/settings/keys.'); await load() }
      catch (e: any) { setError(e.message) } finally { setBusy(false) }
      return
    }
    setBusy(true)
    try { await connectOpenRouter() } catch (e: any) { setError(e.message); setBusy(false) }
  }

  return (
    <div className={s.page}>
      <div className={s.container}>
        <Link to="/" className={s.back}>← Back to chat</Link>
        <header className={s.hero}>
          <h1 className={s.title}>Connectors</h1>
          <p className={s.lead}>
            Plug your own AI accounts into ZERX and keep chatting the same way. Your connections answer first, newest
            first. If one fails or runs out, ZERX tries the next, then its free shared models.
          </p>
          <div className={s.trust}>
            <span>Encrypted on the server</span><span>Never shown in full</span><span>Used only for your chats</span><span>Disconnect any time</span>
          </div>
        </header>

        {error && <p className={s.error}>{error}</p>}
        {notice && <p className={s.success} role="status">{notice}</p>}
        {!enabled && <p className={s.error}>Connectors are turned off on this server.</p>}

        <h2 className={s.section}>Apps</h2>
        <div className={s.grid}>
          <GmailCard onNotice={m => { setNotice(m); setError('') }} onError={setError} />
        </div>

        <h2 className={s.section}>AI models</h2>
        <div className={s.grid}>
          {CONNECTORS.map(c => {
            const conn = byId.get(c.id)
            const rank = order.indexOf(c.id)
            return (
              <article key={c.id} className={`${s.card} ${conn ? s.cardOn : ''}`}>
                <div className={s.cardTop}>
                  <Logo c={c} />
                  <div className={s.cardName}>
                    <strong>{c.name}</strong>
                    <span className={s.muted}>{c.company}</span>
                  </div>
                  <span className={`${s.badge} ${c.free ? s.badgeFree : s.badgePaid}`}>{c.free ? 'Free tier' : 'Paid'}</span>
                </div>
                <p className={s.tagline}>{c.tagline}</p>
                <div className={s.cardFoot}>
                  {list === null ? <span className={s.muted}>…</span> : conn ? (
                    <span className={s.status}>
                      <i className={s.dot} />{rank === 0 ? 'Answers first' : `Backup #${rank + 1}`}
                      <span className={s.muted}> · {conn.model_id ?? 'free models, automatic'} · {conn.key_hint}</span>
                    </span>
                  ) : <span className={s.muted}>{c.kind === 'oauth' ? 'One click, no key to copy' : 'Paste a key'}</span>}
                  <button className={conn ? s.ghostBtn : s.primaryBtn} disabled={!enabled || busy}
                    onClick={() => (c.kind === 'oauth' ? oauth(c) : setOpen(c))}>
                    {conn ? (c.kind === 'oauth' ? 'Disconnect' : 'Manage') : 'Connect'}
                  </button>
                </div>
              </article>
            )
          })}
        </div>

        <p className={s.fine}>
          Paid providers bill your own account for every message; ZERX shows you this before you connect and never adds
          charges. Free tiers have daily limits set by each provider.
        </p>
      </div>

      {open && (
        <KeySheet c={open} conn={byId.get(open.id)} onClose={() => setOpen(null)}
          onSaved={msg => { setOpen(null); setNotice(msg); setError(''); load() }} />
      )}
    </div>
  )
}
