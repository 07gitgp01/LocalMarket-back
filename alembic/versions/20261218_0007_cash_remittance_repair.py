"""cash remittance repair

Réparation : la migration 0006 a été complétée après coup (colonnes de remise
de caisse). Une base qui avait appliqué la première version de 0006 est déjà
marquée « 0006 » mais n'a pas `cash_remitted_at` / `cash_remitted_by`.
Cette migration les ajoute seulement si elles manquent : sans effet sur une
base créée avec la 0006 actuelle.

La descente ne fait rien : ces colonnes appartiennent à 0006, dont la descente
les supprime (elles existent alors dans tous les cas).

Revision ID: 0007_cash_remittance_repair
Revises: 0006_cash_collection
Create Date: 2026-12-18 21:10:00

"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0007_cash_remittance_repair"
down_revision: Union[str, None] = "0006_cash_collection"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

COLUMNS = {
    "cash_remitted_at": sa.DateTime(timezone=True),
    "cash_remitted_by": sa.BigInteger(),
}


def upgrade() -> None:
    existing = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("vendor_orders")}
    for name, type_ in COLUMNS.items():
        if name not in existing:
            op.add_column("vendor_orders", sa.Column(name, type_, nullable=True))


def downgrade() -> None:
    pass
