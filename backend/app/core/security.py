"""Microsoft Entra ID (Azure AD) bearer-token validation."""

from dataclasses import dataclass, field
from functools import lru_cache

import jwt
from jwt import PyJWKClient
from starlette.concurrency import run_in_threadpool

from app.core.config import get_settings

ROLE_ADMIN = "BACopilot.Admin"
ROLE_ANALYST = "BACopilot.Analyst"
ROLE_VIEWER = "BACopilot.Viewer"


@dataclass(frozen=True)
class Principal:
    oid: str
    email: str
    name: str
    roles: frozenset[str] = field(default_factory=frozenset)

    @property
    def is_admin(self) -> bool:
        return ROLE_ADMIN in self.roles

    @property
    def can_write(self) -> bool:
        return bool(self.roles & {ROLE_ADMIN, ROLE_ANALYST})


DEV_PRINCIPAL = Principal(
    oid="00000000-0000-0000-0000-000000000001",
    email="dev.analyst@localhost",
    name="Local Developer",
    roles=frozenset({ROLE_ANALYST, ROLE_ADMIN}),
)


class TokenValidationError(Exception):
    pass


class EntraTokenValidator:
    def __init__(self, tenant_id: str, audience: str) -> None:
        self._audience = audience
        self._issuer = f"https://login.microsoftonline.com/{tenant_id}/v2.0"
        self._jwks = PyJWKClient(
            f"https://login.microsoftonline.com/{tenant_id}/discovery/v2.0/keys",
            cache_keys=True,
            lifespan=3600,
        )

    def _validate_sync(self, token: str) -> Principal:
        try:
            signing_key = self._jwks.get_signing_key_from_jwt(token).key
            claims = jwt.decode(
                token,
                signing_key,
                algorithms=["RS256"],
                audience=self._audience,
                issuer=self._issuer,
                options={"require": ["exp", "iat", "aud", "iss", "oid"]},
                leeway=60,
            )
        except jwt.PyJWTError as exc:
            raise TokenValidationError(str(exc)) from exc
        return Principal(
            oid=claims["oid"],
            email=claims.get("preferred_username") or claims.get("email") or "",
            name=claims.get("name", ""),
            roles=frozenset(claims.get("roles", [])),
        )

    async def validate(self, token: str) -> Principal:
        # PyJWKClient does blocking HTTP on cache miss.
        return await run_in_threadpool(self._validate_sync, token)


@lru_cache
def get_validator() -> EntraTokenValidator:
    s = get_settings()
    return EntraTokenValidator(s.entra_tenant_id, s.entra_api_audience)
