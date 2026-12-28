import { eveChannel } from "eve/channels/eve";
import { verifyAgentToken } from "../lib/agent-token.ts";

// The agent token is the only way in, also in `eve dev`. Eve's localDev() is left out on
// purpose: such a request has no MCP token, so the agent could not look anything up.
export default eveChannel({ auth: verifyAgentToken });
