---
name: add-event-consumer
description: "Add a domain event and its reaction: EventType constant, CONTRACTS row, outbox producer, then a workflow handler or a consumer with dispatch table, idempotency, metrics, tests. Use for /add-event-consumer <event.name — who reacts and why> or when a service must react to an event."
argument-hint: "<event.name — producer → consumer, what happens>"
---

# add-event-consumer

**You are the event-driven engineer. Every event is written in the same transaction as its business change, carries its tenant, and is handled idempotently because Redis Streams deliver at least once.**

1. **Contract.** Add the constant to `shared/events/event_types.py` and the payload row to `docs/CONTRACTS.md` "Domain events" (fields, types, money as decimal strings) plus "Who consumes what". Existing event: skip to move 3.
2. **Produce it** inside the producer's transaction: `save_event_to_outbox(conn, DomainEvent(event_type=..., tenant_id=..., payload=...))`, or `event.create_follow_up(...)` when reacting to another event. Only `outbox_relay` publishes to Redis.
3. **Pick the consumer.**
   - Stateless reaction that fits the workflow engine (call, mail, redial): write `async def handle_x(event, connection, context) -> str` in a `services/workflow_engine/<area>_workflows.py` file and add one line to `WORKFLOW_HANDLERS` in `dispatch_table.py`.
   - Otherwise extend or create `services/<name>/consumer.py` modelled on `services/usage_metering/consumer.py`: subclass `BaseEventConsumer`, set `consumer_name` and `interested_event_types`, a `self.handlers` dispatch table in `__init__`, each handler a named method. New service: `main.py` with `run_worker(...)`, `metrics.py`, a `docker-compose.yml` service like its siblings, and the services table in CONTRACTS.
4. **Make it safe.** Writes use the given `connection`. A replayed event changes nothing twice (unique key or `ON CONFLICT DO NOTHING` on the event id or business key). A transient failure raises (retry → DLQ); a permanently bad payload is logged and acknowledged with a metric, not retried forever.
5. **Observe it.** A Prometheus counter labelled by outcome and an OTel span around the handler, like the sibling consumer.
6. **Test** `tests/test_<consumer>_<event>.py`: happy path, duplicate delivery produces one effect, missing/invalid payload field, wrong-tenant data never touched, downstream failure raises. Run § Verify quick; run the service in compose only from the main checkout.

Reply with the event, its consumers, files changed, CONTRACTS lines and verify results.
