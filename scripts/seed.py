"""Charge le jeu de données de démonstration (ex-mock json-server) en base.

Usage :
    python -m scripts.seed            # ne fait rien si la base contient déjà des utilisateurs
    python -m scripts.seed --reset    # vide les tables puis recharge

Tous les comptes de démo ont le mot de passe DEMO_PASSWORD (Password123!).
Les images (avatars, logos, bannières, catégories, produits) sont générées et
enregistrées dans le stockage media : aucune ressource externe (cf. demo_images).
"""

import argparse
import asyncio
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import func, select, text

from app.core.config import settings
from app.core.database import Base, SessionLocal, engine
from app.core.security import hash_password
from app.core.text import slugify
from app.modules.cart.models import WishlistItem
from app.modules.catalog.models import Category, Product
from app.modules.geo.models import Region
from app.modules.notifications.models import Notification
from app.modules.orders.models import Order, OrderItem, OrderStatusHistory
from app.modules.orders.service import split_into_vendor_orders
from app.modules.payments.models import Payment
from app.modules.registry import import_models
from app.modules.reviews.models import Review
from app.modules.users.models import Address, User
from app.modules.vendors.models import Vendor
from scripts.demo_images import DemoImages

DATA_FILE = Path(__file__).resolve().parent.parent / "seeds" / "demo_data.json"
DEMO_PASSWORD = "Password123!"
STATUS_FLOW = ["pending", "confirmed", "processing", "shipped", "delivered"]


# Décalage appliqué à toutes les dates pour que la démo paraisse « récente » :
# la commande la plus récente du jeu de données tombe la veille du chargement.
_SHIFT = timedelta(0)


def _parse(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _dt(value: str | None) -> datetime | None:
    return _parse(value) + _SHIFT if value else None


def _history(order: dict) -> list[OrderStatusHistory]:
    created = _dt(order["createdAt"])
    status = order["status"]
    steps = ["pending", "cancelled"] if status == "cancelled" else STATUS_FLOW[: STATUS_FLOW.index(status) + 1]
    return [
        OrderStatusHistory(
            status=s, created_at=created + timedelta(hours=12 * i), note="Commande passée" if s == "pending" else None
        )
        for i, s in enumerate(steps)
    ]


# Images de démo : une fonction par type, partagée par le chargement et la restauration,
# pour que les clés de stockage restent identiques à celles enregistrées en base.
async def _avatar(images: DemoImages, u: dict) -> str:
    return await images.url("avatar", f"user-{u['id']}", f"{u['firstName']} {u['lastName']}", tint=u["email"])


async def _category_image(images: DemoImages, c: dict) -> str:
    return await images.url("category", c.get("slug") or slugify(c["name"]), c["name"])


async def _vendor_image(images: DemoImages, v: dict, kind: str) -> str:
    return await images.url(kind, f"vendor-{v['id']}", v["shopName"], tint=v.get("category"))


async def _product_images(images: DemoImages, p: dict) -> list[str]:
    return [await images.url("product", f"{p['slug']}-{n}", p["name"], tint=p["category"], variant=n) for n in (1, 2)]


async def _restore_demo_images(data: dict) -> None:
    """Régénère les images de démo si le disque local les a perdues.

    Sur un hébergement au disque éphémère (ex. offre gratuite de Render), les
    fichiers de `media/` disparaissent à chaque redémarrage alors que la base
    garde ses URL. Le rendu étant déterministe, on recrée les mêmes fichiers.
    """
    if settings.MEDIA_STORAGE != "local" or not data["categories"]:
        return
    first = data["categories"][0]
    marker = Path(settings.MEDIA_ROOT) / "demo" / "category" / f"{first.get('slug') or slugify(first['name'])}.webp"
    if marker.exists():
        return
    images = DemoImages()
    for u in data["users"]:
        await _avatar(images, u)
    for c in data["categories"]:
        await _category_image(images, c)
    for v in data["vendors"]:
        await _vendor_image(images, v, "logo")
        await _vendor_image(images, v, "banner")
    for p in data["products"]:
        await _product_images(images, p)
    print(f"Images de démo restaurées : {images.count}.")


async def seed(reset: bool) -> None:
    global _SHIFT
    import_models()
    data = json.loads(DATA_FILE.read_text(encoding="utf-8"))
    latest = max(_parse(o["createdAt"]) for o in data["orders"])
    _SHIFT = datetime.now(UTC) - timedelta(days=1) - latest
    async with SessionLocal() as session:
        if reset:
            for table in reversed(Base.metadata.sorted_tables):
                await session.execute(table.delete())
            await session.commit()
        elif await session.scalar(select(func.count()).select_from(User)):
            print("Base déjà peuplée — rien à faire (utilisez --reset pour recharger).")
            await _restore_demo_images(data)
            return

        password_hash = hash_password(DEMO_PASSWORD)
        images = DemoImages()

        regions = {r["id"]: r for r in data["regions"]}
        region_by_name = {r["name"].lower(): r["id"] for r in data["regions"]}
        session.add_all(
            Region(
                id=r["id"],
                name=r["name"],
                code=r["code"],
                capital=r["capital"],
                population=r.get("population"),
                area=r.get("area"),
                provinces=r.get("provinces", []),
                latitude=r["coordinates"]["lat"],
                longitude=r["coordinates"]["lng"],
                delivery_fee=r.get("deliveryFee", 1000),
                is_active=r.get("isActive", True),
            )
            for r in data["regions"]
        )

        for u in data["users"]:
            user = User(
                id=u["id"],
                email=u["email"].lower(),
                password_hash=password_hash,
                first_name=u["firstName"],
                last_name=u["lastName"],
                phone=u.get("phone", ""),
                role=u.get("role", "customer"),
                status=u.get("status", "active"),
                avatar=await _avatar(images, u),
                created_at=_dt(u["createdAt"]),
            )
            addr = u.get("address") or {}
            if addr.get("street"):
                user.addresses.append(
                    Address(
                        label="Domicile",
                        full_name=f"{u['firstName']} {u['lastName']}",
                        phone=u.get("phone"),
                        street=addr["street"],
                        city=addr.get("city", ""),
                        region=addr.get("region", ""),
                        postal_code=addr.get("postalCode", ""),
                        is_default=True,
                    )
                )
            session.add(user)

        categories = {}
        for c in data["categories"]:
            categories[c["name"]] = c["id"]
            session.add(
                Category(
                    id=c["id"],
                    name=c["name"],
                    slug=c.get("slug") or slugify(c["name"]),
                    description=c.get("description", ""),
                    icon=c.get("icon", ""),
                    image=await _category_image(images, c),
                    position=c.get("order", 0),
                    is_active=c.get("isActive", True),
                )
            )

        vendors = {}
        for v in data["vendors"]:
            vendors[v["id"]] = v
            loc, contact = v.get("location", {}), v.get("contact", {})
            region = regions.get(v.get("regionId"))
            session.add(
                Vendor(
                    id=v["id"],
                    user_id=v["userId"],
                    shop_name=v["shopName"],
                    slug=slugify(v["shopName"]),
                    description=v.get("description", ""),
                    logo=await _vendor_image(images, v, "logo"),
                    banner=await _vendor_image(images, v, "banner"),
                    category=v.get("category", ""),
                    status=v.get("status", "active"),
                    verified=v.get("verified", False),
                    approved_at=_dt(v["createdAt"]),
                    region_id=v.get("regionId"),
                    region_name=region["name"] if region else loc.get("region", ""),
                    street=loc.get("street", ""),
                    city=loc.get("city", ""),
                    latitude=(loc.get("coordinates") or {}).get("lat"),
                    longitude=(loc.get("coordinates") or {}).get("lng"),
                    contact_phone=contact.get("phone", ""),
                    contact_email=contact.get("email", ""),
                    whatsapp=contact.get("whatsapp"),
                    business_hours=v.get("businessHours", {}),
                    rating=v.get("rating", 0),
                    review_count=v.get("reviewCount", 0),
                    created_at=_dt(v["createdAt"]),
                )
            )

        products, product_rows = {}, {}
        for p in data["products"]:
            products[p["id"]] = p
            vendor = vendors.get(p["vendorId"], {})
            product_rows[p["id"]] = Product(
                id=p["id"],
                vendor_id=p["vendorId"],
                region_id=vendor.get("regionId"),
                vendor_active=True,
                category_id=categories.get(p["category"]),
                name=p["name"],
                slug=p["slug"],
                description=p.get("description", ""),
                sub_category=p.get("subCategory"),
                price=int(p["price"]),
                compare_at_price=int(p["compareAtPrice"]) if p.get("compareAtPrice") else None,
                unit=p.get("unit", "pièce"),
                images=await _product_images(images, p),
                stock=p.get("stock", 0),
                min_order=p.get("minOrder", 1),
                max_order=p.get("maxOrder"),
                rating=p.get("rating", 0),
                review_count=p.get("reviewCount", 0),
                featured=p.get("featured", False),
                tags=p.get("tags", []),
                attributes=p.get("attributes", {}),
                is_active=p.get("isActive", True),
                created_at=_dt(p["createdAt"]),
            )
        session.add_all(product_rows.values())
        await session.flush()

        for o in data["orders"]:
            addr = o.get("shippingAddress", {})
            created = _dt(o["createdAt"])
            items = []
            for it in o["items"]:
                product = products.get(it["productId"], {})
                items.append(
                    OrderItem(
                        product_id=it["productId"],
                        vendor_id=it["vendorId"],
                        name=it["name"],
                        unit=product.get("unit", "pièce"),
                        image=(product_rows[product["id"]].images or [None])[0] if product else None,
                        price=int(it["price"]),
                        quantity=it["quantity"],
                        total=int(it["total"]),
                    )
                )
                if product and o["status"] != "cancelled":
                    product_rows[product["id"]].sold_count += it["quantity"]
            order = Order(
                id=o["id"],
                order_number=o["orderNumber"],
                user_id=o["userId"],
                region_id=region_by_name.get(addr.get("region", "").lower()),
                status=o["status"],
                payment_method=o["paymentMethod"],
                payment_status=o["paymentStatus"],
                transaction_id=f"SEED-{o['id']:05d}" if o["paymentStatus"] == "paid" else None,
                subtotal=int(o["subtotal"]),
                shipping_cost=int(o.get("shippingCost", 0)),
                tax=int(o.get("tax", 0)),
                discount=int(o.get("discount", 0)),
                total=int(o["total"]),
                shipping_address={
                    "fullName": f"{addr.get('firstName', '')} {addr.get('lastName', '')}".strip(),
                    "phone": addr.get("phone", ""),
                    "street": addr.get("street", ""),
                    "city": addr.get("city", ""),
                    "region": addr.get("region", ""),
                    "postalCode": addr.get("postalCode", ""),
                    "country": "Burkina Faso",
                },
                estimated_delivery_date=_dt(o.get("estimatedDeliveryDate")),
                delivery_date=_dt(o.get("deliveryDate")),
                cancelled_at=_dt(o.get("updatedAt")) if o["status"] == "cancelled" else None,
                created_at=created,
                updated_at=_dt(o.get("updatedAt")),
                items=items,
                history=_history(o),
            )
            split_into_vendor_orders(order, settings.MARKETPLACE_COMMISSION_RATE, status=o["status"])
            for sub in order.vendor_orders:
                sub.created_at = created
                sub.delivered_at = order.delivery_date
                sub.cancelled_at = order.cancelled_at
            session.add(order)
            if o["paymentStatus"] == "paid":
                session.add(
                    Payment(
                        reference=f"PAY-SEED-{o['id']:05d}",
                        order_id=o["id"],
                        user_id=o["userId"],
                        method=o["paymentMethod"],
                        amount=int(o["total"]),
                        status="succeeded",
                        provider_reference=f"SEED-{o['id']:05d}",
                        completed_at=created,
                    )
                )

        seen = set()
        for r in data["reviews"]:
            key = (r["productId"], r["userId"])
            if key in seen or r["productId"] not in products:
                continue
            seen.add(key)
            session.add(
                Review(
                    id=r["id"],
                    product_id=r["productId"],
                    vendor_id=products[r["productId"]]["vendorId"],
                    user_id=r["userId"],
                    rating=r["rating"],
                    title=r.get("title", ""),
                    comment=r.get("comment", ""),
                    helpful=r.get("helpful", 0),
                    verified=r.get("verified", False),
                    created_at=_dt(r["createdAt"]),
                )
            )

        seen = set()
        for w in data.get("wishlist", []):
            key = (w["userId"], w["productId"])
            if key not in seen:
                seen.add(key)
                session.add(WishlistItem(user_id=w["userId"], product_id=w["productId"], added_at=_dt(w["addedAt"])))

        for n in data.get("notifications", []):
            session.add(
                Notification(
                    user_id=n["userId"],
                    type=n["type"],
                    title=n["title"],
                    message=n["message"],
                    read=n.get("read", False),
                    created_at=_dt(n["createdAt"]),
                )
            )

        await session.flush()
        # Compteurs dénormalisés des boutiques
        counts = dict(
            (
                await session.execute(
                    select(Product.vendor_id, func.count())
                    .where(Product.is_active.is_(True))
                    .group_by(Product.vendor_id)
                )
            ).all()
        )
        for vendor_id in vendors:
            (await session.get(Vendor, vendor_id)).product_count = counts.get(vendor_id, 0)
        await session.commit()

    await _reset_sequences()
    print(f"Images de démo générées : {images.count}.")
    print(f"Données de démo chargées. Mot de passe de tous les comptes : {DEMO_PASSWORD}")


async def _reset_sequences() -> None:
    """Après insertion d'ids explicites, recale les séquences PostgreSQL."""
    if engine.dialect.name != "postgresql":
        return
    async with engine.begin() as conn:
        for table in Base.metadata.sorted_tables:
            if "id" in table.c:
                await conn.execute(
                    text(
                        f"SELECT setval(pg_get_serial_sequence('{table.name}', 'id'), "
                        f"COALESCE((SELECT MAX(id) FROM {table.name}), 0) + 1, false)"
                    )
                )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reset", action="store_true", help="vider les tables avant de charger")
    asyncio.run(seed(parser.parse_args().reset))
