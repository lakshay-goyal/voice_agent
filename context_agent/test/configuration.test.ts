/** The model choice, and that the prompt and the allow-list name the same tools. */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { it } from "node:test";
import support from "../agent/connections/support.ts";
import { chooseModel } from "../agent/lib/model.ts";

function modelId(env: NodeJS.ProcessEnv): string {
  const { model } = chooseModel(env);
  return typeof model === "string" ? `gateway:${model}` : `direct:${model.modelId}`;
}

it("uses the AI Gateway unless an Anthropic key is set, and lets the environment override the model", () => {
  assert.equal(modelId({}), "gateway:anthropic/claude-haiku-5.5");
  assert.equal(modelId({ CONTEXT_AGENT_MODEL: "openai/gpt-5.5" }), "gateway:openai/gpt-5.5");
  assert.equal(modelId({ ANTHROPIC_API_KEY: "test-key" }), "direct:claude-haiku-5-5");
  assert.equal(
    modelId({ ANTHROPIC_API_KEY: "test-key", CONTEXT_AGENT_MODEL: "claude-sonnet-5-6" }),
    "direct:claude-sonnet-5-6",
  );
});

it("names exactly the allowed tools in the instructions", () => {
  const instructions = readFileSync(join(import.meta.dirname, "../agent/instructions.md"), "utf8");
  const named = new Set([...instructions.matchAll(/support__(\w+)/g)].map((match) => match[1]));
  const allowed = support.tools && "allow" in support.tools ? support.tools.allow : [];

  assert.deepEqual([...named].sort(), [...allowed].sort());
  assert.equal(allowed.length, 5);
});
