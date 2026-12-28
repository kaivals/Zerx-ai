"""
Postgres persistence for the model registry.

Postgres is the source of truth. The in-memory registry is what the router
reads (synchronously, per request); it is reloaded from the DB every discovery
cycle so admin changes made on any server reach every server within one cycle.
"""
from __future__ import annotations

import logging
from dataclasses import fields as dc_fields
from datetime import datetime, timezone

from sqlalchemy import select

from src.models.db import AsyncSessionLocal, ModelRecord
from src.registry import model_registry as reg
from src.registry.model_registry import FreeStatus, ModelEntry, ModelStatus

logger = logging.getLogger(__name__)

_COLUMNS = {c.name for c in ModelRecord.__table__.columns} - {"last_seen_at", "updated_at"}
ADMIN_FIELDS = {"status", "free_status", "routing_weight", "priority", "admin_notes"}


def _to_row(e: ModelEntry) -> dict:
    row = {f.name: getattr(e, f.name) for f in dc_fields(e) if f.name in _COLUMNS}
    row["status"], row["free_status"] = e.status.value, e.free_status.value
    return row


def _to_entry(r: ModelRecord) -> ModelEntry:
    kw = {c: getattr(r, c) for c in _COLUMNS}
    kw["status"], kw["free_status"] = ModelStatus(r.status), FreeStatus(r.free_status)
    return ModelEntry(**kw)


async def reload() -> int:
    async with AsyncSessionLocal() as db:
        rows = (await db.execute(select(ModelRecord))).scalars().all()
    reg.replace_all([_to_entry(r) for r in rows])
    return len(rows)


async def init_registry() -> None:
    """Insert seed models the DB doesn't have yet (never overwrites), then load everything."""
    async with AsyncSessionLocal() as db:
        existing = set((await db.execute(select(ModelRecord.id))).scalars().all())
        new = [e for e in reg.seed_entries() if e.id not in existing]
        db.add_all(ModelRecord(**_to_row(e)) for e in new)
        await db.commit()
    n = await reload()
    eligible = sum(m.is_eligible_for_routing for m in reg.get_all_models())
    logger.info("Registry: %d models in DB (%d seeded now), %d eligible for routing", n, len(new), eligible)


async def persist(entries: list[ModelEntry]) -> None:
    """Upsert entries; stamp last_seen_at on those the last discovery found available."""
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    async with AsyncSessionLocal() as db:
        for e in entries:
            row = ModelRecord(**_to_row(e))
            if e.available:
                row.last_seen_at = now
            await db.merge(row)
        await db.commit()


async def update_model(model_id: str, changes: dict) -> ModelEntry | None:
    """Admin edit: write to the DB first (source of truth), then mirror into memory."""
    bad = set(changes) - ADMIN_FIELDS
    if bad:
        raise ValueError(f"Not editable: {sorted(bad)}")
    async with AsyncSessionLocal() as db:
        row = await db.get(ModelRecord, model_id)
        if row is None:
            return None
        for k, v in changes.items():
            setattr(row, k, v.value if hasattr(v, "value") else v)
        await db.commit()
        await db.refresh(row)
    entry = _to_entry(row)
    reg._registry[entry.id] = entry
    return entry
