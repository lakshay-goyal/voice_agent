"""Start the task queue worker ("Cloud Tasks"):  python -m services.task_queue.main"""

from shared.worker_runner import run_worker

from services.task_queue.worker import create_task_queue_worker

if __name__ == "__main__":
    run_worker(create_task_queue_worker)
