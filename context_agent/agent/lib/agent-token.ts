import { extractBearerToken, verifyJwtHmac, type AuthFn } from "eve/channels/auth";

// The same values as shared/security/context_tokens.py, which creates the token.
const ISSUER = "voice-agent";
const AUDIENCE = "context-agent";
const MIN_SECRET_LENGTH = 32;

/** The claim and attribute that carries the token for our MCP server. */
export const MCP_TOKEN_ATTRIBUTE = "mcp_token";

/**
 * Let a request in only with an agent token that our API signed for one phone call.
 *
 * Returning null means "not accepted"; Eve then answers 401, because no other
 * authenticator is configured.
 */
export const verifyAgentToken: AuthFn<Request> = async (request) => {
  const secret = process.env.CONTEXT_AGENT_SECRET ?? "";
  if (secret.length < MIN_SECRET_LENGTH) {
    // Fail closed: an empty or short secret would let anybody forge a token.
    console.error(`CONTEXT_AGENT_SECRET must have at least ${MIN_SECRET_LENGTH} characters; every request is refused.`);
    return null;
  }

  const token = extractBearerToken(request.headers.get("authorization"));
  const result = await verifyJwtHmac(token, {
    algorithm: "HS256",
    issuer: ISSUER,
    audiences: [AUDIENCE],
    secret,
    // Eve allows 30 seconds by default, five times the life of our tokens.
    clockSkewSeconds: 0,
  });
  if (token === null || !result.ok) return null;

  const { subject: callId, attributes } = result.sessionAuth;
  const tenantId = attributes.tenant_id;
  const mcpToken = attributes[MCP_TOKEN_ATTRIBUTE];
  if (!callId || !isText(tenantId) || !isText(mcpToken) || !hasExpiry(token)) return null;

  return {
    authenticator: "agent-token",
    issuer: ISSUER,
    // "user" makes Eve keep credentials and sessions of different calls apart.
    principalType: "user",
    principalId: callId,
    subject: callId,
    attributes: { tenant_id: tenantId, [MCP_TOKEN_ATTRIBUTE]: mcpToken },
  };
};

function isText(value: unknown): value is string {
  return typeof value === "string" && value.length > 0;
}

/** Eve checks `exp` only when it is present, so a token without one would live forever. */
function hasExpiry(verifiedToken: string): boolean {
  const payload = Buffer.from(verifiedToken.split(".")[1] ?? "", "base64url").toString("utf8");
  return typeof (JSON.parse(payload) as { exp?: unknown }).exp === "number";
}
