"""Scheduled tasks: parsing, creating from chat and API, claiming, running, limits, isolation."""
from datetime import datetime, timedelta

import pytest
from sqlalchemy import select, update

from src.api import tasks
from src.config.settings import settings
from src.models.db import AsyncSessionLocal, Message, ScheduledTask
from tests.conftest import _new_user
from tests.test_gateway import gw, stream  # noqa: F401  (gw is a fixture)


@pytest.mark.parametrize("text,minutes", [("once", None), ("daily", 1440), ("every 4 hours", 240),
                                           ("Every 2 days", 2880), ("weekly", 10080), ("hourly", 60)])
def test_parse_repeat(text, minutes):
    assert tasks.parse_repeat(text) == minutes


@pytest.mark.parametrize("text", ["every 5 minutes", "sometimes", "every hours"])
def test_parse_repeat_rejects(text):
    with pytest.raises(ValueError):
        tasks.parse_repeat(text)


def test_timezone_conversion():
    assert tasks.to_utc(datetime(2026, 12, 29, 9, 20), "Asia/Kolkata") == datetime(2026, 12, 29, 3, 50)
    assert tasks.zone("Not/AZone") == "UTC"


async def _force_due(task_id):
    async with AsyncSessionLocal() as db:
        await db.execute(update(ScheduledTask).where(ScheduledTask.id == task_id)
                         .values(next_run_at=tasks.now_utc() - timedelta(minutes=1)))
        await db.commit()


async def test_chat_creates_task_which_runs_and_reports(client, gw):
    _, fakes = gw
    h = await _new_user(client)
    tomorrow = (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d")
    fakes["p1"].outcomes = [f"Done, I'll check daily.[[schedule: Views check | {tomorrow} 10:10 | daily | "
                            f"Check how my reel views are doing]]", "Views look good today."]
    r = await client.post("/api/chat/stream", headers=h,
                          json={"message": "check my views every day at 10:10", "timezone": "Asia/Kolkata"})
    sys_prompt = fakes["p1"].calls[-1].messages[0].content
    assert "Asia/Kolkata" in sys_prompt and "[[schedule:" in sys_prompt
    assert '"type": "task"' in r.text and "[[schedule" not in r.text
    listed = (await client.get("/api/tasks", headers=h)).json()
    assert len(listed) == 1 and listed[0]["title"] == "Views check" and listed[0]["interval_minutes"] == 1440
    assert listed[0]["next_run_at"].endswith("04:40:00Z")  # 10:10 IST in UTC
    await _force_due(listed[0]["id"])
    assert await tasks.run_due() == 1
    assert await tasks.run_due() == 0  # claimed: not run twice
    t = (await client.get("/api/tasks", headers=h)).json()[0]
    assert t["last_status"] == "Done" and t["enabled"] and t["next_run_at"] > datetime.utcnow().isoformat()
    async with AsyncSessionLocal() as db:
        msgs = (await db.execute(select(Message).where(Message.conversation_id == t["conversation_id"])
                                 .order_by(Message.id))).scalars().all()
    assert [m.content for m in msgs] == ["⏰ Views check", "Views look good today."]
    assert "Check how my reel views are doing" in fakes["p1"].calls[-1].messages[-1].content


async def test_api_once_pause_delete_isolation(client, gw):
    h, other = await _new_user(client), await _new_user(client)
    soon = (datetime.utcnow() + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M")
    r = await client.post("/api/tasks", headers=h, json={"title": "Call mom", "prompt": "Remind me to call mom",
                                                         "first_run": soon, "repeat": "once"})
    assert r.status_code == 201, r.text
    tid = r.json()["id"]
    past = (datetime.utcnow() - timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M")
    bad = await client.post("/api/tasks", headers=h, json={"title": "x", "prompt": "x", "first_run": past, "repeat": "once"})
    assert bad.status_code == 400
    assert (await client.delete(f"/api/tasks/{tid}", headers=other)).status_code == 404
    assert (await client.patch(f"/api/tasks/{tid}", headers=h, json={"enabled": False})).json()["enabled"] is False
    await _force_due(tid)
    assert await tasks.run_due() == 0  # paused tasks don't run
    assert (await client.patch(f"/api/tasks/{tid}", headers=h, json={"enabled": True})).status_code == 400  # once, past
    assert (await client.delete(f"/api/tasks/{tid}", headers=h)).status_code == 204


async def test_once_task_runs_then_stops(client, gw):
    h = await _new_user(client)
    soon = (datetime.utcnow() + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M")
    tid = (await client.post("/api/tasks", headers=h, json={"title": "t", "prompt": "p", "first_run": soon,
                                                            "repeat": "once"})).json()["id"]
    await _force_due(tid)
    assert await tasks.run_due() == 1
    t = (await client.get("/api/tasks", headers=h)).json()[0]
    assert t["enabled"] is False and t["next_run_at"] is None and t["last_status"] == "Done"


async def test_limit_reached_is_reported_not_crashed(client, gw, monkeypatch):
    h = await _new_user(client)
    monkeypatch.setattr(settings, "zerx_user_max_requests_per_day", 1)
    await stream(client, h)  # uses today's only request
    soon = (datetime.utcnow() + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M")
    tid = (await client.post("/api/tasks", headers=h, json={"title": "t", "prompt": "p", "first_run": soon,
                                                            "repeat": "daily"})).json()["id"]
    await _force_due(tid)
    await tasks.run_due()
    t = (await client.get("/api/tasks", headers=h)).json()[0]
    assert t["last_status"].startswith("Skipped") and t["enabled"]


async def test_max_tasks_and_tick_secret(client, gw, monkeypatch):
    h = await _new_user(client)
    soon = (datetime.utcnow() + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M")
    for i in range(tasks.MAX_TASKS):
        await client.post("/api/tasks", headers=h, json={"title": f"t{i}", "prompt": "p", "first_run": soon, "repeat": "daily"})
    r = await client.post("/api/tasks", headers=h, json={"title": "one more", "prompt": "p", "first_run": soon, "repeat": "daily"})
    assert r.status_code == 400
    assert (await client.post("/api/tasks/tick")).status_code == 403  # off when no secret is set
    monkeypatch.setattr(settings, "zerx_cron_secret", "s3cret")
    assert (await client.post("/api/tasks/tick", headers={"X-Cron-Secret": "nope"})).status_code == 403
    assert (await client.post("/api/tasks/tick", headers={"X-Cron-Secret": "s3cret"})).status_code == 200


async def test_loop_sleeps_until_next_task(client, gw, monkeypatch):
    import asyncio
    h = await _new_user(client)
    soon = (datetime.utcnow() + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M")
    tid = (await client.post("/api/tasks", headers=h, json={"title": "t", "prompt": "p", "first_run": soon,
                                                            "repeat": "once"})).json()["id"]
    waits = []

    async def fake_wait_for(aw, timeout):
        aw.close()
        waits.append(timeout)
        raise asyncio.CancelledError  # stop after one cycle
    monkeypatch.setattr(asyncio, "wait_for", fake_wait_for)
    with pytest.raises(asyncio.CancelledError):
        await tasks.run_tasks_forever()
    assert waits == [900]  # next task is an hour away: sleep the max, not every minute
    await _force_due(tid)
    async with AsyncSessionLocal() as db:  # a task due in 30s → wake in ~30s
        await db.execute(update(ScheduledTask).where(ScheduledTask.id == tid)
                         .values(next_run_at=tasks.now_utc() + timedelta(seconds=30)))
        await db.commit()
    waits.clear()
    with pytest.raises(asyncio.CancelledError):
        await tasks.run_tasks_forever()
    assert 25 <= waits[0] <= 31
