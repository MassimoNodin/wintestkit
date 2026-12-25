import { readdirSync, readFileSync, statSync } from "node:fs";
import * as path from "node:path";
import { describe, expect, it } from "vitest";

const root = path.resolve(__dirname, "../../..");

function files(dir: string, kind: RegExp): string[] {
  return readdirSync(dir).flatMap((name) => {
    const file = path.join(dir, name);
    return statSync(file).isDirectory() ? files(file, kind) : kind.test(name) ? [file] : [];
  });
}

const plain = (text: string): string =>
  text
    .replace(/\\u([0-9a-f]{4})/gi, (_escape, code: string) => String.fromCharCode(parseInt(code, 16)))
    .replace(/&amp;/g, "&")
    .replace(/\s+/g, " ");

/** Everything that can put a label on the screen: the extension, its pages, the server and the report. */
const sources = plain(
  [
    ...files(path.join(root, "vscode/src"), /\.ts$/),
    ...["setup", "spy", "settings"].flatMap((name) => files(path.join(root, "vscode/media", name), /\.(js|html)$/)),
    path.join(root, "vscode/package.json"),
    ...files(path.join(root, "python/src/wintestkit"), /\.(py|html)$/),
  ]
    .map((file) => readFileSync(file, "utf8"))
    .join("\n"),
);

/** Labels the guide shows with an example in them, and the source text that makes each one. */
const EXAMPLES: Record<string, string> = {
  "Close calc…": "`Close ${name}…`",
  "Start calc": "`Start ${name}`",
  "Launch calc": "`Launch ${name}`",
  "Start calc as administrator…": "`${start} ${name} as administrator…`",
  "Restart calc as administrator…": "`${start} ${name} as administrator…`",
  "Restart calc…": "`${start} ${name}`",
  "calc isn't running. Start it to run tests.": " isn't running. \" + startIt",
  "3 matches": "+ \" matches\"",
  "Found 12 min ago": '["min", 60000]',
  "Found in EditCustomer": "`Found in ${moved.page.name}`",
  "Stop 12/140": '"Stop " + state.done + "/" + state.total',
  "UI Tree": "['tree','Tree','list-tree','UI ']",
};
/** Names of VS Code's own Testing view, and words in bold that aren't on the screen. */
const NOT_OURS = new Set(["Run All", "Clear All Results", "Labels are code.", "Personal preferences:"]);

describe("the VS Code guide", () => {
  it("uses the names that are on the screen", () => {
    const guide = readFileSync(path.join(root, "docs/guide/vscode.md"), "utf8").replace(/```[\s\S]*?```/g, "");
    const labels = [...guide.matchAll(/\*\*([^*]+)\*\*/g)]
      .flatMap((match) => match[1].replace(/\s+/g, " ").split(" > "))
      .map((label) => label.replace(/^WinTestKit: /, ""))
      .filter((label) => /[a-z]/i.test(label) && !NOT_OURS.has(label));
    expect(labels.length).toBeGreaterThan(150);
    const unknown = labels.filter((label) => {
      const written = EXAMPLES[label] ?? label;
      // The guide may leave out the dots of a button that asks something first, or the full stop.
      return !sources.includes(written) && !sources.includes(written.replace(/[….:]$/, ""));
    });
    expect([...new Set(unknown)]).toEqual([]);
  });
});
