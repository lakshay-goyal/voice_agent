import { defineAgent } from "eve";
import { defineDynamic } from "eve/models";
import { chooseModel } from "./lib/model.ts";
import { agentSettings } from "./lib/settings.ts";

export default defineAgent({
  ...agentSettings,
  // Dynamic, because Eve fixes a plain model id at build time. This way the model follows
  // the environment of the running deployment.
  model: defineDynamic(() => chooseModel(process.env)),
});
