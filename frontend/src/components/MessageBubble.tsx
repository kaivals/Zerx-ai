import React from 'react'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { Prism as SyntaxHighlighter } from 'react-syntax-highlighter'
import { vscDarkPlus } from 'react-syntax-highlighter/dist/esm/styles/prism'
import styles from './MessageBubble.module.css'
import { files as filesApi } from '../utils/api'

/** Images ZERX created are private files: fetch a short-lived link for each. */
function ZerxImage({ id, alt }: { id: number; alt: string }) {
  const [src, setSrc] = React.useState<string | null>(null)
  const [failed, setFailed] = React.useState(false)
  React.useEffect(() => { filesApi.url(id).then(r => setSrc(r.url)).catch(() => setFailed(true)) }, [id])
  if (failed) return <span className={styles.imageNote}>(image unavailable)</span>
  if (!src) return <span className={styles.imageLoading} aria-label="Loading image" />
  return <a href={src} target="_blank" rel="noreferrer"><img className={styles.image} src={src} alt={alt} loading="lazy" /></a>
}

interface Props {
  role: 'user' | 'assistant'
  content: string
  streaming?: boolean
  files?: string[]
}

export default function MessageBubble({ role, content, streaming, files }: Props) {
  return (
    <div className={`${styles.wrapper} ${role === 'user' ? styles.user : styles.assistant}`}>
      <div className={styles.avatar}>
        {role === 'user' ? '👤' : '⚡'}
      </div>

      <div className={styles.bubble}>
        {files && files.length > 0 && (
          <div className={styles.files}>{files.map(f => <span key={f} className={styles.file}>📎 {f}</span>)}</div>
        )}
        {role === 'assistant' ? (
          <div className={styles.markdown}>
            <ReactMarkdown
              remarkPlugins={[remarkGfm]}
              components={{
                img({ src, alt }: any) {
                  const m = /^\/zerx-file\/(\d+)$/.exec(src || '')
                  return m ? <ZerxImage id={Number(m[1])} alt={alt || ''} /> : <img src={src} alt={alt || ''} loading="lazy" />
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
