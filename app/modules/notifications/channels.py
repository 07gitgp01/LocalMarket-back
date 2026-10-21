"""Canaux sortants (e-mail, SMS). Implémentations de dev : journalisation seule.

En production, remplacer par un fournisseur (SMTP/Brevo, Orange SMS API…) en
implémentant le même protocole ; idéalement exécuté par un worker de file.
"""

from typing import Protocol

from app.core.config import settings
from app.core.logging import get_logger

logger = get_logger("notifications.channels")


class Channel(Protocol):
    async def send(self, to: str, subject: str, body: str) -> None: ...


class LogEmailChannel:
    async def send(self, to: str, subject: str, body: str) -> None:
        # Hors production, le corps est journalisé (ex. lien de réinitialisation en dev).
        extra = {} if settings.is_production else {"body": body}
        logger.info("email.sent", to=to, subject=subject, **extra)


class LogSmsChannel:
    async def send(self, to: str, subject: str, body: str) -> None:
        logger.info("sms.sent", to=to, subject=subject)


email_channel: Channel = LogEmailChannel()
sms_channel: Channel = LogSmsChannel()
