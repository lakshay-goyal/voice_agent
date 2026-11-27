"""Start the scheduler ("Cloud Scheduler"):  python -m services.scheduler.main"""

from shared.worker_runner import run_worker

from services.scheduler.runner import create_scheduler

if __name__ == "__main__":
    run_worker(create_scheduler)
