"""Pydantic response models for the artifacts API."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel


class CallArtifactOut(BaseModel):
    """A reference to one stored file of a call (download it with /api/artifacts/{id}/download)."""

    id: UUID
    call_id: UUID
    kind: str
    storage_key: str
    content_type: str
    size_bytes: int
    created_at: datetime
