import { describe, expect, it, vi } from "vitest";
vi.mock("vscode", () => ({ EventEmitter: class { listeners: ((value: unknown) => void)[] = []; event = (fn: (value: unknown) => void) => { this.listeners.push(fn); return { dispose() {} }; }; fire(value: unknown) { this.listeners.forEach((fn) => fn(value)); } dispose() {} } }));
import * as vscode from "vscode";
import { Preferences, splitRunArgs, validatePreference } from "../../src/preferences";
function state(): vscode.Memento { const values = new Map<string, unknown>(); return { get: (key: string) => values.get(key), update: async (key: string, value: unknown) => { if (value === undefined) values.delete(key); else values.set(key, value); }, keys: () => [...values.keys()] } as vscode.Memento; }
describe("preferences", () => {
  it("resolves scopes, resets overrides, protects personal preferences and copies arrays", async () => {
    const p = new Preferences(state(), state());
    expect(p.get("reports.keep")).toBe(20);
    await p.set("reports.keep", 4); await p.set("reports.keep", 5, "workspace"); await p.set("reports.keep", 6);
    expect(p.get("reports.keep")).toBe(6); expect(p.scopeOf("reports.keep")).toBe("workspace");
    await p.reset("reports.keep"); expect(p.get("reports.keep")).toBe(4); await p.clear("reports.keep"); expect(p.get("reports.keep")).toBe(20);
    await expect(p.set("spy.traceFile", "", "workspace")).rejects.toThrow();
    const a = p.get("spy.basicProperties"); a.push("extra"); expect(p.get("spy.basicProperties")).not.toContain("extra");
  });
  it("validates values and filters protected flags including abbreviations and values", () => {
    expect(validatePreference("codeLens.mode", "bad")).toBe("CodeLens must be All, Classes only or Off.");
    expect(validatePreference("highlight.durationMs", 201.5)).toContain("whole number");
    expect(validatePreference("reports.keep", 0)).toContain("at least 1");
    expect(validatePreference("run.extraArgs", [1])).toContain("list of text values");
    expect(splitRunArgs(["--foo", "--report=x", "--ev", "file", "--", "--wtk-no-rep", "-x"])).toEqual({ allowed: ["--foo", "--", "-x"], blocked: ["--report=x", "--ev", "file", "--wtk-no-rep"] });
  });
  it("keeps one kind of boxes on at a time", async () => {
    const p = new Preferences(state(), state()), seen: string[] = []; p.onDidChange((key) => seen.push(key));
    const on = () => [p.get("spy.showParentBoxes"), p.get("spy.showPageBoxes")];
    await p.set("spy.showParentBoxes", true); expect(on()).toEqual([true, false]);
    await p.set("spy.showPageBoxes", true, "workspace"); expect(on()).toEqual([false, true]);
    await p.set("spy.showParentBoxes", true); expect(on()).toEqual([true, false]);
    await p.set("spy.showParentBoxes", false); expect(on()).toEqual([false, false]);
    expect(seen).toEqual(["spy.showParentBoxes", "spy.showPageBoxes", "spy.showParentBoxes", "spy.showParentBoxes", "spy.showPageBoxes", "spy.showParentBoxes"]);
  });
  it("only emits when the effective value changes", async () => {
    const p = new Preferences(state(), state()), seen: string[] = []; p.onDidChange((key) => seen.push(key));
    await p.set("reports.keep", 20); await p.set("reports.keep", 3, "workspace"); await p.set("reports.keep", 4, "personal"); await p.reset("reports.keep");
    expect(seen).toEqual(["reports.keep", "reports.keep"]);
  });
});
