"""Vision (images reach the model) and image creation (Cloudflare FLUX, stored in R2, daily limits)."""
from src.api import images
from src.config.settings import settings
from tests.conftest import _new_user
from tests.test_files import upload
from tests.test_gateway import gw, stream  # noqa: F401  (gw is a fixture)
from tests.test_providers import entry

import io
from PIL import Image

_b = io.BytesIO()
Image.new("RGB", (1024, 1024), "orange").save(_b, "JPEG")
JPEG = _b.getvalue()


async def test_uploaded_image_is_shown_to_the_model(client, gw):
    setup, fakes = gw
    setup(eligible=[entry("p1::text-only", "p1", weight=0.9), entry("p2::sees", "p2", caps=("general", "vision"))])
    h = await _new_user(client)
    att = (await upload(client, h, name="shot.png", data=b"\x89PNGfake", ctype="image/png")).json()["attachment"]
    await client.post("/api/chat/stream", headers=h, json={"message": "what is in this?", "attachment_ids": [att["id"]]})
    assert not fakes["p1"].calls  # the text-only model is skipped
    sent = fakes["p2"].calls[-1].messages[-1]
    assert sent.images and sent.images[0].startswith("data:image/png;base64,")
    assert "content not available" not in sent.content


async def test_image_created_stored_and_limited(client, gw, monkeypatch):
    _, fakes = gw
    monkeypatch.setattr(settings, "zerx_cloudflare_account_id", "acct")
    monkeypatch.setattr(settings, "zerx_cloudflare_api_token", "tok")
    monkeypatch.setattr(settings, "zerx_user_max_images_per_day", 1)
    prompts = []

    async def fake_generate(prompt, reference=None):
        prompts.append(prompt)
        return JPEG
    monkeypatch.setattr(images, "_generate_from", fake_generate)  # FLUX.2 klein makes every image
    h = await _new_user(client)
    fakes["p1"].outcomes = ["Here you go![[image: a red fox in snow]]"] * 2
    r, ev = await stream(client, h, msg="draw a fox")
    assert "[[image:" in fakes["p1"].calls[-1].messages[0].content  # instructions present when enabled
    text = "".join(e.get("content", "") for e in ev if e["type"] == "delta")
    assert prompts == ["a red fox in snow"] and "[[image" not in text
    token = text.split("/api/images/")[1].rstrip(")")
    img = await client.get(f"/api/images/{token}")  # the token is the access check: works in <img> tags
    assert img.headers["content-type"] == "image/webp"
    assert Image.open(io.BytesIO(img.content)).size == (1024, 1024)  # stored at full size for downloading
    assert (await client.get("/api/images/guess")).status_code == 404
    r, ev = await stream(client, h, msg="another")
    text = "".join(e.get("content", "") for e in ev if e["type"] == "delta")
    assert "today's limit" in text and len(prompts) == 1


async def test_image_instructions_absent_when_not_configured(client, gw):
    _, fakes = gw
    h = await _new_user(client)
    await stream(client, h)
    assert "[[image:" not in fakes["p1"].calls[-1].messages[0].content


async def test_no_image_when_storage_full(client, gw, monkeypatch):
    _, fakes = gw
    monkeypatch.setattr(settings, "zerx_cloudflare_account_id", "acct")
    monkeypatch.setattr(settings, "zerx_cloudflare_api_token", "tok")
    monkeypatch.setattr(settings, "zerx_image_storage_mb", 0)
    h = await _new_user(client)
    fakes["p1"].outcomes = ["Sure[[image: a cat]]"]
    _, ev = await stream(client, h, msg="draw a cat")
    assert "storage is full" in "".join(e.get("content", "") for e in ev if e["type"] == "delta")


async def test_images_deleted_after_keep_hours(client, gw, monkeypatch):
    from datetime import datetime, timedelta
    from sqlalchemy import update
    from src.models.db import AsyncSessionLocal, GeneratedImage
    _, fakes = gw
    monkeypatch.setattr(settings, "zerx_cloudflare_account_id", "acct")
    monkeypatch.setattr(settings, "zerx_cloudflare_api_token", "tok")

    async def fake_generate(prompt):
        return JPEG
    monkeypatch.setattr(images, "_generate", fake_generate)
    h = await _new_user(client)
    fakes["p1"].outcomes = ["Sure[[image: a cat]]", "Again[[image: a dog]]"]
    _, ev = await stream(client, h, msg="draw a cat")
    old = "".join(e.get("content", "") for e in ev if e["type"] == "delta").split("/api/images/")[1].rstrip(")")
    async with AsyncSessionLocal() as db:
        await db.execute(update(GeneratedImage).values(created_at=datetime.utcnow() - timedelta(hours=25)))
        await db.commit()
    await stream(client, h, msg="draw a dog")  # making a new image clears expired ones
    assert (await client.get(f"/api/images/{old}")).status_code == 404


async def test_image_upload_without_r2_reaches_model_and_expires(client, gw, monkeypatch):
    from datetime import datetime, timedelta
    from sqlalchemy import update
    from src.models.db import AsyncSessionLocal, GeneratedImage
    from src.storage.r2_storage import r2_storage
    setup, fakes = gw
    setup(eligible=[entry("p2::sees", "p2", caps=("general", "vision"))])
    monkeypatch.setattr(r2_storage, "_enabled", False)
    h = await _new_user(client)
    async with AsyncSessionLocal() as db:
        made_before = await images._made_today(db, None)
    assert (await upload(client, h, name="a.pdf", data=b"%PDF", ctype="application/pdf")).status_code == 503
    assert (await upload(client, h, name="x.png", data=b"not an image", ctype="image/png")).status_code == 400
    r = await upload(client, h, name="shot.jpg", data=JPEG, ctype="image/jpeg")
    assert r.status_code == 200, r.text
    att = r.json()["attachment"]
    assert att["content_type"] == "image/webp" and att["size_bytes"] < len(JPEG)
    assert (await client.get(f"/api/files/{att['id']}/url", headers=h)).json()["url"].startswith("/api/images/")
    await client.post("/api/chat/stream", headers=h, json={"message": "what is this?", "attachment_ids": [att["id"]]})
    assert fakes["p2"].calls[-1].messages[-1].images[0].startswith("data:image/webp;base64,")
    # uploads don't use up the daily image-creation allowance
    async with AsyncSessionLocal() as db:
        assert await images._made_today(db, None) == made_before
        await db.execute(update(GeneratedImage).values(created_at=datetime.utcnow() - timedelta(hours=25)))
        await db.commit()
    await upload(client, h, name="new.jpg", data=JPEG, ctype="image/jpeg")  # clears expired ones
    assert (await client.get(f"/api/files/download/{att['id']}", headers=h)).status_code == 404
    other = await _new_user(client)
    assert (await client.delete(f"/api/files/{att['id']}", headers=other)).status_code == 404


async def test_image_from_attached_picture(client, gw, monkeypatch):
    """A picture attached in the chat goes to FLUX.2 klein; falls back to text if that fails."""
    setup, fakes = gw
    setup(eligible=[entry("p2::sees", "p2", caps=("general", "vision"))])
    monkeypatch.setattr(settings, "zerx_cloudflare_account_id", "acct")
    monkeypatch.setattr(settings, "zerx_cloudflare_api_token", "tok")
    calls = []

    async def fake_from(prompt, reference):
        calls.append(("ref", prompt, reference))
        if len(calls) > 1:
            raise RuntimeError("flagged")
        return JPEG

    async def fake_text(prompt):
        calls.append(("text", prompt))
        return JPEG
    monkeypatch.setattr(images, "_generate_from", fake_from)
    monkeypatch.setattr(images, "_generate", fake_text)
    h = await _new_user(client)
    att = (await upload(client, h, name="logo.jpg", data=JPEG, ctype="image/jpeg")).json()["attachment"]
    fakes["p2"].outcomes = ["Done[[image: keep the logo, new purple background]]"] * 2  # no REF: needed
    r = await client.post("/api/chat/stream", headers=h, json={"message": "new background", "attachment_ids": [att["id"]]})
    assert calls == [("ref", "keep the logo, new purple background", JPEG)] and "/api/images/" in r.text
    conv = int(r.text.split('"conversation_id": ')[1].split(",")[0].split("}")[0])
    r = await client.post("/api/chat/stream", headers=h, json={"message": "again", "conversation_id": conv})
    assert calls[-1] == ("text", "keep the logo, new purple background")  # later turn still finds the picture; fallback
    assert "safety filter blocked" in r.text


async def test_reference_request_shape(monkeypatch):
    import httpx
    seen = {}

    def handler(req: httpx.Request):
        seen["url"], seen["body"] = str(req.url), req.content
        return httpx.Response(200, json={"result": {"image": "aGk="}})
    real = httpx.AsyncClient
    monkeypatch.setattr(images.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    monkeypatch.setattr(settings, "zerx_cloudflare_account_id", "acct")
    assert await images._generate_from("new bg", JPEG) == b"hi"
    assert seen["url"].endswith("/accounts/acct/ai/run/@cf/black-forest-labs/flux-2-klein-4b")
    assert b'name="input_image_0"' in seen["body"] and b'name="prompt"' in seen["body"]
    assert await images._generate_from("a cat") == b"hi"  # no picture: still multipart, no image part
    assert b'name="prompt"' in seen["body"] and b"input_image_0" not in seen["body"]


async def test_admin_gets_higher_image_limit():
    from src.models.db import AsyncSessionLocal, User
    async with AsyncSessionLocal() as db:
        admin, user = User(email="imgadmin@example.com", hashed_password="x", role="admin"), \
            User(email="imguser@example.com", hashed_password="x")
        db.add_all([admin, user])
        await db.flush()
        old = (settings.zerx_cloudflare_account_id, settings.zerx_cloudflare_api_token,
               settings.zerx_user_max_images_per_day, settings.zerx_admin_max_images_per_day)
        try:
            settings.zerx_cloudflare_account_id, settings.zerx_cloudflare_api_token = "acct", "tok"
            settings.zerx_user_max_images_per_day, settings.zerx_admin_max_images_per_day = 0, 5
            assert "limit of 0" in await images.create(db, user.id, 0, "x")
            orig = images._generate, images._generate_from
            images._generate = images._generate_from = None  # admin passes the limit, then generation is tried
            try:
                assert "limit" not in await images.create(db, admin.id, 0, "x")
            finally:
                images._generate, images._generate_from = orig
        finally:
            (settings.zerx_cloudflare_account_id, settings.zerx_cloudflare_api_token,
             settings.zerx_user_max_images_per_day, settings.zerx_admin_max_images_per_day) = old
        await db.rollback()
