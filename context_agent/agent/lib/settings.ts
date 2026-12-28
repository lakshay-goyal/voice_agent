import type { AgentDefinition } from "eve";

const ONE_MINUTE_MS = 60_000;

/** Everything about the agent except its model, so the test agent runs with the same settings. */
export const agentSettings = {
  description: "Answers one question of a live phone call from the company's own data.",
  // The caller is waiting: every second of thinking is silence on the phone.
  reasoning: "low",
  // No shell, files or web: the MCP tools of agent/connections/support.ts are everything.
  defaultTools: false,
  limits: {
    // One session answers one question, so nothing is gained by keeping it.
    sessionTimeoutMs: ONE_MINUTE_MS,
    sessionUsage: {
      limit: ({ total }) => total.inputTokens >= 150_000 || total.outputTokens >= 8_000,
      // Nobody can approve more budget during a phone call: stop instead of asking.
      onExceed: "fail",
    },
  },
  experimental: {
    workflow: {
      // Sessions hold customer data; delete their content as soon as they end.
      retention: 0,
    },
  },
} satisfies Omit<AgentDefinition, "model">;
