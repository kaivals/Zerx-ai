"""
Traces: one record per chat turn, step by step (memory, Gmail, model choice, each model attempt, the answer,
images, drafts), for the admin dashboard. Like Langfuse, but stored in our own database.

    trace = Trace(user_id, conv_id, message)
    with trace.step("Load memory") as s:
        mems = await memory.load(...); s["detail"] = f"{len(mems)} facts"
    ...
    await trace.save(output, error=None)

Saving never raises: a broken trace must not break a chat.
"""
from __future__ import annotations

import logging
import time
from contextlib import contextmanager
from datetime import datetime, timedelta

from sqlalchemy import delete

logger = logging.getLogger(__name__)
KEEP_DAYS = 14  # ponytail: old traces are deleted on save; move to a nightly job if saves get slow


class Trace:
    def __init__(self, user_id: int, conversation_id: int | None, message: str):
        self.t0, self.saved = time.monotonic(), False
        self.steps: list[dict] = []
        self.data = {"user_id": user_id, "conversation_id": conversation_id, "input": message[:4000],
                     "model_id": None, "provider": None, "task_type": None, "request_id": None,
                     "input_tokens": 0, "output_tokens": 0, "ttft_ms": None, "meta": {}}

    def ms(self, at: float | None = None) -> int:
        return int(((at or time.monotonic()) - self.t0) * 1000)

    def add(self, name: str, started: float, ok: bool = True, detail: str = "", kind: str = "step",
            ended: float | None = None) -> None:
        """A step that ran from `started` (time.monotonic()) until `ended` or now."""
        self.steps.append({"name": name, "kind": kind, "start_ms": self.ms(started),
                           "ms": int(((ended or time.monotonic()) - started) * 1000), "ok": ok, "detail": detail[:500]})

    @contextmanager
    def step(self, name: str, kind: str = "step"):
        s = {"detail": ""}
        started = time.monotonic()
        try:
            yield s
        except Exception as e:
            self.add(name, started, ok=False, detail=f"{type(e).__name__}: {e}", kind=kind)
            raise
        self.add(name, started, ok=s.get("ok", True), detail=s["detail"], kind=kind)

    async def save(self, output: str, error: str | None = None) -> None:
        from src.models.db import AsyncSessionLocal, Trace as Row
        self.saved = True
        try:
            async with AsyncSessionLocal() as db:
                db.add(Row(**self.data, output=output[:8000], error=(error or None) and error[:500],
                           status="error" if error else "ok", latency_ms=self.ms(), steps=self.steps))
                await db.execute(delete(Row).where(Row.created_at < datetime.utcnow() - timedelta(days=KEEP_DAYS)))
                await db.commit()
        except Exception as e:
            logger.warning("Couldn't save trace: %s", type(e).__name__)

    def save_if_unsaved(self, error: str) -> None:
        """For a stream the browser left: the request is being cancelled, so save in a separate task."""
        if not self.saved:
            import asyncio
            asyncio.get_running_loop().create_task(self.save("", error=error))
