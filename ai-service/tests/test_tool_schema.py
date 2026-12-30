"""Unit tests for the JSON-schema subset validator (#2549)."""

import unittest

from tool_schema import validate_tool_schema, validate_value

_SEARCH_SCHEMA = {
    "type": "object",
    "properties": {
        "query": {"type": "string", "minLength": 1, "maxLength": 300},
        "limit": {"type": "integer", "minimum": 1, "maximum": 25},
        "tags": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["query"],
    "additionalProperties": False,
}


class TestValidateValue(unittest.TestCase):
    def test_valid_args_accepted(self):
        self.assertEqual(validate_value(_SEARCH_SCHEMA, {"query": "foo"}), [])
        self.assertEqual(validate_value(_SEARCH_SCHEMA, {"query": "foo", "limit": 3}), [])

    def test_missing_required_rejected(self):
        errors = validate_value(_SEARCH_SCHEMA, {})
        self.assertTrue(any("required" in e for e in errors))

    def test_wrong_type_rejected(self):
        errors = validate_value(_SEARCH_SCHEMA, {"query": 42})
        self.assertTrue(any("expected" in e for e in errors))

    def test_bool_is_not_integer(self):
        errors = validate_value(_SEARCH_SCHEMA, {"query": "x", "limit": True})
        self.assertTrue(any("integer" in e for e in errors))

    def test_numeric_bounds_rejected(self):
        self.assertTrue(validate_value(_SEARCH_SCHEMA, {"query": "x", "limit": 0}))
        self.assertTrue(validate_value(_SEARCH_SCHEMA, {"query": "x", "limit": 26}))
        self.assertFalse(validate_value(_SEARCH_SCHEMA, {"query": "x", "limit": 25}))

    def test_additional_properties_rejected(self):
        errors = validate_value(_SEARCH_SCHEMA, {"query": "x", "evil": "DROP TABLE"})
        self.assertTrue(any("unexpected" in e for e in errors))

    def test_string_length_bounds(self):
        self.assertTrue(validate_value(_SEARCH_SCHEMA, {"query": ""}))
        self.assertTrue(validate_value(_SEARCH_SCHEMA, {"query": "x" * 301}))

    def test_nested_array_items_validated(self):
        self.assertEqual(validate_value(_SEARCH_SCHEMA, {"query": "x", "tags": ["a", "b"]}), [])
        errors = validate_value(_SEARCH_SCHEMA, {"query": "x", "tags": ["a", 5]})
        self.assertTrue(any("$." in e or "[" in e for e in errors))

    def test_enum_rejected(self):
        schema = {"type": "string", "enum": ["a", "b"]}
        self.assertEqual(validate_value(schema, "a"), [])
        self.assertTrue(validate_value(schema, "c"))

    def test_non_dict_args_rejected_when_object_expected(self):
        for bad in ("x", 3, [1], None, True):
            self.assertTrue(validate_value(_SEARCH_SCHEMA, bad), bad)

    def test_deeply_nested_args_bail_out(self):
        schema = {"type": "object", "properties": {"a": {"type": "object", "properties": {}}}}
        value: dict = {}
        cur = value
        for _ in range(50):
            cur["a"] = {}
            cur = cur["a"]
        errors = validate_value(schema, value)
        # Depth cap must terminate recursion — errors or not, it returns.
        self.assertIsInstance(errors, list)


class TestValidateToolSchema(unittest.TestCase):
    def test_registered_schemas_are_valid(self):
        from tool_registry import TOOL_REGISTRY

        for name, spec in TOOL_REGISTRY.items():
            self.assertEqual(validate_tool_schema(spec.parameters), [], name)

    def test_rejects_non_object_root(self):
        self.assertTrue(validate_tool_schema({"type": "array"}))

    def test_rejects_bad_properties(self):
        self.assertTrue(validate_tool_schema({"type": "object", "properties": ["x"]}))
