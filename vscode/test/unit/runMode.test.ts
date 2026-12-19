import { describe, expect, it, vi } from "vitest";
import { effectiveRunMode, initializeRunMode, onDidChangeRunMode, pickedRunMode, setRunMode } from "../../src/testing/runMode";
import { runArguments } from "../../src/testing/runner";
import { debugConfiguration } from "../../src/testing/debug";
vi.mock("vscode", () => ({}));
const root = (path: string) => ({ toString: () => path }) as never;
describe("Testing tab run mode", () => {
  it("follows project configuration until a choice is saved per root and fires changes", async () => {
    const values = new Map<string, unknown>();
    initializeRunMode({ get: (key: string) => values.get(key), update: async (key: string, value: unknown) => { values.set(key, value); } } as never);
    const a = root("file:///a");
    const b = root("file:///b");
    const listener = vi.fn();
    const subscription = onDidChangeRunMode(listener);
    expect(effectiveRunMode(a, "attach")).toBe("attach");
    expect(effectiveRunMode(a, undefined)).toBe("per-test");
    expect(pickedRunMode(a)).toBeUndefined();
    await setRunMode(a, "per-test");
    expect(effectiveRunMode(a, "attach")).toBe("per-test");
    expect(effectiveRunMode(b, "attach")).toBe("attach");
    expect(listener).toHaveBeenCalledWith(a);
    subscription.dispose();
  });
  it.each([[[]], [["--launch=attach"]], [["--wtk-launch", "attach"]], [["--", "--wtk-launch=attach"]]])("honours explicit launch arguments %j for run and debug", (extra) => {
    const run = runArguments("url", [], extra, false, false, undefined, "per-test");
    const debug = debugConfiguration("root", "python", "url", [], { extraArgs: extra, mode: "per-test" }).args as string[];
    expect(run.includes("per-test")).toBe(extra.length === 0);
    expect(debug.includes("per-test")).toBe(extra.length === 0);
  });
  it("does not pass a mode before a pick", () => {
    expect(runArguments("url", [], [])).not.toContain("--launch");
    expect(debugConfiguration("root", "python", "url", []).args).not.toContain("--launch");
  });
});
