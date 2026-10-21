import io

import pytest
from PIL import Image

from app.modules.media.storage import LocalStorage, set_storage
from tests.conftest import login


@pytest.fixture(autouse=True)
def _tmp_storage(tmp_path):
    storage = LocalStorage(str(tmp_path), "/media")
    set_storage(storage)
    yield storage


def make_image(fmt="JPEG", size=(3000, 2000), exif=True) -> bytes:
    image = Image.new("RGB", size, (21, 128, 61))
    buffer = io.BytesIO()
    kwargs = {}
    if exif and fmt == "JPEG":
        data = Image.Exif()
        data[0x0112] = 6  # orientation : rotation 90°
        data[0x8825] = {2: (12.0, 22.0, 0.0)}  # GPS
        kwargs["exif"] = data
    image.save(buffer, fmt, **kwargs)
    return buffer.getvalue()


async def test_upload_resizes_converts_and_strips_exif(client, world, _tmp_storage):
    seller = await login(client, "vendeur@lm.bf")
    r = await client.post(
        "/media/images",
        headers=seller,
        data={"purpose": "product"},
        files={"file": ("photo.jpg", make_image(), "image/jpeg")},
    )
    assert r.status_code == 201, r.text
    media = r.json()
    # Orientation EXIF appliquée (paysage → portrait) puis réduite à 1600 px max
    assert (media["width"], media["height"]) == (1067, 1600)
    assert media["url"].startswith("/media/product/") and media["url"].endswith(".webp")
    saved = _tmp_storage.root / media["url"].removeprefix("/media/")
    with Image.open(saved) as img:
        assert img.format == "WEBP"
        assert not img.getexif()  # plus de métadonnées (GPS…)
    with Image.open(_tmp_storage.root / media["thumbUrl"].removeprefix("/media/")) as thumb:
        assert thumb.size == (400, 400)

    other = await login(client, "vendeur2@lm.bf")
    assert (await client.delete(f"/media/{media['id']}", headers=other)).status_code == 403
    assert (await client.delete(f"/media/{media['id']}", headers=seller)).status_code == 204
    assert not saved.exists()


async def test_upload_rejects_bad_files(client, world):
    seller = await login(client, "vendeur@lm.bf")
    fake = await client.post(
        "/media/images", headers=seller, files={"file": ("virus.jpg", b"<?php echo 'x'; ?>", "image/jpeg")}
    )
    assert fake.status_code == 422 and fake.json()["code"] == "invalid_image"
    gif = io.BytesIO()
    Image.new("RGB", (10, 10)).save(gif, "GIF")
    assert (
        await client.post("/media/images", headers=seller, files={"file": ("a.gif", gif.getvalue(), "image/gif")})
    ).json()["code"] == "invalid_image"
    assert (
        await client.post("/media/images", files={"file": ("a.png", make_image("PNG", (10, 10)), "image/png")})
    ).status_code == 401


async def test_upload_size_limit(client, world, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "MEDIA_MAX_UPLOAD_MB", 0)
    seller = await login(client, "vendeur@lm.bf")
    r = await client.post(
        "/media/images", headers=seller, files={"file": ("a.png", make_image("PNG", (50, 50)), "image/png")}
    )
    assert r.status_code == 422 and r.json()["code"] == "file_too_large"


def test_local_storage_refuses_path_traversal(tmp_path):
    with pytest.raises(ValueError):
        LocalStorage(str(tmp_path), "/media")._path("../../etc/passwd")
