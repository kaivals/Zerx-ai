"""
Agents and skills (src/skills.py).

GET    /api/agents                → agents and skills this user can use, plus the tool list
POST   /api/agents                → create an agent (shared=true: for everyone, admins only)
PUT    /api/agents/{id} · DELETE  → own agents; shared ones by admins
POST   /api/agents/generate       → draft an agent from one sentence (one model call; not saved)
POST   /api/skills · PUT/DELETE /api/skills/{id} → same rules for skills (built-ins: admins edit, never delete)
"""
from __future__ import annotations

import json
import logging
import re
import secrets

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.auth.dependencies import get_current_user
from src.models.db import Agent, Skill, User, get_db
from src.quota import fair_use
from src.skills import TOOLS, visible

logger = logging.getLogger(__name__)
router = APIRouter(tags=["agents"])


def _agent(a: Agent, me: User) -> dict:
    return {"id": a.id, "name": a.name, "icon": a.icon, "description": a.description, "instructions": a.instructions,
            "skills": a.skills, "builtin": a.builtin, "shared": a.owner_id is None,
            "can_edit": a.owner_id == me.id or (a.owner_id is None and me.role == "admin")}


def _skill(s: Skill, me: User) -> dict:
    return {"id": s.id, "slug": s.slug, "name": s.name, "description": s.description, "keywords": s.keywords,
            "instructions": s.instructions, "tools": s.tools, "builtin": s.builtin, "shared": s.owner_id is None,
            "can_edit": s.owner_id == me.id or (s.owner_id is None and me.role == "admin")}


@router.get("/agents")
async def list_all(db: AsyncSession = Depends(get_db), me: User = Depends(get_current_user)):
    from src.skills import seed
    if not (await db.execute(select(Skill.id).limit(1))).first():
        await seed(db)
        await db.commit()
    agents = (await db.execute(select(Agent).where(visible(Agent, me.id)).order_by(Agent.builtin.desc(), Agent.id))).scalars()
    skills = (await db.execute(select(Skill).where(visible(Skill, me.id)).order_by(Skill.builtin.desc(), Skill.id))).scalars()
    return {"agents": [_agent(a, me) for a in agents], "skills": [_skill(s, me) for s in skills], "tools": TOOLS}


class AgentIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    icon: str = Field(default="🤖", max_length=16)
    description: str = Field(default="", max_length=300)
    instructions: str = Field(default="", max_length=4000)
    skills: list[str] = Field(default_factory=list, max_length=20)
    shared: bool = False


async def _check_skills(db: AsyncSession, me: User, slugs: list[str]) -> list[str]:
    ok = set((await db.execute(select(Skill.slug).where(Skill.slug.in_(slugs), visible(Skill, me.id)))).scalars())
    if bad := [s for s in slugs if s not in ok]:
        raise HTTPException(400, f"Unknown skill: {', '.join(bad)}")
    return list(dict.fromkeys(slugs))


def _may_edit(row, me: User) -> None:
    if not (row.owner_id == me.id or (row.owner_id is None and me.role == "admin")):
        raise HTTPException(403, "You can't change this one.")


@router.post("/agents", status_code=201)
async def create_agent(body: AgentIn, db: AsyncSession = Depends(get_db), me: User = Depends(get_current_user)):
    if body.shared and me.role != "admin":
        raise HTTPException(403, "Only admins can share an agent with everyone.")
    a = Agent(owner_id=None if body.shared else me.id, name=body.name.strip(), icon=body.icon or "🤖",
              description=body.description, instructions=body.instructions,
              skills=await _check_skills(db, me, body.skills))
    db.add(a)
    await db.commit()
    return _agent(a, me)


async def _get(db: AsyncSession, model, row_id: int, me: User):
    row = (await db.execute(select(model).where(model.id == row_id, visible(model, me.id)))).scalar_one_or_none()
    if row is None:
        raise HTTPException(404, "Not found")
    return row


@router.put("/agents/{agent_id}")
async def update_agent(agent_id: int, body: AgentIn, db: AsyncSession = Depends(get_db), me: User = Depends(get_current_user)):
    a = await _get(db, Agent, agent_id, me)
    _may_edit(a, me)
    a.name, a.icon, a.description, a.instructions = body.name.strip(), body.icon or "🤖", body.description, body.instructions
    a.skills = await _check_skills(db, me, body.skills)
    await db.commit()
    return _agent(a, me)


@router.delete("/agents/{agent_id}", status_code=204)
async def delete_agent(agent_id: int, db: AsyncSession = Depends(get_db), me: User = Depends(get_current_user)):
    a = await _get(db, Agent, agent_id, me)
    _may_edit(a, me)
    await db.delete(a)  # its chats keep working as plain ZERX
    await db.commit()


class SkillIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    description: str = Field(min_length=1, max_length=300)
    keywords: str = Field(default="", max_length=500)
    instructions: str = Field(default="", max_length=4000)
    tools: list[str] = Field(default_factory=list)
    shared: bool = False


def _tools(tools: list[str]) -> list[str]:
    if bad := [t for t in tools if t not in TOOLS]:
        raise HTTPException(400, f"Unknown tool: {', '.join(bad)}")
    return list(dict.fromkeys(tools))


@router.post("/skills", status_code=201)
async def create_skill(body: SkillIn, db: AsyncSession = Depends(get_db), me: User = Depends(get_current_user)):
    if body.shared and me.role != "admin":
        raise HTTPException(403, "Only admins can share a skill with everyone.")
    slug = (re.sub(r"[^a-z0-9]+", "-", body.name.lower()).strip("-")[:40] or "skill") + "-" + secrets.token_hex(3)
    s = Skill(slug=slug, owner_id=None if body.shared else me.id, name=body.name.strip(), description=body.description,
              keywords=body.keywords, instructions=body.instructions, tools=_tools(body.tools))
    db.add(s)
    await db.commit()
    return _skill(s, me)


@router.put("/skills/{skill_id}")
async def update_skill(skill_id: int, body: SkillIn, db: AsyncSession = Depends(get_db), me: User = Depends(get_current_user)):
    s = await _get(db, Skill, skill_id, me)
    _may_edit(s, me)
    s.name, s.description, s.keywords, s.instructions = body.name.strip(), body.description, body.keywords, body.instructions
    s.tools = _tools(body.tools)
    await db.commit()
    return _skill(s, me)


@router.delete("/skills/{skill_id}", status_code=204)
async def delete_skill(skill_id: int, db: AsyncSession = Depends(get_db), me: User = Depends(get_current_user)):
    s = await _get(db, Skill, skill_id, me)
    _may_edit(s, me)
    if s.builtin:
        raise HTTPException(400, "Built-in skills can be edited but not deleted.")
    await db.delete(s)  # agents that listed it simply lose it
    await db.commit()


# ─── Auto-build ──────────────────────────────────────────────────────────────

class GenerateIn(BaseModel):
    description: str = Field(min_length=5, max_length=1000)


BUILDER = """You design assistants for the ZERX app. From the user's description, design ONE agent.
Reply with ONLY a JSON object, no other text:
{{"name": "<2-4 words>", "icon": "<one emoji>", "description": "<one sentence for the agent list>",
 "instructions": "<3-6 sentences: who the agent is, what it does, its tone, what it should never do>",
 "skills": [<slugs from the list below, only the ones it needs>]}}
Available skills (slug: what it does):
{skills}"""


def _json(text: str) -> dict:
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ValueError("no JSON")
    return json.loads(m.group(0))


@router.post("/agents/generate")
async def generate(body: GenerateIn, db: AsyncSession = Depends(get_db), me: User = Depends(get_current_user)):
    """A draft agent for the user to review and save. Uses one message of their allowance."""
    from src.router.model_router import route_and_complete
    try:
        await fair_use.check(db, me.id)
    except fair_use.LimitError as e:
        raise HTTPException(429 if e.user_level else 503, e.detail)
    skills = (await db.execute(select(Skill).where(visible(Skill, me.id)))).scalars().all()
    listing = "\n".join(f"- {s.slug}: {s.description}" for s in skills)
    try:
        r = await route_and_complete(conversation_messages=[], new_user_message=body.description, user_id=me.id,
                                     stream=False, system_extra="\n\n" + BUILDER.format(skills=listing))
        d = _json(r.content)
    except Exception as e:
        logger.warning("Agent auto-build failed: %s", type(e).__name__)
        raise HTTPException(502, "Couldn't design the agent just now. Try again, or rephrase the description.")
    known = {s.slug for s in skills}
    return {"name": str(d.get("name") or "My agent")[:60], "icon": str(d.get("icon") or "🤖")[:16],
            "description": str(d.get("description") or "")[:300], "instructions": str(d.get("instructions") or "")[:4000],
            "skills": [s for s in d.get("skills") or [] if s in known]}
