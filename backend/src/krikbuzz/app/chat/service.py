"""Chat application service orchestrating validation, rolling rate limit, moderation, storage,
and post-commit WebSocket publication.
"""

import logging
import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from krikbuzz.app.chat.moderation import ModerationService, ModerationUnavailable
from krikbuzz.app.live.payload import control_frame, iso
from krikbuzz.app.live.runtime import LiveRuntime
from krikbuzz.domain.chat import ChatValidationError, normalize_and_validate
from krikbuzz.errors import AppError
from krikbuzz.infra.db import chat as chat_db
from krikbuzz.infra.db import live as live_db
from krikbuzz.infra.db.chat import ChatMessageRow, RateLimitExceeded

log = logging.getLogger(__name__)


class ChatRejectedError(AppError):
    """HTTP 422 response carrying the moderation rejection category."""

    status_code = 422
    code = "MESSAGE_REJECTED"

    def __init__(self, category: str) -> None:
        super().__init__(
            "Message rejected by moderation",
            code="MESSAGE_REJECTED",
            status_code=422,
        )
        self.category = category


def serialize_chat_message(
    row: ChatMessageRow, match_id: str = live_db.PUBLIC_ID
) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "matchId": match_id,
        "cycle": row.cycle_no,
        "user": {"id": str(row.user_id), "name": row.user_name},
        "text": row.text,
        "createdAt": iso(row.decided_at),
        "cursor": row.approved_seq,
    }


def chat_event_frame(row: ChatMessageRow, match_id: str = live_db.PUBLIC_ID) -> str:
    """WebSocket `chat` event frame. Deliberately omits top-level `seq` (reserved for `ball`)."""
    message = serialize_chat_message(row, match_id)
    return control_frame("chat", matchId=match_id, message=message)


class ChatService:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        moderation: ModerationService,
        *,
        window_s: float = chat_db.CHAT_WINDOW_S,
        max_per_window: int = chat_db.CHAT_MAX_PER_WINDOW,
    ) -> None:
        self._sessions = sessions
        self._moderation = moderation
        self._window_s = window_s
        self._max_per_window = max_per_window

    async def post_message(
        self,
        *,
        match_id: str,
        user_id: uuid.UUID,
        raw_text: object,
        runtime: LiveRuntime | None,
    ) -> dict[str, Any]:
        """Pipeline: validate -> reserve rolling slot -> moderate -> persist -> broadcast."""
        if match_id != live_db.PUBLIC_ID:
            raise AppError("Match not found", code="MATCH_NOT_FOUND", status_code=404)

        try:
            text = normalize_and_validate(raw_text)
        except ChatValidationError as exc:
            raise AppError(exc.detail, code=exc.code, status_code=400) from exc

        # Step 5: short transaction holding ONLY this user's row lock.
        async with self._sessions() as session, session.begin():
            reservation = await chat_db.reserve_slot(
                session,
                user_id=user_id,
                message_text=text,
                window_s=self._window_s,
                max_per_window=self._max_per_window,
            )

        if isinstance(reservation, RateLimitExceeded):
            raise AppError(
                "You are sending messages too quickly; please wait a moment",
                code="RATE_LIMITED",
                status_code=429,
                headers={"Retry-After": str(reservation.retry_after_s)},
            )

        # Step 6: moderate strictly outside any database transaction or pooled connection.
        try:
            decision = await self._moderation.moderate(text)
        except ModerationUnavailable as exc:
            await self._release_quietly(reservation.message_id)
            raise AppError(
                "Chat moderation is temporarily unavailable; message was not sent",
                code="MODERATION_UNAVAILABLE",
                status_code=503,
                headers={"Retry-After": "5"},
            ) from exc

        # Step 7: persist final decision.
        if not decision.allowed:
            async with self._sessions() as session, session.begin():
                await chat_db.reject_message(
                    session,
                    message_id=reservation.message_id,
                    category=decision.category,
                    provider=decision.provider,
                    latency_ms=decision.latency_ms,
                )
            raise ChatRejectedError(decision.category)

        async with self._sessions() as session, session.begin():
            approved = await chat_db.approve_message(
                session,
                message_id=reservation.message_id,
                provider=decision.provider,
                latency_ms=decision.latency_ms,
                outbox_frame_builder=lambda r: chat_event_frame(r, match_id),
            )
        if approved is None:
            raise AppError(
                "Chat message could not be finalized; please retry",
                code="MODERATION_UNAVAILABLE",
                status_code=503,
                headers={"Retry-After": "2"},
            )
        row, outbox_id, frame = approved

        # Step 8: publish strictly after commit succeeded.
        if runtime is not None and runtime.ready:
            channel = runtime.hub.channels[live_db.PUBLIC_ID]
            channel.ingest_event(frame)
            await runtime.bus.publish_event(frame)
            try:
                await runtime.service.publish_outbox([outbox_id])
            except Exception as exc:
                log.warning(
                    "chat_outbox_mark_failed",
                    extra={"error_type": type(exc).__name__, "outbox_id": outbox_id},
                )

        return serialize_chat_message(row, match_id)

    async def get_history(
        self,
        *,
        match_id: str,
        limit: int = 50,
        before_id: int | None = None,
        after_cursor: int | None = None,
    ) -> dict[str, Any]:
        if match_id != live_db.PUBLIC_ID:
            raise AppError("Match not found", code="MATCH_NOT_FOUND", status_code=404)
        if before_id is not None and after_cursor is not None:
            raise AppError(
                "Provide at most one of 'before' or 'after'",
                code="VALIDATION_ERROR",
                status_code=400,
            )
        async with self._sessions() as session:
            page = await chat_db.list_approved_history(
                session,
                limit=limit,
                before_id=before_id,
                after_cursor=after_cursor,
            )
        messages = [serialize_chat_message(r, match_id) for r in page.rows]
        next_cursor = page.rows[-1].approved_seq if page.rows else None
        return {
            "messages": messages,
            "hasMore": page.has_more,
            "nextCursor": next_cursor,
        }

    async def cleanup_expired(self) -> list[tuple[int, str]]:
        """Leader maintenance hook: drop stale pending reservations and redact old rejected text."""
        async with self._sessions() as session, session.begin():
            deleted, redacted = await chat_db.cleanup_expired(session)
        if deleted or redacted:
            log.info(
                "chat_cleanup",
                extra={"deleted_pending": deleted, "redacted_rejected": redacted},
            )
        return []

    async def _release_quietly(self, message_id: int) -> None:
        try:
            async with self._sessions() as session, session.begin():
                await chat_db.release_slot(session, message_id=message_id)
        except Exception as exc:
            log.warning(
                "chat_slot_release_failed",
                extra={"error_type": type(exc).__name__, "message_id": message_id},
            )
