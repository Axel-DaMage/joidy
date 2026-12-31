"""Tests for ``services.locale_service`` (#2571).

Covers BCP-47 normalization (parity with the frontend ``resolveLocale()``
truncation rule in ``lib/i18n.ts``), resolution of the synced
``appearance.locale`` pref out of the ``user_settings:ui-preferences``
blob, and the ``tr`` catalog lookup used by per-surface string tables.
"""

import json

from models.config import SystemConfig
from repositories import ConfigRepository
from services.locale_service import (
    _UI_PREFERENCES_STORAGE_KEY,
    DEFAULT_LOCALE,
    get_user_locale,
    normalize_locale,
    tr,
)
from sqlalchemy.orm import Session


def _clear_pref(db_session: Session) -> None:
    """Drop the ui-preferences row so resolution exercises the default.

    The savepoint fixture isolates tests, but the local SQLite fallback can
    leak commits across tests (see test_telegram_service.py's note), so an
    explicit delete keeps the "no pref" cases deterministic.
    """
    db_session.query(SystemConfig).filter(SystemConfig.key == _UI_PREFERENCES_STORAGE_KEY).delete()
    db_session.flush()


def _set_locale_pref(db_session: Session, locale: str) -> None:
    ConfigRepository(db_session).set(
        _UI_PREFERENCES_STORAGE_KEY,
        json.dumps({"appearance": {"locale": locale}}),
    )


class TestNormalizeLocale:
    def test_full_tag_truncates_to_base_subtag(self):
        assert normalize_locale("es-CL") == "es"
        assert normalize_locale("en-US") == "en"
        assert normalize_locale("en-GB-oed") == "en"

    def test_exact_supported_tag(self):
        assert normalize_locale("es") == "es"
        assert normalize_locale("en") == "en"

    def test_case_insensitive(self):
        assert normalize_locale("EN-us") == "en"
        assert normalize_locale("ES") == "es"

    def test_unsupported_falls_back_to_default(self):
        assert normalize_locale("fr-FR") == DEFAULT_LOCALE
        assert normalize_locale("pt") == DEFAULT_LOCALE

    def test_empty_and_none_fall_back_to_default(self):
        assert normalize_locale("") == DEFAULT_LOCALE
        assert normalize_locale("   ") == DEFAULT_LOCALE
        assert normalize_locale(None) == DEFAULT_LOCALE


class TestGetUserLocale:
    def test_no_pref_defaults_to_es(self, db_session: Session):
        _clear_pref(db_session)
        assert get_user_locale(db_session) == "es"

    def test_stored_english_pref(self, db_session: Session):
        _set_locale_pref(db_session, "en")
        assert get_user_locale(db_session) == "en"

    def test_stored_full_tag_normalizes(self, db_session: Session):
        _set_locale_pref(db_session, "en-US")
        assert get_user_locale(db_session) == "en"

    def test_unsupported_stored_tag_falls_back(self, db_session: Session):
        _set_locale_pref(db_session, "fr-FR")
        assert get_user_locale(db_session) == DEFAULT_LOCALE

    def test_missing_appearance_key_defaults(self, db_session: Session):
        ConfigRepository(db_session).set(_UI_PREFERENCES_STORAGE_KEY, json.dumps({"other": {}}))
        assert get_user_locale(db_session) == DEFAULT_LOCALE

    def test_corrupt_blob_defaults(self, db_session: Session):
        ConfigRepository(db_session).set(_UI_PREFERENCES_STORAGE_KEY, "{not json")
        assert get_user_locale(db_session) == DEFAULT_LOCALE

    def test_non_dict_blob_defaults(self, db_session: Session):
        ConfigRepository(db_session).set(_UI_PREFERENCES_STORAGE_KEY, json.dumps("en"))
        assert get_user_locale(db_session) == DEFAULT_LOCALE


class TestTr:
    _MESSAGES = {"es": "hola", "en": "hello"}

    def test_picks_requested_locale(self):
        assert tr("en", self._MESSAGES) == "hello"
        assert tr("es", self._MESSAGES) == "hola"

    def test_full_tag_resolves(self):
        assert tr("en-GB", self._MESSAGES) == "hello"

    def test_unsupported_falls_back_to_default(self):
        assert tr("de", self._MESSAGES) == "hola"
        assert tr(None, self._MESSAGES) == "hola"
