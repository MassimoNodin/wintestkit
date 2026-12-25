import { existsSync, readFileSync, readdirSync } from "node:fs";
import { describe, expect, it } from "vitest";

const readme = readFileSync("README.md", "utf8");
const manifest = JSON.parse(readFileSync("package.json", "utf8")) as { contributes: { commands: { title: string }[] } };

describe("the Marketplace README", () => {
  it("names only commands that exist", () => {
    const titles = new Set(manifest.contributes.commands.map((command) => command.title));
    const named = [...readme.matchAll(/WinTestKit: ([^|*\n]+?)(?: \||\*\*)/g)]
      // "Launch App / Close App" and "Enable / Disable for This Workspace" name two commands each.
      .flatMap(([, name]) => name === "Enable / Disable for This Workspace" ? ["Enable for This Workspace", "Disable for This Workspace"] : name.split(" / "));
    expect(named.length).toBeGreaterThan(10);
    expect(named.filter((name) => !titles.has(name.trim()))).toEqual([]);
  });
  it("links every feature page, and no page that is not there", () => {
    const linked = new Set([...readme.matchAll(/docs\/features\/([\w-]+\.md)/g)].map((match) => match[1]));
    expect([...linked].filter((page) => !existsSync("../docs/features/" + page))).toEqual([]);
    const pages = readdirSync("../docs/features").filter((page) => page !== "README.md");
    expect(pages.filter((page) => !linked.has(page))).toEqual([]);
  });
});
