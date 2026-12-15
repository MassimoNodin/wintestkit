import { describe, expect, it, vi } from "vitest";
import { mkdtemp, rm, writeFile } from "node:fs/promises";
import * as os from "node:os";
import * as path from "node:path";
import type { Preferences } from "../../src/preferences";
import type * as vscode from "vscode";

const mocks = vi.hoisted(() => ({ parts: [] as { name: string; run: () => Promise<Record<string, string>> }[] }));
vi.mock("vscode", () => ({
  version: "test", Uri: { file: (fsPath: string) => ({ fsPath }) },
  workspace: { getConfiguration: () => ({ get: () => "info" }), openTextDocument: async () => ({}), workspaceFolders: [] },
  window: { showQuickPick: async (items: { id: string }[]) => items.filter((item) => ["settings", "trace"].includes(item.id)), showInputBox: async () => "", showTextDocument: async () => {}, showInformationMessage: async () => "Cancel" },
}));
vi.mock("../../src/python", () => ({ getInterpreter: vi.fn(), checkWintestkit: vi.fn() }));
vi.mock("../../src/diagnostics/collect", () => ({ collect: async (_dir: string, _summary: unknown, _description: string, parts: typeof mocks.parts) => { mocks.parts = parts; }, injectorLogPart: vi.fn() }));
import { saveDiagnostics } from "../../src/diagnostics/command";

describe("diagnostics preferences", () => {
  it("collects the redacted preferences snapshot and the last trace", async () => {
    const dir = await mkdtemp(path.join(os.tmpdir(), "spy-diagnostics-"));
    const file = path.join(dir, "trace.jsonl");
    try {
      await writeFile(file, "trace data");
      const preferences = { get: (key: string) => key === "spy.lastTraceFile" ? file : "", snapshot: () => ({ token: { value: "secret", scope: "personal" }, "spy.showTemplateParts": { value: true, scope: "workspace" } }) } as unknown as Preferences;
      const context = { extension: { packageJSON: { version: "1", contributes: { configuration: { properties: { "wintestkit.server.logLevel": {} } } } } }, logUri: { fsPath: dir } } as unknown as vscode.ExtensionContext;
      await saveDiagnostics(context, undefined, () => ({}), preferences);
      const settings = await mocks.parts.find((part) => part.name === "VS Code settings")!.run();
      expect(JSON.parse(settings["settings/wintestkit-preferences.json"])).toEqual({ token: "<redacted>", "spy.showTemplateParts": { value: true, scope: "workspace" } });
      expect(await mocks.parts.find((part) => part.name === "Spy trace")!.run()).toEqual({ "logs/spy-trace.jsonl": "trace data" });
    } finally { await rm(dir, { recursive: true, force: true }); }
  });
});
