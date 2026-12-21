"""Auth domain types, errors, and runtime safety configuration."""

from __future__ import annotations

import json
from typing import Literal

from pydantic import BaseModel, ConfigDict
from pydantic_settings import BaseSettings, SettingsConfigDict

Role = Literal["ap_clerk", "controller", "auditor", "admin"]
VALID_ROLES: frozenset[str] = frozenset({"ap_clerk", "controller", "auditor", "admin"})


class AuthenticationError(Exception):
    """Raised when a caller fails identity verification (HTTP 401)."""


class PermissionDeniedError(Exception):
    """Raised when an authenticated caller violates RBAC or Segregation of Duties (HTTP 403)."""


class AuthenticatedUser(BaseModel):
    """Verified user identity extracted from a validated OIDC/JWT token."""

    model_config = ConfigDict(frozen=True)

    sub: str
    username: str
    email: str
    display_name: str
    roles: frozenset[Role]

    def has_role(self, role: Role) -> bool:
        """Return True if the user holds the given domain role."""
        return role in self.roles

    def has_any_role(self, roles: set[Role] | frozenset[Role]) -> bool:
        """Return True if the user holds at least one of the given domain roles."""
        return bool(self.roles.intersection(roles))

    @property
    def is_read_only(self) -> bool:
        """Return True if the user's only role is auditor."""
        return self.roles == frozenset({"auditor"})


class AuthSettings(BaseSettings):
    """OIDC/JWT verification and non-production Demo IdP settings."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    clearledger_env: str = "local"
    auth_mode: Literal["oidc", "demo_idp"] = "demo_idp"

    oidc_issuer_url: str = "http://localhost:20800/auth/demo"
    oidc_jwks_url: str = "http://localhost:20800/auth/demo/.well-known/jwks.json"
    oidc_audience: str = "clearledger-api"
    oidc_role_claim: str = "roles"
    oidc_role_map_json: str = ""

    demo_shared_password: str = "try-clearledger"
    demo_admin_use_shared_password: bool = True
    demo_admin_password: str | None = None
    demo_token_ttl_seconds: int = 3600

    def parsed_role_map(self) -> dict[str, str]:
        """Parse optional JSON mapping of external IdP group names to ClearLedger roles."""
        if not self.oidc_role_map_json.strip():
            return {}
        raw = json.loads(self.oidc_role_map_json)
        if not isinstance(raw, dict):
            msg = "OIDC_ROLE_MAP_JSON must decode to a JSON object."
            raise ValueError(msg)
        return {str(k): str(v) for k, v in raw.items()}

    def validate_runtime_safety(self) -> None:
        """Refuse to start if demo_idp is ever configured in production."""
        if self.clearledger_env.lower() == "production" and self.auth_mode == "demo_idp":
            msg = (
                "AUTH_MODE=demo_idp is forbidden when CLEARLEDGER_ENV=production. "
                "Configure AUTH_MODE=oidc with your enterprise identity provider."
            )
            raise RuntimeError(msg)
