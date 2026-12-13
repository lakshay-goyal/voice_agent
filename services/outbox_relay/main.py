"""
Start the outbox relay:   python -m services.outbox_relay.main
"""

from shared.worker_runner import run_worker
from services.outbox_relay.relay import create_outbox_relay

if __name__ == "__main__":
    run_worker(create_outbox_relay)
