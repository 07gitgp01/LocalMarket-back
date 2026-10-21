"""Réconcilie une fois les paiements en attente (à planifier en cron, ex. toutes les 2 minutes)."""

import asyncio

from app.modules.payments.reconciler import reconcile_once
from app.modules.registry import import_models, register_event_handlers


async def main() -> None:
    from app.core.database import SessionLocal
    from app.core.events import bus

    import_models()
    register_event_handlers()
    bus.configure(SessionLocal)
    print(await reconcile_once())


if __name__ == "__main__":
    asyncio.run(main())
