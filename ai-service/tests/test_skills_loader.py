# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the skill-pack loader/registry (#2550, epic #2548)."""

import pytest
import skills.loader as loader
from skills.loader import (
    SkillPackError,
    get_pack,
    list_packs,
    parse_pack,
    render_system_prompt_block,
)


def test_list_packs_ships_bundled_packs():
    names = [p.name for p in list_packs()]
    assert names == ["joidy-domain", "joidy-product", "mobile-setup", "obsidian-vault"]


def test_packs_carry_version_and_release_stamp():
    for pack in list_packs():
        assert pack.version >= 1
        assert pack.release.count(".") >= 2  # semver-ish stamp
        assert pack.description
        assert pack.sources
        assert pack.body


def test_get_pack_returns_body():
    pack = get_pack("obsidian-vault")
    assert "managed" in pack.body.lower()
    assert pack.token_estimate > 0


def test_get_pack_unknown_raises():
    with pytest.raises(KeyError):
        get_pack("nope")


def test_render_block_wraps_packs_in_trusted_tag():
    block = render_system_prompt_block()
    assert block.startswith("<joidy_skills>")
    assert block.endswith("</joidy_skills>")
    assert '<skill name="obsidian-vault" version="1"' in block
    assert block.count("<skill name=") == 4


def test_render_block_subset_and_order():
    block = render_system_prompt_block(["joidy-product"])
    assert block.count("<skill name=") == 1
    assert "joidy-product" in block


def test_render_block_unknown_raises():
    with pytest.raises(KeyError):
        render_system_prompt_block(["ghost"])


def test_dotted_parent_directory_does_not_hide_packs(tmp_path, monkeypatch):
    """Regression for #2664: a dot-prefixed ancestor directory (e.g. running
    inside ``.devin-worktrees``) must not exclude packs — the hidden-path
    exclusion only applies within the pack root."""
    packs_dir = tmp_path / ".devin-worktrees" / "issue-2664" / "packs"
    packs_dir.mkdir(parents=True)
    (packs_dir / "mini.md").write_text(
        "---\npack: mini\nversion: 1\nrelease: 2.5.1\ndescription: tiny\n---\nbody\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(loader, "PACKS_DIR", packs_dir)
    try:
        loader.reload_packs()
        assert [p.name for p in loader.list_packs()] == ["mini"]
    finally:
        # Drop the patched-dir cache so later tests see the real packs again.
        loader.reload_packs()


def test_parse_pack_rejects_missing_frontmatter(tmp_path):
    bad = tmp_path / "bad.md"
    bad.write_text("# no frontmatter\n", encoding="utf-8")
    with pytest.raises(SkillPackError):
        parse_pack(bad)


def test_parse_pack_rejects_name_mismatch(tmp_path):
    bad = tmp_path / "wrong-name.md"
    bad.write_text(
        "---\npack: other-name\nversion: 1\nrelease: 2.5.1\ndescription: x\n---\nbody\n",
        encoding="utf-8",
    )
    with pytest.raises(SkillPackError):
        parse_pack(bad)


def test_parse_pack_rejects_non_semver_release(tmp_path):
    bad = tmp_path / "bad.md"
    bad.write_text(
        "---\npack: bad\nversion: 1\nrelease: soon\ndescription: x\n---\nbody\n",
        encoding="utf-8",
    )
    with pytest.raises(SkillPackError):
        parse_pack(bad)


def test_parse_pack_accepts_minimal(tmp_path):
    good = tmp_path / "mini.md"
    good.write_text(
        "---\npack: mini\nversion: 2\nrelease: 3.0.0-rc1\ndescription: tiny\n"
        "sources: a.py, b.md\nclaims: FOO, BAR\n---\n\n# body\n",
        encoding="utf-8",
    )
    pack = parse_pack(good)
    assert pack.name == "mini"
    assert pack.version == 2
    assert pack.release == "3.0.0-rc1"
    assert pack.sources == ("a.py", "b.md")
    assert pack.claims == ("FOO", "BAR")
    assert pack.body == "# body"
