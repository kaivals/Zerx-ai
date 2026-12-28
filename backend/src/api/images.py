"""
Image creation with Cloudflare Workers AI (FLUX.1 schnell), on the platform owner's free daily allowance.
The chat model asks for one with a hidden `[[image: prompt]]` line; the picture is saved to R2 as an attachment
of the conversation and shown in the reply as ![…](/zerx-file/<id>).
"""
from __future__ import annotations

import base64
import logging
from datetime import datetime, timezone

import httpx
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.config.settings import settings
from src.models.db import Attachment
from src.storage.r2_storage import r2_storage

logger = logging.getLogger(__name__)

MODEL = "@cf/black-forest-labs/flux-1-schnell"
PREFIX = "zerx-image-"   # filename prefix: also how images are counted against the daily limits

INSTRUCTIONS = """

Images: you can create pictures. When the user asks you to draw, make or generate an image, reply in one short
line and end with: [[image: <a detailed English description of the picture>]]
One image per reply. You cannot create videos or edit an existing image; say so if asked."""


def enabled() -> bool:
    return bool(settings.zerx_cloudflare_account_id and settings.zerx_cloudflare_api_token and r2_storage.enabled)


def system_block() -> str:
    return INSTRUCTIONS if enabled() else ""


async def _made_today(db: AsyncSession, user_id: int | None) -> int:
    start = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0, tzinfo=None)
    q = select(func.count()).where(Attachment.filename.like(f"{PREFIX}%"), Attachment.created_at >= start)
    if user_id is not None:
        q = q.where(Attachment.user_id == user_id)
    return (await db.execute(q)).scalar_one()


async def _generate(prompt: str) -> bytes:
    url = (f"https://api.cloudflare.com/client/v4/accounts/{settings.zerx_cloudflare_account_id}"
           f"/ai/run/{MODEL}")
    async with httpx.AsyncClient(timeout=60) as client:
        r = await client.post(url, json={"prompt": prompt[:2048], "steps": 4},
                              headers={"Authorization": f"Bearer {settings.zerx_cloudflare_api_token}"})
    if r.status_code != 200:
        logger.warning("Image generation failed: %s %s", r.status_code, r.text[:200])
        raise RuntimeError(r.status_code)
    return base64.b64decode(r.json()["result"]["image"])


async def create(db: AsyncSession, user_id: int, conversation_id: int, prompt: str) -> str:
    """Markdown to append to the reply: the image, or a short note saying why there isn't one. Caller commits."""
    if not enabled():
        return "\n\n_(Image creation isn't set up on this server yet.)_"
    if await _made_today(db, user_id) >= settings.zerx_user_max_images_per_day:
        return f"\n\n_(You've reached today's limit of {settings.zerx_user_max_images_per_day} images. It resets at 00:00 UTC.)_"
    if await _made_today(db, None) >= settings.zerx_platform_max_images_per_day:
        return "\n\n_(ZERX has used up today's free image allowance. Try again after 00:00 UTC.)_"
    try:
        data = await _generate(prompt)
        name = f"{PREFIX}{datetime.now(timezone.utc):%Y%m%d-%H%M%S}.jpg"
        key, size = await r2_storage.upload_file(file_data=data, filename=name, content_type="image/jpeg",
                                                 user_id=user_id)
    except Exception as e:
        logger.warning("Image for user %s failed: %r", user_id, e)
        return "\n\n_(I couldn't create the image this time. Please try again in a minute.)_"
    a = Attachment(user_id=user_id, conversation_id=conversation_id, filename=name, content_type="image/jpeg",
                   size_bytes=size, r2_key=key)
    db.add(a)
    await db.flush()
    alt = " ".join(prompt.replace("[", "(").replace("]", ")").split())[:120]
    return f"\n\n![{alt}](/zerx-file/{a.id})"
