#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Repo-wide GitHub Action pinning gate (#2131).

#2035 fixed a floating ``actions/checkout@vN`` plus ``persist-credentials``
in ``dco.yml``; this is the standing guard so the pattern cannot come back
in any of the workflows or composite actions.

Every remote ``uses:`` reference in ``.github/workflows/`` and
``.github/actions/`` must be:

* pinned to a full-length (40-hex) commit SHA — never a mutable ref like
  ``@v7`` or ``@main`` — AND
* annotated with a ``# vX.Y.Z`` version comment naming the release tag the
  SHA belongs to (the comment is what makes bumps reviewable and what
  dependabot updates; a bare SHA is unverifiable).

Local composite actions (``uses: ./...``) are exempt — they are pinned by
the checkout ref itself. ``docker://`` images must be digest-pinned
(``@sha256:``).

Additionally, every workflow file must declare a ``permissions:`` block
(top-level or per-job) and ``write-all`` is banned — least privilege is the
repo default (#1297).

Usage:
    python3 scripts/check_action_pins.py        # exit 1 on violations
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
GITHUB_DIR = REPO_ROOT / ".github"

# `uses: owner/repo[/sub/path]@<ref>` inside a step (leading dash optional).
USES_RE = re.compile(r"^\s*-?\s*uses:\s*(\S+)\s*(?:#.*)?$")
SHA_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_./-]+@([0-9a-f]{40})$")
VERSION_COMMENT_RE = re.compile(r"#\s*v\d")
DOCKER_REF_RE = re.compile(r"^docker://(\S+)$")
PERMISSIONS_RE = re.compile(r"^\s*permissions:\s*(.*)$", re.MULTILINE)


def _uses_violations(path: Path, repo_root: Path = REPO_ROOT) -> list[str]:
    """Return one message per unpinned/comment-less ``uses:`` in *path*."""
    failures: list[str] = []
    rel = path.relative_to(repo_root)
    for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        m = USES_RE.match(line)
        if not m:
            continue
        ref = m.group(1)
        if ref.startswith("./"):
            continue  # local composite action — pinned by the checkout ref
        docker = DOCKER_REF_RE.match(ref)
        if docker:
            if "@sha256:" not in docker.group(1):
                failures.append(
                    f"{rel}:{lineno}: docker image '{ref}' is not digest-pinned "
                    "(use docker://image@sha256:<digest>)"
                )
            continue
        sha_match = SHA_RE.match(ref)
        if not sha_match:
            failures.append(
                f"{rel}:{lineno}: '{ref}' is not pinned to a full 40-char commit SHA "
                "(floating tags/branches are mutable — supply-chain risk, see #2035)"
            )
            continue
        if not VERSION_COMMENT_RE.search(line):
            failures.append(
                f"{rel}:{lineno}: '{ref}' is SHA-pinned but lacks a '# vX.Y.Z' version "
                "comment — the tag annotation is what makes bumps reviewable"
            )
    return failures


def _permissions_violations(path: Path, repo_root: Path = REPO_ROOT) -> list[str]:
    """Require a ``permissions:`` block and ban ``write-all`` per workflow."""
    rel = path.relative_to(repo_root)
    text = path.read_text(encoding="utf-8")
    failures: list[str] = []
    blocks = PERMISSIONS_RE.findall(text)
    if not blocks:
        failures.append(
            f"{rel}: workflow declares no 'permissions:' block — declare one "
            "(top-level or per-job); least privilege is the repo default (#1297)"
        )
    for lineno, line in enumerate(text.splitlines(), 1):
        m = PERMISSIONS_RE.match(line)
        if m and m.group(1).strip() == "write-all":
            failures.append(f"{rel}:{lineno}: 'permissions: write-all' is banned")
    return failures


def check(repo_root: Path = REPO_ROOT) -> list[str]:
    github_dir = repo_root / ".github"
    failures: list[str] = []
    workflow_files = sorted((github_dir / "workflows").glob("*.yml")) + sorted(
        (github_dir / "workflows").glob("*.yaml")
    )
    action_files = sorted((github_dir / "actions").rglob("*.yml")) + sorted(
        (github_dir / "actions").rglob("*.yaml")
    )
    for path in workflow_files + action_files:
        failures.extend(_uses_violations(path, repo_root))
    for path in workflow_files:
        failures.extend(_permissions_violations(path, repo_root))
    return failures


def main() -> int:
    failures = check()
    for failure in failures:
        print(f"FAIL  {failure}")
    if failures:
        print(
            f"\n{len(failures)} action-pinning violation(s) — every remote 'uses:' "
            "must be a 40-char SHA with a '# vX.Y.Z' comment (#2131)"
        )
        return 1
    print("PASS  all workflow/action 'uses:' refs are SHA-pinned with version comments; permissions declared")
    return 0


if __name__ == "__main__":
    sys.exit(main())
