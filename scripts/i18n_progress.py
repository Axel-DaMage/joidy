#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
"""i18n translation-progress reporter (#2650).

Read-only REPORTER — this is NOT the CI gate. The gate stays
``scripts/check_i18n.py`` (key parity + orphan/attribute checks); this
script never fails a build and always exits 0, even on partial data.

For every locale dir under ``frontend/src/locales/<lang>/common.json`` it
reports, in a markdown table (stdout) or JSON (``--json``):

- **Leaf keys** — total flattened leaf count of the catalog (same leaf
  rule as ``check_i18n._flatten``: any non-dict value is a leaf, so JSON
  arrays count as one leaf each).
- **% translated** — share of leaf values DIFFERING from the ``en``
  source catalog. A value byte-identical to ``en`` is treated as an
  untranslated proxy.
- **Untranslated (proxy)** — count of leaves identical to ``en``.
- **Git freshness** — last commit date (ISO-8601) of the locale's
  ``common.json`` vs ``en/common.json``, via
  ``git log -1 --format=%cI -- <path>``. Missing git metadata (exported
  tarball, history-less clone, no git binary) degrades to ``n/a``.
- **Status** — the ``status`` field of the locale's entry in
  ``frontend/src/locales/registry.ts`` (``LOCALE_REGISTRY``) when the
  registry exists and declares one; ``unknown`` otherwise. Today's
  registry entries have no ``status`` field, so every locale reports
  ``unknown`` until the metadata lands (#2579).

Untranslated-proxy heuristic — known FALSE POSITIVES: a leaf identical to
``en`` is not necessarily untranslated. Brand/product names ("GitHub",
"Joidy"), placeholder/format tokens ("{count}", "Ctrl+N"), proper nouns,
URLs and technical literals legitimately stay identical across languages.
The metric is a FLOOR estimate of translated coverage, not a quality
score — use it to spot stale/stub locales, not to audit translators.

Usage:
    python3 scripts/i18n_progress.py                          # markdown table
    python3 scripts/i18n_progress.py --json                   # machine output
    python3 scripts/i18n_progress.py --snapshot docs/i18n-status.md
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
LOCALES_DIR = REPO_ROOT / "frontend" / "src" / "locales"
REGISTRY_FILE = LOCALES_DIR / "registry.ts"

# The reference catalog every locale is diffed against. The issue pins the
# comparison baseline to `en` even though `es` is DEFAULT_LOCALE — `en` is
# where new copy is authored/reviewed before localization.
SOURCE_LOCALE = "en"
CATALOG_NAME = "common.json"

# One LOCALE_REGISTRY object literal: `{ code: 'es', ... }`. The body
# capture is brace-shallow — registry entries hold no nested object
# literals today; if one ever does, the worst case is a missed status.
_ENTRY_RE = re.compile(r"\{\s*code:\s*'([^']+)'([^}]*)\}", re.DOTALL)
_STATUS_RE = re.compile(r"status:\s*'([^']+)'")


def _flatten(data: object, prefix: str = "") -> dict[str, object]:
    """``{dotted.key: leaf_value}`` — same leaf rule as check_i18n._flatten."""
    if not isinstance(data, dict):
        return {prefix: data} if prefix else {}
    out: dict[str, object] = {}
    for k, v in data.items():
        full = f"{prefix}.{k}" if prefix else str(k)
        if isinstance(v, dict):
            out.update(_flatten(v, full))
        else:
            out[full] = v
    return out


def _load_catalog(path: Path) -> dict[str, object] | None:
    """Flattened catalog, or None when the file is missing/unparseable."""
    if not path.is_file():
        return None
    try:
        return _flatten(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, json.JSONDecodeError):
        return None


def discover_locales(locales_dir: Path) -> list[str]:
    """Locale codes that have a ``common.json`` under ``locales_dir``."""
    if not locales_dir.is_dir():
        return []
    return sorted(p.name for p in locales_dir.iterdir() if p.is_dir() and (p / CATALOG_NAME).is_file())


def git_last_commit(repo_root: Path, rel_path: str) -> str | None:
    """ISO-8601 commit date of the last commit touching ``rel_path``.

    Returns None when git is unavailable or the path has no history —
    freshness is best-effort metadata, never a failure condition.
    """
    try:
        # S603/S607: fixed argv, no shell; rel_path is built from locale dir
        # names discovered on disk, never from user input.
        proc = subprocess.run(  # noqa: S603
            ["git", "-C", str(repo_root), "log", "-1", "--format=%cI", "--", rel_path],  # noqa: S607
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    return proc.stdout.strip() or None


def registry_statuses(registry_file: Path) -> dict[str, str]:
    """``{code: status}`` parsed from ``LOCALE_REGISTRY`` entries.

    Entries without a ``status`` field report ``'unknown'``; a missing or
    unparsable registry reports nothing (callers fall back to ``unknown``).
    """
    if not registry_file.is_file():
        return {}
    try:
        text = registry_file.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {}
    statuses: dict[str, str] = {}
    for m in _ENTRY_RE.finditer(text):
        code, body = m.group(1), m.group(2)
        sm = _STATUS_RE.search(body)
        statuses[code] = sm.group(1) if sm else "unknown"
    return statuses


def collect_report(
    locales_dir: Path | None = None,
    repo_root: Path | None = None,
    registry_file: Path | None = None,
    source_locale: str = SOURCE_LOCALE,
) -> dict:
    """Build the full report payload shared by the markdown and JSON output."""
    locales_dir = locales_dir if locales_dir is not None else LOCALES_DIR
    repo_root = repo_root if repo_root is not None else REPO_ROOT
    registry_file = registry_file if registry_file is not None else locales_dir / "registry.ts"

    source_flat = _load_catalog(locales_dir / source_locale / CATALOG_NAME)
    statuses = registry_statuses(registry_file)
    source_commit = git_last_commit(repo_root, f"frontend/src/locales/{source_locale}/{CATALOG_NAME}")

    rows: list[dict] = []
    for lang in discover_locales(locales_dir):
        flat = _load_catalog(locales_dir / lang / CATALOG_NAME) or {}
        rel_path = f"frontend/src/locales/{lang}/{CATALOG_NAME}"
        leaf_count = len(flat)
        is_source = lang == source_locale

        if source_flat is None or is_source:
            differing = identical = missing = None
            translated_pct = None
        else:
            differing = sum(1 for k, v in flat.items() if k in source_flat and source_flat[k] != v)
            identical = sum(1 for k, v in flat.items() if k in source_flat and source_flat[k] == v)
            missing = sum(1 for k in source_flat if k not in flat)
            translated_pct = (differing / leaf_count * 100) if leaf_count else None

        rows.append(
            {
                "locale": lang,
                "is_source": is_source,
                "status": statuses.get(lang, "unknown"),
                "leaf_keys": leaf_count,
                "translated": differing,
                "untranslated_proxy": identical,
                "translated_pct": translated_pct,
                "missing_keys": missing,
                "last_commit": git_last_commit(repo_root, rel_path),
            }
        )

    return {
        "source_locale": source_locale,
        "source_catalog": f"frontend/src/locales/{source_locale}/{CATALOG_NAME}",
        "source_last_commit": source_commit,
        "locales": rows,
    }


def _fmt_pct(row: dict) -> str:
    if row["is_source"]:
        return "source"
    if row["translated_pct"] is None:
        return "n/a"
    return f"{row['translated_pct']:.1f}%"


def _fmt_cell(value: object) -> str:
    return "n/a" if value is None else str(value)


def render_markdown(report: dict) -> str:
    """The report as a markdown table — the stdout and snapshot format."""
    lines = [
        "| Locale | Status | Leaf keys | Translated | Untranslated (proxy) | % translated | Last commit |",
        "|--------|--------|-----------|------------|----------------------|--------------|-------------|",
    ]
    for r in report["locales"]:
        lines.append(
            "| {locale} | {status} | {leaf} | {translated} | {untranslated} | {pct} | {commit} |".format(
                locale=r["locale"],
                status=r["status"],
                leaf=r["leaf_keys"],
                translated=_fmt_cell(r["translated"]),
                untranslated=_fmt_cell(r["untranslated_proxy"]),
                pct=_fmt_pct(r),
                commit=_fmt_cell(r["last_commit"]),
            )
        )
    if not report["locales"]:
        lines.append("| — | — | 0 | — | — | n/a | n/a |")
    lines.append("")
    lines.append(
        f"_Source catalog: `{report['source_catalog']}`"
        f" (last commit: {_fmt_cell(report['source_last_commit'])})."
        " Identical values count as untranslated — a floor estimate;"
        " brand names and technical literals are known false positives._"
    )
    return "\n".join(lines)


SNAPSHOT_HEADER = """\
# i18n status (generated)

<!-- Regenerate: python3 scripts/i18n_progress.py --snapshot docs/i18n-status.md -->
<!-- Reporter only — the CI gate is scripts/check_i18n.py. See docs/I18N.md. -->

"""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only i18n translation-progress reporter (not the CI gate).")
    parser.add_argument("--json", action="store_true", help="emit JSON instead of the markdown table")
    parser.add_argument(
        "--snapshot",
        metavar="PATH",
        help="also write the markdown report to PATH (e.g. docs/i18n-status.md)",
    )
    args = parser.parse_args(argv)

    report = collect_report()

    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        print(render_markdown(report))

    if args.snapshot:
        target = Path(args.snapshot)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(SNAPSHOT_HEADER + render_markdown(report) + "\n", encoding="utf-8")
        print(f"Wrote {target}", file=sys.stderr)

    return 0


if __name__ == "__main__":
    sys.exit(main())
