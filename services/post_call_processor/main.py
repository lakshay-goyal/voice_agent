"""Start the post-call processor worker:  python -m services.post_call_processor.main"""

from shared.worker_runner import run_worker

from services.post_call_processor.consumer import PostCallProcessorConsumer

if __name__ == "__main__":
    run_worker(lambda database, event_bus, settings: PostCallProcessorConsumer(database, event_bus, settings))
