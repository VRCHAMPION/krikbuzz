"""User queries. The database constraints, not these functions, are what enforce uniqueness."""

import uuid

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from krikbuzz.infra.db.models import ROLE_ADMIN, ROLE_FAN, User


async def create_user(
    session: AsyncSession, *, email: str, name: str, password_hash: str, role: str = ROLE_FAN
) -> User | None:
    """Insert a user, or return None when the email is already registered.

    ``ON CONFLICT DO NOTHING`` makes concurrent signups for one email race safely in the
    database: exactly one row is created and the losers get None.
    """
    statement = (
        pg_insert(User)
        .values(email=email, name=name, password_hash=password_hash, role=role)
        .on_conflict_do_nothing(index_elements=[User.email])
        .returning(User)
    )
    return (await session.execute(statement)).scalar_one_or_none()


async def get_by_email(session: AsyncSession, email: str) -> User | None:
    return (await session.execute(select(User).where(User.email == email))).scalar_one_or_none()


async def get_by_id(session: AsyncSession, user_id: uuid.UUID) -> User | None:
    return await session.get(User, user_id)


async def set_password_hash(session: AsyncSession, user_id: uuid.UUID, password_hash: str) -> None:
    await session.execute(
        update(User)
        .where(User.id == user_id)
        .values(password_hash=password_hash, updated_at=func.now())
    )


async def promote_to_admin(session: AsyncSession, user_id: uuid.UUID) -> None:
    await session.execute(
        update(User).where(User.id == user_id).values(role=ROLE_ADMIN, updated_at=func.now())
    )
