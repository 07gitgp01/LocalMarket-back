"""Fixtures de test.

Par défaut : SQLite (fichier temporaire) pour une exécution rapide sans service.
Pour tester contre PostgreSQL : TEST_DATABASE_URL=postgresql+asyncpg://… pytest
"""

import os
import tempfile
from pathlib import Path

_tmp = Path(tempfile.mkdtemp(prefix="lm-tests-"))
os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL", f"sqlite+aiosqlite:///{_tmp / 'test.db'}")
os.environ["ENVIRONMENT"] = "test"
os.environ["REDIS_URL"] = ""
os.environ["LOG_JSON"] = "false"
os.environ["LOG_LEVEL"] = "WARNING"
os.environ["PAYMENT_MODE"] = "sandbox"
os.environ["RATE_LIMIT_ENABLED"] = "false"

import pytest  # noqa: E402
import pytest_asyncio  # noqa: E402
from httpx import ASGITransport, AsyncClient  # noqa: E402

from app.core import cache as cache_module  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.catalog.models import Category, Product  # noqa: E402
from app.modules.geo.models import Region  # noqa: E402
from app.modules.users.models import User  # noqa: E402
from app.modules.vendors.models import Vendor  # noqa: E402

PASSWORD = "Password123!"
_PASSWORD_HASH = hash_password(PASSWORD)


def pytest_collection_modifyitems(items):
    # Une seule boucle d'événements pour toute la session (pool asyncpg partagé).
    marker = pytest.mark.asyncio(loop_scope="session")
    for item in items:
        if pytest_asyncio.is_async_test(item):
            item.add_marker(marker, append=False)


@pytest.fixture(scope="session", autouse=True)
async def _schema():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    yield
    await engine.dispose()


@pytest.fixture(autouse=True)
async def _clean_db():
    cache_module.cache.backend = cache_module.MemoryBackend()
    yield
    async with engine.begin() as conn:
        for table in reversed(Base.metadata.sorted_tables):
            await conn.execute(table.delete())


@pytest.fixture
async def client():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test/api/v1") as c:
        yield c


@pytest.fixture
async def session():
    async with SessionLocal() as s:
        yield s


async def _user(session, email: str, role: str, first_name: str = "Test", status: str = "active") -> User:
    user = User(
        email=email,
        password_hash=_PASSWORD_HASH,
        first_name=first_name,
        last_name="Kaboré",
        phone="+226 70 00 00 00",
        role=role,
        status=status,
    )
    session.add(user)
    await session.commit()
    return user


@pytest.fixture
async def world(session):
    """Jeu minimal : une région, une catégorie, un admin, un client, deux vendeurs actifs, des produits."""
    region = Region(name="Centre", code="CEN", capital="Ouagadougou", delivery_fee=500, latitude=12.37, longitude=-1.52)
    category = Category(name="Céréales", slug="cereales", position=1)
    session.add_all([region, category])
    await session.commit()

    admin = await _user(session, "admin@lm.bf", "admin", "Awa")
    customer = await _user(session, "client@lm.bf", "customer", "Issa")
    other_customer = await _user(session, "autre@lm.bf", "customer", "Fatou")
    seller = await _user(session, "vendeur@lm.bf", "vendor", "Moussa")
    seller2 = await _user(session, "vendeur2@lm.bf", "vendor", "Salif")

    vendor = Vendor(
        user_id=seller.id,
        shop_name="Coop Wend Panga",
        slug="coop-wend-panga",
        status="active",
        verified=True,
        region_id=region.id,
        region_name="Centre",
        city="Ouagadougou",
    )
    vendor2 = Vendor(
        user_id=seller2.id,
        shop_name="Karité d'Or",
        slug="karite-d-or",
        status="active",
        verified=True,
        region_id=region.id,
        region_name="Centre",
        city="Ouagadougou",
    )
    session.add_all([vendor, vendor2])
    await session.commit()

    mil = Product(
        vendor_id=vendor.id,
        region_id=region.id,
        category_id=category.id,
        name="Mil rouge",
        slug="mil-rouge",
        price=1000,
        stock=10,
        unit="kg",
        images=["https://img/mil.jpg"],
    )
    riz = Product(
        vendor_id=vendor.id,
        region_id=region.id,
        category_id=category.id,
        name="Riz local",
        slug="riz-local",
        price=25000,
        stock=3,
        unit="sac",
        featured=True,
    )
    beurre = Product(
        vendor_id=vendor2.id,
        region_id=region.id,
        category_id=category.id,
        name="Beurre de karité",
        slug="beurre-karite",
        price=3000,
        stock=50,
        unit="pièce",
    )
    session.add_all([mil, riz, beurre])
    await session.commit()

    return {
        "region": region,
        "category": category,
        "admin": admin,
        "customer": customer,
        "other_customer": other_customer,
        "seller": seller,
        "seller2": seller2,
        "vendor": vendor,
        "vendor2": vendor2,
        "mil": mil,
        "riz": riz,
        "beurre": beurre,
    }


async def login(client: AsyncClient, email: str, password: str = PASSWORD) -> dict:
    response = await client.post("/auth/login", json={"email": email, "password": password})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['accessToken']}"}


ADDRESS = {
    "fullName": "Issa Kaboré",
    "phone": "+226 70 11 22 33",
    "street": "Secteur 15, rue 15.42",
    "city": "Ouagadougou",
    "region": "Centre",
}
