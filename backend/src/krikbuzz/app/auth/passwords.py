"""Argon2id password hashing that cannot stall the event loop.

Hashing is deliberately expensive (CPU and memory), so it runs on a small dedicated thread
pool. argon2-cffi releases the GIL while hashing, which keeps WebSocket delivery responsive.
A bounded number of requests may wait for a worker; beyond that callers get a fast 503
instead of an ever-growing queue.
"""

import asyncio
import secrets
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerificationError

from krikbuzz.errors import AppError


@dataclass(frozen=True, slots=True)
class VerifyResult:
    valid: bool
    needs_rehash: bool = False


class PasswordService:
    def __init__(
        self,
        *,
        memory_cost_kib: int,
        time_cost: int,
        parallelism: int,
        workers: int,
        max_waiting: int,
    ) -> None:
        self._hasher = PasswordHasher(
            time_cost=time_cost,
            memory_cost=memory_cost_kib,
            parallelism=parallelism,
            type=Type.ID,
        )
        self._executor = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="argon2")
        self._slots = asyncio.Semaphore(workers + max_waiting)
        # A real hash of a random password: verified against when the account does not exist,
        # so unknown and known accounts cost the same time.
        self._decoy = self._hasher.hash(secrets.token_urlsafe(24))

    async def _run[T](self, fn: Callable[[], T]) -> T:
        if self._slots.locked():
            raise AppError(
                "The server is busy; try again shortly",
                code="SERVICE_BUSY",
                status_code=503,
                headers={"Retry-After": "2"},
            )
        async with self._slots:
            return await asyncio.get_running_loop().run_in_executor(self._executor, fn)

    async def hash(self, password: str) -> str:
        return await self._run(lambda: self._hasher.hash(password))

    async def verify(self, stored_hash: str | None, password: str) -> VerifyResult:
        """Check a password. With no stored hash (unknown account) it verifies against a decoy
        and always reports invalid. A damaged stored hash is simply invalid, never an error."""
        target = stored_hash or self._decoy
        try:
            await self._run(lambda: self._hasher.verify(target, password))
        except VerificationError, InvalidHashError:
            return VerifyResult(False)
        if stored_hash is None:
            return VerifyResult(False)
        return VerifyResult(True, self._hasher.check_needs_rehash(stored_hash))

    def close(self) -> None:
        self._executor.shutdown(wait=False, cancel_futures=True)
