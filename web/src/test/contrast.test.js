// Text colors that fail WCAG AA (4.5:1) on white must not come back
// (S27-013). slate-400 is 2.56:1 and emerald-600 is 3.77:1; slate-600 and
// emerald-700 pass.
import { readdirSync, readFileSync, statSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

const SRC = join(dirname(fileURLToPath(import.meta.url)), "..");
const BANNED = ["text-slate-300", "text-slate-400", "text-emerald-500", "text-emerald-600"];

function jsxFiles(dir) {
  return readdirSync(dir).flatMap((name) => {
    const p = join(dir, name);
    if (statSync(p).isDirectory()) return jsxFiles(p);
    return p.endsWith(".jsx") ? [p] : [];
  });
}

describe("text contrast", () => {
  it("uses no low contrast text classes", () => {
    const hits = [];
    for (const file of jsxFiles(SRC)) {
      readFileSync(file, "utf8")
        .split("\n")
        .forEach((line, i) => {
          for (const cls of BANNED) {
            if (new RegExp(`\\b${cls}\\b`).test(line)) hits.push(`${file}:${i + 1} ${cls}`);
          }
        });
    }
    expect(hits).toEqual([]);
  });
});
