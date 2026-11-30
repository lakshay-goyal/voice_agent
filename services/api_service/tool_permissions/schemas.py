"""Request / response shapes for tenant tool permissions."""

from datetime import datetime

from pydantic import BaseModel, Field


class ToolPermissionOut(BaseModel):
    """Show whether a tenant may use one tool and when that choice changed."""

    tool_name: str
    allowed: bool
    updated_at: datetime | None = None  # None = no row yet (which means denied)


class ToolPermissionChange(BaseModel):
    """Validate the requested access setting for one named tool."""

    tool_name: str = Field(min_length=1, max_length=100)
    allowed: bool


class ToolPermissionsUpdate(BaseModel):
    """Validate a batch of tool access changes submitted by a tenant."""

    permissions: list[ToolPermissionChange] = Field(min_length=1, max_length=50)
