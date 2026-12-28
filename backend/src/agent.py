"""
The ZERX agent: in chat, the model may look things up before it answers, in a loop.

It asks for a tool with one hidden line, `[[tool: web_search | gold price today]]`. ZERX runs it, gives the model
the result, and calls it again, up to max_calls() times (Admin → Limits); then it must answer. Plain text, not a provider's
native tool calling, so it works with every model ZERX routes to (Workers AI, Ollama, the user's own keys).

Tools only read (web, Gmail). Anything with an effect stays as it was: images, Gmail drafts (never sent),
scheduled tasks and memory come from the final answer, and the user decides what to send.
"""
from __future__ import annotations

import time

from sqlalchemy.ext.asyncio import AsyncSession

from src.api import gmail, web_search
from src.config.settings import settings

MARK = "[[tool:"
RESULT_CHARS = 2500  # ponytail: tool results are cut to fit the 4,000-token request cap; raise both together

LABELS = {"web_search": "Searching the web", "read_email": "Reading your Gmail"}


def max_calls() -> int:
    return settings.zerx_agent_max_tool_calls  # admins change it in Admin → Limits


async def tools(db: AsyncSession, user_id: int) -> dict[str, str]:
    """name → what to put after `|`, for the tools this user can use right now."""
    out = {}
    if web_search.enabled():
        out["web_search"] = "a web search query: current facts, news, prices, people, anything you're unsure of"
    if await gmail.connected(db, user_id):
        out["read_email"] = "a Gmail search, e.g. is:unread, from:rahul, subject:invoice, newer_than:2d"
    return out


def instructions(available: dict[str, str], calls_left: int) -> str:
    if not available:
        return ""
    if calls_left <= 0:
        return "\n\nAgent: you've used all your tool calls for this answer. Give your final answer now, from what you have."
    listing = "\n".join(f"- {name} | <{what}>" for name, what in available.items())
    return f"""

Agent: you are an autonomous assistant. Before answering you may use tools to look things up, step by step.
To use one, reply with ONLY this one line and nothing else:
[[tool: <name> | <input>]]
You'll get the result in the next message; then use another tool or give your final answer.
Tools:
{listing}
Use a tool when it makes the answer more correct or current; don't for things you know well or simple chat.
You have {calls_left} tool call(s) left for this answer. Never claim you did something you didn't. You can't send
emails or act outside ZERX: you draft and suggest, the user decides."""


def parse(raw: str) -> tuple[str, str]:
    name, _, arg = raw.partition("|")
    return name.strip().lower().replace(" ", "_"), arg.strip()


async def run(db: AsyncSession, user_id: int, raw: str, available: dict[str, str], trace) -> tuple[str, str, str]:
    """Runs one tool call. Returns (label for the user, short detail, result text for the model)."""
    name, arg = parse(raw)
    if name not in available or not arg:
        trace.add(f"Unknown tool: {name or '?'}", time.monotonic(), ok=False, kind="tool", detail=raw[:200])
        return "Tool not available", name, (f"There is no tool called '{name}' or its input was empty. "
                                            f"Tools: {', '.join(available) or 'none'}. Answer from what you have.")
    if name == "web_search":
        result = await web_search.search(db, user_id, arg, trace, news=bool(web_search.NEWS.search(arg)))
    else:
        started = time.monotonic()
        result = await gmail.search(db, user_id, arg)
        trace.add("Read Gmail", started, kind="tool", ok=not result.startswith(("Couldn't", "Gmail access")),
                  detail=f"{result.count(chr(10) + '- From:')} email(s) · {arg[:120]}")
    return LABELS[name], arg[:200], result[:RESULT_CHARS]
