"""
Pydantic models for the Alertmanager webhook body (version "4").

Docs: https://prometheus.io/docs/alerting/latest/configuration/#webhook_config
Unknown fields are ignored so a newer Alertmanager does not break us.
"""

from pydantic import BaseModel, ConfigDict, Field


class AlertmanagerAlert(BaseModel):
    """One alert inside the webhook. `fingerprint` + `startsAt` identify one firing."""

    model_config = ConfigDict(extra="ignore")

    status: str                                  # "firing" | "resolved"
    labels: dict[str, str] = Field(default_factory=dict)
    annotations: dict[str, str] = Field(default_factory=dict)
    startsAt: str = ""
    endsAt: str = ""
    generatorURL: str = ""
    fingerprint: str = ""


class AlertmanagerWebhookPayload(BaseModel):
    """The whole webhook body. Alertmanager groups several alerts in one request."""

    model_config = ConfigDict(extra="ignore")

    version: str = "4"
    status: str = ""
    receiver: str = ""
    groupKey: str = ""
    alerts: list[AlertmanagerAlert] = Field(default_factory=list)
