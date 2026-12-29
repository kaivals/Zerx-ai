import React, { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { tokens, ApiToken, TOKEN_SCOPES } from '../utils/api'
import styles from './TokensPage.module.css'

// Backend stores naive UTC timestamps.
const fmt = (iso: string | null) => (iso ? new Date(iso + 'Z').toLocaleDateString() : '—')

function example(token: string, scopes: string[]): string {
  const auth = `-H "Authorization: Bearer ${token.slice(0, 16)}…"`
  if (scopes.includes('search') && !scopes.includes('chat')) {
    return `curl -X POST ${location.origin}/api/owl/search \\\n  ${auth} \\\n  -H "Content-Type: application/json" \\\n  -d '{"query": "gold price today", "include_answer": true}'`
  }
  if (scopes.includes('chat')) {
    return `curl -X POST ${location.origin}/api/chat/send \\\n  ${auth} \\\n  -H "Content-Type: application/json" \\\n  -d '{"message": "Hello"}'`
  }
  const path = scopes.includes('files') ? '/api/files/list' : '/api/usage/me'
  return `curl ${location.origin}${path} \\\n  ${auth}`
}

export default function TokensPage() {
  const [list, setList] = useState<ApiToken[]>([])
  const [revealed, setRevealed] = useState<{ name: string; value: string; scopes: string[] } | null>(null)
  const [copied, setCopied] = useState(false)
  const [error, setError] = useState('')
  const [name, setName] = useState('')
  const [scopes, setScopes] = useState<string[]>([...TOKEN_SCOPES])
  const [days, setDays] = useState(90)
  const [busy, setBusy] = useState(false)

  const load = () => tokens.list().then(setList).catch(e => setError(e.message))
  useEffect(() => { load() }, [])

  async function run(action: () => Promise<{ token: ApiToken; api_token: string } | void>) {
    setBusy(true)
    setError('')
    setCopied(false)
    try {
      const res = await action()
      if (res) setRevealed({ name: res.token.name, value: res.api_token, scopes: res.token.scopes })
      await load()
    } catch (e: any) {
      setError(e.message || 'Request failed')
    } finally {
      setBusy(false)
    }
  }

  function create(e: React.FormEvent) {
    e.preventDefault()
    run(async () => {
      const res = await tokens.create(name.trim(), scopes, days)
      setName('')
      return res
    })
  }

  function toggleScope(s: string) {
    setScopes(prev => (prev.includes(s) ? prev.filter(x => x !== s) : [...prev, s]))
  }

  async function copy() {
    if (!revealed) return
    await navigator.clipboard.writeText(revealed.value)
    setCopied(true)
  }

  return (
    <div className={styles.page}>
      <div className={styles.container}>
        <Link to="/" className={styles.back}>← Back to chat</Link>
        <h1 className={styles.title}>API tokens</h1>
        <p className={styles.lead}>
          Tokens let your own scripts and apps call ZERX as you. The web app doesn't need one, and you
          never need API keys from AI providers.
        </p>

        {error && <p className={styles.error}>{error}</p>}

        {revealed && (
          <div className={styles.reveal} role="status">
            <strong>New value for “{revealed.name}”.</strong> Copy it now. It won't be shown again.
            <div className={styles.revealRow}>
              <code className={styles.code}>{revealed.value}</code>
              <button className={styles.btn} onClick={copy}>{copied ? 'Copied' : 'Copy'}</button>
            </div>
            <pre className={styles.example}>{example(revealed.value, revealed.scopes)}</pre>
          </div>
        )}

        <table className={styles.table}>
          <thead>
            <tr><th>Name</th><th>Token</th><th>Scopes</th><th>Expires</th><th>Last used</th><th /></tr>
          </thead>
          <tbody>
            {list.length === 0 && <tr><td colSpan={6} className={styles.muted}>No active tokens</td></tr>}
            {list.map(t => (
              <tr key={t.id}>
                <td>{t.name}</td>
                <td><code>{t.token_prefix}…</code></td>
                <td>{t.scopes.join(', ')}</td>
                <td>{fmt(t.expires_at)}</td>
                <td>{fmt(t.last_used_at)}</td>
                <td className={styles.actions}>
                  <button className={styles.linkBtn} disabled={busy}
                    title="Replace with a new value; the old one stops working"
                    onClick={() => confirm(`Regenerate "${t.name}"? The current value stops working immediately.`) && run(() => tokens.regenerate(t.id))}>
                    Regenerate
                  </button>
                  <button className={`${styles.linkBtn} ${styles.danger}`} disabled={busy}
                    onClick={() => confirm(`Revoke "${t.name}"? Apps using it will stop working.`) && run(() => tokens.revoke(t.id))}>
                    Revoke
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>

        <form className={styles.form} onSubmit={create}>
          <h2 className={styles.subtitle}>Create a token</h2>
          <label className={styles.field}>
            Name
            <input className={styles.input} value={name} onChange={e => setName(e.target.value)}
              placeholder="e.g. Laptop script" maxLength={100} required />
          </label>
          <fieldset className={styles.field}>
            <legend>Scopes</legend>
            {TOKEN_SCOPES.map(s => (
              <label key={s} className={styles.check}>
                <input type="checkbox" checked={scopes.includes(s)} onChange={() => toggleScope(s)} /> {s}
              </label>
            ))}
          </fieldset>
          <label className={styles.field}>
            Expires after
            <select className={styles.input} value={days} onChange={e => setDays(Number(e.target.value))}>
              <option value={30}>30 days</option>
              <option value={90}>90 days</option>
              <option value={365}>1 year</option>
            </select>
          </label>
          <button className={styles.btn} disabled={busy || !name.trim() || scopes.length === 0}>Create token</button>
        </form>
      </div>
    </div>
  )
}
