"""Migration and schema constraint tests for 0005_chat_messages."""

from __future__ import annotations

import uuid

import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.conftest import run_alembic

pytestmark = pytest.mark.db


async def test_chat_migration_upgrade_downgrade_and_reupgrade(live_database: str) -> None:
    await run_alembic(command.downgrade, live_database, "0004_predictions_and_leaderboard")
    await run_alembic(command.upgrade, live_database, "head")
    await run_alembic(command.downgrade, live_database, "0004_predictions_and_leaderboard")
    await run_alembic(command.upgrade, live_database, "head")


async def test_chat_table_constraints_and_partial_unique_index(live_engine: AsyncEngine) -> None:
    uid = uuid.uuid4()
    async with live_engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO match_streams (id, public_id, root_seed, interval_ms) "
                "VALUES (1, 'demo', 2026, 2800) ON CONFLICT DO NOTHING"
            )
        )
        await conn.execute(
            text(
                "INSERT INTO users (id, email, name, password_hash, role) "
                "VALUES (:id, :email, 'Tester', 'hash', 'fan')"
            ),
            {"id": uid, "email": f"{uid}@example.com"},
        )

    # Approved message without approved_seq violates ck_chat_messages_approved_seq.
    with pytest.raises(IntegrityError):
        async with live_engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO chat_messages (stream_id, user_id, text, status, decided_at) "
                    "VALUES (1, :u, 'hello', 'approved', clock_timestamp())"
                ),
                {"u": uid},
            )

    # Rejected message without category violates ck_chat_messages_rejected_category.
    with pytest.raises(IntegrityError):
        async with live_engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO chat_messages (stream_id, user_id, text, status, decided_at) "
                    "VALUES (1, :u, 'bad', 'rejected', clock_timestamp())"
                ),
                {"u": uid},
            )

    # Duplicate approved_seq for same stream violates uq_chat_messages_approved_seq.
    async with live_engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO chat_messages (stream_id, user_id, text, status, category, "
                "approved_seq, decided_at) VALUES (1, :u, 'one', 'approved', 'none', 1, "
                "clock_timestamp())"
            ),
            {"u": uid},
        )
    with pytest.raises(IntegrityError):
        async with live_engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO chat_messages (stream_id, user_id, text, status, category, "
                    "approved_seq, decided_at) VALUES (1, :u, 'two', 'approved', 'none', 1, "
                    "clock_timestamp())"
                ),
                {"u": uid},
            )

    # Unknown user FK fails.
    with pytest.raises(IntegrityError):
        async with live_engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO chat_messages (stream_id, user_id, text, status) "
                    "VALUES (1, :u, 'orphan', 'pending')"
                ),
                {"u": uuid.uuid4()},
            )

    # Negative latency fails check constraint.
    with pytest.raises(IntegrityError):
        async with live_engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO chat_messages (stream_id, user_id, text, status, latency_ms) "
                    "VALUES (1, :u, 'neg', 'pending', -1)"
                ),
                {"u": uid},
            )
