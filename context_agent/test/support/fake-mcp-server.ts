import { createServer, type IncomingMessage } from "node:http";
import type { AddressInfo } from "node:net";

/** The callers this server knows. Any other token gets 401, like an expired one would. */
export const ORDER_ID_BY_TOKEN: Record<string, string> = {
  "mcp-token-asha": "A-1001",
  "mcp-token-ben": "B-2002",
};

interface RecordedRequest {
  readonly rpcMethod: string;
  readonly authorization: string | undefined;
  /** The tool name; set for tools/call only. */
  readonly tool: string | undefined;
}

interface RpcRequest {
  readonly id?: number | string;
  readonly method: string;
  readonly params?: { readonly name?: string; readonly protocolVersion?: string };
}

const TOOL_NAMES = [
  "search_policies",
  "get_order_history",
  "get_customer_memory",
  "get_email_context",
  "send_email",
  // Not on the agent's allow-list: the model must never see or reach it.
  "delete_customer",
];

/** A stateless MCP server like our API's /mcp. It records every request it receives. */
export async function startFakeMcpServer() {
  const requests: RecordedRequest[] = [];

  const server = createServer(async (request, response) => {
    // The MCP client asks once for a server-to-client stream; ours offers none.
    if (request.method !== "POST") return void response.writeHead(405).end();

    const rpc = JSON.parse(await readBody(request)) as RpcRequest;
    const authorization = request.headers.authorization;
    requests.push({
      rpcMethod: rpc.method,
      authorization,
      tool: rpc.method === "tools/call" ? rpc.params?.name : undefined,
    });

    const orderId = ORDER_ID_BY_TOKEN[authorization?.replace("Bearer ", "") ?? ""];
    if (orderId === undefined) return void response.writeHead(401).end();
    // A notification has no id and gets no result.
    if (rpc.id === undefined) return void response.writeHead(202).end();

    response.writeHead(200, { "content-type": "application/json" });
    response.end(JSON.stringify({ jsonrpc: "2.0", id: rpc.id, result: resultFor(rpc, orderId) }));
  });

  await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
  const { port } = server.address() as AddressInfo;

  return {
    url: `http://127.0.0.1:${port}/mcp`,
    requests,
    async stop() {
      server.closeAllConnections();
      await new Promise((resolve) => server.close(resolve));
    },
  };
}

function resultFor(rpc: RpcRequest, orderId: string): object {
  if (rpc.method === "initialize") {
    return {
      protocolVersion: rpc.params?.protocolVersion,
      capabilities: { tools: {} },
      serverInfo: { name: "fake-support", version: "1.0.0" },
    };
  }
  if (rpc.method === "tools/list") {
    return {
      tools: TOOL_NAMES.map((name) => ({
        name,
        description: `Fake ${name}`,
        inputSchema: { type: "object" },
      })),
    };
  }
  const content = toolContent(rpc.params?.name, orderId);
  return { content: [{ type: "text", text: JSON.stringify(content) }], structuredContent: content, isError: false };
}

function toolContent(tool: string | undefined, orderId: string): object {
  switch (tool) {
    case "search_policies":
      return {
        found: true,
        policies: [{ title: "Refund policy", content: "Refunds are possible within 30 days of delivery.", score: 0.91 }],
      };
    case "get_order_history":
      // A different order per caller, so a mix-up between two callers is visible in the answer.
      return { found: true, orders: [{ order_id: orderId, status: "delivered" }] };
    default:
      return { found: false };
  }
}

async function readBody(request: IncomingMessage): Promise<string> {
  let body = "";
  for await (const chunk of request) body += chunk;
  return body;
}
