import { ConnectionAuthorizationFailedError, defineMcpClientConnection } from "eve/connections";
import { MCP_TOKEN_ATTRIBUTE } from "../lib/agent-token.ts";

const LOCAL_MCP_URL = "http://localhost:8010/mcp";

/** The file name makes the model see these tools as `support__<tool>`. */
export default defineMcpClientConnection({
  url: process.env.SUPPORT_MCP_URL ?? LOCAL_MCP_URL,
  description:
    "The company's policies and the current caller's orders, memory and e-mails. Can also send an e-mail.",
  // Our server speaks the initialize handshake; asking first would cost one more round trip.
  protocolVersionDiscovery: false,
  tools: {
    allow: [
      "search_policies",
      "get_order_history",
      "get_customer_memory",
      "get_email_context",
      "send_email",
    ],
  },
  auth: {
    principalType: "user",
    // The token belongs to this one call and comes with the request. There is no shared
    // token to fall back to, so a mix-up can never reach another tenant.
    getToken: async ({ principal }) => {
      const token = principal.type === "user" ? principal.attributes?.[MCP_TOKEN_ATTRIBUTE] : undefined;
      if (typeof token !== "string" || token === "") {
        throw new ConnectionAuthorizationFailedError("support", {
          message: "This session has no MCP token.",
          reason: "mcp_token_missing",
          retryable: false,
        });
      }
      return { token };
    },
  },
});
