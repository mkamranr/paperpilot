"""Document chat (spec §4.4): conversations scoped to one or more of the user's documents,
answers streamed over SSE, every factual sentence validated against cited passages."""

import asyncio
import json
import time
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.prompts.registry import get_prompt
from app.ai.providers.embeddings import EmbeddingUnavailableError
from app.ai.providers.llm import ChatMessage, LLMUnavailableError, StreamStats, get_llm
from app.ai.rag.citations import ValidatedAnswer, validate
from app.ai.rag.retrieval import Retrieval, format_passages, retrieve
from app.core import locks, rate_limit
from app.core.config import get_settings
from app.core.errors import AppError, ConflictError, NotFoundError
from app.core.logging import get_logger
from app.core.principal import Principal
from app.core.security import utcnow
from app.db.session import get_sessionmaker
from app.document_processing.normalization.text import guess_language
from app.models.chat import Conversation, ConversationDocument, Message, MessageFeedback
from app.models.document import Document, DocumentStatus
from app.repositories.base import OwnedRepository
from app.repositories.documents import DocumentRepository, UsageRepository

log = get_logger(__name__)

NOT_FOUND_TEXT = {
    "en": "I couldn't find this in the selected document(s).",
    "ar": "لم أجد هذه المعلومة في المستندات المحددة.",
}
FAILED_TEXT = {
    "en": "The answer could not be generated because the AI model is unavailable. "
    "Please try again shortly.",
    "ar": "تعذّر إنشاء الإجابة لأن نموذج الذكاء الاصطناعي غير متاح. يرجى المحاولة لاحقاً.",
}


class GenerationInProgressError(AppError):
    status_code = 409
    code = "generation_in_progress"
    message = "An answer is still being generated. Wait for it to finish."


class DocumentsNotReadyError(ConflictError):
    code = "documents_not_ready"


class ConversationRepository(OwnedRepository[Conversation]):
    model = Conversation


def _lang(text: str) -> str:
    return "ar" if guess_language(text, min_letters=3) in ("ar", "mixed") else "en"


def sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False, default=str)}\n\n"


def message_json(m: Message) -> dict:
    return {
        "id": str(m.id),
        "conversation_id": str(m.conversation_id),
        "role": m.role,
        "content": m.content,
        "citations": m.citations,
        "segments": (m.metadata_ or {}).get("segments", []),
        "status": m.status,
        "model_name": m.model_name,
        "prompt_version": m.prompt_version,
        "reply_to_id": str(m.reply_to_id) if m.reply_to_id else None,
        "created_at": m.created_at.isoformat() if m.created_at else None,
    }


@dataclass
class PreparedTurn:
    conversation_id: uuid.UUID
    user_message_id: uuid.UUID
    assistant_message_id: uuid.UUID
    question: str
    previous_question: str | None
    history: list[tuple[str, str]]
    document_ids: list[uuid.UUID]
    lock_token: str


class ChatService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.conversations = ConversationRepository(session)
        self.docs = DocumentRepository(session)

    # ------------------------------------------------------------------ conversations
    async def _check_documents(self, principal: Principal, ids: list[uuid.UUID]) -> list[Document]:
        docs = [await self.docs.get_for(principal, i) for i in dict.fromkeys(ids)]  # 404s
        not_ready = [
            d.filename for d in docs if d.status != DocumentStatus.READY or not d.chunk_count
        ]
        if not_ready:
            raise DocumentsNotReadyError(
                "These documents aren't ready for questions yet: " + ", ".join(not_ready)
            )
        return docs

    async def create(
        self, principal: Principal, document_ids: list[uuid.UUID], title: str | None
    ) -> Conversation:
        await self._check_documents(principal, document_ids)
        conv = Conversation(
            owner_id=principal.user_id,
            organization_id=principal.organization_id,
            # Untitled conversations take their first question as the title.
            title=(title or "New conversation")[:200],
        )
        self.session.add(conv)
        await self.session.flush()
        self.session.add_all(
            ConversationDocument(conversation_id=conv.id, document_id=d)
            for d in dict.fromkeys(document_ids)
        )
        await self.session.flush()
        return conv

    async def get(self, principal: Principal, conversation_id: uuid.UUID) -> Conversation:
        return await self.conversations.get_for(principal, conversation_id)

    async def document_ids(self, conversation_id: uuid.UUID) -> list[uuid.UUID]:
        """Documents still available (deleted ones silently drop out of scope)."""
        stmt = (
            select(ConversationDocument.document_id)
            .join(Document, Document.id == ConversationDocument.document_id)
            .where(
                ConversationDocument.conversation_id == conversation_id,
                Document.deleted_at.is_(None),
            )
        )
        return list((await self.session.execute(stmt)).scalars())

    async def documents(self, conversation_id: uuid.UUID) -> list[Document]:
        ids = await self.document_ids(conversation_id)
        if not ids:
            return []
        rows = await self.session.execute(select(Document).where(Document.id.in_(ids)))
        return list(rows.scalars())

    async def list_for(
        self, principal: Principal, document_id: uuid.UUID | None, limit: int, offset: int
    ) -> list[tuple[Conversation, int]]:
        stmt = self.conversations.scoped(principal)
        if document_id is not None:
            stmt = stmt.where(
                Conversation.id.in_(
                    select(ConversationDocument.conversation_id).where(
                        ConversationDocument.document_id == document_id
                    )
                )
            )
        counts = (
            select(Message.conversation_id, func.count().label("n"))
            .where(Message.role == "user")
            .group_by(Message.conversation_id)
            .subquery()
        )
        stmt = (
            stmt.add_columns(func.coalesce(counts.c.n, 0))
            .outerjoin(counts, counts.c.conversation_id == Conversation.id)
            .order_by(Conversation.updated_at.desc())
            .limit(limit)
            .offset(offset)
        )
        return [(c, int(n)) for c, n in (await self.session.execute(stmt)).all()]

    async def messages(self, conversation_id: uuid.UUID) -> list[Message]:
        stmt = (
            select(Message)
            .where(Message.conversation_id == conversation_id, Message.status != "superseded")
            .order_by(Message.created_at, Message.role.desc())  # user before assistant
        )
        return list((await self.session.execute(stmt)).scalars())

    async def rename(self, principal: Principal, cid: uuid.UUID, title: str) -> Conversation:
        conv = await self.get(principal, cid)
        conv.title = title.strip()[:200] or conv.title
        return conv

    async def delete(self, principal: Principal, cid: uuid.UUID) -> None:
        """Hard delete: conversations may contain personal data from documents."""
        conv = await self.get(principal, cid)
        await self.session.execute(delete(Conversation).where(Conversation.id == conv.id))

    async def feedback(
        self, principal: Principal, message_id: uuid.UUID, rating: str, comment: str | None
    ) -> None:
        msg = await self.session.get(Message, message_id)
        if msg is None or msg.role != "assistant":
            raise NotFoundError()
        await self.get(principal, msg.conversation_id)  # ownership (404 otherwise)
        existing = (
            await self.session.execute(
                select(MessageFeedback).where(
                    MessageFeedback.message_id == message_id,
                    MessageFeedback.user_id == principal.user_id,
                )
            )
        ).scalar_one_or_none()
        if existing is None:
            self.session.add(
                MessageFeedback(
                    message_id=message_id,
                    user_id=principal.user_id,
                    rating=rating,
                    comment=comment,
                )
            )
        else:
            existing.rating, existing.comment = rating, comment

    # ------------------------------------------------------------------ asking
    async def prepare(
        self,
        principal: Principal,
        conversation_id: uuid.UUID,
        content: str | None,
        regenerate: uuid.UUID | None = None,
    ) -> PreparedTurn:
        """Validates, stores the user message and a placeholder answer, takes the per-user
        generation lock. Runs inside the request transaction (committed by the caller)."""
        s = get_settings()
        conv = await self.get(principal, conversation_id)
        doc_ids = await self.document_ids(conv.id)
        if not doc_ids:
            raise DocumentsNotReadyError("The documents in this conversation were deleted.")
        await rate_limit.enforce(f"chat:{principal.user_id}", s.chat_messages_per_minute)

        history_msgs = await self.messages(conv.id)
        if regenerate is not None:
            old = next(
                (m for m in history_msgs if m.id == regenerate and m.role == "assistant"), None
            )
            if old is None or old.reply_to_id is None:
                raise NotFoundError()
            last_answer = next(m for m in reversed(history_msgs) if m.role == "assistant")
            if old.id != last_answer.id:
                raise ConflictError("Only the latest answer can be regenerated.", code="not_latest")
            user_msg = next(m for m in history_msgs if m.id == old.reply_to_id)
            old.status = "superseded"
            question = user_msg.content
            cutoff = history_msgs.index(user_msg)
        else:
            question = (content or "").strip()
            if not question:
                raise AppError("Please type a question.", code="empty_question")
            user_msg = Message(conversation_id=conv.id, role="user", content=question[:4000])
            self.session.add(user_msg)
            cutoff = len(history_msgs)
            if not history_msgs and conv.title in ("New conversation",):
                conv.title = question[:80]

        token = await locks.acquire(f"generate:{principal.user_id}", ttl=s.llm_timeout_seconds + 60)
        if token is None:
            raise GenerationInProgressError()

        prior = history_msgs[:cutoff]
        pairs: list[tuple[str, str]] = []
        for i, m in enumerate(prior):
            if m.role == "user":
                answer = next(
                    (
                        a
                        for a in prior[i + 1 :]
                        if a.role == "assistant"
                        and a.reply_to_id == m.id
                        and a.status in ("complete",)
                    ),
                    None,
                )
                if answer is not None:
                    pairs.append((m.content, answer.content))
        previous_question = next((m.content for m in reversed(prior) if m.role == "user"), None)

        await self.session.flush()
        assistant = Message(
            conversation_id=conv.id,
            role="assistant",
            content="",
            status="streaming",
            reply_to_id=user_msg.id,
        )
        self.session.add(assistant)
        conv.updated_at = utcnow()
        await self.session.flush()
        return PreparedTurn(
            conv.id,
            user_msg.id,
            assistant.id,
            question,
            previous_question,
            pairs[-s.rag_history_turns :],
            doc_ids,
            token,
        )

    async def stream_answer(self, principal: Principal, turn: PreparedTurn) -> AsyncIterator[str]:
        """SSE events: meta → token* → final (or error) → done. The assistant message is always
        persisted, including when the client disconnects mid-answer."""
        s = get_settings()
        lang = _lang(turn.question)
        llm = get_llm()
        prompt = get_prompt("document_qa")
        stats = StreamStats()
        raw: list[str] = []
        outcome: dict = {
            "status": "failed",
            "content": FAILED_TEXT[lang],
            "validated": None,
            "retrieval": None,
            "error": None,
        }
        started = time.monotonic()
        try:
            yield sse(
                "meta",
                {
                    "user_message_id": turn.user_message_id,
                    "assistant_message_id": turn.assistant_message_id,
                },
            )
            async with get_sessionmaker()() as session:
                retrieval = await retrieve(
                    session, principal, turn.question, turn.document_ids, turn.previous_question
                )
            outcome["retrieval"] = retrieval
            if not retrieval.sufficient:
                outcome.update(status="not_found", content=NOT_FOUND_TEXT[lang])
            else:
                yield sse("sources", {"count": len(retrieval.passages)})
                history = "".join(
                    f"Previous question: {q}\nPrevious answer: {a}\n\n" for q, a in turn.history
                )
                system, user = prompt.render(
                    passages=format_passages(retrieval.passages),
                    history=history,
                    question=turn.question,
                    answer_language="Arabic" if lang == "ar" else "English",
                )
                async for piece in llm.stream(
                    [ChatMessage("system", system), ChatMessage("user", user)],
                    temperature=s.default_temperature,
                    max_tokens=s.max_output_tokens,
                    stats=stats,
                ):
                    raw.append(piece)
                    yield sse("token", {"text": piece})
                validated = validate(
                    "".join(raw), retrieval.passages, strict=s.citation_mode == "strict"
                )
                outcome["validated"] = validated
                if validated.status == "not_found":
                    outcome.update(status="not_found", content=NOT_FOUND_TEXT[lang])
                else:
                    outcome.update(status="complete", content=validated.text)
        except (LLMUnavailableError, EmbeddingUnavailableError) as exc:
            log.warning("answer_failed", error=type(exc).__name__)
            outcome["error"] = type(exc).__name__
            yield sse("error", {"code": "ai_unavailable", "message": FAILED_TEXT[lang]})
        except asyncio.CancelledError:
            outcome.update(status="incomplete", content="".join(raw))
            raise
        finally:
            message = await asyncio.shield(
                self._finish(principal, turn, outcome, llm.name, prompt.id, stats, started, raw)
            )
            await locks.release(f"generate:{principal.user_id}", turn.lock_token)
        yield sse("final", message)
        yield sse("done", {})

    async def _finish(self, principal, turn, outcome, model, prompt_id, stats, started, raw):  # type: ignore[no-untyped-def]
        validated: ValidatedAnswer | None = outcome["validated"]
        retrieval: Retrieval | None = outcome["retrieval"]
        meta = {
            "segments": [s.__dict__ for s in validated.segments] if validated else [],
            "invalid_markers": validated.invalid_markers if validated else [],
            "unsupported_count": validated.unsupported_count if validated else 0,
            "raw_answer": "".join(raw)[:20000],
            "retrieval": {
                "query": retrieval.query,
                "candidates": retrieval.candidates,
                "reranked": retrieval.reranked,
                "top_score": retrieval.top_score,
                "passages": [
                    {"marker": p.marker, "chunk_id": p.chunk_id, "score": p.score}
                    for p in retrieval.passages.values()
                ],
                "notes": retrieval.notes,
            }
            if retrieval
            else None,
            "timing": {
                "total_seconds": round(time.monotonic() - started, 3),
                "first_token_seconds": stats.first_token_seconds,
            },
            "tokens": {"prompt": stats.prompt_tokens, "completion": stats.completion_tokens},
            "error": outcome["error"],
        }
        async with get_sessionmaker()() as session:
            msg = await session.get(Message, turn.assistant_message_id)
            assert msg is not None
            msg.content = outcome["content"]
            msg.status = outcome["status"]
            msg.citations = (
                [c.__dict__ for c in validated.citations]
                if validated and outcome["status"] == "complete"
                else []
            )
            msg.metadata_ = meta
            msg.model_name = model if raw else None
            msg.prompt_version = prompt_id if raw else None
            usage = UsageRepository(session)
            await usage.record(principal.user_id, "chat_questions", 1)
            if stats.prompt_tokens or stats.completion_tokens:
                await usage.record(
                    principal.user_id,
                    "llm_tokens",
                    (stats.prompt_tokens or 0) + (stats.completion_tokens or 0),
                )
            await session.commit()
            return message_json(msg)
