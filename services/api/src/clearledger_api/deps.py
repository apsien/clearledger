"""FastAPI authentication and RBAC dependencies for ClearLedger API."""

from __future__ import annotations

from collections.abc import Callable, Generator
from typing import Annotated

from fastapi import Depends, Header, HTTPException, Request, status
from sqlalchemy.orm import Session

from clearledger_core.auth import (
    AuthenticatedUser,
    AuthenticationError,
    JwtVerifier,
    PermissionDeniedError,
    Role,
    require_roles,
)
from clearledger_core.db import create_session_factory, create_sync_engine


def get_db_session(request: Request) -> Generator[Session, None, None]:
    """Yield a SQLAlchemy session from the lazily initialized API engine."""
    session_factory = request.app.state.session_factory
    if session_factory is None:
        engine = create_sync_engine(request.app.state.database_url)
        session_factory = create_session_factory(engine)
        request.app.state.db_engine = engine
        request.app.state.session_factory = session_factory
    with session_factory() as session:
        yield session


def get_current_user(
    request: Request,
    authorization: Annotated[str | None, Header()] = None,
) -> AuthenticatedUser:
    """Validate Bearer RS256 JWT and return the authenticated ClearLedger user."""
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or malformed Authorization Bearer header.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    token = authorization[7:].strip()
    verifier: JwtVerifier = request.app.state.jwt_verifier
    try:
        return verifier.verify_token(token)
    except AuthenticationError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc
    except PermissionDeniedError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc


def require_roles_dep(
    allowed_roles: set[Role] | frozenset[Role],
) -> Callable[[AuthenticatedUser], AuthenticatedUser]:
    """Return a FastAPI dependency enforcing that the caller holds an allowed role."""

    def _checker(
        user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    ) -> AuthenticatedUser:
        try:
            require_roles(user, allowed_roles)
        except PermissionDeniedError as exc:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=str(exc),
            ) from exc
        return user

    return _checker
