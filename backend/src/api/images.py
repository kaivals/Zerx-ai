"""
Image creation with Cloudflare Workers AI (FLUX.1 schnell), on the platform owner's free daily allowance.
The chat model asks for one with a hidden `[[image: prompt]]` line; the picture is stored in Postgres and shown
in the reply as ![…](/api/images/<token>). The long random token is the access check, so <img> tags work.
"""
from __future__ import annotations

import base64
import io
import logging
import secrets
from datetime import datetime, timedelta, timezone

import httpx
from PIL import Image
from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.config.settings import settings
from src.models.db import GeneratedImage, get_db

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/images", tags=["images"])

MODEL = "@cf/black-forest-labs/flux-1-schnell"          # fallback only: lower quality (~40 neurons)
REF_MODEL = "@cf/black-forest-labs/flux-2-klein-4b"     # every image: better prompts and text (~110 neurons)
SIZE = 1024  # FLUX.2 klein bills 1 MP minimum, so 1024x1024 costs the same as smaller
REF = "REF:"  # older instructions asked the model to prefix this; stripped if it still does

INSTRUCTIONS = """

Images: you can create pictures (they are kept for 24 hours, then deleted; tell the user to download ones they want to keep). When the user asks you to draw, make or generate an image, reply in one short
line and end with: [[image: <a detailed English description of the picture>]]
If the user attached an image in this chat, the picture is made from their latest attached image: describe what to
keep and what to change, e.g. [[image: keep the logo exactly as it is, replace the background with a soft glowing
purple and blue 3D landscape]]. The result is a new picture made from theirs, not an edit of the file: small text and
logos may come out slightly different. For an unrelated picture, suggest a new chat.
One image per reply. You cannot create videos; say so if asked."""


def enabled() -> bool:
    return bool(settings.zerx_cloudflare_account_id and settings.zerx_cloudflare_api_token)


def system_block() -> str:
    return INSTRUCTIONS if enabled() else ""


async def delete_expired(db: AsyncSession) -> None:
    """Created images are temporary, so they never fill the database. Caller commits."""
    cutoff = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(hours=settings.zerx_image_keep_hours)
    await db.execute(delete(GeneratedImage).where(GeneratedImage.created_at < cutoff))


async def _made_today(db: AsyncSession, user_id: int | None) -> int:
    start = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0, tzinfo=None)
    q = select(func.count()).select_from(GeneratedImage).where(GeneratedImage.created_at >= start,
                                                               GeneratedImage.uploaded == False)  # noqa: E712
    if user_id is not None:
        q = q.where(GeneratedImage.user_id == user_id)
    return (await db.execute(q)).scalar_one()


async def _stored_mb(db: AsyncSession) -> float:
    return ((await db.execute(select(func.coalesce(func.sum(GeneratedImage.size_bytes), 0)))).scalar_one()) / 1e6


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


async def _generate_from(prompt: str, reference: bytes | None = None) -> bytes:
    """FLUX.2 klein (always multipart, per Cloudflare's FLUX.2 docs), with the user's picture as reference image 0."""
    form = {"prompt": (None, prompt[:2048]), "width": (None, str(SIZE)), "height": (None, str(SIZE))}
    if reference is not None:
        im = Image.open(io.BytesIO(reference))
        im.thumbnail((512, 512))  # FLUX.2 wants reference images under 512x512; smaller is also cheaper
        buf = io.BytesIO()
        im.convert("RGB").save(buf, "PNG")
        form["input_image_0"] = ("reference.png", buf.getvalue(), "image/png")
    url = (f"https://api.cloudflare.com/client/v4/accounts/{settings.zerx_cloudflare_account_id}"
           f"/ai/run/{REF_MODEL}")
    async with httpx.AsyncClient(timeout=90) as client:
        r = await client.post(url, headers={"Authorization": f"Bearer {settings.zerx_cloudflare_api_token}"}, files=form)
    if r.status_code != 200:
        logger.warning("Reference image generation failed: %s %s", r.status_code, r.text[:300])
        raise RuntimeError("flagged" if "flagged" in r.text else r.status_code)
    body = r.json()
    return base64.b64decode((body.get("result") or body)["image"])


async def _latest_upload(db: AsyncSession, user_id: int, conversation_id: int) -> bytes | None:
    from src.api.files import IMAGE_TYPES, _read
    from src.models.db import Attachment
    a = (await db.execute(select(Attachment).where(
        Attachment.conversation_id == conversation_id, Attachment.user_id == user_id,
        Attachment.is_deleted == False, Attachment.content_type.in_(IMAGE_TYPES),  # noqa: E712
    ).order_by(Attachment.id.desc()).limit(1))).scalar_one_or_none()
    if not a:
        return None
    try:
        return (await _read(db, a, user_id))[0]
    except Exception as e:
        logger.warning("Could not read reference image %s: %s", a.id, e)
        return None


def _shrink(data: bytes, size: int = 768) -> bytes:
    """FLUX returns ~600 KB JPEGs; 768px WebP is ~40 KB, so Neon's free storage holds thousands."""
    im = Image.open(io.BytesIO(data))
    im.thumbnail((size, size))
    out = io.BytesIO()
    im.convert("RGB").save(out, "WEBP", quality=80)
    return out.getvalue()


async def store_upload(db: AsyncSession, user_id: int, data: bytes) -> GeneratedImage:
    """Keep a user's uploaded image for 24 hours in Postgres (used when R2 isn't configured). Caller commits.
    Raises ValueError if it isn't a readable image, RuntimeError if storage is full."""
    await delete_expired(db)
    if await _stored_mb(db) >= settings.zerx_image_storage_mb:
        raise RuntimeError("storage full")
    try:
        small = _shrink(data, 1024)  # big enough for vision models to read text in screenshots
    except Exception:
        raise ValueError("not a readable image")
    img = GeneratedImage(user_id=user_id, token=secrets.token_urlsafe(24), content_type="image/webp",
                         size_bytes=len(small), data=small, uploaded=True)
    db.add(img)
    await db.flush()
    return img


async def read(db: AsyncSession, token: str) -> GeneratedImage | None:
    return (await db.execute(select(GeneratedImage).where(GeneratedImage.token == token))).scalar_one_or_none()


async def create(db: AsyncSession, user_id: int, conversation_id: int, prompt: str) -> str:
    """Markdown to append to the reply: the image, or a short note saying why there isn't one. Caller commits."""
    if not enabled():
        return "\n\n_(Image creation isn't set up on this server yet.)_"
    from src.models.db import User
    user = await db.get(User, user_id)
    limit = settings.zerx_admin_max_images_per_day if user and user.role == "admin" else settings.zerx_user_max_images_per_day
    if await _made_today(db, user_id) >= limit:
        return f"\n\n_(You've reached today's limit of {limit} images. It resets at 00:00 UTC.)_"
    from src.quota.fair_use import workers_ai_budget_left
    if await _made_today(db, None) >= settings.zerx_platform_max_images_per_day or not await workers_ai_budget_left(db):
        return "\n\n_(ZERX has used up today's free image allowance. Try again after 00:00 UTC.)_"
    await delete_expired(db)
    if await _stored_mb(db) >= settings.zerx_image_storage_mb:
        return "\n\n_(ZERX's image storage is full, so it can't create new images right now.)_"
    note = ""
    if prompt.lstrip().upper().startswith(REF):
        prompt = prompt.lstrip()[len(REF):].strip()
    # ponytail: any picture attached in this chat steers every image after it; a new chat starts clean
    reference = await _latest_upload(db, user_id, conversation_id)
    try:
        if reference is not None:
            try:
                raw = await _generate_from(prompt, reference)
            except Exception as e:
                logger.warning("Reference image for user %s failed, drawing from text: %r", user_id, e)
                note = ("\n\n_(Cloudflare's safety filter blocked the picture made from yours (logos and text often trigger it), "
                        "so this one is drawn from the description.)_" if "flagged" in str(e) else
                        "\n\n_(I couldn't use your picture this time, so this one is drawn from the description.)_")
                raw = await _generate(prompt)
        else:
            try:
                raw = await _generate_from(prompt)
            except Exception as e:
                logger.warning("FLUX.2 image for user %s failed, using FLUX.1: %r", user_id, e)
                if "flagged" in str(e):
                    note = "\n\n_(Cloudflare's safety filter blocked the first try, so this one is from a simpler model.)_"
                raw = await _generate(prompt)
        data = _shrink(raw, SIZE)
    except Exception as e:
        logger.warning("Image for user %s failed: %r", user_id, e)
        return "\n\n_(I couldn't create the image this time. Please try again in a minute.)_"
    img = GeneratedImage(user_id=user_id, token=secrets.token_urlsafe(24), content_type="image/webp",
                         size_bytes=len(data), data=data)
    db.add(img)
    await db.flush()
    alt = " ".join(prompt.replace("[", "(").replace("]", ")").split())[:120]
    return f"\n\n![{alt}](/api/images/{img.token}){note}"


@router.get("/{token}")
async def get_image(token: str, db: AsyncSession = Depends(get_db)):
    img = await read(db, token)
    if not img:
        raise HTTPException(404, "This image has expired")
    return Response(img.data, media_type=img.content_type,
                    headers={"Cache-Control": "private, max-age=86400", "X-Content-Type-Options": "nosniff"})
