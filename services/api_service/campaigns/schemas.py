"""Request / response shapes for campaigns ("call these customers about X")."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field, model_validator


class CampaignCreate(BaseModel):
    """Validate the audience and agent setup for a batch of outbound calls."""

    name: str = Field(min_length=1, max_length=200)
    reason: str = Field(min_length=1, description="What the agent calls about, e.g. 'Spring sale reminder'")
    agent_config_id: UUID | None = Field(default=None, description="Empty = the tenant's default config")
    start_at: datetime | None = Field(default=None, description="Empty = start now")
    customer_ids: list[UUID] = Field(default_factory=list)
    all_customers: bool = Field(default=False, description="true = every customer of the tenant")

    @model_validator(mode="after")
    def audience_must_be_given(self) -> "CampaignCreate":
        if not self.all_customers and not self.customer_ids:
            raise ValueError("Send customer_ids or set all_customers to true")
        if self.all_customers and self.customer_ids:
            raise ValueError("Send either customer_ids or all_customers, not both")
        return self


class CampaignOut(BaseModel):
    """Return a campaign's configuration, launch state, and scheduling totals."""

    id: UUID
    tenant_id: UUID
    name: str
    agent_config_id: UUID | None
    reason: str
    start_at: datetime
    status: str
    created_at: datetime
    launched_at: datetime | None
    audience_size: int = 0
    scheduled_jobs: int = 0


class CampaignAudienceMember(BaseModel):
    """Show one customer's progress through a campaign and its call job."""

    customer_id: UUID
    full_name: str
    status: str
    call_job_id: UUID | None
    call_job_status: str | None
    call_id: UUID | None


class CampaignDetail(CampaignOut):
    """Include individual audience progress alongside the campaign summary."""

    audience: list[CampaignAudienceMember]
