"""Single RS256 OIDC/JWT token verifier shared across production SSO and Demo IdP."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import jwt
from jwt import PyJWK, PyJWKClient, PyJWKSet, PyJWTError

from clearledger_core.auth.claims import ClaimsMapper
from clearledger_core.auth.models import (
    AuthenticatedUser,
    AuthenticationError,
    AuthSettings,
)


class JwtVerifier:
    """Validates RS256 Bearer JWTs against JWKS and maps claims to AuthenticatedUser."""

    def __init__(
        self,
        settings: AuthSettings,
        *,
        jwks_provider: Callable[[], dict[str, Any]] | None = None,
    ) -> None:
        settings.validate_runtime_safety()
        self._settings = settings
        self._issuer = settings.oidc_issuer_url.rstrip("/")
        self._audience = settings.oidc_audience
        self._jwks_provider = jwks_provider
        self._jwk_client = (
            None
            if jwks_provider is not None
            else PyJWKClient(settings.oidc_jwks_url, cache_keys=True)
        )
        self._claims_mapper = ClaimsMapper(
            role_claim=settings.oidc_role_claim,
            role_map=settings.parsed_role_map(),
        )

    def _resolve_signing_key(self, token: str) -> Any:
        if self._jwks_provider is not None:
            header = jwt.get_unverified_header(token)
            kid = header.get("kid")
            jwk_set = PyJWKSet.from_dict(self._jwks_provider())
            if kid is not None:
                for key in jwk_set.keys:
                    if key.key_id == kid:
                        return key.key
                raise AuthenticationError(f"Signing key '{kid}' not found in JWKS.")
            if len(jwk_set.keys) == 1:
                first_key: PyJWK = jwk_set.keys[0]
                return first_key.key
            raise AuthenticationError("Token header is missing 'kid'.")

        assert self._jwk_client is not None
        return self._jwk_client.get_signing_key_from_jwt(token).key

    def verify_token(self, token: str) -> AuthenticatedUser:
        """Verify RS256 signature, issuer, audience, and expiry, then return AuthenticatedUser."""
        raw = token.strip()
        if not raw:
            raise AuthenticationError("Missing Bearer token.")

        try:
            signing_key = self._resolve_signing_key(raw)
            claims: dict[str, Any] = jwt.decode(
                raw,
                signing_key,
                algorithms=["RS256"],
                audience=self._audience,
                issuer=self._issuer,
                options={"require": ["exp", "iat", "sub", "iss", "aud"]},
            )
        except AuthenticationError:
            raise
        except PyJWTError as exc:
            raise AuthenticationError(f"Invalid or expired token: {exc}") from exc

        return self._claims_mapper.map_claims(claims)
