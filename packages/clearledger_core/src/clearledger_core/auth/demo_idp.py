"""Embedded non-production OIDC/RS256 Demo Identity Provider."""

from __future__ import annotations

import hmac
import json
import time
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm

from clearledger_core.auth.models import (
    AuthenticationError,
    AuthSettings,
    Role,
)


@dataclass(frozen=True)
class DemoPersona:
    """Seeded non-production persona for local, CI, demo, and staging evaluation."""

    sub: str
    username: str
    email: str
    display_name: str
    role: Role
    description: str


SEEDED_DEMO_PERSONAS: tuple[DemoPersona, ...] = (
    DemoPersona(
        sub="demo-user-alex-clerk",
        username="alex.clerk",
        email="alex.clerk@clearledger.demo",
        display_name="Alex Rivera",
        role="ap_clerk",
        description="AP Clerk: triage exceptions and approve minor items within clerk cap.",
    ),
    DemoPersona(
        sub="demo-user-priya-controller",
        username="priya.controller",
        email="priya.controller@clearledger.demo",
        display_name="Priya Patel",
        role="controller",
        description="Controller: full approval authority, journal posting, and rollout promotion.",
    ),
    DemoPersona(
        sub="demo-user-david-auditor",
        username="david.auditor",
        email="david.auditor@clearledger.demo",
        display_name="David Kim",
        role="auditor",
        description="Auditor: strictly read-only access to exceptions, JEs, and SOX audit bundles.",
    ),
    DemoPersona(
        sub="demo-user-maya-admin",
        username="maya.admin",
        email="maya.admin@clearledger.demo",
        display_name="Maya Chen",
        role="admin",
        description="Administrator: system configuration, rollout settings, and chaos triggers.",
    ),
)


class DemoIdP:
    """Lightweight OIDC-compliant RS256 token issuer for non-production environments."""

    def __init__(self, settings: AuthSettings) -> None:
        settings.validate_runtime_safety()
        self._settings = settings
        self._private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self._public_key = self._private_key.public_key()
        self._kid = f"demo-{uuid4().hex[:12]}"
        self._personas: dict[str, DemoPersona] = {p.username: p for p in SEEDED_DEMO_PERSONAS}

    @property
    def issuer(self) -> str:
        return self._settings.oidc_issuer_url.rstrip("/")

    def openid_configuration(self) -> dict[str, Any]:
        """Return standard OIDC discovery document."""
        return {
            "issuer": self.issuer,
            "jwks_uri": f"{self.issuer}/.well-known/jwks.json",
            "token_endpoint": f"{self.issuer}/token",
            "id_token_signing_alg_values_supported": ["RS256"],
            "response_types_supported": ["token"],
            "subject_types_supported": ["public"],
        }

    def jwks_document(self) -> dict[str, Any]:
        """Return RFC 7517 JWKS containing the active RS256 public key."""
        jwk_dict: dict[str, Any] = json.loads(RSAAlgorithm.to_jwk(self._public_key))
        jwk_dict["kid"] = self._kid
        jwk_dict["use"] = "sig"
        jwk_dict["alg"] = "RS256"
        return {"keys": [jwk_dict]}

    def list_public_personas(self) -> list[dict[str, Any]]:
        """List seeded personas for the non-prod UI switcher without exposing secrets."""
        result: list[dict[str, Any]] = []
        for persona in SEEDED_DEMO_PERSONAS:
            uses_shared = (
                True if persona.role != "admin" else self._settings.demo_admin_use_shared_password
            )
            result.append(
                {
                    "username": persona.username,
                    "display_name": persona.display_name,
                    "email": persona.email,
                    "role": persona.role,
                    "description": persona.description,
                    "uses_shared_demo_password": uses_shared,
                }
            )
        return result

    def _expected_password(self, persona: DemoPersona) -> str | None:
        if persona.role == "admin" and not self._settings.demo_admin_use_shared_password:
            return self._settings.demo_admin_password
        return self._settings.demo_shared_password

    def authenticate_and_issue_token(self, username: str, password: str) -> tuple[str, DemoPersona]:
        """Verify demo credentials in constant time and mint a signed RS256 JWT."""
        persona = self._personas.get(username.strip())
        if persona is None:
            raise AuthenticationError("Invalid demo username or password.")

        expected = self._expected_password(persona)
        if not expected or not hmac.compare_digest(password, expected):
            raise AuthenticationError("Invalid demo username or password.")

        now = int(time.time())
        payload: dict[str, Any] = {
            "iss": self.issuer,
            "aud": self._settings.oidc_audience,
            "sub": persona.sub,
            "preferred_username": persona.username,
            "email": persona.email,
            "name": persona.display_name,
            "roles": [persona.role],
            "iat": now,
            "exp": now + self._settings.demo_token_ttl_seconds,
        }
        token = jwt.encode(
            payload,
            self._private_key,
            algorithm="RS256",
            headers={"kid": self._kid},
        )
        return token, persona
