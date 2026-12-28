"""
Scheduled tasks: ZERX does something for a user at set times ("every day at 9:20, check…").
Created from the Tasks panel, or by the AI in chat with a hidden `[[schedule: … ]]` line.
A loop in the app runs due tasks every minute; POST /api/tasks/tick lets a free external cron wake a sleeping
server. Each run posts its result to the task's own conversation.
"""
from __future__ import annotations

import asyncio
import logging
import re
import secrets
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from src.auth.dependencies import get_current_user
from src.config.settings import settings
from src.models.db import AsyncSessionLocal, Conversation, Message, ScheduledTask, User, get_db

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/tasks", tags=["tasks"])

MAX_TASKS = 10          # per user; each run spends the user's AI quota
MIN_INTERVAL = 60       # minutes
HISTORY = 10            # earlier messages of the task's conversation sent with each run, so it can compare

INSTRUCTIONS = """

Scheduled tasks: you can do things for the user automatically at set times. When the user asks you to do something
later or regularly ("every day at 9", "every 4 hours", "tomorrow at 10"), confirm in one line and end your reply with:
[[schedule: <short title> | <first run, YYYY-MM-DD HH:MM, user's local time> | <once, hourly, every N hours, daily or weekly> | <exactly what to do each time>]]
Each run, you get that instruction and write a short report for the user. The user doesn't see the line itself.
The user's current local time is {now} ({tz})."""


def now_utc() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)  # the DB stores naive UTC


def zone(tz: str | None) -> str:
    try:
        ZoneInfo(tz or "UTC")
        return tz or "UTC"
    except (ZoneInfoNotFoundError, ValueError):
        return "UTC"


def system_block(tz: str | None) -> str:
    tz = zone(tz)
    return INSTRUCTIONS.format(now=datetime.now(ZoneInfo(tz)).strftime("%Y-%m-%d %H:%M (%A)"), tz=tz)


def parse_repeat(text: str) -> int | None:
    """'once' → None, 'daily' → 1440, 'every 4 hours' → 240. Raises ValueError for anything else."""
    t = text.strip().lower()
    named = {"once": None, "one time": None, "hourly": 60, "every hour": 60, "daily": 1440, "every day": 1440,
             "weekly": 10080, "every week": 10080}
    if t in named:
        return named[t]
    m = re.fullmatch(r"every (\d+) ?(minutes?|mins?|hours?|hrs?|days?)", t)
    if not m:
        raise ValueError(f"Unknown repeat: {text!r}. Use once, hourly, every N hours, daily or weekly.")
    n = int(m.group(1)) * {"m": 1, "h": 60, "d": 1440}[m.group(2)[0]]
    if n < MIN_INTERVAL:
        raise ValueError(f"Tasks can repeat at most every {MIN_INTERVAL} minutes.")
    return n


def to_utc(local: datetime, tz: str) -> datetime:
    return local.replace(tzinfo=ZoneInfo(tz)).astimezone(timezone.utc).replace(tzinfo=None)


async def create(db: AsyncSession, user_id: int, title: str, prompt: str, first_run_local: datetime,
                 repeat: str, tz: str | None) -> ScheduledTask:
    """Raises ValueError with a user-facing message. Caller commits."""
    tz = zone(tz)
    interval = parse_repeat(repeat)
    count = (await db.execute(select(func.count()).where(ScheduledTask.user_id == user_id))).scalar_one()
    if count >= MAX_TASKS:
        raise ValueError(f"You can have up to {MAX_TASKS} scheduled tasks. Delete one first.")
    next_run = to_utc(first_run_local, tz)
    now = now_utc()
    if next_run < now - timedelta(minutes=5):
        if interval is None:
            raise ValueError("That time has already passed.")
        while next_run < now:  # a repeating task with a past start begins at its next occurrence
            next_run += timedelta(minutes=interval)
    task = ScheduledTask(user_id=user_id, title=title.strip()[:120], prompt=prompt.strip()[:2000],
                         interval_minutes=interval, timezone=tz, next_run_at=max(next_run, now))
    db.add(task)
    await db.flush()
    wake()
    return task


async def create_from_marker(db: AsyncSession, user_id: int, raw: str, tz: str | None) -> ScheduledTask | None:
    """`title | YYYY-MM-DD HH:MM | repeat | prompt` from the model. Bad lines are ignored (logged)."""
    parts = [p.strip() for p in raw.split("|", 3)]
    try:
        if len(parts) != 4 or not parts[0] or not parts[3]:
            raise ValueError("needs 4 parts")
        when = datetime.strptime(parts[1].replace("T", " ")[:16], "%Y-%m-%d %H:%M")
        return await create(db, user_id, parts[0], parts[3], when, parts[2], tz)
    except ValueError as e:
        logger.info("Ignored a schedule line from the model for user %s: %s", user_id, e)
        return None


def out(t: ScheduledTask) -> dict:
    iso = lambda d: d.isoformat() + "Z" if d else None  # noqa: E731  (UTC, for the browser to localise)
    return {"id": t.id, "title": t.title, "prompt": t.prompt, "interval_minutes": t.interval_minutes,
            "timezone": t.timezone, "next_run_at": iso(t.next_run_at) if t.enabled else None, "enabled": t.enabled,
            "conversation_id": t.conversation_id, "last_run_at": iso(t.last_run_at), "last_status": t.last_status}


# ─── Running ─────────────────────────────────────────────────────────────────

async def _claim(db: AsyncSession, task: ScheduledTask) -> bool:
    """Moves next_run_at on, only if nobody else did first, so two workers never run the same task."""
    nxt = None
    if task.interval_minutes:
        nxt = task.next_run_at + timedelta(minutes=task.interval_minutes)
        while nxt <= now_utc():  # server was asleep: skip missed runs instead of running them all
            nxt += timedelta(minutes=task.interval_minutes)
    r = await db.execute(update(ScheduledTask)
                         .where(ScheduledTask.id == task.id, ScheduledTask.next_run_at == task.next_run_at)
                         .values(next_run_at=nxt, enabled=nxt is not None))
    await db.commit()
    return r.rowcount == 1


async def run_task(task_id: int) -> None:
    from src.api import memory
    from src.api.connections import personal_keys
    from src.quota import fair_use
    from src.router.model_router import route_and_complete

    async with AsyncSessionLocal() as db:
        task = await db.get(ScheduledTask, task_id)
        conv = await db.get(Conversation, task.conversation_id) if task.conversation_id else None
        if conv is None:
            conv = Conversation(user_id=task.user_id, title=f"⏰ {task.title}"[:60])
            db.add(conv)
            await db.flush()
            task.conversation_id = conv.id
        rows = await db.execute(select(Message).where(Message.conversation_id == conv.id)
                                .order_by(Message.id.desc()).limit(HISTORY))
        history = [{"role": m.role, "content": m.content} for m in reversed(rows.scalars().all())]
        own_keys = await personal_keys(db, task.user_id)
        mems = await memory.load(db, task.user_id)
        local = datetime.now(ZoneInfo(task.timezone)).strftime("%Y-%m-%d %H:%M")
        ask = (f"[Scheduled task \"{task.title}\", running automatically at {local} ({task.timezone}).]\n"
               f"{task.prompt}\nReport the result briefly. If you can't do part of it (for example, you can't "
               f"browse the web), say so plainly instead of guessing.")
        db.add(Message(conversation_id=conv.id, role="user", content=f"⏰ {task.title}"))
        status = "Done"
        try:
            if not own_keys:
                await fair_use.check(db, task.user_id)
            await db.commit()  # no transaction held open during the AI call
            reply = await route_and_complete(history, ask, task.user_id, own_keys=own_keys,
                                             system_extra=memory.system_block(mems))
            mf = memory.MemoryFilter()
            text = (mf.feed(reply.content) + mf.finish()).strip()  # tasks don't create tasks or memories
            db.add(Message(conversation_id=conv.id, role="assistant", content=text,
                           model_id=reply.model_id, provider=reply.provider))
        except Exception as e:  # LimitError, NoEligibleModelError, provider errors: keep the task, report it
            status = f"Skipped: {e}"[:300] if isinstance(e, fair_use.LimitError) else "Failed: no AI model could answer"
            logger.info("Task %s for user %s: %s", task.id, task.user_id, e)
            db.add(Message(conversation_id=conv.id, role="assistant",
                           content=f"I couldn't run this task this time. {status}"))
        task = await db.get(ScheduledTask, task_id)
        task.last_run_at, task.last_status = now_utc(), status
        conv.updated_at = now_utc()
        await db.commit()


async def run_due() -> int:
    async with AsyncSessionLocal() as db:
        due = (await db.execute(select(ScheduledTask).where(
            ScheduledTask.enabled, ScheduledTask.next_run_at <= now_utc()).limit(20))).scalars().all()
        claimed = [t.id for t in due if await _claim(db, t)]
    for tid in claimed:  # ponytail: one at a time; run them concurrently if many users share one server
        try:
            await run_task(tid)
        except Exception:
            logger.exception("Task %s crashed", tid)
    return len(claimed)


_wake = asyncio.Event()


def wake() -> None:
    """A task was added or resumed: recompute when the loop next needs to look."""
    _wake.set()


async def run_tasks_forever() -> None:
    """Sleeps until the next task is due (or a task changes), at most zerx_task_check_seconds, so the
    database is not queried every minute: Neon's free compute can then scale to zero between checks."""
    while True:
        delay = settings.zerx_task_check_seconds
        try:
            await run_due()
            async with AsyncSessionLocal() as db:
                nxt = (await db.execute(select(func.min(ScheduledTask.next_run_at))
                                        .where(ScheduledTask.enabled))).scalar_one()
            if nxt:
                delay = min(delay, max(5.0, (nxt - now_utc()).total_seconds()))
        except Exception:
            logger.exception("Scheduled task loop error")
        _wake.clear()
        try:
            await asyncio.wait_for(_wake.wait(), delay)
        except asyncio.TimeoutError:
            pass


# ─── API ─────────────────────────────────────────────────────────────────────

class TaskIn(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    prompt: str = Field(min_length=1, max_length=2000)
    first_run: datetime                      # user's local time, no timezone
    repeat: str = Field(max_length=40)
    timezone: str | None = Field(default=None, max_length=64)


class TaskPatch(BaseModel):
    enabled: bool


async def _mine(db: AsyncSession, user_id: int, task_id: int) -> ScheduledTask:
    t = await db.get(ScheduledTask, task_id)
    if not t or t.user_id != user_id:
        raise HTTPException(404, "Task not found")
    return t


@router.get("")
async def list_tasks(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    rows = await db.execute(select(ScheduledTask).where(ScheduledTask.user_id == user.id)
                            .order_by(ScheduledTask.enabled.desc(), ScheduledTask.next_run_at, ScheduledTask.id))
    return [out(t) for t in rows.scalars()]


@router.post("", status_code=201)
async def add_task(body: TaskIn, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    try:
        t = await create(db, user.id, body.title, body.prompt, body.first_run.replace(tzinfo=None), body.repeat,
                         body.timezone)
    except ValueError as e:
        raise HTTPException(400, str(e))
    await db.commit()
    return out(t)


@router.patch("/{task_id}")
async def pause_or_resume(task_id: int, body: TaskPatch, db: AsyncSession = Depends(get_db),
                          user: User = Depends(get_current_user)):
    t = await _mine(db, user.id, task_id)
    if body.enabled and not t.enabled:
        if not t.interval_minutes and (t.next_run_at is None or t.next_run_at < now_utc()):
            raise HTTPException(400, "This one-time task already ran. Create a new one.")
        while t.next_run_at < now_utc():
            t.next_run_at += timedelta(minutes=t.interval_minutes)
    t.enabled = body.enabled
    await db.commit()
    wake()
    return out(t)


@router.delete("/{task_id}", status_code=204)
async def delete_task(task_id: int, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    await db.delete(await _mine(db, user.id, task_id))
    await db.commit()


@router.post("/{task_id}/run")
async def run_now(task_id: int, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    t = await _mine(db, user.id, task_id)
    await db.commit()
    await run_task(t.id)
    await db.refresh(t)
    return out(t)


@router.post("/tick")
async def tick(x_cron_secret: str = Header(default="")):
    """For a free external cron to wake a sleeping server and run due tasks."""
    if not settings.zerx_cron_secret or not secrets.compare_digest(x_cron_secret, settings.zerx_cron_secret):
        raise HTTPException(403, "Forbidden")
    return {"ran": await run_due()}
