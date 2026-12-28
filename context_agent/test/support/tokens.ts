import { createHmac } from "node:crypto";

/** Used by the tests on both sides; never a real secret. */
export const TEST_SECRET = "test-context-agent-secret-0123456789";

interface AgentTokenOptions {
  readonly callId: string;
  readonly mcpToken: string;
  readonly secret?: string;
  /** Extra or replaced claims; set one to undefined to leave it out. */
  readonly claims?: Record<string, unknown>;
}

/** Create the token that shared/security/context_tokens.py creates in production. */
export function createAgentToken({ callId, mcpToken, secret = TEST_SECRET, claims = {} }: AgentTokenOptions): string {
  const header = encode({ alg: "HS256", typ: "JWT" });
  const payload = encode({
    iss: "voice-agent",
    aud: "context-agent",
    sub: callId,
    tenant_id: "11111111-1111-1111-1111-111111111111",
    exp: Math.floor(Date.now() / 1000) + 30,
    mcp_token: mcpToken,
    ...claims,
  });
  const signature = createHmac("sha256", secret).update(`${header}.${payload}`).digest("base64url");
  return `${header}.${payload}.${signature}`;
}

function encode(value: object): string {
  return Buffer.from(JSON.stringify(value)).toString("base64url");
}
