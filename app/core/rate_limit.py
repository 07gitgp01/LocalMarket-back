"""Limitation de débit (fenêtre fixe) adossée au cache : Redis en production.

Protège les routes sensibles (connexion, inscription, mot de passe, paiements)
contre la force brute et l'abus. Exemple :

    @router.post("/login", dependencies=[Depends(rate_limit("login", 10, 60))])
"""

from fastapi import Request

from app.core.cache import cache
from app.core.config import settings
from app.core.exceptions import AppError
from app.core.logging import get_logger

logger = get_logger(__name__)


class RateLimitedError(AppError):
    status_code = 429
    code = "rate_limited"

    def __init__(self, retry_after: int) -> None:
        super().__init__("Trop de tentatives. Réessayez dans quelques instants.", details={"retryAfter": retry_after})
        self.retry_after = retry_after


def client_ip(request: Request) -> str:
    # uvicorn --proxy-headers renseigne request.client à partir de X-Forwarded-For (nginx).
    return request.client.host if request.client else "unknown"


def rate_limit(scope: str, limit: int, window_seconds: int):
    """Dépendance FastAPI : au plus `limit` requêtes par IP et par `window_seconds`."""

    async def _dependency(request: Request) -> None:
        if not settings.RATE_LIMIT_ENABLED:
            return
        key = f"{cache.prefix}:rl:{scope}:{client_ip(request)}"
        try:
            count = await cache.backend.hit(key, window_seconds)
        except Exception:  # le cache indisponible ne doit pas bloquer le service
            logger.warning("rate_limit.backend_failed", scope=scope, exc_info=True)
            return
        if count > limit:
            logger.warning("rate_limit.exceeded", scope=scope, ip=client_ip(request), count=count)
            raise RateLimitedError(window_seconds)

    return _dependency
