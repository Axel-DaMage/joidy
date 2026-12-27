"""Generate the endpoint reference in docs/api.md from the API's OpenAPI schema (#1999).

The endpoint tables between the BEGIN/END markers in docs/api.md are rendered
from ``main.app.openapi()`` so the doc cannot drift from the routers again.
Run from the ``api/`` directory (or inside the api container):

    python scripts/gen_api_reference.py            # rewrite docs/api.md in place
    python scripts/gen_api_reference.py --check    # exit 1 if docs/api.md is stale
    python scripts/gen_api_reference.py --doc /docs/api.md

``tests/test_api_reference_doc.py`` runs the same check in CI.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Any

API_DIR = Path(__file__).resolve().parent.parent
DEFAULT_DOC = API_DIR.parent / "docs" / "api.md"

BEGIN_MARKER = "<!-- BEGIN GENERATED ENDPOINTS (api/scripts/gen_api_reference.py) -->"
END_MARKER = "<!-- END GENERATED ENDPOINTS -->"

HTTP_METHODS = ("get", "post", "put", "patch", "delete")


def load_schema() -> dict[str, Any]:
    # List the opt-in /system/power routes regardless of the local .env, the
    # same route table the test suite builds (tests/conftest.py).
    os.environ["POWER_MANAGEMENT_ENABLED"] = "true"
    if str(API_DIR) not in sys.path:
        sys.path.insert(0, str(API_DIR))
    from main import app

    return app.openapi()


def _cell(text: str) -> str:
    return " ".join(text.split()).replace("``", "`")


def _schema_name(schema: dict[str, Any] | None) -> str:
    if not schema:
        return ""
    if "$ref" in schema:
        return str(schema["$ref"]).rsplit("/", 1)[-1]
    if schema.get("type") == "array":
        inner = _schema_name(schema.get("items"))
        return f"list[{inner}]" if inner else "list"
    for key in ("anyOf", "oneOf"):
        if key in schema:
            names = [n for n in (_schema_name(s) for s in schema[key]) if n]
            return " | ".join(names)
    if schema.get("type") == "null":
        return "None"
    return str(schema.get("type", ""))


def _group(path: str, op: dict[str, Any]) -> str:
    tags = op.get("tags") or []
    if not tags:
        return "core"
    if tags[0] == "integrations":
        return "integrations/" + path.split("/")[2]
    return str(tags[0])


def _summary(op: dict[str, Any]) -> str:
    description = (op.get("description") or "").strip().split("\n\n")[0]
    return _cell(description or op.get("summary", "")) or "—"


def _query(op: dict[str, Any]) -> str:
    names = [p["name"] for p in op.get("parameters", []) if p.get("in") == "query"]
    return ", ".join(f"`{n}`" for n in names) or "—"


def _body(op: dict[str, Any]) -> str:
    content = (op.get("requestBody") or {}).get("content") or {}
    if not content:
        return "—"
    if "multipart/form-data" in content or "application/x-www-form-urlencoded" in content:
        return "form"
    media = content.get("application/json") or next(iter(content.values()))
    name = _schema_name(media.get("schema"))
    return f"`{name}`" if name else "JSON"


def _response(op: dict[str, Any]) -> str:
    for code, response in op.get("responses", {}).items():
        if not code.startswith("2"):
            continue
        media = (response.get("content") or {}).get("application/json") or {}
        name = _schema_name(media.get("schema"))
        if name in {"", "object"}:
            name = ""
        shape = f"`{name}`" if name else ""
        if code == "200":
            return shape or "—"
        return f"{shape} ({code})".strip()
    return "—"


def render(schema: dict[str, Any]) -> str:
    grouped: dict[str, list[str]] = {}
    for path, item in schema["paths"].items():
        for method in HTTP_METHODS:
            op = item.get(method)
            if op is None:
                continue
            row = [
                method.upper(),
                f"`{path}`",
                "JWT" if op.get("security") else "No",
                _summary(op),
                _query(op),
                _body(op),
                _response(op),
            ]
            # GFM splits table cells on "|" even inside code spans (e.g. `Model | None`).
            cells = [cell.replace("|", "\\|") for cell in row]
            grouped.setdefault(_group(path, op), []).append("| " + " | ".join(cells) + " |")

    total = sum(len(rows) for rows in grouped.values())
    out = [
        BEGIN_MARKER,
        "<!-- Do not edit by hand: run `make api-docs` (or `cd api && python scripts/gen_api_reference.py`). -->",
        "",
        f"{total} operations in {len(grouped)} groups (grouped by OpenAPI tag; integrations by provider).",
        "",
    ]
    for group in sorted(grouped, key=lambda g: (g != "core", g)):
        out += [
            f"### {group}",
            "",
            "| Method | Path | Auth | Summary | Query | Body | Response |",
            "|--------|------|------|---------|-------|------|----------|",
            *grouped[group],
            "",
        ]
    out.append(END_MARKER)
    return "\n".join(out)


def splice(doc: str, generated: str) -> str:
    start = doc.find(BEGIN_MARKER)
    end = doc.find(END_MARKER)
    if start == -1 or end == -1 or end < start:
        raise ValueError(f"missing generated-section markers:\n{BEGIN_MARKER}\n{END_MARKER}")
    return doc[:start] + generated + doc[end + len(END_MARKER) :]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--doc", type=Path, default=DEFAULT_DOC, help="path to docs/api.md")
    parser.add_argument("--check", action="store_true", help="exit 1 instead of writing when the doc is stale")
    args = parser.parse_args(argv)

    current = args.doc.read_text(encoding="utf-8")
    updated = splice(current, render(load_schema()))
    if updated == current:
        print(f"{args.doc} is up to date")
        return 0
    if args.check:
        print(f"{args.doc} is stale: run `make api-docs`", file=sys.stderr)
        return 1
    args.doc.write_text(updated, encoding="utf-8")
    print(f"Updated {args.doc}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
