"""Index trigrammes (pg_trgm) pour la recherche produits / boutiques.

Les recherches `lower(col) LIKE '%terme%'` deviennent indexées : indispensable
au-delà de quelques dizaines de milliers de produits. PostgreSQL uniquement.

Revision ID: 0002_search_trgm
Revises: 0001_initial
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0002_search_trgm"
down_revision: str | None = "0001_initial"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

INDEXES = {
    "ix_products_name_trgm": "products (lower(name) gin_trgm_ops)",
    "ix_products_description_trgm": "products (lower(description) gin_trgm_ops)",
    "ix_vendors_shop_name_trgm": "vendors (lower(shop_name) gin_trgm_ops)",
}


def upgrade() -> None:
    if op.get_context().dialect.name != "postgresql":
        return
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    for name, target in INDEXES.items():
        table, expr = target.split(" ", 1)
        op.execute(f"CREATE INDEX IF NOT EXISTS {name} ON {table} USING gin {expr}")


def downgrade() -> None:
    if op.get_context().dialect.name != "postgresql":
        return
    for name in INDEXES:
        op.execute(f"DROP INDEX IF EXISTS {name}")
