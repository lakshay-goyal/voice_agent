/**
 * Write one real turn to test/fixtures/, for the Python client's tests:
 *   npm run fixture
 * Run it after every Eve upgrade and review the difference.
 */
import { writeFile } from "node:fs/promises";
import { join } from "node:path";
import { startFakeMcpServer } from "./support/fake-mcp-server.ts";
import { startAgent } from "./support/running-agent.ts";
import { createAgentToken } from "./support/tokens.ts";

const FIXTURES = join(import.meta.dirname, "fixtures");

const mcpServer = await startFakeMcpServer();
const agent = await startAgent(mcpServer.url);
try {
  const token = createAgentToken({ callId: "22222222-2222-2222-2222-222222222222", mcpToken: "mcp-token-asha" });
  const { createBody, lines } = await agent.ask(token, "Can I still get a refund for my last order?");
  await writeFile(join(FIXTURES, "create-session-response.json"), `${JSON.stringify(createBody)}\n`);
  await writeFile(join(FIXTURES, "session-stream.ndjson"), `${lines.join("\n")}\n`);
} finally {
  await agent.stop();
  await mcpServer.stop();
}
