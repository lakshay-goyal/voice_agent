# Voice Agent

An AI phone agent for customer support. It **answers calls** and **makes calls** for many companies (tenants)
from one platform. It answers from each company's own policies and articles, uses tools during the call, and saves
the transcript, tool calls and cost of every call.

## Overview

```
Customer phone ◄──► Vapi (speech + model) ◄──► api :8010 ──► tools: policies, orders, tickets, transfer
                                                   │
                                                   ▼
                                 Postgres ──► Redis events ──► background workers
                                                               (call status, summary, billing, email, audit)
```

- **Vapi** handles the phone line, speech and the language model.
- **This app** sends Vapi the prompt, greeting and tools for each call, runs the tools, and records the result.
- **Simulator mode** replaces Vapi with fake calls, so you can run everything without an account.

| Folder | What is in it |
|---|---|
| `services/` | One folder per service ([map](services/README.md)) |
| `shared/` | Code used by every service ([guide](shared/README.md)) |
| `context_agent/` | Optional agent that answers broader questions ([guide](context_agent/README.md)) |
| `db/migrations/` | Database changes, applied automatically at start |
| `scripts/`, `tests/` | Demo, seed data and checks |

## First-time setup

You need Docker and Python 3.12.

```bash
cp .env.example .env          # skip this if you already have a .env: it would overwrite it
docker compose up -d --build
docker compose ps             # wait until the services are healthy
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt
```

## Run it with fake calls (no account)

Set `VOICE_PROVIDER=simulator` in `.env`, then:

```bash
docker compose up -d
.venv/bin/python scripts/demo_call.py
```

The demo makes simulated calls for two sample companies and checks the results. If you changed `ADMIN_API_KEY` in
`.env`, put `ADMIN_API_KEY=<your key>` in front of the demo command. **Do not run the demo in Vapi mode**: it tries
to dial fake numbers.

## Run it with real calls (Vapi)

Do [the one-time Vapi setup](#one-time-vapi-setup) first.

### Every time

1. Start a tunnel in its own terminal and leave it running (`brew install cloudflared` once):
   ```bash
   cloudflared tunnel --url http://localhost:8010
   ```
2. Put the address it prints in `.env`, with nothing after `.com`:
   ```
   PUBLIC_WEBHOOK_URL=https://<your-tunnel>.trycloudflare.com
   ```
3. Start the app. Run this again after every `.env` change:
   ```bash
   docker compose up -d
   ```
4. In Vapi, open **Phone Numbers → your number** and set the **Server URL** to
   `https://<your-tunnel>.trycloudflare.com/webhooks/vapi`.
5. Dial your Vapi number from a phone. You should hear your own greeting.

The tunnel address changes on every restart, so repeat steps 1–4 each time. A fixed address (a named Cloudflare tunnel
or an ngrok static domain) avoids that.

### One-time Vapi setup

1. Set these in `.env`. Replace every other `change-me` secret too, because the tunnel puts the API on the internet
   (`openssl rand -hex 32` makes a good value).
   ```
   VOICE_PROVIDER=vapi
   VAPI_API_KEY=<private key from the Vapi account that owns the number>
   VAPI_PHONE_NUMBER_ID=<the number's ID in Vapi>
   VAPI_WEBHOOK_SECRET=<a long random value>
   ```
2. On the number in Vapi, leave **Assistant** empty and add the HTTP header `X-Vapi-Secret` with the same value as
   `VAPI_WEBHOOK_SECRET`.
3. Link the number to your tenant:
   ```bash
   docker compose exec postgres psql -U voice voice_agent -c "insert into tenant_phone_numbers
     (tenant_id, phone_number, provider_phone_number_id) values ('<tenant id>', '<+number>', '<Vapi number ID>')"
   ```
4. In the [API docs](http://localhost:8010/docs), create an agent with `POST /api/agent-configs` (prompt, greeting,
   tools, `is_default: true`) and add your policies with `POST /api/knowledge-articles`.

**To have the app call someone**, add them with `POST /api/customers`, then send their `customer_id` and a `reason` to
`POST /api/call-jobs`. Consent, calling hours and the tenant's daily limit apply.

## Check a call

```bash
docker compose logs -f api call-dispatcher call-lifecycle
docker compose exec postgres psql -U voice voice_agent -c "select created_at, status, ended_reason, transcript from calls order by created_at desc limit 3"
docker compose exec postgres psql -U voice voice_agent -c "select started_at, tool_name, status, arguments, result from tool_invocations order by started_at desc limit 5"
```

| Open | Address |
|---|---|
| Dashboard | http://localhost:8010/dashboard (sample login `owner@acme.example` / `change-me-now`, tenant `acme`) |
| API docs | http://localhost:8010/docs |
| Emails sent locally | http://localhost:8025 |
| Grafana · Prometheus · traces | http://localhost:3030 · http://localhost:9090 · http://localhost:16686 |

## If something goes wrong

| Problem | Likely cause |
|---|---|
| A different assistant answers (for example "Riley") | An assistant is selected on the number, or you used Vapi's **Test** or **Talk** button. Those buttons skip this app. Clear the field and dial the number. |
| The agent goes silent after a question | You are talking to an assistant saved in Vapi that has no tools. Same fix. |
| No webhooks reach the app | The tunnel stopped, or the Server URL in Vapi is an old address. |
| Webhooks return 401 | `X-Vapi-Secret` in Vapi does not match `VAPI_WEBHOOK_SECRET`. |
| An outgoing call fails with 400 | `VAPI_API_KEY` belongs to a different Vapi account than the phone number. |
| An outgoing call is postponed | The tenant's daily limit or the customer's calling hours. |

## Stop it

```bash
docker compose stop           # keeps your data; start again with: docker compose up -d
```

Do not remove the Docker volumes: they hold the database, including your agents and policies.

## Working on the code

```bash
.venv/bin/python scripts/verify_repository.py --coverage   # the full local check
```

- [Reference](docs/REFERENCE.md): full architecture, every service, Vapi test checklist, known limitations
- [Codebase guide](docs/CODEBASE_GUIDE.md) · [Contracts](docs/CONTRACTS.md) · [Architecture review](docs/ARCHITECTURE_REVIEW.md) · [Tests](tests/README.md)
