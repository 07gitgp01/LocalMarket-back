"""Migration 0008 : passage de 13 à 17 régions sans perdre les rattachements existants."""

import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from scripts.seed import DATA_FILE

ROOT = Path(__file__).resolve().parent.parent
NOW = "2026-12-01 08:00:00"
OLD_REGIONS = [
    (1, "Centre", "CEN", "Ouagadougou", 500),
    (2, "Sahel", "SAH", "Dori", 3000),
    (3, "Est", "EST", "Fada N'Gourma", 2500),
    (4, "Boucle du Mouhoun", "BMO", "Dédougou", 2000),
]


def _alembic(db: Path, *args: str) -> None:
    env = {**os.environ, "DATABASE_URL": f"sqlite+aiosqlite:///{db}"}
    result = subprocess.run(  # noqa: S603
        [sys.executable, "-m", "alembic", *args], cwd=ROOT, env=env, capture_output=True, text=True
    )
    assert result.returncode == 0, result.stderr


def _insert(con: sqlite3.Connection, table: str, **values) -> None:
    """Insère une ligne ; les colonnes obligatoires non fournies reçoivent une valeur neutre."""
    for _, name, type_, notnull, default, pk in con.execute(f"PRAGMA table_info({table})"):  # noqa: S608
        if name in values or not notnull or default is not None or pk:
            continue
        kind = type_.upper()
        if "JSON" in kind:
            values[name] = "{}"
        elif "DATE" in kind:
            values[name] = NOW
        elif "CHAR" in kind or "TEXT" in kind:
            values[name] = f"{table}-{values.get('id', 0)}"
        else:
            values[name] = 0
    marks = ", ".join("?" * len(values))
    con.execute(f"INSERT INTO {table} ({', '.join(values)}) VALUES ({marks})", list(values.values()))  # noqa: S608


@pytest.fixture
def old_db(tmp_path) -> Path:
    db = tmp_path / "old.db"
    _alembic(db, "upgrade", "0007_cash_remittance_repair")
    with sqlite3.connect(db) as con:
        for id_, name, code, capital, fee in OLD_REGIONS:
            _insert(
                con, "regions", id=id_, name=name, code=code, capital=capital, country="BF",
                provinces="[]", delivery_fee=fee, is_active=1, population=1000,
            )  # fmt: skip
        _insert(con, "users", id=1, email="a@lm.bf")
        for id_, region_id, region, city in [
            (1, 1, "Centre", "Ouagadougou"),
            (2, 2, "Sahel", "DJIBO"),
            (3, 2, "Sahel", "Dori"),
            (4, 3, "Est", "bogande"),
        ]:
            _insert(con, "vendors", id=id_, user_id=id_, region_id=region_id, region_name=region, city=city)
            _insert(con, "products", id=id_, vendor_id=id_, region_id=region_id)
            _insert(con, "user_addresses", id=id_, user_id=1, region=region, city=city)
            address = json.dumps({"city": city, "region": region})
            _insert(con, "orders", id=id_, user_id=1, region_id=region_id, shipping_address=address)
    return db


def _state(db: Path) -> dict:
    with sqlite3.connect(db) as con:
        names = dict(con.execute("SELECT id, name FROM regions"))
        return {
            "fees": dict(con.execute("SELECT name, delivery_fee FROM regions")),
            "vendors": [
                (names[r], n) for r, n in con.execute("SELECT region_id, region_name FROM vendors ORDER BY id")
            ],
            "products": [names[r] for (r,) in con.execute("SELECT region_id FROM products ORDER BY id")],
            "orders": [names[r] for (r,) in con.execute("SELECT region_id FROM orders ORDER BY id")],
            "addresses": [r for (r,) in con.execute("SELECT region FROM user_addresses ORDER BY id")],
        }


def test_existing_data_follows_the_new_regions_and_back(old_db):
    before = _state(old_db)
    _alembic(old_db, "upgrade", "head")

    after = _state(old_db)
    assert after["fees"] == {
        "Kadiogo": 500, "Liptako": 3000, "Soum": 3000, "Goulmou": 2500, "Sirba": 2500, "Tapoa": 2500,
        "Bankui": 2000, "Sourou": 2000,
    }  # fmt: skip
    expected = ["Kadiogo", "Soum", "Liptako", "Sirba"]
    assert after["vendors"] == [(name, name) for name in expected]
    assert after["products"] == after["orders"] == after["addresses"] == expected

    _alembic(old_db, "downgrade", "0007_cash_remittance_repair")
    assert _state(old_db) == before


def test_empty_database_stays_empty(tmp_path):
    db = tmp_path / "empty.db"
    _alembic(db, "upgrade", "head")
    assert _state(db)["fees"] == {}


def test_demo_data_has_the_17_regions():
    data = json.loads(DATA_FILE.read_text(encoding="utf-8"))
    names = {r["id"]: r["name"] for r in data["regions"]}
    assert len(names) == len(set(names.values())) == 17
    assert sum(len(r["provinces"]) for r in data["regions"]) == 47
    assert all(names[v["regionId"]] == v["location"]["region"] for v in data["vendors"])
    used = {o["shippingAddress"]["region"] for o in data["orders"]}
    assert used <= set(names.values())
