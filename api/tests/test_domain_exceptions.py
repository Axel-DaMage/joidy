# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Domain exception translation and HTTP contract tests (#2049).

Verifies that:
1. ``services/goal_service.py`` raises transport-agnostic ``DomainError``
   subclasses rather than ``fastapi.HTTPException``.
2. ``api/main.py`` translates every ``DomainError`` to the exact HTTP status
   code, JSON body (``{"detail": ...}``), and response headers previously
   produced by ``HTTPException``.
3. Generic semantic base classes map deterministically via MRO lookup for
   incremental migration of remaining service modules.
"""

import inspect

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from main import (
    DOMAIN_EXCEPTION_STATUS_MAP,
    domain_error_exception_handler,
    resolve_domain_error_status,
)
from models.goal import Goal
from services import goal_service
from services.exceptions import (
    AuthenticationError,
    ConflictError,
    DomainError,
    ForbiddenError,
    GoalError,
    GoalNotFound,
    GoalParentCycleError,
    GoalParentNotFoundError,
    GoalSelfParentError,
    InvalidGoalParent,
    ResourceNotFoundError,
    UnprocessableDomainError,
    ValidationError,
)


def _goal(db, **kwargs) -> Goal:
    goal = Goal(title=kwargs.pop("title", "goal"), **kwargs)
    db.add(goal)
    db.flush()
    return goal


# ─── Service-layer decoupling ────────────────────────────────────────────────


def test_goal_service_has_no_fastapi_or_http_exception_coupling():
    source = inspect.getsource(goal_service)
    assert "HTTPException" not in source
    assert "from fastapi" not in source
    assert "import fastapi" not in source


def test_record_goal_review_decision_raises_goal_not_found(db_session):
    with pytest.raises(GoalNotFound) as exc:
        goal_service.record_goal_review_decision(db_session, goal_id=999999)
    assert isinstance(exc.value, GoalError)
    assert isinstance(exc.value, ResourceNotFoundError)
    assert isinstance(exc.value, DomainError)
    assert exc.value.detail == "Goal not found"
    assert str(exc.value) == "Goal not found"


# ─── Exception-to-status mapping ─────────────────────────────────────────────


@pytest.mark.parametrize(
    ("exc", "expected_status"),
    [
        (GoalNotFound(), 404),
        (GoalSelfParentError(), 400),
        (GoalParentCycleError(), 400),
        (GoalParentNotFoundError(), 400),
        (InvalidGoalParent(), 400),
        (ResourceNotFoundError(), 404),
        (ValidationError(), 400),
        (ConflictError(), 409),
        (UnprocessableDomainError(), 422),
        (AuthenticationError(), 401),
        (ForbiddenError(), 403),
    ],
)
def test_resolve_domain_error_status_mapping(exc: DomainError, expected_status: int):
    assert resolve_domain_error_status(exc) == expected_status
    assert type(exc) in DOMAIN_EXCEPTION_STATUS_MAP


def test_resolve_domain_error_status_mro_and_unmapped_fallback():
    class CustomModuleNotFound(ResourceNotFoundError):
        default_detail = "Widget missing"

    class UnmappedDomainError(DomainError):
        default_detail = "Unexpected domain state"

    assert resolve_domain_error_status(CustomModuleNotFound()) == 404
    assert resolve_domain_error_status(UnmappedDomainError()) == 500


def test_domain_error_handler_forwards_custom_headers():
    mini = FastAPI()
    mini.add_exception_handler(DomainError, domain_error_exception_handler)

    @mini.get("/auth-fail")
    def auth_fail() -> None:
        raise AuthenticationError(
            "Invalid token",
            headers={"WWW-Authenticate": "Bearer"},
        )

    resp = TestClient(mini).get("/auth-fail")
    assert resp.status_code == 401
    assert resp.json() == {"detail": "Invalid token"}
    assert resp.headers["content-type"] == "application/json"
    assert resp.headers["www-authenticate"] == "Bearer"


# ─── HTTP contract parity for every migrated goal_service error path ─────────


def test_contract_create_goal_missing_parent(client):
    resp = client.post("/goals/", json={"title": "Orphan", "parent_id": 999999})
    assert resp.status_code == 400
    assert resp.json() == {"detail": "Parent goal no existe"}
    assert resp.headers["content-type"] == "application/json"
    assert "x-request-id" in resp.headers
    assert resp.headers["x-content-type-options"] == "nosniff"


def test_contract_save_goal_content_self_parent(client, db_session):
    goal = _goal(db_session, title="Self")
    resp = client.post(
        f"/goals/{goal.id}/content",
        json={"title": "Self", "content": "body", "parent_id": goal.id},
    )
    assert resp.status_code == 400
    assert resp.json() == {"detail": "Un goal no puede ser su propio padre"}
    assert resp.headers["content-type"] == "application/json"
    assert "x-request-id" in resp.headers
    assert resp.headers["x-content-type-options"] == "nosniff"


def test_contract_save_goal_content_parent_cycle(client, db_session):
    a = _goal(db_session, title="A")
    b = _goal(db_session, title="B", parent_id=a.id)
    db_session.commit()

    resp = client.post(
        f"/goals/{a.id}/content",
        json={"title": "A", "content": "body", "parent_id": b.id},
    )
    assert resp.status_code == 400
    assert resp.json() == {"detail": "Ciclo detectado en jerarquía de goals"}
    assert resp.headers["content-type"] == "application/json"
    assert "x-request-id" in resp.headers
    assert resp.headers["x-content-type-options"] == "nosniff"


def test_contract_save_goal_content_missing_parent(client, db_session):
    goal = _goal(db_session, title="Child")
    resp = client.post(
        f"/goals/{goal.id}/content",
        json={"title": "Child", "content": "body", "parent_id": 999999},
    )
    assert resp.status_code == 400
    assert resp.json() == {"detail": "Parent goal no existe"}
    assert resp.headers["content-type"] == "application/json"
    assert "x-request-id" in resp.headers
    assert resp.headers["x-content-type-options"] == "nosniff"


def test_contract_review_decision_not_found_matches_http_exception(client):
    domain_resp = client.post("/goals/review/decision", json={"goal_id": 999999})
    http_exc_resp = client.get("/goals/999999")

    assert domain_resp.status_code == 404 == http_exc_resp.status_code
    assert domain_resp.json() == {"detail": "Goal not found"} == http_exc_resp.json()
    assert domain_resp.headers["content-type"] == http_exc_resp.headers["content-type"] == "application/json"
    # Same header set produced by the middleware stack as FastAPI's HTTPException handler.
    assert set(domain_resp.headers.keys()) == set(http_exc_resp.headers.keys())
