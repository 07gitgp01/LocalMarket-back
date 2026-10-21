"""Réconciliation périodique des paiements en attente.

Filet de sécurité si un webhook d'opérateur se perd : les paiements restés
`awaiting_confirmation` sont réinterrogés, puis expirés après le délai
`PAYMENT_PENDING_TIMEOUT_MINUTES`. Activé par PAYMENT_RECONCILE_INTERVAL_SECONDS
(boucle dans le processus API) ou lancé par cron : `python -m scripts.reconcile_payments`.
"""

import asyncio
import contextlib

from app.core.config import settings
from app.core.database import SessionLocal
from app.core.logging import get_logger
from app.modules.payments.service import PaymentService

logger = get_logger(__name__)


async def reconcile_once() -> dict[str, int]:
    async with SessionLocal() as session:
        stats = await PaymentService(session).reconcile_pending()
    if any(stats.values()):
        logger.info("payment.reconciled", **stats)
    return stats


async def _loop(interval: int) -> None:
    while True:
        await asyncio.sleep(interval)
        try:
            await reconcile_once()
        except Exception:
            logger.exception("payment.reconcile_loop_failed")


@contextlib.asynccontextmanager
async def reconciler_lifespan():
    interval = settings.PAYMENT_RECONCILE_INTERVAL_SECONDS
    task = asyncio.create_task(_loop(interval)) if interval > 0 else None
    try:
        yield
    finally:
        if task:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
