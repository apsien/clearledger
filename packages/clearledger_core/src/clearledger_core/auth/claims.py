"""ClaimsMapper adapter translating external IdP claims to ClearLedger domain roles."""

from __future__ import annotations

from typing import Any, cast

from clearledger_core.auth.models import (
    VALID_ROLES,
    AuthenticatedUser,
    AuthenticationError,
    PermissionDeniedError,
    Role,
)


class ClaimsMapper:
    """Maps OIDC JWT claims (Okta, Entra ID, Keycloak, or Demo IdP) to AuthenticatedUser."""

    def __init__(
        self,
        *,
        role_claim: str = "roles",
        role_map: dict[str, str] | None = None,
    ) -> None:
        self._role_claim = role_claim
        self._role_map = dict(role_map or {})

    def _extract_raw_groups(self, claims: dict[str, Any]) -> list[str]:
        raw = claims.get(self._role_claim)
        if raw is None:
            return []
        if isinstance(raw, str):
            return [part.strip() for part in raw.split() if part.strip()]
        if isinstance(raw, list):
            return [str(item).strip() for item in raw if str(item).strip()]
        return []

    def _map_single_role(self, raw_value: str) -> Role | None:
        # 1. Explicit external IdP group map (e.g., Okta / Entra ID group names)
        mapped = self._role_map.get(raw_value)
        if mapped in VALID_ROLES:
            return cast(Role, mapped)

        # 2. Keycloak hierarchical group paths (e.g., /roles/controller)
        normalized = raw_value.strip()
        if normalized.startswith("/roles/"):
            tail = normalized.removeprefix("/roles/").strip("/")
            if tail in VALID_ROLES:
                return cast(Role, tail)

        # 3. Direct flat role name
        lowered = normalized.lower()
        if lowered in VALID_ROLES:
            return cast(Role, lowered)

        return None

    def map_claims(self, claims: dict[str, Any]) -> AuthenticatedUser:
        """Convert validated JWT claims into an AuthenticatedUser or raise 401/403."""
        sub = str(claims.get("sub", "")).strip()
        if not sub:
            raise AuthenticationError("Token is missing required 'sub' claim.")

        username = str(
            claims.get("preferred_username") or claims.get("username") or claims.get("email") or sub
        ).strip()
        email = str(claims.get("email") or f"{username}@clearledger.local").strip()
        display_name = str(claims.get("name") or username).strip()

        resolved_roles: set[Role] = set()
        for raw_group in self._extract_raw_groups(claims):
            role = self._map_single_role(raw_group)
            if role is not None:
                resolved_roles.add(role)

        if not resolved_roles:
            raise PermissionDeniedError(
                f"No recognized ClearLedger roles found in '{self._role_claim}' claim."
            )

        return AuthenticatedUser(
            sub=sub,
            username=username,
            email=email,
            display_name=display_name,
            roles=frozenset(resolved_roles),
        )
