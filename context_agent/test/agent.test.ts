/**
 * The whole agent over HTTP: a really built and started Eve server with a scripted model
 * and a fake MCP server. Needs no model key, no network and no Docker.
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { after, before, beforeEach, describe, it } from "node:test";
import { startFakeMcpServer } from "./support/fake-mcp-server.ts";
import { factsOf, startAgent } from "./support/running-agent.ts";
import { createAgentToken } from "./support/tokens.ts";

const QUESTION = "Can I still get a refund for my last order?";

describe("context agent", () => {
  let mcpServer: Awaited<ReturnType<typeof startFakeMcpServer>>;
  let agent: Awaited<ReturnType<typeof startAgent>>;

  before(async () => {
    mcpServer = await startFakeMcpServer();
    agent = await startAgent(mcpServer.url);
  });
  after(async () => {
    await agent?.stop();
    await mcpServer?.stop();
  });
  beforeEach(() => {
    mcpServer.requests.length = 0;
  });

  const toolCalls = () => mcpServer.requests.filter((request) => request.rpcMethod === "tools/call");

  it("looks things up with the caller's own MCP token and returns the structured answer", async () => {
    const { answer, lines } = await agent.ask(
      createAgentToken({ callId: "call-asha", mcpToken: "mcp-token-asha" }),
      QUESTION,
    );

    assert.deepEqual(answer, {
      answered: true,
      answer: "You can still get a refund for order A-1001, because it was delivered less than 30 days ago.",
      sources: ["Refund policy", "order A-1001"],
      actions: [],
    });
    assert.deepEqual(toolCalls().map((call) => call.tool).sort(), ["get_order_history", "search_policies"]);
    assert.ok(mcpServer.requests.every((request) => request.authorization === "Bearer mcp-token-asha"));
    // One step for all lookups and one for the reply: more steps would not fit the deadline.
    assert.equal(factsOf(lines).filter((fact) => fact.type === "model.requested").length, 2);
  });

  it("still sends the events of the fixture that the Python client is tested with", async () => {
    const fixture = readFileSync(join(import.meta.dirname, "fixtures/session-stream.ndjson"), "utf8");
    const { lines } = await agent.ask(createAgentToken({ callId: "call-fixture", mcpToken: "mcp-token-asha" }), QUESTION);

    const eventTypes = (stream: readonly string[]) => factsOf(stream).map((fact) => fact.type).sort();
    assert.deepEqual(eventTypes(lines), eventTypes(fixture.trimEnd().split("\n")));
  });

  it("answers 401 without a valid agent token and never contacts the MCP server", async () => {
    const caller = { callId: "call-1", mcpToken: "mcp-token-asha" };
    const refused = {
      missing: null,
      expired: createAgentToken({ ...caller, claims: { exp: Math.floor(Date.now() / 1000) - 1 } }),
      "wrong audience": createAgentToken({ ...caller, claims: { aud: "support-mcp" } }),
      "wrong secret": createAgentToken({ ...caller, secret: "another-secret-that-is-long-enough-000" }),
    };
    for (const [reason, token] of Object.entries(refused)) {
      assert.equal((await agent.createSession(token, QUESTION)).status, 401, reason);
    }
    assert.equal(mcpServer.requests.length, 0);
  });

  it("keeps two callers apart when they ask at the same time", async () => {
    const asha = createAgentToken({ callId: "call-asha-2", mcpToken: "mcp-token-asha" });
    const ben = createAgentToken({ callId: "call-ben-2", mcpToken: "mcp-token-ben" });

    const [forAsha, forBen] = await Promise.all([agent.ask(asha, QUESTION), agent.ask(ben, QUESTION)]);

    assert.deepEqual(forAsha.answer?.sources, ["Refund policy", "order A-1001"]);
    assert.deepEqual(forBen.answer?.sources, ["Refund policy", "order B-2002"]);
    // The stream holds the caller's data, so another caller must not be able to read it.
    assert.equal((await agent.openStream(ben, forAsha.createBody.sessionId)).status, 404);
  });

  it("uses the new MCP token for the next question of the same call", async () => {
    const first = createAgentToken({ callId: "same-call", mcpToken: "mcp-token-asha" });
    const second = createAgentToken({ callId: "same-call", mcpToken: "mcp-token-ben" });
    await agent.ask(first, QUESTION);
    mcpServer.requests.length = 0;

    await agent.ask(second, QUESTION);

    assert.equal(toolCalls().length, 2);
    assert.ok(mcpServer.requests.every((request) => request.authorization === "Bearer mcp-token-ben"));
  });

  it("hides a tool that is not on the allow-list, and does not run it either", async () => {
    const token = createAgentToken({ callId: "call-tools", mcpToken: "mcp-token-asha" });

    const listed = (await agent.ask(token, "TEST list tools")).answer?.answer ?? "";
    assert.match(listed, /support__search_policies/);
    assert.match(listed, /support__send_email/);
    assert.doesNotMatch(listed, /delete_customer/);

    const { answer } = await agent.ask(token, "TEST call hidden tool");
    assert.equal(answer?.answered, false);
    assert.equal(toolCalls().length, 0);
  });

  it("finishes with answered=false when the MCP server refuses the token", async () => {
    const token = createAgentToken({ callId: "call-expired", mcpToken: "expired-mcp-token" });

    const { answer } = await agent.ask(token, QUESTION);

    assert.equal(answer?.answered, false);
    assert.doesNotMatch(JSON.stringify(answer), /expired-mcp-token/);
  });
});
