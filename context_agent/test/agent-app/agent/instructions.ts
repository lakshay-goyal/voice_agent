import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { defineInstructions } from "eve/instructions";

// Eve runs this file once, during the build, from the folder of this test app. A normal
// import is not possible: Eve refuses text files from outside the app's folder.
const content = readFileSync(resolve(process.cwd(), "../../agent/instructions.md"), "utf8");

export default defineInstructions({ content });
