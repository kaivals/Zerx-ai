import React from 'react'
import { MyUsage } from '../utils/api'
import styles from './UsageMeter.module.css'

/** Today's free messages left, counting down from 100%. Own OpenRouter account first, else ZERX's shared limit. */
export default function UsageMeter({ usage }: { usage: MyUsage | null }) {
  if (!usage) return null
  const own = usage.own_today
  const limit = own ? own.limit : usage.requests_today_limit
  if (!limit) return null // no daily limit configured
  const left = own ? own.remaining : Math.max(0, limit - usage.requests_today)
  const pct = Math.round((left / limit) * 100)
  const level = pct <= 10 ? styles.low : pct <= 30 ? styles.mid : ''
  const resets = own ? 'resets daily' : `resets ${new Date(usage.daily_reset_at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}`
  return (
    <div className={styles.meter} title={own ? 'Free messages left today on your own OpenRouter account' : 'Free messages left today on ZERX'}>
      <div className={styles.row}>
        <span>{own ? 'Your OpenRouter' : 'Free messages'} · <strong>{pct}% left</strong></span>
        <span>{left} of {limit} today · {resets}</span>
      </div>
      <div className={styles.track} role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={pct}
        aria-label="Free messages left today">
        <div className={`${styles.fill} ${level}`} style={{ width: `${pct}%` }} />
      </div>
    </div>
  )
}
