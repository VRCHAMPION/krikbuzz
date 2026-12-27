"""Operator commands. Administrators can only be created here, never through the public API.

    python -m krikbuzz.cli create-admin --email you@example.com --name "Local Admin"
    python -m krikbuzz.cli generate-secret
    python -m krikbuzz.cli ai-preflight
    python -m krikbuzz.cli ai-smoke-test --confirm-live
    python -m krikbuzz.cli repair-commentary --dry-run

The administrator password is read from an interactive prompt (typed twice, not echoed) or
from standard input with --password-stdin. It is never accepted as a command-line argument,
so it cannot end up in shell history or a process list.
"""

import argparse
import asyncio
import getpass
import json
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


def ai_preflight(settings: Settings) -> int:
    """Validate AI provider & budget configuration without making any billable network request."""
    from krikbuzz.infra.llm import build_llm_router

    router = build_llm_router(settings)
    snap = router.status_snapshot()
    issues: list[str] = []
    if settings.ai_provider == "azure_openai":
        if not settings.azure_openai_endpoint.strip():
            issues.append("AZURE_OPENAI_ENDPOINT is empty")
        if not settings.azure_openai_deployment.strip() and not (
            settings.ai_commentary_deployment
            or settings.ai_moderation_deployment
            or settings.ai_ask_deployment
        ):
            issues.append("No Azure deployment name configured")
        if settings.azure_openai_auth_mode == "api_key" and settings.azure_openai_api_key is None:
            issues.append("AZURE_OPENAI_API_KEY is missing for api_key auth mode")
    elif settings.ai_provider == "openai_compatible":
        if settings.ai_api_key is None:
            issues.append("AI_API_KEY is missing")
        if not settings.ai_model.strip():
            issues.append("AI_MODEL is empty")

    pricing_set = settings.ai_price_input_per_mtok > 0 or settings.ai_price_output_per_mtok > 0
    output = {
        "provider": settings.ai_provider,
        "azureAuthMode": (
            settings.azure_openai_auth_mode if settings.ai_provider == "azure_openai" else None
        ),
        "azureEndpointSet": bool(settings.azure_openai_endpoint.strip()),
        "commentaryMode": settings.ai_commentary_mode,
        "budgetEnabled": settings.ai_budget_enabled,
        "pricingConfigured": pricing_set,
        "totalBudgetUsd": str(settings.ai_total_budget_usd),
        "dailyBudgetUsd": str(settings.ai_daily_budget_usd),
        "emergencyReserveUsd": str(settings.ai_emergency_reserve_usd),
        "dailyInteractiveReserveUsd": str(settings.ai_daily_interactive_reserve_usd),
        "dailyBackgroundBudgetUsd": str(settings.ai_daily_background_budget_usd),
        "features": {
            name: {
                "enabled": info["enabled"],
                "configured": info["configured"],
                "provider": info["provider"],
                "deployment": info["deployment"],
            }
            for name, info in snap["features"].items()
        },
        "issues": issues,
        "readyForLiveSmokeTest": settings.ai_provider != "disabled" and not issues,
    }
    print(json.dumps(output, indent=2))
    asyncio.run(router.aclose())
    return 1 if issues else 0


async def ai_smoke_test(settings: Settings, *, confirm_live: bool) -> int:
    """Explicit opt-in live smoke test (max 2 synthetic calls, respects durable budget)."""
    if not confirm_live:
        print(
            "Smoke test is disabled by default to avoid unintended API calls. "
            "Pass --confirm-live when real credentials are configured.",
            file=sys.stderr,
        )
        return 2
    if settings.ai_provider == "disabled":
        print("AI_PROVIDER is 'disabled'; refusing to run live smoke test.", file=sys.stderr)
        return 2

    from krikbuzz.app.ai import AIBudgetGuard, BudgetPolicy
    from krikbuzz.app.chat.moderation import (
        MODERATION_JSON_SCHEMA,
        MODERATION_SYSTEM_PROMPT,
        ModerationOutput,
    )
    from krikbuzz.app.commentary.worker import COMMENTARY_BATCH_SCHEMA, COMMENTARY_SYSTEM_PROMPT
    from krikbuzz.domain.commentary import (
        build_compact_commentary_input,
        validate_batch_response,
    )
    from krikbuzz.infra.llm import build_llm_router

    engine = create_engine(settings)
    factory = create_session_factory(engine)
    router = build_llm_router(settings)
    budget = AIBudgetGuard(factory, BudgetPolicy.from_settings(settings))
    router.set_budget_guard(budget)
    results: dict[str, object] = {}
    try:
        # 1. Synthetic moderation allow check
        if router.is_configured("moderation"):
            m_resp = await router.generate_json(
                "moderation",
                system_prompt=MODERATION_SYSTEM_PROMPT,
                user_payload=json.dumps({"message": "What a brilliant six over long-on!"}),
                schema=MODERATION_JSON_SCHEMA,
                schema_name="chat_moderation",
                max_tokens=settings.ai_moderation_max_tokens,
                temperature=0.0,
                timeout_s=min(8.0, max(3.0, settings.ai_timeout_s)),
                max_retries=0,
            )
            parsed = ModerationOutput.model_validate(m_resp.data)
            results["moderation"] = {
                "ok": parsed.decision == "allow",
                "decision": parsed.decision,
                "inputTokens": m_resp.input_tokens,
                "outputTokens": m_resp.output_tokens,
                "latencyMs": m_resp.latency_ms,
            }

        # 2. Synthetic commentary grounding check
        if router.is_configured("commentary"):
            facts = {
                "seq": 1,
                "innings": 1,
                "over": 1,
                "label": "0.1",
                "batter": "Dev Iyengar",
                "bowler": "Sam Wetherby",
                "runsOffBat": 4,
                "extraType": "none",
                "extraRuns": 0,
                "totalRuns": 4,
                "boundary": 4,
                "isFreeHit": False,
                "wicket": None,
                "scoreAfter": {"runs": 4, "wickets": 0, "overs": "0.1", "legalBalls": 1},
            }
            c_resp = await router.generate_json(
                "commentary",
                system_prompt=COMMENTARY_SYSTEM_PROMPT,
                user_payload=json.dumps(
                    [build_compact_commentary_input(facts)],
                    separators=(",", ":"),
                    ensure_ascii=False,
                ),
                schema=COMMENTARY_BATCH_SCHEMA,
                schema_name="ball_commentary_batch",
                max_tokens=settings.ai_commentary_max_tokens,
                temperature=0.2,
                timeout_s=min(10.0, max(4.0, settings.ai_timeout_s)),
                max_retries=0,
            )
            valid, invalid = validate_batch_response(c_resp.data, [1], {1: facts})
            results["commentary"] = {
                "ok": 1 in valid,
                "invalidReason": invalid.get(1),
                "inputTokens": c_resp.input_tokens,
                "outputTokens": c_resp.output_tokens,
                "latencyMs": c_resp.latency_ms,
            }

        print(json.dumps({"provider": settings.ai_provider, "results": results}, indent=2))
        ok = bool(results) and all(
            isinstance(v, dict) and v.get("ok") is True for v in results.values()
        )
        return 0 if ok else 1
    finally:
        await router.aclose()
        await engine.dispose()


async def repair_commentary(settings: Settings, *, dry_run: bool = False, limit: int = 500) -> int:
    """Repair validation-unavailable commentary rows deterministically with zero AI calls."""
    from krikbuzz.app.commentary.worker import commentary_frame
    from krikbuzz.domain.commentary import (
        build_commentary_input,
        build_deterministic_commentary,
    )
    from krikbuzz.infra.db import commentary as commentary_db

    engine = create_engine(settings)
    factory = create_session_factory(engine)
    items: list[dict[str, object]] = []
    repaired = 0
    try:
        async with session_scope(factory) as session:
            candidates = await commentary_db.list_validation_unavailable(session, limit=limit)
            for seq, cycle_no, last_error, payload in candidates:
                facts = build_commentary_input(payload)
                line = build_deterministic_commentary(facts)
                item: dict[str, object] = {
                    "seq": seq,
                    "cycle": cycle_no,
                    "lastError": last_error,
                    "commentary": line,
                }
                if not dry_run:
                    frame = commentary_frame(
                        cycle_no=cycle_no,
                        ball_seq=seq,
                        status="ready",
                        commentary=line,
                    )
                    oid = await commentary_db.repair_validation_unavailable_row(
                        session,
                        seq=seq,
                        commentary_text=line,
                        outbox_frame=frame,
                    )
                    if oid is not None:
                        repaired += 1
                        item["repaired"] = True
                    else:
                        item["repaired"] = False
                items.append(item)
        print(
            json.dumps(
                {
                    "dryRun": dry_run,
                    "matched": len(candidates),
                    "repaired": repaired,
                    "items": items,
                },
                indent=2,
            )
        )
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
    commands.add_parser(
        "ai-preflight", help="validate AI configuration without making billable requests"
    )
    smoke = commands.add_parser(
        "ai-smoke-test", help="opt-in live AI check (max 2 synthetic requests; disabled by default)"
    )
    smoke.add_argument(
        "--confirm-live",
        action="store_true",
        help="explicitly authorize billable synthetic calls against the configured AI provider",
    )
    repair = commands.add_parser(
        "repair-commentary",
        help="idempotently repair unavailable validation-failed commentary without AI calls",
    )
    repair.add_argument(
        "--dry-run",
        action="store_true",
        help="preview candidate rows without modifying the database or outbox",
    )
    repair.add_argument(
        "--limit",
        type=int,
        default=500,
        help="maximum number of unavailable validation rows to inspect (default: 500)",
    )

    args = parser.parse_args(argv)
    if args.command == "generate-secret":
        print(secrets.token_urlsafe(48))
        return 0
    if args.command == "ai-preflight":
        return ai_preflight(get_settings())
    if args.command == "ai-smoke-test":
        return asyncio.run(ai_smoke_test(get_settings(), confirm_live=args.confirm_live))
    if args.command == "repair-commentary":
        if args.limit < 1 or args.limit > 10000:
            raise SystemExit("Invalid input: --limit must be between 1 and 10000")
        return asyncio.run(
            repair_commentary(get_settings(), dry_run=args.dry_run, limit=args.limit)
        )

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
