"""Événements publiés par le module users (contrat public)."""

USER_REGISTERED = "users.user_registered"
"""payload: user_id, email, first_name, role, shop_name?, tax_id?, phone"""

PASSWORD_RESET_REQUESTED = "users.password_reset_requested"
"""payload: user_id, email, first_name, reset_url"""
