import html
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Principal, get_principal
from app.core.config import settings
from app.core.database import get_session
from app.core.exceptions import NotFoundError
from app.core.rate_limit import rate_limit
from app.core.schemas import Message
from app.modules.payments.providers import PROVIDERS
from app.modules.payments.schemas import PaymentConfirm, PaymentInitiate, PaymentMethodOut, PaymentOut
from app.modules.payments.service import PaymentService

Session = Annotated[AsyncSession, Depends(get_session)]
CurrentUser = Annotated[Principal, Depends(get_principal)]

router = APIRouter(prefix="/payments", tags=["payments"])


@router.get("/methods", response_model=list[PaymentMethodOut])
async def list_methods():
    return [PaymentMethodOut.model_validate(p.info.__dict__) for p in PROVIDERS.values()]


@router.post(
    "",
    response_model=PaymentOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(rate_limit("payment-initiate", 10, 600))],
)
async def initiate_payment(data: PaymentInitiate, principal: CurrentUser, session: Session):
    return await PaymentService(session).initiate(data, principal)


# Limite stricte : empêche de deviner un OTP par force brute.
@router.post(
    "/{payment_id}/confirm",
    response_model=PaymentOut,
    dependencies=[Depends(rate_limit("payment-confirm", 5, 600))],
)
async def confirm_payment(payment_id: int, data: PaymentConfirm, principal: CurrentUser, session: Session):
    return await PaymentService(session).confirm(payment_id, data.otp, principal)


@router.get("/order/{order_id}", response_model=list[PaymentOut])
async def order_payments(order_id: int, principal: CurrentUser, session: Session):
    return await PaymentService(session).list_for_order(order_id, principal)


@router.get("/{payment_id}", response_model=PaymentOut)
async def get_payment(payment_id: int, principal: CurrentUser, session: Session):
    return await PaymentService(session).get(payment_id, principal)


@router.post("/webhooks/{provider}", response_model=Message)
async def payment_webhook(provider: str, request: Request, session: Session):
    """Callback opérateur : signature native (ex. Wave-Signature) ou HMAC-SHA256 LocalMarket (X-Signature)."""
    body = await request.body()
    headers = {k.lower(): v for k, v in request.headers.items()}
    await PaymentService(session).handle_provider_webhook(provider, headers, body)
    return Message(message="ok")


# --- Caisse Wave simulée (PAYMENT_MODE=sandbox uniquement) ---------------------
_WAVE_PAGE = """<!DOCTYPE html>
<html lang="fr"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Wave (simulation)</title>
<style>body{{font-family:system-ui,sans-serif;background:#1dc3ff;margin:0;display:flex;min-height:100vh;
align-items:center;justify-content:center}}main{{background:#fff;border-radius:16px;padding:24px;max-width:340px;
width:90%;text-align:center}}h1{{font-size:20px}}.amount{{font-size:32px;font-weight:700;margin:16px 0}}
button{{width:100%;padding:14px;border:0;border-radius:10px;font-size:16px;margin-top:10px;cursor:pointer}}
.pay{{background:#1dc3ff;color:#fff}}.cancel{{background:#eee}}small{{color:#777}}</style></head>
<body><main><h1>Wave &middot; simulation</h1><p>LocalMarket</p><div class="amount">{amount} F CFA</div>
<p><small>R&eacute;f. {reference}</small></p>{body}</main></body></html>"""


def _require_sandbox() -> None:
    if settings.PAYMENT_MODE != "sandbox":
        raise NotFoundError("Ressource introuvable")


@router.get("/sandbox/wave/{reference}", response_class=HTMLResponse, include_in_schema=False)
async def sandbox_wave_checkout(reference: str, session: Session):
    """Page qui imite l'application Wave : le front y redirige le client (`redirectUrl`)."""
    _require_sandbox()
    payment = await PaymentService(session).get_by_reference(reference)
    if payment.status == "awaiting_confirmation":
        action = html.escape(f"{settings.API_V1_PREFIX}/payments/sandbox/wave/{reference}")
        body = (
            f'<form method="post" action="{action}?outcome=succeeded"><button class="pay">Payer</button></form>'
            f'<form method="post" action="{action}?outcome=cancelled"><button class="cancel">Annuler</button></form>'
        )
    else:
        body = f"<p>Ce paiement est d&eacute;j&agrave; trait&eacute; ({html.escape(payment.status)}).</p>"
    page = _WAVE_PAGE.format(
        amount=f"{payment.amount:,}".replace(",", " "), reference=html.escape(reference), body=body
    )
    return HTMLResponse(page)


@router.post("/sandbox/wave/{reference}", include_in_schema=False)
async def sandbox_wave_complete(
    reference: str, session: Session, outcome: Literal["succeeded", "cancelled"] = "succeeded"
):
    """Simule la fin du parcours Wave : notification (comme le webhook) puis retour vers le front."""
    _require_sandbox()
    service = PaymentService(session)
    payment = await service.get_by_reference(reference)
    if outcome == "succeeded":
        await service.handle_webhook(reference, "succeeded", payment.provider_reference, None)
    else:
        await service.handle_webhook(reference, "failed", payment.provider_reference, "Paiement Wave annulé")
    # Selon le statut RÉEL : « Annuler » dans un vieil onglet ne doit pas annoncer un échec si c'est payé.
    payment = await service.get_by_reference(reference)
    result = "success" if payment.status == "succeeded" else "error"
    return RedirectResponse(
        f"{settings.FRONTEND_URL}/orders/{payment.order_id}?payment={result}", status_code=status.HTTP_303_SEE_OTHER
    )
