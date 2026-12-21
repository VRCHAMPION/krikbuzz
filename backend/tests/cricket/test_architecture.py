"""The cricket domain must stay pure: standard library and itself only."""

import ast
import sys
from pathlib import Path

DOMAIN = Path(__file__).resolve().parents[2] / "src" / "krikbuzz" / "domain"
BANNED_STDLIB = {"socket", "http", "urllib", "sqlite3", "subprocess", "asyncio", "threading"}


def imported_modules(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            modules.add(node.module)
    return modules


def test_domain_imports_only_the_standard_library_and_itself() -> None:
    offenders: list[str] = []
    for path in DOMAIN.rglob("*.py"):
        for module in imported_modules(path):
            top = module.split(".")[0]
            internal = module.startswith("krikbuzz.domain")
            if not internal and top not in sys.stdlib_module_names:
                offenders.append(f"{path.name}: {module}")
            if top in BANNED_STDLIB:
                offenders.append(f"{path.name}: {module} (I/O or scheduling)")
    assert offenders == []


def test_domain_never_reads_the_wall_clock_or_global_random_state() -> None:
    forbidden = ("time.time(", "datetime.now(", "random.random(", "random.seed(", "random.choice(")
    for path in DOMAIN.rglob("*.py"):
        if path.name == "verify.py":  # the command-line report times itself
            continue
        text = path.read_text(encoding="utf-8")
        for needle in forbidden:
            assert needle not in text, f"{path.name} uses {needle}"
