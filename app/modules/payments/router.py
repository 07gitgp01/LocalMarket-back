from typing import Annotated

from fastapi import APIRouter, Depends, Header, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Principal, get_principal
from app.core.database import get_session
from app.core.rate_limit import rate_limit
from app.core.schemas import Message
from app.modules.payments.providers import PROVIDERS
from app.modules.payments.schemas import PaymentConfirm, PaymentInitiate, PaymentMethodOut, PaymentOut, WebhookIn
from app.modules.payments.service import PaymentService, verify_signature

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
async def payment_webhook(
    provider: str,
    request: Request,
    session: Session,
    x_signature: Annotated[str | None, Header()] = None,
):
    """Callback opérateur. Corps signé HMAC-SHA256 (en-tête X-Signature)."""
    body = await request.body()
    verify_signature(body, x_signature)
    data = WebhookIn.model_validate_json(body)
    await PaymentService(session).handle_webhook(data.reference, data.status, data.provider_reference, data.reason)
    return Message(message="ok")
