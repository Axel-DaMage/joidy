"""Regression tests for #2280 — ``make db-health`` must fail when the
pgvector ``note_embeddings`` table (all AI embedding/RAG features) or the
gamification tables are absent, not just the note core."""

import importlib.util
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

_SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "verify_db_health.py"
_spec = importlib.util.spec_from_file_location("verify_db_health", _SCRIPT)
assert _spec and _spec.loader
vdh = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(vdh)


def _inspector_with(tables):
    inspector = MagicMock()
    inspector.get_table_names.return_value = list(tables)
    return inspector


def test_required_tables_include_embeddings_and_gamification():
    for table in ("note_embeddings", "xp_events", "goals"):
        assert table in vdh.REQUIRED_TABLES


@pytest.mark.parametrize("missing", ["note_embeddings", "xp_events", "goals"])
def test_check_db_health_fails_when_table_missing(missing):
    inspector = _inspector_with(sorted(vdh.REQUIRED_TABLES - {missing}))
    with patch.object(vdh, "inspect", return_value=inspector):
        with pytest.raises(SystemExit, match=missing):
            vdh.check_db_health()


def test_check_db_health_passes_when_all_tables_present():
    inspector = _inspector_with(sorted(vdh.REQUIRED_TABLES))
    with patch.object(vdh, "inspect", return_value=inspector):
        vdh.check_db_health()  # must not raise
