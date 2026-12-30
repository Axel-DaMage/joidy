#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Documentation drift prevention checks (#2000).

Mechanically verifies that repository documentation stays aligned with code:

1. Doc-code reference & relative link validator — scans ``docs/**/*.md`` and
   root-level ``*.md`` (``README.md``, ``AGENTS.md``, ``CONTRIBUTING.md``,
   etc.) outside fenced code blocks for broken relative Markdown links and
   non-existent repo/component/route path references.
2. Env-var coverage — diffs ``.env.example`` variable names against
   ``docs/configuration.md`` (respecting ``scripts/docs_env_allowlist.txt``
   for intentionally-undocumented internals).
3. Locale-key hygiene — asserts exact key parity across every
   ``frontend/src/locales/<locale>/*.json`` catalog sharing a file name
   (generalized from the en/es ``common.json`` pair to N locales, #2568;
   mirrors ``check_i18n.py``'s parity gate).
4. Schema-doc coverage (warn-only) — compares ``__tablename__`` definitions
   under ``api/models/`` against ``docs/database.md`` mentions.
5. Inventory-count drift (strict) — recomputes module/file counts
   (routers, services, migrations, test files, models, tables) mechanically
   and fails when a documented count in ``AGENTS.md``/``docs/`` disagrees
   (#2330; third drift of this class after #1988 and #2129). Claims that are
   removed entirely are allowed — deleting volatile numbers is a valid fix.

Checks 1 and 2 use the repository's ratchet pattern (see
``scripts/check_quality_baselines.py``): pre-existing debt is pinned in
``scripts/docs_baseline.txt``. CI fails if new drift is introduced OR if
baselined debt is fixed without tightening the baseline via ``--update``.

Usage:
    python3 scripts/check_docs.py            # run all checks (CI gate)
    python3 scripts/check_docs.py --update   # tighten scripts/docs_baseline.txt
"""

from __future__ import annotations

import json
import re
import sys
from collections import defaultdict
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
BASELINE_FILE = REPO_ROOT / "scripts" / "docs_baseline.txt"
ENV_ALLOWLIST_FILE = REPO_ROOT / "scripts" / "docs_env_allowlist.txt"

BASELINE_HEADER = """\
# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
#
# Documentation drift baseline (#2000) — the ratchet list.
#
# Pre-existing documentation debt (tracked by #1986–#2008) pinned so CI fails
# immediately on NEW drift while existing debt burns down incrementally.
#
# Format (one canonical entry per line, sorted):
#   link <doc-path> -> <relative-target>
#   path <doc-path> -> <path-reference>
#   env <ENV_VAR_NAME>
#
# The list can only SHRINK: CI fails if an entry is added (new drift) and also
# fails if a baselined issue is fixed without tightening this file.
#
# After fixing documented debt, regenerate this file:
#     python3 scripts/check_docs.py --update
"""

FENCE_RE = re.compile(r"^\s{0,3}(`{3,}|~{3,})")
MD_LINK_RE = re.compile(r'!?\[[^\]]*\]\(([^)\s]+)(?:\s+"[^"]*")?\)')
URL_RE = re.compile(r"https?://\S+")

REPO_PATH_RE = re.compile(
    r"(?<![A-Za-z0-9_./:@-])"
    r"((?:api|frontend|ai-service|worker|scripts|cli|docs|\.github|aur|desktop)/"
    r"[A-Za-z0-9_.+\[\]/-]+)"
)
COMPONENT_RE = re.compile(r"(?<![A-Za-z0-9_./:-])(components/[A-Za-z0-9_./-]+\.svelte)\b")
ROUTE_RE = re.compile(r"(?<![A-Za-z0-9_./:-])(routes/[A-Za-z0-9_.+\[\]/-]+\.svelte)\b")

ENV_VAR_RE = re.compile(r"^#?([A-Z][A-Z0-9_]+)=")
TABLENAME_RE = re.compile(r'__tablename__\s*=\s*["\']([a-z0-9_]+)["\']')

PLACEHOLDER_TOKENS = ("*", "<", ">", "{", "}", "$", "…", "...", "?", "|")
GENERATED_PREFIXES = (
    "frontend/.svelte-kit",
    "frontend/node_modules",
    "frontend/build",
    "frontend/.vite",
)


def _is_generated_path(clean_path: str) -> bool:
    return any(clean_path == prefix or clean_path.startswith(f"{prefix}/") for prefix in GENERATED_PREFIXES)


def _read_lines(path: Path, *, strip_inline_comments: bool = True) -> list[str]:
    """Return non-empty, non-comment lines from a baseline/allowlist file."""
    if not path.exists():
        return []
    lines: list[str] = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if strip_inline_comments:
            stripped = stripped.split("#", 1)[0].strip()
        if stripped:
            lines.append(stripped)
    return lines


def _iter_non_fenced_lines(text: str) -> list[tuple[int, str]]:
    """Yield (1-based line number, line) pairs outside fenced code blocks."""
    result: list[tuple[int, str]] = []
    fence_char: str | None = None
    fence_len = 0
    for lineno, line in enumerate(text.splitlines(), 1):
        m = FENCE_RE.match(line)
        if m:
            marker = m.group(1)
            if fence_char is None:
                fence_char = marker[0]
                fence_len = len(marker)
                continue
            if marker[0] == fence_char and len(marker) >= fence_len and line.strip() == marker:
                fence_char = None
                fence_len = 0
                continue
        if fence_char is None:
            result.append((lineno, line))
    return result


def _has_placeholder(token: str) -> bool:
    return any(p in token for p in PLACEHOLDER_TOKENS)


def _strip_line_anchor(token: str) -> str:
    clean = token.split("#", 1)[0]
    clean = re.sub(r":\d+(?:-\d+)?$", "", clean)
    return clean


def _doc_files(repo_root: Path) -> list[Path]:
    docs_dir = repo_root / "docs"
    files = sorted(docs_dir.rglob("*.md")) if docs_dir.exists() else []
    # Root-level markdown (#2346): README.md, AGENTS.md, CONTRIBUTING.md, etc.
    files.extend(sorted(repo_root.glob("*.md")))
    return files


def check_doc_references(repo_root: Path = REPO_ROOT) -> tuple[dict[str, list[int]], int]:
    """Scan docs/**/*.md and root-level *.md for broken relative links and
    path refs.

    Returns ``(findings_by_key, valid_count)`` where each key is a canonical
    baseline entry (``link <doc> -> <target>`` or ``path <doc> -> <ref>``) and
    its value is the sorted list of 1-based line numbers where it occurred.
    """
    findings: dict[str, list[int]] = defaultdict(list)
    valid_count = 0

    for md_file in _doc_files(repo_root):
        rel_doc = md_file.relative_to(repo_root).as_posix()
        text = md_file.read_text(encoding="utf-8")

        for lineno, line in _iter_non_fenced_lines(text):
            # 1a. Relative Markdown links
            for m in MD_LINK_RE.finditer(line):
                target = m.group(1)
                if target.startswith(("http://", "https://", "mailto:", "tel:", "#")):
                    continue
                if _has_placeholder(target):
                    continue
                path_part = target.split("#", 1)[0].split("?", 1)[0]
                if not path_part:
                    continue
                resolved = (md_file.parent / path_part).resolve()
                if resolved.exists():
                    valid_count += 1
                else:
                    findings[f"link {rel_doc} -> {target}"].append(lineno)

            # 1b. File/directory path references outside Markdown links and URLs
            scrubbed = URL_RE.sub(" ", MD_LINK_RE.sub(" ", line))

            for m in COMPONENT_RE.finditer(scrubbed):
                tok = m.group(1)
                if (repo_root / "frontend" / "src" / "lib" / tok).exists():
                    valid_count += 1
                else:
                    findings[f"path {rel_doc} -> {tok}"].append(lineno)

            for m in ROUTE_RE.finditer(scrubbed):
                tok = m.group(1)
                if (repo_root / "frontend" / "src" / tok).exists():
                    valid_count += 1
                else:
                    findings[f"path {rel_doc} -> {tok}"].append(lineno)

            for m in REPO_PATH_RE.finditer(scrubbed):
                if m.end() < len(scrubbed) and scrubbed[m.end()] in PLACEHOLDER_TOKENS:
                    continue
                tok = m.group(1).rstrip(".,;:)")
                if _has_placeholder(tok):
                    continue
                clean = _strip_line_anchor(tok).rstrip("/")
                if not clean or _is_generated_path(clean):
                    continue
                if (repo_root / clean).exists():
                    valid_count += 1
                else:
                    findings[f"path {rel_doc} -> {tok}"].append(lineno)

    return dict(findings), valid_count


def check_env_coverage(
    repo_root: Path = REPO_ROOT,
    allowlist_file: Path | None = None,
) -> tuple[list[str], int]:
    """Return ``(undocumented_keys, total_env_vars)`` for ``.env.example`` vs
    ``docs/configuration.md``.
    """
    env_example = repo_root / ".env.example"
    config_doc = repo_root / "docs" / "configuration.md"
    if not env_example.exists() or not config_doc.exists():
        return [], 0

    allowlist_path = allowlist_file if allowlist_file is not None else repo_root / "scripts" / "docs_env_allowlist.txt"
    allowlist = set(_read_lines(allowlist_path))

    env_vars: set[str] = set()
    for line in env_example.read_text(encoding="utf-8").splitlines():
        m = ENV_VAR_RE.match(line)
        if m:
            env_vars.add(m.group(1))

    cfg_text = config_doc.read_text(encoding="utf-8")
    missing = [
        f"env {var}"
        for var in sorted(env_vars - allowlist)
        if not re.search(rf"\b{re.escape(var)}\b", cfg_text)
    ]
    return missing, len(env_vars)


def _flatten_json_keys(data: object, prefix: str = "") -> set[str]:
    if not isinstance(data, dict):
        return {prefix} if prefix else set()
    keys: set[str] = set()
    for k, v in data.items():
        full = f"{prefix}.{k}" if prefix else str(k)
        if isinstance(v, dict):
            keys |= _flatten_json_keys(v, full)
        else:
            keys.add(full)
    return keys


def _locale_catalogs(locales_dir: Path) -> dict[str, dict[str, set[str]]]:
    """``{file_name: {locale: flattened_keys}}`` for every locale catalog."""
    catalogs: dict[str, dict[str, set[str]]] = {}
    if not locales_dir.exists():
        return catalogs
    for locale_dir in sorted(p for p in locales_dir.iterdir() if p.is_dir()):
        for json_file in sorted(locale_dir.glob("*.json")):
            keys = _flatten_json_keys(
                json.loads(json_file.read_text(encoding="utf-8"))
            )
            catalogs.setdefault(json_file.name, {})[locale_dir.name] = keys
    return catalogs


def check_locale_parity(repo_root: Path = REPO_ROOT) -> tuple[list[str], int]:
    """Verify exact key parity across every locale catalog: any
    ``frontend/src/locales/<locale>/*.json`` sharing a file name must define
    the identical flattened key set in all locales.

    Generalized from the hardcoded ``en/`` vs ``es/`` ``common.json`` pair
    (#2000) to N locale dirs and N catalog files (#2568) — same contract as
    ``check_i18n.py``'s ``check_parity``.
    """
    catalogs = _locale_catalogs(repo_root / "frontend" / "src" / "locales")
    failures: list[str] = []
    total = 0
    for file_name, per_locale in catalogs.items():
        if len(per_locale) < 2:
            continue
        ref_locale = min(per_locale)
        ref_keys = per_locale[ref_locale]
        total += len(ref_keys)
        for locale, keys in per_locale.items():
            if locale == ref_locale:
                continue
            only_ref = sorted(ref_keys - keys)
            only_loc = sorted(keys - ref_keys)
            if only_ref:
                failures.append(
                    f"{file_name}: keys present in {ref_locale}/ but missing in "
                    f"{locale}/: {', '.join(only_ref[:10])}"
                    f"{'…' if len(only_ref) > 10 else ''}"
                )
            if only_loc:
                failures.append(
                    f"{file_name}: keys present in {locale}/ but missing in "
                    f"{ref_locale}/: {', '.join(only_loc[:10])}"
                    f"{'…' if len(only_loc) > 10 else ''}"
                )
    return failures, total


def check_schema_coverage(repo_root: Path = REPO_ROOT) -> tuple[list[str], int]:
    """Informational (warn-only) check: compare ``__tablename__`` in
    ``api/models/`` against ``docs/database.md`` mentions.
    """
    models_dir = repo_root / "api" / "models"
    db_doc = repo_root / "docs" / "database.md"
    if not models_dir.exists() or not db_doc.exists():
        return [], 0

    tables: set[str] = set()
    for py_file in models_dir.rglob("*.py"):
        for m in TABLENAME_RE.finditer(py_file.read_text(encoding="utf-8")):
            tables.add(m.group(1))

    db_text = db_doc.read_text(encoding="utf-8")
    missing = sorted(t for t in tables if not re.search(rf"\b{re.escape(t)}\b", db_text))
    return missing, len(tables)


def _py_modules(directory: Path) -> int:
    """Count ``*.py`` modules in a directory, excluding ``__init__.py``."""
    if not directory.exists():
        return 0
    return sum(1 for p in directory.glob("*.py") if p.name != "__init__.py")


def _inventory_counts(repo_root: Path) -> dict[str, int]:
    """Recompute the inventory counts documented in AGENTS.md/docs (#2330)."""
    models_dir = repo_root / "api" / "models"
    tables = 0
    if models_dir.exists():
        for py_file in models_dir.rglob("*.py"):
            tables += len(TABLENAME_RE.findall(py_file.read_text(encoding="utf-8")))

    main_py = repo_root / "api" / "main.py"
    include_router_calls = (
        len(re.findall(r"\bapp\.include_router\(", main_py.read_text(encoding="utf-8"))) if main_py.exists() else 0
    )

    tests_dir = repo_root / "api" / "tests"
    routers = _py_modules(repo_root / "api" / "routers")
    routers_integrations = _py_modules(repo_root / "api" / "routers" / "integrations")
    return {
        "routers": routers,
        "routers_integrations": routers_integrations,
        "router_modules": routers + routers_integrations,
        "include_router_calls": include_router_calls,
        "services": _py_modules(repo_root / "api" / "services"),
        "model_modules": _py_modules(models_dir),
        "tables": tables,
        "migrations": _py_modules(repo_root / "api" / "alembic" / "versions"),
        "test_files": (sum(1 for _ in tests_dir.glob("test_*.py")) if tests_dir.exists() else 0),
    }


# (doc path, regex with numeric capture group(s), expected count keys).
# Scans the whole file including fenced blocks (the api/ tree lives in one).
INVENTORY_CLAIMS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("AGENTS.md", r"(\d+) HTTP routers", ("routers",)),
    ("AGENTS.md", r"(\d+) more under `routers/integrations/`", ("routers_integrations",)),
    ("AGENTS.md", r"(\d+) business logic \+ DB service modules", ("services",)),
    ("AGENTS.md", r"(\d+) migration files", ("migrations",)),
    ("AGENTS.md", r"(\d+) test files", ("test_files",)),
    ("docs/architecture.md", r"(\d+) módulos de routers", ("router_modules",)),
    (
        "docs/architecture.md",
        r"(\d+) en `api/routers/` \+ (\d+) en `api/routers/integrations/`",
        ("routers", "routers_integrations"),
    ),
    (
        "docs/architecture.md",
        r"(\d+) (?:llamadas|sitios de llamada) `app\.include_router",
        ("include_router_calls",),
    ),
    (
        "docs/architecture.md",
        r"(\d+) routers \+ (\d+) de integraciones",
        ("routers", "routers_integrations"),
    ),
    ("docs/architecture.md", r"(\d+) módulos de lógica de negocio", ("services",)),
    (
        "docs/architecture.md",
        r"(\d+) módulos SQLAlchemy ORM \((\d+) tablas\)",
        ("model_modules", "tables"),
    ),
    ("docs/database.md", r"(\d+) tablas con modelo ORM", ("tables",)),
)


def check_inventory_counts(repo_root: Path = REPO_ROOT) -> list[str]:
    """Strict check: documented inventory counts must match recomputed values."""
    counts = _inventory_counts(repo_root)
    failures: list[str] = []
    for rel_doc, pattern, keys in INVENTORY_CLAIMS:
        doc_path = repo_root / rel_doc
        if not doc_path.exists():
            continue
        text = doc_path.read_text(encoding="utf-8")
        for m in re.finditer(pattern, text):
            documented = tuple(int(g) for g in m.groups())
            expected = tuple(counts[k] for k in keys)
            if documented != expected:
                lineno = text.count("\n", 0, m.start()) + 1
                failures.append(
                    f"inventory count drift ({rel_doc}:{lineno}): documented "
                    f"{'/'.join(map(str, documented))} but actual "
                    f"{'/'.join(map(str, expected))} [{', '.join(keys)}]"
                )
    return failures


def collect_ratcheted_findings(
    repo_root: Path = REPO_ROOT,
    allowlist_file: Path | None = None,
) -> tuple[dict[str, list[int]], int, list[str], int]:
    doc_findings, valid_refs = check_doc_references(repo_root)
    env_missing, total_env = check_env_coverage(repo_root, allowlist_file=allowlist_file)
    return doc_findings, valid_refs, env_missing, total_env


def write_baseline(
    entries: list[str],
    baseline_file: Path = BASELINE_FILE,
) -> None:
    sorted_entries = sorted(set(entries))
    body = "\n".join(sorted_entries) + ("\n" if sorted_entries else "")
    baseline_file.write_text(BASELINE_HEADER + body, encoding="utf-8")


def run_checks(
    repo_root: Path = REPO_ROOT,
    baseline_file: Path | None = None,
    allowlist_file: Path | None = None,
    update: bool = False,
) -> int:
    baseline_path = baseline_file if baseline_file is not None else repo_root / "scripts" / "docs_baseline.txt"
    doc_findings, valid_refs, env_missing, total_env = collect_ratcheted_findings(
        repo_root, allowlist_file=allowlist_file
    )
    live_entries = set(doc_findings) | set(env_missing)

    baseline_exists = baseline_path.exists()
    baseline_entries = set(_read_lines(baseline_path, strip_inline_comments=False))
    grown = sorted(live_entries - baseline_entries)
    shrunk = sorted(baseline_entries - live_entries)

    if update:
        if baseline_exists and grown:
            for entry in grown:
                print(f"FAIL  refusing to admit NEW drift into baseline ({entry})")
            print("\n--update only tightens the ratchet; fix new drift instead of baselining it")
            return 1
        updated = sorted(baseline_entries & live_entries) if baseline_exists else sorted(live_entries)
        write_baseline(updated, baseline_file=baseline_path)
        print(f"Wrote {baseline_path.relative_to(repo_root)}: {len(updated)} baselined item(s)")
        return 0

    failures: list[str] = []
    for entry in grown:
        if entry in doc_findings:
            lines = ", ".join(str(n) for n in doc_findings[entry])
            failures.append(f"NEW docs drift ({entry}, line(s) {lines})")
        else:
            failures.append(
                f"NEW undocumented env var ({entry}) — document it in docs/configuration.md"
                " or add intentionally-internal vars to scripts/docs_env_allowlist.txt"
            )

    if shrunk:
        failures.append(
            f"scripts/docs_baseline.txt is STALE — {len(shrunk)} baselined item(s) were fixed"
            f" ({', '.join(shrunk[:5])}{'…' if len(shrunk) > 5 else ''})"
            " — tighten the ratchet: python3 scripts/check_docs.py --update"
        )

    if not grown and not shrunk:
        print(
            f"PASS  doc references & links: {valid_refs} valid,"
            f" {len(doc_findings)} baselined in scripts/docs_baseline.txt"
        )
        print(
            f"PASS  env-var coverage: {total_env - len(env_missing)}/{total_env} documented,"
            f" {len(env_missing)} baselined in scripts/docs_baseline.txt"
        )

    # Check 3: Locale-key parity (strict, zero debt) — all locale dirs (#2568)
    locale_failures, locale_count = check_locale_parity(repo_root)
    failures.extend(locale_failures)
    if not locale_failures:
        print(f"PASS  locale key parity: {locale_count} key(s) identical across locale catalogs")

    # Check 4: Schema-doc coverage (informational, warn-only)
    missing_tables, total_tables = check_schema_coverage(repo_root)
    if missing_tables:
        print(
            f"WARN  schema-doc coverage (informational): {len(missing_tables)}/{total_tables}"
            f" table(s) not mentioned in docs/database.md: {', '.join(missing_tables)}"
        )
    else:
        print(f"PASS  schema-doc coverage: all {total_tables} table(s) mentioned in docs/database.md")

    # Check 5: Inventory-count drift (strict, zero debt, #2330)
    count_failures = check_inventory_counts(repo_root)
    failures.extend(count_failures)
    if not count_failures:
        print(
            f"PASS  inventory counts: documented counts in AGENTS.md/docs match"
            f" the recomputed inventory ({len(INVENTORY_CLAIMS)} claim pattern(s))"
        )

    for failure in failures:
        print(f"FAIL  {failure}")
    if failures:
        print("\nDocs drift check failed — fix the new drift or tighten scripts/docs_baseline.txt (--update)")
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    return run_checks(update="--update" in args)


if __name__ == "__main__":
    sys.exit(main())
