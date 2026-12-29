"""Credential-transport convention guard for the integrations routers (#1461).

OAuth access tokens must never travel in a query string — ``?token=`` URLs
leak credentials into access logs, proxies and browser history. Access tokens
also no longer travel in request headers for the Google family and Strava:
those routers resolve only the stored, auto-refreshed token server-side. The
``X-Google-Token`` / ``X-Strava-Token`` header overrides were removed;
``X-Spotify-Token`` survives for Spotify's manual-token feature (#1372).

These tests introspect the registered routes: they fail if any endpoint
re-introduces a ``token`` query parameter, if a removed token header override
comes back on a stored-token router, or if Spotify loses its
``X-Spotify-Token`` header.
"""

import inspect
from typing import Any

from fastapi.params import Header as HeaderParam
from fastapi.params import Query as QueryParam
from routers.integrations import contacts, github, gmail, google, spotify, strava

ALL_INTEGRATION_ROUTERS = (google.router, gmail.router, contacts.router, github.router, spotify.router, strava.router)

# Routers whose endpoints resolve only the stored, auto-refreshed token —
# no credential header override is allowed on any of their routes.
STORED_TOKEN_ROUTERS = (google.router, gmail.router, contacts.router, strava.router)

# Header overrides that used to exist and must never come back.
REMOVED_TOKEN_HEADERS = {"X-Google-Token", "X-Strava-Token"}

SPOTIFY_TOKEN_HEADER = "X-Spotify-Token"


def _route_params(route: Any) -> list[inspect.Parameter]:
    """Endpoint signature parameters for a registered route."""
    endpoint = getattr(route, "endpoint", None)
    if endpoint is None:
        return []
    return list(inspect.signature(endpoint).parameters.values())


def test_no_integration_endpoint_takes_token_query_param():
    """No endpoint may declare a ``token`` credential parameter that resolves
    from the query string — explicitly via ``Query(...)`` or implicitly via a
    bare scalar default. Header-bound params are the only allowed transport."""
    offenders: list[str] = []
    for router in ALL_INTEGRATION_ROUTERS:
        for route in router.routes:
            path = getattr(route, "path", "?")
            for param in _route_params(route):
                if param.name != "token":
                    continue
                default = param.default
                if isinstance(default, HeaderParam):
                    continue  # header transport — allowed
                if isinstance(default, QueryParam):
                    offenders.append(f"{path} ({param.name}=Query)")
                else:
                    offenders.append(f"{path} ({param.name} implicit query param)")
    assert offenders == []


def test_stored_token_routers_declare_no_token_header():
    """The ``X-Google-Token`` / ``X-Strava-Token`` overrides were removed —
    google/gmail/contacts/strava endpoints must not declare any token header
    param; credentials resolve server-side from the stored token only."""
    offenders: list[str] = []
    for router in STORED_TOKEN_ROUTERS:
        for route in router.routes:
            path = getattr(route, "path", "?")
            for param in _route_params(route):
                default = param.default
                if isinstance(default, HeaderParam) and default.alias and "token" in default.alias.lower():
                    offenders.append(f"{path} ({param.name}={default.alias})")
    assert offenders == [], (
        f"stored-token routers must not declare credential headers "
        f"(removed: {sorted(REMOVED_TOKEN_HEADERS)}): {sorted(offenders)}"
    )


def test_spotify_declares_x_spotify_token_header():
    """Spotify keeps the ``X-Spotify-Token`` override for the manual-token
    feature — endpoints must declare it under that exact shared name."""
    found: set[str] = set()
    aliases: set[str] = set()
    for route in spotify.router.routes:
        for param in _route_params(route):
            default = param.default
            if isinstance(default, HeaderParam) and default.alias and "token" in default.alias.lower():
                aliases.add(default.alias)
                if default.alias == SPOTIFY_TOKEN_HEADER:
                    found.add(getattr(route, "path", "?"))
    assert aliases == {SPOTIFY_TOKEN_HEADER}
    assert found, f"no spotify endpoint declares the {SPOTIFY_TOKEN_HEADER} header param"
