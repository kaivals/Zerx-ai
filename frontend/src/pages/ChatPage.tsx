import React, { useState, useEffect, useRef, useContext, useCallback } from 'react'
import { useNavigate, useParams } from 'react-router-dom'
import { AuthContext } from '../hooks/useAuth'
import { when, Task, chat, files, usage as usageApi, MyUsage, streamMessage, Conversation, ConversationDetail, Attachment, MAX_UPLOAD_BYTES, agentsApi, AgentDef } from '../utils/api'
import AgentPicker from '../components/AgentPicker'
import MessageBubble, { AgentStep } from '../components/MessageBubble'
import Sidebar, { PanelTab } from '../components/Sidebar'
import Icon from '../components/icons'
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
  steps?: AgentStep[]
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
  const [panelTab, setPanelTab] = useState<PanelTab>('tasks')
  const togglePanel = () => setPanelOpen(o => { localStorage.setItem('zerx:panel', o ? '0' : '1'); return !o })
  const openPanel = (tab: PanelTab) => {
    setPanelTab(tab)
    if (!panelOpen) togglePanel()
    if (isMobile()) setSidebarOpen(false)
  }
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
  const [agents, setAgents] = useState<AgentDef[]>([])
  const [pickedAgent, setPickedAgent] = useState<number | null>(() => Number(localStorage.getItem('zerx:agent')) || null)
  const [convAgent, setConvAgent] = useState<number | null>(null)  // the open chat's agent
  useEffect(() => { agentsApi.list().then(r => setAgents(r.agents)).catch(() => {}) }, [])
  const [plusOpen, setPlusOpen] = useState(false)   // the + menu under the message box
  const [searchOn, setSearchOn] = useState(false)   // "Web search" picked: every message searches until turned off
  const plusRef = useRef<HTMLDivElement>(null)
  useEffect(() => {  // close the + menu on any click outside it
    if (!plusOpen) return
    const close = (e: MouseEvent) => { if (!plusRef.current?.contains(e.target as Node)) setPlusOpen(false) }
    document.addEventListener('mousedown', close)
    return () => document.removeEventListener('mousedown', close)
  }, [plusOpen])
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
        setConvAgent(detail.agent_id ?? null)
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
    if (textareaRef.current) textareaRef.current.style.height = 'auto' // shrink back to one line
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
          if (!convId) setConvAgent(pickedAgent)  // a new chat runs the picked agent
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
        if (event.type === 'step' && event.id !== undefined) {
          const step: AgentStep = { id: event.id, label: event.label || 'Working', detail: event.detail || '', done: !!event.done }
          setMessages(prev => prev.map((m, i) => i !== prev.length - 1 ? m
            : { ...m, steps: [...(m.steps || []).filter(s => s.id !== step.id), step] }))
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
      },
      searchOn,
      activeConvId ? null : pickedAgent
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
        onOpenPanel={openPanel}
        activePanel={panelOpen && panelTab !== 'connections' ? panelTab : null}
        user={user}
        onLogout={handleLogout}
      />

      {sidebarOpen && <div className={styles.backdrop} onClick={() => setSidebarOpen(false)} aria-hidden="true" />}

      {/* Main chat area */}
      <div className={styles.main}>
        {/* Top bar */}
        <header className={styles.header}>
          <button className={styles.menuBtn} onClick={() => setSidebarOpen(o => !o)} title="Chats" aria-label="Show chats">
            <Icon name="menu" />
          </button>
          <div className={styles.pills}>
            <AgentPicker agents={agents} current={activeConvId ? convAgent : pickedAgent} locked={!!activeConvId}
              onPick={id => {
                setPickedAgent(id)
                id ? localStorage.setItem('zerx:agent', String(id)) : localStorage.removeItem('zerx:agent')
                if (activeConvId) newConversation()
              }} />
            <button className={styles.pill} onClick={newConversation}><Icon name="plus" size={18} /> New chat</button>
            {!panelOpen && (
              <button className={styles.pill} onClick={togglePanel} title="Tasks, memory and connections">
                <img src="/icons/icon-192.png" alt="" className={styles.pillLogo} /> Your ZERX
              </button>
            )}
          </div>
        </header>

        {/* Messages */}
        <div className={styles.messages}>
          {messages.length === 0 && (
            <div className={styles.empty}>
              <img src="/icons/icon-192.png" alt="ZERX" className={styles.emptyLogo} />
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
              <MessageBubble role={msg.role} content={msg.content} streaming={msg.streaming} files={msg.files} steps={msg.steps} />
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
            <div className={styles.plusWrap} ref={plusRef}>
              <button
                className={styles.attachBtn}
                onClick={() => myUsage?.web_search ? setPlusOpen(o => !o) : fileInputRef.current?.click()}
                disabled={sending}
                title={myUsage?.web_search ? 'Add files and more' : 'Attach files'}
                aria-label={myUsage?.web_search ? 'Add files and more' : 'Attach files'}
                aria-expanded={plusOpen}
              >
                <Icon name="plus" />
              </button>
              {plusOpen && (
                <div className={styles.plusMenu} role="menu">
                  <button role="menuitem" onClick={() => { setPlusOpen(false); fileInputRef.current?.click() }}>
                    <Icon name="paperclip" size={18} /> Add photos & files
                  </button>
                  <button role="menuitemcheckbox" aria-checked={searchOn}
                    onClick={() => { setSearchOn(v => !v); setPlusOpen(false); textareaRef.current?.focus() }}>
                    <Icon name="globe" size={18} /> Web search {searchOn && <span className={styles.check}>✓</span>}
                  </button>
                </div>
              )}
            </div>
            {searchOn && (
              <button className={styles.toolChip} onClick={() => setSearchOn(false)} title="Turn off web search" aria-label="Turn off web search">
                <Icon name="globe" size={15} /> Search <span aria-hidden="true">×</span>
              </button>
            )}
            <textarea
              ref={textareaRef}
              className={styles.textarea}
              value={input}
              onChange={e => { setInput(e.target.value); autoResize() }}
              onKeyDown={handleKeyDown}
              placeholder={searchOn ? 'Search the web' : 'Message'}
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
                <Icon name="send" size={18} />
              )}
            </button>
          </div>
          <UsageMeter usage={myUsage} />
          <p className={styles.disclaimer}>
            ZERX is powered by free AI models. Responses may vary in quality.
          </p>
        </div>
      </div>
      {panelOpen && <AgentPanel tick={panelTick} tab={panelTab} onTab={setPanelTab} onClose={togglePanel} onTasksRan={loadConversations} />}
    </div>
  )
}
