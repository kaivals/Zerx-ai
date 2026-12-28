"""
Memory: what ZERX remembers about each user.
The model saves a fact by ending its reply with a hidden line `[[remember: fact]]`; MemoryFilter strips those
lines from what the user sees. Users can also add, read and delete memories themselves.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.auth.dependencies import get_current_user
from src.models.db import User, UserMemory, get_db

router = APIRouter(prefix="/memory", tags=["memory"])

MAX_MEMORIES = 100  # ponytail: past this, new facts are skipped; summarise/merge old ones if users hit it
MARK = "[[remember:"

INSTRUCTIONS = """

Memory: you remember things about this user across conversations. Use what you know naturally; don't recite it.
When the user tells you a lasting fact about themselves or a preference (name, language, work, family, likes,
how they want replies), or asks you to remember something, end your reply with one line per new fact, exactly:
[[remember: <the fact, short, in third person>]]
Never for passing details, secrets, passwords or payment details. The user doesn't see these lines."""


def system_block(memories: list[str]) -> str:
    known = "\n".join(f"- {m}" for m in memories) or "- (nothing yet)"
    return INSTRUCTIONS + "\n\nWhat you know about this user:\n" + known


SCHEDULE = "[[schedule:"
IMAGE = "[[image:"
EMAIL = "[[email:"
TOOL = "[[tool:"  # the agent asking for a tool (src/agent.py)


class MemoryFilter:
    """Removes hidden [[remember: …]] / [[schedule: …]] lines from a streamed reply and collects them."""
    MARKS = (MARK, SCHEDULE, IMAGE, EMAIL, TOOL)

    def __init__(self):
        self.buf, self.found = "", {m: [] for m in self.MARKS}

    @property
    def facts(self) -> list[str]:
        return self.found[MARK]

    @property
    def images(self) -> list[str]:
        return self.found[IMAGE]

    @property
    def tools(self) -> list[str]:
        return self.found[TOOL]

    @property
    def emails(self) -> list[str]:
        return self.found[EMAIL]

    @property
    def schedules(self) -> list[str]:
        return self.found[SCHEDULE]

    def feed(self, delta: str) -> str:
        self.buf += delta
        out = ""
        while True:
            low = self.buf.lower()
            hits = [(i, m) for m in self.MARKS if (i := low.find(m)) >= 0]
            if not hits:
                break
            i, mark = min(hits)
            out += self.buf[:i]
            j = self.buf.find("]]", i)
            if j < 0:
                self.buf = self.buf[i:]  # marker still arriving
                return out
            if value := self.buf[i + len(mark):j].strip():
                self.found[mark].append(value[:5000 if mark == EMAIL else 1000])
            self.buf = self.buf[j + 2:]
        # Hold back a tail that might be the start of a marker.
        low = self.buf.lower()
        keep = max((n for m in self.MARKS for n in range(min(len(m), len(low)), 0, -1) if m.startswith(low[-n:])),
                   default=0)
        out += self.buf[:len(self.buf) - keep]
        self.buf = self.buf[len(self.buf) - keep:]
        return out

    def finish(self) -> str:
        rest = "" if any(self.buf.lower().startswith(m) for m in self.MARKS) else self.buf  # unterminated marker
        self.buf = ""
        return rest


async def load(db: AsyncSession, user_id: int) -> list[str]:
    rows = await db.execute(select(UserMemory.content).where(UserMemory.user_id == user_id).order_by(UserMemory.id))
    return list(rows.scalars())


async def save(db: AsyncSession, user_id: int, facts: list[str]) -> list[str]:
    """Adds new facts (skipping duplicates); returns the ones saved. Caller commits."""
    existing = {m.lower() for m in await load(db, user_id)}
    room = MAX_MEMORIES - len(existing)
    saved = []
    for f in facts:
        f = " ".join(f.split())[:300]
        if f and f.lower() not in existing and len(saved) < room:
            existing.add(f.lower())
            saved.append(f)
            db.add(UserMemory(user_id=user_id, content=f))
    return saved


class MemoryIn(BaseModel):
    content: str = Field(min_length=1, max_length=300)


def _out(m: UserMemory) -> dict:
    return {"id": m.id, "content": m.content, "created_at": m.created_at.isoformat() if m.created_at else None}


@router.get("")
async def list_memories(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    rows = await db.execute(select(UserMemory).where(UserMemory.user_id == user.id).order_by(UserMemory.id.desc()))
    return [_out(m) for m in rows.scalars()]


@router.post("", status_code=201)
async def add_memory(body: MemoryIn, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    if not await save(db, user.id, [body.content]):
        count = (await db.execute(select(func.count()).where(UserMemory.user_id == user.id))).scalar_one()
        raise HTTPException(400, "Memory is full. Delete some first." if count >= MAX_MEMORIES
                            else "ZERX already remembers that.")
    await db.commit()
    m = (await db.execute(select(UserMemory).where(UserMemory.user_id == user.id)
                          .order_by(UserMemory.id.desc()).limit(1))).scalar_one()
    return _out(m)


@router.delete("/{memory_id}", status_code=204)
async def delete_memory(memory_id: int, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    r = await db.execute(delete(UserMemory).where(UserMemory.id == memory_id, UserMemory.user_id == user.id))
    if not r.rowcount:
        raise HTTPException(404, "Not found")
    await db.commit()


@router.delete("", status_code=204)
async def forget_everything(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    await db.execute(delete(UserMemory).where(UserMemory.user_id == user.id))
    await db.commit()
