"""Request / response shapes for tenant tool permissions."""

from datetime import datetime

from pydantic import BaseModel, Field


class ToolPermissionOut(BaseModel):
    tool_name: str
    allowed: bool
    updated_at: datetime | None = None   # None = no row yet (which means denied)


class ToolPermissionChange(BaseModel):
    tool_name: str = Field(min_length=1, max_length=100)
    allowed: bool


class ToolPermissionsUpdate(BaseModel):
    permissions: list[ToolPermissionChange] = Field(min_length=1, max_length=50)
