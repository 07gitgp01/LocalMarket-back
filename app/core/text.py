import re
import secrets
import unicodedata


def slugify(value: str, max_length: int = 150) -> str:
    normalized = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", normalized).strip("-").lower()
    return slug[:max_length] or "item"


def unique_suffix() -> str:
    return secrets.token_hex(3)
