"""seventeen regions

Découpage administratif de juillet 2025 : le Burkina Faso passe de 13 à
17 régions, qui prennent leurs noms officiels actuels.

- Les 13 régions existantes gardent leur id, leurs frais de livraison et leur
  état actif : boutiques, produits et commandes restent rattachés.
- Le Sourou, la Sirba, la Tapoa et le Soum sont créés à partir de leur ancienne
  région, avec ses frais de livraison et son état actif.
- Boutiques (et leurs produits), adresses et commandes de ces territoires sont
  déplacés d'après leur ville. Une ville non reconnue reste dans l'ancienne
  région : à corriger au besoin par le vendeur ou l'administrateur.
- L'adresse enregistrée dans une commande passée n'est pas réécrite.

Sans effet sur une base sans régions (les données de démo contiennent déjà les 17).
Une région renommée à la main par un administrateur n'est pas touchée.

Revision ID: 0008_seventeen_regions
Revises: 0007_cash_remittance_repair
Create Date: 2026-12-27 09:00:00

"""

import json
import unicodedata
from typing import Any, NamedTuple, Sequence, Union

import sqlalchemy as sa

from alembic import op
from app.core.database import JSONType

# revision identifiers, used by Alembic.
revision: str = "0008_seventeen_regions"
down_revision: Union[str, None] = "0007_cash_remittance_repair"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


class Renamed(NamedTuple):
    old: str
    old_code: str
    new: str
    new_code: str
    provinces: list[str]


class Created(NamedTuple):
    name: str
    code: str
    parent: str  # nouveau nom de l'ancienne région
    capital: str
    area: int
    latitude: float
    longitude: float
    provinces: list[str]
    cities: list[str]  # chefs-lieux de province et communes principales


RENAMED = [
    Renamed("Boucle du Mouhoun", "BMO", "Bankui", "BAN", ["Balé", "Banwa", "Mouhoun"]),
    Renamed("Cascades", "CAS", "Tannounyan", "TAN", ["Comoé", "Léraba"]),
    Renamed("Centre", "CEN", "Kadiogo", "KAD", ["Kadiogo"]),
    Renamed("Centre-Est", "CES", "Nakambé", "NAK", ["Boulgou", "Koulpélogo", "Kouritenga"]),
    Renamed("Centre-Nord", "CNO", "Kuilsé", "KUI", ["Bam", "Namentenga", "Sandbondtenga"]),
    Renamed("Centre-Ouest", "COE", "Nando", "NAN", ["Boulkiemdé", "Sanguié", "Sissili", "Ziro"]),
    Renamed("Centre-Sud", "CSU", "Nazinon", "NAZ", ["Bazèga", "Nahouri", "Zoundwéogo"]),
    Renamed("Est", "EST", "Goulmou", "GOU", ["Gourma", "Kompienga"]),
    Renamed("Hauts-Bassins", "HBS", "Guiriko", "GUI", ["Houet", "Kénédougou", "Tuy"]),
    Renamed("Nord", "NOR", "Yaadga", "YAA", ["Loroum", "Passoré", "Yatenga", "Zondoma"]),
    Renamed("Plateau-Central", "PLC", "Oubri", "OUB", ["Bassitenga", "Ganzourgou", "Kourwéogo"]),
    Renamed("Sahel", "SAH", "Liptako", "LIP", ["Oudalan", "Séno", "Yagha"]),
    Renamed("Sud-Ouest", "SOE", "Djôrô", "DJO", ["Bougouriba", "Ioba", "Noumbiel", "Poni"]),
]

CREATED = [
    Created("Sourou", "SOU", "Bankui", "Tougan", 14611, 13.0725, -3.0694,
            ["Kossin", "Nayala", "Sourou"], ["Tougan", "Nouna", "Toma"]),
    Created("Sirba", "SIR", "Goulmou", "Bogandé", 13513, 12.9704, -0.1436,
            ["Gnagna", "Komondjari"], ["Bogandé", "Gayéri"]),
    Created("Tapoa", "TAP", "Goulmou", "Diapaga", 14572, 12.0707, 1.7889,
            ["Dyamongou", "Gobnangou"], ["Diapaga", "Kantchari"]),
    Created("Soum", "SOM", "Liptako", "Djibo", 12205, 14.0994, -1.6254,
            ["Djelgodji", "Karo-Peli"], ["Djibo", "Arbinda", "Aribinda"]),
]

# Superficie des anciennes régions amputées, avant et après. Leur population
# connue portait sur l'ancien territoire : elle est effacée plutôt que faussée.
AREAS = {"Bankui": (34497, 19722), "Goulmou": (46707, 18143), "Liptako": (35820, 23155)}

OLD_PROVINCES = {
    "Bankui": ["Balé", "Banwa", "Kossi", "Mouhoun", "Nayala", "Sourou"],
    "Goulmou": ["Gnagna", "Gourma", "Komondjari", "Kompienga", "Tapoa"],
    "Liptako": ["Oudalan", "Séno", "Soum", "Yagha"],
    "Kuilsé": ["Bam", "Namentenga", "Sanmatenga"],
    "Oubri": ["Ganzourgou", "Kourwéogo", "Oubritenga"],
}

regions = sa.table(
    "regions",
    sa.column("id", sa.BigInteger),
    sa.column("name", sa.String),
    sa.column("code", sa.String),
    sa.column("capital", sa.String),
    sa.column("country", sa.String),
    sa.column("population", sa.Integer),
    sa.column("area", sa.Float),
    sa.column("provinces", JSONType),
    sa.column("latitude", sa.Float),
    sa.column("longitude", sa.Float),
    sa.column("delivery_fee", sa.Integer),
    sa.column("is_active", sa.Boolean),
    sa.column("created_at", sa.DateTime(timezone=True)),
)
vendors = sa.table(
    "vendors",
    sa.column("id", sa.BigInteger),
    sa.column("region_id", sa.BigInteger),
    sa.column("region_name", sa.String),
    sa.column("city", sa.String),
)
products = sa.table("products", sa.column("vendor_id", sa.BigInteger), sa.column("region_id", sa.BigInteger))
orders = sa.table(
    "orders",
    sa.column("id", sa.BigInteger),
    sa.column("region_id", sa.BigInteger),
    sa.column("shipping_address", JSONType),
)
addresses = sa.table(
    "user_addresses", sa.column("id", sa.BigInteger), sa.column("region", sa.String), sa.column("city", sa.String)
)


def _key(value: str | None) -> str:
    """« Bogandé » et « bogande » désignent la même ville."""
    text = unicodedata.normalize("NFKD", value or "")
    return "".join(c for c in text if not unicodedata.combining(c)).strip().lower()


def _city(address: Any) -> str | None:
    if isinstance(address, str):
        address = json.loads(address)
    return (address or {}).get("city")


def _set_region_name(bind: sa.Connection, old: str, new: str) -> None:
    """Le nom de la région est recopié dans les boutiques et les adresses."""
    for table, column in ((vendors, vendors.c.region_name), (addresses, addresses.c.region)):
        bind.execute(
            sa.update(table).where(sa.func.lower(sa.func.trim(column)) == old.lower()).values({column.name: new})
        )


def upgrade() -> None:
    bind = op.get_bind()
    ids = {name: id_ for id_, name in bind.execute(sa.select(regions.c.id, regions.c.name))}
    codes = set(bind.scalars(sa.select(regions.c.code)))

    for r in RENAMED:
        if r.old not in ids or r.new in ids:
            continue
        values: dict[str, Any] = {"name": r.new, "provinces": r.provinces}
        if r.new_code not in codes:
            values["code"] = r.new_code
        if r.new in AREAS:
            values |= {"area": AREAS[r.new][1], "population": None}
        bind.execute(sa.update(regions).where(regions.c.id == ids[r.old]).values(values))
        ids[r.new] = ids.pop(r.old)
        _set_region_name(bind, r.old, r.new)

    for c in CREATED:
        parent_id = ids.get(c.parent)
        if parent_id is None or c.name in ids or c.code in codes:
            continue
        parent = bind.execute(sa.select(regions).where(regions.c.id == parent_id)).one()
        bind.execute(
            sa.insert(regions).values(
                name=c.name,
                code=c.code,
                capital=c.capital,
                country=parent.country,
                area=c.area,
                provinces=c.provinces,
                latitude=c.latitude,
                longitude=c.longitude,
                delivery_fee=parent.delivery_fee,
                is_active=parent.is_active,
                created_at=sa.func.current_timestamp(),
            )
        )
        new_id = bind.scalar(sa.select(regions.c.id).where(regions.c.name == c.name))
        ids[c.name] = new_id
        cities = {_key(city) for city in c.cities}

        moved = [
            row.id
            for row in bind.execute(sa.select(vendors.c.id, vendors.c.city).where(vendors.c.region_id == parent_id))
            if _key(row.city) in cities
        ]
        if moved:
            bind.execute(
                sa.update(vendors).where(vendors.c.id.in_(moved)).values(region_id=new_id, region_name=c.name)
            )
            bind.execute(sa.update(products).where(products.c.vendor_id.in_(moved)).values(region_id=new_id))

        moved = [
            row.id
            for row in bind.execute(
                sa.select(orders.c.id, orders.c.shipping_address).where(orders.c.region_id == parent_id)
            )
            if _key(_city(row.shipping_address)) in cities
        ]
        if moved:
            bind.execute(sa.update(orders).where(orders.c.id.in_(moved)).values(region_id=new_id))

        moved = [
            row.id
            for row in bind.execute(sa.select(addresses.c.id, addresses.c.city).where(addresses.c.region == c.parent))
            if _key(row.city) in cities
        ]
        if moved:
            bind.execute(sa.update(addresses).where(addresses.c.id.in_(moved)).values(region=c.name))


def downgrade() -> None:
    bind = op.get_bind()
    ids = {name: id_ for id_, name in bind.execute(sa.select(regions.c.id, regions.c.name))}

    for c in CREATED:
        if c.name not in ids or c.parent not in ids:
            continue
        for table in (vendors, products, orders):
            bind.execute(
                sa.update(table).where(table.c.region_id == ids[c.name]).values(region_id=ids[c.parent])
            )
        _set_region_name(bind, c.name, c.parent)
        bind.execute(sa.delete(regions).where(regions.c.id == ids[c.name]))

    for r in RENAMED:
        if r.new not in ids or r.old in ids:
            continue
        values: dict[str, Any] = {
            "name": r.old,
            "code": r.old_code,
            "provinces": OLD_PROVINCES.get(r.new, r.provinces),
        }
        if r.new in AREAS:
            values["area"] = AREAS[r.new][0]
        bind.execute(sa.update(regions).where(regions.c.id == ids[r.new]).values(values))
        _set_region_name(bind, r.new, r.old)
