import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { admin, LimitGroups } from '../utils/api'
import { useAuth } from '../hooks/useAuth'
import s from './LimitsPage.module.css'

/** Admin → Limits: change any limit, save, applied at once and kept after restarts. */
export default function LimitsPage() {
  const { user } = useAuth()
  const [data, setData] = useState<LimitGroups | null>(null)
  const [edits, setEdits] = useState<Record<string, string>>({})
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')

  useEffect(() => { if (user?.role === 'admin') admin.limits().then(setData).catch(e => setError(e.message)) }, [user])

  if (user?.role !== 'admin') {
    return <div className={s.page}><Link to="/" className={s.back}>← Back to chat</Link><p>Admins only.</p></div>
  }

  const fields = data?.groups.flatMap(g => g.fields) ?? []
  const changed = fields.filter(f => f.key in edits && Number(edits[f.key]) !== f.value)
  const invalid = changed.filter(f => edits[f.key] === '' || isNaN(Number(edits[f.key]))
    || Number(edits[f.key]) < f.min || Number(edits[f.key]) > f.max || !Number.isInteger(Number(edits[f.key])))

  async function save() {
    setBusy(true); setError(''); setNotice('')
    try {
      setData(await admin.saveLimits(Object.fromEntries(changed.map(f => [f.key, Number(edits[f.key])]))))
      setEdits({})
      setNotice(`Saved ${changed.length} limit${changed.length === 1 ? '' : 's'}. They apply now, for everyone.`)
    } catch (e: any) { setError(e.message) } finally { setBusy(false) }
  }

  return (
    <div className={s.page}>
      <div className={s.wide}>
        <Link to="/admin" className={s.back}>← Admin dashboard</Link>
        <header className={s.header}>
          <h1 className={s.title}>Limits</h1>
          <p className={s.lead}>Change how much people can use ZERX. Saved limits apply at once and stay after restarts.
            "Default" is the value set on the server.</p>
        </header>
        {error && <p className={s.error}>{error}</p>}
        {notice && <p className={s.success} role="status">{notice}</p>}
        {!data ? <p className={s.muted}>Loading…</p> : data.groups.map(g => (
          <section key={g.name} className={s.card}>
            <h2 className={s.group}>{g.name}</h2>
            {g.fields.map(f => {
              const v = edits[f.key] ?? String(f.value)
              const dirty = f.key in edits && Number(v) !== f.value
              const bad = invalid.includes(f)
              return (
                <div key={f.key} className={s.row}>
                  <label className={s.label} htmlFor={f.key}>
                    <span>{f.label}{dirty && <span className={s.dot} title="Not saved yet"> ●</span>}</span>
                    {f.help && <span className={s.help}>{f.help}</span>}
                  </label>
                  <div className={s.control}>
                    {f.min === 0 && f.max === 1 ? (
                      <input id={f.key} className={s.switch} type="checkbox" role="switch" checked={v === '1'}
                        onChange={e => setEdits(x => ({ ...x, [f.key]: e.target.checked ? '1' : '0' }))} />
                    ) : (
                      <input id={f.key} className={`${s.input} ${bad ? s.inputBad : ''}`} type="number" inputMode="numeric"
                        min={f.min} max={f.max} step={1} value={v}
                        onChange={e => setEdits(x => ({ ...x, [f.key]: e.target.value }))} />
                    )}
                    <span className={s.hint}>
                      {bad ? `${f.min.toLocaleString()}–${f.max.toLocaleString()}` : f.value !== f.default || Number(v) !== f.default
                        ? <button className={s.reset} onClick={() => setEdits(x => ({ ...x, [f.key]: String(f.default) }))}>Default: {f.default.toLocaleString()}</button>
                        : 'default'}
                    </span>
                  </div>
                </div>
              )
            })}
          </section>
        ))}
        {data && (
          <p className={s.muted}>Video: ZERX can't make videos yet. There's no free video model on Cloudflare Workers AI, so there's no limit to set.</p>
        )}
      </div>
      {changed.length > 0 && (
        <div className={s.bar}>
          <span>{changed.length} unsaved change{changed.length === 1 ? '' : 's'}</span>
          <button className={s.ghost} onClick={() => setEdits({})} disabled={busy}>Discard</button>
          <button className={s.primary} onClick={save} disabled={busy || invalid.length > 0}>{busy ? 'Saving…' : 'Save'}</button>
        </div>
      )}
    </div>
  )
}
