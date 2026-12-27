import { execFile, spawn } from "node:child_process";
import { rm } from "node:fs/promises";
import { createServer, type AddressInfo } from "node:net";
import { join } from "node:path";
import { setTimeout as sleep } from "node:timers/promises";
import { promisify } from "node:util";
import { TEST_SECRET } from "./tokens.ts";

const APP_FOLDER = join(import.meta.dirname, "../agent-app");
const EVE_CLI = join(import.meta.dirname, "../../node_modules/eve/bin/eve.js");
const START_TIMEOUT_MS = 20_000;

/** The schema the Python client sends with every question. */
const ANSWER_SCHEMA = {
  type: "object",
  properties: {
    answered: { type: "boolean" },
    answer: { type: "string" },
    sources: { type: "array", items: { type: "string" } },
    actions: { type: "array", items: { type: "string" } },
  },
  required: ["answered", "answer", "sources", "actions"],
  additionalProperties: false,
};

export interface Answer {
  readonly answered: boolean;
  readonly answer: string;
  readonly sources: string[];
  readonly actions: string[];
}

/** One line of the stream; see test/fixtures/session-stream.ndjson for a complete turn. */
interface StreamLine {
  readonly facts?: readonly { readonly type: string; readonly data: Record<string, unknown> }[];
}

/** Build the test agent and start it the way production does: `eve build`, then `eve start`. */
export async function startAgent(supportMcpUrl: string) {
  const env = {
    ...process.env,
    SUPPORT_MCP_URL: supportMcpUrl,
    CONTEXT_AGENT_SECRET: TEST_SECRET,
    EVE_TELEMETRY_DISABLED: "1",
  };
  // Sessions of an earlier test run would otherwise be resumed at start.
  await rm(join(APP_FOLDER, ".eve"), { recursive: true, force: true });
  // The agent has no sandbox tools, so the build does not need Docker for one.
  await promisify(execFile)(process.execPath, [EVE_CLI, "build", "--skip-sandbox-prewarm"], { cwd: APP_FOLDER, env });

  const port = await findFreePort();
  const server = spawn(process.execPath, [EVE_CLI, "start", "--host", "127.0.0.1", "--port", String(port)], {
    cwd: APP_FOLDER,
    env,
    stdio: ["ignore", "ignore", "pipe"],
  });
  let serverErrors = "";
  server.stderr.on("data", (chunk) => (serverErrors += chunk));
  const exited = new Promise((resolve) => server.once("exit", resolve));
  const stop = async () => {
    server.kill("SIGTERM");
    await exited;
  };

  const baseUrl = `http://127.0.0.1:${port}/eve/v1`;
  try {
    await waitUntilHealthy(baseUrl);
  } catch (error) {
    await stop();
    throw new Error(`The test agent did not start:\n${serverErrors}`, { cause: error });
  }

  const createSession = (token: string | null, message: string) =>
    fetch(`${baseUrl}/session`, {
      method: "POST",
      headers: { "content-type": "application/json", ...bearer(token) },
      body: JSON.stringify({ message, outputSchema: ANSWER_SCHEMA }),
    });
  const openStream = (token: string | null, sessionId: string) =>
    fetch(`${baseUrl}/session/${sessionId}/stream`, { headers: bearer(token) });

  /** Do what the Python client does: create a session, then read until its delivery is settled. */
  const ask = async (token: string, message: string) => {
    const created = await createSession(token, message);
    const createBody = (await created.json()) as { sessionId: string; deliveryId: string };
    const stream = await openStream(token, createBody.sessionId);
    const lines = await readUntilSettled(stream, createBody.deliveryId);
    return { createBody, lines, answer: findAnswer(lines) };
  };

  return { baseUrl, createSession, openStream, ask, stop };
}

function bearer(token: string | null): Record<string, string> {
  return token === null ? {} : { authorization: `Bearer ${token}` };
}

async function readUntilSettled(stream: Response, deliveryId: string): Promise<string[]> {
  if (!stream.ok || !stream.body) throw new Error(`The stream answered HTTP ${stream.status}.`);
  const lines: string[] = [];
  let rest = "";
  for await (const chunk of stream.body.pipeThrough(new TextDecoderStream())) {
    const parts = (rest + chunk).split("\n");
    rest = parts.pop() ?? "";
    lines.push(...parts);
    // The stream stays open for a next message, so the reader has to stop by itself.
    if (factsOf(lines).some((fact) => fact.type === "delivery.settled" && fact.data.deliveryId === deliveryId)) break;
  }
  return lines;
}

export function factsOf(lines: readonly string[]) {
  return lines.flatMap((line) => (JSON.parse(line) as StreamLine).facts ?? []);
}

function findAnswer(lines: readonly string[]): Answer | undefined {
  const result = factsOf(lines).findLast((fact) => fact.type === "content.completed" && fact.data.kind === "result");
  return result?.data.value as Answer | undefined;
}

async function waitUntilHealthy(baseUrl: string): Promise<void> {
  const deadline = Date.now() + START_TIMEOUT_MS;
  while (Date.now() < deadline) {
    const response = await fetch(`${baseUrl}/health`).catch(() => undefined);
    if (response?.ok) return;
    await sleep(100);
  }
  throw new Error(`The test agent did not start within ${START_TIMEOUT_MS} ms.`);
}

async function findFreePort(): Promise<number> {
  const probe = createServer();
  await new Promise<void>((resolve) => probe.listen(0, "127.0.0.1", resolve));
  const { port } = probe.address() as AddressInfo;
  await new Promise((resolve) => probe.close(resolve));
  return port;
}
