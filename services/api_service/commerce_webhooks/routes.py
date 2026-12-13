"""
Public endpoint the commerce store calls: POST /webhooks/commerce.

Security: the store signs the RAW body with our shared secret
(header `X-Commerce-Signature: sha256=<hex>`). We check the signature on the
exact bytes we received, BEFORE parsing, so a forged or modified body is
rejected with 401. The tenant comes from the store id mapping, never from the body.
"""

import json

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from pydantic import ValidationError

from services.api_service.commerce_webhooks.metrics import COMMERCE_WEBHOOKS_RECEIVED
from services.api_service.commerce_webhooks.normalizer import InvalidCommerceWebhookError
from services.api_service.commerce_webhooks.schemas import CommerceWebhook
from services.api_service.commerce_webhooks.service import CommerceWebhookService, UnknownStoreError
from services.api_service.dependencies import get_database, get_settings_from_app
from shared.config import Settings
from shared.database.connection import Database
from shared.security.signatures import signature_is_valid

router = APIRouter(prefix="/webhooks", tags=["webhooks"])


@router.post("/commerce", status_code=status.HTTP_202_ACCEPTED)
async def receive_commerce_webhook(
    request: Request,
    x_commerce_signature: str = Header(default=""),
    database: Database = Depends(get_database),
    settings: Settings = Depends(get_settings_from_app),
) -> dict:
    raw_body = await request.body()
    if not signature_is_valid(raw_body, x_commerce_signature, settings.commerce_webhook_secret):
        COMMERCE_WEBHOOKS_RECEIVED.labels("unknown", "bad_signature").inc()
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid signature")

    try:
        raw_payload = json.loads(raw_body)
        webhook = CommerceWebhook.model_validate(raw_payload)
    except (json.JSONDecodeError, UnicodeDecodeError, ValidationError):
        COMMERCE_WEBHOOKS_RECEIVED.labels("unknown", "invalid").inc()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Body is not a valid commerce webhook"
        )

    service = CommerceWebhookService(database, settings)
    try:
        await service.handle(webhook, raw_payload)
    except InvalidCommerceWebhookError as error:
        COMMERCE_WEBHOOKS_RECEIVED.labels("unknown", "invalid").inc()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(error))
    except UnknownStoreError:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Unknown store")

    # Duplicates get the same answer: the store may stop retrying, we did nothing twice.
    return {"accepted": True}
