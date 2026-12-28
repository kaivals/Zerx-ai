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

  const item = (key: PanelTab | 'chat') => `${styles.navItem} ${(activePanel ?? 'chat') === key ? styles.navOn : ''}`
  const initial = user?.display_name?.[0]?.toUpperCase() ?? '?'

  return (
    <aside className={`${styles.sidebar} ${open ? styles.open : styles.closed}`}>
      <div className={styles.brand}>
        <button className={styles.brandBtn} onClick={onToggle} title={open ? 'Collapse sidebar' : 'Expand sidebar'}
          aria-label={open ? 'Collapse sidebar' : 'Expand sidebar'} aria-expanded={open}>
          <img src="/icons/icon-192.png" alt="" className={styles.logo} />
          <span className={styles.label}>ZERX</span>
        </button>
        <button className={`${styles.iconBtn} ${styles.label}`} onClick={onToggle} title="Collapse sidebar" aria-label="Collapse sidebar"><Icon name="panel" size={18} /></button>
      </div>

      <button className={styles.newChat} onClick={onNew} title="New chat" aria-label="New chat">
        <Icon name="plus" size={18} /><span className={styles.label}>New chat</span>
      </button>

      <nav className={styles.nav} aria-label="ZERX">
        <button className={item('chat')} title="Chats" onClick={onNew}><Icon name="chat" size={19} /><span className={styles.label}>Chats</span></button>
        <button className={item('tasks')} title="Scheduled tasks" onClick={() => onOpenPanel('tasks')}><Icon name="clock" size={19} /><span className={styles.label}>Scheduled</span></button>
        <button className={item('memory')} title="Memory" onClick={() => onOpenPanel('memory')}><Icon name="bulb" size={19} /><span className={styles.label}>Memory</span></button>
        <Link className={styles.navItem} to="/agents" title="Agents & skills"><Icon name="bot" size={19} /><span className={styles.label}>Agents &amp; skills</span></Link>
        <Link className={styles.navItem} to="/connections" title="Connections"><Icon name="plug" size={19} /><span className={styles.label}>Connections</span></Link>
        {user?.role === 'admin' && <Link className={styles.navItem} to="/admin" title="Admin dashboard"><Icon name="chart" size={19} /><span className={styles.label}>Admin</span></Link>}
        <Link className={styles.navItem} to="/settings/tokens" title="API tokens"><Icon name="key" size={19} /><span className={styles.label}>API tokens</span></Link>
      </nav>

      <div className={styles.listCol}>
        <label className={styles.search}>
          <Icon name="search" size={16} />
          <input ref={searchRef} value={query} onChange={e => setQuery(e.target.value)} placeholder="Search chats" aria-label="Search chats" />
        </label>
        <div className={styles.sectionHead}>Recent</div>
        <div className={styles.list}>
          {shown.length === 0 && <p className={styles.empty}>{query ? 'No chats match' : 'No chats yet'}</p>}
          {shown.map(conv => (
            <div key={conv.id} className={`${styles.item} ${conv.id === activeId ? styles.active : ''}`}>
              <button className={styles.itemBtn} onClick={() => onSelect(conv.id)}>
                <span className={styles.itemTitle}>{conv.title || 'Untitled'}</span>
                <span className={styles.itemDate}>{shortDate(conv.updated_at)}</span>
              </button>
              <button className={styles.deleteBtn} onClick={e => { e.stopPropagation(); onDelete(conv.id) }}
                title="Delete chat" aria-label={`Delete ${conv.title || 'chat'}`}><Icon name="close" size={15} /></button>
            </div>
          ))}
        </div>
      </div>

      <div className={styles.me} ref={menuRef}>
        <button className={styles.meBtn} title="Account" aria-label="Account" aria-haspopup="menu" aria-expanded={menu} onClick={() => setMenu(m => !m)}>
          <span className={styles.avatar}>{initial}</span>
          <span className={`${styles.menuText} ${styles.label}`}><strong>{user?.display_name}</strong><small>{user?.email}</small></span>
        </button>
        {menu && (
          <div className={styles.menu} role="menu">
            <button role="menuitem" className={styles.menuItem} onClick={onLogout}><Icon name="logout" size={18} /> Sign out</button>
          </div>
        )}
      </div>
    </aside>
  )
}
