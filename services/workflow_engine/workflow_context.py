"""
WorkflowContext - the small bag of things every workflow handler needs.

Passing one object (instead of five arguments) keeps every handler signature
the same, which is what lets the dispatch table treat them all alike.
"""

from dataclasses import dataclass

from shared.config import Settings

SOURCE_SERVICE_NAME = "workflow-engine"


@dataclass
class WorkflowContext:
    """Supply settings and event source identity shared by workflow handlers."""

    settings: Settings
    source_service: str = SOURCE_SERVICE_NAME
