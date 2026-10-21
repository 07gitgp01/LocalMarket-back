"""Événements publiés par le module catalog."""

VENDOR_PRODUCT_COUNT_CHANGED = "catalog.vendor_product_count_changed"
"""payload: vendor_id, count"""

LOW_STOCK = "catalog.low_stock"
"""payload: product_id, vendor_id, name, stock"""
