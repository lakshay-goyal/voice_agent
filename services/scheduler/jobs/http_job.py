"""
HttpTriggerJob - a "Scheduled HTTP" job (diagram: Cloud Scheduler -> service).

Real Cloud Scheduler does not run code itself: it calls an HTTP endpoint of
the service that owns the work. We do the same. The call dispatcher and the
billing service own their repair jobs (they know their own tables and
providers); the scheduler only says "now, please" by POSTing to them with
the shared `X-Internal-Token`.
"""

from shared.telemetry import get_logger, get_tracer

from services.scheduler.jobs.base import JobContext, ScheduledJob

logger = get_logger(__name__)
tracer = get_tracer(__name__)

HTTP_TIMEOUT_SECONDS = 30.0
MAX_RESPONSE_CHARS_KEPT = 2000  # we store the response in scheduled_job_runs.details


class HttpJobFailedError(Exception):
    """The target service answered with an error status."""


class HttpTriggerJob(ScheduledJob):
    """Invoke another service's internal HTTP endpoint on a schedule."""

    kind = "http"

    def __init__(
        self, name: str, interval_seconds: int, url: str, description: str, body: dict | None = None
    ):
        self.name = name
        self.interval_seconds = interval_seconds
        self.url = url
        self.description = description
        self.body = body if body is not None else {}

    async def run(self, context: JobContext) -> dict:
        with tracer.start_as_current_span("scheduler.http_trigger") as span:
            span.set_attribute("scheduler.job_name", self.name)
            span.set_attribute("http.url", self.url)
            response = await context.http_client.post(
                self.url,
                json=self.body,
                headers={"X-Internal-Token": context.settings.internal_api_token},
                timeout=HTTP_TIMEOUT_SECONDS,
            )
            span.set_attribute("http.status_code", response.status_code)

        if response.status_code >= 400:
            raise HttpJobFailedError(f"{self.url} answered {response.status_code}: {response.text[:300]}")

        return {"url": self.url, "status_code": response.status_code, "response": _readable_body(response)}


def _readable_body(response) -> object:
    """The JSON answer if there is one (kept small), otherwise a short text."""
    try:
        answer = response.json()
    except ValueError:
        return response.text[:MAX_RESPONSE_CHARS_KEPT]
    if len(str(answer)) > MAX_RESPONSE_CHARS_KEPT:
        return {"truncated": True, "preview": str(answer)[:MAX_RESPONSE_CHARS_KEPT]}
    return answer
