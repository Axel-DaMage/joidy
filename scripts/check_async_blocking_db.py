#!/usr/bin/env python3
"""AST guard: forbid synchronous SQLAlchemy/DB calls inside ``async def`` handlers/services (#2018).

FastAPI runs ``async def`` route handlers directly on Uvicorn's single asyncio
event loop. Calling synchronous SQLAlchemy ``Session`` methods (or sync helpers
that accept ``db``) directly inside an ``async def`` blocks the event loop for
all concurrent requests and WebSocket connections.

Allowed fixes:
  1. Convert the endpoint to plain ``def`` if it does no async I/O (Starlette
     runs it in its AnyIO worker threadpool automatically).
  2. Offload synchronous DB/I/O work with ``await asyncio.to_thread(...)``.

Opt-out for exceptional cases (e.g. startup-only hooks): add
``# noqa: async-blocking-db`` on the offending line.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

DB_SESSION_METHODS = frozenset(
    {
        "query",
        "execute",
        "commit",
        "flush",
        "add",
        "add_all",
        "delete",
        "get",
        "refresh",
        "rollback",
        "scalar",
        "scalars",
        "merge",
        "expunge",
    }
)

ENGINE_METHODS = frozenset({"connect", "begin"})

ASYNC_DISPATCH_HELPERS = frozenset(
    {
        "to_thread",
        "run_in_executor",
        "gather",
        "wait_for",
        "create_task",
        "ensure_future",
    }
)

# Startup-only lifespan context manager runs before Uvicorn serves requests.
EXCLUDED_FUNCTIONS = frozenset({("main.py", "lifespan")})

NOQA_MARKER = "noqa: async-blocking-db"


def _is_async_dispatch(call: ast.Call) -> bool:
    fn = call.func
    if isinstance(fn, ast.Attribute) and fn.attr in ASYNC_DISPATCH_HELPERS:
        return True
    if isinstance(fn, ast.Name) and fn.id in ASYNC_DISPATCH_HELPERS:
        return True
    return False


def _passes_db_arg(call: ast.Call) -> bool:
    for arg in call.args:
        if isinstance(arg, ast.Name) and arg.id == "db":
            return True
    for kw in call.keywords:
        if isinstance(kw.value, ast.Name) and kw.value.id == "db":
            return True
    return False


def scan_file(path: Path, api_root: Path) -> list[str]:
    """Return human-readable violation strings for ``path``."""
    source = path.read_text(encoding="utf-8")
    lines = source.splitlines()
    tree = ast.parse(source, filename=str(path))
    rel = path.relative_to(api_root).as_posix()
    violations: list[str] = []

    for node in ast.walk(tree):
        if not isinstance(node, ast.AsyncFunctionDef):
            continue
        if (rel, node.name) in EXCLUDED_FUNCTIONS:
            continue

        # Walk the coroutine body without descending into nested sync defs,
        # nested async defs (scanned separately), or lambdas (typically passed
        # to asyncio.to_thread).
        stack: list[ast.AST] = list(node.body)
        while stack:
            cur = stack.pop()
            if isinstance(cur, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                continue
            if isinstance(cur, ast.Await) and isinstance(cur.value, ast.Call):
                # Awaited call: either an async helper or asyncio.to_thread(...).
                continue
            if isinstance(cur, ast.Call):
                lineno = cur.lineno
                if 1 <= lineno <= len(lines) and NOQA_MARKER in lines[lineno - 1]:
                    continue

                if isinstance(cur.func, ast.Attribute) and isinstance(cur.func.value, ast.Name):
                    owner = cur.func.value.id
                    method = cur.func.attr
                    if owner == "db" and method in DB_SESSION_METHODS:
                        violations.append(
                            f"api/{rel}:{lineno} ({node.name}): direct synchronous db.{method}() inside async def"
                        )
                        continue
                    if owner == "engine" and method in ENGINE_METHODS:
                        violations.append(
                            f"api/{rel}:{lineno} ({node.name}): direct synchronous engine.{method}() inside async def"
                        )
                        continue

                if not _is_async_dispatch(cur) and _passes_db_arg(cur):
                    fn_expr = ast.unparse(cur.func)
                    violations.append(
                        f"api/{rel}:{lineno} ({node.name}): unawaited call passing db ({fn_expr}) inside async def"
                    )
                    continue

            stack.extend(ast.iter_child_nodes(cur))

    return violations


def scan_api(api_root: Path) -> list[str]:
    """Scan ``api/main.py``, ``api/routers/``, and ``api/services/``."""
    targets = [api_root / "main.py"]
    targets.extend(sorted((api_root / "routers").rglob("*.py")))
    targets.extend(sorted((api_root / "services").rglob("*.py")))

    violations: list[str] = []
    for path in targets:
        if path.is_file():
            violations.extend(scan_file(path, api_root))
    return sorted(violations)


def main() -> int:
    repo_root = Path(__file__).resolve().parent.parent
    api_root = repo_root / "api"
    violations = scan_api(api_root)
    if violations:
        print(
            "Found synchronous DB call(s) inside async def handlers/services (#2018).\n"
            "Fix by converting the route to `def` or offloading with `await asyncio.to_thread(...)`:\n",
            file=sys.stderr,
        )
        for item in violations:
            print(f"  - {item}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
