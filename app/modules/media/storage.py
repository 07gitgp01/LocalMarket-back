"""Stockage des fichiers : disque local (dev, petit déploiement) ou objet S3-compatible.

S3 couvre AWS S3, MinIO, Cloudflare R2, Backblaze B2, Scaleway… : changer de
fournisseur = changer S3_ENDPOINT_URL et les identifiants.
"""

import asyncio
from pathlib import Path
from typing import Protocol

from app.core.config import settings


class Storage(Protocol):
    async def save(self, key: str, data: bytes, content_type: str) -> str:
        """Enregistre et renvoie l'URL publique."""
        ...

    async def delete(self, key: str) -> None: ...


class LocalStorage:
    def __init__(self, root: str, base_url: str) -> None:
        self.root = Path(root).resolve()
        self.base_url = base_url.rstrip("/")

    def _path(self, key: str) -> Path:
        path = (self.root / key).resolve()
        if self.root not in path.parents:
            raise ValueError("Clé de stockage invalide")
        return path

    async def save(self, key: str, data: bytes, content_type: str) -> str:
        path = self._path(key)
        await asyncio.to_thread(path.parent.mkdir, parents=True, exist_ok=True)
        await asyncio.to_thread(path.write_bytes, data)
        return f"{self.base_url}/{key}"

    async def delete(self, key: str) -> None:
        path = self._path(key)
        await asyncio.to_thread(path.unlink, missing_ok=True)


class S3Storage:
    def __init__(self) -> None:
        import boto3

        self.bucket = settings.S3_BUCKET
        self.public_base = settings.S3_PUBLIC_BASE_URL.rstrip("/")
        self._client = boto3.client(
            "s3",
            region_name=settings.S3_REGION,
            endpoint_url=settings.S3_ENDPOINT_URL or None,
            aws_access_key_id=settings.S3_ACCESS_KEY_ID or None,
            aws_secret_access_key=settings.S3_SECRET_ACCESS_KEY or None,
        )

    async def save(self, key: str, data: bytes, content_type: str) -> str:
        await asyncio.to_thread(
            self._client.put_object,
            Bucket=self.bucket,
            Key=key,
            Body=data,
            ContentType=content_type,
            CacheControl="public, max-age=31536000, immutable",
        )
        base = self.public_base or f"https://{self.bucket}.s3.amazonaws.com"
        return f"{base}/{key}"

    async def delete(self, key: str) -> None:
        await asyncio.to_thread(self._client.delete_object, Bucket=self.bucket, Key=key)


_storage: Storage | None = None


def get_storage() -> Storage:
    global _storage
    if _storage is None:
        _storage = (
            S3Storage() if settings.MEDIA_STORAGE == "s3" else LocalStorage(settings.MEDIA_ROOT, settings.MEDIA_URL)
        )
    return _storage


def set_storage(storage: Storage) -> None:
    """Injection (tests)."""
    global _storage
    _storage = storage
