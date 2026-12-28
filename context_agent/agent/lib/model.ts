import type { EveLanguageModel } from "eve";
import { anthropic } from "eve/models/anthropic";

const GATEWAY_MODEL = "anthropic/claude-haiku-5.5";
const ANTHROPIC_MODEL = "claude-haiku-5-5";

// Smaller than the real window. Eve needs a number for models its catalog does not list,
// and one question never comes near it.
const CONTEXT_WINDOW_TOKENS = 200_000;

export interface ModelChoice {
  readonly model: string | EveLanguageModel;
  readonly modelContextWindowTokens: number;
}

/** Anthropic directly when its key is set, otherwise the Vercel AI Gateway. */
export function chooseModel(env: NodeJS.ProcessEnv): ModelChoice {
  const model = env.ANTHROPIC_API_KEY
    ? anthropic(env.CONTEXT_AGENT_MODEL || ANTHROPIC_MODEL)
    : env.CONTEXT_AGENT_MODEL || GATEWAY_MODEL;
  return { model, modelContextWindowTokens: CONTEXT_WINDOW_TOKENS };
}
