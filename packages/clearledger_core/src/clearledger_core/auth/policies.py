"""Deterministic RBAC and Segregation of Duties (SoD) authorization policies."""

from __future__ import annotations

from decimal import Decimal

from clearledger_core.auth.models import (
    AuthenticatedUser,
    PermissionDeniedError,
    Role,
)


def require_roles(user: AuthenticatedUser, allowed_roles: set[Role] | frozenset[Role]) -> None:
    """Raise PermissionDeniedError if the user does not hold any allowed role."""
    if not user.has_any_role(allowed_roles):
        allowed_str = ", ".join(sorted(allowed_roles))
        raise PermissionDeniedError(f"Role requirement not met: requires one of [{allowed_str}].")


def assert_can_mutate(user: AuthenticatedUser) -> None:
    """Enforce strictly read-only permissions for auditors."""
    if user.is_read_only:
        raise PermissionDeniedError("Auditor role is strictly read-only and cannot mutate data.")


def assert_can_approve_exception(
    user: AuthenticatedUser,
    *,
    created_by: str,
    variance_amount: Decimal,
    clerk_approval_cap: Decimal,
    is_aje: bool = False,
    has_fraud_flag: bool = False,
) -> None:
    """Enforce RBAC and Segregation of Duties for exception and journal-entry approvals."""
    assert_can_mutate(user)
    require_roles(user, {"ap_clerk", "controller"})

    # Hard Segregation of Duties: creator cannot approve their own item
    creator_norm = created_by.strip().lower()
    if creator_norm in {user.username.lower(), user.sub.lower(), user.email.lower()}:
        raise PermissionDeniedError(
            "Segregation of duties violation: creator cannot approve their own entry."
        )

    abs_variance = abs(variance_amount)
    if has_fraud_flag and not user.has_role("controller"):
        raise PermissionDeniedError(
            "Fraud or adversarial control holds require Controller approval."
        )
    if is_aje and not user.has_role("controller"):
        raise PermissionDeniedError("Adjusting Journal Entry posting requires Controller approval.")
    if abs_variance > clerk_approval_cap and not user.has_role("controller"):
        raise PermissionDeniedError(
            f"Variance ({abs_variance}) exceeds AP Clerk approval cap ({clerk_approval_cap}); "
            "Controller approval required."
        )


def assert_can_promote_rollout(user: AuthenticatedUser) -> None:
    """Only Controllers or Administrators may change rollout or promotion modes."""
    assert_can_mutate(user)
    require_roles(user, {"controller", "admin"})
