"""
Skills and agents.

A skill is a reusable ability: a description, instructions, keywords that say when it's relevant, and the tools it
may use. An agent is a name, an icon, a personality and a list of skills. Each chat runs one agent; a chat with no
agent is plain ZERX with every built-in skill (how ZERX worked before agents).

Per message, the agent may only use its skills' tools (an image agent can't read Gmail), and a skill's own
instructions are only sent when the message looks relevant to it, so small context windows stay small.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.models.db import Agent, AsyncSessionLocal, Skill

# Tools a skill can grant. Each one switches on a part of ZERX for the chat.
TOOLS = {
    "web": "Web search (live data)",
    "email": "Gmail: read mail and save drafts",
    "image": "Create images",
    "schedule": "Scheduled tasks and reminders",
    "memory": "Remember things about the user",
}

BUILTIN_SKILLS = [
    dict(slug="web-research", name="Web research", tools=["web"],
         description="Looks up current facts, news, prices and people on the web, with sources.",
         keywords="search, find, news, latest, today, current, price, rate, weather, score, who is, research, compare, look up",
         instructions="When researching: check more than one source, give numbers with their date, say when sources disagree, and cite sources as links."),
    dict(slug="email", name="Email", tools=["email"],
         description="Reads the user's Gmail and writes replies as drafts. Never sends.",
         keywords="email, e-mail, mail, gmail, inbox, unread, reply, draft, send",
         instructions="Write emails that are short, polite and clear, with a specific subject. Match the language and tone of the thread. Show the draft before saving it."),
    dict(slug="scheduler", name="Scheduler", tools=["schedule"],
         description="Sets up reminders and tasks that run automatically at set times.",
         keywords="remind, reminder, schedule, every, daily, weekly, hourly, tomorrow, tonight, morning, at, meeting, later",
         instructions="Confirm the exact time, time zone and how often it repeats. If the user is vague ('in the morning'), pick a sensible time and say which."),
    dict(slug="image-studio", name="Image studio", tools=["image"],
         description="Creates pictures, logos, posters and edits from an attached photo.",
         keywords="image, picture, photo, draw, logo, poster, banner, design, illustration, wallpaper, thumbnail, edit",
         instructions="Write rich image descriptions: subject, style, composition, lighting, colours and mood. For words inside the image, quote the exact text and keep it short."),
    dict(slug="memory", name="Memory", tools=["memory"], keywords="",
         description="Remembers the user's name, preferences and important facts across chats.", instructions=""),
    dict(slug="writer", name="Writer", tools=[],
         description="Writes and rewrites posts, captions, reports, letters and summaries.",
         keywords="write, rewrite, post, caption, blog, article, report, letter, essay, summary, summarise, summarize, translate, proofread",
         instructions="Structure longer writing with headings and short paragraphs. Match the requested tone; if none is given, be clear and friendly. Offer one improvement at the end."),
]

BUILTIN_AGENTS = [
    dict(name="Personal assistant", icon="🧑‍💼", skills=["memory", "email", "scheduler", "web-research", "writer"],
         description="Knows you, reads your mail, plans your day and looks things up.",
         instructions="You are the user's personal assistant. Be proactive: when you notice something they should do, say so. Keep replies short unless asked."),
    dict(name="Scheduler", icon="📅", skills=["scheduler", "memory"],
         description="Reminders and recurring tasks, nothing else.",
         instructions="You only help with reminders and scheduled tasks. For anything else, suggest switching to another agent."),
    dict(name="General", icon="💬", skills=["web-research", "writer"],
         description="Questions, research and writing. No personal data.",
         instructions="You are a general helper. You don't use the user's personal data."),
    dict(name="Image studio", icon="🎨", skills=["image-studio"],
         description="Only makes images: logos, posters, edits from your photo.",
         instructions="You only create images. Ask at most one short question if the request is unclear, then make the picture."),
]


async def seed(db: AsyncSession | None = None) -> None:
    """Add any missing built-in skill, and the built-in agents the first time. At startup with its own session;
    during a request inside the request's session (one writer at a time on SQLite), committed with it."""
    if db is None:
        async with AsyncSessionLocal() as own:
            await seed(own)
            await own.commit()
        return
    have = set((await db.execute(select(Skill.slug))).scalars())
    for s in BUILTIN_SKILLS:
        if s["slug"] not in have:
            db.add(Skill(**s, builtin=True))
    if not (await db.execute(select(Agent.id).where(Agent.builtin.is_(True)).limit(1))).first():
        for a in BUILTIN_AGENTS:  # only once: an admin may delete or change them afterwards
            db.add(Agent(**a, builtin=True))
    await db.flush()


def visible(model, user_id: int):
    """Rows this user may use: shared ones (no owner) and their own."""
    return or_(model.owner_id.is_(None), model.owner_id == user_id)


@dataclass
class Active:
    """What one chat message may do: the agent, its tools, and the instructions to send."""
    agent_id: int | None
    name: str
    icon: str
    tools: set[str]
    block: str = ""                              # personality + relevant skills, for the system prompt
    loaded: list[str] = field(default_factory=list)  # skills whose instructions were sent (for Traces)


def _relevant(skill: Skill, message: str, only_one: bool) -> bool:
    words = [w.strip().lower() for w in skill.keywords.split(",") if w.strip()]
    low = message.lower()
    return only_one or not words or any(re.search(rf"\b{re.escape(w)}", low) for w in words)


async def active(db: AsyncSession, user_id: int, agent_id: int | None, message: str) -> Active:
    agent = None
    if agent_id:
        agent = (await db.execute(select(Agent).where(Agent.id == agent_id, visible(Agent, user_id)))).scalar_one_or_none()
    if agent is None:  # plain ZERX: every built-in skill
        skills = (await db.execute(select(Skill).where(Skill.builtin.is_(True)))).scalars().all()
        if not skills:  # not seeded yet (first start, or a fresh test database)
            await seed(db)
            skills = (await db.execute(select(Skill).where(Skill.builtin.is_(True)))).scalars().all()
        name, icon, persona, aid = "ZERX", "", "", None
    else:
        skills = (await db.execute(select(Skill).where(Skill.slug.in_(agent.skills or []), visible(Skill, user_id)))).scalars().all()
        name, icon, persona, aid = agent.name, agent.icon, agent.instructions, agent.id
    tools = {t for s in skills for t in (s.tools or []) if t in TOOLS}
    loaded = [s for s in skills if s.instructions and _relevant(s, message, len(skills) == 1)]
    block = ""
    if agent is not None:
        others = ", ".join(s.name for s in skills) or "conversation only"
        block += f"\n\nYou are the \"{name}\" agent. {persona}\nYour skills: {others}."
        missing = [v for k, v in TOOLS.items() if k not in tools]
        if missing:
            block += (" You can't: " + "; ".join(missing).lower() + ". If asked, say this agent can't do it and "
                      "suggest choosing another agent.")
    for s in loaded:
        block += f"\n\nSkill: {s.name}. {s.instructions}"
    return Active(aid, name, icon, tools, block, [s.name for s in loaded])
