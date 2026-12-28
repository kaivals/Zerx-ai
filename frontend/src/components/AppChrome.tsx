import { useEffect, useState } from 'react'
import { SERVER_EVENT } from '../utils/api'
import styles from './AppChrome.module.css'

// ─── Connection banner ───────────────────────────────────────────────────────

export function ConnectionBanner() {
  const [online, setOnline] = useState(navigator.onLine)
  const [serverOk, setServerOk] = useState(true)

  useEffect(() => {
    const on = () => setOnline(true)
    const off = () => setOnline(false)
    const server = (e: Event) => setServerOk((e as CustomEvent<boolean>).detail)
    window.addEventListener('online', on)
    window.addEventListener('offline', off)
    window.addEventListener(SERVER_EVENT, server)
    return () => {
      window.removeEventListener('online', on)
      window.removeEventListener('offline', off)
      window.removeEventListener(SERVER_EVENT, server)
    }
  }, [])

  if (online && serverOk) return null
  return (
    <div className={styles.banner} role="status">
      {!online
        ? "You're offline. Conversations need a connection; they'll load when you're back online."
        : "Can't reach the ZERX server. It may be starting up (this can take up to a minute) or temporarily down."}
    </div>
  )
}

// ─── Install prompt ──────────────────────────────────────────────────────────

interface BeforeInstallPromptEvent extends Event {
  prompt: () => Promise<void>
  userChoice: Promise<{ outcome: 'accepted' | 'dismissed' }>
}

// Chrome/Edge/Samsung fire this once, possibly before React mounts, so catch it at module load.
let deferredPrompt: BeforeInstallPromptEvent | null = null
const listeners = new Set<() => void>()
window.addEventListener('beforeinstallprompt', (e) => {
  e.preventDefault()
  deferredPrompt = e as BeforeInstallPromptEvent
  listeners.forEach((l) => l())
})
window.addEventListener('appinstalled', () => {
  deferredPrompt = null
  listeners.forEach((l) => l())
})

const DISMISS_KEY = 'zerx:install-dismissed'
const isStandalone = () =>
  window.matchMedia('(display-mode: standalone)').matches || (navigator as any).standalone === true
// iPadOS reports itself as a Mac; touch support tells them apart.
const isIOS = () =>
  /iphone|ipad|ipod/i.test(navigator.userAgent) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1)

export function InstallPrompt() {
  const [, rerender] = useState(0)
  const [dismissed, setDismissed] = useState(() => localStorage.getItem(DISMISS_KEY) === '1')

  useEffect(() => {
    const l = () => rerender((n) => n + 1)
    listeners.add(l)
    return () => { listeners.delete(l) }
  }, [])

  if (dismissed || isStandalone()) return null
  const ios = isIOS()
  if (!deferredPrompt && !ios) return null

  const dismiss = () => {
    localStorage.setItem(DISMISS_KEY, '1')
    setDismissed(true)
  }
  const install = async () => {
    const p = deferredPrompt
    if (!p) return
    await p.prompt()
    await p.userChoice
    deferredPrompt = null
    rerender((n) => n + 1)
  }

  return (
    <div className={styles.install} role="dialog" aria-label="Install ZERX">
      <img src="/icons/icon-192.png" alt="" className={styles.installIcon} />
      <div className={styles.installText}>
        <strong>Install ZERX</strong>
        {ios ? (
          <span>
            In Safari, tap <ShareIcon /> <b>Share</b>, then <b>Add to Home Screen</b>.
          </span>
        ) : (
          <span>Add ZERX to your home screen for quick, full-screen access.</span>
        )}
      </div>
      {!ios && <button className={styles.installBtn} onClick={install}>Install</button>}
      <button className={styles.close} onClick={dismiss} aria-label="Dismiss">×</button>
    </div>
  )
}

function ShareIcon() {
  return (
    <svg width="14" height="16" viewBox="0 0 14 18" fill="none" aria-hidden="true" style={{ verticalAlign: '-2px' }}>
      <path d="M7 1v11M3.5 4.5 7 1l3.5 3.5" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
      <path d="M4.5 8H2.5a1 1 0 0 0-1 1v7a1 1 0 0 0 1 1h9a1 1 0 0 0 1-1V9a1 1 0 0 0-1-1h-2" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
    </svg>
  )
}

// ─── Loading screen ──────────────────────────────────────────────────────────

export function LoadingScreen() {
  const [slow, setSlow] = useState(false)
  useEffect(() => {
    const t = setTimeout(() => setSlow(true), 3500)
    return () => clearTimeout(t)
  }, [])
  return (
    <div className={styles.loading}>
      <img src="/icons/icon-192.png" width={64} height={64} alt="" className={styles.loadingIcon} />
      <div className={styles.spinner} />
      {slow && (
        <p className={styles.loadingNote}>
          {navigator.onLine
            ? 'Waking up the server… On free hosting it sleeps when idle, so the first load can take up to a minute.'
            : "You're offline. ZERX will continue when your connection is back."}
        </p>
      )}
    </div>
  )
}
