"""
Business logic for scheduling outbound calls from the API.

The real rule ("insert job + save call_job.scheduled event in one
transaction") lives in the shared APPLICATION SCHEDULING INTERFACE
(`shared/scheduling/call_scheduler.py`), so the API, the schedule_callback
tool and the workflow engine all schedule calls the same way.
"""

from shared.scheduling import CallJobRequest, schedule_call_job

__all__ = ["CallJobRequest", "schedule_call_job"]
