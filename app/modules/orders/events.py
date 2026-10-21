"""Événements publiés par le module orders."""

ORDER_PLACED = "orders.order_placed"
"""payload: order_id, order_number, user_id, total, payment_method, vendor_ids, product_ids"""

ORDER_STATUS_CHANGED = "orders.order_status_changed"
"""payload: order_id, order_number, user_id, previous_status, status, payment_method, vendor_ids, note"""
