"""Événements publiés par le module orders."""

ORDER_PLACED = "orders.order_placed"
"""payload: order_id, order_number, user_id, total, payment_method, vendor_ids, product_ids"""

ORDER_STATUS_CHANGED = "orders.order_status_changed"
"""payload: order_id, order_number, user_id, previous_status, status, payment_method, vendor_ids, note"""

VENDOR_ORDER_STATUS_CHANGED = "orders.vendor_order_status_changed"
"""payload: vendor_order_id, number, order_id, order_number, user_id, vendor_id, previous_status, status,
note, is_partial (la commande contient d'autres boutiques)"""

PAYOUT_CREATED = "orders.payout_created"
"""payload: payout_id, reference, vendor_id, amount, orders_count"""
