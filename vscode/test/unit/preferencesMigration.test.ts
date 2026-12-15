import { describe, expect, it, vi } from "vitest";
const env = vi.hoisted(() => ({ files: new Map<string, string>(), trusted: true }));
vi.mock("vscode", () => {
  class FileSystemError extends Error { code = "FileNotFound"; }
  return { FileSystemError, EventEmitter: class { event = () => ({ dispose() {} }); fire() {} dispose() {} }, Uri: { joinPath: (root: { fsPath: string }, name: string) => ({ fsPath: root.fsPath + "/" + name }) }, workspace: { get isTrusted() { return env.trusted; }, fs: { readFile: async (uri: { fsPath: string }) => { if (!env.files.has(uri.fsPath)) throw new FileSystemError(); return Buffer.from(env.files.get(uri.fsPath)!); }, writeFile: async (uri: { fsPath: string }, bytes: Uint8Array) => { env.files.set(uri.fsPath, Buffer.from(bytes).toString()); } } } };
});
import * as vscode from "vscode";
import { Preferences } from "../../src/preferences";
import { migrateHighlightActions, migrateSettings, type LegacySettings } from "../../src/preferencesMigration";
function state(): vscode.Memento { const values = new Map<string, unknown>(); return { get: (key: string) => values.get(key), update: vi.fn(async (key: string, value: unknown) => { if (value === undefined) values.delete(key); else values.set(key, value); }), keys: () => [...values.keys()] } as vscode.Memento; }
const log = { info: vi.fn(), error: vi.fn() };
describe("legacy migration", () => {
  it("migrates mappings, honours stored values and is idempotent", async () => {
    const personal = state(), workspace = state(), p = new Preferences(personal, workspace);
    await p.set("reports.keep", 42);
    const entries: Record<string, { globalValue?: unknown; workspaceValue?: unknown; folderValues: unknown[] }> = {
      "codeLens.enabled": { globalValue: false, workspaceValue: true, folderValues: [] }, "codeLens.classOnly": { globalValue: true, folderValues: [] },
      "keepRunReports": { globalValue: 5, workspaceValue: 8, folderValues: [] }, "openReportOnFailure": { globalValue: false, folderValues: [] },
      "run.extraArgs": { globalValue: ["--report", "x"], folderValues: [] }, "highlight.durationMs": { globalValue: 2100, folderValues: [] },
      "spy.suppressGetterWarning": { workspaceValue: true, folderValues: [true] }, "spy.traceFile": { globalValue: "trace.json", folderValues: [] },
      "spy.basicProperties": { globalValue: ["Standard/Width"], folderValues: [] }, "spy.showTemplateParts": { globalValue: true, folderValues: [] },
      "spy.showRefreshCounts": { workspaceValue: true, folderValues: [] }, "spy.bringWindowToFront": { globalValue: true, folderValues: [] },
      "spy.markDefinedObjects": { globalValue: false, folderValues: [] }, "promptDisablePytestExplorer": { workspaceValue: false, folderValues: [] },
    };
    const legacy: LegacySettings = { inspect: (key) => entries[key] ?? { folderValues: [] } };
    await migrateSettings(p, legacy, personal, workspace, log);
    expect(p.get("codeLens.mode")).toBe("classes"); expect(p.get("reports.keep")).toBe(8); await p.reset("reports.keep"); expect(p.get("reports.keep")).toBe(42);
    expect(p.get("spy.readGettersWithoutAsking")).toBe(false); expect(p.get("run.extraArgs")).toEqual(["--report", "x"]); expect(p.get("spy.lastTraceFile")).toBe(p.get("spy.traceFile"));
    expect(p.get("spy.basicProperties")).toEqual(["Standard/Width"]); expect(p.get("spy.showTemplateParts")).toBe(true); expect(p.get("spy.showRefreshCounts")).toBe(true); expect(p.get("spy.bringWindowToFront")).toBe(true); expect(p.get("spy.markDefinedObjects")).toBe(false); expect(p.get("pytestPrompt.dontAsk")).toBe(true); expect(p.get("highlight.durationMs")).toBe(2100); expect(p.get("reports.openOnFailure")).toBe(false);
    vi.mocked(personal.update).mockClear(); vi.mocked(workspace.update).mockClear(); await migrateSettings(p, legacy, personal, workspace, log); expect(personal.update).not.toHaveBeenCalled(); expect(workspace.update).not.toHaveBeenCalled();
  });
  it("skips disagreeing folders", async () => { const a = state(), b = state(), p = new Preferences(a,b); await migrateSettings(p, { inspect: (key) => ({ folderValues: key === "keepRunReports" ? [4, 5] : [] }) }, a, b, log); expect(p.get("reports.keep")).toBe(20); });
  it("migrates YAML only when trusted and never marks invalid YAML", async () => {
    env.files.clear(); const memory = state(); const root = { fsPath: "/project", toString: () => "project" } as vscode.Uri;
    env.trusted = false; await migrateHighlightActions([root], () => true, memory, log); expect(memory.keys()).toEqual([]);
    env.trusted = true; env.files.set("/project/wintestkit.local.yaml", "highlight_actions: [\n"); await migrateHighlightActions([root], () => true, memory, log); expect(memory.keys()).toEqual([]);
    env.files.set("/project/wintestkit.local.yaml", "highlight_actions: false\n"); await migrateHighlightActions([root], () => true, memory, log); expect(env.files.get("/project/wintestkit.local.yaml")).toContain("false");
    const second = state(); env.files.delete("/project/wintestkit.local.yaml"); await migrateHighlightActions([root], () => true, second, log); expect(env.files.get("/project/wintestkit.local.yaml")).toContain("highlight_actions: true");
  });
});
