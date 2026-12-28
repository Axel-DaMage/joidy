#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
"""i18n locale hygiene gate (#2119).

Two defect classes recur in the frontend's locale catalogs:

1. **Parity drift** — a key added to one locale but not the others
   (``frontend/src/locales/<locale>/*.json``). Every catalog file sharing a
   name must define the identical flattened key set across locales.
   (``check_docs.py`` has covered the en/es ``common.json`` pair since
   #2000; this generalizes it to every locale dir and every file name.)

2. **Orphaned keys** — catalog entries nothing in ``frontend/src/``
   references anymore (the #1991 class: features removed, keys left
   behind). A key counts as referenced when its full dotted name appears
   literally in a ``.svelte``/``.ts`` source file (``$_('nav.notes')``,
   ``$t('a.b')``, ``get(t)('a.b')`` …) or under a dynamically-built prefix
   (``$_(`items.${name}`)`` / ``$_('items.' + kind)``).

   Pre-existing orphans are pinned in ``scripts/i18n_baseline.txt`` — the
   repo ratchet convention (``docs_baseline.txt``, ``mypy_baseline.txt``,
   ``eslint-baseline.txt``): the list can only SHRINK. A NEW orphan fails
   CI; fixing a baselined orphan without tightening the file also fails.

   Hardcoded user-facing strings in Svelte templates are a separate defect
   class already gated by ``src/locales/locales.test.ts`` (vitest, runs in
   frontend-check) — deliberately not duplicated here so the two gates
   cannot drift.

Usage:
    python3 scripts/check_i18n.py            # run all checks (CI gate)
    python3 scripts/check_i18n.py --update   # tighten scripts/i18n_baseline.txt
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
LOCALES_DIR = REPO_ROOT / "frontend" / "src" / "locales"
SRC_DIR = REPO_ROOT / "frontend" / "src"
BASELINE_FILE = REPO_ROOT / "scripts" / "i18n_baseline.txt"

BASELINE_HEADER = """\
# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
#
# Orphaned locale keys (#2119) — the ratchet list.
#
# Catalog keys present in the locale JSONs but never referenced under
# frontend/src/. Pre-existing debt pinned so CI fails on NEW orphans while
# this burns down; a stale entry means the key is referenced again — retest
# and tighten with `python3 scripts/check_i18n.py --update`.
#
# Format (one entry per line, sorted):
#   orphan <dotted.key>
"""

# Source extensions scanned for key references.
SCAN_SUFFIXES = {".ts", ".svelte"}
# Test/stub files DO count as references — a key asserted in a spec is still
# exercised; excluding them would flag keys that only show up in fixtures.

# Dotted string literal: 'a.b.c' / "a.b" / `a.b` — segments allow digits
# (keys like 'range90', 'rate30d') and dashes.
LITERAL_RE = re.compile(r"""['"`]([A-Za-z_][\w]*(?:\.[\w-]+)+)['"`]""")
# Template-literal prefix: `items.${name}` / `a.range${n}` — captures the
# static part before ${ (may be a partial segment: 'a.range' → 'a.range90').
TPL_PREFIX_RE = re.compile(r"""[`'"]([A-Za-z_][\w-]*(?:\.[\w-]*)+)\$\{""")
# Concatenated prefix: 'items.' + kind / 'a.range' + n → same capture rule.
CONCAT_PREFIX_RE = re.compile(r"""[`'"]([A-Za-z_][\w-]*(?:\.[\w-]*)+)[`'"]\s*\+""")


def _flatten(data: object, prefix: str = "") -> set[str]:
    if not isinstance(data, dict):
        return {prefix} if prefix else set()
    keys: set[str] = set()
    for k, v in data.items():
        full = f"{prefix}.{k}" if prefix else str(k)
        if isinstance(v, dict):
            keys |= _flatten(v, full)
        else:
            keys.add(full)
    return keys


def _catalogs(locales_dir: Path) -> dict[str, dict[str, dict[str, object]]]:
    """{file_name: {locale: parsed_json}} for every locale catalog."""
    catalogs: dict[str, dict[str, dict[str, object]]] = {}
    if not locales_dir.exists():
        return catalogs
    for locale_dir in sorted(p for p in locales_dir.iterdir() if p.is_dir()):
        for json_file in sorted(locale_dir.glob("*.json")):
            catalogs.setdefault(json_file.name, {})[locale_dir.name] = json.loads(
                json_file.read_text(encoding="utf-8")
            )
    return catalogs


def check_parity(locales_dir: Path = LOCALES_DIR) -> list[str]:
    """Every catalog file name must define identical key sets across locales."""
    failures: list[str] = []
    for file_name, per_locale in _catalogs(locales_dir).items():
        if len(per_locale) < 2:
            continue
        flat = {loc: _flatten(data) for loc, data in per_locale.items()}
        ref_locale = min(flat)
        for locale, keys in flat.items():
            if locale == ref_locale:
                continue
            only_ref = sorted(flat[ref_locale] - keys)
            only_loc = sorted(keys - flat[ref_locale])
            if only_ref:
                failures.append(
                    f"{file_name}: keys in {ref_locale} but missing in {locale}: "
                    f"{', '.join(only_ref[:10])}{'…' if len(only_ref) > 10 else ''}"
                )
            if only_loc:
                failures.append(
                    f"{file_name}: keys in {locale} but missing in {ref_locale}: "
                    f"{', '.join(only_loc[:10])}{'…' if len(only_loc) > 10 else ''}"
                )
    return failures


def _source_refs(src_dir: Path) -> tuple[set[str], set[str]]:
    """(literal keys, key prefixes) collected from every source file."""
    literals: set[str] = set()
    prefixes: set[str] = set()
    for path in src_dir.rglob("*"):
        if path.suffix not in SCAN_SUFFIXES or not path.is_file():
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        literals.update(LITERAL_RE.findall(text))
        prefixes.update(TPL_PREFIX_RE.findall(text))
        prefixes.update(CONCAT_PREFIX_RE.findall(text))
    return literals, prefixes


def find_orphans(
    locales_dir: Path = LOCALES_DIR,
    src_dir: Path = SRC_DIR,
) -> set[str]:
    """Flattened keys defined in every locale but never referenced in src/."""
    catalogs = _catalogs(locales_dir)
    if not catalogs:
        return set()
    all_keys: set[str] = set()
    for per_locale in catalogs.values():
        for data in per_locale.values():
            all_keys |= _flatten(data)

    literals, prefixes = _source_refs(src_dir)
    orphans: set[str] = set()
    for key in all_keys:
        if key in literals:
            continue
        # Dynamic references: `a.range${n}` / 'a.b.' + kind — any captured
        # static prefix the key starts with (partial segments included).
        if any(key.startswith(p) for p in prefixes):
            continue
        orphans.add(key)
    return orphans


def _read_baseline(baseline_file: Path) -> set[str]:
    if not baseline_file.exists():
        return set()
    entries: set[str] = set()
    for raw in baseline_file.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        # Entries are stored in the canonical "orphan <key>" form — same
        # string the live set produces, so set-compare just works.
        entries.add(line)
    return entries


def run_checks(
    repo_root: Path = REPO_ROOT,
    baseline_file: Path | None = None,
    update: bool = False,
) -> int:
    baseline_path = baseline_file if baseline_file is not None else repo_root / "scripts" / "i18n_baseline.txt"
    failures: list[str] = []

    # Check 1: cross-locale key parity (strict, zero debt).
    parity_failures = check_parity(repo_root / "frontend" / "src" / "locales")
    failures.extend(parity_failures)
    if not parity_failures:
        n_locales = sum(len(v) for v in _catalogs(repo_root / "frontend" / "src" / "locales").values())
        print(f"PASS  locale key parity: identical key sets across {n_locales} catalog(s)")

    # Check 2: orphan keys under the baseline ratchet.
    live = {f"orphan {k}" for k in sorted(find_orphans(repo_root / "frontend" / "src" / "locales", repo_root / "frontend" / "src"))}
    baseline = _read_baseline(baseline_path)
    grown = sorted(live - baseline)
    shrunk = sorted(baseline - live)

    if update:
        if baseline_path.exists() and grown:
            for entry in grown:
                print(f"FAIL  refusing to admit NEW orphan into baseline ({entry})")
            print("\n--update only tightens the ratchet; reference or delete the key instead")
            return 1
        updated = sorted(baseline & live) if baseline_path.exists() else sorted(live)
        body = "\n".join(updated) + ("\n" if updated else "")
        baseline_path.parent.mkdir(parents=True, exist_ok=True)
        baseline_path.write_text(BASELINE_HEADER + body, encoding="utf-8")
        print(f"Wrote {baseline_path.relative_to(repo_root)}: {len(updated)} baselined orphan(s)")
        return 0

    for entry in grown:
        failures.append(
            f"NEW orphan locale key ({entry}) — reference it in src/ or delete it "
            "from every locale catalog"
        )
    if shrunk:
        failures.append(
            f"scripts/i18n_baseline.txt is STALE — {len(shrunk)} baselined orphan(s) are "
            f"referenced again ({', '.join(shrunk[:5])}{'…' if len(shrunk) > 5 else ''})"
            " — tighten the ratchet: python3 scripts/check_i18n.py --update"
        )
    if not grown and not shrunk:
        print(
            f"PASS  orphan keys: 0 new, {len(baseline)} baselined in scripts/i18n_baseline.txt"
        )

    for failure in failures:
        print(f"FAIL  {failure}")
    if failures:
        print("\ni18n check failed — fix the drift or tighten scripts/i18n_baseline.txt (--update)")
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    return run_checks(update="--update" in args)


if __name__ == "__main__":
    sys.exit(main())
