import { beforeEach, describe, expect, it, vi } from "vitest";
import { existsSync } from "node:fs";
import { mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import * as os from "node:os";
import * as path from "node:path";
import type { Preferences } from "../../src/preferences";
import type * as vscode from "vscode";

const mocks = vi.hoisted(() => ({
  parts: [] as { name: string; run: () => Promise<Record<string, string>> }[],
  folder: "",
  answers: [] as (string | undefined)[],
  information: vi.fn(),
  execute: vi.fn(async () => {}),
  saveDialog: vi.fn(),
  documents: [] as { uri: { scheme: string; fsPath: string }; isDirty: boolean; save: () => Promise<void> }[],
  tabs: [] as { input: unknown }[],
  close: vi.fn(async () => {}),
}));
vi.mock("vscode", () => {
  class TabInputText { constructor(readonly uri: unknown) {} }
  return {
    TabInputText,
    version: "test", Uri: { file: (fsPath: string) => ({ scheme: "file", fsPath }) },
    commands: { executeCommand: mocks.execute },
    workspace: {
      getConfiguration: () => ({ get: () => "info" }), workspaceFolders: [], textDocuments: mocks.documents,
      openTextDocument: async (uri: unknown) => { mocks.tabs.push({ input: new TabInputText(uri) }); return {}; },
    },
    window: {
      showQuickPick: async (items: { id: string }[]) => items.filter((item) => ["settings", "trace"].includes(item.id)),
      showInputBox: async () => "", showTextDocument: async () => {}, showSaveDialog: mocks.saveDialog,
      showInformationMessage: async (...args: unknown[]) => { mocks.information(...args); return mocks.answers.shift(); },
      tabGroups: { get all() { return [{ tabs: mocks.tabs }]; }, close: mocks.close },
    },
  };
});
vi.mock("../../src/python", () => ({ getInterpreter: vi.fn(), checkWintestkit: vi.fn() }));
vi.mock("../../src/diagnostics/collect", () => ({ collect: async (dir: string, _summary: unknown, _description: string, parts: typeof mocks.parts) => { mocks.parts = parts; mocks.folder = dir; await (await import("node:fs/promises")).writeFile((await import("node:path")).join(dir, "README.md"), "collected"); }, injectorLogPart: vi.fn() }));
import { saveDiagnostics } from "../../src/diagnostics/command";
import { DiagnosticsReviews } from "../../src/diagnostics/review";

beforeEach(() => {
  vi.clearAllMocks();
  mocks.answers.length = mocks.documents.length = mocks.tabs.length = 0;
  mocks.close.mockImplementation(async () => { mocks.tabs.length = 0; });
});

describe("diagnostics preferences", () => {
  it("collects the redacted preferences snapshot and the last trace", async () => {
    const dir = await mkdtemp(path.join(os.tmpdir(), "spy-diagnostics-"));
    const file = path.join(dir, "trace.jsonl");
    try {
      await writeFile(file, "trace data");
      const preferences = { get: (key: string) => key === "spy.lastTraceFile" ? file : "", snapshot: () => ({ token: { value: "secret", scope: "personal" }, "spy.showTemplateParts": { value: true, scope: "workspace" } }) } as unknown as Preferences;
      const context = { extension: { packageJSON: { version: "1", contributes: { configuration: { properties: { "wintestkit.server.logLevel": {} } } } } }, logUri: { fsPath: dir } } as unknown as vscode.ExtensionContext;
      mocks.answers.push("Discard");
      await saveDiagnostics(context, undefined, () => ({}), preferences, new DiagnosticsReviews());
      const settings = await mocks.parts.find((part) => part.name === "VS Code settings")!.run();
      expect(JSON.parse(settings["settings/wintestkit-preferences.json"])).toEqual({ token: "<redacted>", "spy.showTemplateParts": { value: true, scope: "workspace" } });
      expect(await mocks.parts.find((part) => part.name === "Spy trace")!.run()).toEqual({ "logs/spy-trace.jsonl": "trace data" });
    } finally { await rm(dir, { recursive: true, force: true }); }
  });
});

describe("reviewing the collected files", () => {
  const preferences = { get: () => "", snapshot: () => ({}) } as unknown as Preferences;
  const context = { extension: { packageJSON: { version: "1", contributes: { configuration: { properties: {} } } } }, logUri: { fsPath: os.tmpdir() } } as unknown as vscode.ExtensionContext;
  const collectFiles = async (...answers: (string | undefined)[]) => {
    mocks.answers.push(...answers);
    const reviews = new DiagnosticsReviews();
    await saveDiagnostics(context, undefined, () => ({}), preferences, reviews);
    return { reviews, folder: mocks.folder, readme: { scheme: "file", fsPath: path.join(mocks.folder, "README.md") } as unknown as vscode.Uri };
  };
  const offered = () => (mocks.execute.mock.calls as unknown[][]).filter(([name]) => name === "setContext").at(-1)?.[2];

  it("keeps the files when the message is closed, and saves them from the page's own button", async () => {
    const { reviews, folder, readme } = await collectFiles(undefined);
    expect(existsSync(folder)).toBe(true);
    expect(offered()).toEqual([folder]);
    expect(mocks.information.mock.calls[0]?.[0]).toContain("Save Zip… is still at the top right of README.md");

    const zipFile = path.join(os.tmpdir(), path.basename(folder) + "-test.zip");
    mocks.saveDialog.mockResolvedValue({ fsPath: zipFile });
    const save = vi.fn(async () => { await writeFile(readme.fsPath, "what I typed"); });
    mocks.documents.push({ uri: readme as unknown as { scheme: string; fsPath: string }, isDirty: true, save });
    try {
      await expect(reviews.save(readme)).resolves.toBe(true);
      expect(save).toHaveBeenCalled();
      expect((await readFile(zipFile)).length).toBeGreaterThan(0);
    } finally { await rm(zipFile, { force: true }); }
    expect(mocks.close).toHaveBeenCalled();
    expect(existsSync(folder)).toBe(false);
    expect(offered()).toEqual([]);
  });

  it("keeps the files when no zip is chosen, and deletes them with Discard", async () => {
    mocks.saveDialog.mockResolvedValue(undefined);
    const { reviews, folder, readme } = await collectFiles(undefined);
    await expect(reviews.save(readme)).resolves.toBe(false);
    expect(existsSync(folder)).toBe(true);
    await rm(folder, { recursive: true });

    const discarded = await collectFiles("Discard");
    expect(existsSync(discarded.folder)).toBe(false);
    expect(offered()).toEqual([]);
  });

  it("deletes files without an open page when the window closes; an open page comes back with its button", async () => {
    const { reviews, folder } = await collectFiles(undefined);
    reviews.dispose();
    expect(existsSync(folder)).toBe(true);
    const reopened = new DiagnosticsReviews();
    expect(offered()).toEqual([folder]);
    mocks.tabs.length = 0;
    reopened.dispose();
    expect(existsSync(folder)).toBe(false);
  });
});
