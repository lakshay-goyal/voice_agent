"""
Public endpoint for received e-mail: POST /webhooks/email.

Security: the sender signs the RAW body with our shared secret
(header `X-Email-Signature: sha256=<hex>`). We check the signature on the exact bytes
we received, BEFORE parsing. The tenant comes from the mailbox mapping, never from a
tenant id in the body. A mail vendor's own payload needs a small adapter in front.
"""

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from pydantic import ValidationError

from services.api_service.dependencies import get_database, get_settings_from_app
from services.api_service.email_webhooks.metrics import EMAIL_WEBHOOKS_RECEIVED
from services.api_service.email_webhooks.schemas import EmailWebhook
from services.api_service.email_webhooks.service import EmailWebhookService, UnknownMailboxError
from shared.config import Settings
from shared.database.connection import Database
from shared.security.signatures import signature_is_valid

router = APIRouter(prefix="/webhooks", tags=["webhooks"])


@router.post("/email", status_code=status.HTTP_202_ACCEPTED)
async def receive_email_webhook(
    request: Request,
    x_email_signature: str = Header(default=""),
    database: Database = Depends(get_database),
    settings: Settings = Depends(get_settings_from_app),
) -> dict:
    raw_body = await request.body()
    if not signature_is_valid(raw_body, x_email_signature, settings.email_webhook_secret):
        EMAIL_WEBHOOKS_RECEIVED.labels("bad_signature").inc()
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid signature")

    try:
        webhook = EmailWebhook.model_validate_json(raw_body)
    except ValidationError:
        # The details would repeat the sender's address and text, so they are not returned.
        EMAIL_WEBHOOKS_RECEIVED.labels("invalid").inc()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Body is not a valid e-mail webhook"
        ) from None

    try:
        await EmailWebhookService(database, settings).handle(webhook)
    except UnknownMailboxError:
        EMAIL_WEBHOOKS_RECEIVED.labels("unknown_mailbox").inc()
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Unknown mailbox") from None

    # Duplicates get the same answer: the sender may stop retrying, we did nothing twice.
    return {"accepted": True}
