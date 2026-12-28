import React from 'react'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { Prism as SyntaxHighlighter } from 'react-syntax-highlighter'
import { vscDarkPlus } from 'react-syntax-highlighter/dist/esm/styles/prism'
import styles from './MessageBubble.module.css'
import { files as filesApi } from '../utils/api'

/** A picture in a reply: fits the bubble, opens full size on click, and can be downloaded. */
function ChatImage({ src, alt }: { src: string; alt: string }) {
  return (
    <span className={styles.imageWrap}>
      <a href={src} target="_blank" rel="noreferrer"><img className={styles.image} src={src} alt={alt} loading="lazy" /></a>
      <a className={styles.download} href={src} download={`zerx-${(alt || 'image').slice(0, 40).replace(/[^\w-]+/g, '-')}.webp`}>
        <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          <path d="M12 4v11M7 10l5 5 5-5M5 20h14" />
        </svg>
        Download
      </a>
    </span>
  )
}

/** Images ZERX created are private files: fetch a short-lived link for each. */
function ZerxImage({ id, alt }: { id: number; alt: string }) {
  const [src, setSrc] = React.useState<string | null>(null)
  const [failed, setFailed] = React.useState(false)
  React.useEffect(() => { filesApi.url(id).then(r => setSrc(r.url)).catch(() => setFailed(true)) }, [id])
  if (failed) return <span className={styles.imageNote}>(image unavailable)</span>
  if (!src) return <span className={styles.imageLoading} aria-label="Loading image" />
  return <ChatImage src={src} alt={alt} />
}

export interface AgentStep { id: number; label: string; detail: string; done: boolean }

interface Props {
  role: 'user' | 'assistant'
  content: string
  streaming?: boolean
  files?: string[]
  steps?: AgentStep[]
}

/** What the agent did before answering: one line per tool call, live while it runs. */
function Steps({ steps }: { steps: AgentStep[] }) {
  const running = steps.some(s => !s.done)
  return (
    <div className={styles.run}>
      <div className={styles.runHead}>
        <span className={running ? styles.runDotLive : styles.runDot} aria-hidden="true" />
        {running ? 'Working…' : `Worked through ${steps.length} step${steps.length === 1 ? '' : 's'}`}
      </div>
      <ol className={styles.steps} aria-label="What ZERX did">
        {steps.map(s => (
          <li key={s.id} className={s.done ? styles.stepDone : styles.stepRunning}>
            <span className={styles.stepIcon} aria-hidden="true">{s.done ? '✓' : ''}</span>
            <span className={styles.stepLabel}>{s.label}{s.done ? '' : '…'}</span>
            {s.detail && <span className={styles.stepDetail}>{s.detail}</span>}
          </li>
        ))}
      </ol>
    </div>
  )
}

export default function MessageBubble({ role, content, streaming, files, steps }: Props) {
  return (
    <div className={`${styles.wrapper} ${role === 'user' ? styles.user : styles.assistant}`}>
      <div className={styles.bubble}>
        {files && files.length > 0 && (
          <div className={styles.files}>{files.map(f => <span key={f} className={styles.file}>{f}</span>)}</div>
        )}
        {steps && steps.length > 0 && <Steps steps={steps} />}
        {role === 'assistant' ? (
          <div className={styles.markdown}>
            <ReactMarkdown
              remarkPlugins={[remarkGfm]}
              components={{
                img({ src, alt }: any) {
                  const m = /^\/zerx-file\/(\d+)$/.exec(src || '')
                  return m ? <ZerxImage id={Number(m[1])} alt={alt || ''} /> : <ChatImage src={src || ''} alt={alt || ''} />
                },
                code({ node, className, children, ...props }: any) {
                  const match = /language-(\w+)/.exec(className || '')
                  const isInline = !match
                  if (isInline) {
                    return <code className={className} {...props}>{children}</code>
                  }
                  return (
                    <SyntaxHighlighter
                      style={vscDarkPlus as any}
                      language={match[1]}
                      PreTag="div"
                    >
                      {String(children).replace(/\n$/, '')}
                    </SyntaxHighlighter>
                  )
                },
              }}
            >
              {content}
            </ReactMarkdown>
            {streaming && <span className={styles.cursor} />}
          </div>
        ) : (
          <p className={styles.userText}>{content}</p>
        )}
      </div>
    </div>
  )
}
