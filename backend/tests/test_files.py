from types import SimpleNamespace

import httpx
import pytest

from src.api import chat as chat_api, files as files_api
from src.providers.base import NormalizedResponse
from src.storage import r2_storage as r2_mod
from src.storage.r2_storage import r2_storage


async def upload(client, headers, name="notes.txt", data=b"hello zerx", ctype="text/plain", **form):
    return await client.post("/api/files/upload", headers=headers,
                             files={"file": (name, data, ctype)}, data=form)


async def test_r2_connection():
    assert await r2_storage.check_connection()


async def test_register_sets_refresh_cookie_on_mounted_path(client):
    r = await client.post("/api/auth/register", json={"email": "cookie@example.com", "password": "password123"})
    assert r.status_code == 201
    assert "Path=/api/auth;" in r.headers["set-cookie"]


async def test_upload_list_download_url_delete(client, alice):
    r = await upload(client, alice)
    assert r.status_code == 200, r.text
    att = r.json()["attachment"]
    assert att["size_bytes"] == 10 and att["content_type"] == "text/plain"

    # presigned URL from upload response fetches the object directly from storage
    assert (await httpx.AsyncClient().get(r.json()["download_url"])).content == b"hello zerx"

    listed = (await client.get("/api/files/list", headers=alice)).json()["files"]
    assert [f["id"] for f in listed] == [att["id"]]

    d = await client.get(f"/api/files/download/{att['id']}", headers=alice)
    assert d.content == b"hello zerx"
    assert d.headers["x-content-type-options"] == "nosniff"

    u = (await client.get(f"/api/files/{att['id']}/url", headers=alice)).json()["url"]
    async with httpx.AsyncClient() as h:
        assert (await h.get(u)).content == b"hello zerx"

    assert (await client.delete(f"/api/files/{att['id']}", headers=alice)).status_code == 200
    assert (await client.get(f"/api/files/download/{att['id']}", headers=alice)).status_code == 404
    assert (await client.get("/api/files/list", headers=alice)).json()["files"] == []
    async with httpx.AsyncClient() as h:
        assert (await h.get(u)).status_code == 404  # object really gone from storage


async def test_other_user_cannot_touch_file(client, alice, bob):
    fid = (await upload(client, alice)).json()["attachment"]["id"]
    assert (await client.get(f"/api/files/download/{fid}", headers=bob)).status_code == 404
    assert (await client.get(f"/api/files/{fid}/url", headers=bob)).status_code == 404
    assert (await client.delete(f"/api/files/{fid}", headers=bob)).status_code == 404
    assert (await client.get("/api/files/list", headers=bob)).json()["files"] == []
    assert (await client.get(f"/api/files/download/{fid}", headers=alice)).status_code == 200


async def test_requires_auth(client):
    assert (await client.get("/api/files/list")).status_code in (401, 403)


async def test_storage_layer_rejects_foreign_key():
    with pytest.raises(ValueError):
        await r2_storage.download_file("2/abc_x.txt", user_id=1)
    with pytest.raises(ValueError):
        await r2_storage.download_file("12/abc_x.txt", user_id=1)


@pytest.mark.parametrize("name,data,ctype", [
    ("evil.exe", b"MZ", "application/x-msdownload"),
    ("empty.txt", b"", "text/plain"),
])
async def test_rejects_bad_files(client, alice, name, data, ctype):
    assert (await upload(client, alice, name, data, ctype)).status_code == 400


async def test_rejects_oversize(client, alice, monkeypatch):
    monkeypatch.setattr(r2_mod, "MAX_FILE_SIZE", 8)
    monkeypatch.setattr(files_api, "MAX_FILE_SIZE", 8)
    assert (await upload(client, alice, data=b"123456789")).status_code == 400


async def test_unicode_filename_and_type_guess(client, alice):
    name = 'résumé final.md'
    r = await upload(client, alice, name, b"# hi", "application/octet-stream")
    assert r.status_code == 200, r.text
    att = r.json()["attachment"]
    assert att["filename"] == name and att["content_type"] == "text/markdown"
    d = await client.get(f"/api/files/download/{att['id']}", headers=alice)
    assert "filename*=UTF-8''r%C3%A9sum%C3%A9%20final.md" in d.headers["content-disposition"]


async def test_cannot_upload_into_foreign_conversation(client, alice, bob, monkeypatch):
    _fake_model(monkeypatch)
    conv = (await client.post("/api/chat/send", headers=alice, json={"message": "hi"})).json()["conversation_id"]
    assert (await upload(client, bob, conversation_id=str(conv))).status_code == 404


async def test_storage_disabled_returns_503(client, alice, monkeypatch):
    monkeypatch.setattr(r2_storage, "_enabled", False)
    assert (await upload(client, alice)).status_code == 503


# ─── chat integration ────────────────────────────────────────────────────────

def _fake_model(monkeypatch) -> list:
    calls = []

    async def fake(**kw):
        calls.append(kw)
        return NormalizedResponse(content="ok", model_id="m", provider="p", input_tokens=1,
                                  output_tokens=1, finish_reason="stop", latency_ms=1, request_id="r")
    monkeypatch.setattr(chat_api, "route_and_complete", fake)
    return calls


async def test_chat_sees_attachment_content(client, alice, monkeypatch):
    calls = _fake_model(monkeypatch)
    fid = (await upload(client, alice, "data.csv", b"a,b\n1,2", "text/csv")).json()["attachment"]["id"]
    pdf = (await upload(client, alice, "doc.pdf", b"%PDF-1.4", "application/pdf")).json()["attachment"]["id"]

    r = await client.post("/api/chat/send", headers=alice,
                          json={"message": "sum column a", "attachment_ids": [fid, pdf]})
    assert r.status_code == 200, r.text
    conv = r.json()["conversation_id"]

    sent = calls[0]["new_user_message"]
    assert '<file name="data.csv">\na,b\n1,2\n</file>' in sent
    assert 'name="doc.pdf"' in sent and "not available" in sent
    assert sent.endswith("sum column a")
    assert calls[0]["attachments"] == [{"type": "file"}]

    # stored message is what the user typed; files are now linked to the conversation
    msgs = (await client.get(f"/api/chat/conversations/{conv}", headers=alice)).json()["messages"]
    assert msgs[0]["content"] == "sum column a"
    linked = (await client.get(f"/api/files/list?conversation_id={conv}", headers=alice)).json()["files"]
    assert {f["id"] for f in linked} == {fid, pdf}

    # follow-up turn still carries the file
    await client.post("/api/chat/send", headers=alice, json={"message": "and b?", "conversation_id": conv})
    assert "a,b\n1,2" in calls[1]["new_user_message"]


async def test_chat_rejects_foreign_attachment(client, alice, bob, monkeypatch):
    calls = _fake_model(monkeypatch)
    fid = (await upload(client, alice)).json()["attachment"]["id"]
    r = await client.post("/api/chat/send", headers=bob, json={"message": "read it", "attachment_ids": [fid]})
    assert r.status_code == 404 and calls == []


async def test_stream_sees_attachment(client, alice, monkeypatch):
    from src.providers.base import StreamChunk
    seen = []

    async def fake(**kw):
        seen.append(kw["new_user_message"])

        class FakeStream:
            model = SimpleNamespace(model_id="m", provider="p", display_name="Fake")

            async def __aiter__(self):
                yield StreamChunk(delta="done")
        return FakeStream()
    monkeypatch.setattr(chat_api, "route_and_complete", fake)
    fid = (await upload(client, alice, "a.txt", b"secret sauce")).json()["attachment"]["id"]
    r = await client.post("/api/chat/stream", headers=alice, json={"message": "what?", "attachment_ids": [fid]})
    assert r.status_code == 200 and '"type": "done"' in r.text
    assert "secret sauce" in seen[0]


async def test_storage_caps(client, alice, bob, monkeypatch):
    from src.config.settings import settings
    monkeypatch.setattr(settings, "zerx_storage_max_user_bytes", 10)
    ok = await client.post("/api/files/upload", headers=alice, files={"file": ("a.txt", b"12345678", "text/plain")})
    assert ok.status_code == 200
    over = await client.post("/api/files/upload", headers=alice, files={"file": ("b.txt", b"12345", "text/plain")})
    assert over.status_code == 413 and "storage limit" in over.json()["detail"]
    # Deleted files free their quota.
    await client.delete(f"/api/files/{ok.json()['attachment']['id']}", headers=alice)
    again = await client.post("/api/files/upload", headers=alice, files={"file": ("b.txt", b"12345", "text/plain")})
    assert again.status_code == 200
    # Server-wide cap protects the R2 free allowance regardless of user.
    monkeypatch.setattr(settings, "zerx_storage_max_user_bytes", 10**9)
    monkeypatch.setattr(settings, "zerx_storage_max_total_bytes", 6)
    full = await client.post("/api/files/upload", headers=bob, files={"file": ("c.txt", b"12", "text/plain")})
    assert full.status_code == 507
