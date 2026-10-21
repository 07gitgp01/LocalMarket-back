"""vendor orders

Sous-commandes par boutique, historique, reversements ; reprise des commandes existantes.

Revision ID: 0005_vendor_orders
Revises: 0004_media
Create Date: 2026-10-21 21:24:19.043654

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0005_vendor_orders'
down_revision: Union[str, None] = '0004_media'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:

    op.create_table('vendor_payouts',
    sa.Column('id', sa.BigInteger().with_variant(sa.Integer(), 'sqlite'), nullable=False),
    sa.Column('reference', sa.String(length=40), nullable=False),
    sa.Column('vendor_id', sa.BigInteger(), nullable=False),
    sa.Column('amount', sa.Integer(), nullable=False),
    sa.Column('orders_count', sa.Integer(), nullable=False),
    sa.Column('method', sa.String(length=30), nullable=False),
    sa.Column('note', sa.String(length=500), nullable=True),
    sa.Column('created_by', sa.BigInteger(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_vendor_payouts')),
    sa.UniqueConstraint('reference', name=op.f('uq_vendor_payouts_reference'))
    )
    with op.batch_alter_table('vendor_payouts', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_vendor_payouts_vendor_id'), ['vendor_id'], unique=False)

    op.create_table('vendor_orders',
    sa.Column('id', sa.BigInteger().with_variant(sa.Integer(), 'sqlite'), nullable=False),
    sa.Column('order_id', sa.BigInteger().with_variant(sa.Integer(), 'sqlite'), nullable=False),
    sa.Column('vendor_id', sa.BigInteger(), nullable=False),
    sa.Column('number', sa.String(length=40), nullable=False),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('subtotal', sa.Integer(), nullable=False),
    sa.Column('commission_rate', sa.Float(), nullable=False),
    sa.Column('commission_amount', sa.Integer(), nullable=False),
    sa.Column('payout_amount', sa.Integer(), nullable=False),
    sa.Column('payout_id', sa.BigInteger().with_variant(sa.Integer(), 'sqlite'), nullable=True),
    sa.Column('shipped_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('delivered_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('cancelled_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('cancel_reason', sa.String(length=500), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=True),
    sa.ForeignKeyConstraint(['order_id'], ['orders.id'], name=op.f('fk_vendor_orders_order_id_orders'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['payout_id'], ['vendor_payouts.id'], name=op.f('fk_vendor_orders_payout_id_vendor_payouts'), ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_vendor_orders')),
    sa.UniqueConstraint('number', name=op.f('uq_vendor_orders_number'))
    )
    with op.batch_alter_table('vendor_orders', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_vendor_orders_order_id'), ['order_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_vendor_orders_payout_id'), ['payout_id'], unique=False)
        batch_op.create_index('ix_vendor_orders_vendor_status', ['vendor_id', 'status'], unique=False)

    op.create_table('vendor_order_history',
    sa.Column('id', sa.BigInteger().with_variant(sa.Integer(), 'sqlite'), nullable=False),
    sa.Column('vendor_order_id', sa.BigInteger().with_variant(sa.Integer(), 'sqlite'), nullable=False),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('note', sa.String(length=500), nullable=True),
    sa.Column('actor_id', sa.BigInteger(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    sa.ForeignKeyConstraint(['vendor_order_id'], ['vendor_orders.id'], name=op.f('fk_vendor_order_history_vendor_order_id_vendor_orders'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_vendor_order_history'))
    )
    with op.batch_alter_table('vendor_order_history', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_vendor_order_history_vendor_order_id'), ['vendor_order_id'], unique=False)

    with op.batch_alter_table('order_items', schema=None) as batch_op:
        batch_op.add_column(sa.Column('vendor_order_id', sa.BigInteger().with_variant(sa.Integer(), 'sqlite'), nullable=True))
        batch_op.create_index(batch_op.f('ix_order_items_vendor_order_id'), ['vendor_order_id'], unique=False)
        batch_op.create_foreign_key(batch_op.f('fk_order_items_vendor_order_id_vendor_orders'), 'vendor_orders', ['vendor_order_id'], ['id'], ondelete='CASCADE')

    with op.batch_alter_table('orders', schema=None) as batch_op:
        batch_op.add_column(sa.Column('refund_due', sa.Integer(), server_default='0', nullable=False))

    _backfill_vendor_orders()


LEGACY_COMMISSION_RATE = 0.08


def _backfill_vendor_orders() -> None:
    """Commandes existantes : une sous-commande par (commande, boutique), au statut de la commande."""
    bind = op.get_bind()
    orders = sa.table(
        "orders", sa.column("id"), sa.column("order_number"), sa.column("status"), sa.column("created_at"),
        sa.column("delivery_date"), sa.column("cancelled_at"),
    )
    items = sa.table("order_items", sa.column("id"), sa.column("order_id"), sa.column("vendor_id"),
                     sa.column("total"), sa.column("vendor_order_id"))
    vendor_orders = sa.table(
        "vendor_orders", sa.column("id"), sa.column("order_id"), sa.column("vendor_id"), sa.column("number"),
        sa.column("status"), sa.column("subtotal"), sa.column("commission_rate"), sa.column("commission_amount"),
        sa.column("payout_amount"), sa.column("delivered_at"), sa.column("cancelled_at"), sa.column("created_at"),
    )
    history = sa.table("vendor_order_history", sa.column("vendor_order_id"), sa.column("status"),
                       sa.column("note"), sa.column("created_at"))
    order_rows = {r.id: r for r in bind.execute(sa.select(orders)).all()}
    groups: dict[tuple[int, int], list] = {}
    for item in bind.execute(sa.select(items).order_by(items.c.order_id, items.c.vendor_id)).all():
        groups.setdefault((item.order_id, item.vendor_id), []).append(item)
    counters: dict[int, int] = {}
    for (order_id, vendor_id), lines in sorted(groups.items()):
        order = order_rows[order_id]
        counters[order_id] = counters.get(order_id, 0) + 1
        subtotal = sum(line.total for line in lines)
        commission = round(subtotal * LEGACY_COMMISSION_RATE)
        result = bind.execute(
            vendor_orders.insert().values(
                order_id=order_id, vendor_id=vendor_id, number=f"{order.order_number}-{counters[order_id]}",
                status=order.status, subtotal=subtotal, commission_rate=LEGACY_COMMISSION_RATE,
                commission_amount=commission, payout_amount=subtotal - commission,
                delivered_at=order.delivery_date, cancelled_at=order.cancelled_at, created_at=order.created_at,
            ).returning(vendor_orders.c.id)
        )
        sub_id = result.scalar_one()
        bind.execute(items.update().where(items.c.id.in_([line.id for line in lines])).values(vendor_order_id=sub_id))
        bind.execute(history.insert().values(vendor_order_id=sub_id, status=order.status,
                                             note="Reprise des commandes existantes", created_at=order.created_at))


def downgrade() -> None:

    with op.batch_alter_table('orders', schema=None) as batch_op:
        batch_op.drop_column('refund_due')

    with op.batch_alter_table('order_items', schema=None) as batch_op:
        batch_op.drop_constraint(batch_op.f('fk_order_items_vendor_order_id_vendor_orders'), type_='foreignkey')
        batch_op.drop_index(batch_op.f('ix_order_items_vendor_order_id'))
        batch_op.drop_column('vendor_order_id')

    with op.batch_alter_table('vendor_order_history', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_vendor_order_history_vendor_order_id'))

    op.drop_table('vendor_order_history')
    with op.batch_alter_table('vendor_orders', schema=None) as batch_op:
        batch_op.drop_index('ix_vendor_orders_vendor_status')
        batch_op.drop_index(batch_op.f('ix_vendor_orders_payout_id'))
        batch_op.drop_index(batch_op.f('ix_vendor_orders_order_id'))

    op.drop_table('vendor_orders')
    with op.batch_alter_table('vendor_payouts', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_vendor_payouts_vendor_id'))

    op.drop_table('vendor_payouts')

