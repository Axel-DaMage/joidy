"""Regression coverage for #2270: APP_ENV must fail fast on unknown values.

Before the fix ``app_env`` was an unconstrained ``str``, so ``APP_ENV=prod``
(or any typo/case drift like ``Production``) produced zero startup error while
every dev-only security posture — wildcard CORS, ``/docs``+``/openapi.json``,
the ``/debug`` route and the loopback auth bypass — is gated on
``== "production"``. A typo silently downgraded the API to the full
development posture. The field is now a ``Literal`` so unknown values fail
settings validation at startup.
"""

import pytest
from config import Settings
from pydantic import ValidationError


@pytest.mark.parametrize("value", ["development", "production", "test", "desktop"])
def test_app_env_accepts_allowed_values(value):
    """The documented environments must keep working — "desktop" is the
    bundled Tauri runtime env (#2315)."""
    assert Settings(app_env=value).app_env == value


@pytest.mark.parametrize(
    "value",
    ["prod", "Production", "DEVELOPMENT", "staging", "develop", ""],
)
def test_app_env_rejects_unknown_values(value):
    """Anything outside the Literal must fail validation, not fall open."""
    with pytest.raises(ValidationError):
        Settings(app_env=value)


def test_app_env_env_var_unknown_value_fails(monkeypatch):
    """The real startup path — APP_ENV from the environment — fails fast with
    an error naming the offending field."""
    monkeypatch.setenv("APP_ENV", "prod")
    with pytest.raises(ValidationError, match="app_env"):
        Settings()


@pytest.mark.parametrize("value", ["development", "production", "test", "desktop"])
def test_app_env_env_var_allowed_values(monkeypatch, value):
    monkeypatch.setenv("APP_ENV", value)
    assert Settings().app_env == value
