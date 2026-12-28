import React from 'react'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { Prism as SyntaxHighlighter } from 'react-syntax-highlighter'
import { vscDarkPlus } from 'react-syntax-highlighter/dist/esm/styles/prism'
import styles from './MessageBubble.module.css'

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
