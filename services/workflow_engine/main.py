"""Start the workflow engine:  python -m services.workflow_engine.main"""

from shared.worker_runner import run_worker

from services.workflow_engine.consumer import WorkflowEngineConsumer

if __name__ == "__main__":
    run_worker(lambda database, event_bus, settings: WorkflowEngineConsumer(database, event_bus, settings))
