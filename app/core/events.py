"""Bus d'événements de domaine en mémoire.

Les modules réagissent aux faits des autres (« commande créée », « paiement
réussi »…) sans s'importer mutuellement. Chaque abonné reçoit sa propre session
et ses erreurs sont isolées : une notification qui échoue ne fait jamais échouer
la commande qui l'a déclenchée.

Pour extraire un module en microservice, il suffira de remplacer `publish` par
un envoi vers un broker (RabbitMQ, Kafka, Redis Streams) — idéalement via une
table outbox — sans toucher aux émetteurs ni aux abonnés.
"""

from collections import defaultdict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.core.metrics import DOMAIN_EVENTS, EVENT_HANDLER_FAILURES

logger = get_logger(__name__)


@dataclass(frozen=True)
class DomainEvent:
    name: str
    payload: dict[str, Any]
    occurred_at: datetime = field(default_factory=lambda: datetime.now(UTC))


Handler = Callable[[DomainEvent, AsyncSession], Awaitable[None]]


class EventBus:
    def __init__(self) -> None:
        self._handlers: dict[str, list[Handler]] = defaultdict(list)
        self._session_factory: Callable[[], AsyncSession] | None = None

    def configure(self, session_factory: Callable[[], AsyncSession]) -> None:
        self._session_factory = session_factory

    def subscribe(self, event_name: str) -> Callable[[Handler], Handler]:
        def decorator(handler: Handler) -> Handler:
            if handler not in self._handlers[event_name]:
                self._handlers[event_name].append(handler)
            return handler

        return decorator

    async def publish(self, name: str, /, **payload: Any) -> None:
        """À appeler *après* le commit de la transaction émettrice."""
        event = DomainEvent(name=name, payload=payload)
        logger.info("event.published", event_name=name)
        DOMAIN_EVENTS.labels(name).inc()
        if self._session_factory is None:
            return
        for handler in self._handlers.get(name, []):
            try:
                async with self._session_factory() as session:
                    await handler(event, session)
                    await session.commit()
            except Exception:
                EVENT_HANDLER_FAILURES.labels(name).inc()
                logger.exception("event.handler_failed", event_name=name, handler=handler.__qualname__)


bus = EventBus()
