"""Identité de l'appelant, décodée du JWT *sans* dépendre du module users.

Chaque module peut ainsi protéger ses routes sans importer le module users :
le jeton porte l'id, le rôle et l'e-mail. Le compte (suspendu, supprimé…) est
revérifié par le module users au moment du refresh.
"""

from dataclasses import dataclass
from enum import StrEnum

from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.core.exceptions import ForbiddenError, UnauthorizedError
from app.core.security import decode_token


class Role(StrEnum):
    ADMIN = "admin"
    VENDOR = "vendor"
    CUSTOMER = "customer"


@dataclass(frozen=True, slots=True)
class Principal:
    id: int
    role: Role
    email: str

    @property
    def is_admin(self) -> bool:
        return self.role == Role.ADMIN


_bearer = HTTPBearer(auto_error=False)


def get_optional_principal(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
) -> Principal | None:
    if credentials is None:
        return None
    payload = decode_token(credentials.credentials, "access")
    return Principal(id=int(payload["sub"]), role=Role(payload["role"]), email=payload.get("email", ""))


def get_principal(principal: Principal | None = Depends(get_optional_principal)) -> Principal:
    if principal is None:
        raise UnauthorizedError("Authentification requise")
    return principal


def require_roles(*roles: Role):
    def _checker(principal: Principal = Depends(get_principal)) -> Principal:
        if principal.role not in roles:
            raise ForbiddenError("Accès refusé")
        return principal

    return _checker


require_admin = require_roles(Role.ADMIN)
require_vendor = require_roles(Role.VENDOR, Role.ADMIN)
