import React, { useState, useEffect, useRef, useContext, useCallback } from 'react'
import { useNavigate, useParams } from 'react-router-dom'
import { AuthContext } from '../hooks/useAuth'
import { when, Task, chat, files, usage as usageApi, MyUsage, streamMessage, Conversation, ConversationDetail, Attachment, MAX_UPLOAD_BYTES } from '../utils/api'
import MessageBubble from '../components/MessageBubble'
import Sidebar from '../components/Sidebar'
import styles from './ChatPage.module.css'
import { ConnectHint } from './ConnectionsPage'
import UsageMeter from '../components/UsageMeter'
import AgentPanel from '../components/AgentPanel'

interface Message {
  id?: number
  role: 'user' | 'assistant'
  content: string
  streaming?: boolean
  files?: string[]
  remembered?: string[]
  scheduled?: Task[]
}

interface PendingFile {
  key: string
  name: string
  progress: number
  attachment?: Attachment
  error?: string
}

const ACCEPT = '.txt,.md,.csv,.json,.py,.pdf,.docx,.xlsx,.png,.jpg,.jpeg,.gif,.webp'

// Below this width the sidebar is an overlay drawer (matches the CSS breakpoint).
const isMobile = () => window.matchMedia('(max-width: 767px)').matches

export default function ChatPage() {
  const { user, logout } = useContext(AuthContext)
  const navigate = useNavigate()
  const { id: paramId } = useParams()

  const [myUsage, setMyUsage] = useState<MyUsage | null>(null)
  const [panelOpen, setPanelOpen] = useState(() => !isMobile() && localStorage.getItem('zerx:panel') !== '0')
  const [panelTick, setPanelTick] = useState(0)
  const togglePanel = () => setPanelOpen(o => { localStorage.setItem('zerx:panel', o ? '0' : '1'); return !o })
  const refreshUsage = useCallback(() => { usageApi.me().then(setMyUsage).catch(() => {}) }, [])
  useEffect(() => { refreshUsage() }, [refreshUsage])
  const [conversations, setConversations] = useState<Conversation[]>([])
  const [activeConvId, setActiveConvId] = useState<number | undefined>(
    paramId ? Number(paramId) : undefined
  )
  const [messages, setMessages] = useState<Message[]>([])
  const [input, setInput] = useState('')
  const [sending, setSending] = useState(false)
  const [error, setError] = useState('')
  const [sidebarOpen, setSidebarOpen] = useState(() => !isMobile())
  const [pending, setPending] = useState<PendingFile[]>([])
  const [convFiles, setConvFiles] = useState<Attachment[]>([])
  const fileInputRef = useRef<HTMLInputElement>(null)
  // Set when our own stream creates a conversation: its messages are already on screen.
  const createdByStreamRef = useRef<number | undefined>(undefined)

  const bottomRef = useRef<HTMLDivElement>(null)
  const textareaRef = useRef<HTMLTextAreaElement>(null)

  // Load conversation list
  const loadConversations = useCallback(async () => {
    try {
      const list = await chat.listConversations()
      setConversations(list)
    } catch {}
  }, [])

  useEffect(() => { loadConversations() }, [loadConversations])

  // Load active conversation
  useEffect(() => {
    if (!activeConvId) {
      setMessages([])
      setConvFiles([])
      return
    }
    files.list(activeConvId).then(r => setConvFiles(r.files)).catch(() => setConvFiles([]))
    if (createdByStreamRef.current === activeConvId) return
    ;(async () => {
      try {
        const detail: ConversationDetail = await chat.getConversation(activeConvId)
        setMessages(detail.messages.map(m => ({
          id: m.id,
          role: m.role as 'user' | 'assistant',
          content: m.content,
        })))
      } catch {}
    })()
  }, [activeConvId])

  // Auto-scroll to bottom
  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [messages])

  // Auto-resize textarea
  function autoResize() {
    const ta = textareaRef.current
    if (!ta) return
    ta.style.height = 'auto'
    ta.style.height = Math.min(ta.scrollHeight, 200) + 'px'
  }

  function patchPending(key: string, patch: Partial<PendingFile>) {
    setPending(prev => prev.map(p => (p.key === key ? { ...p, ...patch } : p)))
  }

  function addFiles(list: FileList | null) {
    for (const file of Array.from(list ?? [])) {
      const key = `${file.name}-${file.size}-${Math.random()}`
      if (file.size > MAX_UPLOAD_BYTES) {
        setPending(prev => [...prev, { key, name: file.name, progress: 0, error: 'Larger than 50 MB' }])
        continue
      }
      setPending(prev => [...prev, { key, name: file.name, progress: 0 }])
      files.upload(file, activeConvId, f => patchPending(key, { progress: f }))
        .then(attachment => patchPending(key, { attachment, progress: 1 }))
        .catch(e => patchPending(key, { error: e.message || 'Upload failed' }))
    }
    if (fileInputRef.current) fileInputRef.current.value = ''
  }

  function removePending(p: PendingFile) {
    setPending(prev => prev.filter(x => x.key !== p.key))
    if (p.attachment) files.remove(p.attachment.id).catch(() => {})
  }

  async function openFile(id: number) {
    try {
      const { url } = await files.url(id)
      window.open(url, '_blank', 'noopener')
    } catch (e: any) {
      setError(e.message || 'Could not open file')
    }
  }

  const uploading = pending.some(p => !p.attachment && !p.error)

  async function handleSend() {
    const text = input.trim()
    if (!text || sending || uploading) return
    const ready = pending.filter(p => p.attachment)
    setInput('')
    setError('')
    setSending(true)
    setPending(prev => prev.filter(p => p.error)) // failed chips stay so the user sees why

    // Optimistically add user message
    setMessages(prev => [...prev, { role: 'user', content: text, files: ready.map(p => p.name) }])
    // Add streaming placeholder
    setMessages(prev => [...prev, { role: 'assistant', content: '', streaming: true }])

    let convId = activeConvId
    let streamedContent = ''

    await streamMessage(
      text,
      convId,
      ready.map(p => p.attachment!.id),
      (event) => {
        if (event.type === 'meta' && event.conversation_id) {
          convId = event.conversation_id
          createdByStreamRef.current = event.conversation_id
          setActiveConvId(event.conversation_id)
          navigate(`/c/${event.conversation_id}`, { replace: true })
        }
        if (event.type === 'task' && event.created?.length) {
          const created = event.created
          setMessages(prev => prev.map((m, i) => i === prev.length - 1 ? { ...m, scheduled: created } : m))
          setPanelTick(t => t + 1)
        }
        if (event.type === 'memory' && event.saved?.length) {
          const saved = event.saved
          setMessages(prev => prev.map((m, i) => i === prev.length - 1 ? { ...m, remembered: saved } : m))
          setPanelTick(t => t + 1)
        }
        if (event.type === 'delta' && event.content) {
          streamedContent += event.content
          setMessages(prev => {
            const updated = [...prev]
            const last = updated[updated.length - 1]
            if (last?.streaming) {
              updated[updated.length - 1] = { ...last, content: streamedContent }
            }
            return updated
          })
        }
      },
      () => {
        // Done
        setMessages(prev => {
          const updated = [...prev]
          const last = updated[updated.length - 1]
          if (last?.streaming) {
            updated[updated.length - 1] = { ...last, streaming: false }
          }
          return updated
        })
        setSending(false)
        refreshUsage()
        loadConversations()
        if (convId) files.list(convId).then(r => setConvFiles(r.files)).catch(() => {})
      },
      (errMsg) => {
        setMessages(prev => {
          const updated = [...prev]
          const last = updated[updated.length - 1]
          if (last?.streaming) {
            updated[updated.length - 1] = {
              role: 'assistant',
              content: `⚠️ ${errMsg}`,
              streaming: false,
            }
          }
          return updated
        })
        setError(errMsg)
        setSending(false)
        refreshUsage()
        loadConversations()
      }
    )
  }

  function handleKeyDown(e: React.KeyboardEvent) {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault()
      handleSend()
    }
  }

  async function newConversation() {
    setActiveConvId(undefined)
    setMessages([])
    navigate('/')
    if (isMobile()) setSidebarOpen(false)
  }

  async function selectConversation(id: number) {
    setActiveConvId(id)
    navigate(`/c/${id}`)
    if (isMobile()) setSidebarOpen(false)
  }

  async function deleteConversation(id: number) {
    await chat.deleteConversation(id)
    if (activeConvId === id) {
      setActiveConvId(undefined)
      setMessages([])
      navigate('/')
    }
    loadConversations()
  }

  async function handleLogout() {
    await logout()
    navigate('/login')
  }

  return (
    <div className={styles.layout}>
      {/* Sidebar */}
      <Sidebar
        open={sidebarOpen}
        conversations={conversations}
        activeId={activeConvId}
        onNew={newConversation}
        onSelect={selectConversation}
        onDelete={deleteConversation}
        onToggle={() => setSidebarOpen(o => !o)}
        user={user}
        onLogout={handleLogout}
      />

      {sidebarOpen && <div className={styles.backdrop} onClick={() => setSidebarOpen(false)} aria-hidden="true" />}

      {/* Main chat area */}
      <div className={styles.main}>
        {/* Top bar */}
        <header className={styles.header}>
          <button className={styles.menuBtn} onClick={() => setSidebarOpen(o => !o)} title="Toggle sidebar">
            <svg width="18" height="18" viewBox="0 0 18 18" fill="none">
              <rect y="2" width="18" height="2" rx="1" fill="currentColor"/>
              <rect y="8" width="18" height="2" rx="1" fill="currentColor"/>
              <rect y="14" width="18" height="2" rx="1" fill="currentColor"/>
            </svg>
          </button>
          <span className={styles.headerTitle}>ZERX</span>
          <button className={styles.panelBtn} onClick={togglePanel} aria-pressed={panelOpen} title="Memory and connections">
            <span className={styles.panelOrb} aria-hidden="true" /> {panelOpen ? 'Hide panel' : 'Your ZERX'}
          </button>
        </header>

        {/* Messages */}
        <div className={styles.messages}>
          {messages.length === 0 && (
            <div className={styles.empty}>
              <div className={styles.emptyLogo}>ZERX</div>
              <p className={styles.emptyText}>How can I help you today?</p>
              <ConnectHint />
              <div className={styles.suggestions}>
                {[
                  'Explain how neural networks work',
                  'Write a Python function to merge two sorted lists',
                  'What are the pros and cons of TypeScript?',
                  'Help me debug my React component',
                ].map(s => (
                  <button key={s} className={styles.suggestion} onClick={() => { setInput(s); textareaRef.current?.focus() }}>
                    {s}
                  </button>
                ))}
              </div>
            </div>
          )}

          {convFiles.length > 0 && (
            <div className={styles.convFiles}>
              <span className={styles.convFilesLabel}>Files in this conversation</span>
              {convFiles.map(f => (
                <button key={f.id} className={styles.chip} onClick={() => openFile(f.id)} title="Open">
                  📎 {f.filename}
                </button>
              ))}
            </div>
          )}

          {messages.map((msg, i) => (
            <React.Fragment key={i}>
              <MessageBubble role={msg.role} content={msg.content} streaming={msg.streaming} files={msg.files} />
              {msg.scheduled?.map(t => (
                <button key={t.id} className={styles.remembered} onClick={() => { if (!panelOpen) togglePanel() }}>
                  ⏰ Scheduled: {t.title}{t.next_run_at ? ` · ${when(t.next_run_at)}` : ''}
                </button>
              ))}
              {msg.remembered && (
                <button className={styles.remembered} onClick={() => { if (!panelOpen) togglePanel() }}>
                  🧠 Saved to memory: {msg.remembered.join(' · ')}
                </button>
              )}
            </React.Fragment>
          ))}
          <div ref={bottomRef} />
        </div>

        {/* Input area */}
        <div className={styles.inputArea}>
          {error && <p className={styles.errorBanner}>{error}</p>}
          {pending.length > 0 && (
            <div className={styles.pendingFiles}>
              {pending.map(p => (
                <div key={p.key} className={`${styles.chip} ${p.error ? styles.chipError : ''}`} title={p.error || p.name}>
                  <span className={styles.chipName}>📎 {p.name}</span>
                  {p.error
                    ? <span className={styles.chipStatus}>{p.error}</span>
                    : !p.attachment && <span className={styles.chipStatus}>{Math.round(p.progress * 100)}%</span>}
                  <button className={styles.chipRemove} onClick={() => removePending(p)} aria-label={`Remove ${p.name}`}>×</button>
                </div>
              ))}
            </div>
          )}
          <div className={styles.inputBox}>
            <input
              ref={fileInputRef}
              type="file"
              multiple
              accept={ACCEPT}
              hidden
              onChange={e => addFiles(e.target.files)}
            />
            <button
              className={styles.attachBtn}
              onClick={() => fileInputRef.current?.click()}
              disabled={sending}
              title="Attach files"
              aria-label="Attach files"
            >
              <svg width="16" height="16" viewBox="0 0 16 16" fill="none">
                <path d="M10.5 4.5L5 10a1.5 1.5 0 002 2l6-6a3 3 0 00-4-4L3 8a4.5 4.5 0 006.5 6.5L14 10" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round"/>
              </svg>
            </button>
            <textarea
              ref={textareaRef}
              className={styles.textarea}
              value={input}
              onChange={e => { setInput(e.target.value); autoResize() }}
              onKeyDown={handleKeyDown}
              placeholder="Message ZERX…"
              rows={1}
              disabled={sending}
            />
            <button
              className={styles.sendBtn}
              onClick={handleSend}
              disabled={!input.trim() || sending || uploading}
              title="Send (Enter)"
            >
              {sending ? (
                <span className={styles.spinner} />
              ) : (
                <svg width="16" height="16" viewBox="0 0 16 16" fill="none">
                  <path d="M14 8L2 2l2.5 6L2 14l12-6z" fill="currentColor"/>
                </svg>
              )}
            </button>
          </div>
          <UsageMeter usage={myUsage} />
          <p className={styles.disclaimer}>
            ZERX is powered by free AI models. Responses may vary in quality.
          </p>
        </div>
      </div>
      {panelOpen && <AgentPanel tick={panelTick} onClose={togglePanel} onTasksRan={loadConversations} />}
    </div>
  )
}
