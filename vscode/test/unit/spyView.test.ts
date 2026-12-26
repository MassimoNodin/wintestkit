import { readFileSync } from "node:fs";
import { runInNewContext } from "node:vm";
import * as path from "node:path";
import type * as vscode from "vscode";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { Projects } from "../../src/projects";
import type { ServerManager } from "../../src/server/serverManager";
import type { SetupMonitor } from "../../src/setup/monitor";
import type { TourView } from "../../src/setup/tour";
import { DEFAULT_BASIC_PROPERTIES, normalizeBasicProperties } from "../../src/spy/basicProperties";
import type { Preferences, PreferenceKey } from "../../src/preferences";

const mocks = vi.hoisted(() => ({
  request: vi.fn(),
  notifications: new Map<string, (value: unknown) => void>(),
  clipboard: vi.fn(),
  command: vi.fn(),
  commands: new Map<string, (...args: unknown[]) => unknown>(),
  information: vi.fn(() => Promise.resolve(undefined)),
  save: vi.fn(), quickPick: vi.fn(), extraPreferences: new Map<string, unknown>(),
  icons: vi.fn(() => Promise.resolve({} as Record<string, string>)),
  previews: vi.fn(() => Promise.resolve(undefined as unknown)),
  activeEditor: undefined as
    { document: { uri: { fsPath: string; toString(): string } } } | undefined,
  editorListeners: [] as Array<() => void>,
  windowState: new Set<(state: { focused: boolean }) => void>(),
  markers: true,
  bringToFront: false,
  templateParts: false,
  updateConfig: vi.fn<(key: string, value: unknown, target?: number) => Promise<void>>(() => Promise.resolve()),
  saveListeners: [] as Array<(document: { languageId: string }) => void>,
  configListeners: [] as Array<
    (event: { affectsConfiguration(key: string): boolean }) => void
  >,
  showPreview: vi.fn<(view: string, dataUrl: string) => Promise<void>>(() => Promise.resolve()),
  disposeViewer: vi.fn(),
  warning: vi.fn<(message: string) => Promise<string | undefined>>(() => Promise.resolve(undefined)),
  basicProperties: [] as unknown,
  providerRegistrations: [] as unknown[][],
  projectListeners: [] as Array<() => void>,
  openDocument: vi.fn((uri: unknown) => Promise.resolve({ uri })),
  showDocument: vi.fn(() => Promise.resolve(undefined)),
  recover: vi.fn(() => Promise.resolve(false)),
  failure: vi.fn(() => Promise.resolve()),
}));
vi.mock("../../src/editor/appRecovery", () => ({ recoverStoppedApp: mocks.recover }));
vi.mock("../../src/plainFailure", () => ({ plainFailure: mocks.failure }));
vi.mock("../../src/spy/appIcons", () => ({
  readApplicationIcons: mocks.icons,
}));
vi.mock("../../src/spy/previewViewer", () => ({
  PreviewViewer: class {
    show = mocks.showPreview;
    dispose = mocks.disposeViewer;
  },
}));
vi.mock("../../src/spy/objectPreviews", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../src/spy/objectPreviews")>()),
  readObjectPreview: mocks.previews,
}));
vi.mock("vscode", () => ({
  ConfigurationTarget: { Global: 1 },
  QuickPickItemKind: { Separator: -1 },
  Position: class {
    constructor(
      readonly line: number,
      readonly character: number,
    ) {}
  },
  Range: class {
    constructor(
      readonly start: unknown,
      readonly end: unknown,
    ) {}
  },
  workspace: {
    isTrusted: true,
    getConfiguration: () => ({
      get: (key: string, fallback: boolean) =>
        key === "bringWindowToFront"
          ? mocks.bringToFront
          : key === "showTemplateParts"
            ? mocks.templateParts
            : key === "basicProperties"
            ? mocks.basicProperties
            : mocks.markers && fallback,
      update: mocks.updateConfig,
    }),
    onDidChangeConfiguration: (
      listener: (event: { affectsConfiguration(key: string): boolean }) => void,
    ) => {
      mocks.configListeners.push(listener);
      return { dispose() {} };
    },
    onDidSaveTextDocument: (listener: (document: { languageId: string }) => void) => { mocks.saveListeners.push(listener); return { dispose() {} }; },
    openTextDocument: mocks.openDocument,
  },
  Uri: {
    file: (fsPath: string) => ({ fsPath }),
    joinPath: (uri: { fsPath: string }, ...parts: string[]) => ({
      fsPath: [uri.fsPath, ...parts].join("/"),
      toString() {
        return this.fsPath;
      },
    }),
  },
  window: {
    get activeTextEditor() {
      return mocks.activeEditor;
    },
    registerWebviewViewProvider: (...args: unknown[]) => {
      mocks.providerRegistrations.push(args);
      return { dispose() {} };
    },
    onDidChangeWindowState: (callback: (state: { focused: boolean }) => void) => {
      mocks.windowState.add(callback);
      return { dispose: () => mocks.windowState.delete(callback) };
    },
    onDidChangeActiveTextEditor: (callback: () => void) => {
      mocks.editorListeners.push(callback);
      return {
        dispose() {
          const index = mocks.editorListeners.indexOf(callback);
          if (index >= 0) mocks.editorListeners.splice(index, 1);
        },
      };
    },
    showInformationMessage: mocks.information,
    showSaveDialog: mocks.save, showQuickPick: mocks.quickPick,
    showWarningMessage: mocks.warning,
    showTextDocument: mocks.showDocument,
  },
  commands: {
    registerCommand: (
      name: string,
      handler: (...args: unknown[]) => unknown,
    ) => {
      mocks.commands.set(name, handler);
      return {
        dispose() {
          mocks.commands.delete(name);
        },
      };
    },
    executeCommand: mocks.command,
  },
  env: { clipboard: { writeText: mocks.clipboard } },
}));
import { SpyView, retryRevealBusy } from "../../src/spy/spyView";
import { RpcError } from "../../src/server/jsonrpc";

describe("Spy view bridge", () => {
  const openProperties = async () => {
    const sent: Array<{ type: string; [key: string]: unknown }> = [];
    let receive: (value: unknown) => void = () => {};
    const view = { visible: true, webview: {
      html: "", options: {}, cspSource: "source", asWebviewUri: (uri: unknown) => uri,
      postMessage: (message: { type: string }) => { sent.push(message); return Promise.resolve(true); },
      onDidReceiveMessage: (callback: typeof receive) => { receive = callback; return { dispose() {} }; },
    }, onDidChangeVisibility: () => ({ dispose() {} }), onDidDispose: () => ({ dispose() {} }) };
    const registration = mocks.providerRegistrations.find(([id]) => id === "wintestkit.properties")!;
    await (registration[1] as vscode.WebviewViewProvider).resolveWebviewView(view as unknown as vscode.WebviewView, {} as never, {} as never);
    receive({ type: "propertiesReady" });
    return { sent, receive };
  };
  beforeEach(() => {
    vi.clearAllMocks();
    mocks.notifications.clear();
    mocks.commands.clear();
    mocks.activeEditor = undefined;
    mocks.markers = true;
    mocks.bringToFront = false;
    mocks.templateParts = false;
    mocks.configListeners.splice(0, mocks.configListeners.length);
    mocks.editorListeners.splice(0, mocks.editorListeners.length);
    mocks.providerRegistrations.splice(0);
    mocks.basicProperties = [...DEFAULT_BASIC_PROPERTIES];
    mocks.extraPreferences.clear(); mocks.save.mockReset(); mocks.quickPick.mockReset();
    // The fake settings keep what is written, as VS Code does; undefined drops the user's value, so the default applies.
    mocks.updateConfig.mockReset().mockImplementation((key: string, value: unknown) => {
      if (key === "spy.basicProperties") mocks.basicProperties = value === undefined ? [...DEFAULT_BASIC_PROPERTIES] : value;
      return Promise.resolve();
    });
    mocks.warning.mockClear();
    mocks.projectListeners.splice(0);
    mocks.saveListeners.splice(0);
    mocks.previews.mockReset().mockResolvedValue(undefined);
  });
  it("keeps the Spy paused for overlapping runs and restores its selection after reattachment", async () => {
    const fixture = await create();
    const process = { pid: 42, creationTimeUtc: "start" };
    const inspector = { sessionInfo: { process }, resumeAfterTests: vi.fn(), attachTree: vi.fn(async () => { inspector.sessionInfo = { process }; return true; }) };
    const panel = { pauseForTests: vi.fn(async () => { inspector.sessionInfo = undefined as never; }), resumeAfterTests: vi.fn() };
    const host = fixture.provider as unknown as { project: unknown; client: unknown; managedInspector: unknown; managedPanel: unknown; rootNodes: unknown[]; recoverStale: (process: unknown, keep: boolean) => Promise<void> };
    host.project = { root: { toString: () => "demo" } }; host.client = fixture.client;
    host.managedInspector = inspector; host.managedPanel = panel;
    host.rootNodes = [{ nodeId: "window", info: { processId: 42 } }];
    mocks.request.mockImplementation(async (method: string) => method === "app.status" ? { running: true, pids: [42] } : {});
    const recovery = vi.spyOn(host, "recoverStale").mockResolvedValue();
    const project = host.project as never;
    const first = await fixture.provider.pauseForTests(project);
    const second = await fixture.provider.pauseForTests(project);
    expect(panel.pauseForTests).toHaveBeenCalledOnce();
    await first();
    expect(panel.resumeAfterTests).not.toHaveBeenCalled();
    expect(inspector.attachTree).not.toHaveBeenCalled();
    await second();
    expect(panel.resumeAfterTests).toHaveBeenCalledOnce();
    expect(inspector.attachTree).toHaveBeenCalledWith("window", process, true);
    expect(recovery).toHaveBeenCalledWith(process, true);
  });
  it("refreshes the Spy when the application closes during a run", async () => {
    const fixture = await create();
    const process = { pid: 42, creationTimeUtc: "start" };
    const inspector = { sessionInfo: { process }, resumeAfterTests: vi.fn(), attachTree: vi.fn() };
    const panel = { pauseForTests: vi.fn(async () => {}), resumeAfterTests: vi.fn() };
    const host = fixture.provider as unknown as { project: unknown; client: unknown; managedInspector: unknown; managedPanel: unknown };
    host.project = { root: { toString: () => "demo" } }; host.client = fixture.client; host.managedInspector = inspector; host.managedPanel = panel;
    mocks.request.mockResolvedValue({ running: false, pids: [] });
    const refresh = vi.spyOn(fixture.provider, "refresh").mockResolvedValue();
    const resume = await fixture.provider.pauseForTests(host.project as never);
    await resume();
    expect(refresh).toHaveBeenCalledOnce();
    expect(inspector.attachTree).not.toHaveBeenCalled();
  });
  it("recovers a stale managed tree node once and exposes retry if recovery also fails", async () => {
    mocks.request.mockImplementation(async (method: string) => {
      if (method === "inspect.children") throw new RpcError(-32000, "stale", { code: "objectStale" });
      if (method === "inspect.refresh") return { nodes: [], status: { running: false } };
      return [];
    });
    const fixture = await create();
    await fixture.provider.refresh();
    const internal = fixture.provider as unknown as {
      recovering: boolean;
      recoverStale: (process?: unknown, keepSession?: boolean) => Promise<void>;
      showChildren: (client: typeof fixture.client, nodeId: string) => Promise<void>;
    };
    const recovery = vi.spyOn(internal, "recoverStale").mockResolvedValue();
    await internal.showChildren(fixture.client, 'wpf:["s","o",1]');
    expect(recovery).toHaveBeenCalledOnce();
    expect(recovery).toHaveBeenCalledWith(undefined, true);
    internal.recovering = true;
    await internal.showChildren(fixture.client, 'wpf:["s","o",1]');
    expect(recovery).toHaveBeenCalledOnce();
    expect(fixture.sent).toContainEqual(expect.objectContaining({ type: "children", blocked: expect.objectContaining({ code: "childrenUnavailable" }) }));
  });
  it("uses the object tree and handles paged, UIA, and blocked responses", async () => {
    const update = vi.fn(async () => {});
    const memory = { get: () => undefined, update };
    const first = { nodeId: "a", info: { controlType: "Button", name: "A" }, hasChildren: false, source: "wpf", identity: { type: "Demo.Button", xName: "A" } };
    const second = { ...first, nodeId: "b" };
    mocks.request.mockImplementation(async (method: string, params?: { nodeId?: string; pageToken?: string }) => {
      if (method === "inspect.children") {
        if (params?.nodeId === "blocked") return { blocked: { code: "policy", hint: "Enable it" } };
        if (params?.nodeId === "attach") return (params as { tree?: string }).tree ? { attachRequired: true, process: { pid: 42, creationTimeUtc: "start" } } : [first];
        if (params?.nodeId === "uia") return [first];
        return params?.pageToken ? { nodes: [second] } : { nodes: [first], nextPageToken: "next" };
      }
      if (method === "inspect.refresh") return { nodes: [], status: { running: false } };
      if (method === "inspect.managed.identify") return { process: { pid: 42, creationTimeUtc: "start" }, executable: "Other.exe", architecture: "x64", appUnderTest: false };
      return {};
    });
    mocks.warning.mockResolvedValue("Cancel");
    const fixture = await create(undefined, undefined, memory, true);
    await fixture.provider.refresh();
    fixture.receive({ type: "expand", nodeId: "wpf" });
    await vi.waitFor(() => expect(fixture.sent).toContainEqual(expect.objectContaining({ type: "children", nodeId: "wpf", nextPageToken: "next", nodes: [first] })));
    fixture.receive({ type: "treeMore", nodeId: "wpf", pageToken: "next" });
    await vi.waitFor(() => expect(fixture.sent).toContainEqual(expect.objectContaining({ type: "children", nodeId: "wpf", append: true, nodes: [second], nextPageToken: undefined })));
    fixture.receive({ type: "expand", nodeId: "uia" });
    fixture.receive({ type: "expand", nodeId: "blocked" });
    fixture.receive({ type: "expand", nodeId: "attach" });
    await vi.waitFor(() => expect(fixture.sent).toContainEqual({ type: "wpfDetails", nodeId: "attach", missing: true }));
    await vi.waitFor(() => expect(fixture.sent).toContainEqual(expect.objectContaining({ type: "children", nodeId: "blocked", blocked: expect.objectContaining({ code: "policy", hint: "Enable it" }) })));
    await vi.waitFor(() => expect(fixture.sent).toContainEqual(expect.objectContaining({ type: "children", nodeId: "uia", nodes: [first] })));
    expect(mocks.request).toHaveBeenCalledWith("inspect.children", { nodeId: "wpf", tree: "objects", pageToken: "next" });
    fixture.provider.dispose();
  });
  it("shows a node-level error when fallback enumeration fails", async () => {
    const process = { pid: 99701, creationTimeUtc: "run" };
    mocks.warning.mockResolvedValue("Cancel");
    mocks.request.mockImplementation(async (method: string, params?: { tree?: string }) => {
      if (method === "inspect.children") {
        if (params?.tree) return { attachRequired: true, process };
        throw new Error("UI Automation failed");
      }
      if (method === "inspect.managed.identify") return { process, executable: "App.exe", architecture: "x64", appUnderTest: false };
      if (method === "inspect.refresh") return { nodes: [], status: { running: false } };
      return {};
    });
    const fixture = await create(undefined, undefined, undefined, true);
    fixture.receive({ type: "expand", nodeId: "window" });
    await vi.waitFor(() => expect(fixture.sent).toContainEqual(expect.objectContaining({
      type: "children", nodeId: "window", nodes: [], blocked: expect.objectContaining({ code: "childrenUnavailable", hint: "UI Automation failed" }),
    })));
    fixture.provider.dispose();
  });
  it.each([true, false])("expands the object tree after attach (app under test: %s)", async (appUnderTest) => {
    const process = { pid: appUnderTest ? 99301 : 99302, creationTimeUtc: "run" };
    const child = { nodeId: "wpf-child", info: { name: "Save", controlType: "Button" }, hasChildren: false, source: "wpf" };
    let attached = false;
    mocks.warning.mockResolvedValue("Attach");
    mocks.request.mockImplementation(async (method: string) => {
      if (method === "inspect.children") return attached ? { nodes: [child] } : { attachRequired: true, process };
      if (method === "inspect.managed.identify") return { process, executable: "App.exe", architecture: "x64", appUnderTest };
      if (method === "inspect.managed.attach") { attached = true; return { sessionId: "session", process, state: "ready" }; }
      if (method === "inspect.refresh") return { nodes: [], status: { running: false } };
      return {};
    });
    const fixture = await create(undefined, undefined, undefined, true);
    fixture.receive({ type: "expand", nodeId: "window" });
    await vi.waitFor(() => expect(fixture.sent).toContainEqual(expect.objectContaining({ type: "children", nodeId: "window", nodes: [child] })));
    expect(mocks.request).toHaveBeenCalledWith("inspect.children", { nodeId: "window", tree: "objects" });
    expect(mocks.warning).toHaveBeenCalledTimes(appUnderTest ? 0 : 1);
    fixture.provider.dispose();
  });
  it("retries a busy picked page and clears the waiting phase", async () => {
    const root = { nodeId: "root", hasChildren: true, info: { name: "App", controlType: "Window" } };
    const picked = { nodeId: "picked", info: { name: "Save", controlType: "Button" }, source: "wpf" };
    const hint = "Waiting for bindings to finish…"; let calls = 0;
    mocks.request.mockImplementation(async (method: string) => {
      if (method === "inspect.roots") return [root];
      if (method === "inspect.properties") return { source: "wpf", info: picked.info, properties: {}, ancestors: [root] };
      if (method === "inspect.children") { if (++calls === 1) throw { message: hint, data: { code: "dispatcherUnavailable", hint, details: { reason: "earlierWorkRunning" } } }; return { nodes: [picked] }; }
      return {};
    });
    const fixture = await create(); fixture.receive({ type: "pick" });
    await vi.waitFor(() => expect(latestSession()).toBeTypeOf("string"));
    mocks.notifications.get("spy.picked")?.({ sessionId: latestSession(), node: picked });
    await vi.waitFor(() => expect(fixture.sent).toContainEqual(expect.objectContaining({ type: "selected", nodeId: "picked" })));
    expect(calls).toBe(2);
    expect(fixture.sent).toContainEqual(expect.objectContaining({ type: "progress", phase: expect.stringContaining(hint) }));
    expect(fixture.sent.filter((message) => message.type === "progress").at(-1)).toEqual(expect.objectContaining({ done: true, phase: "" }));
    fixture.provider.dispose();
  });
  it.each([false, true])("restores the Properties selection after a failed reveal (superseded: %s)", async (superseded) => {
    let rejectProperties: (error: Error) => void = () => {};
    mocks.request.mockImplementation((method: string) => method === "inspect.properties"
      ? new Promise((_resolve, reject) => { rejectProperties = reject; })
      : Promise.resolve({}));
    const fixture = await create();
    const select = vi.fn();
    const host = fixture.provider as unknown as {
      client: typeof fixture.client; selection: number; managedPanel: unknown;
      revealPickedPath(client: typeof fixture.client, picked: unknown, announce: boolean): Promise<void>;
    };
    host.client = fixture.client;
    host.managedPanel = { beginPick: vi.fn(), select, dispose: vi.fn() };
    const picked = { node: { nodeId: "picked", info: { name: "Save", controlType: "Button" } } };
    const reveal = host.revealPickedPath(fixture.client, picked, false);
    await vi.waitFor(() => expect(mocks.request).toHaveBeenCalledWith("inspect.properties", expect.anything()));
    if (superseded) host.selection++;
    rejectProperties(new Error("Inspection failed"));
    await expect(reveal).rejects.toThrow();
    if (superseded) expect(select).not.toHaveBeenCalled();
    else expect(select).toHaveBeenCalledWith("picked", undefined);
    fixture.provider.dispose();
  });
  it.each([true, false])("reveals a picked WPF node across pages (found: %s)", async (found) => {
    const root = { nodeId: "root", hasChildren: true, info: { name: "App", controlType: "Window" } };
    const picked = { nodeId: "picked", info: { name: "Save", controlType: "Button" }, source: "wpf" };
    mocks.request.mockImplementation(async (method: string, params?: { pageToken?: string }) => {
      if (method === "inspect.roots") return [root];
      if (method === "inspect.properties") return { source: "wpf", info: picked.info, properties: {}, ancestors: [root] };
      if (method === "inspect.children") return params?.pageToken ? { nodes: found ? [picked] : [] } : { nodes: [], nextPageToken: "page2" };
      return {};
    });
    const fixture = await create(); fixture.receive({ type: "pick" });
    await vi.waitFor(() => expect(latestSession()).toBeTypeOf("string"));
    mocks.notifications.get("spy.picked")?.({ sessionId: latestSession(), node: picked });
    await vi.waitFor(() => expect(fixture.sent).toContainEqual(expect.objectContaining({ type: "selected", nodeId: "picked" })));
    expect(mocks.request).toHaveBeenCalledWith("inspect.children", { nodeId: "root", tree: "objects", pageToken: "page2" });
    expect(fixture.sent.some((message) => message.type === "selected" && !!message.revealNote)).toBe(!found);
    fixture.provider.dispose();
  });
  it.each([
    ["TitleBar", [], "The title bar isn't part of the WPF tree, so its window is selected.", "root"],
    ["Button", [{ nodeId: "bar", info: { name: "", controlType: "TitleBar" } }], "The title bar isn't part of the WPF tree, so its window is selected.", "root"],
    ["Edit", [], "This Edit isn't part of the WPF tree, so the tree shows its window.", "picked"],
  ])("says why a picked %s has no row in the WPF tree", async (controlType, between, note, selected) => {
    const root = { nodeId: "root", hasChildren: true, info: { name: "App", controlType: "Window" } };
    const picked = { nodeId: "picked", info: { name: "", controlType } };
    mocks.request.mockImplementation(async (method: string, params?: { nodeId?: string }) => {
      if (method === "inspect.roots") return [root];
      if (method === "inspect.properties") return params?.nodeId === "root"
        ? { info: root.info, properties: {}, ancestors: [] }
        : { info: picked.info, properties: {}, ancestors: [root, ...between] };
      if (method === "inspect.children") return { nodes: [{ nodeId: "content", source: "wpf", info: { name: "App", controlType: "MainWindow" } }] };
      return {};
    });
    const fixture = await create(); fixture.receive({ type: "pick" });
    await vi.waitFor(() => expect(latestSession()).toBeTypeOf("string"));
    mocks.notifications.get("spy.picked")?.({ sessionId: latestSession(), node: picked, point: { x: 1, y: 1 } });
    await vi.waitFor(() => expect(fixture.sent.filter((message) => message.type === "selected")).toEqual([expect.objectContaining({ nodeId: selected, treeNodeId: "root", revealNote: note })]));
    await vi.waitFor(() => expect(mocks.information).toHaveBeenCalledWith(selected === "root" ? 'Picked Window "App"' : "Picked Edit"));
    fixture.provider.dispose();
  });
  it.each(["xName", "index", "tie"])("reveals recreated managed siblings using %s", async (kind) => {
    const root = { nodeId: "root", info: { controlType: "Window", name: "App" } };
    const managed = (nodeId: string, xName?: string, siblingIndex?: number) => ({
      nodeId, source: "wpf", hasChildren: false,
      identity: { type: "Demo.Button", xName, siblingIndex },
      info: { controlType: "Button", className: "Demo.Button", automationId: "", name: "" },
    });
    const picked = managed("old", kind === "xName" ? "Save" : undefined, kind === "index" ? 1 : undefined);
    const candidates = kind === "xName" ? [managed("one", "Cancel"), managed("two", "Save")]
      : kind === "index" ? [managed("one", undefined, 0), managed("two", undefined, 1)]
      : [managed("one"), managed("two")];
    mocks.request.mockImplementation(async (method: string) => {
      if (method === "inspect.roots") return [root];
      if (method === "inspect.properties") return { source: "wpf", info: picked.info, properties: {}, ancestors: [root] };
      if (method === "inspect.children") return { nodes: candidates };
      return {};
    });
    const fixture = await create(); fixture.receive({ type: "pick" });
    await vi.waitFor(() => expect(latestSession()).toBeTypeOf("string"));
    mocks.notifications.get("spy.picked")?.({ sessionId: latestSession(), node: picked });
    await vi.waitFor(() => expect(fixture.sent).toContainEqual(expect.objectContaining({ type: "selected", nodeId: "old" })));
    const selected = fixture.sent.find((message) => message.type === "selected");
    expect(selected?.treeNodeId).toBe(kind === "tie" ? "root" : "two");
    expect(!!selected?.revealNote).toBe(kind === "tie");
    fixture.provider.dispose();
  });
  it("continues a pick through an intermediate node replaced with the same identity", async () => {
    const info = (controlType: string, name: string) => ({ controlType, name, className: controlType, automationId: name });
    const root = { nodeId: "root", info: info("Window", "App") };
    const oldParent = { nodeId: "old", info: info("Panel", "Content") };
    const newParent = { nodeId: "new", info: info("Panel", "Content") };
    const picked = { nodeId: "picked", info: info("Button", "Save"), source: "wpf" };
    mocks.request.mockImplementation(async (method: string, params?: { nodeId?: string }) => {
      if (method === "inspect.roots") return [root];
      if (method === "inspect.properties") return { source: "wpf", info: picked.info, properties: {}, ancestors: [root, oldParent] };
      if (method === "inspect.children") return { nodes: params?.nodeId === "root" ? [newParent] : [picked] };
      return {};
    });
    const fixture = await create(); fixture.receive({ type: "pick" });
    await vi.waitFor(() => expect(latestSession()).toBeTypeOf("string"));
    mocks.notifications.get("spy.picked")?.({ sessionId: latestSession(), node: picked });
    await vi.waitFor(() => expect(fixture.sent).toContainEqual(expect.objectContaining({ type: "selected", nodeId: "picked", treeNodeId: "picked" })));
    expect(mocks.request).toHaveBeenCalledWith("inspect.children", { nodeId: "new", tree: "objects" });
    fixture.provider.dispose();
  });
  it("reveals a hosted UIA pick through paged WPF ancestors", async () => {
    const root = { nodeId: "root", source: "wpf", hasChildren: true, info: { name: "App", controlType: "Window" } };
    const host = { nodeId: "host", source: "wpf", hasChildren: true, info: { name: "Host", controlType: "Pane" } };
    const picked = { nodeId: "native", source: "uia", info: { name: "Native child", controlType: "Text" } };
    mocks.request.mockImplementation(async (method: string, params?: { nodeId?: string; pageToken?: string }) => {
      if (method === "inspect.roots") return [root];
      if (method === "inspect.properties") return { info: picked.info, properties: {}, ancestors: [root, host] };
      if (method === "inspect.children") return params?.nodeId === "root" ? { nodes: [host] } : params?.pageToken ? { nodes: [picked] } : { nodes: [], nextPageToken: "uia:0" };
      return {};
    });
    const fixture = await create(); fixture.receive({ type: "pick" });
    await vi.waitFor(() => expect(latestSession()).toBeTypeOf("string"));
    mocks.notifications.get("spy.picked")?.({ sessionId: latestSession(), node: picked });
    await vi.waitFor(() => expect(fixture.sent).toContainEqual(expect.objectContaining({ type: "selected", nodeId: "native" })));
    expect(mocks.request).toHaveBeenCalledWith("inspect.children", { nodeId: "host", tree: "objects", pageToken: "uia:0" });
    fixture.provider.dispose();
  });
  it("reveals a mixed picked path with diffs after a tree is loaded", async () => {
    const root = { nodeId: "root", source: "wpf", hasChildren: true, info: { name: "App", controlType: "Window", processId: 42 } };
    const host = { nodeId: "host", source: "wpf", hasChildren: true, info: { name: "Host", controlType: "Pane" } };
    const picked = { nodeId: "native", source: "uia", info: { name: "Native", controlType: "Text" } };
    mocks.request.mockImplementation(async (method: string, params?: { nodeId?: string; pageToken?: string }) => {
      if (method === "inspect.refresh") return { nodes: [root], status: { running: true, pids: [42] } };
      if (method === "inspect.roots") return [root];
      if (method === "inspect.properties") return { info: picked.info, properties: {}, ancestors: [root, host] };
      if (method === "inspect.children") return params?.nodeId === "root" ? { nodes: [host] } : params?.pageToken ? { nodes: [picked] } : { nodes: [], nextPageToken: "page2" };
      return {};
    });
    const fixture = await create();
    await fixture.provider.refresh();
    const before = fixture.sent.length;
    fixture.receive({ type: "pick" });
    await vi.waitFor(() => expect(latestSession()).toBeTypeOf("string"));
    mocks.notifications.get("spy.picked")?.({ sessionId: latestSession(), node: picked });
    await vi.waitFor(() => expect(fixture.sent.slice(before)).toContainEqual(expect.objectContaining({ type: "picked", node: picked })));
    const messages = fixture.sent.slice(before);
    expect(messages.some((message) => message.type === "roots")).toBe(false);
    expect(messages).toContainEqual(expect.objectContaining({ type: "rootsDiff", nodes: [root] }));
    expect(messages).toContainEqual(expect.objectContaining({ type: "childrenDiff", nodeId: "root", nodes: [host] }));
    expect(messages).toContainEqual(expect.objectContaining({ type: "childrenDiff", nodeId: "host", nodes: [picked] }));
    fixture.provider.dispose();
  });
  it("attaches on pick once per process run and resumes picking", async () => {
    const root = { nodeId: "window", hasChildren: true, info: { name: "App", controlType: "Window", processId: 90211 } };
    let process = { pid: 90211, creationTimeUtc: "first" };
    mocks.warning.mockResolvedValue("Attach");
    mocks.request.mockImplementation(async (method: string) => {
      if (method === "inspect.roots") return [root];
      if (method === "inspect.managed.identify") return { process, executable: "App.exe", architecture: "x64", wpfLoaded: true };
      if (method === "inspect.managed.attach") return { sessionId: process.creationTimeUtc, process, state: "ready" };
      return {};
    });
    const fixture = await create(undefined, undefined, undefined, true);
    fixture.receive({ type: "pick" });
    for (let index = 0; index < 3; index++) {
      await vi.waitFor(() => expect(mocks.request.mock.calls.filter(([method]) => method === "spy.start").length).toBe(index + 1));
      mocks.notifications.get("spy.picked")?.({ sessionId: latestSession(), node: root, attachRequired: true, process });
      await vi.waitFor(() => expect(mocks.request.mock.calls.filter(([method]) => method === "spy.start").length).toBe(index + 2));
      if (index === 1) process = { ...process, creationTimeUtc: "second" };
    }
    expect(mocks.warning).toHaveBeenCalledTimes(2);
    expect(mocks.request.mock.calls.filter(([method]) => method === "inspect.managed.attach")).toHaveLength(2);
    fixture.provider.dispose();
  });
  it("uses the object tree for the picker", async () => {
    const fixture = await create(undefined, undefined, { get: () => "logical", update: vi.fn() });
    fixture.receive({ type: "pick" });
    await vi.waitFor(() => expect(mocks.request).toHaveBeenCalledWith("spy.start", expect.objectContaining({ tree: "objects" })));
    fixture.provider.dispose();
  });
  it("shows a blocked pick on its window instead of inspecting the UIA fallback", async () => {
    const root = { nodeId: "window", hasChildren: true, info: { name: "App", controlType: "Window", processId: 123 } };
    mocks.request.mockImplementation(async (method: string) => method === "inspect.roots" ? [root] : {});
    const fixture = await create();
    fixture.receive({ type: "pick" });
    await vi.waitFor(() => expect(latestSession()).toBeTypeOf("string"));
    mocks.notifications.get("spy.picked")?.({ sessionId: latestSession(), node: root, blocked: { code: "policy", hint: "Enable it" } });
    await vi.waitFor(() => expect(fixture.sent).toContainEqual(expect.objectContaining({ type: "children", nodeId: "window", blocked: expect.objectContaining({ code: "policy", hint: "Enable it" }) })));
    expect(mocks.request.mock.calls.some(([method]) => method === "inspect.properties")).toBe(false);
    fixture.provider.dispose();
  });
  const latestSession = (): string | undefined => {
    const call = [...mocks.request.mock.calls].reverse().find((entry) => entry[0] === "spy.start");
    return (call?.[1] as { sessionId?: string } | undefined)?.sessionId;
  };
  const create = async (
    connect?: () => Promise<unknown>,
    setup?: SetupMonitor,
    memory?: unknown,
    managed = false,
    visible = true,
    spyScope = false,
    parentBoxes = false,
    pageBoxes = false,
  ) => {
    // The tests' setup monitors only fake the checklist: no install is running.
    if (setup && !("installer" in setup))
      Object.defineProperty(setup, "installer", { value: { busy: false, onDidChange: () => ({ dispose() {} }) } });
    const project = {
      root: { fsPath: "C:/demo", toString: () => "demo" },
      name: "demo",
    };
    const known = [project];
    const notificationDisposals: string[] = [];
    const client = {
      request: mocks.request,
      onNotification: (name: string, callback: (value: unknown) => void) => {
        mocks.notifications.set(name, callback);
        return {
          dispose: () => {
            notificationDisposals.push(name);
            mocks.notifications.delete(name);
          },
        };
      },
    };
    let serverChanged = () => {};
    let serverState = "ready";
    const provider = new SpyView(
      {
        all: known,
        projectFor: (uri: { toString(): string }) =>
          known.find((item) => item.root.toString() === uri.toString()),
        onDidChange: (listener: () => void) => {
          mocks.projectListeners.push(listener);
          return { dispose() {} };
        },
      } as unknown as Projects,
      {
        get: connect || (() => Promise.resolve({ client, initialized: { config: { app: { process: "Demo.exe" } }, capabilities: { managedInspector: managed, ...(spyScope ? { spyScope } : {}), ...(parentBoxes ? { parentBoxes } : {}), ...(pageBoxes ? { pageBoxes } : {}) } } })),
        state: () => serverState,
        onDidChange: (callback: (value: typeof project) => void) => {
          serverChanged = () => callback(project);
          return { dispose() {} };
        },
      } as unknown as ServerManager,
      { fsPath: path.resolve(".") } as vscode.Uri,
      { error: vi.fn(), info: vi.fn(), warn: vi.fn() } as unknown as vscode.LogOutputChannel,
      setup,
      memory as never,
      {
        get: (key: string) => key === "spy.basicProperties" ? normalizeBasicProperties(mocks.basicProperties) : key === "spy.bringWindowToFront" ? mocks.bringToFront : key === "spy.showTemplateParts" ? mocks.templateParts : key === "spy.markDefinedObjects" ? mocks.markers : key === "spy.traceFile" || key === "spy.lastTraceFile" ? (mocks.extraPreferences.get(key) ?? "") : key === "spy.pageBoxesColor" ? (mocks.extraPreferences.get(key) ?? "#ff0000") : (mocks.extraPreferences.get(key) ?? false),
        set: async (key: string, value: unknown) => {
          await mocks.updateConfig(key, value);
          mocks.extraPreferences.set(key, value);
          if (key === "spy.bringWindowToFront") mocks.bringToFront = value as boolean;
          if (key === "spy.showTemplateParts") mocks.templateParts = value as boolean;
          for (const listener of mocks.configListeners) listener({ affectsConfiguration: (name) => name === key });
        },
        reset: async (key: string) => { await mocks.updateConfig(key, undefined); for (const listener of mocks.configListeners) listener({ affectsConfiguration: (name) => name === key }); },
        scopeOf: () => undefined,
        onDidChange: (listener: (key: PreferenceKey) => void) => { const wrapped = (event: { affectsConfiguration(key: string): boolean }) => { for (const key of ["spy.bringWindowToFront", "spy.showTemplateParts", "spy.showParentBoxes", "spy.showPageBoxes", "spy.pageBoxesColor", "spy.basicProperties", "spy.showRefreshCounts", "spy.markDefinedObjects", "spy.traceFile", "spy.readGettersWithoutAsking"] as PreferenceKey[]) if (event.affectsConfiguration(key)) listener(key); }; mocks.configListeners.push(wrapped); return { dispose() {} }; },
      } as unknown as Preferences,
    );
    let receive: (value: unknown) => void = () => {};
    let visibility: () => void = () => {};
    const sent: { type: string; [key: string]: unknown }[] = [];
    const webview = {
      html: "",
      options: {},
      cspSource: "vscode-resource:",
      asWebviewUri: (uri: vscode.Uri) => uri,
      postMessage: (message: { type: string }) => {
        sent.push(message);
        return Promise.resolve(true);
      },
      onDidReceiveMessage: (callback: (value: unknown) => void) => {
        receive = callback;
        return { dispose() {} };
      },
    };
    const view = {
      webview,
      visible,
      onDidChangeVisibility: (callback: () => void) => {
        visibility = callback;
        return { dispose() {} };
      },
      onDidDispose: () => ({ dispose() {} }),
    };
    await provider.resolveWebviewView(view as unknown as vscode.WebviewView);
    return {
      provider,
      client,
      sent,
      receive: (value: unknown) => receive(value),
      view,
      visibility: () => visibility(),
      notificationDisposals,
      serverChanged: (state: string) => {
        serverState = state;
        serverChanged();
      },
      activate: (next: typeof project) => {
        known.push(next);
        mocks.activeEditor = { document: { uri: next.root } };
        for (const listener of [...mocks.editorListeners]) listener();
      },
    };
  };
  it("routes helper reads and discards responses after selection changes", async () => {
    const fixture = await create();
    const host = fixture.provider as unknown as { client: typeof fixture.client; selectedNodeId: string; selection: number; handle(message: unknown): Promise<void> };
    host.client = fixture.client; host.selectedNodeId = "node";
    mocks.request.mockResolvedValueOnce({ value: "item" });
    await host.handle({ type: "helperRead", name: "wItem", arguments: [2] });
    expect(mocks.request).toHaveBeenCalledWith("inspect.helper", { nodeId: "node", name: "wItem", arguments: [2] });
    expect(fixture.sent).toContainEqual({ type: "helperReadResult", nodeId: "node", name: "wItem", value: "item" });
    let finish!: (value: unknown) => void;
    mocks.request.mockImplementationOnce(() => new Promise((resolve) => { finish = resolve; }));
    const pending = host.handle({ type: "helperRead", name: "wItem", arguments: [3] });
    host.selection++; host.selectedNodeId = "other"; finish({ value: "stale" }); await pending;
    expect(fixture.sent).not.toContainEqual(expect.objectContaining({ type: "helperReadResult", value: "stale" }));
    fixture.provider.dispose();
  });
  describe("live actions", () => {
    /** Spy with `node` selected, and what the Properties view gets. */
    const live = async (capability = true) => {
      mocks.request.mockReset().mockResolvedValue({});
      const fixture = await create(undefined, undefined, undefined, false, true, true);
      const host = fixture.provider as unknown as {
        client?: typeof fixture.client; selectedNodeId?: string; selection: number; liveActions: boolean; pickedPoint?: unknown; testPause?: unknown;
        connect(): Promise<unknown>; handle(message: unknown): Promise<void>;
      };
      await host.connect();
      if (capability) host.liveActions = true;
      host.selectedNodeId = "node";
      const messages: Array<{ type: string; [key: string]: unknown }> = [];
      let receive: (value: unknown) => void = () => {};
      const registration = mocks.providerRegistrations.filter(([id]) => id === "wintestkit.properties").at(-1)!;
      await (registration[1] as vscode.WebviewViewProvider).resolveWebviewView({ visible: true, webview: {
        html: "", options: {}, cspSource: "source", asWebviewUri: (uri: unknown) => uri,
        postMessage: (message: { type: string }) => { messages.push(message); return Promise.resolve(true); },
        onDidReceiveMessage: (callback: typeof receive) => { receive = callback; return { dispose() {} }; },
      }, onDidChangeVisibility: () => ({ dispose() {} }), onDidDispose: () => ({ dispose() {} }) } as unknown as vscode.WebviewView, {} as never, {} as never);
      receive({ type: "propertiesReady" });
      mocks.request.mockClear();
      const of = (type: string) => messages.filter((message) => message.type === type);
      return { ...fixture, host, messages, of, fromProperties: (value: unknown) => receive(value) };
    };
    const act = (extra: Record<string, unknown> = {}) => ({ type: "liveAct", id: 5, nodeId: "node", action: "type", arguments: { text: "secret words" }, ...extra });
    const calls = (method: string) => mocks.request.mock.calls.filter(([name]) => name === method);

    it("lists the actions of the selected object for the Properties view only", async () => {
      const spy = await live();
      const actions = { type: "Button", groups: [{ name: "Mouse", actions: ["click"] }] };
      mocks.request.mockResolvedValueOnce(actions);
      spy.fromProperties({ type: "liveActions", nodeId: "node" });
      await vi.waitFor(() => expect(spy.of("liveActions")).toEqual([{ type: "liveActions", nodeId: "node", actions }]));
      expect(calls("inspect.actions")).toEqual([["inspect.actions", { nodeId: "node" }]]);
      expect(spy.sent.some((message) => message.type === "liveActions")).toBe(false);
      // The answer for an object that is not selected any more is dropped.
      let finish!: (value: unknown) => void;
      mocks.request.mockImplementationOnce(() => new Promise((resolve) => { finish = resolve; }));
      const pending = spy.host.handle({ type: "liveActions", nodeId: "node" });
      spy.host.selectedNodeId = "other"; finish(actions); await pending;
      await spy.host.handle({ type: "liveActions", nodeId: "node" });
      expect(spy.of("liveActions")).toHaveLength(1);
      expect(calls("inspect.actions")).toHaveLength(2);
      spy.provider.dispose();
    });

    it("says why nothing is listed: an older package, or an element that is gone", async () => {
      const old = await live(false);
      await old.host.handle({ type: "liveActions", nodeId: "node" });
      expect(old.of("liveActions")).toEqual([{ type: "liveActions", nodeId: "node", reason: "These actions need a newer wintestkit package. Upgrade it in the WinTestKit side bar." }]);
      expect(mocks.request).not.toHaveBeenCalled();
      old.provider.dispose();
      const gone = await live();
      mocks.request.mockRejectedValueOnce(new RpcError(-32005, "unknown node id"));
      await gone.host.handle({ type: "liveActions", nodeId: "node" });
      expect(gone.of("liveActions")[0].reason).toBe("This element is gone (its window may have closed). Refresh Spy or pick it again.");
      gone.provider.dispose();
    });

    it("performs an action, answers with its id and reads the object again", async () => {
      const spy = await live();
      spy.host.pickedPoint = { x: 1, y: 2, nodeId: "node" };
      mocks.request.mockImplementation(async (method: string) => method === "inspect.act" ? { status: "passed", duration: 0.4 } : {});
      spy.fromProperties(act());
      await vi.waitFor(() => expect(spy.of("liveActResult")).toEqual([{ type: "liveActResult", id: 5, status: "passed", duration: 0.4 }]));
      expect(calls("inspect.act")[0].slice(0, 2)).toEqual(["inspect.act", { nodeId: "node", action: "type", arguments: { text: "secret words" } }]);
      await vi.waitFor(() => expect(calls("inspect.preview")).toHaveLength(1));
      expect(calls("inspect.properties")).toEqual([["inspect.properties", { nodeId: "node", full: true }]]);
      // Another object may be at that point now.
      expect(spy.host.pickedPoint).toBeUndefined();
      // Read quietly: the line that says so would move the buttons under the pointer.
      await vi.waitFor(() => expect(spy.of("allProperties")).toHaveLength(1));
      expect(spy.of("propertiesLoading")).toEqual([]);
      expect(JSON.stringify(spy.sent)).not.toContain("secret words");
      spy.provider.dispose();
    });

    it("reports a failed request like a failed action, and does not read a deselected object", async () => {
      const spy = await live();
      mocks.request.mockImplementationOnce(async () => { spy.host.selectedNodeId = "other"; throw new RpcError(-32005, "unknown node id"); });
      await spy.host.handle(act());
      expect(spy.of("liveActResult")).toEqual([{ type: "liveActResult", id: 5, status: "failed", message: "This element is gone (its window may have closed). Refresh Spy or pick it again." }]);
      expect(mocks.request.mock.calls.map(([method]) => method)).toEqual(["inspect.act"]);
      spy.provider.dispose();
    });

    it("sends nothing for another object, during tests, or while an action runs", async () => {
      const spy = await live();
      await spy.host.handle(act({ nodeId: "other" }));
      spy.host.testPause = { count: 1 };
      await spy.host.handle(act({ id: 6 }));
      spy.host.testPause = undefined;
      let finish!: (value: unknown) => void;
      expect(mocks.request).not.toHaveBeenCalled();
      mocks.request.mockImplementationOnce(() => new Promise((resolve) => { finish = resolve; }));
      const first = spy.host.handle(act({ id: 7 }));
      await vi.waitFor(() => expect(calls("inspect.act")).toHaveLength(1));
      await spy.host.handle(act({ id: 8 }));
      finish({ status: "passed", duration: 1 });
      await first;
      expect(calls("inspect.act")).toHaveLength(1);
      expect(spy.of("liveActResult").map(({ id, message }) => [id, message])).toEqual([
        [5, "This object isn't selected any more, so nothing was sent."], [6, "Tests are running. Try again when they finish."], [8, "Another action is still running."], [7, undefined],
      ]);
      spy.provider.dispose();
    });

    it("picks a drop target and keeps the selection", async () => {
      const spy = await live();
      const picked = { nodeId: "grid", source: "uia", hasChildren: true, info: { controlType: "DataGrid", name: "Orders" } };
      spy.fromProperties({ type: "pickDropTarget", nodeId: "node" });
      await vi.waitFor(() => expect(latestSession()).toBeDefined());
      await vi.waitFor(() => expect(spy.of("state").at(-1)?.picking).toBe(true));
      expect(spy.of("dropTarget")).toEqual([{ type: "dropTarget", nodeId: "node", picking: true }]);
      mocks.notifications.get("spy.picked")?.({ sessionId: latestSession(), node: picked, point: { x: 1, y: 1 } });
      await vi.waitFor(() => expect(calls("spy.stop")).toHaveLength(1));
      expect(spy.of("dropTarget").at(-1)).toEqual({ type: "dropTarget", nodeId: "node", picking: false, node: picked });
      expect(spy.host.selectedNodeId).toBe("node");
      expect(spy.of("selectionPending")).toEqual([]);
      // The next ordinary pick selects again.
      await spy.host.handle({ type: "pick" });
      expect(spy.of("dropTarget")).toHaveLength(2);
      spy.provider.dispose();
    });

    it("ends the pick of a drop target when it is cancelled, stopped or refused", async () => {
      const spy = await live();
      const start = async () => { mocks.request.mockClear(); await spy.host.handle({ type: "pickDropTarget", nodeId: "node" }); };
      const last = () => spy.of("dropTarget").at(-1);
      await start();
      mocks.notifications.get("spy.cancelled")?.({ sessionId: latestSession() });
      expect(last()).toEqual({ type: "dropTarget", nodeId: "node", picking: false });
      await start();
      spy.fromProperties({ type: "stopPick" });
      await vi.waitFor(() => expect(calls("spy.stop")).toHaveLength(1));
      expect(last()).toEqual({ type: "dropTarget", nodeId: "node", picking: false });
      await start();
      mocks.notifications.get("spy.picked")?.({ sessionId: latestSession(), node: {}, blocked: { code: "inspectorDisabled", hint: "Inspection is off." } });
      await vi.waitFor(() => expect(last()).toEqual({ type: "dropTarget", nodeId: "node", picking: false, reason: "Inspection is off." }));
      expect(spy.host.selectedNodeId).toBe("node");
      spy.provider.dispose();
    });
  });
  describe("automatic Spy maintenance", () => {
    it("backs off busy details, keeps one request in flight, and stops after success", async () => {
      const fixture = await create();
      const host = fixture.provider as unknown as { client: typeof fixture.client; selectedNodeId: string; scheduleDetailsRetry(): void; managedPanel?: unknown };
      host.client = fixture.client; host.selectedNodeId = "node"; host.managedPanel = undefined;
      let finish!: (value: unknown) => void;
      mocks.request.mockReset().mockImplementationOnce(() => new Promise((resolve) => { finish = resolve; }))
        .mockResolvedValue({ info: {}, properties: {}, ancestors: [] });
      vi.useFakeTimers();
      try {
        host.scheduleDetailsRetry(); host.scheduleDetailsRetry();
        await vi.advanceTimersByTimeAsync(2000);
        expect(mocks.request).toHaveBeenCalledTimes(1);
        host.scheduleDetailsRetry();
        await vi.advanceTimersByTimeAsync(20000);
        expect(mocks.request).toHaveBeenCalledTimes(1);
        finish({ info: {}, properties: {}, ancestors: [] });
        await vi.advanceTimersByTimeAsync(20000);
        expect(mocks.request).toHaveBeenCalledTimes(1);
        expect(fixture.sent).toContainEqual(expect.objectContaining({ type: "allProperties", nodeId: "node" }));
      } finally { fixture.provider.dispose(); vi.useRealTimers(); }
    });
    it("reads the timed-out .NET values again after a busy properties read recovers", async () => {
      const fixture = await create();
      const retryBusy = vi.fn(async () => true);
      const host = fixture.provider as unknown as { client: typeof fixture.client; selectedNodeId: string; detailsBusy: boolean; scheduleDetailsRetry(): void; managedPanel?: unknown };
      host.client = fixture.client; host.selectedNodeId = "node"; host.detailsBusy = true; host.managedPanel = { retryBusy, select: vi.fn(), dispose: vi.fn() };
      mocks.request.mockReset().mockResolvedValue({ info: {}, properties: {}, ancestors: [] });
      vi.useFakeTimers();
      try {
        host.scheduleDetailsRetry();
        await vi.advanceTimersByTimeAsync(2000);
        expect(retryBusy).toHaveBeenCalledTimes(1);
        await vi.advanceTimersByTimeAsync(60_000);
        expect(mocks.request).toHaveBeenCalledTimes(1);
      } finally { fixture.provider.dispose(); vi.useRealTimers(); }
    });
    it("retries busy failures at 2, 4, 8 and then 10 seconds", async () => {
      const fixture = await create();
      const host = fixture.provider as unknown as { client: typeof fixture.client; selectedNodeId: string; scheduleDetailsRetry(): void; managedPanel?: unknown };
      host.client = fixture.client; host.selectedNodeId = "node"; host.managedPanel = undefined;
      mocks.request.mockReset().mockRejectedValue(new RpcError(-32000, "busy", { code: "busy" }));
      vi.useFakeTimers();
      try {
        host.scheduleDetailsRetry();
        for (const [delay, count] of [[2000, 1], [4000, 2], [8000, 3], [10000, 4], [10000, 5]]) {
          await vi.advanceTimersByTimeAsync(delay - 1);
          expect(mocks.request).toHaveBeenCalledTimes(count - 1);
          await vi.advanceTimersByTimeAsync(1);
          expect(mocks.request).toHaveBeenCalledTimes(count);
        }
      } finally { fixture.provider.dispose(); vi.useRealTimers(); }
    });
    it("stops retrying a selection that stays busy after about two minutes", async () => {
      const fixture = await create();
      const host = fixture.provider as unknown as { client: typeof fixture.client; selectedNodeId: string; scheduleDetailsRetry(): void; managedPanel?: unknown };
      host.client = fixture.client; host.selectedNodeId = "node"; host.managedPanel = undefined;
      mocks.request.mockReset().mockRejectedValue(new RpcError(-32000, "busy", { code: "busy" }));
      vi.useFakeTimers();
      try {
        host.scheduleDetailsRetry();
        await vi.advanceTimersByTimeAsync(10 * 60_000);
        expect(mocks.request).toHaveBeenCalledTimes(13);
      } finally { fixture.provider.dispose(); vi.useRealTimers(); }
    });
    it("cancels a retry when selection changes", async () => {
      const fixture = await create();
      const host = fixture.provider as unknown as { client: typeof fixture.client; selectedNodeId: string; scheduleDetailsRetry(): void; post(message: unknown): void };
      host.client = fixture.client; host.selectedNodeId = "old";
      mocks.request.mockClear(); vi.useFakeTimers();
      try {
        host.scheduleDetailsRetry();
        host.post({ type: "selectionPending", nodeId: "new" });
        await vi.advanceTimersByTimeAsync(3000);
        expect(mocks.request).not.toHaveBeenCalledWith("inspect.properties", expect.anything());
      } finally { fixture.provider.dispose(); vi.useRealTimers(); }
    });
    it("drops only exited process roots through a diff", async () => {
      const fixture = await create();
      const host = fixture.provider as unknown as { loaded: boolean; rootNodes: unknown[]; revision: number; checkRootProcesses(): void };
      const roots = [1, 2].map((pid) => ({ nodeId: `window${pid}`, hasChildren: true, info: { processId: pid, name: `App ${pid}`, controlType: "Window" } }));
      host.loaded = true; host.rootNodes = roots; host.revision = 7;
      const kill = vi.spyOn(process, "kill").mockImplementation((pid) => { if (pid === 1) throw Object.assign(new Error("gone"), { code: "ESRCH" }); return true; });
      try {
        host.checkRootProcesses();
        expect(fixture.sent).toContainEqual({ type: "rootsDiff", nodes: [roots[1]], revision: 7 });
        host.checkRootProcesses();
        expect(fixture.sent.filter((item) => item.type === "rootsDiff")).toHaveLength(1);
      } finally { kill.mockRestore(); fixture.provider.dispose(); }
    });
  });
  describe("revealing the Properties view", () => {
    const answers = () => mocks.request.mockImplementation(async (method: string) => method === "inspect.refresh"
      ? { nodes: [], status: { running: false } } : method === "inspect.properties"
      ? { info: { name: "Save", controlType: "Button" }, properties: {}, ancestors: [] }
      : method === "inspect.definitions" ? { definitions: [], errors: [], pageCount: 0 } : undefined);
    const focusCalls = () => mocks.command.mock.calls.map(([name]) => name).filter((name) => name === "wintestkit.properties.focus" || name === "wintestkit.spy.focus");
    const resolveProperties = async (visible: boolean) => {
      let changed = () => {};
      const show = vi.fn();
      const view = { visible, show, webview: {
        html: "", options: {}, cspSource: "source", asWebviewUri: (uri: unknown) => uri,
        postMessage: () => Promise.resolve(true), onDidReceiveMessage: () => ({ dispose() {} }),
      }, onDidChangeVisibility: (callback: () => void) => { changed = callback; return { dispose() {} }; }, onDidDispose: () => ({ dispose() {} }) };
      const registration = mocks.providerRegistrations.find(([id]) => id === "wintestkit.properties")!;
      await (registration[1] as vscode.WebviewViewProvider).resolveWebviewView(view as unknown as vscode.WebviewView, {} as never, {} as never);
      return { view, show, changed: () => changed() };
    };
    const select = async (fixture: Awaited<ReturnType<typeof create>>, nodeId: string) => {
      fixture.receive({ type: "select", nodeId });
      await vi.waitFor(() => expect(fixture.sent).toContainEqual({ type: "selectionPending", nodeId }));
    };
    it("creates the view when Spy becomes visible, hands the focus back to Spy and never repeats", async () => {
      answers();
      const fixture = await create();
      await vi.waitFor(() => expect(focusCalls()).toEqual(["wintestkit.properties.focus", "wintestkit.spy.focus"]));
      fixture.visibility();
      await select(fixture, "one");
      await select(fixture, "two");
      await Promise.resolve();
      expect(focusCalls()).toEqual(["wintestkit.properties.focus", "wintestkit.spy.focus"]);
      fixture.provider.dispose();
    });
    it("reveals the view once on the first selection when Spy opened hidden", async () => {
      answers();
      const fixture = await create(undefined, undefined, undefined, false, false);
      expect(focusCalls()).toEqual([]);
      await select(fixture, "one");
      await vi.waitFor(() => expect(focusCalls()).toEqual(["wintestkit.properties.focus", "wintestkit.spy.focus"]));
      await select(fixture, "two");
      await Promise.resolve();
      expect(focusCalls()).toHaveLength(2);
      fixture.provider.dispose();
    });
    it("shows a resolved but hidden view with the focus preserved, once per hidden period", async () => {
      answers();
      const fixture = await create(undefined, undefined, undefined, false, false);
      const properties = await resolveProperties(false);
      await select(fixture, "one");
      await select(fixture, "two");
      expect(properties.show).toHaveBeenCalledTimes(1);
      expect(properties.show).toHaveBeenCalledWith(true);
      expect(focusCalls()).toEqual([]);
      properties.changed();
      await select(fixture, "three");
      expect(properties.show).toHaveBeenCalledTimes(2);
      fixture.provider.dispose();
    });
    it("does nothing while the view is visible", async () => {
      answers();
      const fixture = await create(undefined, undefined, undefined, false, false);
      const properties = await resolveProperties(true);
      fixture.view.visible = true; fixture.visibility();
      await select(fixture, "one");
      expect(properties.show).not.toHaveBeenCalled();
      expect(focusCalls()).toEqual([]);
      fixture.provider.dispose();
    });
    it("leaves a sidebar the user hid alone, and the Show properties button still works", async () => {
      answers();
      const fixture = await create(undefined, undefined, undefined, false, false);
      const properties = await resolveProperties(true);
      properties.view.visible = false; properties.changed();
      await select(fixture, "one");
      fixture.view.visible = true; fixture.visibility();
      await select(fixture, "two");
      expect(properties.show).not.toHaveBeenCalled();
      expect(focusCalls()).toEqual([]);
      fixture.receive({ type: "showProperties" });
      // Open Properties runs the view's own focus command, which also opens a closed container.
      await vi.waitFor(() => expect(focusCalls()).toEqual(["wintestkit.properties.focus"]));
      properties.view.visible = true; properties.changed();
      properties.view.visible = false; properties.changed();
      await select(fixture, "three");
      expect(focusCalls()).toEqual(["wintestkit.properties.focus"]);
      expect(fixture.sent.some((message: { type: string }) => message.type === "propertiesOpenFailed")).toBe(false);
      fixture.provider.dispose();
    });
    it("opens the view again, without the focus, only when it was showing as the window closed", async () => {
      answers();
      const store = new Map<string, unknown>();
      const memory = { get: (key: string) => store.get(key), update: async (key: string, value: unknown) => { if (value === undefined) store.delete(key); else store.set(key, value); } };
      const closing = await create(undefined, undefined, memory as never, false, false);
      await closing.provider.restoreProperties();
      const properties = await resolveProperties(true);
      await closing.provider.restoreProperties();
      expect(focusCalls()).toEqual([]);
      closing.provider.dispose();
      const next = await create(undefined, undefined, memory as never, false, false);
      await next.provider.restoreProperties();
      expect(mocks.command).toHaveBeenCalledWith("wintestkit.properties.focus", { preserveFocus: true });
      expect(focusCalls()).toEqual(["wintestkit.properties.focus"]);
      properties.view.visible = false; properties.changed();
      await next.provider.restoreProperties();
      expect(focusCalls()).toHaveLength(1);
      next.provider.dispose();
    });
    it("gives up after three seconds when the focus command hangs and never tries again", async () => {
      answers();
      const fixture = await create(undefined, undefined, undefined, false, false);
      mocks.command.mockImplementation((name: string) => name === "wintestkit.properties.focus" ? new Promise(() => {}) : Promise.resolve());
      vi.useFakeTimers();
      try {
        await select(fixture, "one");
        await vi.advanceTimersByTimeAsync(2900);
        expect(focusCalls()).toEqual(["wintestkit.properties.focus"]);
        await vi.advanceTimersByTimeAsync(200);
        expect(focusCalls()).toEqual(["wintestkit.properties.focus", "wintestkit.spy.focus"]);
        await select(fixture, "two");
        fixture.visibility();
        await vi.advanceTimersByTimeAsync(10_000);
        expect(focusCalls()).toHaveLength(2);
      } finally { vi.useRealTimers(); mocks.command.mockReset(); fixture.provider.dispose(); }
    });
    it("logs a failing focus command once and does not retry", async () => {
      answers();
      const fixture = await create(undefined, undefined, undefined, false, false);
      mocks.command.mockImplementation((name: string) => name === "wintestkit.properties.focus" ? Promise.reject(new Error("no view")) : Promise.resolve());
      try {
        await select(fixture, "one");
        await vi.waitFor(() => expect(focusCalls()).toEqual(["wintestkit.properties.focus"]));
        await select(fixture, "two");
        fixture.visibility();
        await Promise.resolve();
        expect(focusCalls()).toEqual(["wintestkit.properties.focus"]);
      } finally { mocks.command.mockReset(); fixture.provider.dispose(); }
    });
  });
  it("replays selection into a late properties view and tracks its visibility without fetching again", async () => {
    mocks.request.mockImplementation(async (method: string) => method === "inspect.refresh"
      ? { nodes: [], status: { running: false } } : method === "inspect.properties"
      ? { info: { name: "Save", controlType: "Button" }, properties: {}, ancestors: [] }
      : method === "inspect.definitions" ? { definitions: [], errors: [], pageCount: 0 } : undefined);
    const fixture = await create();
    fixture.receive({ type: "ready" });
    await vi.waitFor(() => expect(fixture.sent).toContainEqual({ type: "propertiesVisibility", visible: false }));
    await vi.waitFor(() => expect(fixture.sent).toContainEqual({ type: "roots", nodes: [] }));
    fixture.receive({ type: "select", nodeId: "save" });
    await vi.waitFor(() => expect(fixture.sent).toContainEqual(expect.objectContaining({ type: "selected", nodeId: "save" })));
    const before = mocks.request.mock.calls.filter(([method]) => method === "inspect.properties").length;
    const sent: unknown[] = [];
    let receive: (value: unknown) => void = () => {};
    let visibility = () => {};
    let dispose = () => {};
    const show = vi.fn();
    const view = { visible: true, show, webview: {
      html: "", options: {}, cspSource: "source", asWebviewUri: (uri: unknown) => uri,
      postMessage: (message: unknown) => { sent.push(message); return Promise.resolve(true); },
      onDidReceiveMessage: (callback: typeof receive) => { receive = callback; return { dispose() {} }; },
    }, onDidChangeVisibility: (callback: () => void) => { visibility = callback; return { dispose() {} }; },
    onDidDispose: (callback: () => void) => { dispose = callback; return { dispose() {} }; } };
    const registration = mocks.providerRegistrations.find(([id]) => id === "wintestkit.properties")!;
    await (registration[1] as vscode.WebviewViewProvider).resolveWebviewView(view as unknown as vscode.WebviewView, {} as never, {} as never);
    // Visible but not ready yet: Spy keeps the selected object until Properties can show it.
    expect(fixture.sent).not.toContainEqual({ type: "propertiesVisibility", visible: true });
    receive({ type: "propertiesReady" });
    expect(sent).toContainEqual(expect.objectContaining({ type: "selected", nodeId: "save" }));
    expect(mocks.request.mock.calls.filter(([method]) => method === "inspect.properties")).toHaveLength(before);
    expect(fixture.sent).toContainEqual({ type: "propertiesVisibility", visible: true });
    view.visible = false; visibility();
    expect(fixture.sent.at(-1)).toEqual({ type: "propertiesVisibility", visible: false });
    fixture.receive({ type: "showProperties" });
    await vi.waitFor(() => expect(mocks.command).toHaveBeenCalledWith("wintestkit.properties.focus"));
    view.visible = true; visibility();
    expect(fixture.sent.at(-1)).toEqual({ type: "propertiesVisibility", visible: true });
    await Promise.resolve();
    expect(fixture.sent).not.toContainEqual({ type: "propertiesOpenFailed" });
    expect(show).not.toHaveBeenCalled();
    fixture.receive({ type: "select", nodeId: "next" });
    await vi.waitFor(() => expect(sent).toContainEqual(expect.objectContaining({ type: "selected", nodeId: "next" })));
    fixture.serverChanged("stopped");
    expect(sent).toContainEqual({ type: "roots", nodes: [] });
    dispose();
    expect(fixture.sent.at(-1)).toEqual({ type: "propertiesVisibility", visible: false });
    fixture.provider.dispose();
  });
  it("ignores tree-driving messages from the Properties view and keeps the requests the panel needs", async () => {
    const root = { nodeId: "root", source: "wpf", hasChildren: true, info: { name: "App", controlType: "Window", processId: 42 } };
    mocks.request.mockImplementation(async (method: string) => {
      if (method === "inspect.refresh") return { nodes: [root], status: { running: true, pids: [42] } };
      if (method === "inspect.roots") return [root];
      if (method === "inspect.children") return { nodes: [] };
      return {};
    });
    const fixture = await create();
    await fixture.provider.refresh();
    const { receive } = await openProperties();
    const before = mocks.request.mock.calls.length;
    for (const message of [
      { type: "refreshChildren", nodeId: "root", revision: 1 },
      { type: "refreshCounts", added: 0, removed: 0, kept: 1, redrawn: 0 },
      { type: "expandedPaths", paths: [] },
      { type: "selectionRemoved" },
      { type: "expand", nodeId: "root" },
      { type: "treeMore", nodeId: "root", pageToken: "p" },
      { type: "treeAttach", nodeId: "root" },
      { type: "treeWidth", width: 300 },
      { type: "refresh" },
      { type: "pick" },
    ]) receive(message);
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(mocks.request.mock.calls.length).toBe(before);
    receive({ type: "copy", text: "x" });
    await vi.waitFor(() => expect(mocks.clipboard).toHaveBeenCalledWith("x"));
    fixture.provider.dispose();
  });
  it("bounds the replay history and still replays a correct tree", async () => {
    const root = { nodeId: "root", source: "wpf", hasChildren: true, info: { name: "App", controlType: "Window", processId: 42 } };
    const child = (id: string) => ({ nodeId: id, source: "wpf", hasChildren: false, info: { name: id, controlType: "Button" } });
    mocks.request.mockResolvedValue({});
    const fixture = await create();
    const host = fixture.provider as unknown as { post(message: unknown): void; propertiesHistory: unknown[] };
    host.post({ type: "roots", nodes: [root] });
    host.post({ type: "children", nodeId: "root", nodes: [child("a")], expanded: true });
    for (let revision = 1; revision <= 500; revision++) {
      host.post({ type: "rootsDiff", nodes: [root], revision });
      host.post({ type: "childrenDiff", nodeId: "root", nodes: [child("a"), child("b" + revision)], revision });
      host.post({ type: "wpfDetails", nodeId: "root", missing: false });
    }
    expect(host.propertiesHistory.length).toBeLessThan(10);
    const { sent } = await openProperties();
    const diffs = sent.filter((message) => message.type === "childrenDiff");
    expect(diffs).toHaveLength(1);
    expect(diffs[0]).toMatchObject({ nodeId: "root", revision: 500, nodes: [child("a"), child("b500")] });
    expect(sent.filter((message) => message.type === "rootsDiff")).toHaveLength(1);
    expect(sent.filter((message) => message.type === "wpfDetails")).toHaveLength(1);
    const order = sent.map((message) => message.type);
    expect(order.indexOf("roots")).toBeLessThan(order.indexOf("rootsDiff"));
    fixture.provider.dispose();
  });
  it("keeps the fold choices the same in Spy and Properties, across selections", async () => {
    const root = { nodeId: "root", source: "uia", hasChildren: false, info: { name: "App", controlType: "Window", processId: 42 } };
    const other = { nodeId: "other", source: "uia", hasChildren: false, info: { name: "Other", controlType: "Window", processId: 42 } };
    mocks.request.mockImplementation(async (method: string, params?: { nodeId?: string }) => {
      if (method === "inspect.refresh") return { nodes: [root, other], status: { running: true, pids: [42] } };
      if (method === "inspect.roots") return [root, other];
      if (method === "inspect.properties") return { source: "uia", info: params?.nodeId === "other" ? other.info : root.info, properties: {}, ancestors: [] };
      return {};
    });
    const fixture = await create();
    await fixture.provider.refresh();
    fixture.receive({ type: "select", nodeId: "root" });
    await vi.waitFor(() => expect(fixture.sent).toContainEqual(expect.objectContaining({ type: "selected", nodeId: "root" })));
    // Folded in Spy before Properties opened: Properties starts folded the same way.
    fixture.receive({ type: "disclosure", nodeId: "root", name: "definitions", open: false });
    fixture.receive({ type: "disclosure", nodeId: "root", name: "definitions", open: true });
    fixture.receive({ type: "disclosure", nodeId: "root", name: "locator", open: false });
    const properties = await openProperties();
    const replayed = properties.sent.filter((message) => message.type === "disclosure");
    expect(replayed).toEqual([
      { type: "disclosure", nodeId: "root", name: "definitions", open: true },
      { type: "disclosure", nodeId: "root", name: "locator", open: false },
    ]);
    const types = properties.sent.map((message) => message.type);
    expect(types.indexOf("disclosure")).toBeGreaterThan(types.lastIndexOf("selected"));
    // Spy relays to Properties, and Properties to Spy; neither gets its own choice back.
    fixture.receive({ type: "disclosure", nodeId: "root", name: "definitions", open: false });
    expect(properties.sent.at(-1)).toEqual({ type: "disclosure", nodeId: "root", name: "definitions", open: false });
    const spyBefore = fixture.sent.length;
    properties.receive({ type: "disclosure", nodeId: "root", name: "locator", open: true });
    expect(fixture.sent.slice(spyBefore)).toEqual([{ type: "disclosure", nodeId: "root", name: "locator", open: true }]);
    expect(properties.sent.at(-1)).toEqual({ type: "disclosure", nodeId: "root", name: "definitions", open: false });
    // A choice for an object no longer selected goes nowhere.
    const propertiesBefore = properties.sent.length;
    fixture.receive({ type: "disclosure", nodeId: "other", name: "locator", open: false });
    expect(properties.sent.length).toBe(propertiesBefore);
    // The choices hold when another object is selected: a Properties view opened then folds the same way.
    fixture.receive({ type: "select", nodeId: "other" });
    await vi.waitFor(() => expect(fixture.sent).toContainEqual(expect.objectContaining({ type: "selected", nodeId: "other" })));
    const late = await openProperties();
    expect(late.sent.filter((message) => message.type === "disclosure")).toEqual([
      { type: "disclosure", nodeId: "root", name: "definitions", open: false },
      { type: "disclosure", nodeId: "root", name: "locator", open: true },
    ]);
    fixture.provider.dispose();
  });
  it("requests the full properties first, then the preview, then the definitions after a selection", async () => {
    const root = { nodeId: "root", source: "uia", hasChildren: false, info: { name: "App", controlType: "Window", processId: 42 } };
    mocks.request.mockImplementation(async (method: string) => {
      if (method === "inspect.refresh") return { nodes: [root], status: { running: true, pids: [42] } };
      if (method === "inspect.roots") return [root];
      if (method === "inspect.properties") return { source: "uia", info: root.info, properties: {}, ancestors: [] };
      return {};
    });
    const fixture = await create();
    await fixture.provider.refresh();
    mocks.request.mockClear();
    fixture.receive({ type: "select", nodeId: "root" });
    await vi.waitFor(() => expect(mocks.request.mock.calls.some(([method]) => method === "inspect.definitions")).toBe(true));
    const order = mocks.request.mock.calls.map(([method]) => method as string).filter((method) => ["inspect.properties", "inspect.preview", "inspect.definitions"].includes(method));
    const full = mocks.request.mock.calls.findIndex(([method, params]) => method === "inspect.properties" && (params as { full?: boolean })?.full);
    expect(full).toBeGreaterThanOrEqual(0);
    expect(order.lastIndexOf("inspect.properties")).toBeLessThan(order.indexOf("inspect.preview"));
    expect(order.indexOf("inspect.preview")).toBeLessThan(order.indexOf("inspect.definitions"));
    fixture.provider.dispose();
  });
  it("keeps the properties view's tree in step with in-place refreshes and picks", async () => {
    const root = { nodeId: "root", source: "wpf", hasChildren: true, info: { name: "App", controlType: "Window", processId: 42 } };
    const host = { nodeId: "host", source: "wpf", hasChildren: true, info: { name: "Host", controlType: "Pane" } };
    const picked = { nodeId: "native", source: "uia", info: { name: "Native", controlType: "Text" } };
    mocks.request.mockImplementation(async (method: string, params?: { nodeId?: string; pageToken?: string }) => {
      if (method === "inspect.refresh") return { nodes: [root], status: { running: true, pids: [42] } };
      if (method === "inspect.roots") return [root];
      if (method === "inspect.properties") return { info: picked.info, properties: {}, ancestors: [root, host] };
      if (method === "inspect.children") return params?.nodeId === "root" ? { nodes: [host] } : params?.pageToken ? { nodes: [picked] } : { nodes: [], nextPageToken: "page2" };
      return {};
    });
    const fixture = await create();
    await fixture.provider.refresh();
    const sent: Array<{ type: string; [key: string]: unknown }> = [];
    let receive: (value: unknown) => void = () => {};
    const view = { visible: true, webview: {
      html: "", options: {}, cspSource: "source", asWebviewUri: (uri: unknown) => uri,
      postMessage: (message: { type: string }) => { sent.push(message); return Promise.resolve(true); },
      onDidReceiveMessage: (callback: typeof receive) => { receive = callback; return { dispose() {} }; },
    }, onDidChangeVisibility: () => ({ dispose() {} }), onDidDispose: () => ({ dispose() {} }) };
    const registration = mocks.providerRegistrations.find(([id]) => id === "wintestkit.properties")!;
    await (registration[1] as vscode.WebviewViewProvider).resolveWebviewView(view as unknown as vscode.WebviewView, {} as never, {} as never);
    // The sidebar page is the Properties surface, with every placeholder filled.
    expect(view.webview.html).toContain('<body class="properties-view">');
    expect(view.webview.html).not.toContain("{{");
    receive({ type: "propertiesReady" });
    expect(sent.map((message) => message.type)).toContain("roots");
    // An in-place refresh and a pick change the tree through diffs; the properties view must get them too.
    await fixture.provider.refresh();
    fixture.receive({ type: "pick" });
    await vi.waitFor(() => expect(latestSession()).toBeTypeOf("string"));
    mocks.notifications.get("spy.picked")?.({ sessionId: latestSession(), node: picked });
    await vi.waitFor(() => expect(sent).toContainEqual(expect.objectContaining({ type: "childrenDiff", nodeId: "host", nodes: [picked] })));
    expect(sent).toContainEqual(expect.objectContaining({ type: "rootsDiff", nodes: [root] }));
    expect(sent).toContainEqual(expect.objectContaining({ type: "childrenDiff", nodeId: "root", nodes: [host] }));
    // A view opened later replays the same tree in the same order.
    const late: Array<{ type: string }> = [];
    let lateReceive: (value: unknown) => void = () => {};
    const lateView = { ...view, webview: { ...view.webview, postMessage: (message: { type: string }) => { late.push(message); return Promise.resolve(true); }, onDidReceiveMessage: (callback: typeof lateReceive) => { lateReceive = callback; return { dispose() {} }; } } };
    await (registration[1] as vscode.WebviewViewProvider).resolveWebviewView(lateView as unknown as vscode.WebviewView, {} as never, {} as never);
    lateReceive({ type: "propertiesReady" });
    const types = late.map((message) => message.type);
    expect(types.indexOf("roots")).toBeGreaterThanOrEqual(0);
    expect(types.indexOf("rootsDiff")).toBeGreaterThan(types.indexOf("roots"));
    expect(types.indexOf("childrenDiff")).toBeGreaterThan(types.indexOf("rootsDiff"));
    fixture.provider.dispose();
  });
  const tutorialView = (): TourView => ({
    step: "spy",
    phase: "extras",
    kind: "todo",
    title: "Meet Spy",
    text: "Explore the panel.",
    lit: ["spy"],
    panel: false,
    buttons: [{ id: "next", label: "Next" }],
    canBack: true,
    canNext: false,
  });
  const tutorialResponses = (name = "any workspace - Visual Studio Code") => {
    const root = {
      nodeId: "code-window",
      info: { controlType: "Window", name, processId: 42 },
      hasChildren: true,
    };
    const children = [
      { nodeId: "first-child", info: { controlType: "Pane", name: "" } },
      { nodeId: "content", info: { controlType: "Pane", name } },
    ];
    const suggestion = {
      attributeName: "content",
      code: "Element(depth=1, index=1)",
      helpers: [],
    };
    const definition = { id: "main-content", qualname: "MainPage.content" };
    mocks.request.mockImplementation(async (method: string, params?: unknown) => {
      // Without a scope these are the app's windows, and no app is running.
      if (method === "inspect.roots") return params ? [root] : [];
      if (method === "inspect.children") return children;
      if (method === "inspect.properties")
        return { info: children[1].info, properties: {}, ancestors: [] };
      if (method === "suggest.locator") return suggestion;
      if (method === "inspect.definitions")
        return {
          definitions: [definition],
          errors: [],
          pageCount: 1,
          appRunning: true,
        };
      if (method === "app.status") return { running: true };
      return null;
    });
    return { root, children, definition };
  };
  it("opens the bottom Spy panel once on tutorial entry and forwards its navigation", async () => {
    tutorialResponses();
    let tutorial: TourView | undefined;
    let changed = () => {};
    const back = vi.fn(() => {
      tutorial = undefined;
      changed();
    });
    const next = vi.fn();
    const skip = vi.fn(async () => {});
    const finish = vi.fn(async () => {});
    const close = vi.fn();
    const setup = {
      get tour() {
        return tutorial;
      },
      get focus() {
        return { dim: false, spyLit: !!tutorial };
      },
      onDidChange: (listener: () => void) => {
        changed = listener;
        return { dispose() {} };
      },
      back,
      next,
      skip,
      finish,
      close,
    } as unknown as SetupMonitor;
    const fixture = await create(undefined, setup);
    // Showing Spy first creates the right-hand Properties view and returns the focus to Spy; that is not the tutorial.
    await vi.waitFor(() => expect(mocks.command).toHaveBeenCalledWith("wintestkit.spy.focus"));
    mocks.command.mockClear();
    tutorial = {
      step: "spy",
      phase: "extras",
      kind: "todo",
      title: "Meet Spy",
      text: "Explore the panel.",
      lit: ["spy"],
      panel: false,
      buttons: [{ id: "next", label: "Next" }],
      canBack: true,
      canNext: false,
    };
    changed();
    await vi.waitFor(() =>
      expect(mocks.command).toHaveBeenCalledWith("wintestkit.spy.focus"),
    );
    await vi.waitFor(() =>
      expect(fixture.sent.some((message) => message.type === "selected")).toBe(
        true,
      ),
    );
    expect(mocks.command).toHaveBeenCalledWith(
      "workbench.action.positionPanelBottom",
    );
    expect(fixture.sent.at(-1)).toMatchObject({
      type: "tour",
      tutorial: { step: "spy" },
    });
    tutorial = { ...tutorial, step: "spyPick", spyTarget: "pick" };
    changed();
    expect(
      mocks.command.mock.calls.filter(
        ([command]) => command === "wintestkit.spy.focus",
      ),
    ).toHaveLength(1);
    for (const [action, handler] of [
      ["next", next],
      ["skip", skip],
      ["finish", finish],
      ["close", close],
    ] as const) {
      fixture.receive({ type: "tour", action });
      expect(handler).toHaveBeenCalledOnce();
    }
    fixture.receive({ type: "tour", action: "back" });
    expect(back).toHaveBeenCalledOnce();
    expect(mocks.command).toHaveBeenCalledWith("wintestkit.sidebar.focus");
    expect(
      fixture.sent.filter((message) => message.type === "tour").at(-1),
    ).toMatchObject({ type: "tour", tutorial: undefined });
    fixture.receive({ type: "tour", action: "next" });
    expect(next).toHaveBeenCalledOnce();
    fixture.provider.dispose();
  });

  it.each([
    "test - Visual Studio Code",
    "Visual Studio Code",
  ])(
    "selects the hosting window's second child for %s and freezes its snapshot",
    async (name) => {
      const expected = tutorialResponses(name);
      const setup = {
        tour: tutorialView(),
        focus: {},
        onDidChange: () => ({ dispose() {} }),
      } as unknown as SetupMonitor;
      const fixture = await create(undefined, setup);
      fixture.receive({ type: "ready" });
      await vi.waitFor(() =>
        expect(
          fixture.sent.some((message) => message.type === "definitions"),
        ).toBe(true),
      );
      expect(mocks.request).toHaveBeenCalledWith("inspect.roots", {
        foregroundForProcessId: process.pid,
      });
      expect(fixture.sent).toContainEqual({
        type: "children",
        nodeId: expected.root.nodeId,
        nodes: expected.children,
        expanded: true,
      });
      expect(
        fixture.sent.find((message) => message.type === "selected"),
      ).toMatchObject({ nodeId: "content" });
      expect(
        fixture.sent.find((message) => message.type === "definitions"),
      ).toMatchObject({ definitions: [expected.definition] });
      const count = fixture.sent.length;
      mocks.request.mockClear();
      for (const type of [
        "refresh",
        "pick",
        "chooseApp",
        "addToPage",
        "copy",
        "select",
        "expand",
        "highlight",
        "openDefinition",
        "showOtherApps",
        "bringToFront",
      ])
        fixture.receive({
          type,
          nodeId: "first-child",
          id: "main-content",
          text: "copy",
          enabled: false,
        });
      mocks.notifications.get("spy.picked")?.({ node: expected.children[0] });
      mocks.notifications.get("spy.hover")?.({ node: expected.children[0] });
      await fixture.provider.refresh();
      await mocks.commands.get("wintestkit.spy.startPick")?.();
      await mocks.commands.get("wintestkit.spy.revealRelocation")?.(
        "elsewhere",
      );
      expect(mocks.request).not.toHaveBeenCalled();
      expect(mocks.clipboard).not.toHaveBeenCalled();
      expect(fixture.sent).toHaveLength(count);
      fixture.provider.dispose();
    },
  );

  const appTour = async () => {
    const node = (nodeId: string, automationId = "", hasChildren = true) =>
      ({ nodeId, info: { controlType: automationId ? "Button" : "Pane", name: "", automationId, processId: 7 }, hasChildren });
    const window = { nodeId: "app-window", info: { controlType: "Window", name: "Orders", processId: 7 }, hasChildren: true };
    const children: Record<string, unknown[]> = {
      "app-window": [node("panel"), node("title", "TitleBar", false)],
      panel: [node("close", "Close", false), node("save", "Save", false)],
    };
    let covered = "save";
    let answer: (value: unknown) => void = () => {};
    const suggest = { promise: new Promise<unknown>((resolve) => { answer = resolve; }), resolve: (value: unknown) => answer(value) };
    mocks.request.mockImplementation(async (method: string, params?: { nodeId?: string; nodeIds?: string[] }) => {
      if (method === "inspect.roots") return params ? [{ ...window, nodeId: "code-window" }] : [window];
      if (method === "inspect.children") return children[params!.nodeId!] ?? [];
      if (method === "inspect.coverage")
        return { covered: params!.nodeIds!.includes(covered) ? { [covered]: { count: 1, bindingCount: 1, first: "Main.save" } } : {}, pending: [] };
      if (method === "inspect.properties") return { info: {}, properties: {}, ancestors: [] };
      if (method === "suggest.locator") return suggest.promise;
      if (method === "inspect.definitions") return { definitions: [{ id: "main-save", qualname: "Main.save", pageCount: 1 }], errors: [], pageCount: 1, appRunning: true };
      if (method === "app.status") return { running: true };
      return null;
    });
    const open = async () => {
      const fixture = await create(undefined, { tour: tutorialView(), focus: {}, onDidChange: () => ({ dispose() {} }) } as unknown as SetupMonitor);
      fixture.receive({ type: "ready" });
      await vi.waitFor(() => expect(fixture.sent.some((message) => message.type === "definitions")).toBe(true));
      return fixture;
    };
    return { open, window, children, suggest, cover: (nodeId: string) => { covered = nodeId; } };
  };
  it("shows the running app in the tour, at a control that a page defines", async () => {
    const app = await appTour();
    const fixture = await app.open();
    expect(fixture.sent.filter((message) => message.type === "roots").at(-1)).toMatchObject({ nodes: [app.window] });
    expect(fixture.sent.filter((message) => message.type === "children").map((message) => message.nodeId)).toEqual(["app-window", "panel"]);
    expect(fixture.sent.find((message) => message.type === "selected")).toMatchObject({ nodeId: "save" });
    expect(fixture.sent.find((message) => message.type === "state" && message.targetName === "Orders")).toMatchObject({ showOtherApps: false });
    // VS Code doesn't have to be in front for it.
    expect(mocks.request.mock.calls.filter(([method, params]) => method === "inspect.roots" && params)).toEqual([]);
    expect(fixture.sent.filter((message) => message.type === "tour").at(-1)).toMatchObject({
      tutorial: { text: "Explore the panel.\n\nThe example is your running app." },
    });
    // The locator can take a while in a large app, so the tour doesn't wait for it.
    expect(fixture.sent.some((message) => message.type === "suggestion")).toBe(false);
    app.suggest.resolve({ attributeName: "save", code: 'Button("AutomationId", "Save")', helpers: [] });
    await vi.waitFor(() => expect(fixture.sent.some((message) => message.type === "suggestion")).toBe(true));
    fixture.provider.dispose();
  });
  it("shows the tour's definitions and locator in the Properties view too", async () => {
    const app = await appTour();
    const fixture = await app.open();
    const { sent } = await openProperties();
    app.suggest.resolve({ attributeName: "save", code: 'Button("AutomationId", "Save")', helpers: [] });
    await vi.waitFor(() => expect(sent.some((message) => message.type === "suggestion")).toBe(true));
    expect(sent.find((message) => message.type === "definitions")).toMatchObject({ nodeId: "save", state: "ready", definitions: [{ qualname: "Main.save" }] });
    fixture.provider.dispose();
  });
  it("shows a control with an AutomationId when no page defines one", async () => {
    const app = await appTour();
    app.cover("none");
    const fixture = await app.open();
    expect(fixture.sent.find((message) => message.type === "selected")).toMatchObject({ nodeId: "title" });
    fixture.provider.dispose();
  });
  it("shows VS Code when the running app can't be read", async () => {
    const app = await appTour();
    const respond = mocks.request.getMockImplementation()!;
    app.children["code-window"] = [{ nodeId: "first" }, { nodeId: "content", info: { controlType: "Pane", name: "Orders" } }];
    app.suggest.resolve({ attributeName: "content", code: "", helpers: [] });
    mocks.request.mockImplementation(async (method: string, params?: { nodeId?: string }) => {
      if (method === "inspect.children" && params?.nodeId === "app-window") throw new Error("busy");
      return respond(method, params);
    });
    const fixture = await app.open();
    expect(fixture.sent.find((message) => message.type === "selected")).toMatchObject({ nodeId: "content" });
    expect(fixture.sent.filter((message) => message.type === "tour").at(-1)).toMatchObject({
      tutorial: { text: expect.stringContaining("The example is this VS Code window. Launch your app before the tour") },
    });
    fixture.provider.dispose();
  });

  it.each(["visibility", "resolve"])(
    "restores the current tutorial and frozen example after %s",
    async (reason) => {
      tutorialResponses();
      const tutorial: TourView = {
        ...tutorialView(),
        step: "spyProperties",
        spyTarget: "properties-pane",
      };
      const fixture = await create(undefined, {
        tour: tutorial,
        focus: {},
        onDidChange: () => ({ dispose() {} }),
      } as unknown as SetupMonitor);
      fixture.receive({ type: "ready" });
      await vi.waitFor(() =>
        expect(fixture.sent.at(-1)).toMatchObject({
          type: "tour",
          tutorial: { step: "spyProperties" },
        }),
      );
      await vi.waitFor(() =>
        expect(fixture.sent.some((message) => message.type === "coverage")).toBe(true),
      );
      const snapshot = fixture.sent.filter((message) => message.type !== "tour");
      fixture.sent.length = 0;
      mocks.request.mockClear();
      fixture.view.visible = false;
      fixture.visibility();
      fixture.view.visible = true;
      if (reason === "visibility") fixture.visibility();
      else {
        if (reason === "resolve")
          await fixture.provider.resolveWebviewView(
            fixture.view as unknown as vscode.WebviewView,
          );
        fixture.receive({ type: "ready" });
      }
      await vi.waitFor(() =>
        expect(fixture.sent.filter((message) => message.type !== "tour")).toEqual(snapshot),
      );
      expect(fixture.sent.at(-1)).toMatchObject({
        type: "tour",
        tutorial: { step: "spyProperties", spyTarget: "properties-pane" },
      });
      expect(mocks.request.mock.calls).toEqual([]);
      fixture.provider.dispose();
    },
  );

  it.each([true, false])(
    "shows all desktop apps while retaining the host (enumerated: %s)",
    async (includeHost) => {
      const expected = tutorialResponses();
      const respond = mocks.request.getMockImplementation()!;
      const otherApp = {
        nodeId: "other-app",
        info: { controlType: "Window", name: "Notepad", processId: 73 },
      };
      mocks.request.mockImplementation(
        async (method: string, params?: { includeOtherApps?: boolean }) => {
          if (method === "inspect.roots" && params?.includeOtherApps)
            return includeHost ? [expected.root, otherApp] : [otherApp];
          return respond(method, params);
        },
      );
      const setup = {
        tour: tutorialView(),
        focus: {},
        onDidChange: () => ({ dispose() {} }),
      } as unknown as SetupMonitor;
      const fixture = await create(undefined, setup);
      fixture.receive({ type: "ready" });
      await vi.waitFor(() =>
        expect(
          fixture.sent.some((message) => message.type === "definitions"),
        ).toBe(true),
      );
      expect(mocks.request).toHaveBeenCalledWith("inspect.roots", {
        includeOtherApps: true,
      });
      expect(fixture.sent).toContainEqual({
        type: "roots",
        nodes: [expected.root, otherApp],
      });
      expect(
        fixture.sent.find((message) => message.type === "state"),
      ).toMatchObject({ showOtherApps: true });
      expect(
        fixture.sent.find((message) => message.type === "selected"),
      ).toMatchObject({ nodeId: "content" });
      expect(
        fixture.sent.find((message) => message.type === "definitions"),
      ).toMatchObject({ definitions: [expected.definition] });
      fixture.provider.dispose();
    },
  );

  it("does not select a substitute when the expected content pane is missing", async () => {
    tutorialResponses();
    const respond = mocks.request.getMockImplementation()!;
    mocks.request.mockImplementation((method: string, params?: unknown) =>
      method === "inspect.children" ? Promise.resolve([]) : respond(method, params),
    );
    const next = vi.fn();
    const fixture = await create(undefined, {
      tour: { ...tutorialView(), step: "spyPick" },
      focus: {},
      next,
      onDidChange: () => ({ dispose() {} }),
    } as unknown as SetupMonitor);
    fixture.receive({ type: "ready" });
    await vi.waitFor(() =>
      expect(fixture.sent.at(-1)).toMatchObject({
        type: "tour",
        tutorial: {
          text: "The tour shows this VS Code window as its example, so the window has to be in front. Click in this window, then press Try again.",
          buttons: [{ id: "next", label: "Try again", primary: true }],
        },
      }),
    );
    // Neither the button nor coming back to the window moves on without the example; both read it again.
    const reads = () => mocks.request.mock.calls.filter(([method]) => method === "inspect.children").length;
    const before = reads();
    fixture.receive({ type: "tour", action: "next" });
    await vi.waitFor(() => expect(reads()).toBe(before + 1));
    await vi.waitFor(() => expect(fixture.sent.at(-1)).toMatchObject({ tutorial: { buttons: [{ label: "Try again" }] } }));
    expect(next).not.toHaveBeenCalled();
    mocks.windowState.forEach((listener) => listener({ focused: false }));
    expect(reads()).toBe(before + 1);
    expect(fixture.sent.some((message) => message.type === "selected")).toBe(
      false,
    );
    mocks.request.mockImplementation(respond);
    mocks.windowState.forEach((listener) => listener({ focused: true }));
    await vi.waitFor(() => expect(fixture.sent.some((message) => message.type === "selected")).toBe(true));
    fixture.receive({ type: "tour", action: "next" });
    await vi.waitFor(() => expect(next).toHaveBeenCalledOnce());
    fixture.provider.dispose();
  });

  it("only waits for the snapshot between tutorial steps two and three", async () => {
    tutorialResponses();
    const respond = mocks.request.getMockImplementation()!;
    let finishProperties: (value: unknown) => void = () => {};
    mocks.request.mockImplementation((method: string, params?: unknown) =>
      method === "inspect.properties"
        ? new Promise((resolve) => {
            finishProperties = resolve;
          })
        : respond(method, params),
    );
    let tutorial = tutorialView();
    let changed = () => {};
    const next = vi.fn(() => {
      tutorial = { ...tutorial, step: "spyPick" };
      changed();
    });
    const fixture = await create(undefined, {
      get tour() {
        return tutorial;
      },
      focus: {},
      next,
      onDidChange: (listener: () => void) => {
        changed = listener;
        return { dispose() {} };
      },
    } as unknown as SetupMonitor);
    fixture.receive({ type: "ready" });
    await vi.waitFor(() =>
      expect(mocks.request).toHaveBeenCalledWith("inspect.properties", {
        nodeId: "content",
      }),
    );
    expect(
      fixture.sent.filter((message) => message.type === "tour").at(-1),
    ).toMatchObject({
      tutorial: {
        step: "spy",
        text: "Explore the panel.",
        buttons: [{ id: "next" }],
      },
    });
    fixture.receive({ type: "tour", action: "next" });
    expect(next).toHaveBeenCalledOnce();
    expect(fixture.sent.at(-1)).toMatchObject({
      tutorial: {
        step: "spyPick",
        buttons: [],
        text: expect.stringContaining("Preparing the objects preview"),
      },
    });
    fixture.receive({ type: "tour", action: "next" });
    expect(next).toHaveBeenCalledOnce();
    finishProperties({ info: { name: "content" } });
    await vi.waitFor(() =>
      expect(fixture.sent.at(-1)).toMatchObject({
        tutorial: { step: "spyPick", buttons: [{ id: "next" }] },
      }),
    );
    fixture.receive({ type: "tour", action: "next" });
    expect(next).toHaveBeenCalledTimes(2);
    fixture.provider.dispose();
  });

  it("restores ordinary Spy actions after closing the tutorial", async () => {
    tutorialResponses();
    let tutorial: TourView | undefined = tutorialView();
    let changed = () => {};
    const fixture = await create(undefined, {
      get tour() {
        return tutorial;
      },
      focus: {},
      onDidChange: (listener: () => void) => {
        changed = listener;
        return { dispose() {} };
      },
    } as unknown as SetupMonitor);
    fixture.receive({ type: "ready" });
    await vi.waitFor(() =>
      expect(fixture.sent.some((message) => message.type === "selected")).toBe(
        true,
      ),
    );
    tutorial = undefined;
    changed();
    fixture.receive({ type: "copy", text: "available again" });
    expect(mocks.clipboard).toHaveBeenCalledWith("available again");
    fixture.provider.dispose();
  });

  it("does not publish a late tutorial snapshot after the tutorial closes", async () => {
    tutorialResponses();
    const respond = mocks.request.getMockImplementation()!;
    let finishProperties: (value: unknown) => void = () => {};
    mocks.request.mockImplementation((method: string, params?: unknown) =>
      method === "inspect.properties"
        ? new Promise((resolve) => {
            finishProperties = resolve;
          })
        : respond(method, params),
    );
    let tutorial: TourView | undefined = tutorialView();
    let changed = () => {};
    const fixture = await create(undefined, {
      get tour() {
        return tutorial;
      },
      focus: {},
      onDidChange: (listener: () => void) => {
        changed = listener;
        return { dispose() {} };
      },
    } as unknown as SetupMonitor);
    fixture.receive({ type: "ready" });
    await vi.waitFor(() =>
      expect(mocks.request).toHaveBeenCalledWith("inspect.properties", {
        nodeId: "content",
      }),
    );
    tutorial = undefined;
    changed();
    finishProperties({ info: { name: "late object" } });
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(fixture.sent.some((message) => message.type === "selected")).toBe(
      false,
    );
    expect(
      fixture.sent.filter((message) => message.type === "tour").at(-1),
    ).toMatchObject({ tutorial: undefined });
    fixture.provider.dispose();
  });

  it("keeps the displayed tutorial snapshot fixed through server and workspace changes", async () => {
    tutorialResponses();
    const fixture = await create(undefined, {
      tour: tutorialView(),
      focus: {},
      onDidChange: () => ({ dispose() {} }),
    } as unknown as SetupMonitor);
    fixture.receive({ type: "ready" });
    await vi.waitFor(() =>
      expect(
        fixture.sent.some((message) => message.type === "definitions"),
      ).toBe(true),
    );
    const count = fixture.sent.length;
    fixture.serverChanged("ready");
    fixture.activate({
      root: { fsPath: "C:/another", toString: () => "another" },
      name: "another",
    });
    fixture.visibility();
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(
      fixture.sent.slice(count).filter((message) => message.type !== "tour"),
    ).toEqual(
      fixture.sent.slice(0, count).filter((message) => message.type !== "tour"),
    );
    fixture.provider.dispose();
  });

  it("refreshes after app actions only for the visible matching project", async () => {
    const fixture = await create();
    const project = {
      root: { fsPath: "C:/demo", toString: () => "demo" },
      name: "demo",
    } as import("../../src/server/serverManager").Project;
    mocks.request.mockImplementation((method: string) =>
      Promise.resolve(method === "inspect.refresh" ? { nodes: [], status: { running: true } } : []),
    );
    await fixture.provider.refreshForProject({
      ...project,
      root: { toString: () => "other" } as vscode.Uri,
    });
    expect(mocks.request).not.toHaveBeenCalled();
    fixture.view.visible = false;
    await fixture.provider.refreshForProject(project);
    expect(mocks.request).not.toHaveBeenCalled();
    fixture.view.visible = true;
    await fixture.provider.refreshForProject(project);
    expect(mocks.request).toHaveBeenCalledWith("inspect.refresh", { includeOtherApps: true });
    expect(fixture.sent).toContainEqual({ type: "roots", nodes: [] });
    fixture.provider.dispose();
  });
  it("places the other-apps toggle after collapse and draws no lines in the tree", async () => {
    const fixture = await create();
    const html = fixture.view.webview.html;
    expect(html).toMatch(/id="pick"[\s\S]*id="refresh"[\s\S]*id="collapse"/);
    expect(html).toMatch(
      /id="collapse"[\s\S]*?<\/button>\s*<button[\s\S]*?id="other-apps"/,
    );
    expect(html).toMatch(/id="other-apps"[\s\S]*?\bhidden\b/);
    // One name for a switch: whether it is pressed says if it is on.
    expect(html).toMatch(/id="page-boxes-color"[\s\S]*?\/>\s*<\/span>\s*<button\s+id="other-apps"[\s\S]*?<span>Other apps<\/span>/);
    expect(html).not.toContain("Show Only Selected App");
    const css = readFileSync("media/spy/spy.css", "utf8");
    expect(css).not.toMatch(/#tree ul[^{]*::(before|after)/);
    expect(css).toMatch(/#tree ul\s*\{[^}]*margin-left:\s*var\(--tree-indent, 22px\)/);
    const script = readFileSync("media/spy/spy.js", "utf8");
    expect(script).toContain('post("showOtherApps"');
    expect(script).toContain("vscode.getState()");
    fixture.provider.dispose();
  });
  it("scopes roots to the current app until other apps are requested", async () => {
    mocks.request.mockImplementation((method: string) =>
      Promise.resolve(
        method === "inspect.refresh" ? { nodes: [], status: { running: true, pids: [7] } } : [],
      ),
    );
    const fixture = await create();
    const rootCalls = () =>
      mocks.request.mock.calls.filter((call) => call[0] === "inspect.refresh");
    fixture.receive({ type: "ready", showOtherApps: false });
    await vi.waitFor(() => expect(rootCalls()).toEqual([["inspect.refresh"]]));
    expect(fixture.sent).toContainEqual(
      expect.objectContaining({
        type: "state",
        appRunning: true,
        targetName: "demo",
        showOtherApps: false,
      }),
    );
    mocks.request.mockClear();
    fixture.receive({ type: "showOtherApps", enabled: true });
    await vi.waitFor(() =>
      expect(rootCalls()).toEqual([
        ["inspect.refresh", { includeOtherApps: true }],
      ]),
    );
    expect(fixture.sent).toContainEqual(
      expect.objectContaining({
        type: "state",
        appRunning: true,
        targetName: "demo",
        showOtherApps: true,
      }),
    );
    mocks.request.mockClear();
    fixture.receive({ type: "refresh" });
    await vi.waitFor(() =>
      expect(rootCalls()).toEqual([
        ["inspect.refresh", { includeOtherApps: true }],
      ]),
    );
    mocks.request.mockClear();
    fixture.receive({ type: "showOtherApps", enabled: false });
    await vi.waitFor(() => expect(rootCalls()).toEqual([["inspect.refresh"]]));
    mocks.request.mockClear();
    fixture.receive({ type: "showOtherApps", enabled: "yes" });
    await new Promise((resolve) => setTimeout(resolve, 10));
    expect(mocks.request).not.toHaveBeenCalled();
    fixture.provider.dispose();
  });
  describe("picker scope", () => {
    const starts = () =>
      mocks.request.mock.calls.filter((call) => call[0] === "spy.start").map((call) => call[1] as Record<string, unknown>);
    const picking = async (fixture: Awaited<ReturnType<typeof create>>) => {
      fixture.receive({ type: "ready", showOtherApps: false });
      await vi.waitFor(() => expect(mocks.request).toHaveBeenCalledWith("inspect.refresh"));
      fixture.receive({ type: "pick" });
      await vi.waitFor(() =>
        expect(fixture.sent).toContainEqual(expect.objectContaining({ type: "state", picking: true })),
      );
    };
    beforeEach(() => {
      mocks.request.mockReset().mockImplementation((method: string) =>
        Promise.resolve(
          method === "inspect.refresh"
            ? { nodes: [], status: { running: true, pids: [7] } }
            : method.startsWith("spy.") ? null : [],
        ),
      );
    });
    it("picks only from the selected app until other apps are shown", async () => {
      const fixture = await create(undefined, undefined, undefined, false, true, true);
      await picking(fixture);
      expect(starts()).toEqual([expect.objectContaining({ includeOtherApps: false })]);
      fixture.receive({ type: "showOtherApps", enabled: true });
      // The running picker starts again with the new scope, then the tree reloads.
      await vi.waitFor(() => expect(starts()).toHaveLength(2));
      expect(starts()[1]).toMatchObject({ includeOtherApps: true });
      expect(starts()[1].sessionId).not.toBe(starts()[0].sessionId);
      expect(mocks.request).toHaveBeenCalledWith("spy.stop");
      await vi.waitFor(() =>
        expect(mocks.request).toHaveBeenCalledWith("inspect.refresh", { includeOtherApps: true }),
      );
      expect(fixture.sent.filter((message) => message.type === "state").at(-1)).toMatchObject({
        picking: true,
        showOtherApps: true,
      });
      fixture.provider.dispose();
    });
    it("explains a Ctrl+Click in another app and switches to every app on request", async () => {
      const fixture = await create(undefined, undefined, undefined, false, true, true);
      await picking(fixture);
      const session = latestSession();
      mocks.warning.mockResolvedValueOnce("Show Other Apps");
      const refuse = mocks.notifications.get("spy.outOfScope")!;
      refuse({ sessionId: "an earlier picker", processId: 9, app: "Helper", appRunning: true });
      expect(mocks.warning).not.toHaveBeenCalled();
      refuse({ sessionId: session, processId: 9, app: "Helper", appRunning: true });
      refuse({ sessionId: session, processId: 9, app: "Helper", appRunning: true }); // a double-click
      await vi.waitFor(() => expect(starts()).toHaveLength(2));
      expect(mocks.warning).toHaveBeenCalledTimes(1);
      expect(mocks.warning).toHaveBeenCalledWith(
        "Can't pick from Helper: the Spy shows only Demo. Turn on Other apps to pick from any app.",
        "Show Other Apps",
      );
      expect(starts()[1]).toMatchObject({ includeOtherApps: true });
      await vi.waitFor(() =>
        expect(fixture.sent).toContainEqual(expect.objectContaining({ type: "state", showOtherApps: true, picking: true })),
      );
      fixture.provider.dispose();
    });
    it("opens the app's row when the click was in an app that runs as administrator", async () => {
      const fixture = await create(undefined, undefined, undefined, false, true, true);
      await picking(fixture);
      const blocked = mocks.notifications.get("spy.blocked")!;
      const session = latestSession();
      blocked({ sessionId: "an earlier picker", processId: 9 });
      expect(mocks.request).not.toHaveBeenCalledWith("spy.stop");
      mocks.request.mockClear();
      mocks.request.mockImplementation((method: string) => Promise.resolve(method === "inspect.refresh"
        ? { nodes: [{ nodeId: "w", hasChildren: false, info: { controlType: "Window", name: "Orders", processId: 9, administrator: "blocked" } }], status: { running: true } } : {}));
      const reads = () => mocks.request.mock.calls.filter(([method]) => method === "inspect.refresh").length;
      const opened = () => fixture.sent.filter((message) => message.type === "openBlocked");
      blocked({ sessionId: session, processId: 9 });
      await vi.waitFor(() => expect(opened()).toEqual([{ type: "openBlocked", processId: 9 }]));
      expect(mocks.request).toHaveBeenCalledWith("spy.stop");
      expect([reads(), mocks.warning.mock.calls.length]).toEqual([1, 0]);
      expect(fixture.sent.map((message) => message.type).lastIndexOf("roots")).toBeLessThan(fixture.sent.findIndex((message) => message.type === "openBlocked"));
      fixture.provider.dispose();
    });
    it("passes on the button of that row, with the app's name when it isn't the tested one", async () => {
      const fixture = await create();
      for (const name of [undefined, "regedit"]) {
        fixture.receive({ type: "restartAsAdministrator", ...(name ? { name } : {}) });
        await vi.waitFor(() => expect(mocks.command).toHaveBeenLastCalledWith("wintestkit.restartAsAdministrator", expect.objectContaining({ resourceUri: expect.anything() }), name));
      }
      fixture.provider.dispose();
    });
    it("says when the selected app is not running and keeps the scope if dismissed", async () => {
      const fixture = await create(undefined, undefined, undefined, false, true, true);
      await picking(fixture);
      mocks.notifications.get("spy.outOfScope")!({ sessionId: latestSession(), processId: 9, app: "", appRunning: false });
      await vi.waitFor(() =>
        expect(mocks.warning).toHaveBeenCalledWith(
          "Can't pick from that app: the Spy shows only Demo, which is not running. Turn on Other apps to pick from any app.",
          "Show Other Apps",
        ),
      );
      await new Promise((resolve) => setTimeout(resolve, 10));
      expect(starts()).toHaveLength(1);
      expect(mocks.request).not.toHaveBeenCalledWith("inspect.refresh", { includeOtherApps: true });
      fixture.provider.dispose();
    });
    it("counts the app's companion processes as part of the selected app", async () => {
      mocks.request.mockImplementation((method: string) =>
        Promise.resolve(
          method === "inspect.refresh"
            ? { nodes: [], status: { running: true, pids: [7], companions: [{ process: "Helper.exe", pids: [8, 9] }, { process: "Viewer.exe", pids: [] }] } }
            : method.startsWith("spy.") ? null : [],
        ),
      );
      const client = {
        request: mocks.request,
        onNotification: (name: string, callback: (value: unknown) => void) => {
          mocks.notifications.set(name, callback);
          return { dispose() {} };
        },
      };
      const config = { app: { process: "Demo.exe", companions: ["Helper.exe", "Viewer.exe"] } };
      const fixture = await create(
        () => Promise.resolve({ client, initialized: { config, capabilities: { managedInspector: false, spyScope: true } } }),
      );
      await picking(fixture);
      expect(fixture.sent).toContainEqual(expect.objectContaining({ type: "state", appPids: [7], companionPids: [8, 9] }));
      mocks.notifications.get("spy.outOfScope")!({ sessionId: latestSession(), processId: 3, app: "Notepad", appRunning: true });
      await vi.waitFor(() =>
        expect(mocks.warning).toHaveBeenCalledWith(
          "Can't pick from Notepad: the Spy shows only Demo, Helper and Viewer. Turn on Other apps to pick from any app.",
          "Show Other Apps",
        ),
      );
      fixture.provider.dispose();
    });
    it("leaves the scope out for a backend that does not support it", async () => {
      const fixture = await create();
      await picking(fixture);
      expect(starts()).toHaveLength(1);
      expect(starts()[0]).not.toHaveProperty("includeOtherApps");
      mocks.request.mockClear();
      fixture.receive({ type: "showOtherApps", enabled: true });
      await vi.waitFor(() =>
        expect(mocks.request).toHaveBeenCalledWith("inspect.refresh", { includeOtherApps: true }),
      );
      expect(mocks.request).not.toHaveBeenCalledWith("spy.stop");
      fixture.provider.dispose();
    });
  });
  it("puts the selected object in one shared section above the property tabs", () => {
    const html = readFileSync("media/spy/spy.html", "utf8");
    const selection = html.slice(html.indexOf('id="selection-sheet"'), html.indexOf('id="properties-pane"'));
    const properties = html.slice(html.indexOf('id="properties-pane"'), html.indexOf('id="details-footer"'));
    const order = ["details-heading", "selection-summary", "definitions-group", "locator-panel", "object-preview"].map((id) => selection.indexOf(`id="${id}"`));
    expect(order.every((at) => at >= 0)).toBe(true);
    expect([...order].sort((a, b) => a - b)).toEqual(order);
    expect(selection).not.toContain('id="property-groups"');
    for (const id of ["sidebar-inspector", "property-groups", "properties", "state-properties", "geometry-properties", "automation-properties", "all-properties"])
      expect(properties).toContain(`id="${id}"`);
    expect(properties).not.toContain('id="definitions-group"');
    // The duplicates of the old two-place layout are gone.
    for (const id of ["properties-selection", "properties-elsewhere", "properties-empty", "selection-open-definition", "properties-open-definition", "properties-highlight", "selection-main"])
      expect(html).not.toContain(`id="${id}"`);
    const footer = html.slice(html.indexOf('id="details-footer"'));
    expect(footer).toContain('id="show-properties"');
    expect(footer).toContain("codicon-symbol-property");
    expect(footer).toContain("Open Properties");
  });
  it("keeps the scope control visible without any scope text", () => {
    const script = readFileSync("media/spy/spy.js", "utf8");
    const html = readFileSync("media/spy/spy.html", "utf8");
    expect(script).toContain("otherApps.hidden = false");
    expect(script).toContain("otherApps.disabled = false");
    expect(script).not.toContain("Showing");
    expect(html).not.toContain("scope-context");
  });
  it("blurs the object tree behind a spinner and status while it loads", () => {
    const script = readFileSync("media/spy/spy.js", "utf8");
    const html = readFileSync("media/spy/spy.html", "utf8");
    const css = readFileSync("media/spy/spy.css", "utf8");
    expect(html).toContain('id="tree-overlay" role="status"');
    expect(html).toContain('id="tree-stage"');
    expect(script).toContain(
      'element("tree-stage").dataset.busy = String(reloading)',
    );
    expect(script).toContain("Reloading objects…");
    expect(css).toContain('#tree-stage[data-busy="true"] #tree-region');
    expect(css).toContain("filter: blur(3px)");
  });
  it("always starts with all desktop windows and keeps the narrowing button", () => {
    const script = readFileSync("media/spy/spy.js", "utf8");
    const html = readFileSync("media/spy/spy.html", "utf8");
    expect(script).toContain("let showOtherApps = true;");
    expect(script).not.toContain("persisted");
    expect(html).toContain('id="other-apps"');
  });
  it("uses roving focus and tree keyboard semantics for Spy nodes", () => {
    const script = readFileSync("media/spy/spy.js", "utf8");
    expect(script).toContain('addEventListener("focusin"');
    expect(script).toContain("entry.children.querySelector");
    expect(script).toContain('event.key === " "');
    expect(script).toContain('children.setAttribute("role", "group")');
  });
  it("drops a superseded scope's roots and selection", async () => {
    let finishFirst: (nodes: unknown[]) => void = () => {};
    let finishSecond: (nodes: unknown[]) => void = () => {};
    let finishSelect: (value: unknown) => void = () => {};
    let rootCalls = 0;
    mocks.request.mockImplementation(
      (method: string, params?: { includeOtherApps?: boolean }) => {
        if (method === "app.status")
          return Promise.resolve({ running: true, pids: [7] });
        if (method === "inspect.refresh") {
          rootCalls += 1;
          return new Promise<unknown[]>((resolve) => {
            if (params?.includeOtherApps) finishSecond = resolve;
            else finishFirst = resolve;
          }).then((nodes) => ({ nodes, status: { running: true } }));
        }
        if (method === "inspect.properties")
          return new Promise((resolve) => {
            finishSelect = resolve;
          });
        if (method === "suggest.locator")
          return Promise.resolve({ helpers: [], code: "Element()" });
        return Promise.resolve(undefined);
      },
    );
    const fixture = await create();
    fixture.receive({ type: "ready", showOtherApps: false });
    await vi.waitFor(() => expect(rootCalls).toBe(1));
    fixture.receive({ type: "select", nodeId: "kept" });
    await vi.waitFor(() =>
      expect(mocks.request).toHaveBeenCalledWith("inspect.properties", {
        nodeId: "kept",
      }),
    );
    fixture.receive({ type: "showOtherApps", enabled: true });
    await vi.waitFor(() => expect(rootCalls).toBe(2));
    finishFirst([{ nodeId: "scoped" }]);
    finishSelect({ info: { name: "Kept" }, properties: {}, ancestors: [] });
    finishSecond([{ nodeId: "other" }]);
    await vi.waitFor(() =>
      expect(
        fixture.sent.filter((message) => message.type === "roots"),
      ).toEqual([{ type: "roots", nodes: [{ nodeId: "other" }] }]),
    );
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(fixture.sent.filter((message) => message.type === "roots")).toEqual([
      { type: "roots", nodes: [{ nodeId: "other" }] },
    ]);
    expect(fixture.sent.some((message) => message.type === "selected")).toBe(
      false,
    );
    fixture.provider.dispose();
  });
  it("keeps the other-apps scope when revealing a picked control", async () => {
    mocks.request.mockImplementation((method: string) =>
      Promise.resolve(
        method === "inspect.refresh"
          ? { nodes: [], status: { running: true } }
          : method === "inspect.properties"
            ? {
                info: { controlType: "Button", name: "Save" },
                properties: {},
                ancestors: [],
              }
            : method === "inspect.roots"
              ? []
              : undefined,
      ),
    );
    const fixture = await create();
    fixture.receive({ type: "showOtherApps", enabled: false });
    fixture.receive({ type: "showOtherApps", enabled: true });
    await vi.waitFor(() =>
      expect(mocks.request).toHaveBeenCalledWith("inspect.refresh", {
        includeOtherApps: true,
      }),
    );
    mocks.request.mockClear();
    fixture.receive({ type: "pick" });
    await vi.waitFor(() =>
      expect(latestSession()).toBeTypeOf("string"),
    );
    mocks.notifications.get("spy.picked")?.({
      sessionId: latestSession(),
      node: { nodeId: "picked", info: { controlType: "Button", name: "Save" } },
      suggestion: { helpers: [], code: "Element()" },
    });
    await vi.waitFor(() =>
      expect(mocks.request).toHaveBeenCalledWith("inspect.roots", {
        includeOtherApps: true,
      }),
    );
    fixture.provider.dispose();
  });
  it("drops a picked reveal superseded by a scope change", async () => {
    let finishReveal: (nodes: unknown[]) => void = () => {};
    let finishRefresh: (nodes: unknown[]) => void = () => {};
    mocks.request.mockImplementation(
      (method: string) => {
        if (method === "app.status")
          return Promise.resolve({ running: true, pids: [7] });
        if (method === "inspect.properties")
          return Promise.resolve({
            info: { controlType: "Button", name: "Save" },
            properties: {},
            ancestors: [],
          });
        if (method === "inspect.refresh")
          return new Promise<unknown[]>((resolve) => { finishRefresh = resolve; })
            .then((nodes) => ({ nodes, status: { running: true } }));
        if (method === "inspect.roots")
          return new Promise((resolve) => { finishReveal = resolve; });
        return Promise.resolve(undefined);
      },
    );
    const fixture = await create();
    fixture.receive({ type: "showOtherApps", enabled: false });
    fixture.receive({ type: "pick" });
    await vi.waitFor(() =>
      expect(latestSession()).toBeTypeOf("string"),
    );
    mocks.notifications.get("spy.picked")?.({
      sessionId: latestSession(),
      node: { nodeId: "picked", info: { controlType: "Button", name: "Save" } },
      suggestion: { helpers: [], code: "Element()" },
    });
    await vi.waitFor(() =>
      expect(mocks.request).toHaveBeenCalledWith("inspect.roots"),
    );
    fixture.receive({ type: "showOtherApps", enabled: true });
    await vi.waitFor(() =>
      expect(mocks.request).toHaveBeenCalledWith("inspect.refresh", {
        includeOtherApps: true,
      }),
    );
    finishRefresh([{ nodeId: "other" }]);
    finishReveal([{ nodeId: "scoped" }]);
    await vi.waitFor(() =>
      expect(
        fixture.sent.filter((message) => message.type === "roots"),
      ).toEqual([{ type: "roots", nodes: [{ nodeId: "other" }] }]),
    );
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(fixture.sent.filter((message) => message.type === "roots")).toEqual([
      { type: "roots", nodes: [{ nodeId: "other" }] },
    ]);
    expect(
      fixture.sent.some(
        (message) => message.type === "picked" || message.type === "selected",
      ),
    ).toBe(false);
    fixture.provider.dispose();
  });
  it("reloads the tree when the server becomes ready after a failed startup", async () => {
    let rejectConnection: (error: Error) => void = () => {};
    const connect = vi.fn().mockImplementationOnce(
      () =>
        new Promise((resolve, reject) => {
          rejectConnection = reject;
        }),
    );
    const fixture = await create(connect);
    mocks.request.mockImplementation((method: string) =>
      Promise.resolve(method === "inspect.refresh" ? { nodes: [], status: { running: true } } : []),
    );
    fixture.receive({ type: "ready" });
    await vi.waitFor(() => expect(connect).toHaveBeenCalledOnce());
    fixture.serverChanged("error");
    fixture.serverChanged("ready");
    connect.mockResolvedValue({
      client: {
        request: mocks.request,
        onNotification: () => ({ dispose() {} }),
      },
      initialized: { config: {} },
    });
    rejectConnection(new Error("server stopped"));
    await vi.waitFor(() =>
      expect(fixture.sent).toContainEqual({ type: "roots", nodes: [] }),
    );
    expect(connect).toHaveBeenCalledTimes(2);
    fixture.provider.dispose();
  });
  it("uses a restrictive CSP, validates messages and copies text", async () => {
    const fixture = await create();
    expect(fixture.view.webview.html).toContain("default-src 'none'");
    expect(fixture.view.webview.html).toContain("img-src data:");
    expect(fixture.view.webview.html).not.toContain('id="loading"');
    expect(fixture.view.webview.html).toContain('id="tree-overlay"');
    expect(fixture.view.webview.html).not.toContain('id="tree-loading"');
    expect(fixture.view.webview.html).toContain('id="details-loading"');
    expect(fixture.view.webview.html).toContain('id="details-empty"');
    expect(fixture.view.webview.html).toMatch(
      /script-src 'nonce-[a-f0-9]{48}'/,
    );
    expect(fixture.view.webview.html).not.toContain("{{");
    fixture.receive({ type: "execute", command: "unsafe" });
    expect(mocks.request).not.toHaveBeenCalled();
    fixture.receive({ type: "copy", text: "ok = Element()" });
    await vi.waitFor(() =>
      expect(mocks.clipboard).toHaveBeenCalledWith("ok = Element()"),
    );
    fixture.provider.dispose();
  });
  it("loads executable icons after roots and reports each refresh phase", async () => {
    const roots = [{ nodeId: "root", info: { processId: 123 } }];
    mocks.request.mockImplementation((method: string) =>
      Promise.resolve(method === "inspect.refresh" ? { nodes: roots, status: { running: true } } : roots),
    );
    mocks.icons.mockResolvedValueOnce({ "123": "data:image/png;base64,abcd" });
    const fixture = await create();
    await fixture.provider.refresh();
    expect(mocks.icons).toHaveBeenCalledWith([123]);
    expect(fixture.sent).toContainEqual({
      type: "rootIcons",
      icons: { "123": "data:image/png;base64,abcd" },
    });
    expect(
      fixture.sent.findIndex((message) => message.type === "roots"),
    ).toBeLessThan(
      fixture.sent.findIndex((message) => message.type === "rootIcons"),
    );
    const progress = fixture.sent.filter(
      (message) => message.type === "progress",
    );
    expect(
      progress.some((message) => message.phase === "Refreshing root windows"),
    ).toBe(true);
    expect(progress.at(-1)).toMatchObject({
      done: true,
      completed: 2,
      total: 2,
    });
    expect(new Set(progress.map((message) => message.taskId)).size).toBe(1);
    fixture.provider.dispose();
  });
  it("cleans up loading progress when a request fails", async () => {
    mocks.request.mockRejectedValue(new Error("cannot connect"));
    const fixture = await create();
    fixture.receive({ type: "refresh" });
    await vi.waitFor(() =>
      expect(fixture.sent.some((message) => message.type === "error")).toBe(
        true,
      ),
    );
    expect(
      fixture.sent.filter((message) => message.type === "progress").at(-1),
    ).toMatchObject({ done: true, failed: true, target: "tree" });
    fixture.provider.dispose();
  });
  it("does not resurrect failed progress when a parallel inspection phase finishes", async () => {
    let finishHighlight: (value: unknown) => void = () => {};
    mocks.request.mockImplementation((method: string) => {
      if (method === "inspect.properties")
        return Promise.reject(new Error("element gone"));
      if (method === "inspect.highlight")
        return new Promise((resolve) => {
          finishHighlight = resolve;
        });
      return Promise.resolve({});
    });
    const fixture = await create();
    fixture.receive({ type: "select", nodeId: "control" });
    await vi.waitFor(() =>
      expect(fixture.sent.some((message) => message.type === "error")).toBe(
        true,
      ),
    );
    const count = fixture.sent.filter(
      (message) => message.type === "progress",
    ).length;
    finishHighlight(undefined);
    await new Promise((resolve) => setTimeout(resolve, 10));
    const progress = fixture.sent.filter(
      (message) => message.type === "progress",
    );
    expect(progress).toHaveLength(count);
    expect(progress.at(-1)).toMatchObject({
      done: true,
      failed: true,
      target: "details",
    });
    fixture.provider.dispose();
  });
  it("discards icon results from an obsolete refresh", async () => {
    let finishIcons: (value: Record<string, string>) => void = () => {};
    mocks.request.mockImplementation((method: string) =>
      Promise.resolve(
        method === "inspect.refresh"
          ? { nodes: [{ nodeId: "root", info: { processId: 123 } }], status: { running: true } }
          : [{ nodeId: "root", info: { processId: 123 } }],
      ),
    );
    mocks.icons.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          finishIcons = resolve;
        }),
    );
    mocks.icons.mockResolvedValueOnce({ "123": "data:image/png;base64,bmV3" });
    const fixture = await create();
    const first = fixture.provider.refresh();
    await vi.waitFor(() => expect(mocks.icons).toHaveBeenCalledTimes(1));
    await fixture.provider.refresh();
    finishIcons({ "123": "data:image/png;base64,b2xk" });
    await first;
    expect(
      fixture.sent.filter((message) => message.type === "rootIcons"),
    ).toEqual([
      { type: "rootIcons", icons: { "123": "data:image/png;base64,bmV3" } },
    ]);
    fixture.provider.dispose();
  });
  it("still delivers icons when a row is selected while they load", async () => {
    let finishIcons: (icons: Record<string, string>) => void = () => undefined;
    const roots = [{ nodeId: "root", info: { processId: 123 } }];
    mocks.request.mockImplementation((method: string) =>
      Promise.resolve(method === "inspect.refresh" ? { nodes: roots, status: { running: true } } : roots),
    );
    mocks.icons.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          finishIcons = resolve;
        }),
    );
    const fixture = await create();
    await fixture.provider.refresh();
    await vi.waitFor(() => expect(mocks.icons).toHaveBeenCalledTimes(1));
    fixture.receive({ type: "select", nodeId: "root" });
    finishIcons({ "123": "data:image/png;base64,abcd" });
    await vi.waitFor(() =>
      expect(fixture.sent).toContainEqual({
        type: "rootIcons",
        icons: { "123": "data:image/png;base64,abcd" },
      }),
    );
    fixture.provider.dispose();
  });
  it("reports per-node expansion progress and completes after children arrive", async () => {
    mocks.request.mockResolvedValue([]);
    const fixture = await create();
    fixture.receive({ type: "expand", nodeId: "branch" });
    await vi.waitFor(() =>
      expect(fixture.sent.some((message) => message.type === "children")).toBe(
        true,
      ),
    );
    const progress = fixture.sent.filter(
      (message) => message.type === "progress",
    );
    expect(progress.at(-1)).toMatchObject({
      nodeId: "branch",
      target: "tree",
      failed: false,
      completed: 2,
      total: 2,
      done: true,
    });
    expect(
      progress.some((message) => message.phase === "Reading child controls"),
    ).toBe(true);
    fixture.provider.dispose();
  });
  it.each(["empty", "blocked", "partial", "error", "attach"])("protects existing children on %s refresh results", async (kind) => {
    const root = { nodeId: "root", hasChildren: true, info: { name: "App", controlType: "Window", processId: 42 } };
    mocks.request.mockImplementation(async (method: string) => {
      if (method === "inspect.refresh") return { nodes: [root], status: { running: true, pids: [42] } };
      if (method === "inspect.children") {
        if (kind === "error") throw new Error("unavailable");
        if (kind === "attach") return { attachRequired: true, process: { pid: 42, creationTimeUtc: "test" } };
        if (kind === "blocked") return { blocked: { code: "unavailable", hint: "no" } };
        if (kind === "partial") return { nodes: [root], nextPageToken: "repeat" };
        return [];
      }
      return {};
    });
    const fixture = await create();
    await fixture.provider.refresh();
    await fixture.provider.refresh();
    const refresh = [...fixture.sent].reverse().find((message) => message.type === "rootsDiff");
    expect(refresh).toBeDefined();
    fixture.receive({ type: "refreshChildren", nodeId: "root", revision: refresh!.revision });
    await vi.waitFor(() => expect(fixture.sent).toContainEqual(expect.objectContaining({ type: "childrenDiff", nodeId: "root", blocked: expect.any(Object) })));
    fixture.provider.dispose();
  });
  describe("a search of the whole app", () => {
    const window = (nodeId: string, name: string, processId = 42) => ({ nodeId, hasChildren: true, info: { name, controlType: "Window", processId } });
    const main = window("main", "Main"), dialog = window("dialog", "Options"), mail = window("mail", "Mail", 7);
    const save = { nodeId: "save", hasChildren: false, info: { name: "Save", controlType: "Button", processId: 42 } };
    const setup = async (search: (params: { nodeId: string; text: string }) => unknown, running = true) => {
      mocks.request.mockImplementation(async (method: string, params: { nodeId: string; text: string }) => {
        if (method === "inspect.refresh") return { nodes: [main, dialog, mail], status: { running, pids: running ? [42] : [] } };
        if (method === "inspect.roots") return [main, dialog, mail];
        if (method === "inspect.children") return params.nodeId === "dialog" ? [save] : [];
        if (method === "inspect.search") return search(params);
        if (method === "inspect.properties") return { info: save.info, properties: {}, ancestors: [dialog] };
        if (method === "inspect.definitions") return { definitions: [], errors: [], pageCount: 0 };
        return undefined;
      });
      const fixture = await create();
      fixture.receive({ type: "ready" });
      await vi.waitFor(() => expect(fixture.sent.some((message) => message.type === "roots")).toBe(true));
      const results = () => fixture.sent.filter((message) => message.type === "searchResults");
      return { ...fixture, results };
    };
    it("finds an object the tree hasn't loaded and shows it there", async () => {
      const spy = await setup(({ nodeId }) => ({ matches: nodeId === "dialog" ? [{ node: save, path: ['TabItem "Files"'] }] : [], complete: true }));
      spy.receive({ type: "searchApp", text: "save" });
      await vi.waitFor(() => expect(spy.results()).toEqual([{ type: "searchResults", text: "save", matches: [{ node: save, path: ['TabItem "Files"'] }], complete: true }]));
      const asked = mocks.request.mock.calls.filter(([method]) => method === "inspect.search").map(([, params]) => params as unknown);
      // Both windows of the app, and no other app.
      expect(asked).toEqual([{ nodeId: "main", text: "save", tree: "objects" }, { nodeId: "dialog", text: "save", tree: "objects" }]);
      spy.receive({ type: "openFound", nodeId: "save" });
      await vi.waitFor(() => expect(spy.sent).toContainEqual(expect.objectContaining({ type: "selected", nodeId: "save", treeNodeId: "save" })));
      expect(spy.sent).toContainEqual(expect.objectContaining({ type: "childrenDiff", nodeId: "dialog", nodes: [save] }));
      await vi.waitFor(() => expect(mocks.request.mock.calls.some(([method]) => method === "inspect.definitions")).toBe(true));
      spy.provider.dispose();
    });
    it("opens nothing that the last search didn't find", async () => {
      const spy = await setup(() => ({ matches: [], complete: true }));
      spy.receive({ type: "openFound", nodeId: "save" });
      spy.receive({ type: "searchApp", text: "x" });
      await vi.waitFor(() => expect(spy.results()).toHaveLength(1));
      expect(spy.sent.some((message) => message.type === "selected")).toBe(false);
      spy.provider.dispose();
    });
    it("searches the other app whose row is selected", async () => {
      const spy = await setup(() => ({ matches: [], complete: true }));
      spy.receive({ type: "searchApp", text: "inbox", processId: 7 });
      await vi.waitFor(() => expect(spy.results()).toHaveLength(1));
      expect(mocks.request.mock.calls.filter(([method]) => method === "inspect.search").map(([, params]) => (params as { nodeId: string }).nodeId)).toEqual(["mail"]);
      spy.provider.dispose();
    });
    it("asks which app is meant when none is running or selected", async () => {
      const spy = await setup(() => ({ matches: [], complete: true }), false);
      spy.receive({ type: "searchApp", text: "x" });
      await vi.waitFor(() => expect(spy.results()).toEqual([{ type: "searchResults", text: "x", matches: [], complete: false, reason: "Select the app to search in the tree first." }]));
      spy.provider.dispose();
    });
    it("shows only the newest search", async () => {
      let finish!: (value: unknown) => void;
      const spy = await setup(({ text }) => text === "slow" ? new Promise((resolve) => { finish = resolve; }) : { matches: [], complete: true });
      spy.receive({ type: "searchApp", text: "slow" });
      await vi.waitFor(() => expect(mocks.request.mock.calls.some(([method]) => method === "inspect.search")).toBe(true));
      spy.receive({ type: "searchApp", text: "fast" });
      await vi.waitFor(() => expect(spy.results()).toHaveLength(1));
      finish({ matches: [], complete: true });
      await new Promise((resolve) => setTimeout(resolve, 20));
      expect(spy.results()).toEqual([expect.objectContaining({ text: "fast" })]);
      spy.provider.dispose();
    });
    it.each([
      [-32601, "Couldn't search the app. Update WinTestKit in this project's Python environment and try again."],
      [-32000, "Couldn't search the app. Make sure it is open, then try again."],
    ])("says so when the server answers with error %i", async (code, reason) => {
      const spy = await setup(() => { throw new RpcError(code, "no"); });
      spy.receive({ type: "searchApp", text: "x" });
      await vi.waitFor(() => expect(spy.results()).toEqual([expect.objectContaining({ matches: [], reason })]));
      expect(spy.sent.some((message) => message.type === "error")).toBe(false);
      spy.provider.dispose();
    });
  });
  describe("Find in Spy", () => {
    const target = { file: "C:/demo/pages/main.py", qualname: "MainPage.save" };
    const root = { nodeId: "root", hasChildren: true, info: { name: "Main", controlType: "Window", processId: 42 } };
    const save = { nodeId: "save", hasChildren: false, info: { name: "Save", controlType: "Button", processId: 42 } };
    const setup = async (locate: () => unknown) => {
      mocks.request.mockImplementation(async (method: string) => {
        if (method === "inspect.refresh") return { nodes: [root], status: { running: true, pids: [42] } };
        if (method === "inspect.roots") return [root];
        if (method === "inspect.children") return [save];
        if (method === "element.locate") return locate();
        if (method === "inspect.properties") return { info: save.info, properties: {}, ancestors: [root] };
        if (method === "inspect.definitions") return { definitions: [], errors: [], pageCount: 0 };
        return undefined;
      });
      const fixture = await create();
      const projects = (fixture.provider as unknown as { projects: { all: unknown[]; projectFor: () => unknown } }).projects;
      projects.projectFor = () => projects.all[0];
      const find = () => Promise.resolve(mocks.commands.get("wintestkit.spy.revealDefinition")!(target));
      const selected = () => fixture.sent.filter((message) => message.type === "selected");
      const methods = () => mocks.request.mock.calls.map(([method]) => method as string);
      return { ...fixture, find, selected, methods };
    };
    it("opens the Spy, waits for its tree and selects the element the definition finds", async () => {
      const spy = await setup(() => ({ status: "found", durationMs: 1, node: save }));
      const finding = spy.find();
      await vi.waitFor(() => expect(mocks.command).toHaveBeenCalledWith("wintestkit.spy.focus"));
      await new Promise((resolve) => setTimeout(resolve, 20));
      // A webview that has just opened reloads its tree, which would drop an earlier selection.
      expect(spy.methods()).not.toContain("element.locate");
      spy.receive({ type: "ready" });
      await finding;
      expect(mocks.request).toHaveBeenCalledWith("element.locate", { ...target, tree: "objects" });
      expect(spy.methods().indexOf("inspect.refresh")).toBeLessThan(spy.methods().indexOf("element.locate"));
      expect(spy.selected()).toEqual([expect.objectContaining({ nodeId: "save", treeNodeId: "save", revealNote: undefined })]);
      await vi.waitFor(() => expect(spy.methods()).toContain("inspect.definitions"));
      // Nothing was clicked in the app, so a lost object is never looked for at a point.
      expect((spy.provider as unknown as { pickedPoint?: unknown }).pickedPoint).toBeUndefined();
      expect(mocks.information).not.toHaveBeenCalled();
      spy.provider.dispose();
    });
    it("waits for a Spy that opens only after it was asked for", async () => {
      const spy = await setup(() => ({ status: "found", durationMs: 1, node: save }));
      const finding = spy.find();
      await vi.waitFor(() => expect(mocks.command).toHaveBeenCalledWith("wintestkit.spy.focus"));
      await new Promise((resolve) => setTimeout(resolve, 20));
      // The first time in a window, VS Code makes the view after the focus command has returned.
      await spy.provider.resolveWebviewView(spy.view as unknown as vscode.WebviewView);
      spy.receive({ type: "ready" });
      await finding;
      expect(spy.selected()).toEqual([expect.objectContaining({ nodeId: "save" })]);
      expect(mocks.failure).not.toHaveBeenCalled();
      spy.provider.dispose();
    });
    it("keeps a loaded tree in place", async () => {
      const spy = await setup(() => ({ status: "found", durationMs: 1, node: save }));
      spy.receive({ type: "ready" });
      await spy.find();
      await spy.find();
      expect(spy.methods().filter((method) => method === "inspect.refresh")).toHaveLength(1);
      expect(spy.selected()).toHaveLength(2);
      expect(spy.sent.filter((message) => message.type === "roots")).toHaveLength(1);
      spy.provider.dispose();
    });
    it.each([
      ["not_found", "MainPage.save isn't on screen now."],
      ["ambiguous", "Found more than one match for MainPage.save."],
      ["not_responding", "The app isn't responding. Try again when it does."],
      ["error", "Couldn't find MainPage.save in the app. Check it again."],
    ])("says so when the element is %s now", async (status, message) => {
      const spy = await setup(() => ({ status, durationMs: 1 }));
      spy.receive({ type: "ready" });
      await spy.find();
      expect(mocks.warning).toHaveBeenCalledExactlyOnceWith(message);
      expect(spy.selected()).toHaveLength(0);
      spy.provider.dispose();
    });
    it("leaves an object selected meanwhile alone", async () => {
      let finish!: (value: unknown) => void;
      const spy = await setup(() => new Promise((resolve) => { finish = resolve; }));
      spy.receive({ type: "ready" });
      const finding = spy.find();
      await vi.waitFor(() => expect(spy.methods()).toContain("element.locate"));
      spy.receive({ type: "select", nodeId: "other" });
      finish({ status: "found", durationMs: 1, node: save });
      await finding;
      await vi.waitFor(() => expect(spy.selected()).toHaveLength(1));
      expect(spy.selected()[0]).toMatchObject({ nodeId: "other" });
      spy.provider.dispose();
    });
    it("offers to start a stopped app, then looks once more", async () => {
      let running = false;
      mocks.recover.mockImplementationOnce(async () => (running = true));
      const spy = await setup(() => {
        if (!running) throw new RpcError(-32002, "not running");
        return { status: "found", durationMs: 1, node: save };
      });
      spy.receive({ type: "ready" });
      await spy.find();
      expect(mocks.recover).toHaveBeenCalledTimes(1);
      expect(spy.selected()).toHaveLength(1);
      expect(mocks.failure).not.toHaveBeenCalled();
      spy.provider.dispose();
    });
    it("asks for an update when the project's package can't do it", async () => {
      const spy = await setup(() => { throw new RpcError(-32601, "method not found"); });
      spy.receive({ type: "ready" });
      await spy.find();
      expect(mocks.failure).toHaveBeenCalledExactlyOnceWith(expect.stringContaining("Update WinTestKit"), expect.any(RpcError), expect.anything());
      spy.provider.dispose();
    });
  });
  describe("picked object replacement", () => {
    const oldNode = { nodeId: "old", info: { name: "Save", controlType: "Button", processId: 42 } };
    const newNode = { ...oldNode, nodeId: "new" };
    const point = { x: 10, y: 20 };
    const stale = () => new RpcError(-32005, "unknown node id");
    const setup = async (failure: "properties" | "locator" | "retry" | "none") => {
      let armed = false;
      mocks.request.mockImplementation(async (method: string, params?: { nodeId?: string; full?: boolean }) => {
        if (method === "inspect.roots") return [armed ? newNode : oldNode];
        if (method === "spy.repick") return { node: newNode, point };
        if (method === "inspect.properties") {
          if (armed && params?.full && (failure === "properties" || failure === "retry") && (params.nodeId === "old" || failure === "retry")) throw stale();
          return { info: oldNode.info, properties: {}, ancestors: [] };
        }
        if (method === "suggest.locator") {
          if (armed && failure === "locator" && params?.nodeId === "old") throw stale();
          return { code: "Save()", helpers: [], unique: true };
        }
        if (method === "inspect.definitions") return { definitions: [], errors: [], pageCount: 0 };
        return undefined;
      });
      const fixture = await create();
      fixture.receive({ type: "pick" });
      await vi.waitFor(() => expect(latestSession()).toBeTypeOf("string"));
      mocks.notifications.get("spy.picked")?.({ sessionId: latestSession(), node: oldNode, point });
      await vi.waitFor(() => expect(fixture.sent).toContainEqual(expect.objectContaining({ type: "selected", nodeId: "old" })));
      armed = true;
      return fixture;
    };
    it("re-picks and retries a stale properties read", async () => {
      const fixture = await setup("properties");
      const internal = fixture.provider as unknown as { loadAllProperties: (client: typeof fixture.client, nodeId: string, selection: number) => Promise<void>; selection: number };
      await internal.loadAllProperties(fixture.client, "old", internal.selection);
      expect(mocks.request).toHaveBeenCalledWith("spy.repick", { ...point, tree: "objects" });
      expect(mocks.request).toHaveBeenCalledWith("inspect.properties", { nodeId: "new", full: true });
      expect(fixture.sent).toContainEqual(expect.objectContaining({ type: "selected", nodeId: "new" }));
      fixture.provider.dispose();
    });
    it("retries locator generation on the replacement", async () => {
      const fixture = await setup("locator");
      fixture.receive({ type: "generateLocator", nodeId: "old" });
      await vi.waitFor(() => expect(fixture.sent).toContainEqual(expect.objectContaining({ type: "suggestion", nodeId: "new" })));
      expect(mocks.request).toHaveBeenCalledWith("suggest.locator", { nodeId: "new" });
      fixture.provider.dispose();
    });
    it("shows a lasting note after a failed retry without another re-pick", async () => {
      const fixture = await setup("retry");
      const internal = fixture.provider as unknown as { loadAllProperties: (client: typeof fixture.client, nodeId: string, selection: number) => Promise<void>; selection: number };
      await internal.loadAllProperties(fixture.client, "old", internal.selection);
      expect(fixture.sent).toContainEqual({ type: "pickedObjectGone", nodeId: "new" });
      expect(mocks.request.mock.calls.filter(([method]) => method === "spy.repick")).toHaveLength(1);
      const properties = await openProperties();
      expect(properties.sent).toContainEqual({ type: "pickedObjectGone", nodeId: "new" });
      fixture.provider.dispose();
    });
    it("does not re-pick a selection made from the tree", async () => {
      mocks.request.mockImplementation(async (method: string) => {
        if (method === "inspect.properties") throw stale();
        return undefined;
      });
      const fixture = await create();
      fixture.receive({ type: "select", nodeId: "ordinary" });
      await vi.waitFor(() => expect(mocks.request).toHaveBeenCalledWith("inspect.properties", { nodeId: "ordinary" }));
      expect(mocks.request.mock.calls.filter(([method]) => method === "spy.repick")).toHaveLength(0);
      fixture.provider.dispose();
    });
    it("clears the point when a row is selected and does not re-pick it", async () => {
      const fixture = await setup("none");
      fixture.receive({ type: "select", nodeId: "other" });
      await vi.waitFor(() => expect(fixture.sent).toContainEqual(expect.objectContaining({ type: "selected", nodeId: "other" })));
      const internal = fixture.provider as unknown as { pickedPoint?: unknown; pickedCall: (client: typeof fixture.client, nodeId: string, call: () => Promise<never>) => Promise<unknown> };
      expect(internal.pickedPoint).toBeUndefined();
      await expect(internal.pickedCall(fixture.client, "other", async () => { throw stale(); })).rejects.toThrow("unknown node id");
      expect(mocks.request.mock.calls.filter(([method]) => method === "spy.repick")).toHaveLength(0);
      fixture.provider.dispose();
    });
  });
  describe("suggested locator", () => {
    const answer = (locator: () => Promise<unknown>) =>
      mocks.request.mockImplementation((method: string) => {
        if (method === "inspect.properties")
          return Promise.resolve({ info: { name: "Save", controlType: "Button" }, properties: {}, ancestors: [] });
        if (method === "suggest.locator") return locator();
        return Promise.resolve(undefined);
      });
    const select = async (nodeId = "control") => {
      const fixture = await create();
      fixture.receive({ type: "select", nodeId });
      await vi.waitFor(() => expect(fixture.sent.some((message) => message.type === "selected")).toBe(true));
      return fixture;
    };
    const locatorRequests = () => mocks.request.mock.calls.filter(([method]) => method === "suggest.locator");

    it("does not generate a locator just because an object was selected", async () => {
      answer(() => Promise.resolve({ helpers: [], code: "Element()" }));
      const fixture = await select();
      await vi.waitFor(() => expect(mocks.request).toHaveBeenCalledWith("inspect.definitions", { nodeId: "control" }));
      expect(locatorRequests()).toHaveLength(0);
      expect(fixture.sent.find((message) => message.type === "selected")).not.toHaveProperty("suggestion");
      expect(fixture.sent.some((message) => message.type === "suggestion" || message.type === "suggestionLoading")).toBe(false);
      fixture.provider.dispose();
    });

    it("loads definitions and the preview without waiting for a locator", async () => {
      answer(() => new Promise(() => {}));
      const fixture = await select();
      const properties = await openProperties();
      await vi.waitFor(() => expect(properties.sent.some((message) => message.type === "objectPreview")).toBe(true));
      expect(fixture.sent.some((message) => message.type === "definitions" && message.state !== "loading")).toBe(true);
      fixture.provider.dispose();
    });

    it("reports that it is generating, then delivers the locator, when asked", async () => {
      let finish: (value: unknown) => void = () => {};
      answer(() => new Promise((resolve) => { finish = resolve; }));
      const fixture = await select();
      fixture.receive({ type: "generateLocator", nodeId: "control" });
      await vi.waitFor(() => expect(fixture.sent).toContainEqual({ type: "suggestionLoading", nodeId: "control" }));
      expect(fixture.sent.some((message) => message.type === "suggestion")).toBe(false);
      finish({ helpers: [], code: "Element()" });
      await vi.waitFor(() => expect(fixture.sent.some((message) => message.type === "suggestion" && message.nodeId === "control")).toBe(true));
      expect(locatorRequests()).toHaveLength(1);
      fixture.provider.dispose();
    });

    it("delivers current Standard property data to the sidebar and replays it on reopen", async () => {
      const suggestion = { helpers: [], code: "Button('AutomationId', 'save')", unique: true };
      const definition = { id: "save", kind: "element", qualname: "MainPage.save" };
      mocks.request.mockImplementation(async (method: string) => {
        if (method === "inspect.properties") return { info: { name: "Save", controlType: "Button" }, properties: {}, ancestors: [] };
        if (method === "inspect.definitions") return { definitions: [definition], errors: [], pageCount: 1 };
        if (method === "suggest.locator") return suggestion;
      });
      const fixture = await select();
      const props = await openProperties();
      props.receive({ type: "generateLocator", nodeId: "control" });
      const locator = { type: "suggestion", nodeId: "control", suggestion };
      const mapped = expect.objectContaining({ type: "definitions", nodeId: "control", state: "ready", definitions: [definition] });
      await vi.waitFor(() => expect(props.sent).toContainEqual(locator));
      expect(props.sent).toContainEqual(mapped);
      const reopened = await openProperties();
      expect(reopened.sent).toContainEqual(locator);
      expect(reopened.sent).toContainEqual(mapped);
      reopened.receive({ type: "generateLocator", nodeId: "control" });
      expect(locatorRequests()).toHaveLength(1);

      fixture.receive({ type: "select", nodeId: "other" });
      await vi.waitFor(() => expect(reopened.sent).toContainEqual(expect.objectContaining({ type: "selected", nodeId: "other" })));
      const next = await openProperties();
      expect(next.sent).not.toContainEqual(locator);
      expect(next.sent).not.toContainEqual(mapped);
      fixture.provider.dispose();
    });

    it("adds the shown locator from Properties and ignores a stale Add", async () => {
      const suggestion = { helpers: [], code: "Button('AutomationId', 'save')", unique: true };
      mocks.request.mockImplementation(async (method: string) => {
        if (method === "inspect.properties") return { info: { name: "Save", controlType: "Button" }, properties: {}, ancestors: [] };
        if (method === "inspect.definitions") return { definitions: [], errors: [], pageCount: 1 };
        if (method === "suggest.locator") return suggestion;
      });
      const fixture = await select();
      const props = await openProperties();
      props.receive({ type: "generateLocator", nodeId: "control" });
      await vi.waitFor(() => expect(props.sent).toContainEqual({ type: "suggestion", nodeId: "control", suggestion }));
      const adds = () => mocks.command.mock.calls.filter(([name]) => name === "wintestkit.spy.addToPage");
      props.receive({ type: "addToPage", nodeId: "control", code: "Element()" });
      props.receive({ type: "addToPage", nodeId: "other", code: suggestion.code });
      await new Promise((resolve) => setTimeout(resolve, 10));
      expect(adds()).toHaveLength(0);
      props.receive({ type: "addToPage", nodeId: "control", code: suggestion.code });
      await vi.waitFor(() => expect(adds()).toEqual([["wintestkit.spy.addToPage", suggestion, expect.any(Promise)]]));
      fixture.receive({ type: "select", nodeId: "other" });
      await vi.waitFor(() => expect(fixture.sent).toContainEqual(expect.objectContaining({ type: "selected", nodeId: "other" })));
      props.receive({ type: "addToPage", nodeId: "control", code: suggestion.code });
      await new Promise((resolve) => setTimeout(resolve, 10));
      expect(adds()).toHaveLength(1);
      fixture.provider.dispose();
    });

    it("runs one Add at a time, whichever view asks, and tells both views when it ends", async () => {
      const suggestion = { helpers: [], code: "Button('AutomationId', 'save')", unique: true };
      mocks.request.mockImplementation(async (method: string) => {
        if (method === "inspect.properties") return { info: { name: "Save", controlType: "Button" }, properties: {}, ancestors: [] };
        if (method === "inspect.definitions") return { definitions: [], errors: [], pageCount: 1 };
        if (method === "suggest.locator") return suggestion;
      });
      let finish: () => void = () => {};
      mocks.command.mockImplementation((name: string) => name === "wintestkit.spy.addToPage" ? new Promise<void>((resolve) => { finish = resolve; }) : Promise.resolve());
      const fixture = await select();
      const props = await openProperties();
      props.receive({ type: "generateLocator", nodeId: "control" });
      await vi.waitFor(() => expect(props.sent).toContainEqual({ type: "suggestion", nodeId: "control", suggestion }));
      const adds = () => mocks.command.mock.calls.filter(([name]) => name === "wintestkit.spy.addToPage");
      const busy = (sent: Array<{ type: string }>) => sent.filter((message) => message.type === "addingToPage");
      fixture.receive({ type: "addToPage", nodeId: "control", code: suggestion.code });
      await vi.waitFor(() => expect(adds()).toHaveLength(1));
      // A second click, in the same view or the other, while the first add is still asking for a page.
      fixture.receive({ type: "addToPage", nodeId: "control", code: suggestion.code });
      props.receive({ type: "addToPage", nodeId: "control", code: suggestion.code });
      await new Promise((resolve) => setTimeout(resolve, 10));
      expect(adds()).toHaveLength(1);
      expect(busy(fixture.sent)).toEqual([{ type: "addingToPage", busy: true }]);
      expect(busy(props.sent)).toEqual([{ type: "addingToPage", busy: true }]);
      finish();
      await vi.waitFor(() => expect(busy(props.sent).at(-1)).toEqual({ type: "addingToPage", busy: false }));
      expect(busy(fixture.sent).at(-1)).toEqual({ type: "addingToPage", busy: false });
      // Once it ended, Add works again; a refused stale request still frees the button.
      props.receive({ type: "addToPage", nodeId: "control", code: "Element()" });
      await vi.waitFor(() => expect(busy(props.sent)).toHaveLength(3));
      expect(busy(props.sent).at(-1)).toEqual({ type: "addingToPage", busy: false });
      fixture.receive({ type: "addToPage", nodeId: "control", code: suggestion.code });
      await vi.waitFor(() => expect(adds()).toHaveLength(2));
      finish();
      fixture.provider.dispose();
    });

    it("opens the project's settings at inspector.enabled, from the line or from the failure", async () => {
      mocks.request.mockResolvedValue({});
      const fixture = await create();
      const props = await openProperties();
      props.receive({ type: "openInspectorSettings" });
      const opened = () => mocks.command.mock.calls.filter(([name, root, local, key]) => name === "wintestkit.openSettings" && (root as { fsPath?: string })?.fsPath === "C:/demo" && local === false && key === "inspector.enabled");
      await vi.waitFor(() => expect(opened()).toHaveLength(1));
      // The failure's own Open settings, when attaching was refused because inspection is off, goes to the same place.
      const host = fixture.provider as unknown as { registerFailure(failure: unknown, local: () => Promise<void>, scope: string): string };
      const failureId = host.registerFailure({ code: "inspectorDisabled", title: "WPF inspection is turned off for this project.", nextStep: "", hint: "", message: "", actions: ["openSettings"] }, async () => {}, "test");
      fixture.receive({ type: "errorAction", action: "openSettings", failureId });
      await vi.waitFor(() => expect(opened()).toHaveLength(2));
      fixture.provider.dispose();
    });

    it("reports a window as having no locator instead of leaving it loading", async () => {
      answer(() => Promise.reject(new RpcError(-32006, "Select a window descendant")));
      const fixture = await select("window");
      fixture.receive({ type: "generateLocator", nodeId: "window" });
      await vi.waitFor(() => expect(fixture.sent.some((message) => message.type === "suggestionUnavailable")).toBe(true));
      expect(fixture.sent.find((message) => message.type === "suggestionUnavailable")).toEqual({
        type: "suggestionUnavailable", nodeId: "window", reason: "Select a window descendant",
      });
      expect(fixture.sent.some((message) => message.type === "error")).toBe(false);
      fixture.provider.dispose();
    });

    it("reports other failures so the button can be tried again", async () => {
      answer(() => Promise.reject(new Error("pipe closed")));
      const fixture = await select();
      fixture.receive({ type: "generateLocator", nodeId: "control" });
      await vi.waitFor(() => expect(fixture.sent).toContainEqual({ type: "suggestionUnavailable", nodeId: "control", reason: "pipe closed" }));
      fixture.provider.dispose();
    });

    it("ignores a request for an object that is not the selected one", async () => {
      answer(() => Promise.resolve({ helpers: [], code: "Element()" }));
      const fixture = await select("control");
      fixture.receive({ type: "generateLocator", nodeId: "other" });
      await new Promise((resolve) => setTimeout(resolve, 30));
      expect(locatorRequests()).toHaveLength(0);
      fixture.provider.dispose();
    });

    it("drops a locator that finishes after another object was selected", async () => {
      let finish: (value: unknown) => void = () => {};
      answer(() => new Promise((resolve) => { finish = resolve; }));
      const fixture = await select("control");
      fixture.receive({ type: "generateLocator", nodeId: "control" });
      await vi.waitFor(() => expect(locatorRequests()).toHaveLength(1));
      fixture.receive({ type: "select", nodeId: "newer" });
      await vi.waitFor(() => expect(fixture.sent.some((message) => message.type === "selected" && message.nodeId === "newer")).toBe(true));
      finish({ helpers: [], code: "Element()" });
      await new Promise((resolve) => setTimeout(resolve, 30));
      expect(fixture.sent.some((message) => message.type === "suggestion")).toBe(false);
      fixture.provider.dispose();
    });

    it("does not generate a locator for a picked object until asked", async () => {
      answer(() => Promise.resolve({ helpers: [], code: "Element()" }));
      mocks.request.mockImplementation((method: string) => {
        if (method === "inspect.properties") return Promise.resolve({ info: { controlType: "Button", name: "Save" }, properties: {}, ancestors: [] });
        if (method === "inspect.roots") return Promise.resolve([]);
        if (method === "suggest.locator") return Promise.resolve({ helpers: [], code: "Element()" });
        return Promise.resolve(undefined);
      });
      const fixture = await create();
      fixture.receive({ type: "pick" });
      await vi.waitFor(() => expect(latestSession()).toBeTypeOf("string"));
      expect(mocks.request).toHaveBeenCalledWith("spy.start", {
        sessionId: latestSession(),
        tree: "objects",
        foregroundForProcessId: process.pid,
      });
      mocks.notifications.get("spy.picked")?.({ sessionId: latestSession(), node: { nodeId: "picked", info: { controlType: "Button", name: "Save" } } });
      await vi.waitFor(() => expect(fixture.sent.some((message) => message.type === "selected" && message.nodeId === "picked")).toBe(true));
      await new Promise((resolve) => setTimeout(resolve, 30));
      expect(locatorRequests()).toHaveLength(0);
      fixture.receive({ type: "generateLocator", nodeId: "picked" });
      await vi.waitFor(() => expect(fixture.sent.some((message) => message.type === "suggestion" && message.nodeId === "picked")).toBe(true));
      fixture.provider.dispose();
    });
  });
  const definition = {
    id: "pages/main.py::MainPage.save",
    qualname: "MainPage.save",
    kind: "element",
    locator: 'Button[Name="Save"]',
    file: "C:/demo/pages/main.py",
    line: 12,
    range: {
      start: { line: 11, character: 4 },
      end: { line: 11, character: 40 },
    },
    pages: ["MainPage.save"],
    pageCount: 1,
  };
  const selectWith = (handlers: Record<string, unknown>) =>
    mocks.request.mockImplementation((method: string) => {
      if (method in handlers) {
        const value = handlers[method];
        return typeof value === "function"
          ? (value as () => unknown)()
          : Promise.resolve(value);
      }
      if (method === "inspect.properties")
        return Promise.resolve({ info: { name: "Save" }, properties: {} });
      if (method === "suggest.locator")
        return Promise.resolve({ helpers: [], code: "Element()" });
      return Promise.resolve(undefined);
    });
  const sawDefinitions = (
    fixture: { sent: { type: string; [key: string]: unknown }[] },
    state: string,
  ) =>
    fixture.sent.some(
      (message) => message.type === "definitions" && message.state === state,
    );
  describe("bring window to front option", () => {
    const highlightCalls = () =>
      mocks.request.mock.calls.filter(
        ([method]) => method === "inspect.highlight",
      );
    const selectNode = async (
      fixture: Awaited<ReturnType<typeof create>>,
      nodeId = "control",
    ) => {
      mocks.request.mockImplementation((method: string) =>
        Promise.resolve(
          method === "inspect.properties"
            ? { info: { name: "Save" }, properties: {} }
            : method === "suggest.locator"
              ? { helpers: [], code: "Element()" }
              : undefined,
        ),
      );
      fixture.receive({ type: "select", nodeId });
      await vi.waitFor(() =>
        expect(
          fixture.sent.some((message) => message.type === "selected"),
        ).toBe(true),
      );
    };
    it.each([false, true])(
      "never highlights on selection when bringToFront is %s",
      async (bringToFront) => {
        mocks.bringToFront = bringToFront;
        const fixture = await create();
        await selectNode(fixture);
        expect(highlightCalls()).toHaveLength(0);
        fixture.provider.dispose();
      },
    );
    it.each([false, true])(
      "only highlights through the button with bringToFront %s",
      async (bringToFront) => {
        mocks.bringToFront = bringToFront;
        const fixture = await create();
        await selectNode(fixture);
        fixture.receive({ type: "highlight", nodeId: "control" });
        await vi.waitFor(() => expect(highlightCalls()).toHaveLength(1));
        expect(highlightCalls().map(([, params]) => params)).toEqual([
          { nodeId: "control", bringToFront },
        ]);
        fixture.provider.dispose();
      },
    );
    it("starts and stops tracing, preserves the last path, and leaves cancellation unchanged", async () => {
      const fixture = await create();
      mocks.save.mockResolvedValueOnce(undefined);
      await mocks.commands.get("wintestkit.spy.startTrace")?.();
      expect(mocks.updateConfig).not.toHaveBeenCalled();
      const file = path.join(process.cwd(), "missing-trace-folder", "trace.jsonl");
      mocks.save.mockResolvedValueOnce({ fsPath: file });
      await mocks.commands.get("wintestkit.spy.startTrace")?.();
      expect(mocks.updateConfig).toHaveBeenCalledWith("spy.lastTraceFile", file);
      expect(mocks.updateConfig).toHaveBeenCalledWith("spy.traceFile", file);
      expect(mocks.command).toHaveBeenCalledWith("setContext", "wintestkit.spyTracing", true);
      await mocks.commands.get("wintestkit.spy.stopTrace")?.();
      expect(mocks.command).toHaveBeenCalledWith("setContext", "wintestkit.spyTracing", false);
      expect(mocks.extraPreferences.get("spy.lastTraceFile")).toBe(file);
      fixture.provider.dispose();
    });
    it("reopens view options after a preference toggle", async () => {
      const fixture = await create();
      mocks.quickPick.mockImplementationOnce(async (items: { label: string }[]) => items.find((item) => item.label.includes("Show refresh counts"))).mockResolvedValueOnce(undefined);
      await mocks.commands.get("wintestkit.spy.viewOptions")?.();
      expect(mocks.updateConfig).toHaveBeenCalledWith("spy.showRefreshCounts", true);
      expect(mocks.quickPick).toHaveBeenCalledTimes(2);
      expect(fixture.sent.filter((message) => message.type === "state").at(-1)).toMatchObject({ showRefreshCounts: true });
      fixture.provider.dispose();
    });
    it.each([
      [undefined, false],
      ["Read values", false],
      ["Always read values", true],
    ])("enables getter consent only after explicit confirmation (%s)", async (answer, enabled) => {
      const fixture = await create();
      mocks.quickPick.mockImplementationOnce(async (items: { label: string }[]) => items.find((item) => item.label.includes("Read property values without asking"))).mockResolvedValueOnce(undefined);
      mocks.warning.mockResolvedValueOnce(answer);
      await mocks.commands.get("wintestkit.spy.viewOptions")?.();
      expect(mocks.warning).toHaveBeenCalledWith(
        "Let Spy always read property values?",
        { modal: true, detail: "Reading a value runs a little of the app's own code. In rare cases that can change something or freeze the app. You can turn this off in Spy View Options." },
        "Always read values",
      );
      expect(mocks.updateConfig.mock.calls.some(([key, value]) => key === "spy.readGettersWithoutAsking" && value === true)).toBe(enabled);
      fixture.provider.dispose();
    });
    it("shows the object tree unless template parts are shown, and reloads when that changes", async () => {
      mocks.request.mockImplementation(async (method: string) =>
        method === "inspect.refresh" ? { nodes: [], status: { running: false } } : method === "inspect.children" ? { nodes: [] } : [],
      );
      const fixture = await create();
      await fixture.provider.refresh();
      fixture.receive({ type: "expand", nodeId: "wpf" });
      await vi.waitFor(() => expect(mocks.request).toHaveBeenCalledWith("inspect.children", { nodeId: "wpf", tree: "objects" }));
      expect(fixture.sent.filter((message) => message.type === "state").at(-1)).toMatchObject({ showTemplateParts: false });
      // The panel's toggle is saved to the user settings; the change of setting loads the full visual tree.
      const refreshes = () => mocks.request.mock.calls.filter(([method]) => method === "inspect.refresh").length;
      const before = refreshes();
      fixture.receive({ type: "showTemplateParts", enabled: true });
      await vi.waitFor(() => expect(mocks.updateConfig).toHaveBeenCalledWith("spy.showTemplateParts", true));
      mocks.templateParts = true;
      for (const listener of mocks.configListeners)
        listener({ affectsConfiguration: (key) => key === "spy.showTemplateParts" });
      await vi.waitFor(() => expect(refreshes()).toBeGreaterThan(before));
      expect(fixture.sent.filter((message) => message.type === "state").at(-1)).toMatchObject({ showTemplateParts: true });
      fixture.receive({ type: "expand", nodeId: "wpf" });
      await vi.waitFor(() => expect(mocks.request).toHaveBeenCalledWith("inspect.children", { nodeId: "wpf", tree: "visual" }));
      fixture.provider.dispose();
    });
  });
  describe("parent boxes", () => {
    const boxCalls = () =>
      mocks.request.mock.calls
        .filter(([method]) => method === "inspect.showParents" || method === "inspect.hideParents")
        .map(([method, params]) => method === "inspect.hideParents" ? "hide" : (params as { nodeId: string }).nodeId);
    const createBoxes = (parentBoxes = true, setup?: SetupMonitor) =>
      create(undefined, setup, undefined, false, true, false, parentBoxes);
    const select = async (fixture: Awaited<ReturnType<typeof create>>, nodeId: string) => {
      fixture.receive({ type: "select", nodeId });
      await vi.waitFor(() => expect(fixture.sent).toContainEqual(expect.objectContaining({ type: "selected", nodeId })));
    };
    const toggle = async (fixture: Awaited<ReturnType<typeof create>>, enabled: boolean) => {
      fixture.receive({ type: "showParentBoxes", enabled });
      await vi.waitFor(() => expect(fixture.sent.filter((message) => message.type === "state").at(-1)).toMatchObject({ showParentBoxes: enabled }));
    };
    const box = { color: "#C62828", label: "Button", nodeIds: ["save"] };
    const marked = (fixture: Awaited<ReturnType<typeof create>>) =>
      fixture.sent.filter((message) => message.type === "parentBoxes").map((message) => message.boxes);
    beforeEach(() => selectWith({ "inspect.showParents": { boxes: [box] } }));

    it("shows them for the selected object as soon as it is turned on and hides them when turned off", async () => {
      const fixture = await createBoxes();
      await select(fixture, "save");
      expect(boxCalls()).toEqual([]);
      await toggle(fixture, true);
      expect(mocks.updateConfig).toHaveBeenCalledWith("spy.showParentBoxes", true);
      expect(boxCalls()).toEqual(["save"]);
      await toggle(fixture, false);
      expect(boxCalls()).toEqual(["save", "hide"]);
      fixture.provider.dispose();
    });
    it("moves them to the next selected object and removes them with the selection", async () => {
      mocks.extraPreferences.set("spy.showParentBoxes", true);
      const fixture = await createBoxes();
      await select(fixture, "save");
      await select(fixture, "cancel");
      expect(boxCalls()).toEqual(["save", "hide", "cancel"]);
      fixture.receive({ type: "selectionRemoved" });
      await vi.waitFor(() => expect(boxCalls()).toEqual(["save", "hide", "cancel", "hide"]));
      // A process row is not an object on screen.
      await select(fixture, "process:42");
      expect(boxCalls()).toHaveLength(4);
      fixture.provider.dispose();
      expect(boxCalls()).toHaveLength(4);
    });
    it("hides them while the Spy is hidden, while picking, and when the Spy closes", async () => {
      mocks.extraPreferences.set("spy.showParentBoxes", true);
      const fixture = await createBoxes();
      await select(fixture, "save");
      fixture.view.visible = false;
      fixture.visibility();
      expect(boxCalls()).toEqual(["save", "hide"]);
      fixture.view.visible = true;
      fixture.visibility();
      expect(boxCalls()).toEqual(["save", "hide", "save"]);
      fixture.receive({ type: "pick" });
      await vi.waitFor(() => expect(boxCalls()).toEqual(["save", "hide", "save", "hide"]));
      fixture.receive({ type: "stopPick" });
      await vi.waitFor(() => expect(boxCalls()).toEqual(["save", "hide", "save", "hide", "save"]));
      fixture.provider.dispose();
      expect(boxCalls().at(-1)).toBe("hide");
    });
    it("keeps them out of the way of a test run", async () => {
      mocks.extraPreferences.set("spy.showParentBoxes", true);
      const fixture = await createBoxes();
      await select(fixture, "save");
      const host = fixture.provider as unknown as { project: never; managedPanel: { pauseForTests(): Promise<undefined> } };
      vi.spyOn(host.managedPanel, "pauseForTests").mockResolvedValue(undefined);
      vi.spyOn(fixture.provider, "refresh").mockResolvedValue();
      const resume = await fixture.provider.pauseForTests(host.project);
      expect(boxCalls()).toEqual(["save", "hide"]);
      // Nothing that happens during the run brings them back.
      fixture.visibility();
      expect(boxCalls()).toEqual(["save", "hide"]);
      await resume();
      expect(boxCalls()).toEqual(["save", "hide", "save"]);
      fixture.provider.dispose();
    });
    it("tries again after a busy application answers, and only logs a failure", async () => {
      mocks.extraPreferences.set("spy.showParentBoxes", true);
      let busy = true;
      selectWith({ "inspect.showParents": () => busy ? Promise.reject(new RpcError(-32000, "busy", { code: "busy" })) : Promise.resolve({ boxes: [box] }) });
      const fixture = await createBoxes();
      await select(fixture, "save");
      const host = fixture.provider as unknown as { boxesFailed: boolean; retryGeneration: number; retryDetails(generation: number): Promise<void> };
      await vi.waitFor(() => expect(host.boxesFailed).toBe(true));
      expect(fixture.sent.some((message) => message.type === "error")).toBe(false);
      expect(marked(fixture).at(-1)).toEqual([]);
      busy = false;
      await host.retryDetails(host.retryGeneration);
      expect(boxCalls()).toEqual(["save", "save"]);
      await host.retryDetails(host.retryGeneration);
      expect(boxCalls()).toEqual(["save", "save"]);
      fixture.provider.dispose();
    });
    it("tells the tree which colour each outlined object has, until the boxes go away", async () => {
      mocks.extraPreferences.set("spy.showParentBoxes", true);
      const fixture = await createBoxes();
      await select(fixture, "save");
      await vi.waitFor(() => expect(marked(fixture)).toEqual([[box]]));
      // The window was resized: the server read the boxes again and combined them differently.
      const other = { ...box, nodeIds: ["window", "save"] };
      mocks.notifications.get("inspect.parentBoxes")?.({ nodeId: "save", boxes: [other] });
      expect(marked(fixture)).toEqual([[box], [other]]);
      mocks.notifications.get("inspect.parentBoxes")?.({ nodeId: "selected before", boxes: [] });
      expect(marked(fixture)).toHaveLength(2);
      await toggle(fixture, false);
      expect(marked(fixture)).toEqual([[box], [other], []]);
      mocks.notifications.get("inspect.parentBoxes")?.({ nodeId: "save", boxes: [other] });
      expect(marked(fixture)).toHaveLength(3);
      fixture.provider.dispose();
    });
    it("passes the hovered row on while there are boxes on screen", async () => {
      mocks.extraPreferences.set("spy.showParentBoxes", true);
      const fixture = await createBoxes();
      const hovers = () => mocks.request.mock.calls.filter(([method]) => method === "inspect.emphasizeParent").map(([, params]) => params);
      fixture.receive({ type: "hoverParentBox", nodeId: "save" });
      await select(fixture, "save");
      expect(hovers()).toEqual([]);
      fixture.receive({ type: "hoverParentBox", nodeId: "save" });
      fixture.receive({ type: "hoverParentBox" });
      await vi.waitFor(() => expect(hovers()).toEqual([{ nodeId: "save" }, {}]));
      await toggle(fixture, false);
      fixture.receive({ type: "hoverParentBox", nodeId: "save" });
      await Promise.resolve();
      expect(hovers()).toHaveLength(2);
      fixture.provider.dispose();
    });
    it("ignores the answer to a request that a newer one replaced", async () => {
      mocks.extraPreferences.set("spy.showParentBoxes", true);
      const answers: Array<(value: unknown) => void> = [];
      selectWith({ "inspect.showParents": () => new Promise((resolve) => { answers.push(resolve); }) });
      const fixture = await createBoxes();
      await select(fixture, "save");
      const host = fixture.provider as unknown as { syncParentBoxes(again: boolean): void };
      host.syncParentBoxes(true);
      expect(answers).toHaveLength(2);
      answers[1]({ boxes: [box] });
      answers[0]({ boxes: [] }); // the server's answer to an overtaken request
      await vi.waitFor(() => expect(marked(fixture)).toEqual([[box]]));
      await Promise.resolve();
      expect(marked(fixture)).toEqual([[box]]);
      fixture.provider.dispose();
    });
    it("asks for a newer package instead of calling a server that cannot show them", async () => {
      const fixture = await createBoxes(false);
      await select(fixture, "save");
      await toggle(fixture, true);
      expect(mocks.warning).toHaveBeenCalledWith("Show parent boxes needs a newer wintestkit package in the project's Python environment.");
      await select(fixture, "cancel");
      expect(boxCalls()).toEqual([]);
      fixture.provider.dispose();
    });
    it("offers the toggle in the view options", async () => {
      const fixture = await createBoxes();
      mocks.quickPick.mockResolvedValueOnce(undefined);
      await mocks.commands.get("wintestkit.spy.viewOptions")?.();
      const labels = (mocks.quickPick.mock.calls[0][0] as { label: string }[]).map((item) => item.label.replace(/^\$\(.*?\) /, ""));
      expect(labels.slice(0, 8)).toEqual([
        "Bring window to front when highlighting", "Show template parts", "Show parent boxes", "Show page boxes", "Mark objects defined in pages",
        "Show refresh counts", "", "Read property values without asking",
      ]);
      fixture.provider.dispose();
    });
  });
  describe("page boxes", () => {
    const running = (pids = [42]) => ({ nodes: [], status: { running: pids.length > 0, pids } });
    const calls = () =>
      mocks.request.mock.calls
        .filter(([method]) => method === "inspect.showPageBoxes" || method === "inspect.hidePageBoxes")
        .map(([method]) => method === "inspect.showPageBoxes" ? "show" : "hide");
    const createBoxes = (pageBoxes = true) => create(undefined, undefined, undefined, false, true, false, false, pageBoxes);
    type Fixture = Awaited<ReturnType<typeof create>>;
    const reported = (fixture: Fixture) => fixture.sent.filter((message) => message.type === "pageBoxes").map((message) => message.pageBoxes);
    const report = (value: unknown) => mocks.notifications.get("inspect.pageBoxes")?.(value);
    const login = { pages: [{ page: "LoginPage", elements: 14, onScreen: 12 }] };
    beforeEach(() => selectWith({ "inspect.refresh": running() }));

    it("asks for them once the app is known, and passes on which pages are open", async () => {
      const fixture = await createBoxes();
      await fixture.provider.refresh();
      expect(calls()).toEqual([]);
      fixture.receive({ type: "showPageBoxes", enabled: true });
      await vi.waitFor(() => expect(calls()).toEqual(["show"]));
      expect(mocks.updateConfig).toHaveBeenCalledWith("spy.showPageBoxes", true);
      report(login);
      report({ ...login });
      expect(reported(fixture)).toEqual([login]);
      // Selecting something else has nothing to do with them.
      fixture.receive({ type: "select", nodeId: "save" });
      await vi.waitFor(() => expect(fixture.sent).toContainEqual(expect.objectContaining({ type: "selected", nodeId: "save" })));
      expect(calls()).toEqual(["show"]);
      fixture.receive({ type: "showPageBoxes", enabled: false });
      await vi.waitFor(() => expect(calls()).toEqual(["show", "hide"]));
      expect(reported(fixture)).toEqual([login, undefined]);
      report(login); // sent before the server heard of it
      expect(reported(fixture)).toHaveLength(2);
      fixture.provider.dispose();
    });
    it("recolors the boxes that are on screen without looking for the page again", async () => {
      const fixture = await createBoxes();
      await fixture.provider.refresh();
      fixture.receive({ type: "pageBoxesColor", color: "#00aaff" });
      await vi.waitFor(() => expect(fixture.sent.filter((message) => message.type === "state").at(-1)).toMatchObject({ pageBoxesColor: "#00aaff" }));
      expect(mocks.request).not.toHaveBeenCalledWith("inspect.colorPageBoxes", expect.anything());
      fixture.receive({ type: "showPageBoxes", enabled: true });
      await vi.waitFor(() => expect(mocks.request).toHaveBeenCalledWith("inspect.showPageBoxes", expect.objectContaining({ color: "#00aaff" })));
      fixture.receive({ type: "pageBoxesColor", color: "#ffcc00" });
      await vi.waitFor(() => expect(mocks.request).toHaveBeenCalledWith("inspect.colorPageBoxes", { color: "#ffcc00" }));
      expect(calls()).toEqual(["show"]);
      fixture.provider.dispose();
    });
    describe("clicked with Ctrl", () => {
      const root = { nodeId: "root", hasChildren: true, info: { name: "Main", controlType: "Window", processId: 42 } };
      const save = { nodeId: "save", hasChildren: false, info: { name: "Save", controlType: "Button", processId: 42 } };
      const open = (value: unknown) => mocks.notifications.get("inspect.pageBoxOpened")?.(value);
      const selected = (fixture: Fixture) => fixture.sent.filter((message) => message.type === "selected").map((message) => message.nodeId);
      const boxed = async () => {
        const fixture = await createBoxes();
        fixture.receive({ type: "ready" });
        await vi.waitFor(() => expect(fixture.sent.map((message) => message.type)).toContain("roots"));
        await vi.waitFor(() => expect(calls().at(-1)).toBe("show"));
        await new Promise((resolve) => setTimeout(resolve, 20));
        mocks.command.mockClear(); // the Spy shows itself once when it opens
        return fixture;
      };
      beforeEach(() => {
        mocks.extraPreferences.set("spy.showPageBoxes", true);
        selectWith({
          "inspect.refresh": { nodes: [root], status: { running: true, pids: [42] } },
          "inspect.roots": [root],
          "inspect.children": [save],
          "inspect.properties": { info: save.info, properties: {}, ancestors: [root] },
          "inspect.definitions": { definitions: [], errors: [], pageCount: 0, pending: 0 },
        });
      });
      it("selects the element in the tree and opens no file", async () => {
        const fixture = await boxed();
        // The server brings this window to the front, so it has to know which one it is.
        expect(mocks.request).toHaveBeenCalledWith("inspect.showPageBoxes", { foregroundForProcessId: process.pid, tree: "objects", color: "#ff0000" });
        const before = calls();
        open({ name: "LoginPage.save", node: save });
        await vi.waitFor(() => expect(selected(fixture)).toEqual(["save"]));
        expect(mocks.command).toHaveBeenCalledWith("wintestkit.spy.focus");
        await vi.waitFor(() => expect(mocks.request.mock.calls.map(([method]) => method as string)).toContain("inspect.definitions"));
        expect(mocks.showDocument).not.toHaveBeenCalled();
        expect(mocks.information).not.toHaveBeenCalled();
        // The boxes stay, and nothing asks for them again.
        expect(calls()).toEqual(before);
        fixture.provider.dispose();
      });
      it("tells the server which tree a click is for", async () => {
        const fixture = await boxed();
        const before = calls().length;
        fixture.receive({ type: "showTemplateParts", enabled: true });
        await vi.waitFor(() => expect(mocks.request).toHaveBeenLastCalledWith("inspect.showPageBoxes", { foregroundForProcessId: process.pid, tree: "visual", color: "#ff0000" }));
        expect(calls().slice(before)).not.toContain("hide");
        fixture.provider.dispose();
      });
      it("waits for the tree when only the properties were open", async () => {
        const fixture = await createBoxes();
        await fixture.provider.refresh();
        mocks.command.mockClear();
        open({ name: "LoginPage.save", node: save });
        await vi.waitFor(() => expect(mocks.command).toHaveBeenCalledWith("wintestkit.spy.focus"));
        await new Promise((resolve) => setTimeout(resolve, 20));
        expect(selected(fixture)).toEqual([]);
        fixture.receive({ type: "ready" });
        await vi.waitFor(() => expect(selected(fixture)).toEqual(["save"]));
        fixture.provider.dispose();
      });
      it("selects the last one of several clicked in a row", async () => {
        const fixture = await boxed();
        open({ name: "LoginPage.window", node: root });
        open({ name: "LoginPage.save", node: save });
        await vi.waitFor(() => expect(selected(fixture).at(-1)).toBe("save"));
        await new Promise((resolve) => setTimeout(resolve, 20));
        expect(selected(fixture)).toEqual(["save"]);
        fixture.provider.dispose();
      });
      it("says so when the element has gone, and ignores a click from before the boxes were hidden", async () => {
        const fixture = await boxed();
        open({ name: "LoginPage.save" });
        await vi.waitFor(() => expect(mocks.warning).toHaveBeenCalledExactlyOnceWith("LoginPage.save isn't on screen any more."));
        expect(mocks.command).not.toHaveBeenCalledWith("wintestkit.spy.focus");
        fixture.receive({ type: "showPageBoxes", enabled: false });
        await vi.waitFor(() => expect(calls().at(-1)).toBe("hide"));
        open({ name: "LoginPage.save", node: save });
        await new Promise((resolve) => setTimeout(resolve, 20));
        expect(selected(fixture)).toEqual([]);
        fixture.provider.dispose();
      });
    });
    it("asks again after a refresh and after a Python file was saved", async () => {
      mocks.extraPreferences.set("spy.showPageBoxes", true);
      const fixture = await createBoxes();
      await fixture.provider.refresh();
      const before = calls().length;
      await fixture.provider.refresh();
      expect(calls().length).toBe(before + 1);
      for (const listener of mocks.saveListeners) listener({ languageId: "markdown" });
      expect(calls().length).toBe(before + 1);
      for (const listener of mocks.saveListeners) listener({ languageId: "python" });
      expect(calls()).toHaveLength(before + 2);
      expect(new Set(calls())).toEqual(new Set(["show"]));
      fixture.provider.dispose();
    });
    it("hides them while the Spy is hidden, while picking and while tests run", async () => {
      mocks.extraPreferences.set("spy.showPageBoxes", true);
      const fixture = await createBoxes();
      await fixture.provider.refresh();
      expect(calls().at(-1)).toBe("show");
      fixture.view.visible = false;
      fixture.visibility();
      expect(calls().at(-1)).toBe("hide");
      fixture.view.visible = true;
      fixture.visibility();
      expect(calls().at(-1)).toBe("show");
      fixture.receive({ type: "pick" });
      await vi.waitFor(() => expect(calls().at(-1)).toBe("hide"));
      fixture.receive({ type: "stopPick" });
      await vi.waitFor(() => expect(calls().at(-1)).toBe("show"));
      const host = fixture.provider as unknown as { project: never; managedPanel: { pauseForTests(): Promise<undefined> } };
      vi.spyOn(host.managedPanel, "pauseForTests").mockResolvedValue(undefined);
      vi.spyOn(fixture.provider, "refresh").mockResolvedValue();
      const resume = await fixture.provider.pauseForTests(host.project);
      expect(calls().at(-1)).toBe("hide");
      const during = calls().length;
      for (const listener of mocks.saveListeners) listener({ languageId: "python" });
      fixture.visibility();
      expect(calls()).toHaveLength(during);
      await resume();
      expect(calls().at(-1)).toBe("show");
      fixture.provider.dispose();
      expect(calls().at(-1)).toBe("hide");
    });
    it("leaves an app alone that it has not listed, and says when none is running", async () => {
      mocks.extraPreferences.set("spy.showPageBoxes", true);
      selectWith({ "inspect.refresh": () => Promise.resolve(running([])) });
      const fixture = await createBoxes();
      await fixture.provider.refresh();
      expect(calls()).toEqual([]);
      const closed = { pages: [], message: "The app isn't running." };
      expect(reported(fixture).at(-1)).toEqual(closed);
      // Repeating the state does not repeat the message.
      const before = reported(fixture).length;
      (fixture.provider as unknown as { state(): void }).state();
      expect(reported(fixture)).toHaveLength(before);
      expect(fixture.sent.filter((message) => message.type === "state").at(-1)).toMatchObject({ showPageBoxes: true, pageBoxes: closed });
      selectWith({ "inspect.refresh": () => Promise.resolve(running([7])) });
      await fixture.provider.refresh();
      expect(calls().at(-1)).toBe("show");
      fixture.provider.dispose();
    });
    it("shows why the request failed", async () => {
      mocks.extraPreferences.set("spy.showPageBoxes", true);
      selectWith({ "inspect.refresh": () => Promise.resolve(running()), "inspect.showPageBoxes": () => Promise.reject(new RpcError(-32603, "The project could not be read.")) });
      const fixture = await createBoxes();
      await fixture.provider.refresh();
      await vi.waitFor(() => expect(reported(fixture).at(-1)).toEqual({ pages: [], message: "The project could not be read." }));
      expect(fixture.sent.some((message) => message.type === "error")).toBe(false);
      fixture.provider.dispose();
    });
    it("asks for a newer package instead of calling a server that cannot show them", async () => {
      const fixture = await createBoxes(false);
      await fixture.provider.refresh();
      fixture.receive({ type: "showPageBoxes", enabled: true });
      await vi.waitFor(() => expect(mocks.warning).toHaveBeenCalledWith("Show page boxes needs a newer wintestkit package in the project's Python environment."));
      expect(calls()).toEqual([]);
      fixture.provider.dispose();
    });
  });
  it("lists the definitions that resolve to the selected object after its locator", async () => {
    selectWith({
      "inspect.definitions": {
        definitions: [definition],
        errors: [],
        pageCount: 4,
      },
    });
    const fixture = await create();
    fixture.receive({ type: "select", nodeId: "save" });
    await vi.waitFor(() => expect(sawDefinitions(fixture, "ready")).toBe(true));
    const order = fixture.sent.map((message) => message.type);
    expect(order.indexOf("suggestion")).toBeLessThan(
      order.lastIndexOf("definitions"),
    );
    expect(
      fixture.sent.find(
        (message) =>
          message.type === "definitions" && message.state === "loading",
      ),
    ).toEqual({ type: "definitions", nodeId: "save", state: "loading" });
    expect(mocks.request).toHaveBeenCalledWith("inspect.definitions", {
      nodeId: "save",
    });
    fixture.provider.dispose();
  });
  it("preserves stopped-app context and the real page count", async () => {
    selectWith({
      "inspect.definitions": {
        definitions: [],
        errors: [],
        pageCount: 4,
        appRunning: false,
        pending: 0,
      },
    });
    const fixture = await create();
    fixture.receive({ type: "select", nodeId: "save" });
    await vi.waitFor(() => expect(sawDefinitions(fixture, "ready")).toBe(true));
    expect(fixture.sent).toContainEqual({
      type: "definitions",
      nodeId: "save",
      state: "ready",
      definitions: [],
      errors: [],
      pageCount: 4,
      appRunning: false,
      pending: 0,
      checking: false,
    });
    fixture.provider.dispose();
  });
  it("asks again for definitions the server ran out of time for, showing what it has found so far", async () => {
    const other = { ...definition, id: "other", qualname: "Other.save" };
    const answers = [
      { definitions: [], pending: 40 }, { definitions: [definition], pending: 30 },
      { definitions: [definition], pending: 10 }, { definitions: [definition, other], pending: 0 },
    ];
    let asked = 0;
    selectWith({ "inspect.definitions": () => Promise.resolve({ errors: [], pageCount: 90, appRunning: true, ...answers[asked++] }) });
    const fixture = await create();
    fixture.receive({ type: "select", nodeId: "save" });
    await vi.waitFor(() => expect(asked).toBe(4));
    await new Promise((resolve) => setTimeout(resolve, 10));
    expect(asked).toBe(4);
    const shown = fixture.sent.filter((message) => message.type === "definitions" && message.state === "ready");
    expect(shown).toEqual([
      expect.objectContaining({ definitions: [definition], pending: 30, checking: true }),
      expect.objectContaining({ definitions: [definition, other], pending: 0, checking: false }),
    ]);
    fixture.provider.dispose();
  });
  it("stops asking when the server gets no further", async () => {
    let asked = 0;
    selectWith({ "inspect.definitions": () => { asked++; return Promise.resolve({ definitions: [], errors: [], pageCount: 90, appRunning: true, pending: 40 }); } });
    const fixture = await create();
    fixture.receive({ type: "select", nodeId: "save" });
    await vi.waitFor(() => expect(sawDefinitions(fixture, "ready")).toBe(true));
    await new Promise((resolve) => setTimeout(resolve, 10));
    expect(asked).toBe(2);
    expect(fixture.sent.filter((message) => message.type === "definitions" && message.state === "ready")).toEqual([
      expect.objectContaining({ definitions: [], pending: 40, checking: false }),
    ]);
    fixture.provider.dispose();
  });
  it("reports definitions as unavailable when the server cannot answer", async () => {
    selectWith({
      "inspect.definitions": () => Promise.reject(new Error("no catalogue")),
    });
    const fixture = await create();
    fixture.receive({ type: "select", nodeId: "save" });
    await vi.waitFor(() =>
      expect(sawDefinitions(fixture, "unavailable")).toBe(true),
    );
    expect(
      fixture.sent.find(
        (message) =>
          message.type === "definitions" && message.state === "unavailable",
      ),
    ).toMatchObject({ reason: "no catalogue" });
    fixture.provider.dispose();
  });
  it("opens a listed definition at its range and ignores unknown ids", async () => {
    selectWith({
      "inspect.definitions": {
        definitions: [definition],
        errors: [],
        pageCount: 1,
      },
    });
    const fixture = await create();
    fixture.receive({ type: "select", nodeId: "save" });
    await vi.waitFor(() => expect(sawDefinitions(fixture, "ready")).toBe(true));
    fixture.receive({ type: "openDefinition", id: "pages/other.py::X.y" });
    await new Promise((resolve) => setTimeout(resolve, 10));
    expect(mocks.openDocument).not.toHaveBeenCalled();
    fixture.receive({ type: "openDefinition", id: definition.id });
    await vi.waitFor(() => expect(mocks.showDocument).toHaveBeenCalled());
    expect(mocks.openDocument).toHaveBeenCalledWith({
      fsPath: "C:/demo/pages/main.py",
    });
    expect(mocks.showDocument).toHaveBeenCalledWith(
      expect.anything(),
      expect.objectContaining({
        selection: expect.objectContaining({
          start: expect.objectContaining({ line: 11, character: 4 }),
        }),
      }),
    );
    fixture.provider.dispose();
  });
  it("opens the shared member or the mount keyword of the match the panel names", async () => {
    // One component mounted twice: the same declaration, two bindings, the right one overridden.
    const shared = {
      id: "pages/main.py::SuggestionBox.root",
      qualname: "SuggestionBox.root",
      kind: "element",
      file: "C:/demo/pages/main.py",
      line: 5,
      pages: [],
      pageCount: 1,
    };
    const left = { ...shared, locator: 'Element[AutomationId="SuggestionLeft"]' };
    const right = {
      ...shared,
      locator: 'Element[AutomationId="SuggestionRight"]',
      override: {
        keyword: "root",
        file: "C:/demo/pages/main.py",
        line: 12,
        range: { start: { line: 11, character: 12 }, end: { line: 11, character: 60 } },
      },
      windowOverride: { keyword: "window", file: "C:/demo/pages/other.py", line: 3 },
    };
    selectWith({
      "inspect.definitions": { definitions: [left, right], errors: [], pageCount: 1 },
    });
    const fixture = await create();
    fixture.receive({ type: "select", nodeId: "save" });
    await vi.waitFor(() => expect(sawDefinitions(fixture, "ready")).toBe(true));
    const startsAt = () => {
      const call = mocks.showDocument.mock.calls.at(-1) as unknown as [unknown, { selection: { start: unknown } }];
      return call[1].selection.start;
    };
    // Both matches carry one id: the position says which is meant.
    fixture.receive({ type: "openDefinition", id: shared.id, index: 1, target: "override" });
    await vi.waitFor(() => expect(mocks.showDocument).toHaveBeenCalledTimes(1));
    expect(mocks.openDocument).toHaveBeenLastCalledWith({ fsPath: "C:/demo/pages/main.py" });
    expect(startsAt()).toMatchObject({ line: 11, character: 12 });
    fixture.receive({ type: "openDefinition", id: shared.id, index: 1, target: "windowOverride" });
    await vi.waitFor(() => expect(mocks.showDocument).toHaveBeenCalledTimes(2));
    expect(mocks.openDocument).toHaveBeenLastCalledWith({ fsPath: "C:/demo/pages/other.py" });
    expect(startsAt()).toMatchObject({ line: 2, character: 0 });
    fixture.receive({ type: "openDefinition", id: shared.id, index: 1 });
    await vi.waitFor(() => expect(mocks.showDocument).toHaveBeenCalledTimes(3));
    expect(mocks.openDocument).toHaveBeenLastCalledWith({ fsPath: "C:/demo/pages/main.py" });
    expect(startsAt()).toMatchObject({ line: 4, character: 0 });
    // A match without the override, a position that is not that id and a stale position open nothing.
    fixture.receive({ type: "openDefinition", id: shared.id, index: 0, target: "override" });
    fixture.receive({ type: "openDefinition", id: "pages/other.py::X.y", index: 1 });
    fixture.receive({ type: "openDefinition", id: shared.id, index: 7 });
    await new Promise((resolve) => setTimeout(resolve, 10));
    expect(mocks.showDocument).toHaveBeenCalledTimes(3);
    // Without a position the first match with the id opens.
    fixture.receive({ type: "openDefinition", id: shared.id });
    await vi.waitFor(() => expect(mocks.showDocument).toHaveBeenCalledTimes(4));
    expect(startsAt()).toMatchObject({ line: 4, character: 0 });
    fixture.provider.dispose();
  });
  const rootsWithCoverage = (coverage: () => unknown): void => {
    mocks.request.mockImplementation((method: string) => {
      if (method === "app.status")
        return Promise.resolve({ running: true, pids: [7] });
      if (method === "inspect.refresh")
        return Promise.resolve({ nodes: [
          {
            nodeId: "a",
            info: { processId: 7, name: "A", controlType: "Window" },
          },
          {
            nodeId: "b",
            info: { processId: 7, name: "B", controlType: "Window" },
          },
        ], status: { running: true, pids: [7] } });
      if (method === "inspect.coverage") return Promise.resolve(coverage());
      return Promise.resolve(undefined);
    });
  };
  it("marks the loaded tree nodes that some definition points at", async () => {
    rootsWithCoverage(() => ({
      covered: { a: { count: 1, first: "MainPage.window" } },
      pending: [],
    }));
    const fixture = await create();
    fixture.receive({ type: "ready", showOtherApps: false });
    await vi.waitFor(() =>
      expect(fixture.sent.some((message) => message.type === "coverage")).toBe(
        true,
      ),
    );
    expect(mocks.request).toHaveBeenCalledWith("inspect.coverage", {
      nodeIds: ["a", "b"],
    });
    expect(fixture.sent.find((message) => message.type === "coverage")).toEqual(
      {
        type: "coverage",
        nodeIds: ["a", "b"],
        covered: { a: { count: 1, first: "MainPage.window" } },
      },
    );
    fixture.provider.dispose();
  });
  it("asks again for the nodes the server did not finish", async () => {
    let calls = 0;
    rootsWithCoverage(() => {
      calls++;
      return calls === 1
        ? { covered: { a: { count: 1, first: "P.a" } }, pending: ["b"] }
        : { covered: { b: { count: 2, first: "P.b" } }, pending: [] };
    });
    const fixture = await create();
    fixture.receive({ type: "ready", showOtherApps: false });
    await vi.waitFor(() =>
      expect(
        fixture.sent.filter((message) => message.type === "coverage"),
      ).toHaveLength(2),
    );
    const [first, second] = fixture.sent.filter(
      (message) => message.type === "coverage",
    );
    expect(first?.nodeIds).toEqual(["a"]); // "b" is still pending, so not settled yet
    expect(second?.nodeIds).toEqual(["b"]);
    expect(mocks.request).toHaveBeenLastCalledWith("inspect.coverage", {
      nodeIds: ["b"],
    });
    fixture.provider.dispose();
  });
  it("does not look for defined objects when the setting is off", async () => {
    mocks.markers = false;
    rootsWithCoverage(() => ({ covered: {}, pending: [] }));
    const fixture = await create();
    fixture.receive({ type: "ready", showOtherApps: false });
    await vi.waitFor(() =>
      expect(fixture.sent.some((message) => message.type === "roots")).toBe(
        true,
      ),
    );
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(mocks.request).not.toHaveBeenCalledWith(
      "inspect.coverage",
      expect.anything(),
    );
    fixture.provider.dispose();
  });
  it("requests ancestors only when revealing a picked control", async () => {
    mocks.request.mockImplementation((method: string) =>
      Promise.resolve(
        method === "inspect.properties"
          ? { info: {}, properties: {}, ancestors: [] }
          : method === "inspect.roots"
            ? []
            : undefined,
      ),
    );
    const fixture = await create();
    fixture.receive({ type: "pick" });
    await vi.waitFor(() =>
      expect(latestSession()).toBeTypeOf("string"),
    );
    mocks.notifications.get("spy.picked")?.({
      sessionId: latestSession(),
      node: { nodeId: "picked", info: { controlType: "Button", name: "Save" } },
      suggestion: { helpers: [], code: "Element()" },
    });
    await vi.waitFor(() =>
      expect(fixture.sent.some((message) => message.type === "selected")).toBe(
        true,
      ),
    );
    expect(mocks.request).toHaveBeenCalledWith("inspect.properties", {
      nodeId: "picked",
      includeAncestors: true,
    });
    fixture.provider.dispose();
  });
  it("reveals a picked control from fresh roots down through unloaded ancestors", async () => {
    const node = (nodeId: string) => ({
      nodeId,
      hasChildren: true,
      info: { name: nodeId, controlType: "Pane", processId: 123 },
    });
    const desktop = node("desktop");
    const root = node("app");
    const panel = node("panel");
    const picked = node("picked");
    mocks.request.mockImplementation(
      (method: string, params?: { nodeId: string }) => {
        if (method === "inspect.properties")
          return Promise.resolve({
            info: picked.info,
            properties: {},
            ancestors: [desktop, root, panel],
          });
        if (method === "inspect.roots") return Promise.resolve([root]);
        if (method === "inspect.children")
          return Promise.resolve(params?.nodeId === "app" ? [panel] : [picked]);
        return Promise.resolve(undefined);
      },
    );
    const fixture = await create();
    fixture.receive({ type: "pick" });
    await vi.waitFor(() =>
      expect(latestSession()).toBeTypeOf("string"),
    );
    mocks.notifications.get("spy.picked")?.({
      sessionId: latestSession(),
      node: picked,
      innerElement: { type: "Run", text: "Save" },
      suggestion: { helpers: [], code: "Element()" },
    });
    await vi.waitFor(() =>
      expect(fixture.sent.some((message) => message.type === "selected")).toBe(
        true,
      ),
    );
    expect(
      fixture.sent.filter((message) =>
        ["roots", "children", "picked"].includes(message.type),
      ),
    ).toEqual([
      { type: "roots", nodes: [root] },
      { type: "children", nodeId: "app", nodes: [panel] },
      { type: "children", nodeId: "panel", nodes: [picked] },
      {
        type: "picked",
        node: picked,
        suggestion: { helpers: [], code: "Element()" },
        ancestors: [desktop, root, panel],
      },
    ]);
    expect(mocks.request).not.toHaveBeenCalledWith("inspect.children", {
      nodeId: "desktop",
    });
    expect(fixture.sent.find((message) => message.type === "selected")?.revealNote).toBe("Picked Run 'Save' inside this Pane.");
    expect(mocks.icons).toHaveBeenCalledWith([123]);
    fixture.provider.dispose();
  });
  it("reveals a pick in an owned dialog from the dialog's own root, not its owner's", async () => {
    // UI Automation reports the owned dialog as a child of its WPF owner; the tree lists both as roots.
    const desktop = { nodeId: "desktop", hasChildren: true, info: { name: "Desktop", controlType: "Pane" } };
    const owner = { nodeId: "owner", source: "wpf", hasChildren: true, info: { name: "Main", controlType: "Window", processId: 7 } };
    const dialog = { nodeId: "dialog", hasChildren: true, info: { name: "Open", controlType: "Window", className: "#32770", processId: 7 } };
    const picked = { nodeId: "combo", hasChildren: true, info: { name: "File name:", controlType: "ComboBox", className: "ComboBox", processId: 7 } };
    mocks.request.mockImplementation(async (method: string, params?: { nodeId?: string }) => {
      if (method === "inspect.roots") return [dialog, owner];
      if (method === "inspect.properties") return { source: "uia", info: picked.info, properties: {}, ancestors: [desktop, owner, dialog] };
      if (method === "inspect.children") return params?.nodeId === "dialog" ? [picked] : [];
      return undefined;
    });
    const fixture = await create();
    fixture.receive({ type: "pick" });
    await vi.waitFor(() => expect(latestSession()).toBeTypeOf("string"));
    mocks.notifications.get("spy.picked")?.({ sessionId: latestSession(), node: picked });
    await vi.waitFor(() => expect(fixture.sent).toContainEqual(expect.objectContaining({ type: "selected", nodeId: "combo", treeNodeId: "combo" })));
    expect(fixture.sent.find((message) => message.type === "selected")?.revealNote).toBeUndefined();
    expect(mocks.request).toHaveBeenCalledWith("inspect.children", { nodeId: "dialog", tree: "objects" });
    expect(mocks.request).not.toHaveBeenCalledWith("inspect.children", expect.objectContaining({ nodeId: "owner" }));
    fixture.provider.dispose();
  });
  it("holds defined-object markers back until a pick reveal has loaded its levels", async () => {
    const node = (nodeId: string) => ({ nodeId, hasChildren: true, info: { name: nodeId, controlType: "Pane", processId: 123 } });
    const root = node("app"), panel = node("panel"), inner = node("inner"), picked = node("picked");
    const order: string[] = [];
    mocks.request.mockImplementation((method: string, params?: { nodeId?: string; nodeIds?: string[] }) => {
      order.push(method === "inspect.children" ? `children:${params?.nodeId}` : method);
      if (method === "app.status") return Promise.resolve({ running: true, pids: [123] });
      if (method === "inspect.refresh") return Promise.resolve({ nodes: [root], status: { running: true, pids: [123] } });
      if (method === "inspect.properties") return Promise.resolve({ info: picked.info, properties: {}, ancestors: [root, panel, inner] });
      if (method === "inspect.roots") return Promise.resolve([root]);
      if (method === "inspect.children") return Promise.resolve(params?.nodeId === "app" ? [panel] : params?.nodeId === "panel" ? [inner] : [picked]);
      if (method === "inspect.coverage") return Promise.resolve({ covered: {}, pending: [] });
      return Promise.resolve(undefined);
    });
    const fixture = await create();
    fixture.receive({ type: "ready", showOtherApps: false });
    await vi.waitFor(() => expect(order).toContain("inspect.coverage"));
    fixture.receive({ type: "pick" });
    await vi.waitFor(() => expect(latestSession()).toBeTypeOf("string"));
    order.length = 0;
    mocks.notifications.get("spy.picked")?.({ sessionId: latestSession(), node: picked, suggestion: { helpers: [], code: "Element()" } });
    await vi.waitFor(() => expect(fixture.sent.some((message) => message.type === "selected")).toBe(true));
    await vi.waitFor(() => expect(order).toContain("inspect.coverage"));
    const levels = ["children:app", "children:panel", "children:inner"].map((step) => order.indexOf(step));
    expect(levels.every((index) => index >= 0)).toBe(true);
    // Each coverage request costs up to 250 ms on the server's one inspection worker, so none runs between levels.
    expect(order.indexOf("inspect.coverage")).toBeGreaterThan(Math.max(...levels));
    expect(mocks.request).toHaveBeenCalledWith("inspect.coverage", { nodeIds: expect.arrayContaining(["panel", "inner", "picked"]) });
    fixture.provider.dispose();
  });
  it("reads the basic properties first, then every property without a button press", async () => {
    mocks.request.mockImplementation((method: string, params: { full?: boolean }) =>
      Promise.resolve(
        method === "inspect.properties"
          ? { info: {}, properties: { Name: params.full ? "full" : "basic" }, ancestors: [] }
          : method === "suggest.locator"
            ? { helpers: [], code: "Element()" }
            : undefined,
      ),
    );
    const fixture = await create();
    fixture.receive({ type: "select", nodeId: "control" });
    await vi.waitFor(() =>
      expect(fixture.sent.some((message) => message.type === "allProperties")).toBe(true),
    );
    const requests = mocks.request.mock.calls.filter(([method]) => method === "inspect.properties");
    expect(requests.map(([, params]) => params.full === true)).toEqual([false, true]);
    expect(requests[1][1]).toEqual({ nodeId: "control", full: true });
    const order = fixture.sent
      .map((message) => message.type)
      .filter((type) => ["selected", "propertiesLoading", "allProperties"].includes(type));
    expect(order).toEqual(["selected", "propertiesLoading", "allProperties", "propertiesLoading"]);
    expect(
      fixture.sent.filter((message) => message.type === "propertiesLoading").map((message) => message.loading),
    ).toEqual([true, false]);
    fixture.provider.dispose();
  });
  it("keeps the basic properties when reading every property fails", async () => {
    mocks.request.mockImplementation((method: string, params: { full?: boolean }) =>
      method === "inspect.properties" && params.full
        ? Promise.reject(new Error("properties unavailable"))
        : Promise.resolve(
            method === "inspect.properties"
              ? { info: {}, properties: { Name: "basic" }, ancestors: [] }
              : { helpers: [], code: "Element()" },
          ),
    );
    const fixture = await create();
    fixture.receive({ type: "select", nodeId: "control" });
    await vi.waitFor(() =>
      expect(
        fixture.sent.filter((message) => message.type === "propertiesLoading").at(-1),
      ).toMatchObject({ loading: false, nodeId: "control" }),
    );
    expect(fixture.sent.some((message) => message.type === "selected")).toBe(true);
    expect(fixture.sent.some((message) => message.type === "allProperties")).toBe(false);
    expect(fixture.sent.some((message) => message.type === "error")).toBe(false);
    fixture.provider.dispose();
  });
  it("discards full properties after another object is selected", async () => {
    const finishers: ((value: unknown) => void)[] = [];
    mocks.request.mockImplementation(
      (method: string, params: { full?: boolean; nodeId?: string }) => {
        if (method === "inspect.properties" && params.full && params.nodeId === "old")
          return new Promise((resolve) => {
            finishers.push(resolve);
          });
        return Promise.resolve(
          method === "inspect.properties"
            ? { info: {}, properties: {}, ancestors: [] }
            : { helpers: [], code: "Element()" },
        );
      },
    );
    const fixture = await create();
    fixture.receive({ type: "select", nodeId: "old" });
    await vi.waitFor(() =>
      expect(mocks.request).toHaveBeenCalledWith("inspect.properties", {
        nodeId: "old",
        full: true,
      }),
    );
    fixture.receive({ type: "select", nodeId: "new" });
    await vi.waitFor(() =>
      expect(
        fixture.sent.some((message) => message.type === "selected" && message.nodeId === "new"),
      ).toBe(true),
    );
    for (const finish of finishers) finish({ info: {}, properties: {}, ancestors: [] });
    await new Promise((resolve) => setTimeout(resolve, 10));
    expect(
      fixture.sent.some((message) => message.type === "allProperties" && message.nodeId === "old"),
    ).toBe(false);
    fixture.provider.dispose();
  });
  it("scopes successful inspection progress to the selected-object pane", async () => {
    mocks.request.mockImplementation((method: string) =>
      Promise.resolve(
        method === "inspect.properties"
          ? { info: {}, properties: {} }
          : method === "suggest.locator"
            ? { helpers: [], code: "Element()" }
            : undefined,
      ),
    );
    const fixture = await create();
    fixture.receive({ type: "select", nodeId: "control" });
    await vi.waitFor(() =>
      expect(fixture.sent.some((message) => message.type === "selected")).toBe(
        true,
      ),
    );
    const progress = fixture.sent.filter(
      (message) => message.type === "progress",
    );
    expect(progress.every((message) => message.target === "details")).toBe(
      true,
    );
    expect(progress.at(-1)).toMatchObject({
      nodeId: "control",
      completed: 2,
      total: 2,
      done: true,
      failed: false,
    });
    fixture.provider.dispose();
  });
  it("stops the automatic Properties read when the picker starts and resumes it when the pick is cancelled", async () => {
    const { ManagedPanel } = await import("../../src/spy/managedPanel");
    const pause = vi.spyOn(ManagedPanel.prototype, "beginPick");
    const select = vi.spyOn(ManagedPanel.prototype, "select");
    mocks.request.mockImplementation((method: string) =>
      Promise.resolve(method === "inspect.refresh" ? { nodes: [], status: { running: true } } : []),
    );
    const fixture = await create();
    fixture.receive({ type: "ready" });
    await vi.waitFor(() =>
      expect(fixture.sent.some((message) => message.type === "roots")).toBe(true),
    );
    (fixture.provider as unknown as { selectedNodeId: string }).selectedNodeId = "previous";
    fixture.receive({ type: "pick" });
    await vi.waitFor(() =>
      expect(mocks.request).toHaveBeenCalledWith("spy.start", expect.anything()),
    );
    expect(pause).toHaveBeenCalledOnce();
    expect(pause.mock.invocationCallOrder[0]).toBeLessThan(
      mocks.request.mock.invocationCallOrder[
        mocks.request.mock.calls.findIndex(([method]) => method === "spy.start")
      ],
    );
    await vi.waitFor(() =>
      expect(fixture.sent.some((message) => message.type === "state" && message.picking === true)).toBe(true),
    );
    fixture.receive({ type: "stopPick" });
    await vi.waitFor(() => expect(select).toHaveBeenCalledWith("previous"));
    fixture.provider.dispose();
    pause.mockRestore();
    select.mockRestore();
  });
  it("refreshes roots, stops picking when hidden, and releases notifications", async () => {
    mocks.request.mockImplementation((method: string) =>
      Promise.resolve(method === "inspect.refresh" ? { nodes: [], status: { running: true } } : []),
    );
    const fixture = await create();
    fixture.receive({ type: "ready" });
    fixture.receive({ type: "pick" });
    await vi.waitFor(() =>
      expect(fixture.sent.some((message) => message.type === "roots")).toBe(
        true,
      ),
    );
    await vi.waitFor(() =>
      expect(
        fixture.sent.some(
          (message) => message.type === "state" && message.picking === true,
        ),
      ).toBe(true),
    );
    fixture.view.visible = false;
    fixture.visibility();
    await vi.waitFor(() =>
      expect(mocks.request).toHaveBeenCalledWith("spy.stop"),
    );
    expect(fixture.sent.at(-1)?.picking).toBe(false);
    // Hiding the view again with no pick running neither stops a pick nor clears the selection.
    mocks.request.mockClear();
    fixture.view.visible = true;
    fixture.visibility();
    fixture.view.visible = false;
    fixture.visibility();
    await Promise.resolve();
    expect(mocks.request).not.toHaveBeenCalledWith("spy.stop");
    fixture.provider.dispose();
    expect(fixture.notificationDisposals).toHaveLength(8);
  });
  it("reports stale node handles without reloading the tree on its own", async () => {
    mocks.request.mockImplementation((method: string) =>
      method === "inspect.children"
        ? Promise.reject(new RpcError(-32005, "gone"))
        : Promise.resolve(method === "inspect.refresh" ? { nodes: [], status: { running: false } } : []),
    );
    const fixture = await create();
    fixture.receive({ type: "expand", nodeId: "stale" });
    await vi.waitFor(() =>
      expect(fixture.sent).toContainEqual({
        type: "error",
        message: "This element is gone (its window may have closed). Refresh the Spy tree or pick the element again.",
      }),
    );
    expect(mocks.request).not.toHaveBeenCalledWith("inspect.refresh", expect.anything());
    expect(mocks.request).not.toHaveBeenCalledWith("inspect.refresh");
    fixture.provider.dispose();
  });
  describe("automatic reloads", () => {
    const refreshes = () =>
      mocks.request.mock.calls.filter((call) => call[0] === "inspect.refresh").length;
    const loaded = async () => {
      mocks.markers = false;
      mocks.request.mockImplementation((method: string) =>
        Promise.resolve(method === "inspect.refresh" ? { nodes: [], status: { running: true, pids: [7] } } : []),
      );
      const fixture = await create();
      fixture.receive({ type: "ready" });
      await vi.waitFor(() => expect(refreshes()).toBe(1));
      await new Promise((resolve) => setTimeout(resolve, 20));
      return fixture;
    };
    const settle = () => new Promise((resolve) => setTimeout(resolve, 30));

    it("keeps the webview alive while the panel tab is hidden", async () => {
      const fixture = await create();
      expect(mocks.providerRegistrations).toHaveLength(2);
      expect(mocks.providerRegistrations[0][2]).toEqual({
        webviewOptions: { retainContextWhenHidden: true },
      });
      fixture.provider.dispose();
    });

    it("does not reload a loaded tree when the panel is shown again", async () => {
      const fixture = await loaded();
      fixture.visibility();
      await settle();
      expect(refreshes()).toBe(1);
      fixture.provider.dispose();
    });

    it("does not reload a loaded tree when project files change", async () => {
      const fixture = await loaded();
      for (const listener of mocks.projectListeners) listener();
      await settle();
      expect(refreshes()).toBe(1);
      fixture.provider.dispose();
    });

    it("loads when the panel is shown before anything has loaded", async () => {
      mocks.markers = false;
      mocks.request.mockImplementation((method: string) =>
        Promise.resolve(method === "inspect.refresh" ? { nodes: [], status: { running: true, pids: [7] } } : []),
      );
      const fixture = await create();
      fixture.visibility();
      await vi.waitFor(() => expect(refreshes()).toBe(1));
      fixture.provider.dispose();
    });

    it("still reloads when the reload button is pressed", async () => {
      const fixture = await loaded();
      fixture.receive({ type: "refresh" });
      await vi.waitFor(() => expect(refreshes()).toBe(2));
      fixture.provider.dispose();
    });
  });
  it("does not let an in-flight pick overwrite a newer row selection", async () => {
    let finishPick: (value: unknown) => void = () => {};
    mocks.request.mockImplementation(
      (method: string, params?: { includeAncestors?: boolean }) => {
        if (method === "inspect.properties" && params?.includeAncestors)
          return new Promise((resolve) => {
            finishPick = resolve;
          });
        if (method === "inspect.properties")
          return Promise.resolve({
            info: { name: "Row" },
            properties: {},
            ancestors: [],
          });
        if (method === "suggest.locator")
          return Promise.resolve({ helpers: [], code: "Row()" });
        if (method === "inspect.roots")
          return Promise.resolve([{ nodeId: "root", info: { processId: 1 } }]);
        return Promise.resolve(undefined);
      },
    );
    const fixture = await create();
    fixture.receive({ type: "pick" });
    await vi.waitFor(() =>
      expect(latestSession()).toBeTypeOf("string"),
    );
    mocks.notifications.get("spy.picked")?.({
      sessionId: latestSession(),
      node: { nodeId: "picked", info: { controlType: "Button", name: "Save" } },
      suggestion: { helpers: [], code: "Element()" },
    });
    await vi.waitFor(() =>
      expect(mocks.request).toHaveBeenCalledWith("inspect.properties", {
        nodeId: "picked",
        includeAncestors: true,
      }),
    );
    fixture.receive({ type: "select", nodeId: "row" });
    await vi.waitFor(() =>
      expect(
        fixture.sent.some(
          (message) => message.type === "selected" && message.nodeId === "row",
        ),
      ).toBe(true),
    );
    finishPick({
      info: { controlType: "Button", name: "Save" },
      properties: {},
      ancestors: [],
    });
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(
      fixture.sent
        .filter((message) => message.type === "selected")
        .map((message) => message.nodeId),
    ).toEqual(["row"]);
    expect(
      fixture.sent.some(
        (message) => message.type === "picked" || message.type === "roots",
      ),
    ).toBe(false);
    fixture.provider.dispose();
  });
  it("does not let an older selection overwrite a picked control", async () => {
    let finishSelect: (value: unknown) => void = () => {};
    mocks.request.mockImplementation(
      (method: string, params?: { includeAncestors?: boolean }) => {
        if (method === "inspect.properties" && params?.includeAncestors)
          return Promise.resolve({
            info: { controlType: "Button", name: "Save" },
            properties: {},
            ancestors: [],
          });
        if (method === "inspect.properties")
          return new Promise((resolve) => {
            finishSelect = resolve;
          });
        if (method === "suggest.locator")
          return Promise.resolve({ helpers: [], code: "Element()" });
        if (method === "inspect.roots") return Promise.resolve([]);
        return Promise.resolve(undefined);
      },
    );
    const fixture = await create();
    fixture.receive({ type: "select", nodeId: "row" });
    await vi.waitFor(() =>
      expect(mocks.request).toHaveBeenCalledWith("inspect.properties", {
        nodeId: "row",
      }),
    );
    fixture.receive({ type: "pick" });
    await vi.waitFor(() =>
      expect(latestSession()).toBeTypeOf("string"),
    );
    mocks.notifications.get("spy.picked")?.({
      sessionId: latestSession(),
      node: { nodeId: "picked", info: { controlType: "Button", name: "Save" } },
      suggestion: { helpers: [], code: "Element()" },
    });
    await vi.waitFor(() =>
      expect(
        fixture.sent.some(
          (message) =>
            message.type === "selected" && message.nodeId === "picked",
        ),
      ).toBe(true),
    );
    finishSelect({ info: { name: "Row" }, properties: {}, ancestors: [] });
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(
      fixture.sent
        .filter((message) => message.type === "selected")
        .map((message) => message.nodeId),
    ).toEqual(["picked"]);
    expect(
      fixture.sent.some(
        (message) => message.type === "suggestion" && message.nodeId === "row",
      ),
    ).toBe(false);
    fixture.provider.dispose();
  });
  it("drops expanded children superseded when a pick replaces the tree", async () => {
    let finishExpand: (nodes: unknown[]) => void = () => {};
    const picked = {
      nodeId: "picked",
      info: { controlType: "Button", name: "Save", processId: 4 },
    };
    mocks.request.mockImplementation((method: string) => {
      if (method === "inspect.children")
        return new Promise((resolve) => {
          finishExpand = resolve;
        });
      if (method === "inspect.properties")
        return Promise.resolve({
          info: picked.info,
          properties: {},
          ancestors: [],
        });
      if (method === "inspect.roots")
        return Promise.resolve([
          {
            nodeId: "root",
            hasChildren: true,
            info: { name: "App", controlType: "Window", processId: 4 },
          },
        ]);
      return Promise.resolve(undefined);
    });
    const fixture = await create();
    fixture.receive({ type: "expand", nodeId: "root" });
    await vi.waitFor(() =>
      expect(mocks.request).toHaveBeenCalledWith("inspect.children", {
        nodeId: "root", tree: "objects",
      }),
    );
    fixture.receive({ type: "pick" });
    await vi.waitFor(() =>
      expect(latestSession()).toBeTypeOf("string"),
    );
    mocks.notifications.get("spy.picked")?.({
      sessionId: latestSession(),
      node: picked,
      suggestion: { helpers: [], code: "Element()" },
    });
    await vi.waitFor(() =>
      expect(fixture.sent.some((message) => message.type === "roots")).toBe(
        true,
      ),
    );
    finishExpand([{ nodeId: "stale" }]);
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(
      fixture.sent.filter((message) => message.type === "children"),
    ).toEqual([]);
    fixture.provider.dispose();
  });
  it.each(["hide", "stop", "dispose"])("does not start a picker after %s while connecting", async (action) => {
    let finishConnection: (value: unknown) => void = () => {};
    const connect = vi.fn(() => new Promise((resolve) => { finishConnection = resolve; }));
    const fixture = await create(connect);
    mocks.request.mockResolvedValue(undefined);
    fixture.receive({ type: "pick" });
    await vi.waitFor(() => expect(connect).toHaveBeenCalledOnce());
    if (action === "hide") {
      fixture.view.visible = false;
      fixture.visibility();
    } else if (action === "stop") fixture.receive({ type: "stopPick" });
    else fixture.provider.dispose();
    finishConnection({ client: fixture.client, initialized: { config: {} } });
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(mocks.request.mock.calls.some((call) => call[0] === "spy.start")).toBe(false);
    fixture.provider.dispose();
  });

  it("ignores notifications from stopped and superseded picker sessions", async () => {
    mocks.request.mockResolvedValue(undefined);
    const fixture = await create();
    fixture.receive({ type: "pick" });
    await vi.waitFor(() => expect(latestSession()).toBeTypeOf("string"));
    const first = latestSession();
    fixture.receive({ type: "stopPick" });
    fixture.receive({ type: "pick" });
    await vi.waitFor(() => expect(latestSession()).not.toBe(first));
    const before = fixture.sent.length;
    mocks.notifications.get("spy.hover")?.({ sessionId: first, node: { nodeId: "old" } });
    mocks.notifications.get("spy.picked")?.({ sessionId: first, node: { nodeId: "old" } });
    mocks.notifications.get("spy.cancelled")?.({ sessionId: first });
    expect(fixture.sent.slice(before)).toEqual([]);
    mocks.notifications.get("spy.hover")?.({ sessionId: latestSession(), node: { nodeId: "current" } });
    expect(fixture.sent.at(-1)).toMatchObject({ type: "hover", node: { nodeId: "current" } });
    fixture.provider.dispose();
  });

  it("shows picked properties before icons complete", async () => {
    const picked = { nodeId: "picked", info: { controlType: "Button", name: "Save" } };
    mocks.icons.mockImplementationOnce(() => new Promise(() => {}));
    mocks.request.mockImplementation((method: string) => {
      if (method === "inspect.properties") return Promise.resolve({ info: picked.info, properties: {}, ancestors: [] });
      if (method === "inspect.roots") return Promise.resolve([]);
      return Promise.resolve(undefined);
    });
    const fixture = await create();
    fixture.receive({ type: "pick" });
    await vi.waitFor(() => expect(latestSession()).toBeTypeOf("string"));
    mocks.notifications.get("spy.picked")?.({ sessionId: latestSession(), node: picked });
    await vi.waitFor(() => expect(fixture.sent.some((message) => message.type === "selected")).toBe(true));
    fixture.provider.dispose();
  });

  it("discards an older overlapping refresh", async () => {
    const finish: ((value: unknown) => void)[] = [];
    mocks.markers = false;
    mocks.request.mockImplementation((method: string) => method === "inspect.refresh"
      ? new Promise((resolve) => { finish.push(resolve); }) : Promise.resolve(undefined));
    const fixture = await create();
    const first = fixture.provider.refresh();
    const second = fixture.provider.refresh();
    await vi.waitFor(() => expect(finish).toHaveLength(2));
    finish[1]({ nodes: [], status: { running: true, mainWindowTitle: "Newest snapshot" } });
    await second;
    finish[0]({ nodes: [], status: { running: true, mainWindowTitle: "Old snapshot" } });
    await first;
    expect(mocks.request).not.toHaveBeenCalledWith("app.status");
    expect(fixture.sent).toContainEqual(expect.objectContaining({ type: "state", targetName: "Newest snapshot", appRunning: true }));
    expect(fixture.sent).not.toContainEqual(expect.objectContaining({ type: "state", targetName: "Old snapshot" }));
    fixture.provider.dispose();
  });

  it("tells the webview which application is selected so its root windows can be marked", async () => {
    mocks.markers = false;
    mocks.request.mockImplementation((method: string) =>
      Promise.resolve(method === "inspect.refresh" ? { nodes: [], status: { running: true, pids: [7, 9] } } : undefined),
    );
    const fixture = await create();
    await fixture.provider.refresh();
    expect(fixture.sent).toContainEqual(expect.objectContaining({ type: "state", appName: "Demo", appPids: [7, 9] }));
    mocks.request.mockImplementation((method: string) =>
      Promise.resolve(method === "inspect.refresh" ? { nodes: [], status: { running: false, pids: [] } } : undefined),
    );
    await fixture.provider.refresh();
    expect(fixture.sent.filter((message) => message.type === "state").at(-1)).toMatchObject({ appPids: [] });
    fixture.provider.dispose();
  });

  it("retains partial nodes and reports incomplete enumeration instead of retrying a full tree", async () => {
    const node = { nodeId: "partial", info: { controlType: "Window" } };
    mocks.markers = false;
    mocks.request.mockImplementation((method: string) => {
      if (method === "inspect.refresh") return Promise.reject(new RpcError(-32005, "partial", {
        nodes: [node], complete: false, errors: [{ index: 1, message: "Window closed" }],
      }));
      return Promise.resolve({ running: false });
    });
    const fixture = await create();
    await fixture.provider.refresh();
    expect(fixture.sent).toContainEqual({ type: "roots", nodes: [node] });
    expect(fixture.sent).toContainEqual(expect.objectContaining({ type: "enumerationIncomplete", message: "Some items could not be loaded. Refresh the Spy tree to try again." }));
    expect(fixture.sent.some((message) => message.type === "error")).toBe(false);
    fixture.provider.dispose();
  });

  it("queues newly expanded coverage IDs without invalidating in-flight coverage", async () => {
    let finishCoverage: (value: unknown) => void = () => {};
    const root = { nodeId: "a", info: { controlType: "Window" } };
    const child = { nodeId: "b", info: { controlType: "Button" } };
    mocks.request.mockImplementation((method: string, params?: { nodeIds?: string[] }) => {
      if (method === "inspect.refresh") return Promise.resolve({ nodes: [root], status: { running: true } });
      if (method === "inspect.children") return Promise.resolve([child]);
      if (method === "inspect.coverage" && params?.nodeIds?.includes("a"))
        return new Promise((resolve) => { finishCoverage = resolve; });
      if (method === "inspect.coverage") return Promise.resolve({ covered: {}, pending: [] });
      return Promise.resolve(undefined);
    });
    const fixture = await create();
    await fixture.provider.refresh();
    fixture.receive({ type: "expand", nodeId: "a" });
    await vi.waitFor(() => expect(fixture.sent.some((message) => message.type === "children")).toBe(true));
    finishCoverage({ covered: { a: { count: 1, first: "Page.window" } }, pending: [] });
    await vi.waitFor(() => expect(fixture.sent.filter((message) => message.type === "coverage")).toHaveLength(2));
    expect(fixture.sent.filter((message) => message.type === "coverage").map((message) => message.nodeIds)).toEqual([["a"], ["b"]]);
    fixture.provider.dispose();
  });

  it("does not register a saved-definition preview command", async () => {
    const fixture = await create();
    expect(mocks.commands.has("wintestkit.spy.showDefinition")).toBe(false);
    expect(mocks.previews).not.toHaveBeenCalled();
    fixture.provider.dispose();
  });

  describe("keeping the selection through a reload", () => {
    it("stops keepalives when Spy is hidden, the server disconnects, or the view is disposed", async () => {
      const process = { pid: 42, creationTimeUtc: "start" };
      mocks.request.mockImplementation(async (method: string) => {
        if (method === "inspect.refresh") return { nodes: [], status: { running: true, pids: [42] } };
        if (method === "inspect.managed.identify") return { process, appUnderTest: true };
        if (method === "inspect.managed.attach") return { state: "ready", sessionId: "session", process };
        return {};
      });
      const fixture = await create(undefined, undefined, undefined, true);
      await fixture.provider.refresh();
      const inspector = (fixture.provider as unknown as { managedInspector: { attachTree(id: string, target: typeof process): Promise<boolean> } }).managedInspector;
      await inspector.attachTree("window", process);
      let propertiesVisibility = () => {};
      const propertiesView = { visible: false, webview: {
        html: "", options: {}, cspSource: "source", asWebviewUri: (uri: unknown) => uri,
        postMessage: () => Promise.resolve(true), onDidReceiveMessage: () => ({ dispose() {} }),
      }, onDidChangeVisibility: (callback: () => void) => { propertiesVisibility = callback; return { dispose() {} }; }, onDidDispose: () => ({ dispose() {} }) };
      const registration = mocks.providerRegistrations.find(([id]) => id === "wintestkit.properties")!;
      await (registration[1] as vscode.WebviewViewProvider).resolveWebviewView(propertiesView as unknown as vscode.WebviewView, {} as never, {} as never);
      vi.useFakeTimers();
      try {
        fixture.visibility();
        await vi.advanceTimersByTimeAsync(60_000);
        expect(mocks.request.mock.calls.filter(([method]) => method === "inspect.managed.keepalive")).toHaveLength(1);
        fixture.view.visible = false; fixture.visibility();
        await vi.advanceTimersByTimeAsync(120_000);
        expect(mocks.request.mock.calls.filter(([method]) => method === "inspect.managed.keepalive")).toHaveLength(1);
        propertiesView.visible = true; propertiesVisibility();
        await vi.advanceTimersByTimeAsync(60_000);
        expect(mocks.request.mock.calls.filter(([method]) => method === "inspect.managed.keepalive")).toHaveLength(2);
        (inspector as unknown as { invalidate(): void }).invalidate();
        await vi.advanceTimersByTimeAsync(120_000);
        expect(mocks.request.mock.calls.filter(([method]) => method === "inspect.managed.keepalive")).toHaveLength(2);
        await inspector.attachTree("window", process);
        propertiesView.visible = false; propertiesVisibility();
        fixture.view.visible = true; fixture.visibility();
        fixture.serverChanged("stopped");
        await vi.advanceTimersByTimeAsync(120_000);
        expect(mocks.request.mock.calls.filter(([method]) => method === "inspect.managed.keepalive")).toHaveLength(2);
        fixture.provider.dispose();
        await vi.advanceTimersByTimeAsync(120_000);
        expect(mocks.request.mock.calls.filter(([method]) => method === "inspect.managed.keepalive")).toHaveLength(2);
      } finally { vi.useRealTimers(); fixture.provider.dispose(); }
    });
    it("limits automatic reattach attempts for 30 seconds and permits an explicit retry", async () => {
      const process = { pid: 42, creationTimeUtc: "start" };
      mocks.request.mockImplementation(async (method: string) => {
        if (method === "inspect.refresh") return { nodes: [], status: { running: true, pids: [42] } };
        if (method === "inspect.children") return { attachRequired: true, process };
        if (method === "inspect.managed.identify") return { process, appUnderTest: true };
        if (method === "inspect.managed.attach") throw new Error("Inspector unavailable");
        return {};
      });
      const fixture = await create(undefined, undefined, undefined, true);
      await fixture.provider.refresh();
      vi.useFakeTimers();
      try {
        vi.setSystemTime(1000);
        const host = fixture.provider as unknown as { recovering: boolean; childrenPage(client: unknown, nodeId: string): Promise<unknown>; handle(message: unknown): Promise<void> };
        host.recovering = true;
        expect(await host.childrenPage(fixture.client, "window")).toEqual({ blocked: expect.objectContaining({ code: "attachFailed", hint: "Inspector unavailable" }) });
        expect(await host.childrenPage(fixture.client, "window")).toEqual({ blocked: expect.objectContaining({ code: "reattachLimited" }) });
        expect(mocks.request.mock.calls.filter(([method]) => method === "inspect.managed.attach")).toHaveLength(1);
        await host.handle({ type: "treeAttach", nodeId: "window" });
        expect(mocks.request.mock.calls.filter(([method]) => method === "inspect.managed.attach")).toHaveLength(2);
        vi.advanceTimersByTime(30_000);
        await host.childrenPage(fixture.client, "window");
        expect(mocks.request.mock.calls.filter(([method]) => method === "inspect.managed.attach")).toHaveLength(3);
      } finally { vi.useRealTimers(); fixture.provider.dispose(); }
    });
    it.each(["gone", "reused"].flatMap((change) => ["button", "stale", "restart"].map((trigger) => ({ change, trigger }))))("clears the old WPF selection when the process is $change via $trigger", async ({ change, trigger }) => {
      const oldProcess = { pid: 42, creationTimeUtc: "old" };
      let restarted = false;
      const root = { nodeId: "window", hasChildren: true, info: { controlType: "Window", name: "App", processId: 42 } };
      mocks.request.mockImplementation(async (method: string) => {
        if (method === "inspect.refresh") return { nodes: restarted && change === "gone" ? [] : [root], status: { running: true, pids: [42] } };
        if (method === "inspect.managed.identify") return { process: restarted ? { ...oldProcess, creationTimeUtc: "new" } : oldProcess, appUnderTest: true };
        if (method === "inspect.managed.attach") return { sessionId: "old-session", state: "ready", process: oldProcess };
        if (method === "inspect.properties") return { source: "wpf", info: root.info, properties: {}, ancestors: [] };
        if (method === "inspect.children") return [];
        if (method === "inspect.definitions") return { definitions: [], errors: [], pageCount: 0 };
        return {};
      });
      const fixture = await create(undefined, undefined, undefined, true);
      await fixture.provider.refresh();
      const inspector = (fixture.provider as unknown as { managedInspector: { attachTree(id: string, process: typeof oldProcess): Promise<boolean> } }).managedInspector;
      expect(await inspector.attachTree("window", oldProcess)).toBe(true);
      fixture.receive({ type: "select", nodeId: "wpf:old", path: [{ ...root.info, automationId: "", className: "" }, { controlType: "Button", name: "Old", automationId: "", className: "", index: 0 }] });
      await vi.waitFor(() => expect(fixture.sent).toContainEqual(expect.objectContaining({ type: "selected", nodeId: "wpf:old" })));
      const before = fixture.sent.length;
      restarted = true;
      if (trigger === "button") await (fixture.provider as unknown as { handle(value: unknown): Promise<void> }).handle({ type: "refresh" });
      else if (trigger === "stale") await (fixture.provider as unknown as { recoverStale(process: typeof oldProcess): Promise<void> }).recoverStale(oldProcess);
      else if (trigger === "restart") {
        fixture.serverChanged("stopped");
        fixture.serverChanged("ready");
        await vi.waitFor(() => expect(mocks.request.mock.calls.filter(([method]) => method === "inspect.refresh")).toHaveLength(2));
        await vi.waitFor(() => expect(fixture.sent.slice(before).filter((message) => message.type === "roots")).toHaveLength(2));
      }
      expect(fixture.sent.slice(before)).toContainEqual(expect.objectContaining({ type: "roots" }));
      expect(fixture.sent.slice(before)).not.toContainEqual(expect.objectContaining({ type: "selectionRestored" }));
      expect((fixture.provider as unknown as { selectedNodeId?: string }).selectedNodeId).toBeUndefined();
      fixture.provider.dispose();
    });
    const info = (controlType: string, name = "", extra: Record<string, string> = {}) =>
      ({ controlType, name, automationId: "", className: controlType === "Window" ? "W" : "P", ...extra });
    const root = { nodeId: "r1", hasChildren: true, info: info("Window", "App") };
    const route = [
      { controlType: "Window", automationId: "", name: "App", className: "W" },
      { controlType: "Pane", automationId: "ed", name: "Editor", className: "P", index: 1 },
      { controlType: "Button", automationId: "", name: "Save", className: "P", index: 0 },
    ];
    it.each([false, true])("updates the Properties view after selected-object recovery (failure: %s)", async (fail) => {
      mocks.request.mockImplementation(async (method: string, params?: { nodeId?: string }) => {
        if (method === "inspect.refresh") {
          if (fail) throw new Error("server unavailable");
          return { nodes: [{ ...root, nodeId: "fresh-root" }], status: { running: true, pids: [1] } };
        }
        if (method === "inspect.children") return params?.nodeId === "fresh-root"
          ? [{ nodeId: "other", hasChildren: false, info: info("Pane") }, { nodeId: "fresh-editor", hasChildren: true, info: info("Pane", "Editor", { automationId: "ed" }) }]
          : [{ nodeId: "wpf:fresh-save", hasChildren: false, info: info("Button", "Save") }];
        if (method === "inspect.properties") {
          if (params?.nodeId === "wpf:old-save") throw Object.assign(new Error("session ended"), { data: { code: "sessionStale" } });
          return { source: "wpf", info: info("Button", "Save"), properties: {}, ancestors: [] };
        }
        if (method === "inspect.definitions") return { definitions: [], errors: [], pageCount: 0 };
        return {};
      });
      const fixture = await create();
      const propertiesMessages: Array<{ type: string; [key: string]: unknown }> = [];
      let propertiesReceive: (value: unknown) => void = () => {};
      const propertiesView = { visible: true, webview: {
        html: "", options: {}, cspSource: "source", asWebviewUri: (uri: unknown) => uri,
        postMessage: (message: { type: string }) => { propertiesMessages.push(message); return Promise.resolve(true); },
        onDidReceiveMessage: (callback: typeof propertiesReceive) => { propertiesReceive = callback; return { dispose() {} }; },
      }, onDidChangeVisibility: () => ({ dispose() {} }), onDidDispose: () => ({ dispose() {} }) };
      const registration = mocks.providerRegistrations.find(([id]) => id === "wintestkit.properties")!;
      await (registration[1] as vscode.WebviewViewProvider).resolveWebviewView(propertiesView as unknown as vscode.WebviewView, {} as never, {} as never);
      propertiesReceive({ type: "propertiesReady" });
      fixture.receive({ type: "select", nodeId: "wpf:old-save", path: route });
      if (fail) await vi.waitFor(() => expect(propertiesMessages).toContainEqual(expect.objectContaining({ type: "error", message: expect.stringContaining("server unavailable") })));
      else await vi.waitFor(() => expect(propertiesMessages).toContainEqual(expect.objectContaining({ type: "selected", nodeId: "wpf:fresh-save" })));
      expect(propertiesMessages).toContainEqual(expect.objectContaining({ type: "roots" }));
      fixture.provider.dispose();
    });
    it.each([false, true])("reports stale preview recovery (refresh failure: %s)", async (fail) => {
      let previewCalls = 0;
      let refreshCalls = 0;
      const stale = Object.assign(new Error("session ended"), { data: { code: "sessionStale" } });
      mocks.request.mockImplementation(async (method: string, params?: { nodeId?: string }) => {
        if (method === "inspect.refresh") {
          refreshCalls++;
          if (fail) throw new Error("server unavailable");
          return { nodes: [{ ...root, nodeId: "fresh-root" }], status: { running: true, pids: [1] } };
        }
        if (method === "inspect.children") return params?.nodeId === "fresh-root"
          ? [{ nodeId: "fresh-editor", hasChildren: true, info: info("Pane", "Editor", { automationId: "ed" }) }, { nodeId: "fresh-editor", hasChildren: true, info: info("Pane", "Editor", { automationId: "ed" }) }]
          : [{ nodeId: "wpf:fresh-save", hasChildren: false, info: info("Button", "Save") }];
        if (method === "inspect.properties") return { source: "wpf", info: info("Button", "Save"), properties: {}, ancestors: [] };
        if (method === "inspect.preview") { if (++previewCalls === 1) throw stale; return { reason: "New capture" }; }
        if (method === "inspect.definitions") return { definitions: [], errors: [], pageCount: 0 };
        return {};
      });
      const fixture = await create();
      const properties = await openProperties();
      fixture.receive({ type: "select", nodeId: "wpf:old-save", path: route });
      await vi.waitFor(() => expect(properties.sent).toContainEqual(expect.objectContaining({ type: "objectPreview", nodeId: "wpf:old-save", reason: "No preview: the connection to the app ended. Spy is reconnecting." })));
      if (fail) {
        await vi.waitFor(() => expect(fixture.sent).toContainEqual(expect.objectContaining({ type: "error", message: expect.stringContaining("server unavailable") })));
      } else {
        await vi.waitFor(() => expect(properties.sent).toContainEqual(expect.objectContaining({ type: "objectPreview", nodeId: "wpf:fresh-save", reason: "New capture" })));
        expect(fixture.sent).toContainEqual({ type: "selectionRestored", nodeId: "wpf:fresh-save" });
      }
      expect(refreshCalls).toBe(1);
      fixture.provider.dispose();
    });
    /** A server whose tree is rebuilt with new node ids on every call, as after a restart. */
    const serve = (options: { editor?: boolean; branch?: boolean; generation?: () => number } = {}) => {
      const { editor = true, branch = false, generation = () => 1 } = options;
      const id = (name: string) => name + generation();
      mocks.request.mockImplementation((method: string, params?: { nodeId?: string }) => {
        if (method === "inspect.refresh")
          return Promise.resolve({ nodes: [{ ...root, nodeId: id("r") }], status: { running: true, pids: [1] } });
        if (method === "inspect.children") {
          if (params?.nodeId === id("r"))
            return Promise.resolve([
              { nodeId: id("a"), hasChildren: branch, info: info("Pane") },
              ...(editor ? [{ nodeId: id("ed"), hasChildren: true, info: info("Pane", "Editor", { automationId: "ed" }) }] : []),
            ]);
          if (params?.nodeId === id("ed"))
            return Promise.resolve([{ nodeId: id("save"), hasChildren: false, info: info("Button", "Save") }]);
          return Promise.resolve([]);
        }
        if (method === "inspect.properties")
          return Promise.resolve({ info: info("Button", "Save"), properties: {}, ancestors: [] });
        return Promise.resolve(undefined);
      });
    };
    const selected = (fixture: Awaited<ReturnType<typeof create>>) =>
      fixture.sent.filter((message) => message.type === "selected").map((message) => message.nodeId);
    const memento = (initial: Record<string, unknown> = {}) => {
      const store = new Map<string, unknown>(Object.entries(initial));
      return {
        store,
        get: (key: string) => store.get(key),
        update: vi.fn((key: string, value: unknown) => { store.set(key, value); return Promise.resolve(); }),
      };
    };
    const selectSave = (fixture: Awaited<ReturnType<typeof create>>) => {
      fixture.receive({ type: "select", nodeId: "save1", path: route });
      return vi.waitFor(() => expect(selected(fixture)).toEqual(["save1"]));
    };

    it("keeps the selected properties during test resume recovery", async () => {
      serve();
      const fixture = await create();
      await selectSave(fixture);
      const host = fixture.provider as unknown as { testPause: unknown; recoverStale(): Promise<void> };
      host.testPause = { count: 0 };
      const start = fixture.sent.length;
      await host.recoverStale();
      expect(fixture.sent.slice(start)).toContainEqual(expect.objectContaining({ type: "roots", keep: true }));
      expect(fixture.sent.slice(start)).toContainEqual({ type: "selectionPending", nodeId: "save1", keep: true });
      fixture.provider.dispose();
    });

    it("keeps the restored selection when recovery assigns new node ids", async () => {
      let generation = 1;
      serve({ generation: () => generation });
      const fixture = await create();
      await selectSave(fixture);
      generation = 2;
      const host = fixture.provider as unknown as { testPause: unknown; recoverStale(): Promise<void> };
      host.testPause = { count: 0 };
      const start = fixture.sent.length;
      await host.recoverStale();
      expect(fixture.sent.slice(start)).toContainEqual({ type: "selectionPending", nodeId: "save2", previousNodeId: "save1", keep: true });
      fixture.provider.dispose();
    });

    it("rebuilds expanded paths and restores the selection after a stale session", async () => {
      let generation = 1;
      serve({ branch: true, generation: () => generation });
      const fixture = await create();
      await selectSave(fixture);
      fixture.receive({ type: "expandedPaths", paths: [[route[0]], route.slice(0, 2), [route[0], { controlType: "Pane", automationId: "", name: "", className: "P", index: 0 }]] });
      generation = 2;
      await (fixture.provider as unknown as { recoverStale(): Promise<void> }).recoverStale();
      expect(fixture.sent).toContainEqual(expect.objectContaining({ type: "children", nodeId: "r2", expanded: true }));
      expect(fixture.sent).toContainEqual(expect.objectContaining({ type: "children", nodeId: "ed2", expanded: true }));
      expect(fixture.sent).toContainEqual(expect.objectContaining({ type: "children", nodeId: "a2", expanded: true }));
      expect(fixture.sent).toContainEqual({ type: "selectionRestored", nodeId: "save2" });
      fixture.provider.dispose();
    });

    it("keeps the inspector session when recovery follows a fresh Attach, and drops it for a stale one", async () => {
      serve();
      const fixture = await create();
      await selectSave(fixture);
      const host = fixture.provider as unknown as { managedInspector: { invalidate(): void }; recoverStale(process?: unknown, keepSession?: boolean): Promise<void> };
      const invalidate = vi.spyOn(host.managedInspector, "invalidate");
      await host.recoverStale(undefined, true);
      expect(invalidate).not.toHaveBeenCalled();
      expect(fixture.sent).toContainEqual({ type: "selectionRestored", nodeId: "save1" });
      await host.recoverStale();
      expect(invalidate).toHaveBeenCalledTimes(1);
      fixture.provider.dispose();
    });

    it("selects the closest surviving ancestor during stale recovery", async () => {
      serve();
      const fixture = await create();
      await selectSave(fixture);
      serve({ editor: false });
      await (fixture.provider as unknown as { recoverStale(): Promise<void> }).recoverStale();
      expect(fixture.sent).toContainEqual({ type: "selectionRestored", nodeId: "r1" });
      expect(mocks.warning).toHaveBeenCalledWith(expect.stringContaining("closest surviving ancestor"));
      fixture.provider.dispose();
    });

    it("restores a selection through its process segment", async () => {
      serve();
      const fixture = await create();
      const process = { controlType: "Process", automationId: "process:unknown", name: "unknown", className: "" };
      fixture.receive({ type: "select", nodeId: "save1", path: [process, ...route] });
      await vi.waitFor(() => expect(selected(fixture)).toEqual(["save1"]));
      fixture.receive({ type: "expandedPaths", paths: [[process, route[0]]] });
      await fixture.provider.refresh();
      await vi.waitFor(() => expect(selected(fixture)).toEqual(["save1", "save1"]));
      expect(fixture.sent).toContainEqual({ type: "selectionRestored", nodeId: "save1" });
      expect(mocks.request.mock.calls.some(([method, params]) => method === "inspect.children" && String(params?.nodeId).startsWith("process:"))).toBe(false);
      fixture.provider.dispose();
    });

    it("selects the same object again after a reload, opening the tree down to it", async () => {
      serve();
      const fixture = await create();
      await selectSave(fixture);
      await fixture.provider.refresh();
      await vi.waitFor(() => expect(selected(fixture)).toEqual(["save1", "save1"]));
      const opened = fixture.sent.filter((message) => message.type === "children" && message.expanded).map((message) => message.nodeId);
      expect(opened).toEqual(["r1", "ed1"]);
      expect(fixture.sent).toContainEqual({ type: "selectionRestored", nodeId: "save1" });
      expect(mocks.warning).not.toHaveBeenCalled();
      fixture.provider.dispose();
    });

    it("covers the tree while it opens the way to the last selection, and scrolls there as the cover lifts", async () => {
      serve();
      const fixture = await create(undefined, undefined, memento({ "wintestkit.spy.selection": { demo: route } }));
      await fixture.provider.refresh();
      await vi.waitFor(() => expect(selected(fixture)).toEqual(["save1"]));
      const tasks = fixture.sent.filter((message) => message.type === "progress" && message.target === "tree");
      const reopening = tasks.filter((message) => message.title === "Reopening your last selection");
      expect(reopening[0]).toMatchObject({ completed: 0, total: 2, done: false });
      expect(new Set(reopening.map((message) => message.phase))).toEqual(new Set(["", 'Opening Window "App"', "Opening Pane \"Editor\""]));
      expect(reopening.at(-1)).toMatchObject({ completed: 2, total: 2, done: true, failed: false });
      // It starts before the first load ends, so the tree is never uncovered in between.
      expect(tasks.indexOf(reopening[0])).toBeLessThan(tasks.findIndex((message) => message.title === "Loading objects" && message.done));
      const at = (type: string) => fixture.sent.findIndex((message) => message.type === type);
      expect(at("selectionPending")).toBeGreaterThan(fixture.sent.indexOf(reopening.at(-1)!));
      expect(at("selectionRestored")).toBeGreaterThan(at("selectionPending"));
      expect(at("selectionRestored")).toBeLessThan(at("selected"));
      fixture.provider.dispose();
    });

    it("doesn't cover the tree when there is nothing to open", async () => {
      serve();
      for (const saved of [[route[0]], [{ ...route[0], name: "Closed", automationId: "closed", className: "Gone", controlType: "Pane" }, route[1]]]) {
        const fixture = await create(undefined, undefined, memento({ "wintestkit.spy.selection": { demo: saved } }));
        await fixture.provider.refresh();
        await new Promise((resolve) => setTimeout(resolve, 30));
        expect(fixture.sent.some((message) => message.title === "Reopening your last selection")).toBe(false);
        fixture.provider.dispose();
      }
    });

    it("uncovers the tree without calling it failed when a level can't be read", async () => {
      serve();
      const answer = mocks.request.getMockImplementation()!;
      mocks.request.mockImplementation((method: string, params?: { nodeId?: string }) =>
        method === "inspect.children" && params?.nodeId === "ed1" ? Promise.reject(new Error("no answer")) : answer(method, params));
      const fixture = await create(undefined, undefined, memento({ "wintestkit.spy.selection": { demo: route } }));
      await fixture.provider.refresh();
      await vi.waitFor(() => expect(fixture.sent).toContainEqual(expect.objectContaining({ title: "Reopening your last selection", done: true, failed: false })));
      expect(selected(fixture)).toEqual([]);
      fixture.provider.dispose();
    });

    it("counts what is connected to each process and says when that changes", async () => {
      serve();
      const answer = mocks.request.getMockImplementation()!;
      let count = 1;
      mocks.request.mockImplementation((method: string, params?: { processIds?: number[] }) =>
        method === "inspect.sessions"
          ? Promise.resolve({ sessions: count ? [{ processId: params!.processIds![0], count, limit: 4 }] : [] })
          : method === "inspect.refresh"
            ? Promise.resolve({ nodes: [{ ...root, info: { ...root.info, processId: 42 } }], status: { running: true, pids: [42] } })
            : answer(method, params));
      const client = { request: mocks.request, onNotification: () => ({ dispose() {} }) };
      const fixture = await create(() => Promise.resolve({ client, initialized: { config: {}, capabilities: { managedInspector: false, inspectorSessions: true } } }));
      const changed = vi.fn();
      fixture.provider.onSessionsChanged = changed;
      const counts = () => fixture.sent.filter((message) => message.type === "inspectorUse").map((message) => message.processes);
      await fixture.provider.refresh();
      await vi.waitFor(() => expect(counts()).toEqual([{ 42: expect.objectContaining({ text: "1/4" }) }]));
      const host = fixture.provider as unknown as { countSessions(): Promise<void> };
      await host.countSessions();
      expect(counts()).toHaveLength(1); // the same number is not sent again
      count = 0;
      await host.countSessions();
      expect(counts().at(-1)).toEqual({});
      expect(changed).toHaveBeenCalledTimes(2);
      fixture.provider.dispose();
    });

    it("finds it under the new node ids after a server restart", async () => {
      let generation = 1;
      serve({ generation: () => generation });
      const fixture = await create();
      await selectSave(fixture);
      generation = 2; // the restarted server numbers everything afresh
      serve({ generation: () => generation });
      await fixture.provider.refresh();
      await vi.waitFor(() => expect(selected(fixture)).toEqual(["save1", "save2"]));
      expect(mocks.warning).not.toHaveBeenCalled();
      fixture.provider.dispose();
    });

    it("says so in a VS Code notification when it is gone, once, and selects nothing", async () => {
      serve();
      const fixture = await create();
      await selectSave(fixture);
      serve({ editor: false });
      await fixture.provider.refresh();
      await vi.waitFor(() => expect(mocks.warning).toHaveBeenCalledOnce());
      expect(mocks.warning.mock.calls[0][0]).toContain('Button "Save"');
      expect(mocks.warning.mock.calls[0][0]).toContain("could not find");
      expect(selected(fixture)).toEqual(["save1"]); // nothing new was selected
      await fixture.provider.refresh();
      await new Promise((resolve) => setTimeout(resolve, 30));
      expect(mocks.warning).toHaveBeenCalledOnce(); // it has been forgotten, so it is not repeated
      fixture.provider.dispose();
    });

    it("reports a window that has closed", async () => {
      serve();
      const fixture = await create();
      await selectSave(fixture);
      mocks.request.mockImplementation((method: string) =>
        Promise.resolve(method === "inspect.refresh" ? { nodes: [], status: { running: false, pids: [] } } : []));
      await fixture.provider.refresh();
      await vi.waitFor(() => expect(mocks.warning).toHaveBeenCalledOnce());
      fixture.provider.dispose();
    });

    it("remembers the selection in the workspace, so a VS Code reload keeps it too", async () => {
      serve();
      const first = memento();
      const before = await create(undefined, undefined, first);
      await selectSave(before);
      expect(first.update).toHaveBeenCalled();
      expect(first.store.get("wintestkit.spy.selection")).toEqual({ demo: route });
      before.provider.dispose();
      // a new window: nothing selected yet, but the workspace remembers
      mocks.request.mockClear();
      serve();
      const after = await create(undefined, undefined, first);
      await after.provider.refresh();
      await vi.waitFor(() => expect(selected(after)).toEqual(["save1"]));
      after.provider.dispose();
    });

    it("ignores a damaged or foreign saved selection", async () => {
      serve();
      const store = memento({ "wintestkit.spy.selection": { demo: [{ controlType: 5 }], other: route } });
      const fixture = await create(undefined, undefined, store);
      await fixture.provider.refresh();
      await new Promise((resolve) => setTimeout(resolve, 30));
      expect(selected(fixture)).toEqual([]);
      expect(mocks.warning).not.toHaveBeenCalled();
      fixture.provider.dispose();
    });

    it("keeps a different object the user selects after the restore", async () => {
      serve();
      const fixture = await create();
      await selectSave(fixture);
      fixture.receive({ type: "select", nodeId: "a1", path: [route[0], { controlType: "Pane", automationId: "", name: "", className: "P", index: 0 }] });
      await vi.waitFor(() => expect(selected(fixture)).toEqual(["save1", "a1"]));
      await fixture.provider.refresh();
      await vi.waitFor(() => expect(selected(fixture)).toEqual(["save1", "a1", "a1"]));
      fixture.provider.dispose();
    });

    it("keeps the selected object when Show Other Apps is toggled and its process is still listed", async () => {
      serve();
      const fixture = await create();
      await selectSave(fixture);
      fixture.receive({ type: "showOtherApps", enabled: false });
      await vi.waitFor(() => expect(selected(fixture)).toEqual(["save1", "save1"]));
      expect(mocks.warning).not.toHaveBeenCalled();
      await fixture.provider.refresh(); // an in-place refresh does not reload selection details
      expect(selected(fixture)).toEqual(["save1", "save1"]);
      expect(fixture.sent).toContainEqual(expect.objectContaining({ type: "rootsDiff" }));
      fixture.provider.dispose();
    });

    it("drops the selection silently when toggling Show Other Apps removes its process", async () => {
      serve();
      const fixture = await create();
      const other = { controlType: "Process", automationId: "process:elsewhere", name: "elsewhere", className: "" };
      fixture.receive({ type: "select", nodeId: "save1", path: [other, ...route] });
      await vi.waitFor(() => expect(selected(fixture)).toEqual(["save1"]));
      fixture.receive({ type: "showOtherApps", enabled: false });
      await vi.waitFor(() => expect(mocks.request.mock.calls.filter(([method]) => method === "inspect.refresh")).toHaveLength(1));
      await new Promise((resolve) => setTimeout(resolve, 30));
      expect(selected(fixture)).toEqual(["save1"]);
      expect(mocks.warning).not.toHaveBeenCalled();
      fixture.provider.dispose();
    });

    it("does nothing when nothing was selected", async () => {
      serve();
      const fixture = await create();
      await fixture.provider.refresh();
      await new Promise((resolve) => setTimeout(resolve, 30));
      expect(selected(fixture)).toEqual([]);
      expect(mocks.warning).not.toHaveBeenCalled();
      expect(mocks.request.mock.calls.some(([method]) => method === "inspect.children")).toBe(false);
      fixture.provider.dispose();
    });

    it("rejects a malformed route from the webview", async () => {
      serve();
      const fixture = await create();
      fixture.receive({ type: "select", nodeId: "save1", path: [{ controlType: 5 }] });
      await vi.waitFor(() => expect(selected(fixture)).toEqual(["save1"])); // still selects
      await fixture.provider.refresh();
      await new Promise((resolve) => setTimeout(resolve, 30));
      expect(selected(fixture)).toEqual(["save1"]); // but nothing was remembered
      fixture.provider.dispose();
    });
  });

  describe("Basic view rows", () => {
    const properties = () =>
      Promise.resolve({ info: { name: "Save", controlType: "Button" }, properties: {}, ancestors: [] });
    // The basic read; the full read that follows every selection is covered where it is specified.
    const propertyRequests = () =>
      mocks.request.mock.calls.filter(([method, params]) => method === "inspect.properties" && !params.full).map(([, params]) => params);
    const lastState = (fixture: Awaited<ReturnType<typeof create>>) =>
      fixture.sent.filter((message) => message.type === "state").at(-1);
    const wait = () => new Promise((resolve) => setTimeout(resolve, 30));

    it("keeps the list in the user's settings and tells the panel, ignoring entries that are not keys, with the default to reset to", async () => {
      mocks.basicProperties = ["Standard/Enabled", "bad", "Standard/Enabled", "UI Automation/HelpText", 5, "Other/X", "Standard/"];
      const fixture = await create();
      fixture.receive({ type: "ready" });
      await vi.waitFor(() => expect(lastState(fixture)).toMatchObject({ basicProperties: ["Standard/Enabled", "UI Automation/HelpText"], basicDefaults: [...DEFAULT_BASIC_PROPERTIES] }));
      expect(lastState(fixture)).not.toHaveProperty("shownProperties");
      fixture.provider.dispose();
    });

    it("treats a setting that is not a list as empty", async () => {
      mocks.basicProperties = "Standard/Enabled";
      const fixture = await create();
      fixture.receive({ type: "ready" });
      await vi.waitFor(() => expect(lastState(fixture)).toMatchObject({ basicProperties: [] }));
      fixture.provider.dispose();
    });

    it("asks the server to read the pinned UI Automation properties with every selection", async () => {
      mocks.basicProperties = ["Standard/Label", "UI Automation/HelpText", "UI Automation/Orientation", "UI Automation/not a name", ".NET/Content"];
      mocks.request.mockImplementation((method: string) => method === "inspect.properties" ? properties() : Promise.resolve(undefined));
      const fixture = await create();
      fixture.receive({ type: "select", nodeId: "control" });
      await vi.waitFor(() => expect(propertyRequests()).toEqual([{ nodeId: "control", include: ["HelpText", "Orientation"] }]));
      fixture.provider.dispose();
    });

    it("sends no extra names when no UI Automation row is pinned, as with the default list", async () => {
      mocks.request.mockImplementation((method: string) => method === "inspect.properties" ? properties() : Promise.resolve(undefined));
      const fixture = await create();
      fixture.receive({ type: "select", nodeId: "control" });
      await vi.waitFor(() => expect(propertyRequests()).toEqual([{ nodeId: "control" }]));
      fixture.provider.dispose();
    });

    it("reads them for a picked object too", async () => {
      mocks.basicProperties = ["UI Automation/HelpText"];
      mocks.request.mockImplementation((method: string) => {
        if (method === "inspect.properties") return Promise.resolve({ info: { controlType: "Button", name: "Save" }, properties: {}, ancestors: [] });
        if (method === "inspect.roots") return Promise.resolve([]);
        return Promise.resolve(undefined);
      });
      const fixture = await create();
      fixture.receive({ type: "pick" });
      await vi.waitFor(() => expect(latestSession()).toBeTypeOf("string"));
      mocks.notifications.get("spy.picked")?.({ sessionId: latestSession(), node: { nodeId: "picked", info: { controlType: "Button", name: "Save" } } });
      await vi.waitFor(() => expect(propertyRequests()).toEqual([{ nodeId: "picked", includeAncestors: true, include: ["HelpText"] }]));
      fixture.provider.dispose();
    });

    it("pins and unpins in the user settings, never a project's, built-in rows included", async () => {
      const fixture = await create();
      fixture.receive({ type: "basicProperty", key: "UI Automation/HelpText", pinned: true });
      await vi.waitFor(() => expect(mocks.updateConfig).toHaveBeenCalledWith("spy.basicProperties", [...DEFAULT_BASIC_PROPERTIES, "UI Automation/HelpText"]));
      fixture.receive({ type: "basicProperty", key: "Standard/Enabled", pinned: false });
      await vi.waitFor(() => expect(mocks.updateConfig).toHaveBeenCalledWith("spy.basicProperties", DEFAULT_BASIC_PROPERTIES.filter((key) => key !== "Standard/Enabled").concat("UI Automation/HelpText")));
      await vi.waitFor(() => expect(lastState(fixture)?.basicProperties).not.toContain("Standard/Enabled"));
      expect(lastState(fixture)?.basicProperties).toContain("UI Automation/HelpText");
      expect(mocks.updateConfig.mock.calls.every(([, , target]) => target === undefined)).toBe(true);
      fixture.provider.dispose();
    });

    it("applies quick changes one after another, so none is lost", async () => {
      mocks.basicProperties = [];
      const fixture = await create();
      for (const key of ["Standard/Label", "Extended/AutomationId", ".NET/Content"]) fixture.receive({ type: "basicProperty", key, pinned: true });
      await vi.waitFor(() => expect(mocks.basicProperties).toEqual(["Standard/Label", "Extended/AutomationId", ".NET/Content"]));
      fixture.provider.dispose();
    });

    it("changes nothing when the row is already pinned or already absent", async () => {
      mocks.basicProperties = ["Standard/Label"];
      const fixture = await create();
      fixture.receive({ type: "basicProperty", key: "Standard/Label", pinned: true });
      fixture.receive({ type: "basicProperty", key: "Standard/Other", pinned: false });
      await wait();
      expect(mocks.updateConfig).not.toHaveBeenCalled();
      fixture.provider.dispose();
    });

    it("never holds more than 256 rows, and tells the panel when it refuses", async () => {
      mocks.basicProperties = Array.from({ length: 256 }, (_, index) => "Standard/P" + index);
      const fixture = await create();
      fixture.receive({ type: "ready" });
      await vi.waitFor(() => expect(lastState(fixture)).toBeDefined());
      const states = fixture.sent.filter((message) => message.type === "state").length;
      fixture.receive({ type: "basicProperty", key: "Standard/OneMore", pinned: true });
      await vi.waitFor(() => expect(fixture.sent.some((message) => message.type === "error")).toBe(true));
      expect(mocks.updateConfig).not.toHaveBeenCalled();
      expect(fixture.sent.find((message) => message.type === "error")).toMatchObject({ message: expect.stringContaining("At most 256") });
      expect(fixture.sent.filter((message) => message.type === "state").length).toBeGreaterThan(states);
      expect(lastState(fixture)?.basicProperties).not.toContain("Standard/OneMore");
      fixture.provider.dispose();
    });

    it("ignores a request whose key is not a Basic row key, and the old pin request", async () => {
      const fixture = await create();
      fixture.receive({ type: "basicProperty", key: "not a key", pinned: true });
      fixture.receive({ type: "pinProperty", name: "HelpText", pinned: true });
      await wait();
      expect(mocks.updateConfig).not.toHaveBeenCalled();
      fixture.provider.dispose();
    });

    it("resets by dropping the user's list, from the panel and from the command", async () => {
      mocks.basicProperties = ["Standard/Label"];
      const fixture = await create();
      fixture.receive({ type: "resetBasicProperties" });
      await vi.waitFor(() => expect(mocks.updateConfig).toHaveBeenCalledWith("spy.basicProperties", undefined));
      await vi.waitFor(() => expect(lastState(fixture)).toMatchObject({ basicProperties: [...DEFAULT_BASIC_PROPERTIES] }));
      mocks.basicProperties = ["Standard/Label"];
      mocks.updateConfig.mockClear();
      await mocks.commands.get("wintestkit.spy.resetBasicProperties")?.();
      expect(mocks.updateConfig).toHaveBeenCalledWith("spy.basicProperties", undefined);
      expect(mocks.basicProperties).toEqual([...DEFAULT_BASIC_PROPERTIES]);
      fixture.provider.dispose();
    });

    it("tells the panel when the setting changes elsewhere", async () => {
      const fixture = await create();
      fixture.receive({ type: "ready" });
      await vi.waitFor(() => expect(lastState(fixture)).toMatchObject({ basicProperties: [...DEFAULT_BASIC_PROPERTIES] }));
      mocks.basicProperties = ["Standard/Width"];
      for (const listener of mocks.configListeners)
        listener({ affectsConfiguration: (key) => key === "spy.basicProperties" });
      expect(lastState(fixture)).toMatchObject({ basicProperties: ["Standard/Width"] });
      fixture.provider.dispose();
    });


  });

  describe("the split between the tree and the selected object", () => {
    const workspace = () => {
      const store = new Map<string, unknown>();
      const update = vi.fn((key: string, value: unknown) => { if (value === undefined) store.delete(key); else store.set(key, value); return Promise.resolve(); });
      return { store, update, memory: { get: (key: string) => store.get(key), update } };
    };
    const lastState = (fixture: Awaited<ReturnType<typeof create>>) =>
      fixture.sent.filter((message) => message.type === "state").at(-1);

    it("keeps the width the panel reports in the workspace's state and sends it back with the state", async () => {
      const { store, memory } = workspace();
      const fixture = await create(undefined, undefined, memory);
      fixture.receive({ type: "ready" });
      await vi.waitFor(() => expect(lastState(fixture)).toBeDefined());
      expect(lastState(fixture)).not.toHaveProperty("treeWidth");
      fixture.receive({ type: "treeWidth", width: 512.4 });
      await vi.waitFor(() => expect([...store.values()]).toEqual([512]));
      expect([...store.keys()]).toEqual(["wintestkit.spy.treeWidth"]);
      fixture.provider.dispose();
      // A new session in the same workspace gets it with its first state.
      const again = await create(undefined, undefined, memory);
      again.receive({ type: "ready" });
      await vi.waitFor(() => expect(lastState(again)).toMatchObject({ treeWidth: 512 }));
      again.provider.dispose();
    });

    it("forgets it when the panel returns to the default split", async () => {
      const { store, memory } = workspace();
      store.set("wintestkit.spy.treeWidth", 480);
      const fixture = await create(undefined, undefined, memory);
      fixture.receive({ type: "ready" });
      await vi.waitFor(() => expect(lastState(fixture)).toMatchObject({ treeWidth: 480 }));
      fixture.receive({ type: "treeWidth", width: null });
      await vi.waitFor(() => expect(store.size).toBe(0));
      fixture.provider.dispose();
    });

    it("ignores a stored width that is not a sensible number, and a request for one", async () => {
      const { store, update, memory } = workspace();
      store.set("wintestkit.spy.treeWidth", "wide");
      const fixture = await create(undefined, undefined, memory);
      fixture.receive({ type: "ready" });
      await vi.waitFor(() => expect(lastState(fixture)).toBeDefined());
      expect(lastState(fixture)).not.toHaveProperty("treeWidth");
      for (const width of [10, 99999, "400", NaN]) fixture.receive({ type: "treeWidth", width });
      await new Promise((resolve) => setTimeout(resolve, 30));
      expect(update).not.toHaveBeenCalled();
      fixture.provider.dispose();
    });
  });

  describe("opening a preview in the image viewer", () => {
    const url = "data:image/webp;base64,UklGRhoAAABXRUJQVlA4TA0AAAAvAAAAEAcQERGIiP4HAA==";
    it("hands the chosen live image to the viewer", async () => {
      mocks.showPreview.mockClear();
      const fixture = await create();
      fixture.receive({ type: "openPreview", view: "window", dataUrl: url });
      await vi.waitFor(() => expect(mocks.showPreview).toHaveBeenCalledWith("window", url));
      fixture.provider.dispose();
      expect(mocks.disposeViewer).toHaveBeenCalled();
    });
    it("reports a viewer failure in the panel", async () => {
      mocks.showPreview.mockRejectedValueOnce(new Error("disk full"));
      const fixture = await create();
      fixture.receive({ type: "openPreview", view: "element", dataUrl: url });
      await vi.waitFor(() => expect(fixture.sent).toContainEqual({ type: "error", message: "disk full" }));
      fixture.provider.dispose();
    });
    it.each([
      { view: "other", dataUrl: url },
      { view: "element", dataUrl: "https://example.test/a.webp" },
      { view: "element", dataUrl: 5 },
      { view: "element", dataUrl: url + "x".repeat(30_000_000) },
    ])("ignores a malformed request %#", async (request) => {
      mocks.showPreview.mockClear();
      const fixture = await create();
      fixture.receive({ type: "openPreview", ...request });
      await new Promise((resolve) => setTimeout(resolve, 20));
      expect(mocks.showPreview).not.toHaveBeenCalled();
      fixture.provider.dispose();
    });
  });

  describe("live object preview", () => {
    const webp = "UklGRhoAAABXRUJQVlA4TA0AAAAvAAAAEAcQERGIiP4HAA==";
    it.each(["element", "context"])("renders the %s preview as a live capture", (mode) => {
      const script = readFileSync("media/spy/spy.js", "utf8");
      const start = script.indexOf("  const webpUrl = (value) =>");
      const stop = script.indexOf("  const loadingPreview = () =>");
      expect(start).toBeGreaterThan(0);
      expect(stop).toBeGreaterThan(start);
      const image = { src: "", hidden: true, alt: "" };
      const status = { textContent: "" };
      const context = {
        previewMode: mode,
        selectionKind: () => "element",
        previewImages: undefined as unknown,
        preview: {
          elementDataUrl: "data:image/webp;base64," + webp,
          windowDataUrl: "data:image/webp;base64,AAAA",
          capturedAt: "2026-01-01T00:00:00Z",
        },
        element: (id: string) => id === "object-preview-image" ? image
          : id === "object-preview-status" ? status : { setAttribute: vi.fn() },
      };
      runInNewContext(script.slice(start, stop) + "\nrenderObjectPreview(preview);", context);
      expect(image.src).toBe(mode === "context" ? context.preview.windowDataUrl : context.preview.elementDataUrl);
      expect(image.hidden).toBe(false);
      expect(status.textContent).toBe(mode === "context" ? "The object is outlined in the highlight color." : "");
      expect(context.previewImages).not.toHaveProperty("capturedAt");
    });
    const select = async (preview: () => Promise<unknown>) => {
      mocks.request.mockImplementation((method: string) =>
        method === "inspect.preview" ? preview() : Promise.resolve(method === "inspect.properties"
          ? { info: {}, properties: {}, ancestors: [] } : method === "suggest.locator"
            ? { helpers: [], code: "Element()" } : method === "inspect.definitions"
              ? { definitions: [], errors: [], pageCount: 1, appRunning: true } : undefined));
      const fixture = await create();
      const properties = await openProperties();
      fixture.receive({ type: "select", nodeId: "control" });
      await vi.waitFor(() => expect(properties.sent.some((message) => message.type === "objectPreview")).toBe(true));
      return { ...fixture, properties };
    };
    // The server's reason is passed through as text whatever the kind of object; one object kind is enough.
    it.each([
      ["process:1234", "The process has no visible top-level window to capture."],
    ])("shows the server's reason for %s: %s", async (nodeId, reason) => {
      mocks.request.mockImplementation((method: string) =>
        method === "inspect.preview" ? Promise.resolve({ reason }) : Promise.resolve(method === "inspect.properties"
          ? { info: {}, properties: {}, ancestors: [] } : method === "inspect.definitions"
            ? { definitions: [], errors: [], pageCount: 1, appRunning: true } : undefined));
      const fixture = await create();
      const properties = await openProperties();
      fixture.receive({ type: "select", nodeId });
      await vi.waitFor(() => expect(properties.sent).toContainEqual({ type: "objectPreview", nodeId, reason }));
      expect(mocks.request).toHaveBeenCalledWith("inspect.preview", { nodeId });
      expect(properties.sent.some((message) => message.type === "objectPreview" && message.preview)).toBe(false);
    });
    it("ends the preview when the selected element disappears before properties load", async () => {
      mocks.request.mockImplementation((method: string) => method === "inspect.properties"
        ? Promise.reject(new RpcError(-32005, "gone")) : Promise.resolve(undefined));
      const fixture = await create();
      const properties = await openProperties();
      fixture.receive({ type: "select", nodeId: "control" });
      await vi.waitFor(() => expect(properties.sent).toContainEqual({ type: "objectPreview", nodeId: "control", reason: "No preview: this element is gone. Refresh Spy or pick it again." }));
      expect(mocks.request.mock.calls.some(([method]) => method === "inspect.preview")).toBe(false);
      await vi.waitFor(() => expect(properties.sent).toContainEqual(expect.objectContaining({
        type: "error", message: "This element is gone (its window may have closed).",
        failure: expect.objectContaining({ actions: ["refresh", "pickAgain"], nextStep: "Refresh the Spy tree or pick the element again." }),
      })));
    });
    it("says when the tree can't be read", async () => {
      mocks.request.mockImplementation((method: string) => method === "inspect.roots" || method === "inspect.refresh"
        ? Promise.reject(new RpcError(-32603, "refused")) : Promise.resolve(undefined));
      const fixture = await create();
      fixture.receive({ type: "refresh" });
      await vi.waitFor(() => expect(fixture.sent).toContainEqual(expect.objectContaining({
        type: "error", failure: expect.objectContaining({
          message: "refused", title: "Could not load the Spy tree.", nextStep: "Try again or open Details.", actions: ["retry", "details"],
        }),
      })));
    });
    it("explains a failed process or window capture instead of showing nothing", async () => {
      mocks.request.mockImplementation((method: string) =>
        method === "inspect.preview" ? Promise.reject(new Error("device lost")) : Promise.resolve(undefined));
      const fixture = await create();
      const properties = await openProperties();
      fixture.receive({ type: "select", nodeId: "process:1234" });
      await vi.waitFor(() => expect(properties.sent).toContainEqual(expect.objectContaining({
        type: "objectPreview", nodeId: "process:1234", reason: "No preview: the window couldn't be captured. Check that it's visible and try again.\nDetails: device lost",
      })));
    });
    it("routes only the current capture to the sidebar and replays it after reopening", async () => {
      const pending: Array<(value: unknown) => void> = [];
      mocks.request.mockImplementation((method: string) => method === "inspect.preview"
        ? new Promise((resolve) => pending.push(resolve))
        : Promise.resolve(method === "inspect.properties" ? { info: {}, properties: {}, ancestors: [] } : {}));
      const fixture = await create();
      const first = await openProperties();
      fixture.receive({ type: "select", nodeId: "a" });
      await vi.waitFor(() => expect(pending).toHaveLength(1));
      fixture.receive({ type: "select", nodeId: "b" });
      await vi.waitFor(() => expect(pending).toHaveLength(2));
      pending[0]({ reason: "old selection" });
      pending[1]({ reason: "current selection" });
      await vi.waitFor(() => expect(first.sent).toContainEqual({ type: "objectPreview", nodeId: "b", reason: "current selection" }));
      expect(first.sent.some((message) => message.reason === "old selection")).toBe(false);
      expect(fixture.sent.some((message) => message.type === "objectPreview")).toBe(false);
      const reopened = await openProperties();
      expect(reopened.sent.filter((message) => message.type === "objectPreview")).toEqual([{ type: "objectPreview", nodeId: "b", reason: "current selection" }]);
      reopened.receive({ type: "retryPreview" });
      await vi.waitFor(() => expect(pending).toHaveLength(3));
      reopened.receive({ type: "retryPreview" });
      await vi.waitFor(() => expect(pending).toHaveLength(4));
      pending[2]({ reason: "old retry" });
      pending[3]({ reason: "latest retry" });
      await vi.waitFor(() => expect(reopened.sent).toContainEqual({ type: "objectPreview", nodeId: "b", reason: "latest retry" }));
      expect(reopened.sent.some((message) => message.reason === "old retry")).toBe(false);
      fixture.receive({ type: "selectionRemoved" });
      const cleared = await openProperties();
      expect(cleared.sent.some((message) => message.type === "objectPreview")).toBe(false);
      fixture.provider.dispose();
    });
    it("discards a capture started before a tree refresh", async () => {
      const pending: Array<(value: unknown) => void> = [];
      mocks.request.mockImplementation((method: string) => {
        if (method === "inspect.preview") return new Promise((resolve) => pending.push(resolve));
        if (method === "inspect.refresh") return Promise.resolve({ nodes: [], status: { running: false } });
        if (method === "inspect.properties") return Promise.resolve({ info: {}, properties: {}, ancestors: [] });
        return Promise.resolve({});
      });
      const fixture = await create();
      await fixture.provider.refresh();
      const properties = await openProperties();
      fixture.receive({ type: "select", nodeId: "control" });
      await vi.waitFor(() => expect(pending).toHaveLength(1));
      await fixture.provider.refresh();
      await vi.waitFor(() => expect(pending).toHaveLength(2));
      pending[0]({ reason: "before refresh" });
      pending[1]({ reason: "after refresh" });
      await vi.waitFor(() => expect(properties.sent).toContainEqual({ type: "objectPreview", nodeId: "control", reason: "after refresh" }));
      expect(properties.sent.some((message) => message.reason === "before refresh")).toBe(false);
      const reopened = await openProperties();
      expect(reopened.sent.filter((message) => message.type === "objectPreview")).toEqual([{ type: "objectPreview", nodeId: "control", reason: "after refresh" }]);
      fixture.provider.dispose();
    });
    it("asks the server for the selected object's crop and window and forwards validated images", async () => {
      const entry = { data: webp, width: 1, height: 1 };
      const fixture = await select(() => Promise.resolve({ element: entry, window: entry }));
      expect(mocks.request).toHaveBeenCalledWith("inspect.preview", { nodeId: "control" });
      const url = "data:image/webp;base64," + webp;
      expect(fixture.properties.sent).toContainEqual({ type: "objectPreview", nodeId: "control",
        preview: { elementDataUrl: url, windowDataUrl: url } });
      expect(mocks.previews).not.toHaveBeenCalled();
      fixture.provider.dispose();
    });
    it("forwards the reason when the server cannot capture", async () => {
      const fixture = await select(() => Promise.resolve({ reason: "The window cannot be captured." }));
      expect(fixture.properties.sent).toContainEqual({ type: "objectPreview", nodeId: "control", reason: "The window cannot be captured." });
      fixture.provider.dispose();
    });
    it("rejects a malformed capture instead of forwarding it", async () => {
      const fixture = await select(() => Promise.resolve({ element: { data: "AAAA", width: 1, height: 1 }, window: {} }));
      const message = fixture.properties.sent.find((entry) => entry.type === "objectPreview");
      expect(message).toMatchObject({ reason: "No preview: the picture could not be shown. Try again." });
      expect(message).not.toHaveProperty("preview");
      fixture.provider.dispose();
    });
    it("explains that an older wintestkit package cannot capture previews", async () => {
      const fixture = await select(() => Promise.reject(new RpcError(-32601, "method not found")));
      expect(fixture.properties.sent).toContainEqual(expect.objectContaining({ type: "objectPreview", reason: expect.stringContaining("newer wintestkit") }));
      fixture.provider.dispose();
    });
    it("reports a failed capture without disturbing the selection", async () => {
      const fixture = await select(() => Promise.reject(new Error("pipe closed")));
      expect(fixture.properties.sent).toContainEqual(expect.objectContaining({ type: "objectPreview", reason: expect.stringContaining("pipe closed") }));
      expect(fixture.sent.some((message) => message.type === "selected")).toBe(true);
      fixture.provider.dispose();
    });
  });

  it("does not let a superseded connection clear newer roots", async () => {
    const client = {
      request: mocks.request,
      onNotification: (name: string, callback: (value: unknown) => void) => {
        mocks.notifications.set(name, callback);
        return { dispose: () => mocks.notifications.delete(name) };
      },
    };
    const pending: Array<(value: { client: typeof client; initialized: unknown }) => void> = [];
    const connect = vi.fn(
      () =>
        new Promise<{ client: typeof client; initialized: unknown }>((resolve) => {
          pending.push(resolve);
        }),
    );
    const fixture = await create(connect);
    mocks.request.mockImplementation((method: string) =>
      Promise.resolve(
        method === "inspect.refresh"
          ? { nodes: [{ nodeId: "fresh", info: { processId: 1 } }], status: { running: true } }
          : [{ nodeId: "fresh", info: { processId: 1 } }],
      ),
    );
    const first = fixture.provider.refresh();
    await vi.waitFor(() => expect(pending).toHaveLength(1));
    fixture.activate({
      root: { fsPath: "C:/other", toString: () => "other" },
      name: "other",
    });
    await vi.waitFor(() => expect(pending).toHaveLength(2));
    pending[1]({ client, initialized: { config: {} } });
    await vi.waitFor(() =>
      expect(
        fixture.sent.filter((message) => message.type === "roots"),
      ).toEqual([
        {
          type: "roots",
          nodes: [{ nodeId: "fresh", info: { processId: 1 } }],
        },
      ]),
    );
    pending[0]({ client, initialized: { config: {} } });
    await first;
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(fixture.sent.filter((message) => message.type === "roots")).toEqual([
      {
        type: "roots",
        nodes: [{ nodeId: "fresh", info: { processId: 1 } }],
      },
    ]);
    fixture.provider.dispose();
  });
});

it("keeps retrying after six seconds within the ten-second pick window", async () => {
  const clock = vi.spyOn(Date, "now").mockReturnValue(1_000);
  const window: { deadline?: number } = {};
  const work = vi.fn().mockRejectedValueOnce({ data: { code: "busy", hint: "busy" } }).mockResolvedValueOnce("ready");
  try {
    await expect(retryRevealBusy(work, () => true, async (_label, action) => { clock.mockReturnValue(8_000); return action(); }, undefined, window)).resolves.toBe("ready");
    expect(window.deadline).toBe(11_000);
    expect(work).toHaveBeenCalledTimes(2);
  } finally { clock.mockRestore(); }
});

it("stops retrying when the busy wait budget expires", async () => {
  const error = { data: { code: "timeout", hint: "busy", details: { reason: "queueWait" } } };
  const work = vi.fn(async () => { throw error; });
  await expect(retryRevealBusy(work, () => true, async (_label, action) => action(), 20)).rejects.toBe(error);
  expect(work).toHaveBeenCalledTimes(1);
});

it("does not retry a superseded reveal", async () => {
  let live = true;
  const work = vi.fn(async () => { throw { data: { code: "busy", hint: "busy" } }; });
  await expect(retryRevealBusy(work, () => live, async (_label, action) => { live = false; return action(); })).rejects.toThrow();
  expect(work).toHaveBeenCalledTimes(1);
});
