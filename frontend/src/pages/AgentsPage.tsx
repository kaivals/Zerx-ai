import { useEffect, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { agentsApi, AgentDef, AgentIn, SkillDef, SkillIn } from '../utils/api'
import { useAuth } from '../hooks/useAuth'
import s from './LimitsPage.module.css'
import a from './AgentsPage.module.css'

const NEW_AGENT: AgentIn = { name: '', icon: '🤖', description: '', instructions: '', skills: [] }
const NEW_SKILL: SkillIn = { name: '', description: '', keywords: '', instructions: '', tools: [] }

/** Agents (made of skills) and the skills themselves. "Describe it" builds an agent from one sentence. */
export default function AgentsPage() {
  const { user } = useAuth()
  const navigate = useNavigate()
  const [agents, setAgents] = useState<AgentDef[]>([])
  const [skills, setSkills] = useState<SkillDef[]>([])
  const [tools, setTools] = useState<Record<string, string>>({})
  const [agent, setAgent] = useState<(AgentIn & { id?: number }) | null>(null)   // open agent editor
  const [skill, setSkill] = useState<(SkillIn & { id?: number }) | null>(null)   // open skill editor
  const [idea, setIdea] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const isAdmin = user?.role === 'admin'

  const load = () => agentsApi.list().then(r => { setAgents(r.agents); setSkills(r.skills); setTools(r.tools) }).catch(e => setError(e.message))
  useEffect(() => { load() }, [])

  async function run(fn: () => Promise<unknown>) {
    setBusy(true); setError('')
    try { await fn() } catch (e: any) { setError(e.message) } finally { setBusy(false) }
  }
  const build = () => run(async () => setAgent(await agentsApi.generate(idea)))
  const saveAgent = () => run(async () => {
    const { id, ...body } = agent!
    id ? await agentsApi.update(id, body) : await agentsApi.create(body)
    setAgent(null); setIdea(''); await load()
  })
  const saveSkill = () => run(async () => {
    const { id, ...body } = skill!
    id ? await agentsApi.updateSkill(id, body) : await agentsApi.createSkill(body)
    setSkill(null); await load()
  })
  const toggle = (list: string[], v: string) => list.includes(v) ? list.filter(x => x !== v) : [...list, v]
  const chatWith = (id: number) => { localStorage.setItem('zerx:agent', String(id)); navigate('/') }

  return (
    <div className={s.page}>
      <div className={s.wide}>
        <Link to="/" className={s.back}>← Back to chat</Link>
        <header className={s.header}>
          <h1 className={s.title}>Agents</h1>
          <p className={s.lead}>An agent is a set of skills with its own personality. Each chat runs one agent and can only use its skills' tools.</p>
        </header>
        {error && <p className={s.error}>{error}</p>}

        <section className={s.card}>
          <h2 className={s.group}>✨ Create an agent from a description</h2>
          <textarea className={a.area} rows={3} value={idea} onChange={e => setIdea(e.target.value)} maxLength={1000}
            placeholder="e.g. An agent that finds Ahmedabad job openings every morning and drafts applications" />
          <div className={a.actions}>
            <button className={a.primary} disabled={busy || idea.trim().length < 5} onClick={build}>{busy && !agent ? 'Designing…' : 'Build it'}</button>
            <button className={a.secondary} onClick={() => setAgent({ ...NEW_AGENT })}>Or set it up yourself</button>
          </div>
          <p className={s.muted}>ZERX drafts the name, instructions and skills. You review before saving. Uses 1 message.</p>
        </section>

        <div className={a.grid}>
          {agents.map(x => (
            <article key={x.id} className={a.agent}>
              <div className={a.top}><span className={a.icon}>{x.icon}</span><strong>{x.name}</strong>
                <span className={a.badge}>{x.shared ? (x.builtin ? 'Built-in' : 'Shared') : 'Yours'}</span></div>
              <p className={a.desc}>{x.description}</p>
              <div className={a.chips}>{x.skills.map(k => <span key={k} className={a.chip}>{skills.find(z => z.slug === k)?.name ?? k}</span>)}</div>
              <div className={a.actions}>
                <button className={a.primary} onClick={() => chatWith(x.id)}>Chat</button>
                {x.can_edit && <button className={a.secondary} onClick={() => setAgent({ id: x.id, name: x.name, icon: x.icon, description: x.description, instructions: x.instructions, skills: x.skills })}>Edit</button>}
                {x.can_edit && <button className={a.danger} onClick={() => confirm(`Delete the agent "${x.name}"? Its chats keep working as plain ZERX.`) && run(async () => { await agentsApi.remove(x.id); await load() })}>Delete</button>}
              </div>
            </article>
          ))}
        </div>

        <header className={s.header}>
          <h2 className={s.title} style={{ fontSize: '1.3rem' }}>Skills</h2>
          <p className={s.lead}>Building blocks for agents. A skill's instructions are only sent when a message matches its keywords, so replies stay focused.</p>
        </header>
        <section className={s.card}>
          {skills.map(k => (
            <div key={k.id} className={s.row}>
              <span className={s.label}><strong>{k.name}</strong><span className={s.help}>{k.description}</span>
                <span className={a.chips}>{k.tools.map(t => <span key={t} className={a.chip}>{tools[t] ?? t}</span>)}</span></span>
              <span className={a.actions}>
                {k.can_edit && <button className={a.secondary} onClick={() => setSkill({ id: k.id, name: k.name, description: k.description, keywords: k.keywords, instructions: k.instructions, tools: k.tools })}>Edit</button>}
                {k.can_edit && !k.builtin && <button className={a.danger} onClick={() => confirm(`Delete the skill "${k.name}"?`) && run(async () => { await agentsApi.removeSkill(k.id); await load() })}>Delete</button>}
              </span>
            </div>
          ))}
          <div className={a.actions} style={{ padding: '0.8rem 0' }}><button className={a.secondary} onClick={() => setSkill({ ...NEW_SKILL })}>＋ New skill</button></div>
        </section>
      </div>

      {agent && (
        <div className={a.backdrop} onClick={() => setAgent(null)}>
          <div className={a.modal} role="dialog" aria-label="Agent" onClick={e => e.stopPropagation()}>
            <h2>{agent.id ? 'Edit agent' : 'New agent'}</h2>
            <div className={a.two}>
              <label className={a.field} style={{ width: 80 }}>Icon<input value={agent.icon} maxLength={16} onChange={e => setAgent({ ...agent, icon: e.target.value })} /></label>
              <label className={a.field} style={{ flex: 1 }}>Name<input value={agent.name} maxLength={60} onChange={e => setAgent({ ...agent, name: e.target.value })} /></label>
            </div>
            <label className={a.field}>Short description<input value={agent.description} maxLength={300} onChange={e => setAgent({ ...agent, description: e.target.value })} /></label>
            <label className={a.field}>Instructions (who it is, how it behaves)<textarea rows={5} value={agent.instructions} maxLength={4000} onChange={e => setAgent({ ...agent, instructions: e.target.value })} /></label>
            <fieldset className={a.field}><legend>Skills</legend>
              {skills.map(k => (
                <label key={k.slug} className={a.check}><input type="checkbox" checked={agent.skills.includes(k.slug)} onChange={() => setAgent({ ...agent, skills: toggle(agent.skills, k.slug) })} />
                  <span><strong>{k.name}</strong> <small>{k.description}</small></span></label>
              ))}
            </fieldset>
            {isAdmin && !agent.id && <label className={a.check}><input type="checkbox" checked={!!agent.shared} onChange={e => setAgent({ ...agent, shared: e.target.checked })} /> Share with everyone</label>}
            <div className={a.actions}>
              <button className={a.primary} disabled={busy || !agent.name.trim()} onClick={saveAgent}>Save agent</button>
              <button className={a.secondary} onClick={() => setAgent(null)}>Cancel</button>
            </div>
          </div>
        </div>
      )}

      {skill && (
        <div className={a.backdrop} onClick={() => setSkill(null)}>
          <div className={a.modal} role="dialog" aria-label="Skill" onClick={e => e.stopPropagation()}>
            <h2>{skill.id ? 'Edit skill' : 'New skill'}</h2>
            <label className={a.field}>Name<input value={skill.name} maxLength={60} onChange={e => setSkill({ ...skill, name: e.target.value })} /></label>
            <label className={a.field}>What it does (one line)<input value={skill.description} maxLength={300} onChange={e => setSkill({ ...skill, description: e.target.value })} /></label>
            <label className={a.field}>Keywords: when to use it (comma separated; empty = always)<input value={skill.keywords} maxLength={500} onChange={e => setSkill({ ...skill, keywords: e.target.value })} /></label>
            <label className={a.field}>Instructions<textarea rows={5} value={skill.instructions} maxLength={4000} onChange={e => setSkill({ ...skill, instructions: e.target.value })} /></label>
            <fieldset className={a.field}><legend>Tools it may use</legend>
              {Object.entries(tools).map(([k, v]) => (
                <label key={k} className={a.check}><input type="checkbox" checked={skill.tools.includes(k)} onChange={() => setSkill({ ...skill, tools: toggle(skill.tools, k) })} /> {v}</label>
              ))}
            </fieldset>
            {isAdmin && !skill.id && <label className={a.check}><input type="checkbox" checked={!!skill.shared} onChange={e => setSkill({ ...skill, shared: e.target.checked })} /> Share with everyone</label>}
            <div className={a.actions}>
              <button className={a.primary} disabled={busy || !skill.name.trim() || !skill.description.trim()} onClick={saveSkill}>Save skill</button>
              <button className={a.secondary} onClick={() => setSkill(null)}>Cancel</button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
