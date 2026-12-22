"""Tests for OIDC/JWT verification, ClaimsMapper, Demo IdP, RBAC, and Segregation of Duties."""

from __future__ import annotations

import json
import time
from typing import Any

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from jwt.algorithms import RSAAlgorithm

from clearledger_api.main import create_api_app
from clearledger_core.auth import (
    AuthSettings,
    ClaimsMapper,
    JwtVerifier,
    PermissionDeniedError,
    assert_can_promote_rollout,
)


def _issue_external_rs256_token(
    *,
    issuer: str,
    audience: str,
    claims_extra: dict[str, Any],
    exp_offset: int = 3600,
) -> tuple[str, dict[str, Any]]:
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public_jwk: dict[str, Any] = json.loads(RSAAlgorithm.to_jwk(private_key.public_key()))
    public_jwk["kid"] = "ext-key-1"
    public_jwk["use"] = "sig"
    public_jwk["alg"] = "RS256"

    now = int(time.time())
    payload: dict[str, Any] = {
        "iss": issuer,
        "aud": audience,
        "sub": "okta-user-991",
        "preferred_username": "sara.sso",
        "email": "sara.sso@enterprise.example",
        "name": "Sara Enterprise",
        "iat": now,
        "exp": now + exp_offset,
        **claims_extra,
    }
    token = jwt.encode(payload, private_key, algorithm="RS256", headers={"kid": "ext-key-1"})
    return token, {"keys": [public_jwk]}


def test_demo_idp_is_hard_blocked_in_production() -> None:
    prod_bad = AuthSettings(clearledger_env="production", auth_mode="demo_idp")
    with pytest.raises(RuntimeError, match="forbidden when CLEARLEDGER_ENV=production"):
        create_api_app(auth_settings=prod_bad)

    # Enterprise OIDC mode boots cleanly in production and does NOT expose /auth/demo/*
    prod_oidc = AuthSettings(
        clearledger_env="production",
        auth_mode="oidc",
        oidc_issuer_url="https://sso.enterprise.example",
        oidc_jwks_url="https://sso.enterprise.example/.well-known/jwks.json",
    )
    app = create_api_app(auth_settings=prod_oidc, jwks_provider=lambda: {"keys": []})
    client = TestClient(app)
    assert client.get("/auth/demo/.well-known/openid-configuration").status_code == 404
    assert (
        client.post("/auth/demo/token", json={"username": "x", "password": "y"}).status_code == 404
    )


def test_demo_idp_discovery_jwks_and_rs256_roundtrip() -> None:
    app = create_api_app(auth_settings=AuthSettings(clearledger_env="local", auth_mode="demo_idp"))
    client = TestClient(app)

    disco = client.get("/auth/demo/.well-known/openid-configuration")
    assert disco.status_code == 200
    assert disco.json()["id_token_signing_alg_values_supported"] == ["RS256"]

    jwks = client.get("/auth/demo/.well-known/jwks.json")
    assert jwks.status_code == 200
    assert len(jwks.json()["keys"]) == 1
    assert jwks.json()["keys"][0]["alg"] == "RS256"

    # Login as priya.controller with shared demo password
    tok_resp = client.post(
        "/auth/demo/token",
        json={"username": "priya.controller", "password": "try-clearledger"},
    )
    assert tok_resp.status_code == 200
    access_token = tok_resp.json()["access_token"]

    me = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {access_token}"})
    assert me.status_code == 200
    body = me.json()
    assert body["username"] == "priya.controller"
    assert body["roles"] == ["controller"]
    assert body["is_read_only"] is False

    # Missing or tampered token returns 401
    assert client.get("/api/v1/auth/me").status_code == 401
    assert (
        client.get(
            "/api/v1/auth/me",
            headers={"Authorization": f"Bearer {access_token[:-4]}XXXX"},
        ).status_code
        == 401
    )


def test_demo_admin_shared_password_toggle_on_and_off() -> None:
    # Default ON (demo/local): maya.admin accepts shared password and appears shared in personas
    app_shared = create_api_app(
        auth_settings=AuthSettings(
            clearledger_env="demo",
            auth_mode="demo_idp",
            demo_shared_password="try-clearledger",
            demo_admin_use_shared_password=True,
        )
    )
    client_shared = TestClient(app_shared)
    personas_shared = {
        p["username"]: p for p in client_shared.get("/auth/demo/personas").json()["personas"]
    }
    assert personas_shared["maya.admin"]["uses_shared_demo_password"] is True
    assert (
        client_shared.post(
            "/auth/demo/token",
            json={"username": "maya.admin", "password": "try-clearledger"},
        ).status_code
        == 200
    )

    # Flipped OFF (staging / locked demo): maya.admin rejects shared password, requires secret
    app_locked = create_api_app(
        auth_settings=AuthSettings(
            clearledger_env="staging",
            auth_mode="demo_idp",
            demo_shared_password="try-clearledger",
            demo_admin_use_shared_password=False,
            demo_admin_password="secret-admin-password-999",
        )
    )
    client_locked = TestClient(app_locked)
    personas_locked = {
        p["username"]: p for p in client_locked.get("/auth/demo/personas").json()["personas"]
    }
    assert personas_locked["maya.admin"]["uses_shared_demo_password"] is False
    assert (
        client_locked.post(
            "/auth/demo/token",
            json={"username": "maya.admin", "password": "try-clearledger"},
        ).status_code
        == 401
    )
    assert (
        client_locked.post(
            "/auth/demo/token",
            json={"username": "maya.admin", "password": "secret-admin-password-999"},
        ).status_code
        == 200
    )


def test_enterprise_sso_claims_mapping_and_invalid_tokens() -> None:
    issuer = "https://idp.enterprise.example/oauth2/default"
    audience = "clearledger-api"

    # 1. Okta/Entra custom group map + Keycloak /roles/ path mapping
    token, jwks = _issue_external_rs256_token(
        issuer=issuer,
        audience=audience,
        claims_extra={"groups": ["Finance-Controllers", "/roles/auditor"]},
    )
    settings = AuthSettings(
        clearledger_env="production",
        auth_mode="oidc",
        oidc_issuer_url=issuer,
        oidc_jwks_url=f"{issuer}/v1/keys",
        oidc_audience=audience,
        oidc_role_claim="groups",
        oidc_role_map_json=json.dumps({"Finance-Controllers": "controller"}),
    )
    verifier = JwtVerifier(settings, jwks_provider=lambda: jwks)
    user = verifier.verify_token(token)
    assert user.username == "sara.sso"
    assert user.roles == frozenset({"controller", "auditor"})
    assert user.is_read_only is False
    assert_can_promote_rollout(user)

    # 2. Expired token fails with 401
    expired_token, expired_jwks = _issue_external_rs256_token(
        issuer=issuer,
        audience=audience,
        claims_extra={"groups": ["Finance-Controllers"]},
        exp_offset=-60,
    )
    expired_verifier = JwtVerifier(settings, jwks_provider=lambda: expired_jwks)
    app = create_api_app(auth_settings=settings, jwks_provider=lambda: expired_jwks)
    client = TestClient(app)
    assert (
        client.get(
            "/api/v1/auth/me",
            headers={"Authorization": f"Bearer {expired_token}"},
        ).status_code
        == 401
    )
    assert expired_verifier is not None

    # 3. Valid signature but unmapped role fails with 403
    mapper = ClaimsMapper(role_claim="groups", role_map={})
    with pytest.raises(PermissionDeniedError):
        mapper.map_claims({"sub": "u-1", "groups": ["Engineering-ReadOnly"]})


def test_rbac_and_segregation_of_duties_matrix() -> None:
    app = create_api_app(auth_settings=AuthSettings(clearledger_env="local", auth_mode="demo_idp"))
    client = TestClient(app)

    def _token_for(username: str) -> str:
        res = client.post(
            "/auth/demo/token",
            json={"username": username, "password": "try-clearledger"},
        )
        assert res.status_code == 200
        return str(res.json()["access_token"])

    clerk_tok = _token_for("alex.clerk")
    ctrl_tok = _token_for("priya.controller")
    auditor_tok = _token_for("david.auditor")

    # AP Clerk CAN approve another user's minor non-AJE item <= $5,000
    r_ok = client.post(
        "/api/v1/auth/check-approval",
        headers={"Authorization": f"Bearer {clerk_tok}"},
        json={
            "created_by": "system-worker",
            "variance_amount": "350.00",
            "clerk_approval_cap": "5000.00",
            "is_aje": False,
            "has_fraud_flag": False,
        },
    )
    assert r_ok.status_code == 200
    assert r_ok.json()["allowed"] is True

    # AP Clerk BLOCKED from self-approval (Segregation of Duties)
    r_self = client.post(
        "/api/v1/auth/check-approval",
        headers={"Authorization": f"Bearer {clerk_tok}"},
        json={
            "created_by": "alex.clerk",
            "variance_amount": "100.00",
            "clerk_approval_cap": "5000.00",
            "is_aje": False,
            "has_fraud_flag": False,
        },
    )
    assert r_self.status_code == 403
    assert "Segregation of duties" in r_self.json()["detail"]

    # AP Clerk BLOCKED above $5,000 cap
    r_cap = client.post(
        "/api/v1/auth/check-approval",
        headers={"Authorization": f"Bearer {clerk_tok}"},
        json={
            "created_by": "system-worker",
            "variance_amount": "5200.00",
            "clerk_approval_cap": "5000.00",
            "is_aje": False,
            "has_fraud_flag": False,
        },
    )
    assert r_cap.status_code == 403

    # AP Clerk BLOCKED from posting AJEs or overriding fraud holds
    for extra in (
        {"is_aje": True, "has_fraud_flag": False},
        {"is_aje": False, "has_fraud_flag": True},
    ):
        r_block = client.post(
            "/api/v1/auth/check-approval",
            headers={"Authorization": f"Bearer {clerk_tok}"},
            json={
                "created_by": "system-worker",
                "variance_amount": "200.00",
                "clerk_approval_cap": "5000.00",
                **extra,
            },
        )
        assert r_block.status_code == 403

    # Controller ALLOWED to approve AJE + fraud hold + > $5,000 when created by another user
    r_ctrl = client.post(
        "/api/v1/auth/check-approval",
        headers={"Authorization": f"Bearer {ctrl_tok}"},
        json={
            "created_by": "alex.clerk",
            "variance_amount": "14200.00",
            "clerk_approval_cap": "5000.00",
            "is_aje": True,
            "has_fraud_flag": True,
        },
    )
    assert r_ctrl.status_code == 200

    # Controller still BLOCKED from self-approval
    r_ctrl_self = client.post(
        "/api/v1/auth/check-approval",
        headers={"Authorization": f"Bearer {ctrl_tok}"},
        json={
            "created_by": "priya.controller",
            "variance_amount": "100.00",
            "clerk_approval_cap": "5000.00",
            "is_aje": True,
            "has_fraud_flag": False,
        },
    )
    assert r_ctrl_self.status_code == 403

    # Auditor strictly read-only (403 on approval check)
    r_aud = client.post(
        "/api/v1/auth/check-approval",
        headers={"Authorization": f"Bearer {auditor_tok}"},
        json={
            "created_by": "system-worker",
            "variance_amount": "10.00",
            "clerk_approval_cap": "5000.00",
            "is_aje": False,
            "has_fraud_flag": False,
        },
    )
    assert r_aud.status_code == 403
    assert "read-only" in r_aud.json()["detail"]


def test_api_cors_allows_web_origin() -> None:
    app = create_api_app(auth_settings=AuthSettings(clearledger_env="local", auth_mode="demo_idp"))
    client = TestClient(app)
    resp = client.options(
        "/auth/demo/token",
        headers={
            "Origin": "http://localhost:20300",
            "Access-Control-Request-Method": "POST",
        },
    )
    assert resp.status_code == 200
    assert resp.headers.get("access-control-allow-origin") == "http://localhost:20300"
