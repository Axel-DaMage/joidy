"""Unit tests for the agent tool registry and api-callback executor (#2549)."""

import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import tool_registry
from config import settings


class TestRegistry(unittest.TestCase):
    def test_registry_has_read_tools(self):
        for name in ("search_notes", "get_note", "list_goals"):
            self.assertIn(name, tool_registry.TOOL_REGISTRY)

    def test_specs_have_canonical_shape(self):
        for spec in tool_registry.list_tool_specs():
            self.assertIn("name", spec)
            self.assertIn("description", spec)
            self.assertIn("parameters", spec)
            self.assertEqual(spec["parameters"]["type"], "object")

    def test_args_digest_stable_and_secret_free(self):
        d1 = tool_registry.args_digest({"query": "private stuff"})
        d2 = tool_registry.args_digest({"query": "private stuff"})
        self.assertEqual(d1, d2)
        self.assertEqual(len(d1), 16)
        self.assertNotIn("private", d1)
        # Key order doesn't matter — canonical JSON sort.
        self.assertEqual(d1, tool_registry.args_digest({"query": "private stuff"}))
        self.assertEqual(tool_registry.args_digest({"a": 1, "b": 2}), tool_registry.args_digest({"b": 2, "a": 1}))


class _FakeResponse:
    def __init__(self, status_code=200, payload=None):
        self.status_code = status_code
        self._payload = payload if payload is not None else {}
        self.content = b"{}"

    def json(self):
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


class TestExecuteTool(unittest.IsolatedAsyncioTestCase):
    def _client(self, response):
        client = MagicMock()
        client.is_closed = False
        client.post = AsyncMock(return_value=response)
        return client

    async def test_posts_to_internal_endpoint_with_secret(self):
        client = self._client(_FakeResponse(200, {"result": {"notes": []}}))
        with (
            patch.object(tool_registry, "_tool_client", client),
            patch.object(settings, "internal_secret", "s3cr3t"),
            patch.object(settings, "api_base_url", "http://api:8000"),
        ):
            result = await tool_registry.execute_tool("search_notes", {"query": "x"})
        self.assertEqual(result, {"notes": []})
        url = client.post.call_args.args[0]
        self.assertEqual(url, "http://api:8000/internal/agent-tools/search_notes")
        headers = client.post.call_args.kwargs["headers"]
        self.assertEqual(headers["X-Internal-Secret"], "s3cr3t")
        body = client.post.call_args.kwargs["json"]
        self.assertEqual(body, {"arguments": {"query": "x"}, "user_id": 1})

    async def test_forwards_caller_user_id(self):
        """The requesting user's id rides the tool callback body so the api
        scopes staged actions per owner (#2552)."""
        client = self._client(_FakeResponse(200, {"result": {"notes": []}}))
        with (
            patch.object(tool_registry, "_tool_client", client),
            patch.object(settings, "api_base_url", "http://api:8000"),
        ):
            await tool_registry.execute_tool("search_notes", {"query": "x"}, user_id=7)
        body = client.post.call_args.kwargs["json"]
        self.assertEqual(body, {"arguments": {"query": "x"}, "user_id": 7})

    async def test_no_secret_header_when_unset(self):
        client = self._client(_FakeResponse(200, {"result": {}}))
        with (
            patch.object(tool_registry, "_tool_client", client),
            patch.object(settings, "internal_secret", ""),
        ):
            await tool_registry.execute_tool("list_goals", {})
        self.assertNotIn("X-Internal-Secret", client.post.call_args.kwargs["headers"])

    async def test_transport_error_maps_to_execution_error(self):
        import httpx

        client = self._client(httpx.ConnectError("down"))
        client.post = AsyncMock(side_effect=httpx.ConnectError("down"))
        with (
            patch.object(tool_registry, "_tool_client", client),
            self.assertRaises(tool_registry.ToolExecutionError),
        ):
            await tool_registry.execute_tool("search_notes", {"query": "x"})

    async def test_api_4xx_maps_to_execution_error(self):
        client = self._client(_FakeResponse(404, {"detail": "unknown"}))
        with (
            patch.object(tool_registry, "_tool_client", client),
            self.assertRaises(tool_registry.ToolExecutionError) as ctx,
        ):
            await tool_registry.execute_tool("search_notes", {"query": "x"})
        self.assertIn("does not implement", str(ctx.exception))

    async def test_api_422_maps_to_execution_error(self):
        client = self._client(_FakeResponse(422, {"detail": []}))
        with (
            patch.object(tool_registry, "_tool_client", client),
            self.assertRaises(tool_registry.ToolExecutionError) as ctx,
        ):
            await tool_registry.execute_tool("get_note", {"note_id": -1})
        self.assertIn("422", str(ctx.exception))

    async def test_non_dict_result_wrapped(self):
        client = self._client(_FakeResponse(200, {"result": ["a", "b"]}))
        with patch.object(tool_registry, "_tool_client", client):
            result = await tool_registry.execute_tool("search_notes", {"query": "x"})
        self.assertEqual(result, {"result": ["a", "b"]})
