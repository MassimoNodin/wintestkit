import { readdirSync, readFileSync, statSync } from "node:fs";
import * as path from "node:path";
import { describe, expect, it } from "vitest";

const root = path.resolve(__dirname, "../../src");
const manifest = JSON.parse(readFileSync(path.resolve(__dirname, "../../package.json"), "utf8")) as {
  contributes: {
    commands: { command: string; title: string }[];
    menus: { commandPalette: { command: string; when?: string }[] };
  };
};

function sources(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const file = path.join(dir, name);
    if (statSync(file).isDirectory()) return sources(file);
    return file.endsWith(".ts") ? [file] : [];
  });
}

/** Commands named in a `registerCommand("…")` or `registerWhenOn(projects, "…")` call, with the file of each call. */
function literalRegistrations(): Map<string, string[]> {
  const found = new Map<string, string[]>();
  for (const file of sources(root))
    for (const match of readFileSync(file, "utf8").matchAll(/(?:registerCommand\(|registerWhenOn\(\s*projects,)\s*"([^"]+)"/g))
      found.set(match[1], [...(found.get(match[1]) ?? []), path.relative(root, file)]);
  return found;
}

/** The keys of activate()'s `implemented` map: activate registers each contributed one. */
function implementedKeys(): string[] {
  const source = readFileSync(path.join(root, "extension.ts"), "utf8");
  const start = source.indexOf("const implemented");
  const end = source.indexOf("\n  };\n", start);
  expect(start).toBeGreaterThan(-1);
  expect(end).toBeGreaterThan(start);
  return [...source.slice(start, end).matchAll(/^ {4}"([^"]+)":/gm)].map((match) => match[1]);
}

describe("command registration", () => {
  // VS Code refuses a second registration of the same command and stops activating the extension there.
  it("registers every contributed command exactly once", () => {
    const literal = literalRegistrations();
    const implemented = new Set(implementedKeys());
    const counts = Object.fromEntries(
      manifest.contributes.commands.map(({ command }) => [
        command,
        (literal.get(command)?.length ?? 0) + (implemented.has(command) ? 1 : 0),
      ]),
    );
    expect(Object.entries(counts).filter(([, count]) => count !== 1)).toEqual([]);
  });

  it("shows each command in the palette under its own name, without the ones that need a row or a link", () => {
    const { commands, menus } = manifest.contributes;
    const hidden = new Set(menus.commandPalette.filter((item) => item.when === "false").map((item) => item.command));
    const titles = commands.filter((item) => !hidden.has(item.command)).map((item) => item.title);
    expect(titles.filter((title, index) => titles.indexOf(title) !== index)).toEqual([]);
    expect(titles).toEqual(expect.arrayContaining(["Refresh Spy Objects", "Refresh Page Tree", "Open Project Settings"]));
    expect([...hidden]).toEqual(expect.arrayContaining(["wintestkit.checkPage", "wintestkit.checkElement", "wintestkit.spy.revealRelocation"]));
  });
});
