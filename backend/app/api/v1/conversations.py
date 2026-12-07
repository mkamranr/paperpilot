import uuid
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Query, Response, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.api.deps import CurrentPrincipal, DbSession
from app.core import locks
from app.services.chat_service import ChatService, message_json

router = APIRouter(tags=["chat"])


class ConversationCreate(BaseModel):
    document_ids: list[uuid.UUID] = Field(min_length=1, max_length=20)
    title: str | None = Field(default=None, max_length=200)


class ConversationUpdate(BaseModel):
    title: str = Field(min_length=1, max_length=200)


class DocumentRef(BaseModel):
    id: uuid.UUID
    filename: str
    file_type: str
    page_count: int | None


class ConversationOut(BaseModel):
    id: uuid.UUID
    title: str
    created_at: datetime
    updated_at: datetime
    question_count: int = 0
    documents: list[DocumentRef] = []


class ConversationDetail(ConversationOut):
    messages: list[dict]


class AskRequest(BaseModel):
    content: str = Field(min_length=1, max_length=4000)


class FeedbackRequest(BaseModel):
    rating: Literal["helpful", "not_helpful"]
    comment: str | None = Field(default=None, max_length=2000)


async def _out(service: ChatService, conv, n: int = 0) -> ConversationOut:  # type: ignore[no-untyped-def]
    docs = await service.documents(conv.id)
    return ConversationOut(
        id=conv.id,
        title=conv.title,
        created_at=conv.created_at,
        updated_at=conv.updated_at,
        question_count=n,
        documents=[
            DocumentRef(
                id=d.id, filename=d.filename, file_type=d.file_type, page_count=d.page_count
            )
            for d in docs
        ],
    )


@router.post("/conversations", response_model=ConversationOut, status_code=201)
async def create_conversation(
    body: ConversationCreate, principal: CurrentPrincipal, db: DbSession
) -> ConversationOut:
    service = ChatService(db)
    conv = await service.create(principal, body.document_ids, body.title)
    return await _out(service, conv)


@router.get("/conversations", response_model=list[ConversationOut])
async def list_conversations(
    principal: CurrentPrincipal,
    db: DbSession,
    document_id: uuid.UUID | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> list[ConversationOut]:
    service = ChatService(db)
    return [
        await _out(service, c, n)
        for c, n in await service.list_for(principal, document_id, limit, offset)
    ]


@router.get("/conversations/{conversation_id}", response_model=ConversationDetail)
async def get_conversation(
    conversation_id: uuid.UUID, principal: CurrentPrincipal, db: DbSession
) -> ConversationDetail:
    service = ChatService(db)
    conv = await service.get(principal, conversation_id)
    base = await _out(service, conv)
    msgs = [message_json(m) for m in await service.messages(conv.id)]
    return ConversationDetail(**base.model_dump(), messages=msgs)


@router.patch("/conversations/{conversation_id}", response_model=ConversationOut)
async def rename_conversation(
    conversation_id: uuid.UUID,
    body: ConversationUpdate,
    principal: CurrentPrincipal,
    db: DbSession,
) -> ConversationOut:
    service = ChatService(db)
    return await _out(service, await service.rename(principal, conversation_id, body.title))


@router.delete("/conversations/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_conversation(
    conversation_id: uuid.UUID, principal: CurrentPrincipal, db: DbSession
) -> Response:
    await ChatService(db).delete(principal, conversation_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


async def _stream(principal, db, conversation_id, content, regenerate) -> StreamingResponse:  # type: ignore[no-untyped-def]
    from app.services.quota_service import guard_ai

    await guard_ai(db, principal.user_id)
    service = ChatService(db)
    turn = await service.prepare(principal, conversation_id, content, regenerate)
    try:
        await db.commit()
    except Exception:
        await locks.release(f"generate:{principal.user_id}", turn.lock_token)
        raise
    return StreamingResponse(
        ChatService(db).stream_answer(principal, turn),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


@router.post(
    "/conversations/{conversation_id}/messages",
    responses={200: {"content": {"text/event-stream": {}}}},
)
async def ask(
    conversation_id: uuid.UUID, body: AskRequest, principal: CurrentPrincipal, db: DbSession
) -> StreamingResponse:
    """Streams the answer as Server-Sent Events on this same request (spec §9.3):
    `meta` (message ids) → `sources` → `token`* → `final` (validated message with citations,
    or `error`) → `done`."""
    return await _stream(principal, db, conversation_id, body.content, None)


@router.post("/conversations/{conversation_id}/messages/{message_id}/regenerate")
async def regenerate(
    conversation_id: uuid.UUID,
    message_id: uuid.UUID,
    principal: CurrentPrincipal,
    db: DbSession,
) -> StreamingResponse:
    return await _stream(principal, db, conversation_id, None, message_id)


@router.post("/messages/{message_id}/feedback", status_code=status.HTTP_204_NO_CONTENT)
async def feedback(
    message_id: uuid.UUID, body: FeedbackRequest, principal: CurrentPrincipal, db: DbSession
) -> Response:
    await ChatService(db).feedback(principal, message_id, body.rating, body.comment)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
