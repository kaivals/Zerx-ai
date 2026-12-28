import { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { admin, TraceDetail, TraceRow, TraceSummary } from '../utils/api'
import { useAuth } from '../hooks/useAuth'
import s from './TracesPage.module.css'

const n = (v: number) => v.toLocaleString()
const secs = (ms: number | null | undefined) => ms == null ? '—' : ms < 1000 ? `${ms} ms` : `${(ms / 1000).toFixed(1)} s`
const ago = (iso: string) => {
  const m = Math.round((Date.now() - new Date(iso).getTime()) / 60000)
  return m < 1 ? 'just now' : m < 60 ? `${m} min ago` : m < 1440 ? `${Math.round(m / 60)} h ago` : new Date(iso).toLocaleDateString()
}
const KIND: Record<string, string> = { data: 'Data', tool: 'Tool', router: 'Router', model: 'Model', image: 'Image', step: 'Step' }

function Tile({ label, value, sub, warn }: { label: string; value: string; sub?: string; warn?: boolean }) {
  return (
    <div className={s.tile}>
      <span className={s.tileLabel}>{label}</span>
      <strong className={s.tileValue}>{value}</strong>
      {sub && <span className={`${s.tileSub} ${warn ? s.warnText : ''}`}>{sub}</span>}
    </div>
  )
}

function Summary({ d }: { d: TraceSummary }) {
  const errPct = d.turns ? Math.round((d.errors / d.turns) * 100) : 0
  const budgetPct = d.neuron_budget ? Math.round((d.neurons / d.neuron_budget) * 100) : 0
  return (
    <div className={s.tiles}>
      <Tile label="Chat turns · 24 h" value={n(d.turns)} sub={`${d.users} user${d.users === 1 ? '' : 's'}`} />
      <Tile label="Errors" value={n(d.errors)} sub={`${errPct}% of turns`} warn={errPct >= 10} />
      <Tile label="Reply time" value={secs(d.p50_ms)} sub={`typical · slowest 5%: ${secs(d.p95_ms)}`} />
      <Tile label="First word after" value={secs(d.ttft_p50_ms)} sub="typical wait before text appears" />
      <Tile label="Tokens" value={n(d.input_tokens + d.output_tokens)} sub={`${n(d.input_tokens)} in · ${n(d.output_tokens)} out`} />
      <Tile label="Cloudflare budget used" value={`${budgetPct}%`} sub={`${n(d.neurons)} of ${n(d.neuron_budget)} neurons today`} warn={budgetPct >= 80} />
    </div>
  )
}

/** Waterfall: each step as a bar placed by when it started and how long it took. */
function Timeline({ t }: { t: TraceDetail }) {
  const total = Math.max(t.latency_ms, ...t.steps.map(x => x.start_ms + x.ms), 1)
  return (
    <ol className={s.timeline} aria-label="Steps, in order">
      {t.steps.map((st, i) => (
        <li key={i} className={s.stepRow}>
          <div className={s.stepName}>
            <span className={s.kind}>{KIND[st.kind] ?? st.kind}</span>
            <span className={st.ok ? '' : s.errText}>{st.ok ? '' : '✕ '}{st.name}</span>
          </div>
          <div className={s.track} title={`${st.name}: started at ${secs(st.start_ms)}, took ${secs(st.ms)}${st.detail ? `\n${st.detail}` : ''}`}>
            <span className={`${s.bar} ${st.ok ? '' : s.barErr}`}
              style={{ left: `${(st.start_ms / total) * 100}%`, width: `max(4px, ${(st.ms / total) * 100}%)` }} />
          </div>
          <span className={s.stepMs}>{secs(st.ms)}</span>
          {st.detail && <p className={s.stepDetail}>{st.detail}</p>}
        </li>
      ))}
    </ol>
  )
}

function Detail({ id, onClose }: { id: number; onClose: () => void }) {
  const [t, setT] = useState<TraceDetail | null>(null)
  const [error, setError] = useState('')
  useEffect(() => {
    setT(null)
    admin.trace(id).then(setT).catch(e => setError(e.message))
    const esc = (e: KeyboardEvent) => e.key === 'Escape' && onClose()
    addEventListener('keydown', esc)
    return () => removeEventListener('keydown', esc)
  }, [id]) // eslint-disable-line react-hooks/exhaustive-deps

  return (
    <aside className={s.drawer} aria-label="Trace details">
      <div className={s.drawerHead}>
        <h2 className={s.drawerTitle}>Trace #{id}</h2>
        <button className={s.close} onClick={onClose} aria-label="Close">✕</button>
      </div>
      {error && <p className={s.errText}>{error}</p>}
      {!t ? <p className={s.muted}>Loading…</p> : <>
        <div className={s.facts}>
          <span className={t.status === 'ok' ? s.okPill : s.errPill}>{t.status === 'ok' ? '✓ Answered' : '✕ Failed'}</span>
          <span>{secs(t.latency_ms)} total</span>
          <span>first word {secs(t.ttft_ms)}</span>
          <span>{n(t.input_tokens)} in / {n(t.output_tokens)} out tokens</span>
          <span>{t.neurons} neurons</span>
        </div>
        <div className={`${s.facts} ${s.muted}`}>
          <span>{t.user}</span>
          <span>{new Date(t.created_at).toLocaleString()}</span>
          <span>task: {t.task_type ?? '—'}</span>
          <span>model: {t.model ?? '—'}{t.provider ? ` (${t.provider})` : ''}</span>
        </div>
        {t.error && <p className={s.errorBox}>{t.error}</p>}

        <h3 className={s.h3}>How ZERX answered</h3>
        <Timeline t={t} />

        <h3 className={s.h3}>User asked</h3>
        <div className={s.text}>{t.input}</div>
        <h3 className={s.h3}>ZERX replied</h3>
        <div className={s.text}>{t.output || '(nothing)'}</div>

        <h3 className={s.h3}>What the model was given</h3>
        <dl className={s.meta}>
          <dt>Instructions (system prompt)</dt><dd>{n(t.meta.system_prompt_chars ?? 0)} characters: ZERX rules, memory, tasks, images{t.tools.includes('Read Gmail') ? ', Gmail' : ''}</dd>
          <dt>Earlier messages</dt><dd>{t.meta.history_messages ?? 0} sent{t.meta.history_dropped ? `, ${t.meta.history_dropped} oldest left out to fit` : ''}</dd>
          <dt>Pictures</dt><dd>{t.meta.images ?? 0}</dd>
          <dt>Estimated input</dt><dd>{n(t.meta.estimated_input_tokens ?? 0)} tokens · reply limit {n(t.meta.output_budget ?? 0)}</dd>
          <dt>Models it could use</dt><dd>{(t.meta.candidates ?? []).join(', ') || '—'}</dd>
          {t.conversation_id && <><dt>Conversation</dt><dd>#{t.conversation_id} · request {t.request_id}</dd></>}
        </dl>
      </>}
    </aside>
  )
}

export default function TracesPage() {
  const { user } = useAuth()
  const [data, setData] = useState<{ summary: TraceSummary; traces: TraceRow[] } | null>(null)
  const [status, setStatus] = useState('')
  const [q, setQ] = useState('')
  const [open, setOpen] = useState<number | null>(null)
  const [error, setError] = useState('')

  const load = useCallback(() => admin.traces(status, q).then(d => { setData(d); setError('') })
    .catch(e => setError(e.message)), [status, q])
  useEffect(() => {
    if (user?.role !== 'admin') return
    const t = setTimeout(load, 250) // wait for typing to pause
    return () => clearTimeout(t)
  }, [user, load])

  if (user?.role !== 'admin') {
    return <div className={s.page}><Link to="/" className={s.back}>← Back to chat</Link><p>Admins only.</p></div>
  }

  return (
    <div className={s.page}>
      <div className={s.wide}>
        <Link to="/admin" className={s.back}>← Admin dashboard</Link>
        <header className={s.header}>
          <div>
            <h1 className={s.title}>Traces</h1>
            <p className={s.lead}>Every chat turn, step by step: what ZERX read, which model it chose, what failed, how long each part took and what it cost. Kept 14 days.</p>
          </div>
          <button className={s.btn} onClick={load}>Refresh</button>
        </header>
        {error && <p className={s.errorBox}>{error}</p>}
        {data && <Summary d={data.summary} />}

        <div className={s.filters}>
          <div className={s.seg} role="tablist" aria-label="Status">
            {[['', 'All'], ['error', 'Errors'], ['ok', 'Answered']].map(([v, label]) => (
              <button key={v} role="tab" aria-selected={status === v} className={status === v ? s.segOn : ''} onClick={() => setStatus(v)}>{label}</button>
            ))}
          </div>
          <input className={s.search} placeholder="Search message, user or model" value={q} onChange={e => setQ(e.target.value)} />
          {data && data.summary.models.length > 0 && (
            <span className={s.muted}>Most used: {data.summary.models.map(([m, c]) => `${m.split('/').pop()} (${c})`).join(', ')}</span>
          )}
        </div>

        <div className={s.tableWrap}>
          <table className={s.table}>
            <thead>
              <tr><th>When</th><th>User</th><th>Message</th><th>Model</th><th>Tools</th><th className={s.num}>Time</th><th className={s.num}>Tokens</th><th className={s.num}>Neurons</th><th>Status</th></tr>
            </thead>
            <tbody>
              {!data ? <tr><td colSpan={9} className={s.muted}>Loading…</td></tr>
                : data.traces.length === 0 ? <tr><td colSpan={9} className={s.muted}>No chat turns yet. Send a message and refresh.</td></tr>
                : data.traces.map(r => (
                  <tr key={r.id} className={open === r.id ? s.rowOn : ''} onClick={() => setOpen(r.id)} tabIndex={0}
                    onKeyDown={e => e.key === 'Enter' && setOpen(r.id)}>
                    <td className={s.nowrap} title={new Date(r.created_at).toLocaleString()}>{ago(r.created_at)}</td>
                    <td className={s.clip}>{r.user}</td>
                    <td className={s.msg}>{r.input}</td>
                    <td className={s.clip}>{r.model?.split('/').pop() ?? '—'}</td>
                    <td>{r.tools.map(x => <span key={x} className={s.chip}>{x.replace('Read ', '').replace('Save ', '').replace('Create ', '')}</span>)}</td>
                    <td className={s.num}>{secs(r.latency_ms)}</td>
                    <td className={s.num}>{n(r.input_tokens + r.output_tokens)}</td>
                    <td className={s.num}>{r.neurons}</td>
                    <td>{r.status === 'ok' ? <span className={s.okPill}>✓ ok</span> : <span className={s.errPill}>✕ error</span>}</td>
                  </tr>
                ))}
            </tbody>
          </table>
        </div>
      </div>
      {open !== null && <Detail id={open} onClose={() => setOpen(null)} />}
    </div>
  )
}
