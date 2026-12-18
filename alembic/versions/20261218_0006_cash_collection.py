"""cash collection

Paiement à la livraison : qui a encaissé les espèces de chaque colis, combien,
et quand le livreur les a remises à LocalMarket.

Revision ID: 0006_cash_collection
Revises: 0005_vendor_orders
Create Date: 2026-12-18 15:00:00

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "0006_cash_collection"
down_revision: Union[str, None] = "0005_vendor_orders"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("vendor_orders", sa.Column("cash_collected_by", sa.String(length=20), nullable=True))
    op.add_column("vendor_orders", sa.Column("cash_collected_amount", sa.Integer(), nullable=True))
    op.add_column("vendor_orders", sa.Column("cash_collected_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("vendor_orders", sa.Column("cash_remitted_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("vendor_orders", sa.Column("cash_remitted_by", sa.BigInteger(), nullable=True))


def downgrade() -> None:
    op.drop_column("vendor_orders", "cash_remitted_by")
    op.drop_column("vendor_orders", "cash_remitted_at")
    op.drop_column("vendor_orders", "cash_collected_at")
    op.drop_column("vendor_orders", "cash_collected_amount")
    op.drop_column("vendor_orders", "cash_collected_by")
