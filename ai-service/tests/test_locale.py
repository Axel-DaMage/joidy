"""Tests for the forwarded UI locale (#2571).

The api resolves the user's synced ``appearance.locale`` pref and forwards
it as ``locale`` on each request. These tests pin the prompt-side helpers
(BCP-47 → supported subtag, language directives, localized message catalog)
and the endpoints that consume the field.
"""

import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import main
import pytest
from circuit_breaker import CircuitState
from clients.prompts import (
    DEFAULT_LOCALE,
    chat_language_directive,
    language_name,
    message,
    normalize_locale,
)
from config import settings
from fastapi.testclient import TestClient
from plan_suggest import build_plan_prompt

PROVIDER_KEYS = (
    "gemini_api_key",
    "openai_api_key",
    "anthropic_api_key",
    "openrouter_api_key",
    "cohere_api_key",
)


@pytest.fixture
def ai_disabled(monkeypatch):
    """Force ``settings.is_ai_enabled`` False deterministically."""
    for key in PROVIDER_KEYS:
        monkeypatch.setattr(settings, key, "")
    monkeypatch.setattr(settings, "ollama_base_url", "")
    monkeypatch.setattr(settings, "internal_secret", "")
    monkeypatch.setattr(settings, "app_env", "development")
    return settings


@pytest.fixture
def ai_enabled(monkeypatch):
    """Enable AI with a mocked LLM client and limiter."""
    for key in PROVIDER_KEYS:
        monkeypatch.setattr(settings, key, "")
    monkeypatch.setattr(settings, "gemini_api_key", "test-key")
    monkeypatch.setattr(settings, "internal_secret", "")
    monkeypatch.setattr(settings, "app_env", "development")
    monkeypatch.setattr(settings, "llm_model", "gemini:gemini-2.0-flash")

    limiter = SimpleNamespace(acquire=AsyncMock())
    monkeypatch.setattr(main, "get_limiter", lambda *a, **k: limiter)
    monkeypatch.setattr(main, "get_local_limiter", lambda *a, **k: limiter)
    monkeypatch.setattr(main, "record_usage", MagicMock())

    llm = SimpleNamespace(
        provider_name="fake-llm",
        generate=AsyncMock(return_value="llm answer"),
        health_check=AsyncMock(return_value=True),
    )
    monkeypatch.setattr(main, "get_llm_client", lambda: llm)
    # RAG retrieval is best-effort inside /chat — pin it empty so no
    # embeddings client / DB access is needed at all.
    monkeypatch.setattr(main, "_retrieve_note_context", AsyncMock(return_value=[]))
    return SimpleNamespace(llm=llm)


def _client() -> TestClient:
    return TestClient(main.app)


class TestNormalizeLocale:
    def test_full_tag_truncates_to_base_subtag(self):
        assert normalize_locale("es-CL") == "es"
        assert normalize_locale("en-US") == "en"

    def test_case_and_whitespace_insensitive(self):
        assert normalize_locale(" EN-gb ") == "en"

    def test_unsupported_and_empty_fall_back(self):
        assert normalize_locale("fr") == DEFAULT_LOCALE
        assert normalize_locale("") == DEFAULT_LOCALE
        assert normalize_locale(None) == DEFAULT_LOCALE


class TestLanguageHelpers:
    def test_language_name_endonyms(self):
        assert language_name("es") == "español"
        assert language_name("en") == "English"
        assert language_name("en-US") == "English"
        assert language_name("klingon") == "español"

    def test_directive_without_locale_keeps_adaptive_rule(self):
        assert "same language" in chat_language_directive(None)

    def test_directive_with_locale_pins_language(self):
        assert chat_language_directive("en") == "Respond in English."
        assert chat_language_directive("es-CL") == "Respond in español."

    def test_message_picks_locale_with_es_fallback(self):
        assert "temporalmente" in message("provider_unavailable", "es")
        assert "temporarily" in message("provider_unavailable", "en")
        # Unsupported/None → es (historical hardcoded default).
        assert "temporalmente" in message("provider_unavailable", "fr")
        assert "temporalmente" in message("provider_unavailable", None)


class TestSystemPromptLocale:
    def test_english_directive_and_labels(self):
        prompt = main._build_chat_system_prompt(None, locale="en")
        assert "Respond in English." in prompt
        assert "No additional context available." in prompt

    def test_spanish_default_labels(self):
        prompt = main._build_chat_system_prompt(None, locale="es")
        assert "Respond in español." in prompt
        assert "Sin contexto adicional disponible." in prompt

    def test_no_locale_keeps_historical_spanish_context(self):
        prompt = main._build_chat_system_prompt(None)
        assert "same language" in prompt
        assert "Sin contexto adicional disponible." in prompt

    def test_english_context_block_labels(self):
        ctx = main.ChatContext(goals=[{"title": "run", "state": "ACTIVE"}], xp=100)
        text = main._personal_context_text(ctx, "en")
        assert "Active goals:" in text
        assert "Total XP: 100" in text


class TestSuggestionsLocale:
    def test_default_chips_spanish(self):
        chips = main._build_suggestions("hola", None)
        assert any("¿" in c for c in chips)

    def test_english_chips(self):
        chips = main._build_suggestions("hi", None, "en")
        assert "What should I learn this week?" in chips

    def test_english_context_chips(self):
        ctx = main.ChatContext(goals=[{"title": "g", "state": "ACTIVE"}])
        chips = main._build_suggestions("hi", ctx, "en")
        assert chips == ["How am I doing with my active goals?"]


class TestPlanPromptLocale:
    def test_locale_pins_rationale_language(self):
        prompt = build_plan_prompt([{"id": 1, "title": "t"}], [], "2026-01-05", "2026-01-11", "UTC", locale="en")
        assert "English" in prompt

    def test_no_locale_matches_task_language(self):
        prompt = build_plan_prompt([{"id": 1, "title": "t"}], [], "2026-01-05", "2026-01-11", "UTC")
        assert "task titles" in prompt


class TestLocaleEndpoints:
    def test_chat_disabled_reply_localized(self, ai_disabled):
        resp = _client().post(
            "/chat",
            json={"messages": [{"role": "user", "content": "hi"}], "locale": "en"},
        )
        assert resp.status_code == 200
        assert resp.json()["response"] == message("ai_not_configured", "en")

        resp = _client().post("/chat", json={"messages": [{"role": "user", "content": "hi"}]})
        assert resp.json()["response"] == message("ai_not_configured", "es")

    def test_chat_system_prompt_uses_locale(self, ai_enabled):
        resp = _client().post(
            "/chat",
            json={"messages": [{"role": "user", "content": "hi"}], "locale": "en"},
        )
        assert resp.status_code == 200
        system_prompt = ai_enabled.llm.generate.call_args.kwargs["system_prompt"]
        assert "Respond in English." in system_prompt
        # Suggestion chips follow the UI locale too.
        assert resp.json()["suggestions"] == main._build_suggestions("hi", None, "en")

    def test_chat_circuit_open_reply_localized(self, ai_enabled):
        main.llm_circuit_breaker.state = CircuitState.OPEN
        main.llm_circuit_breaker.last_failure_time = time.monotonic()
        resp = _client().post(
            "/chat",
            json={"messages": [{"role": "user", "content": "hi"}], "locale": "en"},
        )
        assert resp.json()["status"] == "circuit_open"
        assert "temporarily unavailable" in resp.json()["response"]

    def test_rag_circuit_open_answer_localized(self, ai_enabled):
        main.llm_circuit_breaker.state = CircuitState.OPEN
        main.llm_circuit_breaker.last_failure_time = time.monotonic()
        resp = _client().post("/rag", json={"question": "q?", "locale": "en"})
        assert resp.json()["status"] == "circuit_open"
        assert "temporarily unavailable" in resp.json()["answer"]

    def test_daily_recap_prompt_language(self, ai_enabled):
        resp = _client().post("/daily-recap", json={"date": "2026-01-05", "locale": "en"})
        assert resp.status_code == 200
        prompt = ai_enabled.llm.generate.call_args.kwargs["prompt"]
        assert "English" in prompt

    def test_agent_disabled_reply_localized(self, ai_disabled):
        resp = _client().post(
            "/agent",
            json={"messages": [{"role": "user", "content": "hi"}], "locale": "en"},
        )
        assert resp.status_code == 200
        assert resp.json()["response"] == message("ai_not_configured", "en")
