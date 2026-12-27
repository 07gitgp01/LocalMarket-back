"""Images des données de démo, générées et servies par LocalMarket lui-même.

Plus aucune dépendance à des hébergeurs externes (Unsplash, pravatar) : chaque
visuel est dessiné ici (aplat dégradé aux couleurs de la catégorie + initiales
ou nom), encodé en WebP puis enregistré dans le stockage du module media
(disque local sous MEDIA_URL, ou S3). Le rendu est déterministe : relancer le
seed produit les mêmes fichiers, aux mêmes clés.
"""

import hashlib
import io
import textwrap

from PIL import Image, ImageDraw, ImageFont, ImageOps

from app.modules.media.service import THUMB_SIZE
from app.modules.media.storage import Storage, get_storage

# Couleurs « terre et marché » : karité, mil, indigo, bissap, néré, savane…
PALETTE = [
    ("#8d5524", "#d9a066"),
    ("#b5651d", "#f2c14e"),
    ("#2f4858", "#33658a"),
    ("#7b2d26", "#c0392b"),
    ("#556b2f", "#9acd32"),
    ("#6b4f2c", "#c8a165"),
    ("#1e5f74", "#4fb0c6"),
    ("#5d3a6e", "#a569bd"),
    ("#8b6914", "#e1b12c"),
    ("#2e6b4f", "#58b587"),
]

SIZES = {
    "product": (800, 800),
    "category": (600, 400),
    "logo": (300, 300),
    "banner": (1200, 300),
    "avatar": (200, 200),
}


def _hex(color: str) -> tuple[int, int, int]:
    return tuple(int(color[i : i + 2], 16) for i in (1, 3, 5))


def palette_for(tint: str) -> tuple[tuple[int, int, int], tuple[int, int, int]]:
    index = int(hashlib.sha256(tint.encode()).hexdigest(), 16) % len(PALETTE)
    dark, light = PALETTE[index]
    return _hex(dark), _hex(light)


def initials(label: str) -> str:
    words = [w for w in label.replace("&", " ").split() if w[:1].isalnum()]
    return "".join(w[0] for w in words[:2]).upper() or "LM"


def _webp(image: Image.Image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, "WEBP", quality=80)
    return buffer.getvalue()


def render(kind: str, label: str, tint: str, variant: int = 0) -> bytes:
    """Dessine le visuel et renvoie un WebP."""
    return _webp(draw_image(kind, label, tint, variant))


def thumbnail(image: Image.Image) -> bytes:
    """Miniature carrée, même recadrage que le module media (`<nom>_thumb.webp`)."""
    return _webp(ImageOps.fit(image, (THUMB_SIZE, THUMB_SIZE), Image.Resampling.LANCZOS))


def draw_image(kind: str, label: str, tint: str, variant: int = 0) -> Image.Image:
    width, height = SIZES[kind]
    dark, light = palette_for(tint)
    if variant % 2:
        dark, light = light, dark
    gradient = Image.linear_gradient("L").resize((width, height))
    if kind == "banner":
        gradient = gradient.rotate(90, expand=True).resize((width, height))
    image = Image.composite(Image.new("RGB", (width, height), dark), Image.new("RGB", (width, height), light), gradient)
    draw = ImageDraw.Draw(image)

    # Motif discret de cercles (rappel des paniers tressés), position dérivée du libellé
    digest = hashlib.md5(f"{label}{variant}".encode()).digest()  # noqa: S324 - pas un usage cryptographique
    for i in range(0, 12, 3):
        cx, cy, r = digest[i] * width // 255, digest[i + 1] * height // 255, 20 + digest[i + 2] % (height // 3)
        draw.ellipse((cx - r, cy - r, cx + r, cy + r), outline=(255, 255, 255), width=max(2, height // 150))

    if kind == "category":  # le front affiche déjà le nom de la catégorie sur l'image
        return image
    if kind in ("avatar", "logo"):
        text, font_size = initials(label), height // 2 - 10
    elif kind == "banner":
        text, font_size = label, height // 5
    else:
        text, font_size = "\n".join(textwrap.wrap(label, 16)[:3]), width // 11
    font = ImageFont.load_default(size=font_size)
    # Bandeau sombre translucide derrière le texte : lisible quel que soit le motif
    box = draw.multiline_textbbox((width / 2, height / 2), text, font=font, anchor="mm", align="center", spacing=8)
    pad = font_size // 2
    overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    ImageDraw.Draw(overlay).rounded_rectangle(
        (box[0] - pad, box[1] - pad, box[2] + pad, box[3] + pad), radius=pad, fill=(0, 0, 0, 90)
    )
    image = Image.alpha_composite(image.convert("RGBA"), overlay).convert("RGB")
    draw = ImageDraw.Draw(image)
    draw.multiline_text(
        (width / 2, height / 2), text, font=font, fill=(255, 255, 255), anchor="mm", align="center", spacing=8
    )

    return image


class DemoImages:
    """Génère à la demande et enregistre dans le stockage media (une fois par clé)."""

    def __init__(self, storage: Storage | None = None) -> None:
        self.storage = storage or get_storage()
        self._urls: dict[str, str] = {}
        self.count = 0

    async def url(self, kind: str, key: str, label: str, tint: str | None = None, variant: int = 0) -> str:
        storage_key = f"demo/{kind}/{key}.webp"
        if storage_key not in self._urls:
            image = draw_image(kind, label, tint or label, variant)
            self._urls[storage_key] = await self.storage.save(storage_key, _webp(image), "image/webp")
            # Le front demande `<nom>_thumb.webp`, comme pour une image téléversée
            await self.storage.save(f"demo/{kind}/{key}_thumb.webp", thumbnail(image), "image/webp")
            self.count += 1
        return self._urls[storage_key]
