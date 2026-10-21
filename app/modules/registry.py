"""Point unique d'assemblage des modules : routeurs, abonnements, modèles.

Ajouter un module = l'enregistrer ici. Extraire un module en service = le
retirer d'ici et brancher un client HTTP derrière sa façade `api.py`.
"""

from fastapi import APIRouter

from app.modules.analytics import router as analytics
from app.modules.cart import handlers as cart_handlers
from app.modules.cart import router as cart
from app.modules.catalog import handlers as catalog_handlers
from app.modules.catalog import router as catalog
from app.modules.geo import router as geo
from app.modules.media import router as media
from app.modules.notifications import handlers as notification_handlers
from app.modules.notifications import router as notifications
from app.modules.orders import handlers as order_handlers
from app.modules.orders import router as orders
from app.modules.payments import handlers as payment_handlers
from app.modules.payments import router as payments
from app.modules.reviews import router as reviews
from app.modules.users import router as users
from app.modules.vendors import handlers as vendor_handlers
from app.modules.vendors import router as vendors

ROUTERS: list[APIRouter] = [
    users.auth_router,
    users.users_router,
    vendors.router,
    geo.router,
    catalog.categories_router,
    catalog.products_router,
    reviews.router,
    cart.cart_router,
    cart.wishlist_router,
    orders.router,
    payments.router,
    notifications.router,
    analytics.router,
    media.router,
]

_registered = False


def register_event_handlers() -> None:
    global _registered
    if _registered:
        return
    for module in (
        vendor_handlers,
        catalog_handlers,
        cart_handlers,
        order_handlers,
        payment_handlers,
        notification_handlers,
    ):
        module.register()
    _registered = True


def import_models() -> None:
    """Importe tous les modèles pour peupler `Base.metadata` (Alembic, tests)."""
    from app.modules.cart import models as _cart  # noqa: F401
    from app.modules.catalog import models as _catalog  # noqa: F401
    from app.modules.geo import models as _geo  # noqa: F401
    from app.modules.media import models as _media  # noqa: F401
    from app.modules.notifications import models as _notifications  # noqa: F401
    from app.modules.orders import models as _orders  # noqa: F401
    from app.modules.payments import models as _payments  # noqa: F401
    from app.modules.reviews import models as _reviews  # noqa: F401
    from app.modules.users import models as _users  # noqa: F401
    from app.modules.vendors import models as _vendors  # noqa: F401
