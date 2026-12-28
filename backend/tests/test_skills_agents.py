"""Skills and agents: built-ins exist, a chat's agent limits what it can do, permissions, auto-build."""
from tests.conftest import _new_user
from tests.test_gateway import gw, stream  # noqa: F401  (gw is a fixture)
from tests.test_registry_cache import make_admin


async def _agents(client, h):
    return (await client.get("/api/agents", headers=h)).json()


async def test_builtin_agent_limits_the_chat(client, gw):
    _, fakes = gw
    h = await _new_user(client)
    data = await _agents(client, h)
    names = {a["name"]: a for a in data["agents"]}
    assert {"Personal assistant", "Scheduler", "General", "Image studio"} <= set(names)
    assert {"web-research", "email", "scheduler", "image-studio", "memory", "writer"} <= {s["slug"] for s in data["skills"]}

    studio = names["Image studio"]
    fakes["p1"].outcomes = ["Sure! [[remember: Likes cats]]"]
    r = await client.post("/api/chat/stream", headers=h, json={"message": "draw a cat logo", "agent_id": studio["id"]})
    system = fakes["p1"].calls[-1].messages[0].content
    assert '"Image studio" agent' in system and "Skill: Image studio" in system
    assert "Memory: you remember" not in system and "Scheduled tasks:" not in system  # not this agent's skills
    assert "you can't" in system.lower()
    assert (await client.get("/api/memory", headers=h)).json() == []  # [[remember]] ignored: no Memory skill
    conv_id = next(e for e in __import__("json").loads("[" + ",".join(
        l[6:] for l in r.text.splitlines() if l.startswith("data: ")) + "]") if e["type"] == "meta")["conversation_id"]
    assert (await client.get(f"/api/chat/conversations/{conv_id}", headers=h)).json()["agent_id"] == studio["id"]

    fakes["p1"].outcomes = ["Hi!"]
    await stream(client, h, msg="hello")  # no agent: plain ZERX with every built-in skill
    system = fakes["p1"].calls[-1].messages[0].content
    assert "Memory: you remember" in system and "Scheduled tasks:" in system and "agent." not in system.split("Memory")[0][-50:]


async def test_own_agents_and_skills_permissions(client, gw):
    await _new_user(client)
    h, other = await _new_user(client), await _new_user(client)
    bad = await client.post("/api/agents", headers=h, json={"name": "X", "skills": ["nope"]})
    assert bad.status_code == 400
    assert (await client.post("/api/agents", headers=h, json={"name": "X", "shared": True})).status_code == 403
    a = (await client.post("/api/agents", headers=h, json={"name": "Job hunter", "icon": "💼",
                                                           "skills": ["web-research", "writer"]})).json()
    assert a["can_edit"] and not a["shared"]
    assert a["id"] not in [x["id"] for x in (await _agents(client, other))["agents"]]  # private
    assert (await client.put(f"/api/agents/{a['id']}", headers=other, json={"name": "Mine"})).status_code == 404
    s = (await client.post("/api/skills", headers=h, json={"name": "Resume tips", "description": "Improves CVs",
                                                           "keywords": "cv, resume", "instructions": "Use bullet points.",
                                                           "tools": []})).json()
    assert s["slug"].startswith("resume-tips-")
    upd = await client.put(f"/api/agents/{a['id']}", headers=h, json={"name": "Job hunter", "skills": ["writer", s["slug"]]})
    assert upd.json()["skills"] == ["writer", s["slug"]]
    builtin = next(x for x in (await _agents(client, h))["skills"] if x["slug"] == "writer")
    assert (await client.put(f"/api/skills/{builtin['id']}", headers=h, json={"name": "W", "description": "d"})).status_code == 403
    await make_admin(client, h)
    assert (await client.delete(f"/api/skills/{builtin['id']}", headers=h)).status_code == 400  # never deleted
    assert (await client.delete(f"/api/agents/{a['id']}", headers=h)).status_code == 204


async def test_auto_build_drafts_an_agent(client, gw):
    _, fakes = gw
    h = await _new_user(client)
    fakes["p1"].outcomes = ['Here you go: {"name": "Morning jobs", "icon": "💼", "description": "Finds jobs daily.", '
                            '"instructions": "You find jobs.", "skills": ["web-research", "scheduler", "made-up"]}']
    r = await client.post("/api/agents/generate", headers=h, json={"description": "find Ahmedabad jobs every morning"})
    d = r.json()
    assert r.status_code == 200 and d["name"] == "Morning jobs" and d["skills"] == ["web-research", "scheduler"]
    assert "Available skills" in fakes["p1"].calls[-1].messages[0].content
    fakes["p1"].outcomes = ["sorry, no json"]
    assert (await client.post("/api/agents/generate", headers=h, json={"description": "something odd"})).status_code == 502
