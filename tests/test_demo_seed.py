"""Données de démo : aucune ressource externe, images générées et servies par LocalMarket."""

import io
import json
import re

from PIL import Image

from app.modules.media.service import THUMB_SIZE
from scripts.demo_images import SIZES, DemoImages, render
from scripts.seed import DATA_FILE


def test_demo_data_has_no_external_url():
    raw = DATA_FILE.read_text(encoding="utf-8")
    assert not re.findall(r"https?://", raw)
    json.loads(raw)


def test_render_is_deterministic_webp_at_expected_size():
    for kind, size in SIZES.items():
        data = render(kind, "Beurre de karité", "Cosmétiques")
        image = Image.open(io.BytesIO(data))
        assert image.format == "WEBP" and image.size == size
        assert render(kind, "Beurre de karité", "Cosmétiques") == data
    assert render("product", "Mil", "Céréales", variant=1) != render("product", "Mil", "Céréales", variant=2)


class _MemoryStorage:
    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}

    async def save(self, key: str, data: bytes, content_type: str) -> str:
        assert content_type == "image/webp"
        self.files[key] = data
        return f"/media/{key}"

    async def delete(self, key: str) -> None:
        self.files.pop(key, None)


async def test_demo_images_are_stored_once_under_media():
    storage = _MemoryStorage()
    images = DemoImages(storage)
    url = await images.url("avatar", "user-1", "Awa Ouédraogo")
    assert url == "/media/demo/avatar/user-1.webp"
    assert await images.url("avatar", "user-1", "Awa Ouédraogo") == url
    assert images.count == 1
    assert sorted(storage.files) == ["demo/avatar/user-1.webp", "demo/avatar/user-1_thumb.webp"]
    thumb = Image.open(io.BytesIO(storage.files["demo/avatar/user-1_thumb.webp"]))
    assert thumb.format == "WEBP" and thumb.size == (THUMB_SIZE, THUMB_SIZE)


async def test_restore_demo_images_recreates_missing_files_once(tmp_path, monkeypatch):
    """Disque éphémère (Render gratuit) : la base garde les URL, les fichiers sont recréés."""
    from app.core.config import settings
    from app.modules.media.storage import LocalStorage
    from scripts import seed as seed_module

    data = {
        "users": [{"id": 1, "firstName": "Awa", "lastName": "Ouédraogo", "email": "awa@example.bf"}],
        "categories": [{"name": "Céréales", "slug": "cereales"}],
        "vendors": [{"id": 2, "shopName": "Ferme Kaboré", "category": "Céréales"}],
        "products": [{"slug": "mil", "name": "Mil", "category": "Céréales"}],
    }
    monkeypatch.setattr(settings, "MEDIA_STORAGE", "local")
    monkeypatch.setattr(settings, "MEDIA_ROOT", str(tmp_path))
    monkeypatch.setattr(seed_module, "DemoImages", lambda: DemoImages(LocalStorage(str(tmp_path), "/media")))

    await seed_module._restore_demo_images(data)
    files = sorted(p.relative_to(tmp_path).as_posix() for p in tmp_path.rglob("*.webp"))
    assert "demo/category/cereales.webp" in files
    assert "demo/product/mil-2_thumb.webp" in files
    assert len(files) == 2 * 6  # avatar, catégorie, logo, bannière, 2 produits (+ miniatures)

    (tmp_path / "demo/product/mil-1.webp").unlink()
    await seed_module._restore_demo_images(data)  # le marqueur existe : rien à refaire
    assert not (tmp_path / "demo/product/mil-1.webp").exists()
