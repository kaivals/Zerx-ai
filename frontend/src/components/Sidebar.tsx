import { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { UserProfile, Conversation } from '../utils/api'
import Icon from './icons'
import styles from './Sidebar.module.css'

export type PanelTab = 'tasks' | 'memory' | 'connections'

interface Props {
  open: boolean
  conversations: Conversation[]
  activeId: number | undefined
  onNew: () => void
  onSelect: (id: number) => void
  onDelete: (id: number) => void
  onToggle: () => void
  onOpenPanel: (tab: PanelTab) => void
  activePanel: PanelTab | null  // which panel tab is showing, to highlight its rail icon
  user: UserProfile | null
  onLogout: () => void
}

/** "9:17" today, "Sun" this week, "28 Dec" before that. */
function shortDate(iso: string) {
  const d = new Date(iso.endsWith('Z') ? iso : iso + 'Z')
  const days = (Date.now() - d.getTime()) / 864e5
  if (d.toDateString() === new Date().toDateString()) return d.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })
  if (days < 6) return d.toLocaleDateString([], { weekday: 'short' })
  return d.toLocaleDateString([], { day: 'numeric', month: 'short' })
}

export default function Sidebar({
  open, conversations, activeId, onNew, onSelect, onDelete, onToggle, onOpenPanel, activePanel, user, onLogout,
}: Props) {
  const on = (key: PanelTab | 'chat') => `${styles.railBtn} ${(activePanel ?? 'chat') === key ? styles.railOn : ''}`
  const [query, setQuery] = useState('')
  const [menu, setMenu] = useState(false)
  const searchRef = useRef<HTMLInputElement>(null)
  const menuRef = useRef<HTMLDivElement>(null)
  useEffect(() => {  // close the account menu on any click outside it
    if (!menu) return
    const close = (e: MouseEvent) => { if (!menuRef.current?.contains(e.target as Node)) setMenu(false) }
    document.addEventListener('mousedown', close)
    return () => document.removeEventListener('mousedown', close)
  }, [menu])
  const shown = query.trim()
    ? conversations.filter(c => (c.title || 'Untitled').toLowerCase().includes(query.trim().toLowerCase()))
    : conversations

  return (
    <aside className={`${styles.sidebar} ${open ? styles.open : styles.closed}`}>
      {/* Icon rail */}
      <nav className={styles.rail} aria-label="ZERX">
        <img src="/icons/icon-192.png" alt="ZERX" className={styles.logo} />
        <button className={on('chat')} title="Chats" aria-label="Chats" onClick={onNew}><Icon name="chat" /></button>
        <button className={styles.railBtn} title="Search chats" aria-label="Search chats" onClick={() => searchRef.current?.focus()}><Icon name="search" /></button>
        <button className={on('tasks')} title="Scheduled tasks" aria-label="Scheduled tasks" onClick={() => onOpenPanel('tasks')}><Icon name="tasks" /></button>
        <button className={on('memory')} title="Memory" aria-label="Memory" onClick={() => onOpenPanel('memory')}><Icon name="bulb" /></button>
        <Link className={styles.railBtn} to="/agents" title="Agents & skills" aria-label="Agents and skills"><span aria-hidden="true" style={{ fontSize: 18 }}>🤖</span></Link>
        <Link className={styles.railBtn} to="/connections" title="Connections" aria-label="Connections"><Icon name="plug" /></Link>
        <span className={styles.railSep} />
        {user?.role === 'admin' && <Link className={styles.railBtn} to="/admin" title="Admin dashboard" aria-label="Admin dashboard"><Icon name="chart" /></Link>}
        <Link className={styles.railBtn} to="/settings/tokens" title="API tokens" aria-label="API tokens"><Icon name="key" /></Link>
        <button className={styles.railBtn} title="New chat" aria-label="New chat" onClick={onNew}><Icon name="plusBox" /></button>

        <div className={styles.railBottom} ref={menuRef}>
          <button className={styles.railBtn} title="Account" aria-label="Account" aria-expanded={menu} onClick={() => setMenu(m => !m)}><Icon name="menu" /></button>
          {menu && (
            <div className={styles.menu} role="menu">
              <div className={styles.menuUser}>
                <span className={styles.avatar}>{user?.display_name?.[0]?.toUpperCase() ?? '?'}</span>
                <span className={styles.menuText}><strong>{user?.display_name}</strong><small>{user?.email}</small></span>
              </div>
              <button role="menuitem" className={styles.menuItem} onClick={onLogout}><Icon name="logout" size={18} /> Sign out</button>
            </div>
          )}
        </div>
      </nav>

      {/* Chat list */}
      <div className={styles.listCol}>
        <div className={styles.top}>
          <label className={styles.search}>
            <Icon name="search" size={18} />
            <input ref={searchRef} value={query} onChange={e => setQuery(e.target.value)} placeholder="Search" aria-label="Search chats" />
          </label>
          <button className={styles.iconBtn} onClick={onToggle} title="Close sidebar" aria-label="Close sidebar"><Icon name="close" size={18} /></button>
        </div>

        <button className={`${styles.main} ${activeId === undefined ? styles.active : ''}`} onClick={onNew}>Main chat</button>

        <div className={styles.sectionHead}>
          <span>Side chats</span>
          <button className={styles.iconBtn} onClick={onNew} title="New chat" aria-label="New chat"><Icon name="plus" size={18} /></button>
        </div>

        <div className={styles.list}>
          {shown.length === 0 && <p className={styles.empty}>{query ? 'No chats match' : 'No chats yet'}</p>}
          {shown.map(conv => (
            <div key={conv.id} className={`${styles.item} ${conv.id === activeId ? styles.active : ''}`}>
              <button className={styles.itemBtn} onClick={() => onSelect(conv.id)}>
                <span className={styles.itemTitle}>{conv.title || 'Untitled'}</span>
                <span className={styles.itemDate}>{shortDate(conv.updated_at)}</span>
              </button>
              <button className={styles.deleteBtn} onClick={e => { e.stopPropagation(); onDelete(conv.id) }}
                title="Delete chat" aria-label={`Delete ${conv.title || 'chat'}`}><Icon name="dots" size={18} /></button>
            </div>
          ))}
        </div>
      </div>
    </aside>
  )
}
