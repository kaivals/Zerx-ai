import { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { admin, AdminDashboard } from '../utils/api'
import { useAuth } from '../hooks/useAuth'
import t from './TokensPage.module.css'
import s from './AdminPage.module.css'

const n = (v: number) => v.toLocaleString()

export default function AdminPage() {
  const { user } = useAuth()
  const [data, setData] = useState<AdminDashboard | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [roleEmail, setRoleEmail] = useState('')
  const [roleNote, setRoleNote] = useState('')

  const load = useCallback(async () => {
    try {
      setData(await admin.dashboard())
      setError('')
    } catch (e: any) {
      setError(e.message || 'Could not load the dashboard')
    }
  }, [])

  useEffect(() => { if (user?.role === 'admin') load() }, [user, load])

  if (user?.role !== 'admin') {
    return <div className={t.page}><div className={t.container}><Link to="/" className={t.back}>← Back to chat</Link><p className={t.lead} style={{ marginTop: '1rem' }}>Admins only.</p></div></div>
  }

  async function act(fn: () => Promise<unknown>) {
    setBusy(true)
    try { await fn(); await load() } catch (e: any) { setError(e.message || 'Action failed') } finally { setBusy(false) }
  }

  function approve(id: string, name: string) {
    // Groq/Gemini publish no prices in their APIs, so a person confirms the free terms once.
    if (!confirm(`Route users to "${name}" as a free model?\n\nOnly do this after checking the provider's current free-tier terms allow it for a multi-user app.`)) return
    act(() => admin.updateModel(id, { status: 'active', free_status: 'RECURRING_FREE_TIER', routing_weight: 0.5 }))
  }

  const d = data
  return (
    <div className={t.page}>
      <div className={s.wide}>
        <Link to="/" className={t.back}>← Back to chat</Link>
        <div className={s.header}>
          <h1 className={t.title}>Admin dashboard</h1>
          <Link className={s.btn} to="/admin/traces" style={{ textDecoration: 'none' }}>Traces</Link>
          <Link className={s.btn} to="/admin/limits" style={{ textDecoration: 'none' }}>Limits</Link>
          <button className={s.btn} disabled={busy} onClick={() => act(admin.refreshProviders)}>
            {busy ? 'Working…' : 'Re-check providers'}
          </button>
          <button className={s.btn} disabled={busy} onClick={load}>Refresh</button>
        </div>
        {error && <p className={t.error}>{error}</p>}
        {!d ? <p className={t.lead}>Loading…</p> : <>
          <div className={`${s.banner} ${d.ai_available ? s.ok : s.bad}`}>
            {d.ai_available
              ? 'AI is available: every signed-in user can chat with no setup.'
              : 'AI is unavailable: no connected provider has a model approved for routing. Users see "AI service isn\'t available yet".'}
          </div>

          <div className={s.cards}>
            <Card label="Users" value={d.users.total} />
            <Card label="Active today" value={d.users.active_today} />
            <Card label="Active (30 days)" value={d.users.active_30d} />
            <Card label="Requests today" value={d.usage_today.requests} />
            <Card label="Tokens today" value={d.usage_today.tokens} />
          </div>

          <h2 className={s.section}>Providers</h2>
          <p className={s.small}>Keys are set as server environment variables and never leave the backend. Only the last 4 characters are shown.</p>
          <div className={s.scroll}>
            <table className={t.table}>
              <thead><tr><th>Provider</th><th>Key</th><th>Status</th><th>Today / daily budget</th><th>Routable models</th><th>Awaiting review</th></tr></thead>
              <tbody>{Object.entries(d.providers).map(([name, p]) => (
                <tr key={name}>
                  <td>{name}{p.warning && <div className={s.small}>{p.warning}</div>}</td>
                  <td>{p.key_hint ?? <span className={s.off}>{name === 'ollama' ? 'no key needed' : 'not set'}</span>}</td>
                  <td>{!p.configured ? <span className={`${s.badge} ${s.off}`}>not configured</span>
                    : p.healthy === false ? <span className={`${s.badge} ${s.warn}`} title={p.last_error ?? ''}>unhealthy</span>
                    : <span className={`${s.badge} ${s.good}`}>connected</span>}</td>
                  <td>{p.connected ? `${n(p.requests_today ?? 0)} / ${p.daily_budget ? n(p.daily_budget) : '—'}` : '—'}</td>
                  <td>{p.models_routable}</td>
                  <td>{p.models_awaiting_review}</td>
                </tr>))}
              </tbody>
            </table>
          </div>

          <h2 className={s.section}>Models (connected providers)</h2>
          <div className={s.scroll}>
            <table className={t.table}>
              <thead><tr><th>Model</th><th>State</th><th>Free status</th><th>Requests today</th><th className={t.actions}></th></tr></thead>
              <tbody>{d.models.length === 0 && <tr><td colSpan={5} className={t.muted}>No provider connected yet.</td></tr>}
                {d.models.map(m => (
                  <tr key={m.id}>
                    <td>{m.display_name}<div className={s.small}>{m.id}</div></td>
                    <td>{m.routable ? <span className={`${s.badge} ${s.good}`}>routing</span>
                      : m.available === false ? <span className={`${s.badge} ${s.off}`}>not offered</span>
                      : <span className={`${s.badge} ${s.warn}`}>{m.status.replace('_', ' ')}</span>}</td>
                    <td>{m.free_status}</td>
                    <td>{m.requests_today}{m.quota_per_day ? ` / ${m.quota_per_day}` : ''}</td>
                    <td className={t.actions}>
                      {m.routable
                        ? <button className={`${t.linkBtn} ${t.danger}`} disabled={busy} onClick={() => act(() => admin.updateModel(m.id, { status: 'disabled' }))}>Disable</button>
                        : m.free_status !== 'PAID_ONLY' && m.available !== false &&
                          <button className={t.linkBtn} disabled={busy} onClick={() => approve(m.id, m.display_name)}>Approve as free</button>}
                    </td>
                  </tr>))}
              </tbody>
            </table>
          </div>

          <h2 className={s.section}>Usage today by provider</h2>
          <div className={s.scroll}>
            <table className={t.table}>
              <thead><tr><th>Provider</th><th>Requests</th><th>Tokens in / out</th><th>Errors</th><th>Fallbacks</th><th>Avg latency</th></tr></thead>
              <tbody>{d.usage_today.by_provider.length === 0 && <tr><td colSpan={6} className={t.muted}>No requests yet today.</td></tr>}
                {d.usage_today.by_provider.map(p => (
                  <tr key={p.provider}><td>{p.provider}</td><td>{n(p.requests)}</td><td>{n(p.input_tokens)} / {n(p.output_tokens)}</td>
                    <td>{p.errors}</td><td>{p.fallbacks}</td><td>{(p.avg_latency_ms / 1000).toFixed(1)} s</td></tr>))}
              </tbody>
            </table>
          </div>

          <h2 className={s.section}>Users this month</h2>
          <div className={s.scroll}>
            <table className={t.table}>
              <thead><tr><th>User</th><th>Today</th><th>This month</th><th>Tokens (month)</th><th>Last request</th></tr></thead>
              <tbody>{d.per_user.length === 0 && <tr><td colSpan={5} className={t.muted}>No usage this month.</td></tr>}
                {d.per_user.map(u => (
                  <tr key={u.user_id}>
                    <td>{u.email}{u.role === 'admin' && <span className={s.small}> · admin</span>}{!u.is_active && <span className={s.small}> · suspended</span>}</td>
                    <td>{u.requests_today} / {d.limits.user_max_requests_per_day || '∞'}</td>
                    <td>{u.requests_month} / {d.limits.user_max_requests_per_month || '∞'}</td>
                    <td>{n(u.tokens_month)}</td>
                    <td>{new Date(u.last_request).toLocaleString()}</td>
                  </tr>))}
              </tbody>
            </table>
          </div>

          <h2 className={s.section}>Admins</h2>
          <form className={s.roleForm} onSubmit={e => e.preventDefault()}>
            <label className={s.small} htmlFor="role-email">Admins have no message limit and can open these pages. The account must sign up first.</label>
            <div className={s.roleRow}>
              <input id="role-email" type="email" placeholder="email of the account" value={roleEmail}
                onChange={e => setRoleEmail(e.target.value)} className={s.roleInput} />
              {(['admin', 'user'] as const).map(r => (
                <button key={r} type="button" disabled={busy || !roleEmail.trim()}
                  onClick={() => act(async () => { const x = await admin.setRole(roleEmail, r); setRoleNote(`${x.email} is now ${x.role === 'admin' ? 'an admin' : 'a normal user'}.`) })}>
                  {r === 'admin' ? 'Make admin' : 'Make normal user'}
                </button>))}
            </div>
            {roleNote && <p className={s.small}>{roleNote}</p>}
          </form>

          <h2 className={s.section}>Recent errors</h2>
          <div className={s.scroll}>
            <table className={t.table}>
              <thead><tr><th>When</th><th>Provider / model</th><th>User</th><th>Error</th></tr></thead>
              <tbody>{d.recent_errors.length === 0 && <tr><td colSpan={4} className={t.muted}>None.</td></tr>}
                {d.recent_errors.map((e, i) => (
                  <tr key={i}><td>{new Date(e.at).toLocaleString()}</td><td>{e.provider}<div className={s.small}>{e.model_id}</div></td>
                    <td>#{e.user_id}</td><td className={s.err}>{e.error}</td></tr>))}
              </tbody>
            </table>
          </div>

          <h2 className={s.section}>Fair-use limits</h2>
          <p className={s.small}>Same for every user. Set with <code>ZERX_*</code> environment variables on the server; 0 means no limit.</p>
          <div className={s.scroll}>
            <table className={t.table}><tbody>
              {Object.entries(d.limits).map(([k, v]) => <tr key={k}><td>{k.replace(/_/g, ' ')}</td><td>{n(v)}</td></tr>)}
            </tbody></table>
          </div>
        </>}
      </div>
    </div>
  )
}

function Card({ label, value }: { label: string; value: number }) {
  return <div className={s.card}><div className={s.cardValue}>{n(value)}</div><div className={s.cardLabel}>{label}</div></div>
}
