"""
Public endpoint the payment provider calls: POST /webhooks/payments.

Security: the body must be signed with PAYMENT_WEBHOOK_SECRET
(header "X-Payment-Signature: sha256=<hex>"). We verify the signature on the
RAW bytes before parsing, so a forged or modified body is rejected.
Response: 202 {"accepted": true, "outcome": ...} after the transaction committed.
"""

import json

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from pydantic import ValidationError

from services.api_service.dependencies import get_database, get_settings_from_app
from services.api_service.payments.metrics import API_PAYMENT_WEBHOOKS
from services.api_service.payments.schemas import PaymentWebhook
from services.api_service.payments.service import PaymentWebhookHandler, UnknownPaymentAccountError
from shared.config import Settings
from shared.database.connection import Database
from shared.security.signatures import signature_is_valid

router = APIRouter(prefix="/webhooks", tags=["payment-webhooks"])


@router.post("/payments", status_code=status.HTTP_202_ACCEPTED)
async def receive_payment_webhook(
    request: Request,
    x_payment_signature: str = Header(default=""),
    database: Database = Depends(get_database),
    settings: Settings = Depends(get_settings_from_app),
):
    raw_body = await request.body()
    if not signature_is_valid(raw_body, x_payment_signature, settings.payment_webhook_secret):
        API_PAYMENT_WEBHOOKS.labels("bad_signature").inc()
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid payment signature")

    try:
        raw_payload = json.loads(raw_body)
        webhook = PaymentWebhook.model_validate(raw_payload)
    except (json.JSONDecodeError, ValidationError):
        API_PAYMENT_WEBHOOKS.labels("invalid").inc()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid payment webhook body")

    handler = PaymentWebhookHandler(database, settings)
    try:
        result = await handler.handle(webhook, raw_payload)
    except UnknownPaymentAccountError:
        # Never fall back to a default tenant.
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Unknown payment account")

    return {"accepted": True, "outcome": result.outcome}
