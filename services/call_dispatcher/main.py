"""
Start the call dispatcher:   python -m services.call_dispatcher.main

It listens on port 8080 for:
    POST /tasks/dial-call-job        (task queue)
    POST /jobs/recover-stuck-jobs    (scheduler)
    POST /jobs/reconcile-dials       (scheduler)
    POST /jobs/reconcile-calls       (scheduler)
"""

from shared.worker_runner import run_worker
from services.call_dispatcher.worker import create_call_dispatcher

if __name__ == "__main__":
    run_worker(create_call_dispatcher)
