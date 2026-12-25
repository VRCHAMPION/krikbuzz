"""CLI for opt-in moderation evaluation and live provider smoke testing.

Usage (reads AI_* from environment only; never pass API keys on the command line):
    python -m krikbuzz.ai_eval smoke-test
    python -m krikbuzz.ai_eval moderation-eval --dataset tests/ai/moderation_dataset.json
"""

import argparse
import asyncio
import json
import sys
from pathlib import Path

from krikbuzz.ai_eval.ask_eval import evaluate_ask, load_ask_dataset
from krikbuzz.ai_eval.commentary_eval import evaluate_commentary, load_commentary_dataset
from krikbuzz.ai_eval.evaluator import evaluate_moderation, load_dataset
from krikbuzz.ai_eval.smoke import run_smoke_test
from krikbuzz.config import Settings
from krikbuzz.infra.llm.registry import build_llm_router


async def _run(args: argparse.Namespace) -> int:
    # Build settings without requiring a database URL for standalone AI smoke/eval runs.
    settings = Settings(database_url="postgresql+asyncpg://unused@127.0.0.1:5432/unused")
    router = build_llm_router(settings)
    try:
        provider = router.provider_for("moderation")
        if provider is None:
            print(
                json.dumps(
                    {
                        "error": (
                            "AI provider is not configured. Set AI_PROVIDER=openai_compatible, "
                            "AI_MODEL, AI_API_KEY, and AI_BASE_URL in the environment."
                        )
                    },
                    indent=2,
                ),
                file=sys.stderr,
            )
            return 2

        if args.command == "smoke-test":
            report = await run_smoke_test(provider, timeout_s=max(2.0, settings.ai_timeout_s))
            print(json.dumps(report, indent=2))
            return 0 if report["allPassed"] else 1

        if args.command == "ask-eval":
            ask_cases = load_ask_dataset(Path(args.dataset))
            if args.limit is not None:
                ask_cases = ask_cases[: max(0, args.limit)]
            report = await evaluate_ask(
                ask_cases,
                provider if not args.fallback_only else None,
                timeout_s=max(2.0, settings.ai_timeout_s),
                max_tokens=settings.ai_ask_max_tokens,
                use_fallback_only=args.fallback_only,
            )
            print(json.dumps(report, indent=2))
            return 0

        if args.command == "commentary-eval":
            deliveries = load_commentary_dataset(Path(args.dataset))
            if args.limit is not None:
                deliveries = deliveries[: max(0, args.limit)]
            report = await evaluate_commentary(
                deliveries,
                provider,
                batch_size=args.batch_size,
                timeout_s=max(4.0, settings.ai_timeout_s),
            )
            print(json.dumps(report, indent=2))
            return 0

        cases = load_dataset(Path(args.dataset))
        if args.limit is not None:
            cases = cases[: max(0, args.limit)]
        report = await evaluate_moderation(
            cases,
            provider,
            timeout_s=max(2.0, settings.ai_timeout_s),
            max_tokens=settings.ai_moderation_max_tokens,
            include_blocklist=not args.llm_only,
        )
        print(json.dumps(report, indent=2))
        return 0
    finally:
        await router.aclose()


def main() -> int:
    parser = argparse.ArgumentParser(prog="krikbuzz.ai_eval")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("smoke-test", help="Verify credentials, model, JSON schema, and basic AI tasks")
    ev = sub.add_parser("moderation-eval", help="Evaluate moderation against labelled dataset")
    ev.add_argument("--dataset", default="tests/ai/moderation_dataset.json")
    ev.add_argument("--limit", type=int, default=None)
    ev.add_argument(
        "--llm-only", action="store_true", help="Skip deterministic blocklist pre-check"
    )
    ce = sub.add_parser("commentary-eval", help="Evaluate commentary grounding on synthetic balls")
    ce.add_argument("--dataset", default="tests/ai/commentary_dataset.json")
    ce.add_argument("--batch-size", type=int, default=4)
    ce.add_argument("--limit", type=int, default=None)
    ae = sub.add_parser("ask-eval", help="Evaluate Ask the Match on deterministic match fixtures")
    ae.add_argument("--dataset", default="tests/ai/ask_dataset.json")
    ae.add_argument("--limit", type=int, default=None)
    ae.add_argument("--fallback-only", action="store_true", help="Evaluate keyword fallback only")
    args = parser.parse_args()
    return asyncio.run(_run(args))


if __name__ == "__main__":
    raise SystemExit(main())
