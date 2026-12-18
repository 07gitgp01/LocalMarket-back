"""Traitement des images téléversées.

Chaque image est décodée (rejet des fichiers non-images ou piégés), débarrassée
de ses métadonnées EXIF (GPS du producteur…), orientée, redimensionnée puis
réencodée en WebP : poids divisé par 5 à 10, crucial sur réseau mobile.
Une miniature carrée est générée pour les listes.
"""

import io
import secrets
from datetime import UTC, datetime

from PIL import Image, ImageOps, UnidentifiedImageError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Principal
from app.core.config import settings
from app.core.exceptions import BusinessRuleError, ForbiddenError, NotFoundError
from app.modules.media.models import MediaFile
from app.modules.media.storage import get_storage

ALLOWED_FORMATS = {"JPEG", "PNG", "WEBP"}
PURPOSES = {"product", "logo", "banner", "avatar"}
THUMB_SIZE = 400
WEBP_QUALITY = 82
# Bombe de décompression : refuse les images gigantesques avant décodage complet.
Image.MAX_IMAGE_PIXELS = 40_000_000


def _encode(image: Image.Image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, "WEBP", quality=WEBP_QUALITY, method=6)
    return buffer.getvalue()


def process_image(raw: bytes, max_dimension: int) -> tuple[bytes, bytes, int, int]:
    """Renvoie (image principale WebP, miniature WebP, largeur, hauteur)."""
    try:
        with Image.open(io.BytesIO(raw)) as probe:
            fmt = probe.format
            probe.verify()
        image = Image.open(io.BytesIO(raw))
        image.load()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise BusinessRuleError("Fichier image invalide ou corrompu", code="invalid_image") from exc
    if fmt not in ALLOWED_FORMATS:
        raise BusinessRuleError("Formats acceptés : JPEG, PNG, WebP", code="invalid_image")

    image = ImageOps.exif_transpose(image)  # applique l'orientation puis l'EXIF est perdu au réencodage
    image = image.convert("RGBA" if image.mode in ("RGBA", "LA", "P") else "RGB")
    image.thumbnail((max_dimension, max_dimension), Image.Resampling.LANCZOS)
    main = _encode(image)
    thumb = ImageOps.fit(image, (THUMB_SIZE, THUMB_SIZE), Image.Resampling.LANCZOS)
    return main, _encode(thumb), image.width, image.height


class MediaService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def upload_image(self, raw: bytes, purpose: str, principal: Principal) -> MediaFile:
        if purpose not in PURPOSES:
            raise BusinessRuleError("Usage d'image inconnu")
        if len(raw) > settings.MEDIA_MAX_UPLOAD_MB * 1024 * 1024:
            raise BusinessRuleError(f"Image trop lourde (max {settings.MEDIA_MAX_UPLOAD_MB} Mo)", code="file_too_large")
        main, thumb, width, height = process_image(raw, settings.MEDIA_MAX_DIMENSION)

        stem = f"{purpose}/{datetime.now(UTC):%Y/%m}/{secrets.token_hex(10)}"
        storage = get_storage()
        url = await storage.save(f"{stem}.webp", main, "image/webp")
        thumb_url = await storage.save(f"{stem}_thumb.webp", thumb, "image/webp")
        media = MediaFile(
            owner_id=principal.id,
            purpose=purpose,
            key=f"{stem}.webp",
            url=url,
            thumb_key=f"{stem}_thumb.webp",
            thumb_url=thumb_url,
            width=width,
            height=height,
            size=len(main),
        )
        self.session.add(media)
        await self.session.commit()
        return media

    async def delete(self, media_id: int, principal: Principal) -> None:
        media = await self.session.get(MediaFile, media_id)
        if media is None:
            raise NotFoundError("Image introuvable")
        if media.owner_id != principal.id and not principal.is_admin:
            raise ForbiddenError("Vous ne pouvez supprimer que vos images")
        storage = get_storage()
        await storage.delete(media.key)
        await storage.delete(media.thumb_key)
        await self.session.delete(media)
        await self.session.commit()
