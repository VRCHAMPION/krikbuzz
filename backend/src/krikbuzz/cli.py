"""Operator commands. Administrators can only be created here, never through the public API.

    python -m krikbuzz.cli create-admin --email you@example.com --name "Local Admin"
    python -m krikbuzz.cli generate-secret

The administrator password is read from an interactive prompt (typed twice, not echoed) or
from standard input with --password-stdin. It is never accepted as a command-line argument,
so it cannot end up in shell history or a process list.
"""

import argparse
import asyncio
import getpass
import secrets
import sys

from krikbuzz.app.auth import validation
from krikbuzz.app.auth.passwords import PasswordService
from krikbuzz.config import Settings, get_settings
from krikbuzz.infra.db import users
from krikbuzz.infra.db.engine import create_engine, create_session_factory, session_scope
from krikbuzz.infra.db.models import ROLE_ADMIN


def _read_password(from_stdin: bool) -> str:
    if from_stdin:
        password = sys.stdin.readline().rstrip("\r\n")
    else:
        if not sys.stdin.isatty():
            raise SystemExit("No terminal available: pipe the password and add --password-stdin.")
        password = getpass.getpass("Administrator password: ")
        if getpass.getpass("Repeat password: ") != password:
            raise SystemExit("The passwords do not match; nothing was changed.")
    try:
        return validation.check_password(password)
    except ValueError as exc:
        raise SystemExit(f"Invalid password: {exc}") from exc


async def create_admin(
    settings: Settings, *, email: str, name: str, password_stdin: bool, promote: bool
) -> int:
    engine = create_engine(settings)
    factory = create_session_factory(engine)
    try:
        async with factory() as session:
            existing = await users.get_by_email(session, email)
        if existing is not None and existing.role == ROLE_ADMIN:
            print(f"{email} is already an administrator. Nothing was changed.")
            return 0
        if existing is not None:
            if not promote:
                print(
                    f"{email} already exists as a fan. Re-run with --promote to grant admin "
                    "access (the password is not changed)."
                )
                return 2
            async with session_scope(factory) as session:
                await users.promote_to_admin(session, existing.id)
            print(f"{email} was promoted to administrator.")
            return 0

        password = _read_password(password_stdin)
        passwords = PasswordService(
            memory_cost_kib=settings.argon2_memory_cost_kib,
            time_cost=settings.argon2_time_cost,
            parallelism=settings.argon2_parallelism,
            workers=1,
            max_waiting=0,
        )
        try:
            password_hash = await passwords.hash(password)
        finally:
            passwords.close()
        async with session_scope(factory) as session:
            created = await users.create_user(
                session, email=email, name=name, password_hash=password_hash, role=ROLE_ADMIN
            )
        if created is None:  # someone registered the same email while we were hashing
            print(f"{email} was registered meanwhile. Re-run to promote it.")
            return 2
        print(f"Administrator {email} created.")
        return 0
    finally:
        await engine.dispose()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="krikbuzz.cli", description=(__doc__ or "").split("\n")[0]
    )
    commands = parser.add_subparsers(dest="command", required=True)

    admin = commands.add_parser("create-admin", help="create (or promote) an administrator")
    admin.add_argument("--email", required=True)
    admin.add_argument("--name", required=True)
    admin.add_argument("--password-stdin", action="store_true", help="read the password from stdin")
    admin.add_argument(
        "--promote", action="store_true", help="grant admin to an existing fan account"
    )

    commands.add_parser("generate-secret", help="print a new random JWT_SECRET value")

    args = parser.parse_args(argv)
    if args.command == "generate-secret":
        print(secrets.token_urlsafe(48))
        return 0

    try:
        email = validation.normalize_email(args.email)
        name = validation.normalize_name(args.name)
    except ValueError as exc:
        raise SystemExit(f"Invalid input: {exc}") from exc
    return asyncio.run(
        create_admin(
            get_settings(),
            email=email,
            name=name,
            password_stdin=args.password_stdin,
            promote=args.promote,
        )
    )


if __name__ == "__main__":
    raise SystemExit(main())
