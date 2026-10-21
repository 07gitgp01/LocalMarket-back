"""Événements publiés par le module reviews."""

RATING_CHANGED = "reviews.rating_changed"
"""payload: product_id, vendor_id, product_rating, product_review_count, vendor_rating, vendor_review_count"""

REVIEW_CREATED = "reviews.review_created"
"""payload: review_id, product_id, vendor_id, user_id, rating"""
