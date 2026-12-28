import { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { AgentDef } from '../utils/api'
import s from './AgentPicker.module.css'

/** Header pill: which agent runs this chat. Picking one starts a new chat with it. */
export default function AgentPicker({ agents, current, locked, onPick }: {
  agents: AgentDef[]; current: number | null; locked: boolean; onPick: (id: number | null) => void
}) {
  const [open, setOpen] = useState(false)
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!open) return
    const close = (e: MouseEvent) => { if (!ref.current?.contains(e.target as Node)) setOpen(false) }
    document.addEventListener('mousedown', close)
    return () => document.removeEventListener('mousedown', close)
  }, [open])
  const a = agents.find(x => x.id === current)

  const pick = (id: number | null) => { setOpen(false); onPick(id) }
  return (
    <div className={s.wrap} ref={ref}>
      <button className={s.pill} onClick={() => setOpen(o => !o)} aria-haspopup="menu" aria-expanded={open}
        title={locked ? 'This chat\'s agent. Pick another to start a new chat with it.' : 'Choose an agent for this chat'}>
        {a ? <span className={s.icon}>{a.icon}</span> : <img src="/icons/icon-192.png" alt="" className={s.logo} />}
        <span className={s.name}>{a ? a.name : 'ZERX'}</span>
        <span className={s.caret} aria-hidden="true">▾</span>
      </button>
      {open && (
        <div className={s.menu} role="menu">
          {locked && <p className={s.note}>Picking an agent starts a new chat with it.</p>}
          <button role="menuitemradio" aria-checked={current === null} className={current === null ? s.on : ''} onClick={() => pick(null)}>
            <img src="/icons/icon-192.png" alt="" className={s.logo} />
            <span className={s.text}><strong>ZERX</strong><small>Everything: all built-in skills</small></span>
          </button>
          {agents.map(x => (
            <button key={x.id} role="menuitemradio" aria-checked={current === x.id} className={current === x.id ? s.on : ''} onClick={() => pick(x.id)}>
              <span className={s.icon}>{x.icon}</span>
              <span className={s.text}><strong>{x.name}</strong><small>{x.description || (x.shared ? 'Shared agent' : 'Your agent')}</small></span>
            </button>
          ))}
          <Link className={s.manage} to="/agents" onClick={() => setOpen(false)}>＋ Create or manage agents</Link>
        </div>
      )}
    </div>
  )
}
