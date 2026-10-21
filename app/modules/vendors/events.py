"""Événements publiés par le module vendors. payload commun : vendor_id, user_id, shop_name."""

VENDOR_APPLIED = "vendors.vendor_applied"
VENDOR_APPROVED = "vendors.vendor_approved"
VENDOR_REJECTED = "vendors.vendor_rejected"  # + reason
VENDOR_SUSPENDED = "vendors.vendor_suspended"  # + reason
VENDOR_REACTIVATED = "vendors.vendor_reactivated"
