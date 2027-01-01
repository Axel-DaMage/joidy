#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Learning-path seed curricula gate (#2715, epic #2713).

Extends the docs-drift precedent (#2000) to the Learning Paths seed catalog:
every ``api/seed_data/learning_paths/*.toml`` is parsed and validated by the
canonical loader (``api/services/learn_seed_service.py`` — stdlib-only at
import time by design, imported here so the format can never diverge between
runtime and gate).

The gate enforces the seed contract: slug == filename stem, kebab-case
slugs, unique concept slugs per path, resolvable ``requires``, an acyclic
prerequisite graph (topological reduction) and non-empty ``study_items``.

Usage:
    python3 scripts/check_learning_paths.py   # run all checks (CI gate)
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
SEEDS_REL = "api/seed_data/learning_paths"


def _load_seed_parser() -> tuple[Any, type[Exception]]:
    """Import the canonical seed parser (api/ is stdlib-safe for it)."""
    api_dir = REPO_ROOT / "api"
    if str(api_dir) not in sys.path:
        sys.path.insert(0, str(api_dir))
    from services.learn_seed_service import SeedValidationError, load_seed_definitions  # noqa: PLC0415

    return load_seed_definitions, SeedValidationError


def main(argv: list[str] | None = None) -> int:
    load_seed_definitions, seed_error = _load_seed_parser()
    seeds_dir = REPO_ROOT / SEEDS_REL

    if not seeds_dir.is_dir():
        print(f"FAIL  seed directory missing: {SEEDS_REL}")
        return 1
    toml_files = sorted(seeds_dir.glob("*.toml"))
    if not toml_files:
        print(f"FAIL  no seed files found in {SEEDS_REL}")
        return 1

    try:
        defs = load_seed_definitions(seeds_dir)
    except seed_error as exc:
        for problem in exc.problems:
            print(f"FAIL  {problem}")
        return 1

    concepts = sum(len(d["concepts"]) for d in defs)
    edges = sum(len(c["requires"]) for d in defs for c in d["concepts"])
    print(
        f"PASS  learning-path seeds: {len(defs)} path(s), {concepts} concept(s),"
        f" {edges} prerequisite edge(s) across {len(toml_files)} file(s)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
