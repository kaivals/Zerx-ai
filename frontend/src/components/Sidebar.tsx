import React from 'react'
import { Link } from 'react-router-dom'
import { UserProfile, Conversation } from '../utils/api'
import styles from './Sidebar.module.css'

interface Props {
  open: boolean
  conversations: Conversation[]
  activeId: number | undefined
  onNew: () => void
  onSelect: (id: number) => void
  onDelete: (id: number) => void
  onToggle: () => void
  user: UserProfile | null
  onLogout: () => void
}

export default function Sidebar({
  open, conversations, activeId,
  onNew, onSelect, onDelete, onToggle,
  user, onLogout
}: Props) {
  return (
    <aside className={`${styles.sidebar} ${open ? styles.open : styles.closed}`}>
      {/* Header */}
      <div className={styles.top}>
        <span className={styles.brand}>ZERX</span>
        <button className={styles.iconBtn} onClick={onToggle} title="Close sidebar">
          <svg width="16" height="16" viewBox="0 0 16 16" fill="none">
            <path d="M12 4L4 12M4 4l8 8" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round"/>
          </svg>
        </button>
      </div>

      {/* New chat button */}
      <button className={styles.newBtn} onClick={onNew}>
        <svg width="14" height="14" viewBox="0 0 14 14" fill="none">
          <path d="M7 1v12M1 7h12" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round"/>
        </svg>
        New conversation
      </button>

      {/* Conversation list */}
      <div className={styles.list}>
        {conversations.length === 0 && (
          <p className={styles.empty}>No conversations yet</p>
        )}
        {conversations.map(conv => (
          <div
            key={conv.id}
            className={`${styles.item} ${conv.id === activeId ? styles.active : ''}`}
          >
            <button
              className={styles.itemBtn}
              onClick={() => onSelect(conv.id)}
            >
              <svg width="13" height="13" viewBox="0 0 13 13" fill="none">
                <path d="M1 1h11v8H7L4 12V9H1V1z" stroke="currentColor" strokeWidth="1.2" strokeLinejoin="round"/>
              </svg>
              <span className={styles.itemTitle}>{conv.title || 'Untitled'}</span>
            </button>
            <button
              className={styles.deleteBtn}
              onClick={(e) => { e.stopPropagation(); onDelete(conv.id) }}
              title="Delete"
            >
              <svg width="12" height="12" viewBox="0 0 12 12" fill="none">
                <path d="M9 3L3 9M3 3l6 6" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round"/>
              </svg>
            </button>
          </div>
        ))}
      </div>

      {/* Footer */}
      <div className={styles.footer}>
        <div className={styles.userInfo}>
          <div className={styles.userAvatar}>
            {user?.display_name?.[0]?.toUpperCase() ?? '?'}
          </div>
          <div className={styles.userDetails}>
            <span className={styles.userName}>{user?.display_name}</span>
            <span className={styles.userEmail}>{user?.email}</span>
          </div>
        </div>
        {user?.role === 'admin' && (
          <Link to="/admin" className={styles.logoutBtn} title="Admin dashboard" aria-label="Admin dashboard">
            <svg width="15" height="15" viewBox="0 0 15 15" fill="none">
              <path d="M2 13V8M6 13V4M10 13V6M14 13V2" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round"/>
            </svg>
          </Link>
        )}
        <Link to="/connections" className={styles.logoutBtn} title="Your AI connections" aria-label="Your AI connections">
          <svg width="15" height="15" viewBox="0 0 15 15" fill="none">
            <path d="M6 9l3-3M5 6.5L3.5 8a2.5 2.5 0 003.5 3.5L8.5 10M10 8.5L11.5 7A2.5 2.5 0 008 3.5L6.5 5" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round"/>
          </svg>
        </Link>
        <Link to="/settings/tokens" className={styles.logoutBtn} title="API tokens" aria-label="API tokens">
          <svg width="15" height="15" viewBox="0 0 15 15" fill="none">
            <circle cx="5" cy="9.5" r="3" stroke="currentColor" strokeWidth="1.3"/>
            <path d="M7.2 7.3L13 1.5M11 3.5l1.5 1.5M9.5 5l1.2 1.2" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round"/>
          </svg>
        </Link>
        <button className={styles.logoutBtn} onClick={onLogout} title="Sign out">
          <svg width="15" height="15" viewBox="0 0 15 15" fill="none">
            <path d="M6 2H2v11h4M10 10l3-2.5L10 5M5 7.5h8" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" strokeLinejoin="round"/>
          </svg>
        </button>
      </div>
    </aside>
  )
}
