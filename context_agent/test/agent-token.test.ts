/** Who may talk to the agent: verifyAgentToken alone, without a server. */
import assert from "node:assert/strict";
import { afterEach, beforeEach, describe, it } from "node:test";
import { verifyAgentToken } from "../agent/lib/agent-token.ts";
import { createAgentToken, TEST_SECRET } from "./support/tokens.ts";

const CALLER = { callId: "call-1", mcpToken: "mcp-token-asha" };

function verify(token?: string) {
  const headers = new Headers(token === undefined ? {} : { authorization: `Bearer ${token}` });
  return verifyAgentToken(new Request("http://agent.test/eve/v1/session", { headers }));
}

describe("verifyAgentToken", () => {
  beforeEach(() => {
    process.env.CONTEXT_AGENT_SECRET = TEST_SECRET;
  });
  afterEach(() => {
    delete process.env.CONTEXT_AGENT_SECRET;
  });

  it("turns a valid token into the caller of exactly one call", async () => {
    const caller = await verify(createAgentToken(CALLER));

    assert.equal(caller?.principalType, "user");
    assert.equal(caller?.principalId, "call-1");
    assert.deepEqual(caller?.attributes, {
      tenant_id: "11111111-1111-1111-1111-111111111111",
      mcp_token: "mcp-token-asha",
    });
  });

  const unsigned = `${createAgentToken(CALLER).split(".").slice(0, 2).join(".")}.`;
  const refused: Record<string, string | undefined> = {
    "no token": undefined,
    "not a token": "hello",
    "no signature": unsigned,
    "signed with another secret": createAgentToken({ ...CALLER, secret: "another-secret-that-is-long-enough-000" }),
    "expired one second ago": createAgentToken({ ...CALLER, claims: { exp: Math.floor(Date.now() / 1000) - 1 } }),
    "without expiry": createAgentToken({ ...CALLER, claims: { exp: undefined } }),
    "made for the MCP server": createAgentToken({ ...CALLER, claims: { aud: "support-mcp" } }),
    "from another issuer": createAgentToken({ ...CALLER, claims: { iss: "somebody-else" } }),
    "without call id": createAgentToken({ ...CALLER, claims: { sub: undefined } }),
    "without tenant": createAgentToken({ ...CALLER, claims: { tenant_id: undefined } }),
    "without MCP token": createAgentToken({ ...CALLER, claims: { mcp_token: undefined } }),
  };
  for (const [reason, token] of Object.entries(refused)) {
    it(`refuses a request: ${reason}`, async () => {
      assert.equal(await verify(token), null);
    });
  }

  for (const secret of [undefined, "", "too-short"]) {
    it(`refuses everybody when the secret is ${JSON.stringify(secret)}`, async (context) => {
      context.mock.method(console, "error", () => {});
      if (secret === undefined) delete process.env.CONTEXT_AGENT_SECRET;
      else process.env.CONTEXT_AGENT_SECRET = secret;

      // Signed with that same weak secret, so only the length check can refuse it.
      assert.equal(await verify(createAgentToken({ ...CALLER, secret: secret || "x" })), null);
    });
  }
});
