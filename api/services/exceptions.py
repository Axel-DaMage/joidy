# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Transport-agnostic domain exceptions for the API service layer (#2049).

Services raise subclasses of ``DomainError`` instead of ``fastapi.HTTPException``
so domain logic stays reusable outside the HTTP transport (background workers,
CLI, unit tests). The FastAPI application in ``api/main.py`` registers an
exception handler that translates ``DomainError`` subclasses to HTTP responses
without modifying individual routers.
"""

from __future__ import annotations

from typing import ClassVar


class DomainError(Exception):
    """Base class for all transport-agnostic service-layer domain errors."""

    default_detail: ClassVar[str] = "Domain error"

    def __init__(
        self,
        detail: str | None = None,
        *,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.detail: str = self.default_detail if detail is None else detail
        self.headers: dict[str, str] | None = headers
        super().__init__(self.detail)


# ─── Reusable semantic base classes ──────────────────────────────────────────


class ResourceNotFoundError(DomainError):
    """Target entity does not exist."""

    default_detail: ClassVar[str] = "Resource not found"


class ValidationError(DomainError):
    """Domain invariant or input rule violation."""

    default_detail: ClassVar[str] = "Validation error"


class ConflictError(DomainError):
    """Current entity state conflicts with the requested operation."""

    default_detail: ClassVar[str] = "Conflict"


class UnprocessableDomainError(DomainError):
    """Semantically invalid domain operation on a well-formed request."""

    default_detail: ClassVar[str] = "Unprocessable entity"


class AuthenticationError(DomainError):
    """Caller is not authenticated or credentials/grant are invalid."""

    default_detail: ClassVar[str] = "Not authenticated"


class ForbiddenError(DomainError):
    """Caller is authenticated but not permitted to perform the operation."""

    default_detail: ClassVar[str] = "Forbidden"


# ─── Goal domain exceptions (reference implementation, #2049) ────────────────


class GoalError(DomainError):
    """Base class for goal-domain errors."""


class GoalNotFound(GoalError, ResourceNotFoundError):
    """Referenced goal does not exist."""

    default_detail: ClassVar[str] = "Goal not found"


class InvalidGoalParent(GoalError, ValidationError):
    """Goal parent assignment violates hierarchy invariants."""

    default_detail: ClassVar[str] = "Invalid goal parent"


class GoalSelfParentError(InvalidGoalParent):
    """Goal cannot be assigned as its own parent."""

    default_detail: ClassVar[str] = "Un goal no puede ser su propio padre"


class GoalParentCycleError(InvalidGoalParent):
    """Parent assignment would introduce a cycle in the goal hierarchy."""

    default_detail: ClassVar[str] = "Ciclo detectado en jerarquía de goals"


class GoalParentNotFoundError(InvalidGoalParent):
    """Assigned parent goal does not exist."""

    default_detail: ClassVar[str] = "Parent goal no existe"


# ─── Ritual domain exceptions (#2225) ────────────────────────────────────────


class RitualError(DomainError):
    """Base class for ritual-domain errors."""


class RitualSessionNotFound(RitualError, ResourceNotFoundError):
    """No ritual session exists for the requested day."""

    default_detail: ClassVar[str] = "No ritual session for that day"


class RitualPlanError(RitualError, UnprocessableDomainError):
    """Startup plan references goals/tasks that cannot be planned."""


class RitualPlanGoalNotFound(RitualPlanError):
    """A goal referenced by the Startup plan does not exist."""


class RitualPlanGoalNotPlannable(RitualPlanError):
    """A goal referenced by the Startup plan is in a terminal state."""


class RitualPlanTaskNotFound(RitualPlanError):
    """A light task referenced by the Startup plan does not exist."""


class RitualPlanPrimaryRequired(RitualPlanError):
    """A ``committed`` Startup plan was submitted without a primary goal (#2510)."""

    default_detail: ClassVar[str] = "A committed Startup plan requires a primary goal"


class RitualPlanModeInvalid(RitualPlanError):
    """An unknown ``plan_mode`` value was submitted (#2510)."""

    default_detail: ClassVar[str] = "Invalid plan_mode"


class RitualStartupNotCompleted(RitualError, UnprocessableDomainError):
    """Plan commit attempted before the ritual day's Startup completed (#2510)."""

    default_detail: ClassVar[str] = "Commit a plan only after the Startup completed in open mode"


class RitualFutureDayCloseError(RitualError, UnprocessableDomainError):
    """Attempted to close a ritual day that has not started yet."""

    default_detail: ClassVar[str] = "Cannot close a future ritual day"
