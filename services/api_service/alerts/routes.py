"""
POST /webhooks/alertmanager - where Alertmanager sends firing alerts.

Auth: `Authorization: Bearer <INTERNAL_API_TOKEN>` (set in infra/alertmanager/alertmanager.yml),
checked by `require_internal_token`. The route is thin: validate, hand over, return 200.
"""

from fastapi import APIRouter, Depends

from services.api_service.alerts.schemas import AlertmanagerWebhookPayload
from services.api_service.alerts.service import AlertmanagerWebhookHandler
from services.api_service.dependencies import get_database
from shared.database.connection import Database
from shared.security.internal_auth import require_internal_token

router = APIRouter(prefix="/webhooks", tags=["alerts"])


@router.post("/alertmanager", dependencies=[Depends(require_internal_token)])
async def receive_alertmanager_webhook(
    payload: AlertmanagerWebhookPayload,
    database: Database = Depends(get_database),
) -> dict:
    handler = AlertmanagerWebhookHandler(database)
    return await handler.handle(payload)
