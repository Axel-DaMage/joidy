"""docs/api.md endpoint index must match the live OpenAPI schema (#1999).

Fix a failure with ``make api-docs`` (or ``python scripts/gen_api_reference.py``
from ``api/``) and commit the regenerated docs/api.md.
"""

import importlib.util
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "gen_api_reference.py"
_spec = importlib.util.spec_from_file_location("gen_api_reference", _SCRIPT)
assert _spec and _spec.loader
gen = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gen)


@pytest.mark.skipif(not gen.DEFAULT_DOC.is_file(), reason="docs/ not mounted (api container)")
def test_api_md_endpoint_index_is_current():
    doc = gen.DEFAULT_DOC.read_text(encoding="utf-8")
    assert gen.splice(doc, gen.render(gen.load_schema())) == doc, (
        "docs/api.md endpoint index is stale: run `make api-docs` and commit the result"
    )
    assert gen.main(["--check"]) == 0


def test_every_route_module_is_listed():
    rendered = gen.render(gen.load_schema())
    for prefix in ("/focus/", "/ritual/", "/inbox/", "/telegram/", "/achievements/", "/analytics/", "/calendar/"):
        assert f"`{prefix}" in rendered, prefix
