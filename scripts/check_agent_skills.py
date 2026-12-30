# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Agent skill-pack & docs-bundle drift gate (#2550, epic #2548).

Extends the docs-drift precedent (#2000) to the agent knowledge corpus:

1. **Pack metadata** — every ``ai-service/skills/packs/*.md`` must carry valid
   frontmatter, parsed and validated by the canonical loader
   (``ai-service/skills/loader.py`` — stdlib-only by design, imported here so
   the format can never diverge between runtime and gate).
2. **Source references** — each pack's ``sources:`` list must point at files
   that still exist. Renames/deletions in the cited code break the gate.
3. **Claims** — each pack's ``claims:`` strings must literally appear in the
   maintained codebase (settings keys, function names, env vars). A rename or
   removal silently invalidating the pack's guidance fails the gate.
4. **Path mentions** — backticked repo paths in pack bodies
   (``api/...``, ``docs/...``, ``AGENTS.md``, …) must exist (globs like
   ``docs/*.md`` resolve against the tree).
5. **Bundle sync** — ``api/agent_docs/`` must be byte-identical to a fresh
   build from the canonical sources (packs + ``docs/**/*.md`` + ``AGENTS.md``).
   The api image ships only ``api/``, so the bundle is what puts the corpus
   inside the container at runtime.

Usage:
    python3 scripts/check_agent_skills.py            # run all checks (CI gate)
    python3 scripts/check_agent_skills.py --update   # regenerate api/agent_docs/
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
PACKS_REL = "ai-service/skills/packs"
BUNDLE_REL = "api/agent_docs"
BUNDLE_KEEP_FILES = {"manifest.json", "README.md"}
MANIFEST_NAME = "manifest.json"

# Roots scanned for claim strings. ``api/agent_docs`` (generated copies — a
# claim would match its own bundle echo) and the packs themselves are excluded.
_CLAIM_SCAN_ROOTS = (
    "api",
    "ai-service",
    "worker",
    "cli",
    "scripts",
    "frontend/src",
    "docs",
    ".github",
    "aur",
    "yjs",
    "desktop",
)
_CLAIM_SCAN_FILES = (
    ".env.example",
    "AGENTS.md",
    "Makefile",
    "README.md",
    "CONTRIBUTING.md",
    "docker-compose.yml",
    "docker-compose.dev.yml",
    "pyproject.toml",
    "VERSION",
)
_CLAIM_SKIP_DIRS = {BUNDLE_REL, PACKS_REL}
_SKIP_DIR_NAMES = {".git", ".github", "__pycache__", "node_modules", "dist", "build", ".venv", "venv", ".pytest_cache"}
_MAX_SCAN_BYTES = 2_000_000

_PATH_MENTION_RE = re.compile(
    r"`((?:api|ai-service|worker|cli|scripts|docs|frontend|yjs|aur|desktop)/[A-Za-z0-9_.+\[\]/*-]+)`"
)
_ROOTFILE_RE = re.compile(
    r"`(AGENTS\.md|README\.md|Makefile|VERSION|\.env\.example|pyproject\.toml|docker-compose(?:\.[a-z]+)?\.yml)`"
)


def _packs_dir(repo_root: Path) -> Path:
    return repo_root / PACKS_REL


def _bundle_dir(repo_root: Path) -> Path:
    return repo_root / BUNDLE_REL


def _load_pack_parser():
    """Import the canonical pack parser (ai-service/skills is stdlib-only)."""
    ai_service = REPO_ROOT / "ai-service"
    if str(ai_service) not in sys.path:
        sys.path.insert(0, str(ai_service))
    from skills.loader import SkillPackError, parse_pack  # noqa: PLC0415

    return parse_pack, SkillPackError


def _parse_packs(repo_root: Path) -> tuple[list[Any], list[str]]:
    """Parse every pack; returns (packs, findings)."""
    parse_pack, skill_err = _load_pack_parser()
    packs_dir = _packs_dir(repo_root)
    findings: list[str] = []
    packs: list[Any] = []
    if not packs_dir.is_dir():
        return packs, [f"packs directory missing: {PACKS_REL}"]
    for path in sorted(packs_dir.glob("*.md")):
        try:
            packs.append(parse_pack(path))
        except skill_err as exc:
            findings.append(f"pack metadata: {exc}")
    if not packs:
        findings.append(f"pack metadata: no valid packs found in {PACKS_REL}")
    return packs, findings


def collect_bundle_sources(repo_root: Path) -> list[tuple[str, Path, str]]:
    """(bundle-rel-path, source-path, kind) for every bundled document."""
    out: list[tuple[str, Path, str]] = []

    def _add(rel: str, src: Path, kind: str) -> None:
        if src.is_file():
            out.append((rel, src, kind))

    _add("AGENTS.md", repo_root / "AGENTS.md", "root")
    adr_dir = repo_root / "docs" / "adr"
    if adr_dir.is_dir():
        for src in sorted(adr_dir.glob("*.md")):
            _add(f"adr/{src.name}", src, "adr")
    docs_dir = repo_root / "docs"
    if docs_dir.is_dir():
        for src in sorted(docs_dir.glob("*.md")):
            _add(f"docs/{src.name}", src, "doc")
    packs_dir = _packs_dir(repo_root)
    if packs_dir.is_dir():
        for src in sorted(packs_dir.glob("*.md")):
            _add(f"skills/{src.name}", src, "skill")
    return out


def build_manifest(repo_root: Path) -> dict:
    """Deterministic manifest — no timestamps, entries sorted by id."""
    entries = []
    for rel, src, kind in collect_bundle_sources(repo_root):
        data = src.read_bytes()
        entries.append(
            {
                "id": rel[:-3] if rel.endswith(".md") else rel,
                "kind": kind,
                "path": rel,
                "source": src.relative_to(repo_root).as_posix(),
                "sha256": hashlib.sha256(data).hexdigest(),
                "bytes": len(data),
            }
        )
    entries.sort(key=lambda e: e["id"])
    return {"format": 1, "entries": entries}


def write_bundle(repo_root: Path) -> None:
    """Regenerate ``api/agent_docs/`` from the canonical sources."""
    dest = _bundle_dir(repo_root)
    dest.mkdir(parents=True, exist_ok=True)
    expected = {MANIFEST_NAME, "README.md"}
    for rel, src, _kind in collect_bundle_sources(repo_root):
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, target)
        expected.add(rel)
    manifest = build_manifest(repo_root)
    (dest / MANIFEST_NAME).write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    # Remove stale generated files (hand-maintained README.md is in expected).
    for existing in sorted(dest.rglob("*")):
        if existing.is_file():
            rel = existing.relative_to(dest).as_posix()
            if rel not in expected:
                existing.unlink()
    # Prune dirs left empty by removals.
    for directory in sorted((d for d in dest.rglob("*") if d.is_dir()), key=lambda p: -len(p.parts)):
        if not any(directory.iterdir()):
            directory.rmdir()


def check_bundle_in_sync(repo_root: Path) -> list[str]:
    """Rebuild into a temp dir and diff against the committed bundle."""
    dest = _bundle_dir(repo_root)
    findings: list[str] = []
    if not dest.is_dir():
        return [f"bundle missing: {BUNDLE_REL} — run scripts/check_agent_skills.py --update"]
    with tempfile.TemporaryDirectory() as tmp:
        tmp_root = Path(tmp)
        # Build the expected file set from sources (not from the bundle).
        for rel, src, _kind in collect_bundle_sources(repo_root):
            target = tmp_root / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, target)
        (tmp_root / MANIFEST_NAME).write_text(json.dumps(build_manifest(repo_root), indent=2) + "\n", encoding="utf-8")
        expected_files = {MANIFEST_NAME} | {rel for rel, _src, _k in collect_bundle_sources(repo_root)}
        actual_files = {
            p.relative_to(dest).as_posix()
            for p in dest.rglob("*")
            # The hand-maintained bundle README is never generated — every
            # other file (including docs/adr/README.md) must match sources.
            if p.is_file() and p.relative_to(dest).as_posix() != "README.md"
        }
        for rel in sorted(expected_files - actual_files):
            findings.append(f"bundle stale: missing {BUNDLE_REL}/{rel}")
        for rel in sorted(actual_files - expected_files):
            findings.append(f"bundle stale: unexpected {BUNDLE_REL}/{rel}")
        for rel in sorted(expected_files & actual_files):
            if (dest / rel).read_bytes() != (tmp_root / rel).read_bytes():
                findings.append(f"bundle stale: {BUNDLE_REL}/{rel} differs from sources")
    return findings


def check_pack_source_refs(repo_root: Path, packs: list[Any]) -> list[str]:
    findings: list[str] = []
    for pack in packs:
        for source in pack.sources:
            if not (repo_root / source).exists():
                findings.append(f"pack {pack.name}: source does not exist: {source}")
    return findings


def _claim_corpus(repo_root: Path) -> list[Path]:
    files: list[Path] = []
    for rel in _CLAIM_SCAN_FILES:
        p = repo_root / rel
        if p.is_file():
            files.append(p)
    for root_rel in _CLAIM_SCAN_ROOTS:
        root = repo_root / root_rel
        if not root.is_dir():
            continue
        for path in root.rglob("*"):
            if not path.is_file():
                continue
            rel = path.relative_to(repo_root).as_posix()
            if any(rel == skip or rel.startswith(skip + "/") for skip in _CLAIM_SKIP_DIRS):
                continue
            if any(part in _SKIP_DIR_NAMES or part.startswith(".") for part in path.relative_to(root).parts[:-1]):
                continue
            if path.name.startswith("."):
                continue
            files.append(path)
    return files


def _grep_claim(claim: str, corpus: list[Path]) -> Path | None:
    needle = claim.encode()
    for path in corpus:
        try:
            if path.stat().st_size > _MAX_SCAN_BYTES:
                continue
            if needle in path.read_bytes():
                return path
        except OSError:
            continue
    return None


def check_pack_claims(repo_root: Path, packs: list[Any]) -> list[str]:
    corpus = _claim_corpus(repo_root)
    findings: list[str] = []
    for pack in packs:
        for claim in pack.claims:
            hit = _grep_claim(claim, corpus)
            if hit is None:
                findings.append(f"pack {pack.name}: claim {claim!r} not found anywhere in the codebase")
    return findings


def check_pack_path_mentions(repo_root: Path, packs: list[Any]) -> list[str]:
    findings: list[str] = []
    for pack in packs:
        body = pack.body
        mentioned = set(_PATH_MENTION_RE.findall(body)) | set(_ROOTFILE_RE.findall(body))
        for mention in sorted(mentioned):
            target = repo_root / mention
            if "*" in mention:
                # Glob mentions (e.g. `docs/*.md`) must match at least one file.
                parent = repo_root / mention.split("*")[0].rstrip("/")
                if not parent.parent.exists() or not list(repo_root.glob(mention)):
                    findings.append(f"pack {pack.name}: path mention {mention!r} matches nothing")
            elif not target.exists():
                findings.append(f"pack {pack.name}: path mention does not exist: {mention}")
    return findings


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if "--update" in args:
        write_bundle(REPO_ROOT)
        print(f"PASS  bundle regenerated at {BUNDLE_REL}/")
        return 0

    failures = 0
    packs, findings = _parse_packs(REPO_ROOT)
    if findings:
        failures += len(findings)
        for f in findings:
            print(f"FAIL  {f}")
    else:
        print(f"PASS  pack metadata: {len(packs)} pack(s) parse cleanly")

    for label, result in (
        ("pack source refs", check_pack_source_refs(REPO_ROOT, packs)),
        ("pack claims", check_pack_claims(REPO_ROOT, packs)),
        ("pack path mentions", check_pack_path_mentions(REPO_ROOT, packs)),
        ("bundle sync", check_bundle_in_sync(REPO_ROOT)),
    ):
        if result:
            failures += len(result)
            for f in result:
                print(f"FAIL  {f}")
        else:
            print(f"PASS  {label}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
