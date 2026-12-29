import React, { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { connections, Connection, memory, Memory, tasks as tasksApi, Task, when, repeatLabel } from '../utils/api'
import Icon from './icons'
import type { PanelTab as Tab } from './Sidebar'
import s from './AgentPanel.module.css'

const REPEATS = ['once', 'hourly', 'every 4 hours', 'daily', 'weekly']
const inAnHour = () => { const d = new Date(Date.now() + 3600e3 - new Date().getTimezoneOffset() * 60e3); return d.toISOString().slice(0, 16) }

/** Right-hand panel: who ZERX is for you: what it remembers, and what it's connected to. */
export default function AgentPanel({ tick, tab, onTab: setTab, onClose, onTasksRan }:
  { tick: number; tab: Tab; onTab: (t: Tab) => void; onClose: () => void; onTasksRan: () => void }) {
  const [showAll, setShowAll] = useState(false)
  const [collapsed, setCollapsed] = useState(false)
  const [taskList, setTaskList] = useState<Task[] | null>(null)
  const [adding, setAdding] = useState(false)
  const [form, setForm] = useState({ title: '', prompt: '', first_run: inAnHour(), repeat: 'daily' })
  const [running, setRunning] = useState<number | null>(null)
  const [mems, setMems] = useState<Memory[] | null>(null)
  const [conns, setConns] = useState<Connection[]>([])
  const [draft, setDraft] = useState('')
  const [error, setError] = useState('')

  const load = () => {
    memory.list().then(setMems).catch(e => setError(e.message))
    tasksApi.list().then(setTaskList).catch(e => setError(e.message))
    connections.list().then(r => setConns(r.connections)).catch(() => {})
  }
  useEffect(load, [tick])

  async function addTask(e: React.FormEvent) {
    e.preventDefault()
    setError('')
    try {
      await tasksApi.add(form)
      setAdding(false); setForm({ title: '', prompt: '', first_run: inAnHour(), repeat: 'daily' }); load()
    } catch (err: any) { setError(err.message) }
  }
  async function taskAction(t: Task, action: 'toggle' | 'run' | 'delete') {
    setError('')
    try {
      if (action === 'toggle') await tasksApi.setEnabled(t.id, !t.enabled)
      if (action === 'run') { setRunning(t.id); await tasksApi.runNow(t.id) }
      if (action === 'delete' && confirm(`Delete "${t.title}"?`)) await tasksApi.remove(t.id)
    } catch (err: any) { setError(err.message) } finally { setRunning(null); load(); onTasksRan() }
  }

  async function add(e: React.FormEvent) {
    e.preventDefault()
    if (!draft.trim()) return
    setError('')
    try { await memory.add(draft.trim()); setDraft(''); load() } catch (err: any) { setError(err.message) }
  }
  async function remove(id: number) {
    setMems(m => m?.filter(x => x.id !== id) ?? null)
    await memory.remove(id).catch(() => load())
  }
  async function forgetAll() {
    if (!confirm('Forget everything ZERX remembers about you? This cannot be undone.')) return
    await memory.forgetAll().catch(err => setError(err.message))
    load()
  }

  return (
    <aside className={s.panel} aria-label="Your ZERX">
      <button className={s.close} onClick={onClose} aria-label="Close panel"><Icon name="close" /></button>
      <div className={s.hero}>
        <div className={s.avatar}><img src="/icons/icon-192.png" alt="" /></div>
        <h2 className={s.name}>ZERX</h2>
        <span className={s.status}><Icon name="sun" size={16} /> is {conns.length ? `connected to ${conns.length} AI` : 'on ZERX’s free models'}</span>
      </div>

      <div className={s.tabs} role="tablist">
        <button role="tab" aria-selected={tab === 'tasks'} className={tab === 'tasks' ? s.tabOn : s.tab} onClick={() => setTab('tasks')} title="Scheduled tasks" aria-label="Scheduled tasks">
          <Icon name="list" size={20} />
        </button>
        <span className={s.tabSep} />
        <button role="tab" aria-selected={tab === 'memory'} className={tab === 'memory' ? s.tabOn : s.tab} onClick={() => setTab('memory')} title="Memory" aria-label="Memory">
          <Icon name="fingerprint" size={20} />
        </button>
        <span className={s.tabSep} />
        <button role="tab" aria-selected={tab === 'connections'} className={tab === 'connections' ? s.tabOn : s.tab} onClick={() => setTab('connections')} title="Connections" aria-label="Connections">
          <Icon name="plug" size={20} />
        </button>
      </div>

      {error && <p className={s.error}>{error}</p>}

      {tab === 'tasks' && (
        <div className={s.body}>
          <div className={s.sectionHead}>
            <button className={s.sectionTitle} onClick={() => setCollapsed(c => !c)} aria-expanded={!collapsed}>
              {taskList?.length ?? 0} scheduled task{taskList?.length === 1 ? '' : 's'}
            </button>
            <button className={s.iconBtn} onClick={() => setAdding(a => !a)} title="New task" aria-label="New task"><Icon name="plus" size={18} /></button>
            <button className={`${s.iconBtn} ${collapsed ? s.flip : ''}`} onClick={() => setCollapsed(c => !c)} aria-label={collapsed ? 'Show tasks' : 'Hide tasks'}><Icon name="chevron" size={18} /></button>
          </div>
          {adding && (
            <form onSubmit={addTask} className={s.form}>
              <input className={s.input} required maxLength={120} placeholder="Title, e.g. Morning briefing"
                value={form.title} onChange={e => setForm({ ...form, title: e.target.value })} aria-label="Task title" />
              <textarea className={s.input} required maxLength={2000} rows={3} placeholder="What should ZERX do each time?"
                value={form.prompt} onChange={e => setForm({ ...form, prompt: e.target.value })} aria-label="What to do" />
              <div className={s.addRow}>
                <input className={s.input} type="datetime-local" required value={form.first_run}
                  onChange={e => setForm({ ...form, first_run: e.target.value })} aria-label="First run" />
                <select className={s.input} value={form.repeat} onChange={e => setForm({ ...form, repeat: e.target.value })} aria-label="Repeat">
                  {REPEATS.map(r => <option key={r} value={r}>{r[0].toUpperCase() + r.slice(1)}</option>)}
                </select>
              </div>
              <div className={s.addRow}>
                <button type="button" className={s.ghost} onClick={() => setAdding(false)}>Cancel</button>
                <button className={s.addBtn} style={{ flex: 1, padding: '0.5rem' }}>Schedule</button>
              </div>
            </form>
          )}
          {!collapsed && (taskList === null ? <p className={s.muted}>Loading…</p> : taskList.length === 0 ? (
            <p className={s.muted}>No scheduled tasks yet. Ask in chat (“every day at 9, …”) or press +.</p>
          ) : (
            <>
              <ul className={s.list}>
                {(showAll ? taskList : taskList.slice(0, 3)).map(t => (
                  <li key={t.id} className={`${s.task} ${t.enabled ? '' : s.paused}`}>
                    <span className={t.interval_minutes ? s.calTile : s.clockTile} aria-hidden="true">
                      <Icon name={t.interval_minutes ? 'calendar' : 'clock'} size={26} />
                      {!!t.interval_minutes && <i className={s.badge}><Icon name="clock" size={11} /></i>}
                    </span>
                    <div className={s.taskMain}>
                      <strong>{t.title}</strong>
                      <span className={s.taskWhen}>{t.enabled && t.next_run_at ? when(t.next_run_at) : t.interval_minutes ? 'Paused' : 'Finished'}</span>
                      <span className={s.muted}>{repeatLabel(t.interval_minutes)}{t.last_status ? ` · last: ${t.last_status}` : ''}</span>
                      <div className={s.taskActions}>
                        {t.conversation_id && <Link to={`/c/${t.conversation_id}`}>Results</Link>}
                        <button onClick={() => taskAction(t, 'run')} disabled={running === t.id}>{running === t.id ? 'Running…' : 'Run now'}</button>
                        {(t.interval_minutes || t.enabled) && <button onClick={() => taskAction(t, 'toggle')}>{t.enabled ? 'Pause' : 'Resume'}</button>}
                        <button className={s.danger} onClick={() => taskAction(t, 'delete')}>Delete</button>
                      </div>
                    </div>
                  </li>
                ))}
              </ul>
              {taskList.length > 3 && (
                <button className={s.seeAll} onClick={() => setShowAll(v => !v)}>{showAll ? 'Show fewer' : 'See all scheduled tasks'}</button>
              )}
            </>
          ))}
        </div>
      )}

      {tab === 'memory' && (
        <div className={s.body}>
          <p className={s.help}>ZERX learns about you as you chat and uses it in every conversation. Tell it “remember that…”, or add something here.</p>
          <form onSubmit={add} className={s.addRow}>
            <input className={s.input} value={draft} maxLength={300} onChange={e => setDraft(e.target.value)}
              placeholder="e.g. Reply to me in Gujarati" aria-label="Something ZERX should remember" />
            <button className={s.addBtn} disabled={!draft.trim()}>Add</button>
          </form>
          {mems === null ? <p className={s.muted}>Loading…</p> : mems.length === 0 ? (
            <p className={s.muted}>Nothing yet. Try telling ZERX your name.</p>
          ) : (
            <ul className={s.list}>
              {mems.map(m => (
                <li key={m.id} className={s.item}>
                  <span>{m.content}</span>
                  <button className={s.del} onClick={() => remove(m.id)} aria-label={`Forget: ${m.content}`}>✕</button>
                </li>
              ))}
            </ul>
          )}
          {!!mems?.length && <button className={s.forget} onClick={forgetAll}>Forget everything</button>}
        </div>
      )}

      {tab === 'connections' && (
        <div className={s.body}>
          {conns.length === 0 ? <p className={s.muted}>No AI accounts connected. ZERX uses its free shared models.</p> : (
            <ul className={s.list}>
              {conns.map((c, i) => (
                <li key={c.provider} className={s.item}>
                  <span><strong>{c.provider}</strong> <span className={s.muted}>· {c.model_id ?? 'automatic'} · {i === 0 ? 'answers first' : `backup #${i + 1}`}</span></span>
                </li>
              ))}
            </ul>
          )}
          <Link className={s.link} to="/connections">Manage connectors</Link>
        </div>
      )}
    </aside>
  )
}
