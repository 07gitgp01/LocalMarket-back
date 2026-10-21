"""Événements publiés par le module payments."""

PAYMENT_SUCCEEDED = "payments.payment_succeeded"
"""payload: payment_id, order_id, user_id, amount, method, transaction_id"""

PAYMENT_FAILED = "payments.payment_failed"
"""payload: payment_id, order_id, user_id, amount, method, reason"""
