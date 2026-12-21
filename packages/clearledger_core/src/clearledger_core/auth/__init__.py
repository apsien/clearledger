"""OIDC/JWT authentication, ClaimsMapper, Demo IdP, and Segregation of Duties."""

from clearledger_core.auth.claims import ClaimsMapper
from clearledger_core.auth.demo_idp import DemoIdP, DemoPersona
from clearledger_core.auth.jwt_verifier import JwtVerifier
from clearledger_core.auth.models import (
    VALID_ROLES,
    AuthenticatedUser,
    AuthenticationError,
    AuthSettings,
    PermissionDeniedError,
    Role,
)
from clearledger_core.auth.policies import (
    assert_can_approve_exception,
    assert_can_mutate,
    assert_can_promote_rollout,
    require_roles,
)

__all__ = [
    "VALID_ROLES",
    "AuthSettings",
    "AuthenticatedUser",
    "AuthenticationError",
    "ClaimsMapper",
    "DemoIdP",
    "DemoPersona",
    "JwtVerifier",
    "PermissionDeniedError",
    "Role",
    "assert_can_approve_exception",
    "assert_can_mutate",
    "assert_can_promote_rollout",
    "require_roles",
]
