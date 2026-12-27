# Context agent

A small [Eve](https://vercel.com/eve) agent (Eve 1.24.0) that answers one question of a live phone call from the
company's own data: policies, the caller's orders, memory and e-mails. It can also queue an e-mail.

```
voice call -> our API (get_company_context) -> this agent -> POST /mcp on our API -> tools
```

It has no database and no data access of its own. When it is slow or down, the API answers with the evidence it
collects itself. The contract is the section "Context agent, MCP tools and customer memory" in `docs/CONTRACTS.md`.

## Layout

| Path | What it does |
|---|---|
| `agent/instructions.md` | The prompt: how to look things up and how to answer |
| `agent/agent.ts`, `agent/lib/settings.ts` | The agent's model and limits |
| `agent/lib/model.ts` | Chooses the model from the environment |
| `agent/channels/eve.ts`, `agent/lib/agent-token.ts` | The HTTP routes and who may call them |
| `agent/connections/support.ts` | The MCP connection to our API and its list of allowed tools |
| `test/` | Tests, a scripted model and a fake MCP server |
| `test/fixtures/` | One recorded turn; the Python client's tests read it |

## How one question runs

1. The API calls `POST /eve/v1/session` with `{message, outputSchema}` and gets `202 {ok, sessionId, deliveryId}`.
2. Model step 1 calls all needed lookups at the same time. Model step 2 sends the structured reply.
3. The API reads `GET /eve/v1/session/{id}/stream` until the line with `delivery.settled` for its `deliveryId`. The
   stream stays open after that, so the reader has to stop by itself.

The model reaches our tools through Eve's `eve__tool`, using the names written in `agent/instructions.md`. When you add
a tool, add it both there and to the allow-list in `agent/connections/support.ts`; a test compares the two.

## Environment variables

| Name | Needed | Meaning |
|---|---|---|
| `CONTEXT_AGENT_SECRET` | always | Same value as in our API, at least 32 characters. Missing or short: every request gets 401 |
| `SUPPORT_MCP_URL` | always when deployed | Our API's `/mcp`. Default `http://localhost:8010/mcp` |
| `ANTHROPIC_API_KEY` | one of these two, except on Vercel | Calls Anthropic directly |
| `AI_GATEWAY_API_KEY` | | Calls the Vercel AI Gateway. On Vercel the project signs in by itself |
| `CONTEXT_AGENT_MODEL` | no | Another model. Default `anthropic/claude-haiku-5.5`, or `claude-haiku-5-5` with `ANTHROPIC_API_KEY` |

### Secrets

**Never give this agent `MCP_TOKEN_SECRET`.** Our API creates a short-lived MCP token for one call and sends it inside
the agent token. The agent can only pass that token on. With the secret it could create tokens for every customer.

Replace the `change-me-...` value of `CONTEXT_AGENT_SECRET` before deploying: it is public in this repository.

## Run locally

Needs Node 24 or newer.

```bash
npm ci
cp .env.example .env.local   # then fill in the secret and one model key
npm run dev                  # http://localhost:2000
```

There is no login exception for local development: every request needs an agent token, because the MCP token is inside
it. The easiest way to ask a question is through our API with `CONTEXT_AGENT_PROVIDER=eve`.

To run it as a container next to the other services, use the repository's compose file:
`docker compose --profile eve up -d`.

## Test

```bash
npm run typecheck
npm test
```

The tests build and start a real Eve server with a scripted model and a fake MCP server. They need no model key, network
or Docker, and take about ten seconds. They do not show how well a real model follows the instructions.

After an Eve upgrade run `npm run fixture`, review the difference in `test/fixtures/`, and run the Python tests
`tests/test_eve_stream.py` and `tests/test_eve_agent.py`.

## Deploy to Vercel

Run these in this folder. `eve link` and `eve deploy` ask you to log in to Vercel when needed.

```bash
npx eve link
npx vercel env add CONTEXT_AGENT_SECRET production
npx vercel env add SUPPORT_MCP_URL production      # https://<our public API>/mcp
npx eve deploy
```

Then set `CONTEXT_AGENT_PROVIDER=eve` and `CONTEXT_AGENT_URL=https://<deployment>` in our API.

- `SUPPORT_MCP_URL` must be reachable from the internet. `localhost` or a compose service name does not work there.
- **Deployment Protection:** when it covers the address our API uses, Vercel rejects the API's requests before they reach
  this agent. Use a production domain that is not protected. The agent token still guards every session route.
- Check the deployment with `curl https://<deployment>/eve/v1/health`.
- Vercel can record traces of agent runs, with the conversation text in them. Check the project's tracing settings before
  sending real customer data.
