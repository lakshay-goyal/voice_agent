import { defineAgent } from "eve";
import { mockModel, type MockModelRequest, type MockModelResponse } from "eve/evals";
import { agentSettings } from "../../../agent/lib/settings.ts";

/**
 * A scripted stand-in for the language model. It behaves like a model that follows
 * agent/instructions.md: one step with all lookups, one step with the reply.
 */
function respond({ lastUserMessage, toolResults }: MockModelRequest): MockModelResponse {
  if (toolResults.length === 0) return { toolCalls: lookupsFor(lastUserMessage ?? "") };

  const evidence = JSON.stringify(toolResults.map((result) => result.output));
  const orderId = /"order_id":"([^"]+)"/.exec(evidence)?.[1];
  const reply = orderId
    ? {
        answered: true,
        answer: `You can still get a refund for order ${orderId}, because it was delivered less than 30 days ago.`,
        sources: ["Refund policy", `order ${orderId}`],
        actions: [],
      }
    : // Everything the model saw goes into the answer, so a test can look for what must not be there.
      { answered: false, answer: evidence, sources: [], actions: [] };
  return { toolCalls: [{ name: "eve__reply", input: reply }] };
}

function lookupsFor(question: string) {
  switch (question) {
    case "TEST list tools":
      return [{ name: "eve__search", input: { query: "support__" } }];
    case "TEST call hidden tool":
      return [callTool("delete_customer", {})];
    default:
      return [callTool("search_policies", { query: question }), callTool("get_order_history", { limit: 5 })];
  }
}

function callTool(name: string, input: object) {
  return { name: "eve__tool", input: { name: `support__${name}`, input } };
}

export default defineAgent({ ...agentSettings, model: mockModel(respond) });
