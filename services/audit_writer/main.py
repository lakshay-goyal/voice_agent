"""Start the audit writer worker:  python -m services.audit_writer.main"""

from shared.worker_runner import run_worker

from services.audit_writer.consumer import AuditWriterConsumer

if __name__ == "__main__":
    run_worker(lambda database, event_bus, settings: AuditWriterConsumer(database, event_bus, settings))
