"""Traduit les événements de domaine en notifications (in-app + e-mail/SMS)."""

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.events import DomainEvent, bus
from app.modules.catalog import events as catalog_events
from app.modules.notifications.channels import email_channel
from app.modules.notifications.service import NotificationService
from app.modules.orders import events as order_events
from app.modules.payments import events as payment_events
from app.modules.reviews import events as review_events
from app.modules.users import api as users_api
from app.modules.users import events as user_events
from app.modules.vendors import api as vendors_api
from app.modules.vendors import events as vendor_events

STATUS_MESSAGES = {
    "confirmed": ("order_confirmed", "Commande confirmée", "Votre commande {n} est confirmée."),
    "processing": ("order_processing", "Commande en préparation", "Votre commande {n} est en cours de préparation."),
    "shipped": ("order_shipped", "Commande expédiée", "Votre commande {n} est en route."),
    "delivered": ("order_delivered", "Commande livrée", "Votre commande {n} a été livrée. Bon appétit !"),
    "cancelled": ("order_cancelled", "Commande annulée", "Votre commande {n} a été annulée."),
    "refunded": ("order_refunded", "Commande remboursée", "Votre commande {n} a été remboursée."),
}


def fcfa(amount: int) -> str:
    return f"{amount:,} FCFA".replace(",", " ")


async def _vendor_user_ids(session: AsyncSession, vendor_ids: list[int]) -> list[int]:
    summaries = await vendors_api.get_vendor_summaries(session, set(vendor_ids))
    return [s.user_id for s in summaries.values()]


async def on_user_registered(event: DomainEvent, session: AsyncSession) -> None:
    p = event.payload
    NotificationService(session).push(
        p["user_id"],
        "welcome",
        "Bienvenue sur LocalMarket",
        f"Bonjour {p['first_name']}, ravi de vous compter parmi nous !",
    )
    await email_channel.send(p["email"], "Bienvenue sur LocalMarket", "Votre compte est prêt.")


async def on_password_reset(event: DomainEvent, session: AsyncSession) -> None:
    p = event.payload
    await email_channel.send(
        p["email"],
        "Réinitialisation de votre mot de passe",
        f"Bonjour {p['first_name']},\n\nPour choisir un nouveau mot de passe, ouvrez ce lien "
        f"(valable 30 minutes) :\n{p['reset_url']}\n\nSi vous n'êtes pas à l'origine de cette demande, "
        "ignorez ce message.",
    )


async def on_vendor_applied(event: DomainEvent, session: AsyncSession) -> None:
    service = NotificationService(session)
    for admin_id in await users_api.get_admin_ids(session):
        service.push(
            admin_id,
            "vendor_application",
            "Nouvelle candidature vendeur",
            f"{event.payload['shop_name']} souhaite vendre sur LocalMarket.",
            link="/admin/vendors",
        )


async def on_vendor_decision(event: DomainEvent, session: AsyncSession) -> None:
    p = event.payload
    messages = {
        vendor_events.VENDOR_APPROVED: (
            "vendor_approved",
            "Boutique validée",
            "Votre boutique est en ligne, vous pouvez publier vos produits.",
        ),
        vendor_events.VENDOR_REJECTED: (
            "vendor_rejected",
            "Candidature refusée",
            f"Motif : {p.get('reason') or 'non précisé'}",
        ),
        vendor_events.VENDOR_SUSPENDED: (
            "vendor_suspended",
            "Boutique suspendue",
            f"Motif : {p.get('reason') or 'non précisé'}",
        ),
        vendor_events.VENDOR_REACTIVATED: (
            "vendor_reactivated",
            "Boutique réactivée",
            "Votre boutique est de nouveau en ligne.",
        ),
    }
    type_, title, message = messages[event.name]
    NotificationService(session).push(p["user_id"], type_, title, message, link="/vendor-dashboard")


async def on_order_placed(event: DomainEvent, session: AsyncSession) -> None:
    p = event.payload
    service = NotificationService(session)
    service.push(
        p["user_id"],
        "order_placed",
        "Commande enregistrée",
        f"Votre commande {p['order_number']} de {fcfa(p['total'])} est enregistrée.",
        link=f"/orders/{p['order_id']}",
        data={"orderId": p["order_id"]},
    )
    for user_id in await _vendor_user_ids(session, p["vendor_ids"]):
        service.push(
            user_id,
            "new_order",
            "Nouvelle commande",
            f"Vous avez reçu la commande {p['order_number']}.",
            link="/vendor-dashboard/orders",
            data={"orderId": p["order_id"]},
        )


async def on_order_status_changed(event: DomainEvent, session: AsyncSession) -> None:
    p = event.payload
    template = STATUS_MESSAGES.get(p["status"])
    if template is None:
        return
    type_, title, message = template
    NotificationService(session).push(
        p["user_id"],
        type_,
        title,
        message.format(n=p["order_number"]),
        link=f"/orders/{p['order_id']}",
        data={"orderId": p["order_id"]},
    )
    if p["status"] == "cancelled":
        for user_id in await _vendor_user_ids(session, p["vendor_ids"]):
            NotificationService(session).push(
                user_id,
                "order_cancelled",
                "Commande annulée",
                f"La commande {p['order_number']} a été annulée.",
                link="/vendor-dashboard/orders",
            )


SUB_MESSAGES = {
    "shipped": ("parcel_shipped", "Colis expédié", "Le colis de {shop} (commande {n}) est en route."),
    "delivered": ("parcel_delivered", "Colis livré", "Le colis de {shop} (commande {n}) a été livré."),
    "cancelled": ("parcel_cancelled", "Article(s) annulé(s)", "{shop} a annulé sa partie de la commande {n}."),
}


async def on_vendor_order_status_changed(event: DomainEvent, session: AsyncSession) -> None:
    """Commande multi-boutiques : le client suit chaque colis ; l'admin est alerté des remboursements partiels."""
    p = event.payload
    vendor = await vendors_api.get_vendor(session, p["vendor_id"])
    shop = vendor.shop_name if vendor else "Une boutique"
    service = NotificationService(session)
    template = SUB_MESSAGES.get(p["status"])
    if template and p["is_partial"] and not p.get("by_customer"):
        type_, title, message = template
        service.push(
            p["user_id"],
            type_,
            title,
            message.format(shop=shop, n=p["order_number"]),
            link=f"/orders/{p['order_id']}",
            data={"orderId": p["order_id"]},
        )
    if p["status"] == "cancelled" and not p.get("by_customer") and p.get("refund_due"):
        for admin_id in await users_api.get_admin_ids(session):
            service.push(
                admin_id,
                "refund_due",
                "Remboursement partiel à effectuer",
                f"{shop} a annulé sa partie de la commande {p['order_number']} déjà payée : "
                f"{fcfa(p['amount'])} à rembourser au client.",
                link="/admin/orders",
                data={"orderId": p["order_id"]},
            )


async def on_payout_created(event: DomainEvent, session: AsyncSession) -> None:
    p = event.payload
    vendor = await vendors_api.get_vendor(session, p["vendor_id"])
    if vendor:
        NotificationService(session).push(
            vendor.user_id,
            "payout",
            "Reversement effectué",
            f"{fcfa(p['amount'])} vous ont été reversés pour {p['orders_count']} commande(s) "
            f"(réf. {p['reference']}).",
            link="/vendor-dashboard/earnings",
        )


async def on_payment_succeeded(event: DomainEvent, session: AsyncSession) -> None:
    p = event.payload
    NotificationService(session).push(
        p["user_id"],
        "payment_succeeded",
        "Paiement reçu",
        f"Nous avons bien reçu votre paiement de {fcfa(p['amount'])}.",
        link=f"/orders/{p['order_id']}",
        data={"orderId": p["order_id"]},
    )


async def on_payment_failed(event: DomainEvent, session: AsyncSession) -> None:
    p = event.payload
    NotificationService(session).push(
        p["user_id"],
        "payment_failed",
        "Échec du paiement",
        f"Le paiement n'a pas abouti : {p.get('reason') or 'raison inconnue'}.",
        link=f"/orders/{p['order_id']}",
        data={"orderId": p["order_id"]},
    )


async def on_low_stock(event: DomainEvent, session: AsyncSession) -> None:
    p = event.payload
    vendor = await vendors_api.get_vendor(session, p["vendor_id"])
    if vendor:
        NotificationService(session).push(
            vendor.user_id,
            "low_stock",
            "Stock bas",
            f"Il reste {p['stock']} unité(s) de « {p['name']} ».",
            link="/vendor-dashboard/products",
            data={"productId": p["product_id"]},
        )


async def on_review_created(event: DomainEvent, session: AsyncSession) -> None:
    p = event.payload
    vendor = await vendors_api.get_vendor(session, p["vendor_id"])
    if vendor:
        NotificationService(session).push(
            vendor.user_id,
            "new_review",
            "Nouvel avis",
            f"Un client a noté l'un de vos produits {p['rating']}/5.",
            link=f"/products/{p['product_id']}",
        )


def register() -> None:
    bus.subscribe(user_events.USER_REGISTERED)(on_user_registered)
    bus.subscribe(user_events.PASSWORD_RESET_REQUESTED)(on_password_reset)
    bus.subscribe(vendor_events.VENDOR_APPLIED)(on_vendor_applied)
    for name in (
        vendor_events.VENDOR_APPROVED,
        vendor_events.VENDOR_REJECTED,
        vendor_events.VENDOR_SUSPENDED,
        vendor_events.VENDOR_REACTIVATED,
    ):
        bus.subscribe(name)(on_vendor_decision)
    bus.subscribe(order_events.ORDER_PLACED)(on_order_placed)
    bus.subscribe(order_events.ORDER_STATUS_CHANGED)(on_order_status_changed)
    bus.subscribe(order_events.VENDOR_ORDER_STATUS_CHANGED)(on_vendor_order_status_changed)
    bus.subscribe(order_events.PAYOUT_CREATED)(on_payout_created)
    bus.subscribe(payment_events.PAYMENT_SUCCEEDED)(on_payment_succeeded)
    bus.subscribe(payment_events.PAYMENT_FAILED)(on_payment_failed)
    bus.subscribe(catalog_events.LOW_STOCK)(on_low_stock)
    bus.subscribe(review_events.REVIEW_CREATED)(on_review_created)
