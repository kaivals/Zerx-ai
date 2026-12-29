"""
Chat API endpoints.
POST /chat/send      — non-streaming
POST /chat/stream    — streaming via Server-Sent Events
GET  /chat/conversations — list conversations
GET  /chat/conversations/{id} — get conversation with messages
DELETE /chat/conversations/{id} — delete conversation
"""
from __future__ import annotations
import logging
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, delete
from pydantic import BaseModel, Field

from src.models.db import get_db, User, Conversation, Message
from src.auth.dependencies import get_current_user
from src.api.files import link_attachments, attachment_context, image_urls
from src.api.connections import personal_keys
from src.api import gmail, images as image_gen, memory, tasks, web_search
from src.quota import fair_use
from src.tracing import Trace
from src import agent, skills
from src.router.model_router import (
    route_and_complete, NoEligibleModelError, AllProvidersCapacityError, InputTooLongError
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/chat", tags=["chat"])


# ─── Schemas ─────────────────────────────────────────────────────────────────

class SendMessageRequest(BaseModel):
    conversation_id: int | None = None      # None = new conversation
    message: str = Field(..., min_length=1, max_length=32000)
    attachment_ids: list[int] = Field(default_factory=list, max_length=10)
    timezone: str | None = Field(default=None, max_length=64)  # browser's IANA zone, for scheduling
    web_search: bool = False  # the Web button is on: search this message with Tavily
    owl_search: bool = False  # the Owl button is on: search this message with Owl, ZERX's own search engine
    agent_id: int | None = None  # for a new chat: which agent runs it (None = ZERX with every skill)


class MessageOut(BaseModel):
    id: int
    role: str
    content: str
    model_id: str | None
    provider: str | None


class SendMessageResponse(BaseModel):
    conversation_id: int
    message: MessageOut


class ConversationOut(BaseModel):
    id: int
    title: str | None
    updated_at: str
    agent_id: int | None = None


# ─── Helpers ─────────────────────────────────────────────────────────────────

async def _get_or_create_conversation(
    db: AsyncSession, user_id: int, conversation_id: int | None, first_message: str, agent_id: int | None = None
) -> Conversation:
    if conversation_id:
        result = await db.execute(
            select(Conversation).where(
                Conversation.id == conversation_id,
                Conversation.user_id == user_id,
            )
        )
        conv = result.scalar_one_or_none()
        if not conv:
            raise HTTPException(status_code=404, detail="Conversation not found")
        return conv

    # Auto-generate title from first message
    title = first_message[:60].strip()
    if len(first_message) > 60:
        title += "…"
    if agent_id and not (await db.execute(select(skills.Agent.id).where(
            skills.Agent.id == agent_id, skills.visible(skills.Agent, user_id)))).first():
        agent_id = None  # not theirs to use
    conv = Conversation(user_id=user_id, title=title, agent_id=agent_id)
    db.add(conv)
    await db.flush()
    return conv


async def _load_history(db: AsyncSession, conversation_id: int) -> list[dict]:
    result = await db.execute(
        select(Message)
        .where(Message.conversation_id == conversation_id)
        .order_by(Message.created_at)
    )
    return [
        {"role": msg.role, "content": msg.content}
        for msg in result.scalars().all()
        if msg.role in ("user", "assistant")
    ]


async def _model_input(db: AsyncSession, user_id: int, conv_id: int,
                       body: SendMessageRequest) -> tuple[str, list[dict], list[str]]:
    """Link new attachments, then return (message for the model, classifier attachments, images to show it).
    Images go to a vision model with the message they're attached to.
    ponytail: later turns see only the image's name; resend history images if follow-ups need them."""
    new = await link_attachments(db, user_id, conv_id, body.attachment_ids)
    await db.flush()
    images = await image_urls(db, user_id, new)
    context = await attachment_context(db, user_id, conv_id)
    kinds = [{"type": "image"}] * bool(images) + [{"type": "file"}] * any(
        a.content_type not in {"image/png", "image/jpeg", "image/gif", "image/webp"} for a in new)
    if not context:
        return body.message, kinds, images
    return f"{context}\n\n{body.message}", kinds or [{"type": "file"}], images


async def _prepare(db: AsyncSession, user_id: int, conv: Conversation, body: SendMessageRequest, trace: Trace):
    """Everything the model needs besides history, each part timed into the trace. Only the chat's agent's
    skills are switched on. Returns (message, attachments, images, system prompt extra, active agent)."""
    conv_id = conv.id
    with trace.step("Pick agent & skills", kind="router") as st:
        act = await skills.active(db, user_id, conv.agent_id, body.message)
        trace.data["meta"].update(agent=act.name, skills_loaded=act.loaded, tools=sorted(act.tools))
        st["detail"] = f"{act.icon} {act.name} · tools: {', '.join(sorted(act.tools)) or 'none'}" + \
            (f" · skill notes: {', '.join(act.loaded)}" if act.loaded else "")
    with trace.step("Read attachments", kind="data") as st:
        model_message, attachments, images = await _model_input(db, user_id, conv_id, body)
        st["detail"] = f"{len(images)} image(s), {len(attachments) - bool(images)} file(s)" if attachments else "none"
    extra = ""
    if "memory" in act.tools:
        with trace.step("Load memory", kind="data") as st:
            mems = await memory.load(db, user_id)
            st["detail"] = f"{len(mems)} saved fact(s) about the user"
        extra += memory.system_block(mems)
    if "schedule" in act.tools:
        extra += tasks.system_block(body.timezone)
    if "image" in act.tools:
        extra += image_gen.system_block()
    if "email" in act.tools:
        started = __import__("time").monotonic()
        mail = await gmail.context(db, user_id, body.message)
        if mail:
            n = mail.count("\n- From:")
            trace.add("Read Gmail", started, kind="tool", ok="Couldn't" not in mail and "expired" not in mail,
                      detail=f"{n} email(s) fetched" if "Their latest emails" in mail else "connected; message isn't about email")
        extra += mail
    if "web" in act.tools:
        asked = (await db.execute(select(Message.content).where(  # the last question, for "give me 1 kg price"
            Message.conversation_id == conv_id, Message.role == "user", Message.content != body.message)
            .order_by(Message.id.desc()).limit(1))).scalar_one_or_none() or ""
        extra += await web_search.context(db, user_id, body.message, trace, force=body.web_search or body.owl_search,
                                          mode="owl" if body.owl_search else "web" if body.web_search else "auto",
                                          previous=asked)
    return model_message, attachments, images, extra + act.block, act


async def _after(db: AsyncSession, user_id: int, conv_id: int, mf, trace: Trace, act) -> str:
    """Image and Gmail draft from the reply's hidden markers, if the agent has those skills. Returns the text to add."""
    extra = ""
    if mf.images and "image" in act.tools:  # one per reply
        with trace.step("Create image", kind="image") as st:
            async with db.begin():
                extra += await image_gen.create(db, user_id, conv_id, mf.images[0])
            st["detail"] = f"{image_gen.REF_MODEL} · prompt: {mf.images[0][:200]}"
            st["ok"] = "/api/images/" in extra
    if mf.emails and "email" in act.tools:  # one draft per reply
        with trace.step("Save Gmail draft", kind="tool") as st:
            async with db.begin():  # keep the session's transactions clean for the save below
                note = await gmail.save_draft(db, user_id, mf.emails[0])
            extra += note
            st["detail"], st["ok"] = mf.emails[0].split("|")[0].strip(), "Saved to your Gmail" in note
    return extra


def _limit_http(e: fair_use.LimitError) -> HTTPException:
    # 429 = this user's own allowance; 503 = shared platform capacity.
    return HTTPException(status_code=429 if e.user_level else 503, detail=e.detail,
                         headers={"Retry-After": str(e.retry_after)})


async def _check_limits(db: AsyncSession, user_id: int) -> dict[str, str]:
    """Returns the user's own connected keys. With one, the shared limits are checked by the router
    only if it has to fall back to the shared pool."""
    keys = await personal_keys(db, user_id)
    if keys:
        return keys
    try:
        await fair_use.check(db, user_id)
    except fair_use.LimitError as e:
        raise _limit_http(e)
    return keys


# ─── Routes ──────────────────────────────────────────────────────────────────

@router.post("/send", response_model=SendMessageResponse)
async def send_message(
    body: SendMessageRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    own_keys = await _check_limits(db, current_user.id)
    conv = await _get_or_create_conversation(
        db, current_user.id, body.conversation_id, body.message, body.agent_id
    )

    history = await _load_history(db, conv.id)
    trace = Trace(current_user.id, conv.id, body.message)
    model_message, attachments, images, system_extra, act = await _prepare(db, current_user.id, conv, body, trace)

    # Save user message
    user_msg = Message(
        conversation_id=conv.id,
        role="user",
        content=body.message,
    )
    db.add(user_msg)
    # Commit before calling the model: never hold a DB transaction open for the length of an AI reply.
    # Like /stream, the user's message is kept even if no model can answer.
    await db.commit()
    conv_id = conv.id

    # Route through Universal Model Bridge
    try:
        async with fair_use.slot(current_user.id):
            response = await route_and_complete(
                conversation_messages=history,
                new_user_message=model_message,
                user_id=current_user.id,
                attachments=attachments,
                images=images,
                stream=False,
                own_keys=own_keys,
                system_extra=system_extra,
                trace=trace,
            )
        mf = memory.MemoryFilter()
        response.content = (mf.feed(response.content) + mf.finish()).rstrip()
        response.content += await _after(db, current_user.id, conv_id, mf, trace, act)
        if "memory" in act.tools:
            await memory.save(db, current_user.id, mf.facts)
        for raw in mf.schedules if "schedule" in act.tools else []:
            await tasks.create_from_marker(db, current_user.id, raw, body.timezone)
    except fair_use.LimitError as e:
        await trace.save("", error=str(e))
        raise _limit_http(e)
    except InputTooLongError as e:
        await trace.save("", error=str(e))
        raise HTTPException(status_code=413, detail=str(e))
    except (NoEligibleModelError, AllProvidersCapacityError) as e:
        await trace.save("", error=str(e))
        raise HTTPException(status_code=503, detail=str(e))
    except Exception as e:
        logger.error("Unexpected routing error: %s", e, exc_info=True)
        await trace.save("", error=f"{type(e).__name__}: {e}")
        raise HTTPException(status_code=500, detail="An unexpected error occurred")
    await trace.save(response.content)

    # Save assistant response
    assistant_msg = Message(
        conversation_id=conv_id,
        role="assistant",
        content=response.content,
        model_id=response.model_id,
        provider=response.provider,
    )
    db.add(assistant_msg)
    await db.commit()
    await db.refresh(assistant_msg)

    return SendMessageResponse(
        conversation_id=conv_id,
        message=MessageOut(
            id=assistant_msg.id,
            role="assistant",
            content=response.content,
            model_id=response.model_id,
            provider=response.provider,
        ),
    )


@router.post("/stream")
async def stream_message(
    body: SendMessageRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Streams the assistant response as Server-Sent Events.
    Frontend reads event: data lines and assembles the message.
    """
    own_keys = await _check_limits(db, current_user.id)
    conv = await _get_or_create_conversation(
        db, current_user.id, body.conversation_id, body.message, body.agent_id
    )
    conv_id = conv.id

    history = await _load_history(db, conv_id)
    trace = Trace(current_user.id, conv_id, body.message)
    model_message, attachments, images, system_extra, act = await _prepare(db, current_user.id, conv, body, trace)

    # Save user message immediately
    user_msg = Message(
        conversation_id=conv_id,
        role="user",
        content=body.message,
    )
    db.add(user_msg)
    available = {k: v for k, v in (await agent.tools(db, current_user.id)).items()
                 if {"web_search": "web", "read_email": "email"}[k] in act.tools}
    if "Web search results for" in system_extra:
        available.pop("web_search", None)  # already searched for this message: a second search only doubles the wait
    await db.commit()

    async def event_generator():
        try:
            async for event in _events():
                yield event
        except BaseException:  # the browser left or the connection dropped mid-reply
            trace.save_if_unsaved("Stopped: the user left or the connection dropped before the reply finished")
            raise
        trace.save_if_unsaved("Stopped before the reply finished")

    async def _events():
        import json

        # Send conversation_id first so frontend can track it
        yield f"data: {json.dumps({'type': 'meta', 'conversation_id': conv_id})}\n\n"

        full_content = []
        mf = memory.MemoryFilter()
        model_id_used = None
        provider_used = None
        model_name = None

        try:
            # Held for the whole reply, so parallel tabs/devices share the user's concurrency limit.
            async with fair_use.slot(current_user.id):
                scratch: list[dict] = []  # the agent's tool calls and results this turn
                limit = agent.max_calls()
                for step in range(limit + 1):
                    stream = await route_and_complete(
                        conversation_messages=history,
                        new_user_message=model_message,
                        user_id=current_user.id,
                        attachments=attachments,
                        images=images,
                        stream=True,
                        own_keys=own_keys,
                        system_extra=system_extra + agent.instructions(available, limit - step),
                        trace=trace,
                        scratch=scratch,
                        step=step,
                    )
                    model_id_used, provider_used = stream.model.model_id, stream.model.provider
                    model_name = stream.model.display_name
                    asked, said = len(mf.tools), []
                    async for chunk in stream:
                        text = mf.feed(chunk.delta) if chunk.delta else ""
                        if text:
                            said.append(text)
                            full_content.append(text)
                            yield f"data: {json.dumps({'type': 'delta', 'content': text})}\n\n"
                    if tail := mf.finish():
                        said.append(tail)
                        full_content.append(tail)
                        yield f"data: {json.dumps({'type': 'delta', 'content': tail})}\n\n"
                    if len(mf.tools) == asked or step == limit or not available:
                        break  # the final answer
                    raw = mf.tools[asked]
                    name, arg = agent.parse(raw)
                    yield f"data: {json.dumps({'type': 'step', 'id': step, 'label': agent.LABELS.get(name, name), 'detail': arg[:200], 'done': False})}\n\n"
                    async with db.begin():  # keep the session's transactions clean for the saves below
                        label, detail, result = await agent.run(db, current_user.id, raw, available, trace)
                    yield f"data: {json.dumps({'type': 'step', 'id': step, 'label': label, 'detail': detail, 'done': True})}\n\n"
                    scratch += [{"role": "assistant", "content": "".join(said) + f"[[tool: {raw}]]"},
                                {"role": "user", "content": f"Result of {name}:\n{result}\n\n"
                                                            "Continue: use another tool if you need one, or give your final answer."}]

        except (fair_use.LimitError, InputTooLongError, NoEligibleModelError, AllProvidersCapacityError) as e:
            await trace.save("".join(full_content), error=str(e))
            yield f"data: {json.dumps({'type': 'error', 'detail': str(e)})}\n\n"
            return
        except Exception as e:
            logger.error("Stream error: %s", e, exc_info=True)
            await trace.save("".join(full_content), error=f"{type(e).__name__}: {e}")
            yield f"data: {json.dumps({'type': 'error', 'detail': 'An unexpected error occurred'})}\n\n"
            return

        if extra := await _after(db, current_user.id, conv_id, mf, trace, act):
            full_content.append(extra)
            yield f"data: {json.dumps({'type': 'delta', 'content': extra})}\n\n"

        # Save complete assistant message
        final_content = "".join(full_content).rstrip()
        with trace.step("Save reply, memory & tasks", kind="data") as st:
            async with db.begin():
                db.add(Message(
                    conversation_id=conv_id,
                    role="assistant",
                    content=final_content,
                    model_id=model_id_used,
                    provider=provider_used,
                ))
                saved = await memory.save(db, current_user.id, mf.facts) if "memory" in act.tools else []
                made = [t for raw in (mf.schedules if "schedule" in act.tools else [])
                        if (t := await tasks.create_from_marker(db, current_user.id, raw, body.timezone))]
                made = [tasks.out(t) for t in made]
            st["detail"] = f"{len(saved)} new fact(s), {len(made)} new task(s)"
        await trace.save(final_content)
        if made:
            yield f"data: {json.dumps({'type': 'task', 'created': made})}\n\n"
        if saved:
            yield f"data: {json.dumps({'type': 'memory', 'saved': saved})}\n\n"

        yield f"data: {json.dumps({'type': 'done', 'model': model_name})}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/conversations", response_model=list[ConversationOut])
async def list_conversations(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(
        select(Conversation)
        .where(Conversation.user_id == current_user.id)
        .order_by(Conversation.updated_at.desc())
        .limit(50)
    )
    return [
        ConversationOut(
            id=c.id,
            title=c.title,
            updated_at=c.updated_at.isoformat(),
            agent_id=c.agent_id,
        )
        for c in result.scalars().all()
    ]


@router.get("/conversations/{conversation_id}")
async def get_conversation(
    conversation_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(
        select(Conversation).where(
            Conversation.id == conversation_id,
            Conversation.user_id == current_user.id,
        )
    )
    conv = result.scalar_one_or_none()
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found")

    msgs_result = await db.execute(
        select(Message)
        .where(Message.conversation_id == conversation_id)
        .order_by(Message.created_at)
    )
    messages = [
        {"id": m.id, "role": m.role, "content": m.content, "model_id": m.model_id}
        for m in msgs_result.scalars().all()
    ]

    return {"id": conv.id, "title": conv.title, "agent_id": conv.agent_id, "messages": messages}


@router.delete("/conversations/{conversation_id}")
async def delete_conversation(
    conversation_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(
        select(Conversation).where(
            Conversation.id == conversation_id,
            Conversation.user_id == current_user.id,
        )
    )
    conv = result.scalar_one_or_none()
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found")

    await db.execute(delete(Message).where(Message.conversation_id == conversation_id))
    await db.delete(conv)
    await db.commit()
    return {"detail": "Deleted"}
