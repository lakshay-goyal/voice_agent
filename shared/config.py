"""
Settings for every service.

Values are read from environment variables (or the .env file).
Example: DATABASE_URL in the environment fills `database_url` below.
"""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Load validated service configuration from environment variables and defaults."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # --- general ---
    service_name: str = "voice-agent"
    log_level: str = "INFO"

    # --- infrastructure ---
    database_url: str = "postgresql://voice:voice@localhost:5440/voice_agent"
    redis_url: str = "redis://localhost:6390/0"
    event_stream_name: str = "domain-events"
    dead_letter_stream_name: str = "domain-events-dlq"

    # --- telemetry ---
    telemetry_enabled: bool = True
    otel_exporter_endpoint: str = "http://localhost:4317"
    metrics_port: int = 9100  # workers expose Prometheus metrics here

    # --- security ---
    admin_api_key: str = "change-me-admin-key"
    vapi_webhook_secret: str = "change-me-webhook-secret"

    # --- service URLs ---
    api_base_url: str = "http://localhost:8010"
    simulator_url: str = "http://localhost:8100"
    public_webhook_url: str = "http://localhost:8010"

    # --- voice provider ("simulator" or "vapi") ---
    voice_provider: str = "simulator"
    vapi_api_key: str = ""
    vapi_phone_number_id: str = ""
    vapi_base_url: str = "https://api.vapi.ai"

    # --- notifications ("console" or "smtp") ---
    notification_provider: str = "console"
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_from_email: str = "agent@example.com"
    support_team_email: str = "support@example.com"

    # --- worker tuning ---
    dispatcher_poll_seconds: float = 5.0
    max_call_attempts: int = 3
    stuck_job_minutes: int = 5
    outbox_poll_seconds: float = 1.0
    consumer_max_retries: int = 3

    # --- pricing used by usage metering (USD) ---
    # Fallback only: the real prices live in the `rate_cards` table (per tenant).
    price_per_voice_minute: float = 0.05
    price_per_tool_call: float = 0.001

    # --- every worker also serves /health/live + /health/ready (and optional job routes) here ---
    http_port: int = 8080

    # --- internal service URLs (used for "scheduled HTTP" calls) ---
    call_dispatcher_url: str = "http://localhost:8121"
    billing_url: str = "http://localhost:8122"
    # Shared token that internal callers (scheduler, task queue) send as X-Internal-Token
    internal_api_token: str = "change-me-internal-token"

    # --- event bus ("redis_streams"; a Google Pub/Sub adapter is optional) ---
    event_bus_provider: str = "redis_streams"
    pubsub_project_id: str = ""  # only for EVENT_BUS_PROVIDER=pubsub

    # --- task queue = local "Cloud Tasks" ("redis") ---
    task_queue_provider: str = "redis"
    task_queue_key: str = "task-queue"
    task_delivery_max_attempts: int = 5
    task_poll_seconds: float = 1.0

    # --- live path: agent config cache ---
    config_cache_seconds: float = 30.0

    # --- commerce / CRM ("mock" = our local commerce-mock service) ---
    commerce_provider: str = "mock"
    commerce_base_url: str = "http://localhost:8130"
    commerce_webhook_secret: str = "change-me-commerce-secret"

    # --- payments ("fake" = local fake provider, no account needed) ---
    payment_provider: str = "fake"
    payment_webhook_secret: str = "change-me-payment-secret"
    billing_currency: str = "USD"
    # The fake provider declines any charge above this amount (to demo payment.failed)
    payment_fake_failure_limit: float = 1000.0

    # --- SMS ("console" prints, "fake" stores in memory for tests) ---
    sms_provider: str = "console"

    # --- storage ("local" filesystem, "minio" S3-compatible, "gcs" optional) ---
    storage_provider: str = "local"
    storage_local_root: str = "/tmp/voice-agent-storage"
    storage_bucket: str = "voice-agent"
    minio_endpoint: str = "localhost:9010"
    minio_access_key: str = "voiceagent"
    minio_secret_key: str = "voiceagent-secret"
    minio_secure: bool = False

    # --- embeddings for RAG ("hashing" = local, no account needed) ---
    embedding_provider: str = "hashing"
    embedding_dimensions: int = 384  # must match knowledge_chunks.embedding vector(384)

    # --- real provider adapters (run locally against official mocks / emulators) ---
    # Stripe (payments): stripe-mock locally, https://api.stripe.com in production
    stripe_api_base: str = "http://localhost:12111"
    stripe_api_key: str = "sk_test_local"
    # Twilio (SMS): sms-gateway-mock locally, https://api.twilio.com in production
    twilio_api_base: str = "http://localhost:8150"
    twilio_account_sid: str = "AClocaltest"
    twilio_auth_token: str = "local-twilio-token"
    twilio_from_number: str = "+15550009999"
    # OpenAI-compatible embeddings: our local embedding-service, or api.openai.com
    openai_base_url: str = "http://localhost:8140/v1"
    openai_api_key: str = ""
    embedding_model: str = "sentence-transformers/all-MiniLM-L6-v2"
    # Google Cloud adapters (emulators locally: docker compose --profile emulators)
    gcs_endpoint_url: str = ""  # e.g. http://localhost:4443 for fake-gcs-server
    gcs_project_id: str = ""  # empty = take it from the Google credentials (emulator: any name)
    pubsub_emulator_host: str = ""  # e.g. localhost:8085

    # --- call recordings copied into storage ---
    recording_allowed_hosts: str = "voice-simulator,localhost,storage.vapi.ai"  # comma separated
    recording_max_bytes: int = 20_000_000

    # --- no-answer redial policy (workflow engine) ---
    max_no_answer_redials: int = 2
    no_answer_redial_delay_seconds: int = 300

    # --- post-call processing (services/post_call_processor) ---
    # Intent / resolution / summary: "keyword" local rules, or "llm" with keyword fallback
    call_analyzer_provider: str = "keyword"
    # Unresolved call -> one automatic callback this many seconds later
    post_call_callback_delay_seconds: int = 3600
    # Where the call outcome is recorded: "mock_http" (commerce-mock CRM API), "memory" (tests), "disabled"
    crm_provider: str = "mock_http"
    crm_base_url: str = "http://localhost:8130"

    # Public UCP profile for the Shopify Ask tool. Empty disables the upstream request.
    shopify_ask_profile_url: str = ""

    # --- user accounts / JWT ---
    jwt_secret: str = "change-me-jwt-secret"
    jwt_ttl_minutes: int = 60

    # --- event stream health ---
    consumer_retry_base_seconds: float = 1.0
    consumer_lag_alert_threshold: int = 500

    # --- operations / alerting ---
    dead_letter_alert_threshold: int = 1
    stuck_tool_minutes: int = 2
    missed_webhook_minutes: int = 10

    # --- report timeouts (001-architecture-revamp T05) ---
    # Ended calls wait this long before lifecycle finalizes from hang-up facts.
    report_grace_minutes: int = 10

    # --- environment (001-architecture-revamp T02: start-up secret guard) ---
    # "local" / "test" allow placeholders; all other environments refuse them.
    app_env: str = "local"

    # --- LLM for post-call analysis (T07): deterministic fake needs no account ---
    llm_provider: str = "fake"
    llm_model: str = "claude-haiku-5-5"
    llm_api_key: str = ""
    llm_base_url: str = "https://api.anthropic.com"
    llm_timeout_seconds: float = 15.0

    # --- Two-phase notification delivery (T09) ---
    notification_sending_timeout_minutes: int = 10
    notification_service_url: str = "http://notification:8080"

    # --- provider status poll (001-architecture-revamp T10) ---
    # Ask the voice provider before timing out a silent call or missing report.
    provider_status_poll_enabled: bool = True

    # --- stuck call-job recovery cap (001-architecture-revamp T16) ---
    # Lifetime resets allowed before an abandoned claimed job is failed.
    max_stuck_job_resets: int = 3

    # --- context agent, MCP server and customer memory (002-context-agent) ---
    # "disabled" answers from local evidence only; "eve" asks the serverless agent in context_agent/.
    context_agent_provider: str = "disabled"
    context_agent_url: str = "http://localhost:2000"
    # Shared with the Eve deployment (it verifies our requests). At least 32 characters for HS256.
    context_agent_secret: str = "change-me-context-agent-secret-32-chars"
    # Must stay below the tool gateway's 8 s limit, so the local fallback still reaches the caller.
    context_agent_timeout_seconds: float = 6.0
    # Never shared with Eve: it can forward an MCP token but not create one.
    mcp_token_secret: str = "change-me-mcp-token-secret-32-characters"
    email_webhook_secret: str = "change-me-email-webhook-secret"
    # Upper size of the policies + memory block in the assistant's system prompt.
    company_context_max_chars: int = 6000


@lru_cache
def get_settings() -> Settings:
    """Return one shared Settings object (created only once)."""
    return Settings()
