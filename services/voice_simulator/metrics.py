"""Prometheus metrics for the voice simulator."""

from prometheus_client import Counter

# How many fake calls we played, split by scenario and direction (inbound/outbound).
simulated_calls_total = Counter(
    "simulated_calls_total",
    "Number of calls played by the voice simulator",
    ["scenario", "direction"],
)

# Dials we did NOT place because the same dial_idempotency_key was already used.
duplicate_dials_total = Counter(
    "simulated_duplicate_dials_total",
    "Outbound dial requests answered with an existing call (same idempotency key)",
)
