// Reads a JSON list of {tex, display} from stdin and writes the list of KaTeX HTML strings (KaTeX 0.16.47, MIT, vendored in katex/).
import katex from "./katex/katex.mjs";
import { readFileSync } from "node:fs";

const items = JSON.parse(readFileSync(0, "utf8"));
const out = items.map(({ tex, display }) =>
  katex.renderToString(tex, { displayMode: display, throwOnError: true, strict: "error", output: "htmlAndMathml", trust: false })
    .replace(/<annotation encoding="application\/x-tex">[\s\S]*?<\/annotation>/, ""));
process.stdout.write(JSON.stringify(out));
