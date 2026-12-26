import { readFileSync } from "node:fs";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type * as vscode from "vscode";
import { RpcError } from "../../src/server/jsonrpc";

const mocks = vi.hoisted(() => ({
  log: { info: vi.fn(), warn: vi.fn(), error: vi.fn(), show: vi.fn(), dispose: vi.fn() },
  request: vi.fn<(method: string, params?: unknown) => Promise<unknown>>(() =>
    Promise.resolve(null),
  ),
  refreshSpy: vi.fn(() => Promise.resolve()),
  restoreProperties: vi.fn(() => Promise.resolve()),
  showSetup: vi.fn(() => Promise.resolve()),
  recheckSetup: vi.fn(() => Promise.resolve()),
  refreshStatus: vi.fn(() => Promise.resolve()),
  beginTransition: vi.fn(),
  setStage: vi.fn(),
  endTransition: vi.fn(),
  /** What the status bar tells about the app, and who listens to its changes. */
  applicationState: vi.fn<() => { blocked?: boolean; elevated?: boolean } | undefined>(),
  applicationChanged: [] as Array<(project: unknown) => void>,
  restartVsCode: vi.fn(() => Promise.resolve()),
  testRuns: {} as { environment?: (project: never) => Promise<Record<string, string>> },
  readConfig: vi.fn(),
  showError: vi.fn(),
  showWarning: vi.fn(),
  showInformation: vi.fn(),
  serverGet: vi.fn(),
  runTerminal: vi.fn(() => Promise.resolve()),
  folder: {
    uri: { fsPath: "C:\demo", toString: () => "file:///C:/demo" },
    name: "demo",
  },
  registerCommand: vi.fn<
    (
      command: string,
      callback: (target?: vscode.TreeItem) => unknown,
    ) => vscode.Disposable
  >(() => ({ dispose: vi.fn() })),
  executeCommand: vi.fn(() => Promise.resolve()),
  registerTreeDataProvider: vi.fn<
    (id: string, provider: unknown) => vscode.Disposable
  >(() => ({ dispose: vi.fn() })),
  registerWebviewViewProvider: vi.fn<
    (id: string, provider: unknown) => vscode.Disposable
  >(() => ({ dispose: vi.fn() })),
}));

vi.mock("vscode", () => ({
  EventEmitter: class {
    event = vi.fn(() => ({ dispose: vi.fn() }));
    fire = vi.fn();
    dispose = vi.fn();
  },
  QuickPickItemKind: { Separator: -1 },
  window: {
    showErrorMessage: mocks.showError,
    showWarningMessage: mocks.showWarning,
    showInformationMessage: mocks.showInformation,
    registerCustomEditorProvider: vi.fn(() => ({ dispose: vi.fn() })),
    createOutputChannel: () => mocks.log,
    registerTreeDataProvider: mocks.registerTreeDataProvider,
    registerWebviewViewProvider: mocks.registerWebviewViewProvider,
    tabGroups: { all: [] },
  },
  commands: {
    registerCommand: mocks.registerCommand,
    executeCommand: mocks.executeCommand,
  },
  workspace: {
    createFileSystemWatcher: vi.fn(() => ({
      dispose: vi.fn(),
      onDidCreate: vi.fn(() => ({ dispose: vi.fn() })),
      onDidChange: vi.fn(() => ({ dispose: vi.fn() })),
      onDidDelete: vi.fn(() => ({ dispose: vi.fn() })),
    })),
    workspaceFolders: [mocks.folder],
    isTrusted: false,
    onDidGrantWorkspaceTrust: vi.fn(() => ({ dispose: vi.fn() })),
    getConfiguration: vi.fn(() => ({ inspect: vi.fn(), get: vi.fn() })),
    getWorkspaceFolder: () => mocks.folder,
    onDidChangeConfiguration: vi.fn(() => ({ dispose: vi.fn() })),
  },
}));
vi.mock("../../src/python", () => ({
  runTerminal: mocks.runTerminal,
  onDidChangeInterpreter: vi.fn(() => Promise.resolve({ dispose: vi.fn() })),
}));
vi.mock("../../src/settings/editor", () => ({
  settingsEditorId: "wintestkit.configuration",
  ConfigurationEditor: class {
    open = vi.fn(() => Promise.resolve());
  },
}));
vi.mock("../../src/settings/testApp", () => ({
  TestAppView: class {
    refresh() {}
    dispose() {}
  },
}));
vi.mock("../../src/settings/files", () => ({
  readConfiguration: mocks.readConfig,
}));
vi.mock("../../src/server/serverManager", () => ({
  ServerManager: class {
    get(project?: unknown) {
      mocks.serverGet(project);
      return Promise.resolve({
        python: "python.exe",
        client: {
          request: mocks.request,
          onNotification: () => ({ dispose() {} }),
        },
      });
    }
    restart() {
      return this.get();
    }
    dispose() {}
    shutdown() {
      return Promise.resolve();
    }
  },
}));
vi.mock("../../src/statusBar", () => ({
  StatusBar: class {
    refresh = mocks.refreshStatus;
    beginTransition = mocks.beginTransition;
    setStage = mocks.setStage;
    endTransition = mocks.endTransition;
    applicationState = mocks.applicationState;
    onDidChangeApplication = (listener: (project: unknown) => void) => {
      mocks.applicationChanged.push(listener);
      return { dispose() {} };
    };
    dispose() {}
  },
}));
vi.mock("../../src/projects", () => ({
  currentProject: (projects: { all: unknown[] }) => projects.all[0],
  Projects: class {
    all = [{ root: mocks.folder.uri, name: mocks.folder.name }];
    projectFor(uri?: vscode.Uri) {
      if (uri?.fsPath === "C:/other") return { root: uri, name: "other" };
      return this.all[0];
    }
    onDidChange() {
      return { dispose: vi.fn() };
    }
    refresh() {
      return Promise.resolve();
    }
    dispose() {}
  },
}));
vi.mock("../../src/discovery/store", () => ({
  DiscoveryStore: class {
    dispose() {}
  },
}));
vi.mock("../../src/editor/elementPreviews", () => ({
  ElementPreviews: class {
    dispose() {}
  },
}));
vi.mock("../../src/editor/codeLens", () => ({
  CodeLenses: class {
    dispose() {}
  },
}));
vi.mock("../../src/editor/decorations", () => ({
  CheckResultsStore: class {
    dispose() {}
  },
  CheckDecorations: class {
    dispose() {}
  },
}));
vi.mock("../../src/editor/flowRuns", () => ({
  FlowRuns: class {
    constructor() {
      mocks.registerCommand("wintestkit.runFlow", () => {});
    }
    dispose() {}
  },
}));
vi.mock("../../src/editor/flowMarks", () => ({
  FlowFailureMarks: class {
    dispose() {}
  },
}));
vi.mock("../../src/editor/pagePresence", () => ({
  PagePresenceStore: class {
    constructor() {
      mocks.registerCommand("wintestkit.checkOpenPages", () => {});
    }
    dispose() {}
  },
}));
vi.mock("../../src/editor/checkAfterFlow", () => ({
  CheckAfterFlow: class {
    constructor() {
      mocks.registerCommand("wintestkit.checkAfterFlow", () => {});
    }
    afterFlow = vi.fn(() => Promise.resolve());
    dispose() {}
  },
}));
vi.mock("../../src/editor/projectSweep", () => ({
  ProjectSweep: class {
    constructor() { mocks.registerCommand("wintestkit.sweepProject", () => {}); }
    dispose() {}
  },
}));
vi.mock("../../src/views/unusedDefinitions", () => ({
  UnusedDefinitions: class {
    dispose() {}
  },
}));
vi.mock("../../src/editor/relocationActions", () => ({
  RelocationActions: class {
    dispose() {}
  },
}));
vi.mock("../../src/editor/highlightCommands", () => ({
  HighlightCommands: class {
    constructor() {
      for (const command of [
        "wintestkit.highlightElement",
        "wintestkit.checkElement",
        "wintestkit.checkPage",
      ])
        mocks.registerCommand(command, () => {});
    }
    dispose() {}
  },
}));

import { activate } from "../../src/extension";
import { administratorChosen, chooseAdministrator } from "../../src/setup/administrator";
vi.mock("../../src/spy/insertElement", () => ({
  registerInsertElement: () => ({ dispose() {} }),
}));
vi.mock("../../src/spy/spyView", () => ({
  SpyView: class {
    refreshForProject = mocks.refreshSpy;
    restoreProperties = mocks.restoreProperties;
    constructor() {
      mocks.registerWebviewViewProvider("wintestkit.spy", {});
      mocks.registerCommand("wintestkit.spy.startPick", () => {});
      mocks.registerCommand("wintestkit.spy.refresh", () => {});
      mocks.registerCommand("wintestkit.spy.revealRelocation", () => {});
      mocks.registerCommand("wintestkit.spy.resetBasicProperties", () => {});
      mocks.registerCommand("wintestkit.spy.startTrace", () => {});
      mocks.registerCommand("wintestkit.spy.stopTrace", () => {});
      mocks.registerCommand("wintestkit.spy.resetGetterConsent", () => {});
      mocks.registerCommand("wintestkit.spy.viewOptions", () => {});
    }
    dispose() {}
  },
}));
vi.mock("../../src/views/elementsTree", () => ({
  ElementsTree: class {
    constructor() {
      mocks.registerCommand("wintestkit.elements.goTo", () => {});
    }
    dispose() {}
  },
}));
vi.mock("../../src/views/sidebarView", () => ({
  SidebarView: class {
    constructor() {
      mocks.registerWebviewViewProvider("wintestkit.sidebar", {});
    }
    dispose() {}
  },
}));
vi.mock("../../src/init", () => ({
  initializeProject: vi.fn(() => Promise.resolve()),
  chooseWorkspaceFolder: vi.fn(() => Promise.resolve(undefined)),
}));
vi.mock("../../src/setup/install", () => ({
  PackageInstaller: class {
    busy = false;
    error = undefined;
    onDidChange() {
      return { dispose: vi.fn() };
    }
    dispose() {}
  },
}));
vi.mock("../../src/enablement", () => ({
  Enablement: class {
    enabled = true;
    onDidChange() {
      return { dispose: vi.fn() };
    }
    set = vi.fn(() => Promise.resolve());
    dispose() {}
  },
}));
vi.mock("../../src/setup/monitor", () => ({
  SetupMonitor: class {
    tour = undefined;
    onDidChange() {
      return { dispose: vi.fn() };
    }
    show = mocks.showSetup;
    recheck = mocks.recheckSetup;
    dispose() {}
  },
}));
vi.mock("../../src/pytestConflict", () => ({
  PytestConflict: class {
    constructor() {
      mocks.registerCommand("wintestkit.resetPytestPrompt", () => {});
    }
    dispose() {}
  },
}));
vi.mock("../../src/setup/restartEditor", () => ({ restartAsAdministrator: mocks.restartVsCode }));
vi.mock("../../src/testing/controller", () => ({
  TestController: class {
    constructor(_projects: unknown, _discovery: unknown, _log: unknown, _reports: unknown, runs: typeof mocks.testRuns) {
      Object.assign(mocks.testRuns, runs);
    }
    dispose() {}
  },
}));

const manifest = JSON.parse(readFileSync("package.json", "utf8"));

describe("extension scaffold", () => {
  let subscriptions: vscode.Disposable[];

  beforeEach(() => {
    vi.clearAllMocks();
    mocks.readConfig.mockResolvedValue({ "app.path": "C:/Apps/Demo.exe" });
    mocks.request.mockImplementation(async (method) =>
      method === "app.status"
        ? { running: true, pids: [12], owned: true }
        : null,
    );
    mocks.showWarning.mockImplementation(async (_message: string, _options: unknown, action: string) => action);
    subscriptions = [];
    mocks.applicationChanged.length = 0;
    // VS Code throws when a command id is registered twice, which fails activation outright.
    const registered = new Set<string>();
    mocks.registerCommand.mockImplementation((command: string) => {
      if (registered.has(command)) throw new Error(`command '${command}' already exists`);
      registered.add(command);
      return { dispose: vi.fn() };
    });
    const memory = () => {
      const values = new Map<string, unknown>();
      return { get: (key: string) => values.get(key), update: async (key: string, value: unknown) => { if (value === undefined) values.delete(key); else values.set(key, value); } };
    };
    activate({
      subscriptions,
      globalState: memory(),
      workspaceState: memory(),
      extension: { packageJSON: manifest },
      asAbsolutePath: (relative: string) => "C:/ext/" + relative,
    } as unknown as vscode.ExtensionContext);
  });

  const hidden = ["wintestkit.checkAfterFlow", "wintestkit.sweepProject"];

  it("offers no command that can't be used yet", () => {
    for (const command of hidden) expect(JSON.stringify(manifest)).not.toContain(command);
  });

  it("activates, logs, and registers every contributed command and view", () => {
    expect(mocks.log.info).toHaveBeenCalledWith("WinTestKit activated");
    expect(mocks.restoreProperties).toHaveBeenCalledOnce();
    expect(manifest.contributes.commands.map((entry: { command: string }) => entry.command)).toEqual(expect.arrayContaining([
      "wintestkit.spy.viewOptions", "wintestkit.spy.startTrace", "wintestkit.spy.stopTrace", "wintestkit.spy.resetGetterConsent", "wintestkit.resetPytestPrompt",
    ]));
    expect(Object.keys(manifest.contributes.configuration.properties).sort()).toEqual(["wintestkit.pythonPath", "wintestkit.server.logLevel"]);
    expect(
      mocks.registerCommand.mock.calls.map(([command]) => command).sort(),
    ).toEqual(
      manifest.contributes.commands
        .map((command: { command: string }) => command.command)
        // A link in a pop-up runs noticeAction. The last two are registered but not offered: nothing in the extension leads to them yet.
        .concat("wintestkit.launchAppStrict", "wintestkit.restartAsAdministrator", "wintestkit.toggleAdministrator", "testing.clearTestResults", "wintestkit.noticeAction", ...hidden)
        .sort(),
    );
    expect(mocks.registerWebviewViewProvider).toHaveBeenCalledWith(
      "wintestkit.sidebar",
      expect.any(Object),
    );
    expect(mocks.registerWebviewViewProvider).toHaveBeenCalledWith(
      "wintestkit.spy",
      expect.any(Object),
    );
    // Test Target and Pages & Flows share one webview so that neither can be squeezed out of a short sidebar.
    expect(manifest.contributes.views.wintestkit).toEqual([
      { id: "wintestkit.sidebar", name: "WinTestKit", type: "webview" },
    ]);
    // Spy has the panel to itself. It shows only once the workspace is enabled and set up.
    expect(manifest.contributes.viewsContainers.panel).toEqual([
      expect.objectContaining({ id: "wintestkit-spy" }),
    ]);
    expect(manifest.contributes.views["wintestkit-spy"]).toEqual([
      { id: "wintestkit.spy", name: "Spy", type: "webview", when: "wintestkit.enabled" },
    ]);
    expect(manifest.contributes.menus["view/title"]).toContainEqual({
      command: "wintestkit.spy.viewOptions", when: "view == wintestkit.spy", group: "navigation",
    });
    expect(subscriptions.length).toBeGreaterThan(
      manifest.contributes.commands.length + 3,
    );
  });

  it("opens native Testing from the Pages & Flows toolbar", async () => {
    const openTesting = mocks.registerCommand.mock.calls.find(
      ([command]) => command === "wintestkit.openTesting",
    );
    await openTesting?.[1]();
    expect(mocks.executeCommand).toHaveBeenCalledWith(
      "workbench.view.testing.focus",
    );
    expect(manifest.contributes.menus["view/title"]).toContainEqual({
      command: "wintestkit.openTesting",
      when: "view == wintestkit.sidebar && wintestkit.enabled && !wintestkit.setupBlocked",
      group: "navigation@1",
    });
  });
  it("shows output and runs doctor with the selected project", async () => {
    const showOutput = mocks.registerCommand.mock.calls.find(
      ([command]) => command === "wintestkit.showOutput",
    );
    const runDoctor = mocks.registerCommand.mock.calls.find(
      ([command]) => command === "wintestkit.runDoctor",
    );
    expect(showOutput).toBeDefined();
    expect(runDoctor).toBeDefined();
    showOutput?.[1]();
    await runDoctor?.[1]();
    expect(mocks.log.show).toHaveBeenCalledOnce();
    expect(mocks.runTerminal).toHaveBeenCalledWith(mocks.folder.uri, [
      "-m",
      "wintestkit",
      "--root",
      mocks.folder.uri.fsPath,
      "doctor",
    ], "Check Environment");
  });

  const launchFails = (error: Error) => mocks.request.mockImplementation((method) =>
    method === "app.launch" ? Promise.reject(error) : Promise.resolve({ running: false, pids: [], owned: false }));

  it.each([
    ["launchApp", ["app.launch"]],
    ["closeApp", ["app.close"]],
    ["restartApp", ["app.close", "app.launch"]],
    ["refreshApp", []],
  ])(
    "runs %s for the setup row's project and refreshes its state",
    async (command, methods) => {
      const root = {
        fsPath: "C:/other",
        toString: () => "file:///C:/other",
      } as vscode.Uri;
      const callback = mocks.registerCommand.mock.calls.find(
        ([registered]) => registered === "wintestkit." + command,
      )?.[1];
      expect(callback).toBeDefined();
      await callback?.({ resourceUri: root } as vscode.TreeItem);
      expect(mocks.request.mock.calls.map(([method]) => method)).toEqual(
        methods.length ? ["app.status", ...methods] : methods,
      );
      if (methods.length)
        expect(mocks.serverGet).toHaveBeenCalledWith({ root, name: "other" });
      expect(mocks.refreshSpy).toHaveBeenCalledWith({ root, name: "other" });
      expect(mocks.refreshStatus).toHaveBeenCalledOnce();
    },
  );

  it("records a launch as starting with its timeout, then as done", async () => {
    mocks.readConfig.mockResolvedValue({
      "app.path": "C:/Apps/Demo.exe",
      "app.startup_timeout": 12,
    });
    const callback = mocks.registerCommand.mock.calls.find(
      ([command]) => command === "wintestkit.launchApp",
    )?.[1];
    await callback?.();
    expect(mocks.beginTransition).toHaveBeenCalledWith(
      expect.anything(),
      "starting",
      12_000,
      "launch",
    );
    expect(mocks.endTransition).toHaveBeenCalledExactlyOnceWith(
      expect.anything(),
    );
    expect(mocks.request).toHaveBeenCalledWith("app.launch", {}, 17_000);
  });

  it("sets close RPC deadline from close_timeout rather than startup_timeout", async () => {
    mocks.readConfig.mockResolvedValue({
      "app.path": "C:/Apps/Demo.exe",
      "app.startup_timeout": 60,
      "app.close_timeout": 35,
    });
    const callback = mocks.registerCommand.mock.calls.find(
      ([command]) => command === "wintestkit.closeApp",
    )?.[1];
    await callback?.();
    expect(mocks.request).toHaveBeenCalledWith("app.close", {}, 40_000);
  });

  it("rejects unbounded app RPC timeouts before requesting lifecycle changes", async () => {
    mocks.readConfig.mockResolvedValue({
      "app.path": "C:/Apps/Demo.exe",
      "app.startup_timeout": Number.POSITIVE_INFINITY,
    });
    const callback = mocks.registerCommand.mock.calls.find(
      ([command]) => command === "wintestkit.launchApp",
    )?.[1];
    await callback?.();
    expect(mocks.request).not.toHaveBeenCalledWith("app.launch", {}, expect.any(Number));
    expect(mocks.log.error).toHaveBeenCalledWith(expect.stringContaining("finite positive number"));
    expect(mocks.showError).toHaveBeenCalledWith(
      "Couldn't launch Demo. Check the details and try again.", "Details", "Save diagnostics",
    );
  });

  it("propagates staged launch failure to recovery callers", async () => {
    mocks.readConfig.mockResolvedValue({ "app.path": "C:/Apps/Demo.exe" });
    launchFails(new Error("Launch failed"));
    const callback = mocks.registerCommand.mock.calls.find(
      ([command]) => command === "wintestkit.launchAppStrict",
    )?.[1];
    await expect(callback?.()).rejects.toThrow("Launch failed");
    expect(mocks.showError).not.toHaveBeenCalled();
    expect(mocks.endTransition).toHaveBeenCalledWith(expect.anything(), {
      action: "launch",
      message: "Launch failed",
    });
  });

  it("records a restart as one action: closing, then starting", async () => {
    mocks.readConfig.mockResolvedValue({ "app.path": "C:/Apps/Demo.exe" });
    const callback = mocks.registerCommand.mock.calls.find(
      ([command]) => command === "wintestkit.restartApp",
    )?.[1];
    await callback?.();
    expect(
      mocks.beginTransition.mock.calls.map(([, kind, , action]) => [
        kind,
        action,
      ]),
    ).toEqual([
      ["stopping", "restart"],
      ["starting", "restart"],
    ]);
  });

  it("runs environment recovery for the originating project", async () => {
    const projectRoot = {
      fsPath: "C:/other",
      toString: () => "file:///C:/other",
    } as vscode.Uri;
    const callback = mocks.registerCommand.mock.calls.find(
      ([command]) => command === "wintestkit.runDoctor",
    )?.[1];
    await callback?.({ resourceUri: projectRoot } as vscode.TreeItem);
    expect(mocks.runTerminal).toHaveBeenCalledWith(projectRoot, [
      "-m",
      "wintestkit",
      "--root",
      "C:/other",
      "doctor",
    ], "Check Environment");
  });
  it("preserves classified environment failures for the Test Target recovery action", async () => {
    launchFails(
      new RpcError(-32005, "UI Automation is not available"),
    );
    const callback = mocks.registerCommand.mock.calls.find(
      ([command]) => command === "wintestkit.launchApp",
    )?.[1];
    await callback?.();
    expect(mocks.endTransition).toHaveBeenCalledWith(
      expect.anything(),
      {
        action: "launch",
        message: "UI Automation is not available",
        environment: true,
      },
    );
  });
  it("records why a launch failed so the Test Target section can show it", async () => {
    mocks.readConfig.mockResolvedValue({ "app.path": "C:/Apps/Demo.exe" });
    launchFails(
      new Error("Demo.exe did not show a window within 30s"),
    );
    const callback = mocks.registerCommand.mock.calls.find(
      ([command]) => command === "wintestkit.launchApp",
    )?.[1];
    await callback?.();
    expect(mocks.endTransition).toHaveBeenCalledWith(expect.anything(), {
      action: "launch",
      message: "Demo.exe did not show a window within 30s",
    });
    expect(mocks.showError).toHaveBeenCalled();
  });

  describe("an app that runs as administrator", () => {
    const project = { root: mocks.folder.uri, name: "demo" };
    const command = (name: string) => mocks.registerCommand.mock.calls.find(([registered]) => registered === "wintestkit." + name)?.[1] as (...args: unknown[]) => Promise<void>;
    const run = async (name: string, status: Record<string, unknown>, config: Record<string, unknown> = {}) => {
      mocks.readConfig.mockResolvedValue({ "app.path": "C:/Apps/Demo.exe", "app.startup_timeout": 12, ...config });
      mocks.applicationState.mockReturnValue(status);
      mocks.request.mockImplementation(async (method: string) => method === "app.status" ? { pids: [], owned: false, running: false, ...status } : {});
      await command(name)({ resourceUri: project.root });
      return mocks.request.mock.calls.filter(([method]) => method !== "app.status").map(([method, params]) => [method, params]);
    };
    const chosen = () => administratorChosen(project.root as never);
    const question = (text: string) => [
      "Restart VS Code as administrator?",
      { modal: true, detail: `${text}\n\nAll VS Code windows close and open again, and running terminals stop.\n\nWindows then asks for your permission.` },
      "Restart as administrator",
    ];
    afterEach(async () => { await chooseAdministrator(project.root as never, false); mocks.applicationState.mockReturnValue(undefined as never); });

    it.each(["toggleAdministrator", "launchAppAsAdministrator"])("needs an administrator VS Code: %s offers to restart it, with the checkbox on", async (name) => {
      mocks.showWarning.mockResolvedValueOnce(undefined);
      expect(await run(name, { elevated: false })).toEqual([]);
      expect(mocks.showWarning).toHaveBeenCalledExactlyOnceWith(...question("WinTestKit can only start and test Demo as administrator when VS Code is administrator too."));
      expect([mocks.restartVsCode.mock.calls.length, chosen()]).toEqual([0, false]);
      mocks.showWarning.mockResolvedValueOnce("Restart as administrator");
      expect(await run(name, { elevated: false })).toEqual([]);
      expect(mocks.restartVsCode).toHaveBeenCalledExactlyOnceWith("python.exe", expect.anything());
      expect(chosen()).toBe(true);
    });
    it("says how to do it by hand when VS Code can't restart itself", async () => {
      mocks.showWarning.mockResolvedValueOnce("Restart as administrator");
      mocks.restartVsCode.mockRejectedValueOnce(new Error("no python"));
      await run("toggleAdministrator", { elevated: false });
      expect(mocks.showError).toHaveBeenCalledWith(
        "Couldn't restart VS Code as administrator. Close it, right-click its icon and choose Run as administrator.", "Details", "Save diagnostics",
      );
    });
    it("asks the same from the Spy, and names an app that isn't the tested one", async () => {
      mocks.showWarning.mockResolvedValue(undefined);
      mocks.readConfig.mockResolvedValue({ "app.path": "C:/Apps/Demo.exe" });
      await command("restartAsAdministrator")({ resourceUri: project.root });
      expect(mocks.showWarning).toHaveBeenLastCalledWith(...question("WinTestKit can only start and test Demo as administrator when VS Code is administrator too."));
      await command("restartAsAdministrator")({ resourceUri: project.root }, "regedit");
      expect(mocks.showWarning).toHaveBeenLastCalledWith(...question("The Spy can only read regedit when VS Code is administrator too."));
    });
    it("starts it with the rights the checkbox says, once VS Code is administrator", async () => {
      expect(await run("launchApp", { elevated: true })).toEqual([["app.launch", { elevated: false }]]);
      mocks.request.mockClear();
      await run("toggleAdministrator", { elevated: true });
      expect(chosen()).toBe(true);
      expect(await run("launchApp", { elevated: true })).toEqual([["app.launch", { elevated: true }]]);
      mocks.request.mockClear();
      expect(await run("restartApp", { elevated: true, running: true, pids: [5] })).toEqual([["app.close", {}], ["app.launch", { elevated: true }]]);
      mocks.request.mockClear();
      // Where tests use the running app there is no checkbox: its menu starts the app either way.
      expect(await run("launchApp", { elevated: true }, { launch: "attach" })).toEqual([["app.launch", { elevated: false }]]);
      mocks.request.mockClear();
      expect(await run("launchAppAsAdministrator", { elevated: true }, { launch: "attach" })).toEqual([["app.launch", { elevated: true }]]);
      await run("toggleAdministrator", { elevated: true });
      expect(chosen()).toBe(false);
    });
    it("ignores a remembered checkbox while VS Code isn't administrator", async () => {
      await chooseAdministrator(project.root as never, true);
      expect(await run("launchApp", { elevated: false })).toEqual([["app.launch", {}]]);
    });
    it("tells a run from the Testing tab the same", async () => {
      const environment = async (elevated: boolean | undefined) => {
        mocks.applicationState.mockReturnValue({ elevated });
        return mocks.testRuns.environment!(project as never);
      };
      mocks.readConfig.mockResolvedValue({ "app.path": "C:/Apps/Demo.exe" });
      expect(await environment(false)).toEqual({});
      expect(await environment(true)).toEqual({ WTK_APP_ELEVATED: "0" });
      await chooseAdministrator(project.root as never, true);
      expect(await environment(true)).toEqual({ WTK_APP_ELEVATED: "1" });
      // The first run can come before the status is known.
      mocks.request.mockResolvedValueOnce({ elevated: true });
      expect(await environment(undefined)).toEqual({ WTK_APP_ELEVATED: "1" });
      // Tests also run while the Spy's part of WinTestKit can't start.
      mocks.request.mockRejectedValueOnce(new Error("gone"));
      expect(await environment(undefined)).toEqual({});
    });
    it("offers the restart for an app that always runs as administrator", async () => {
      mocks.readConfig.mockResolvedValue({ "app.path": "C:/Apps/Demo.exe" });
      mocks.request.mockImplementation(async (method: string) => {
        if (method === "app.launch") throw new RpcError(-32603, "Demo always runs as administrator", { type: "ElevationError" });
        return { running: false, pids: [], owned: false, elevated: false };
      });
      mocks.showWarning.mockResolvedValue(undefined);
      await command("launchApp")();
      expect(mocks.showWarning).toHaveBeenCalledExactlyOnceWith("Restart VS Code as administrator?", expect.anything(), "Restart as administrator");
      expect(mocks.showError).not.toHaveBeenCalled();
      await expect(command("launchAppStrict")()).rejects.toThrow("always runs as administrator");
    });
    it.each(["closeApp", "restartApp"])("%s says that Windows doesn't let it close such an app", async (name) => {
      mocks.showWarning.mockResolvedValue(undefined);
      expect(await run(name, { running: true, pids: [5], owned: true, elevated: false, appElevated: true })).toEqual([]);
      expect(mocks.showWarning).toHaveBeenCalledExactlyOnceWith(
        expect.stringMatching(/^WinTestKit can't close Demo\. Demo runs as administrator/), "Restart as administrator",
      );
    });
  });

  it("does not close an attached app when restart has no executable", async () => {
    mocks.readConfig.mockResolvedValue({ "app.process": "Sample.exe" });
    const callback = mocks.registerCommand.mock.calls.find(
      ([command]) => command === "wintestkit.restartApp",
    )?.[1];
    await callback?.();
    expect(mocks.request).not.toHaveBeenCalled();
    expect(mocks.showError).toHaveBeenCalledWith(
      "Couldn't restart Sample. Check the details and try again.", "Details", "Save diagnostics",
    );
    expect(mocks.log.error).toHaveBeenCalledWith(expect.stringContaining("Choose the .exe of the app"));
    expect(mocks.refreshStatus).toHaveBeenCalledOnce();
  });

  it.each(["closeApp", "restartApp"])(
    "requires confirmation before %s closes an attached app",
    async (command) => {
      mocks.readConfig.mockResolvedValue({
        "app.path": "C:/Apps/Demo.exe",
        "app.process": "Demo.exe",
        launch: "attach",
      });
      mocks.showWarning.mockResolvedValueOnce(undefined);
      const callback = mocks.registerCommand.mock.calls.find(
        ([registered]) => registered === `wintestkit.${command}`,
      )?.[1];
      await callback?.();
      // Restart says that it starts again; the button names what happens.
      expect(mocks.showWarning).toHaveBeenCalledWith(
        ...(command === "closeApp"
          ? ["Closing Demo will close all its windows and lose unsaved work. Close Demo?", { modal: true }, "Close Demo"]
          : ["Restart Demo? Its windows close and unsaved work is lost.", { modal: true }, "Restart"]),
      );
      expect(mocks.request).not.toHaveBeenCalledWith("app.close");
    },
  );

  it.each([
    ["closeApp", ["app.close"]],
    ["restartApp", ["app.close", "app.launch"]],
  ])("closes an attached app through %s only after confirmation", async (command, methods) => {
    mocks.readConfig.mockResolvedValue({
      "app.path": "C:/Apps/Demo.exe",
      "app.process": "Demo.exe",
      launch: "attach",
    });
    const callback = mocks.registerCommand.mock.calls.find(
      ([registered]) => registered === `wintestkit.${command}`,
    )?.[1];
    await callback?.();
    expect(mocks.showWarning).toHaveBeenCalledOnce();
    expect(mocks.request.mock.calls.map(([method]) => method)).toEqual([
      "app.status",
      ...methods,
    ]);
  });

  it("confirms a process that Launch mode did not start", async () => {
    mocks.readConfig.mockResolvedValue({ "app.path": "C:/Apps/Demo.exe", launch: "per-test" });
    mocks.request.mockResolvedValueOnce({ running: true, pids: [9, 10], owned: false, mainWindowTitle: "Demo [Preview]" });
    const callback = mocks.registerCommand.mock.calls.find(
      ([registered]) => registered === "wintestkit.closeApp",
    )?.[1];
    await callback?.();
    expect(mocks.showWarning).toHaveBeenCalledWith(expect.stringContaining("will close all its windows and lose unsaved work"), { modal: true }, "Close Demo");
    expect(mocks.request.mock.calls.map(([method]) => method)).toEqual([
      "app.status",
      "app.close",
    ]);
  });

  it("fails closed when attached app configuration cannot be read", async () => {
    mocks.readConfig.mockRejectedValueOnce(new Error("Unreadable config"));
    const callback = mocks.registerCommand.mock.calls.find(
      ([registered]) => registered === "wintestkit.closeApp",
    )?.[1];
    await callback?.();
    expect(mocks.showWarning).not.toHaveBeenCalled();
    expect(mocks.request).not.toHaveBeenCalled();
    expect(mocks.showError).toHaveBeenCalledWith("Couldn't close the application. Check the details and try again.", "Details", "Save diagnostics");
    expect(mocks.log.error).toHaveBeenCalledWith("Error: Unreadable config");
  });

  it("has a Windows testing manifest and configuration parser dependencies", () => {
    expect(manifest.engines.vscode).toBe("^1.106.0");
    expect(manifest.devDependencies["@types/vscode"]).toBe("1.106.0");
    expect(manifest.contributes.viewsContainers.secondarySidebar).toContainEqual(expect.objectContaining({ id: "wintestkit-properties" }));
    expect(manifest.contributes.views["wintestkit-properties"]).toContainEqual({ id: "wintestkit.properties", name: "Properties", type: "webview", when: "wintestkit.enabled" });
    expect(manifest.extensionDependencies).toContain("ms-python.python");
    expect(Object.keys(manifest.dependencies)).toEqual([
      "@vscode/python-extension",
      "smol-toml",
      "yaml",
    ]);
    const commandIds = manifest.contributes.commands.map(
      (command: { command: string }) => command.command,
    );
    expect(new Set(commandIds).size).toBe(commandIds.length);
  });
});
