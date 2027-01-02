"""Unit tests for the #2552 write/integration tool specs + dispatch.

The registry advertises the write tools with the exact names the api
implements (``api/services/agent_tools.py`` is the source of truth for
execution). These tests pin the contract: every registered name must reach
the api's ``/internal/agent-tools/{name}`` endpoint, schemas stay
JSON-object shaped, and a pending-confirmation response surfaces as data —
never an exception.
"""

import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import tool_registry
from tool_schema import validate_tool_schema

WRITE_TOOLS = {
    "create_note",
    "update_note",
    "create_goal",
    "update_goal",
    "set_goal_state",
    "checkin_streak",
    "freeze_streak",
    "create_calendar_task",
    "complete_calendar_task",
    "github_create_issue",
    "github_comment_issue",
    "github_close_issue",
    "gmail_send",
    "gmail_archive",
    "gcal_create_event",
    "gcal_update_event",
    "gcal_delete_event",
    "contacts_create",
    "contacts_update",
    "contacts_delete",
    # #2742: credential-adjacent — confirmation-gated like every write tool.
    "mobile_create_pairing_code",
}

NEW_READ_TOOLS = {
    "semantic_search_notes",
    "get_goal_content",
    "list_streaks",
    "list_calendar_tasks",
    "github_list_repos",
    "github_list_issues",
    "github_activity",
    "gmail_search",
    "gcal_list_events",
    "contacts_list",
    # #2742: mobile onboarding reads (epic #2733).
    "mobile_pairing_status",
    "system_connectivity_hints",
}


class TestWriteToolSpecs(unittest.TestCase):
    def test_all_write_tools_registered(self):
        for name in WRITE_TOOLS | NEW_READ_TOOLS:
            self.assertIn(name, tool_registry.TOOL_REGISTRY, name)

    def test_write_specs_are_valid_schemas(self):
        for name in WRITE_TOOLS | NEW_READ_TOOLS:
            errors = validate_tool_schema(tool_registry.TOOL_REGISTRY[name].parameters)
            self.assertEqual(errors, [], f"{name}: {errors}")

    def test_write_descriptions_disclose_confirmation(self):
        """Every write tool must tell the model it is confirmation-gated."""
        for name in WRITE_TOOLS:
            desc = tool_registry.TOOL_REGISTRY[name].description.lower()
            self.assertIn("confirm", desc, f"{name} description missing confirmation hint")

    def test_no_duplicate_names(self):
        names = [s["name"] for s in tool_registry.list_tool_specs()]
        self.assertEqual(len(names), len(set(names)))


class _FakeResponse:
    def __init__(self, status_code=200, payload=None):
        self.status_code = status_code
        self._payload = payload if payload is not None else {}
        self.content = b"{}"

    def json(self):
        return self._payload


class TestWriteDispatch(unittest.IsolatedAsyncioTestCase):
    def _client(self, response):
        client = MagicMock()
        client.is_closed = False
        client.post = AsyncMock(return_value=response)
        return client

    async def test_write_tool_dispatches_to_internal_endpoint(self):
        client = self._client(
            _FakeResponse(
                200,
                {"result": {"status": "pending_confirmation", "action_id": 7}},
            )
        )
        with patch.object(tool_registry, "_tool_client", client):
            result = await tool_registry.execute_tool("create_goal", {"title": "X"})
        self.assertEqual(result["status"], "pending_confirmation")
        self.assertEqual(result["action_id"], 7)
        url = client.post.call_args.args[0]
        self.assertTrue(url.endswith("/internal/agent-tools/create_goal"), url)

    async def test_pending_confirmation_is_data_not_error(self):
        """A dry-run payload must come back intact for the transcript."""
        payload = {
            "status": "pending_confirmation",
            "action_id": 3,
            "tool": "gmail_send",
            "preview": {"summary": "Send email"},
        }
        client = self._client(_FakeResponse(200, {"result": payload}))
        with patch.object(tool_registry, "_tool_client", client):
            result = await tool_registry.execute_tool("gmail_send", {"to": "a@b.c", "body": "x"})
        self.assertEqual(result, payload)

    async def test_client_origin_forwarded_when_present(self):
        """#2742: the browser origin rides the callback body out-of-band so
        the pairing tools can resolve the QR base the UI would use."""
        client = self._client(_FakeResponse(200, {"result": {"pending": False}}))
        with patch.object(tool_registry, "_tool_client", client):
            await tool_registry.execute_tool("mobile_pairing_status", {}, client_origin="http://192.168.1.10:3000")
        body = client.post.call_args.kwargs["json"]
        self.assertEqual(body["client_origin"], "http://192.168.1.10:3000")

    async def test_client_origin_omitted_when_absent(self):
        """Backward compat: no origin → the field is absent from the wire body."""
        client = self._client(_FakeResponse(200, {"result": {"pending": False}}))
        with patch.object(tool_registry, "_tool_client", client):
            await tool_registry.execute_tool("mobile_pairing_status", {})
        body = client.post.call_args.kwargs["json"]
        self.assertNotIn("client_origin", body)


if __name__ == "__main__":
    unittest.main()
