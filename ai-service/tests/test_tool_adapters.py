"""Per-provider tool-call adapter tests (#2549).

Each provider gets: request translation (canonical transcript + tool specs →
provider wire format) and response parsing (provider reply → ToolTurn), plus
the JSON-mode fallback path for providers without native tools. SDKs are
mocked — no network, no API keys.
"""

import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from clients.base import parse_json_mode_turn, render_json_mode_prompt

_TOOLS = [
    {
        "name": "search_notes",
        "description": "Search notes",
        "parameters": {
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
        },
    }
]

_TRANSCRIPT = [
    {"role": "user", "content": "find my notes"},
    {
        "role": "assistant",
        "content": "",
        "tool_calls": [{"id": "c1", "name": "search_notes", "arguments": {"query": "metas"}}],
    },
    {"role": "tool", "tool_call_id": "c1", "name": "search_notes", "content": '{"notes": []}'},
]


# ── JSON-mode fallback (base-class implementation) ─────────────────────


class TestJsonModeFallback(unittest.TestCase):
    def test_parses_tool_calls(self):
        text = '{"tool_calls": [{"name": "search_notes", "arguments": {"query": "x"}}]}'
        turn = parse_json_mode_turn(text)
        self.assertEqual(len(turn.tool_calls), 1)
        self.assertEqual(turn.tool_calls[0].name, "search_notes")
        self.assertEqual(turn.tool_calls[0].arguments, {"query": "x"})
        self.assertTrue(turn.tool_calls[0].id)  # synthesized id

    def test_parses_final_response(self):
        turn = parse_json_mode_turn('{"response": "all done"}')
        self.assertEqual(turn.tool_calls, [])
        self.assertEqual(turn.text, "all done")

    def test_prose_wrapped_json(self):
        text = 'Sure! ```json\n{"tool_calls": [{"name": "list_goals", "arguments": {}}]}\n``` done'
        turn = parse_json_mode_turn(text)
        self.assertEqual(len(turn.tool_calls), 1)
        self.assertEqual(turn.tool_calls[0].name, "list_goals")

    def test_arguments_as_json_string(self):
        text = '{"tool_calls": [{"name": "get_note", "arguments": "{\\"note_id\\": 3}"}]}'
        turn = parse_json_mode_turn(text)
        self.assertEqual(turn.tool_calls[0].arguments, {"note_id": 3})

    def test_no_json_degrades_to_plain_text(self):
        """Graceful degradation: a model ignoring the contract still answers."""
        turn = parse_json_mode_turn("I just answer in prose, no JSON at all")
        self.assertEqual(turn.tool_calls, [])
        self.assertIn("prose", turn.text)

    def test_malformed_items_dropped(self):
        text = '{"tool_calls": [{"arguments": {}}, 42, {"name": "ok", "arguments": {}}]}'
        turn = parse_json_mode_turn(text)
        self.assertEqual(len(turn.tool_calls), 1)
        self.assertEqual(turn.tool_calls[0].name, "ok")

    def test_prompt_renders_transcript_and_tools(self):
        prompt = render_json_mode_prompt(_TRANSCRIPT, _TOOLS)
        self.assertIn("<transcript>", prompt)
        self.assertIn("<tool_result", prompt)
        self.assertIn("find my notes", prompt)


class TestJsonModeDefaultImpl(unittest.IsolatedAsyncioTestCase):
    async def test_base_class_default_uses_json_mode(self):
        """chat_with_tools default → prompt contract + parse (#2549)."""
        from clients.base import BaseLLMClient

        class DummyLLM(BaseLLMClient):
            @property
            def provider_name(self):
                return "dummy"

            async def embed_text(self, text):
                return []

            async def generate(self, prompt, temperature=0.2, max_tokens=256, system_prompt=None):
                self.last_prompt = prompt
                self.last_system = system_prompt
                return '{"tool_calls": [{"name": "search_notes", "arguments": {"query": "q"}}]}'

        client = DummyLLM()
        turn = await client.chat_with_tools([{"role": "user", "content": "hi"}], _TOOLS)
        self.assertEqual(turn.tool_calls[0].name, "search_notes")
        self.assertEqual(client.tool_capability, "json_mode")
        # The contract and specs must be in the prompts the model saw.
        self.assertIn("search_notes", client.last_system)
        self.assertIn("<transcript>", client.last_prompt)


# ── OpenAI ─────────────────────────────────────────────────────────────


class TestOpenAIToolAdapter(unittest.IsolatedAsyncioTestCase):
    def _make_client(self):
        from clients.openai import OpenAIClient

        with patch("clients.openai.AsyncOpenAI") as mock_cls:
            client = OpenAIClient(api_key="fake", model="gpt-4o-mini")
        return client, mock_cls.return_value

    async def test_request_translation(self):
        from clients.openai import to_openai_messages, to_openai_tool_specs

        specs = to_openai_tool_specs(_TOOLS)
        self.assertEqual(specs[0]["type"], "function")
        self.assertEqual(specs[0]["function"]["name"], "search_notes")

        messages = to_openai_messages(_TRANSCRIPT, system_prompt="sys")
        self.assertEqual(messages[0], {"role": "system", "content": "sys"})
        self.assertEqual(messages[1], {"role": "user", "content": "find my notes"})
        assistant = messages[2]
        self.assertEqual(assistant["role"], "assistant")
        self.assertEqual(assistant["tool_calls"][0]["id"], "c1")
        self.assertEqual(assistant["tool_calls"][0]["function"]["name"], "search_notes")
        self.assertEqual(json.loads(assistant["tool_calls"][0]["function"]["arguments"]), {"query": "metas"})
        self.assertEqual(messages[3], {"role": "tool", "tool_call_id": "c1", "content": '{"notes": []}'})

    async def test_chat_with_tools_parses_response(self):
        client, inst = self._make_client()
        tc = SimpleNamespace(id="call_1", function=SimpleNamespace(name="search_notes", arguments='{"query": "x"}'))
        resp = MagicMock()
        resp.choices = [MagicMock(message=MagicMock(content=None, tool_calls=[tc]))]
        inst.chat.completions.create = AsyncMock(return_value=resp)

        turn = await client.chat_with_tools(_TRANSCRIPT[:1], _TOOLS)
        self.assertEqual(len(turn.tool_calls), 1)
        self.assertEqual(turn.tool_calls[0].id, "call_1")
        self.assertEqual(turn.tool_calls[0].name, "search_notes")
        self.assertEqual(turn.tool_calls[0].arguments, {"query": "x"})

        kwargs = inst.chat.completions.create.call_args.kwargs
        self.assertIn("tools", kwargs)
        self.assertEqual(kwargs["tools"][0]["function"]["name"], "search_notes")
        self.assertEqual(client.tool_capability, "native")

    async def test_chat_with_tools_text_response(self):
        client, inst = self._make_client()
        resp = MagicMock()
        resp.choices = [MagicMock(message=MagicMock(content="here you go", tool_calls=None))]
        inst.chat.completions.create = AsyncMock(return_value=resp)
        turn = await client.chat_with_tools(_TRANSCRIPT[:1], _TOOLS)
        self.assertEqual(turn.text, "here you go")
        self.assertEqual(turn.tool_calls, [])

    def test_malformed_arguments_json_becomes_empty_dict(self):
        from clients.openai import parse_openai_tool_turn

        tc = SimpleNamespace(id="c", function=SimpleNamespace(name="search_notes", arguments="{oops"))
        turn = parse_openai_tool_turn(SimpleNamespace(content=None, tool_calls=[tc]))
        self.assertEqual(turn.tool_calls[0].arguments, {})


# ── OpenRouter ─────────────────────────────────────────────────────────


class TestOpenRouterToolAdapter(unittest.IsolatedAsyncioTestCase):
    class _Resp:
        def __init__(self, payload, status=200):
            self._payload = payload
            self.status = status

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def json(self):
            return self._payload

        async def text(self):
            return ""

    def _make_client(self, payload):
        from clients.openrouter import OpenRouterClient

        client = OpenRouterClient(api_key="k", model="openai/gpt-4o-mini")
        session = MagicMock()
        session.closed = False
        session.post = MagicMock(return_value=self._Resp(payload))
        client._session = session
        return client, session

    async def test_wire_translation_and_parse(self):
        payload = {
            "choices": [
                {
                    "message": {
                        "content": None,
                        "tool_calls": [
                            {
                                "id": "tc_9",
                                "type": "function",
                                "function": {"name": "get_note", "arguments": '{"note_id": 7}'},
                            }
                        ],
                    }
                }
            ]
        }
        client, session = self._make_client(payload)
        turn = await client.chat_with_tools(_TRANSCRIPT[:1], _TOOLS, system_prompt="sys")

        sent = session.post.call_args.kwargs["json"]
        self.assertEqual(sent["tools"][0]["function"]["name"], "search_notes")
        self.assertEqual(sent["messages"][0], {"role": "system", "content": "sys"})
        self.assertEqual(turn.tool_calls[0].id, "tc_9")
        self.assertEqual(turn.tool_calls[0].arguments, {"note_id": 7})
        self.assertEqual(client.tool_capability, "native")

    async def test_tool_result_message_on_wire(self):
        payload = {"choices": [{"message": {"content": "done", "tool_calls": None}}]}
        client, session = self._make_client(payload)
        await client.chat_with_tools(_TRANSCRIPT, _TOOLS)
        sent = session.post.call_args.kwargs["json"]
        tool_msg = sent["messages"][-1]
        self.assertEqual(tool_msg["role"], "tool")
        self.assertEqual(tool_msg["tool_call_id"], "c1")


# ── Anthropic ──────────────────────────────────────────────────────────


class TestAnthropicToolAdapter(unittest.IsolatedAsyncioTestCase):
    def _make_client(self):
        from clients.anthropic import AnthropicClient

        with patch("clients.anthropic.anthropic.AsyncAnthropic") as mock_cls:
            client = AnthropicClient(api_key="fake", model="claude-3-haiku")
        return client, mock_cls.return_value

    async def test_request_translation(self):
        from clients.anthropic import to_anthropic_messages, to_anthropic_tool_specs

        specs = to_anthropic_tool_specs(_TOOLS)
        self.assertEqual(specs[0]["input_schema"]["required"], ["query"])

        messages = to_anthropic_messages(_TRANSCRIPT)
        self.assertEqual(messages[0]["role"], "user")
        assistant = messages[1]
        tool_use = [b for b in assistant["content"] if b["type"] == "tool_use"]
        self.assertEqual(tool_use[0]["id"], "c1")
        self.assertEqual(tool_use[0]["input"], {"query": "metas"})
        # tool_result lands inside a user message.
        last = messages[-1]
        self.assertEqual(last["role"], "user")
        self.assertEqual(last["content"][0]["type"], "tool_result")
        self.assertEqual(last["content"][0]["tool_use_id"], "c1")

    async def test_consecutive_tool_results_merge(self):
        from clients.anthropic import to_anthropic_messages

        transcript = _TRANSCRIPT + [
            {"role": "tool", "tool_call_id": "c2", "name": "list_goals", "content": '{"goals": []}'},
        ]
        messages = to_anthropic_messages(transcript)
        last = messages[-1]
        self.assertEqual(last["role"], "user")
        self.assertEqual(len(last["content"]), 2)
        self.assertEqual(last["content"][1]["tool_use_id"], "c2")

    async def test_chat_with_tools_parses_blocks(self):
        client, inst = self._make_client()
        resp = MagicMock()
        resp.content = [
            SimpleNamespace(type="text", text="checking"),
            SimpleNamespace(type="tool_use", id="tu_1", name="search_notes", input={"query": "x"}),
        ]
        inst.messages.create = AsyncMock(return_value=resp)

        turn = await client.chat_with_tools(_TRANSCRIPT[:1], _TOOLS)
        self.assertEqual(turn.text, "checking")
        self.assertEqual(turn.tool_calls[0].name, "search_notes")
        self.assertEqual(turn.tool_calls[0].arguments, {"query": "x"})

        kwargs = inst.messages.create.call_args.kwargs
        self.assertEqual(kwargs["tools"][0]["name"], "search_notes")
        self.assertIn("input_schema", kwargs["tools"][0])
        self.assertEqual(client.tool_capability, "native")


# ── Gemini ─────────────────────────────────────────────────────────────


class TestGeminiToolAdapter(unittest.IsolatedAsyncioTestCase):
    def _make_client(self):
        from clients.gemini import GeminiClient

        with patch("clients.gemini.genai.Client"):
            return GeminiClient(api_key="fake", model="gemini-2.0-flash")

    async def test_request_translation(self):
        from clients.gemini import to_gemini_contents, to_gemini_tools

        tools = to_gemini_tools(_TOOLS)
        self.assertEqual(tools[0].function_declarations[0].name, "search_notes")

        contents = to_gemini_contents(_TRANSCRIPT)
        self.assertEqual(contents[0].role, "user")
        model_turn = contents[1]
        self.assertEqual(model_turn.role, "model")
        fc_parts = [p for p in model_turn.parts if p.function_call is not None]
        self.assertEqual(fc_parts[0].function_call.name, "search_notes")
        last = contents[-1]
        self.assertEqual(last.role, "user")
        self.assertTrue(any(p.function_response is not None for p in last.parts))

    async def test_chat_with_tools_parses_function_calls(self):
        client = self._make_client()
        resp = MagicMock()
        resp.function_calls = [SimpleNamespace(name="search_notes", args={"query": "x"})]
        resp.text = "let me look"
        client._client.aio.models.generate_content = AsyncMock(return_value=resp)

        turn = await client.chat_with_tools(_TRANSCRIPT[:1], _TOOLS)
        self.assertEqual(turn.text, "let me look")
        self.assertEqual(turn.tool_calls[0].name, "search_notes")
        self.assertEqual(turn.tool_calls[0].arguments, {"query": "x"})

        kwargs = client._client.aio.models.generate_content.call_args.kwargs
        self.assertTrue(kwargs["config"].tools)
        self.assertEqual(client.tool_capability, "native")

    async def test_function_call_only_response_no_text(self):
        """response.text raises ValueError when only function calls came back."""
        client = self._make_client()
        resp = MagicMock()
        resp.function_calls = [SimpleNamespace(name="list_goals", args={})]
        type(resp).text = property(lambda self: (_ for _ in ()).throw(ValueError("no text")))
        client._client.aio.models.generate_content = AsyncMock(return_value=resp)

        turn = await client.chat_with_tools(_TRANSCRIPT[:1], _TOOLS)
        self.assertEqual(turn.text, "")
        self.assertEqual(len(turn.tool_calls), 1)


# ── Cohere / Ollama: JSON-mode fallback ────────────────────────────────


class TestJsonModeProviders(unittest.IsolatedAsyncioTestCase):
    async def test_cohere_uses_json_mode(self):
        from clients.cohere import CohereClient

        with patch("clients.cohere.cohere.AsyncClient"):
            client = CohereClient(api_key="fake", model="command-r")
        self.assertEqual(client.tool_capability, "json_mode")
        client._client.chat = AsyncMock(return_value=MagicMock(text='{"response": "cohere answer"}'))
        turn = await client.chat_with_tools([{"role": "user", "content": "hi"}], _TOOLS)
        self.assertEqual(turn.text, "cohere answer")
        self.assertEqual(turn.tool_calls, [])
        # The tool contract reached the preamble.
        self.assertIn("tool_calls", client._client.chat.call_args.kwargs["preamble"])

    async def test_ollama_uses_json_mode(self):
        from clients.ollama import OllamaClient

        client = OllamaClient(base_url="http://localhost:11434/", model="llama3")
        self.assertEqual(client.tool_capability, "json_mode")

        class _Resp:
            status = 200

            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                return False

            async def json(self):
                return {"response": '{"tool_calls": [{"name": "list_goals", "arguments": {}}]}'}

            async def text(self):
                return ""

        session = MagicMock()
        session.closed = False
        session.post = MagicMock(return_value=_Resp())
        client._session = session

        turn = await client.chat_with_tools([{"role": "user", "content": "hi"}], _TOOLS)
        self.assertEqual(turn.tool_calls[0].name, "list_goals")
        payload = session.post.call_args.kwargs["json"]
        self.assertIn("system", payload)  # contract went in the system field
        self.assertIn("tool_calls", payload["system"])
