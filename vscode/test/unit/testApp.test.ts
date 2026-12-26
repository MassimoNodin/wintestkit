import { readFileSync } from "node:fs";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as vscode from "vscode";
import type { ServerManager, Project } from "../../src/server/serverManager";
import {
  buildTestAppModel,
  type InterpreterView,
  interpreterTile,
  launchModeId,
  modeChoices,
} from "../../src/settings/testAppModel";
import type { ApplicationState } from "../../src/statusBar";
import * as configurationFiles from "../../src/settings/files";
import * as runningApps from "../../src/settings/runningApps";
import { initializeRunMode, pickedRunMode, setRunMode } from "../../src/testing/runMode";

const mocks = vi.hoisted(() => ({
  error: vi.fn(),
  useInterpreter: vi.fn(async () => undefined),
  request: vi.fn(),
  getServer: vi.fn(),
  statusItem: { hide: vi.fn(), show: vi.fn(), dispose: vi.fn(), text: "", tooltip: "" },
  findFiles: vi.fn(async (): Promise<{ path: string }[]> => []),
  showDocument: vi.fn(async () => undefined),
  openDialog: vi.fn(async (): Promise<{ fsPath: string }[] | undefined> => undefined),
}));
vi.mock("vscode", () => ({
  EventEmitter: class {
    private listeners = new Set<(value: unknown) => void>();
    event = (listener: (value: unknown) => void) => {
      this.listeners.add(listener);
      return { dispose: () => this.listeners.delete(listener) };
    };
    fire(value: unknown) {
      this.listeners.forEach((listener) => listener(value));
    }
    dispose() {
      this.listeners.clear();
    }
  },
  StatusBarAlignment: { Left: 1 },
  QuickPickItemKind: { Separator: -1 },
  Uri: { joinPath: () => ({ fsPath: "C:/no/python.svg" }) },
  RelativePattern: class {
    constructor(readonly base: unknown, readonly pattern: string) {}
  },
  workspace: {
    get isTrusted() {
      return true;
    },
    findFiles: mocks.findFiles,
    asRelativePath: (uri: { fsPath: string }) => uri.fsPath.replace("C:/work/", ""),
  },
  window: {
    showQuickPick: vi.fn(),
    showTextDocument: mocks.showDocument,
    showOpenDialog: mocks.openDialog,
    showErrorMessage: mocks.error,
    get activeTextEditor() {
      return undefined;
    },
    state: { focused: true },
    createStatusBarItem: () => mocks.statusItem,
    onDidChangeActiveTextEditor: () => ({ dispose() {} }),
    onDidChangeWindowState: () => ({ dispose() {} }),
    registerWebviewViewProvider: () => ({ dispose() {} }),
  },
  commands: {
    executeCommand: vi.fn(async () => undefined),
    registerCommand: () => ({ dispose() {} }),
  },
}));
vi.mock("../../src/python", () => ({
  describeInterpreter: vi.fn(async () => undefined),
  onDidChangeInterpreter: vi.fn(async () => ({ dispose() {} })),
}));
vi.mock("../../src/setup/venv", () => ({ useInterpreter: mocks.useInterpreter }));
import { StatusBar } from "../../src/statusBar";
import * as appIcon from "../../src/settings/appIcon";
import * as welcome from "../../src/settings/welcome";
import { describeInterpreter } from "../../src/python";
import { parseTestAppMessage, TestAppView } from "../../src/settings/testApp";
import { packageCompatibility } from "../../src/compatibility";
import { gatherHealth } from "../../src/setup/health";
import { compatibilityProblem } from "../../src/setup/problem";

const project = { name: "demo" };
const launchable = {
  "app.path": "C:/Apps/Demo.exe",
  launch: "per-test",
};
const attach = { "app.process": "CalculatorApp.exe", launch: "attach" };
const build = (
  config: Record<string, unknown>,
  state?: ApplicationState,
  extra: Partial<Parameters<typeof buildTestAppModel>[0]> = {},
) => buildTestAppModel({ project, trusted: true, config, state, ...extra });
const ids = (model: ReturnType<typeof build>) =>
  model.tiles.map((tile) => tile.id);

describe("Test Target tiles", () => {
  it.each(["interpreter", "package"] as const)(
    "shows only interpreter and initialization before a project exists on the %s step", (step) => {
      const strip = { state: "ok" as const, text: "wintestkit 0.1.1" };
      const model = buildTestAppModel({
        trusted: true, interpreter: { name: "Python", path: "C:/python.exe", strip },
        tour: {
          step, phase: "setup", kind: "todo", title: "Setup", text: "Instructions",
          lit: [], panel: false, buttons: [], canBack: false, canNext: false,
        },
      });
      expect(model.kind).toBe("app");
      expect(ids(model)).toEqual(["interpreter"]);
      expect(model.tiles[0].strip).toEqual(strip);
      expect(model.tiles[0].disabled).toBeUndefined();
    },
  );
  it.each(["interpreter", "package"] as const)(
    "keeps normal tiles and status while showing only the %s step's setup extras", (step) => {
      const strip = { state: "ok" as const, text: "wintestkit 0.1.1", tooltip: "Installed package" };
      const input = {
        interpreter: { name: "Python", version: "3.14.7", path: "C:/python.exe", strip },
        tour: {
          step, phase: "setup" as const, kind: "todo" as const, title: "Setup", text: "Instructions",
          lit: [], panel: false, buttons: [], canBack: false, canNext: false,
        },
      };
      const model = build(launchable, { running: false }, input);
      expect(ids(model)).toEqual(["interpreter", "app", "mode", "launch"]);
      expect(model.tiles[0]).toMatchObject({ title: "Python", subtitle: "Python 3.14.7" });
      expect(model.tiles[0].strip).toEqual(strip);
      expect(build(launchable, { running: false }, { ...input, tour: undefined }).tiles[0].strip).toEqual(strip);
    },
  );
  it("leaves a package problem to the checklist's step, and shows it on the Python tile otherwise", () => {
    const strip = { state: "missing" as const, text: "wintestkit not installed", action: { id: "installPackage" as const, label: "Install" } };
    const interpreter = { name: "Python", path: "C:/python.exe", strip };
    const tour = (step: "package" | "app") => ({
      step, phase: "setup" as const, kind: "todo" as const, title: "x", text: "y",
      checklist: { title: "x", done: 1, total: 7, rows: [] }, lit: [], panel: false, buttons: [], canBack: false, canNext: false,
    });
    expect(build(launchable, { running: false }, { interpreter, tour: tour("package") }).tiles[0].strip).toBeUndefined();
    expect(build(launchable, { running: false }, { interpreter, tour: tour("app") }).tiles[0].strip).toEqual(strip);
    expect(build(launchable, { running: false }, { interpreter }).tiles[0].strip).toEqual(strip);
    // An installed package is no problem, so its version stays.
    const fine = { ...interpreter, strip: { state: "ok" as const, text: "wintestkit 0.4.0" } };
    expect(build(launchable, { running: false }, { interpreter: fine, tour: tour("package") }).tiles[0].strip).toEqual(fine.strip);
  });
  it("offers Initialize project on the checklist before the project exists, and spins its button while it runs", () => {
    const row = { step: "project" as const, label: "Project", state: "open" as const, text: "Create it.", buttons: [{ id: "initProject" as const, label: "Initialize project", primary: true }] };
    const tour = {
      step: "project" as const, phase: "setup" as const, kind: "todo" as const,
      title: "Set up WinTestKit", text: "Create it.", lit: [], panel: false, buttons: [], canBack: false, canNext: false,
      checklist: { title: "Set up WinTestKit", done: 3, total: 7, rows: [row] },
    };
    const ready = buildTestAppModel({ trusted: true, tour });
    expect(ready.tiles.map((tile) => tile.id)).toEqual(["interpreter"]);
    expect(ready.tour).toBe(tour);
    const busy = buildTestAppModel({ trusted: true, tour, initializing: true });
    expect(busy.tiles.map((tile) => tile.id)).toEqual(["interpreter"]);
    expect(busy.tour?.checklist?.rows[0].buttons).toEqual([
      { id: "initProject", label: "Initializing project\u2026", primary: true, disabled: true, busy: true },
    ]);
    // The view that is shown is a copy: the plan itself still offers the button.
    expect(tour.checklist.rows[0].buttons[0]).not.toHaveProperty("busy");
    const initialized = buildTestAppModel({ trusted: true, project, tour });
    expect(ids(initialized)).toEqual(["interpreter", "app", "mode", "launch"]);
    expect(parseTestAppMessage({ type: "tile", id: "initProject" })).toEqual({ type: "tile", id: "initProject" });
    expect(parseTestAppMessage({ type: "tour", action: "initProject" })).toEqual({ type: "tour", action: "initProject" });
  });
  it("asks to choose an application instead of showing the starter placeholder", () => {
    const model = build({ "app.path": "C:/path/to/YourApp.exe" });
    expect(model.tiles.find((tile) => tile.id === "app")?.title).not.toBe("YourApp");
    expect(model.tiles.find((tile) => tile.id === "launch")?.disabled).toBe(true);
  });
  it("takes the menu and package source choices only as tile messages, never as a source message", () => {
    for (const id of ["appMenu", "pythonMenu", "packageSource"])
      expect(parseTestAppMessage({ type: "tile", id })).toEqual({ type: "tile", id });
    vi.stubGlobal("__WTK_DEV__", true);
    expect(parseTestAppMessage({ type: "packageSource", source: "local" })).toBeUndefined();
    expect(parseTestAppMessage({ type: "packageSource", source: "file:///evil" })).toBeUndefined();
    vi.unstubAllGlobals();
  });
  it("does not show project initialization before the guide reaches that step", () => {
    const model = buildTestAppModel({ trusted: true });
    expect(model.kind).toBe("empty");
    expect(model.tiles).toEqual([]);
    expect(model.message?.text).toContain("No WinTestKit project");
    expect(parseTestAppMessage({ type: "tile", id: "init" })).toBeUndefined();
  });
  it("shows no tiles in an untrusted workspace", () => {
    const model = buildTestAppModel({ project, trusted: false });
    expect(model.status.label).toBe("Workspace not trusted");
    expect(model.tiles).toEqual([]);
    expect(model.message?.tone).toBe("warn");
  });
  it("lays out interpreter, app, mode and launch tiles when stopped", () => {
    const model = build(launchable, { running: false });
    expect(model.status).toEqual({ label: "Stopped", tone: "idle" });
    expect(ids(model)).toEqual(["interpreter", "app", "mode", "launch"]);
    const [interpreter, app, mode, launch] = model.tiles;
    expect(app).toMatchObject({ title: "Demo", chevron: true });
    expect(app.tooltip).toContain("C:/Apps/Demo.exe");
    expect(mode).toMatchObject({
      overline: "Testing tab runs",
      title: "Start a fresh copy for each test",
      codicon: "rocket",
      chevron: true,
    });
    expect(interpreter).toMatchObject({ title: "Select interpreter", codicon: "server-environment", tone: "warn" });
    expect(launch).toMatchObject({ title: "Launch Demo", tone: "launch" });
    expect(launch.disabled).toBeFalsy();
  });
  it("offers launch for tests first by default, and treats the removed per-session value the same", () => {
    expect(modeChoices.map((mode) => [mode.id, mode.title])).toEqual([
      ["per-test", "Start a fresh copy for each test"],
      ["attach", "Use the running app"],
    ]);
    expect(
      build({ "app.path": "C:/Apps/Demo.exe" }, { running: false }).tiles[2],
    ).toMatchObject({ overline: "Testing tab runs", title: "Start a fresh copy for each test", codicon: "rocket" });
    expect(build(attach, { running: false }).tiles[2]).toMatchObject({
      overline: "Testing tab runs",
      title: "Use the running app",
      codicon: "link",
    });
    expect(
      build({ ...launchable, launch: "per-session" }, { running: false }).tiles[2]
        .title,
    ).toBe("Start a fresh copy for each test");
    expect(launchModeId(undefined)).toBe("per-test");
    expect(launchModeId("per-session")).toBe("per-test");
    expect(launchModeId("attach")).toBe("attach");
  });
  it("shows the Python interpreter as the first tile, and what is wrong with it", () => {
    const tile = (interpreter?: Parameters<typeof interpreterTile>[0]) =>
      build(launchable, { running: false }, { interpreter }).tiles[0];
    expect(tile({ name: ".venv", version: "3.13.5", path: "C:/work/.venv/Scripts/python.exe" })).toMatchObject({
      id: "interpreter",
      title: ".venv",
      subtitle: "Python 3.13.5",
      codicon: "server-environment",
      tone: "project",
      chevron: true,
      trailing: "list-selection",
    });
    expect(tile({ name: ".venv", path: "C:/p.exe" }).subtitle).toBeUndefined();
    expect(tile({ name: ".venv", path: "C:/p.exe", overridden: true }).tooltip).toContain("wintestkit.pythonPath");
    // Whether the package is installed is the strip under the tile; the tile itself only changes interpreter.
    const strip = { state: "missing" as const, text: "wintestkit not installed", action: { id: "installPackage" as const, label: "Install" } };
    const bare = tile({ name: "base", version: "3.12.1", path: "C:/py/python.exe", strip });
    expect(bare).toMatchObject({ id: "interpreter", subtitle: "Python 3.12.1", strip });
    expect(bare.tooltip).toContain("C:/py/python.exe");
    expect(bare.alert).toBeUndefined();
    expect(parseTestAppMessage({ type: "tile", id: "installPackage" })).toEqual({ type: "tile", id: "installPackage" });
    expect(tile(undefined)).toMatchObject({ title: "Select interpreter", tone: "warn" });
    // The Python logo is the tile's picture, in every state.
    const logo = "data:image/svg+xml;base64,AAAA";
    expect(interpreterTile({ name: ".venv", path: "C:/p.exe" }, logo).icon).toBe(logo);
    expect(interpreterTile(undefined, logo).icon).toBe(logo);
    expect(build(launchable, { running: false }, { pythonIcon: logo }).tiles[0].icon).toBe(logo);
    expect(buildTestAppModel({ blocker: { title: "x", detail: "y" }, pythonIcon: logo, trusted: true }).tiles[0].icon).toBe(logo);
    expect(parseTestAppMessage({ type: "tile", id: "interpreter" })).toEqual({ type: "tile", id: "interpreter" });
    expect(parseTestAppMessage({ type: "tile", id: "nothing" })).toBeUndefined();
  });
  it("shows pids on the app tile and restart and close when running", () => {
    const model = build(launchable, {
      running: true,
      pids: [12, 34],
      mainWindowTitle: "Demo window",
    });
    expect(model.status).toEqual({ label: "Running", tone: "ok" });
    expect(model.tiles[1].subtitle).toBe("PIDs 12, 34");
    expect(ids(model)).toEqual(["interpreter", "app", "mode", "restart", "close"]);
    expect(model.tiles.at(-1)).toMatchObject({ tone: "stop" });
  });
  describe("companion processes", () => {
    const withCompanions = { ...launchable, "app.companions": ["Helper.exe", "Viewer"] };
    it("lists nothing under the app tile without companions", () => {
      expect(build(launchable, { running: true, pids: [12] }).tiles[1]).not.toHaveProperty("companions");
    });
    it("lists each companion under the app tile with its processes while the app runs", () => {
      const tile = build(
        withCompanions,
        { running: true, pids: [12], companions: [{ process: "Helper.exe", pids: [40, 41] }, { process: "Viewer.exe", pids: [] }] },
        { companionIcons: { "Helper.exe": "data:image/png;base64,AAAA" } },
      ).tiles[1];
      expect(tile.subtitle).toBe("PID 12");
      expect(tile.companions).toEqual([
        expect.objectContaining({ process: "Helper.exe", title: "Helper", status: "PIDs 40, 41", running: true, icon: "data:image/png;base64,AAAA" }),
        expect.objectContaining({ process: "Viewer", title: "Viewer", status: "Not running", running: false, icon: undefined }),
      ]);
      expect(tile.companions?.[0].tooltip).toBe(
        "Helper.exe belongs to Demo: Spy shows and picks its windows along with Demo, and closing Demo closes it too.\nClick to change the companion processes.",
      );
    });
    it("says that a companion was started before the app, instead of not running", () => {
      const tile = build(withCompanions, {
        running: true,
        pids: [12],
        companions: [{ process: "Helper.exe", pids: [], earlierPids: [7] }, { process: "Viewer.exe", pids: [40], earlierPids: [8, 9] }],
      }).tiles[1];
      expect(tile.companions).toEqual([
        expect.objectContaining({ process: "Helper.exe", status: "Started before the app", running: true }),
        expect.objectContaining({ process: "Viewer", status: "PID 40", running: true }),
      ]);
      expect(tile.companions?.[0].tooltip).toContain(
        "\nAlready running before Demo started, so not counted as part of it and left open when it closes: PID 7.\n",
      );
      expect(tile.companions?.[1].tooltip).toContain("left open when it closes: PIDs 8, 9.");
    });
    it("counts the inspector connections of the app and of each companion", () => {
      const sessions = { 12: { count: 2, limit: 4 }, 40: { count: 1, limit: 4 } };
      const state = { running: true, pids: [12], companions: [{ process: "Helper.exe", pids: [40] }, { process: "Viewer.exe", pids: [] }], sessions };
      for (const launch of ["per-test", "attach"]) {
        const tile = build({ ...withCompanions, launch }, state).tiles[1];
        expect(tile.sessions?.text).toBe("2/4");
        expect(tile.companions?.map((row) => row.sessions?.text)).toEqual(["1/4", undefined]);
      }
      expect(build(withCompanions, { ...state, running: false }).tiles[1].sessions).toBeUndefined();
    });
    it("shows the companions without a status while the app is stopped", () => {
      const rows = build(withCompanions, { running: false }).tiles[1].companions;
      expect(rows?.map((row) => [row.title, row.status, row.running])).toEqual([
        ["Helper", "", false],
        ["Viewer", "", false],
      ]);
    });
  });
  it("lets the application be changed while it runs, and says it stays open", () => {
    const running = build(launchable, { running: true, pids: [12] }).tiles[1];
    expect(running.locked).toBeUndefined();
    expect(running).toMatchObject({ chevron: true, trailing: "list-selection" });
    expect(running.tooltip).toContain("stays open");
    const stopped = build(launchable, { running: false }).tiles[1];
    expect(stopped.locked).toBeUndefined();
    expect(stopped).toMatchObject({ chevron: true, trailing: "list-selection" });
    expect(stopped.tooltip).not.toContain("stays open");
  });
  it("marks the mode tile and explains it after a test run failed in attach mode", () => {
    const failed = { running: false, attachFailure: { at: 1 } };
    const model = build(attach, failed);
    const mode = model.tiles[2];
    expect(mode).toMatchObject({
      overline: "Testing tab runs",
      title: "Use the running app",
      subtitle: "CalculatorApp wasn't running",
      codicon: "warning",
      tone: "stop",
      alert: true,
    });
    expect(mode.tooltip).toContain("CalculatorApp wasn't running");
    expect(model.status).toEqual({ label: "Tests need the app running", tone: "error" });
    expect(model.message).toMatchObject({
      tone: "error",
      actions: [{ id: "refresh", label: "Refresh" }],
    });
    expect(model.message?.text).toContain("CalculatorApp wasn't running");
    expect(model.message).toMatchObject({ icon: "warning", dismiss: "dismiss" });
    expect(model.badge).toContain("CalculatorApp wasn't running");
    expect(build(attach, { running: false }).badge).toBeUndefined();
    expect(parseTestAppMessage({ type: "tile", id: "dismiss" })).toEqual({ type: "tile", id: "dismiss" });
    // It stops describing the app once it runs, or when the mode is no longer attach.
    expect(build(attach, { running: true, pids: [5], attachFailure: { at: 1 } }).tiles[2].alert).toBeUndefined();
    expect(build(launchable, failed).tiles[2].alert).toBeUndefined();
    expect(build(attach, { running: false }).tiles[2].alert).toBeUndefined();
  });
  it("shows the last run as a closable notice with a report button, alongside other messages", () => {
    const model = build(launchable, { running: false }, { lastRun: { passed: 6, failed: 0, at: 1000, report: "/r/index.html" } });
    expect(model.lastRun).toEqual({ passed: 6, failed: 0, at: 1000, report: true, open: "openReport", dismiss: "dismissRun" });
    expect(build(launchable, { running: false }, { lastRun: { passed: 1, failed: 2, at: 1 } }).lastRun?.report).toBe(false);
    expect(build(launchable, { running: false }).lastRun).toBeUndefined();
    const failed = build(attach, { running: false, attachFailure: { at: 1 } }, { lastRun: { passed: 0, failed: 1, at: 1 } });
    expect(failed.message?.dismiss).toBe("dismiss");
    expect(failed.lastRun).toMatchObject({ failed: 1, dismiss: "dismissRun" });
    expect(buildTestAppModel({ trusted: true, lastRun: { passed: 1, failed: 0, at: 1 } }).lastRun).toBeUndefined();
    expect(parseTestAppMessage({ type: "tile", id: "openReport" })).toEqual({ type: "tile", id: "openReport" });
    expect(parseTestAppMessage({ type: "tile", id: "dismissRun" })).toEqual({ type: "tile", id: "dismissRun" });
  });
  it("shows the setup checklist beside the tiles, without dimming any of them", () => {
    const tour = {
      step: "app" as const,
      phase: "setup" as const,
      kind: "todo" as const,
      title: "Set up WinTestKit",
      text: "Which app do your tests drive?",
      lit: [],
      panel: false,
      buttons: [],
      canBack: false,
      canNext: false,
    };
    const model = build(launchable, { running: false }, { tour });
    expect(model.tour).toBe(tour);
    expect(ids(model)).toEqual(["interpreter", "app", "mode", "launch"]);
    expect(model.message).toBeUndefined();
    const early = buildTestAppModel({ trusted: true, tour });
    expect(early.tour).toBe(tour);
    expect(early.tiles.map((tile) => tile.id)).toEqual(["interpreter"]);
    for (const action of ["browseApp", "pickRunningApp", "confirmMode", "modePerTest", "modeAttach", "inspectApp", "openTests", "skip", "close"])
      expect(parseTestAppMessage({ type: "tour", action })).toEqual({ type: "tour", action });
    // The buttons that belonged to the old one-step-per-screen tour are gone.
    for (const action of ["pickApp", "changeMode", "continueExtras", "openTesting"])
      expect(parseTestAppMessage({ type: "tour", action })).toBeUndefined();
    expect(parseTestAppMessage({ type: "tour", action: "rm -rf" })).toBeUndefined();
  });
  it("has no Resume setup: Open Setup Guide brings the checklist back", () => {
    expect(JSON.stringify(build(launchable, { running: false }))).not.toContain("resume");
    expect(parseTestAppMessage({ type: "tile", id: "resumeSetup" })).toBeUndefined();
  });
  it("shows a problem found after setup in the box, with its step's buttons, and never beside the checklist", () => {
    const issue = {
      step: "app" as const, tone: "error" as const, text: "The app chosen for this project can't be found. Choose it again.",
      actions: [{ id: "browseApp" as const, label: "Browse for .exe", tour: true }, { id: "pickRunningApp" as const, label: "Pick a running app", tour: true }],
      details: ["Demo.exe not found."],
    };
    const model = build(launchable, { running: false, failure: { action: "launch", message: "timed out", at: 1 } }, { issue });
    expect(model.message).toEqual({ tone: "error", text: issue.text, actions: issue.actions, details: issue.details });
    const tour = { step: "app" as const, phase: "setup" as const, kind: "attention" as const, title: "x", text: "y", checklist: { title: "x", done: 4, total: 7, rows: [] }, lit: [], panel: false, buttons: [], canBack: false, canNext: false };
    expect(build(launchable, { running: false }, { issue, tour }).message).toBeUndefined();
  });
  it("offers only the Enable button until the workspace is enabled, and says what it does", () => {
    const model = buildTestAppModel({
      enabled: false,
      trusted: true,
      project,
      lastRun: { passed: 1, failed: 0, at: 1 },
    });
    expect(model.kind).toBe("disabled");
    expect(model.tiles.map((tile) => tile.id)).toEqual(["enable"]);
    expect(model.tiles[0].title).toBe("Enable for this workspace");
    expect(model.welcome).toMatchObject({ title: "WinTestKit", text: "UI tests for Windows desktop apps, written in Python." });
    expect(model.welcome?.note).toContain("It installs nothing and changes no files.");
    expect(model.welcome?.features.items.map((item) => item.title)).toEqual(["Spy", "Pages and flows", "Runs and reports"]);
    expect(model.message).toBeUndefined();
    expect(model.lastRun).toBeUndefined();
    expect(parseTestAppMessage({ type: "tile", id: "enable" })).toEqual({ type: "tile", id: "enable" });
    const on = build(launchable, { running: false }, { enabled: true });
    expect(on.kind).toBe("app");
    expect(on.welcome).toBeUndefined();
  });
  it("shows the projects in the open folders before it is enabled", () => {
    const workspace = (found?: Parameters<typeof buildTestAppModel>[0]["found"], projectIcons = {}) =>
      buildTestAppModel({ enabled: false, trusted: true, found, projectIcons }).welcome!.workspace;
    expect(workspace()).toEqual({ title: "In this workspace", reading: true, cards: [] });
    const orders = { name: "orders", app: "Orders", appSource: "C:/Apps/Orders.exe", pages: 12, flows: 1, tests: 0 };
    expect(workspace({ folders: ["orders"], projects: [orders] }, { "C:/Apps/Orders.exe": "data:image/png;base64,AA==" })).toEqual({
      title: "In this workspace",
      cards: [{
        title: "orders", folder: undefined, text: "Tests Orders", icon: "data:image/png;base64,AA==", codicon: "window",
        counts: [{ codicon: "list-tree", text: "12 page files" }, { codicon: "run-all", text: "1 flow file" }],
      }],
    });
    const several = workspace({
      folders: ["work"],
      projects: [
        { ...orders, folder: "apps/orders" },
        { name: "new", folder: "apps/new", pages: 0, flows: 0, tests: 0 },
        { name: "old", folder: "apps/old", invalid: true, pages: 0, flows: 0, tests: 0 },
      ],
    });
    expect(several.title).toBe("3 projects in this workspace");
    expect(several.cards.map((card) => [card.folder, card.text, card.codicon])).toEqual([
      ["apps/orders", "Tests Orders", "window"],
      ["apps/new", "No app chosen yet", "window"],
      ["apps/old", "Its settings file has a mistake in it", "warning"],
    ]);
  });
  it("says what the setup does when the open folders have no project", () => {
    const card = (folders: string[]) =>
      buildTestAppModel({ enabled: false, trusted: true, found: { folders, projects: [] } }).welcome!.workspace.cards;
    expect(card(["shop"])).toMatchObject([{ title: "shop", text: "No UI tests here yet. The setup creates the first one." }]);
    expect(card(["shop", "tools"])).toMatchObject([{ title: "2 folders", text: expect.stringContaining("in the folder you choose") }]);
    expect(card([])).toMatchObject([{ title: "No folder is open", text: "Open the folder for your tests first." }]);
  });
  it("is the interpreter and the setup box while WinTestKit cannot work and the checklist is not shown", () => {
    const blocker = { title: "The wintestkit package", detail: "It is not installed in C:/py/python.exe" };
    const issue = {
      step: "package" as const, tone: "warn" as const, text: "venv doesn't have WinTestKit yet. Install it, or choose another Python.",
      actions: [{ id: "installPackage" as const, label: "Install WinTestKit" }, { id: "interpreter" as const, label: "Choose Python" }], details: [],
    };
    const model = buildTestAppModel({ blocker, issue, trusted: true, project, config: launchable, lastRun: { passed: 1, failed: 0, at: 1 } });
    expect(model.kind).toBe("blocked");
    expect(model.tiles.map((tile) => tile.id)).toEqual(["interpreter", "saveDiagnostics"]);
    expect(model.message).toEqual({ tone: "warn", text: issue.text, actions: issue.actions, details: undefined });
    expect(model.lastRun).toBeUndefined();
    // With the tour showing there is no need for the button: the tour is the way forward.
    const touring = buildTestAppModel({
      blocker,
      trusted: true,
      project,
      config: launchable,
      tour: { step: "package", phase: "setup", kind: "todo", title: "x", text: "y", lit: [], panel: false, buttons: [], canBack: false, canNext: false },
    });
    expect(touring.kind).toBe("app");
  });
  describe("when tests use the running app", () => {
    const calc = { "app.process": "calc.exe", launch: "attach" };
    const calcWithExe = { ...calc, "app.path": "C:/Apps/calc.exe" };
    const running = { running: true, pids: [5], mainWindowTitle: "Calculator" };
    const menuLabels = (model: ReturnType<typeof build>) => model.tiles[1].menu?.items.map((item) => item.label);

    it("shows only Python, the app and the mode while the app runs, with no Restart or Close tile", () => {
      const model = build(calcWithExe, running);
      expect(ids(model)).toEqual(["interpreter", "app", "mode"]);
      expect(model.tiles[1]).toMatchObject({ title: "calc", subtitle: "\u25cf Running", subtitleTone: "ok" });
      expect(model.message).toBeUndefined();
    });
    it("lists the app's actions in its menu, in order, and offers a restart only with an executable", () => {
      const model = build(calcWithExe, running);
      expect(model.tiles[1].menu).toEqual({
        open: "appMenu",
        title: "App actions",
        tooltip: "App actions",
        items: [
          { id: "refresh", label: "Refresh" },
          { id: "close", label: "Close calc\u2026" },
          { id: "restart", label: "Restart calc\u2026" },
          { id: "launchElevated", label: "Restart calc as administrator\u2026" },
          { id: "app", label: "Choose another app" },
        ],
      });
      expect(menuLabels(build(calc, running))).toEqual(["Refresh", "Close calc\u2026", "Choose another app"]);
    });
    it("lists the companion processes only when the project has them", () => {
      const withCompanions = { ...calcWithExe, "app.companions": ["Helper.exe"] };
      expect(menuLabels(build(withCompanions, running))).toEqual([
        "Refresh", "Close calc\u2026", "Restart calc\u2026", "Restart calc as administrator\u2026", "Choose another app", "Companion processes",
      ]);
      expect(build(withCompanions, running).tiles[1].menu?.items.at(-1)?.id).toBe("companions");
      expect(menuLabels(build(calcWithExe, running))).not.toContain("Companion processes");
    });
    it("runs the commands the tiles ran: Close is the Close tile, which keeps its unsaved-work warning", () => {
      const items = build(calcWithExe, running).tiles[1].menu?.items.map((item) => item.id);
      expect(items).toEqual(["refresh", "close", "restart", "launchElevated", "app"]);
      for (const id of items ?? []) expect(parseTestAppMessage({ type: "tile", id })).toEqual({ type: "tile", id });
      const source = readFileSync("src/extension.ts", "utf8");
      expect(source).toContain("will close all its windows and lose unsaved work");
      expect(source).toMatch(/"wintestkit\.closeApp": \(target\) => changeApp\(\["app\.close"\], target\)/);
    });
    it("keeps the menu while the app is not running, without Close, and says what the tests will do", () => {
      const model = build(calcWithExe, { running: false });
      expect(ids(model)).toEqual(["interpreter", "app", "mode"]);
      expect(model.tiles[1]).toMatchObject({ title: "calc", subtitle: "Not running" });
      expect(model.tiles[1].subtitleTone).toBeUndefined();
      expect(model.tiles[1].menu).toMatchObject({ open: "appMenu", title: "App actions" });
      expect(menuLabels(model)).toEqual(["Refresh", "Start calc", "Start calc as administrator\u2026", "Choose another app"]);
      expect(menuLabels(build(calc, { running: false }))).toEqual(["Refresh", "Choose another app"]);
      expect(menuLabels(build({ ...calcWithExe, "app.companions": ["Helper.exe"] }, { running: false }))).toEqual([
        "Refresh", "Start calc", "Start calc as administrator\u2026", "Choose another app", "Companion processes",
      ]);
      expect(model.message).toMatchObject({
        tone: "warn",
        text: "calc isn't running. Start it to run tests.",
        actions: [{ id: "launch", label: "Start calc" }, { id: "refresh", label: "Refresh" }],
      });
      expect(model.status.label).toBe("Waiting for the app");
    });
    it("offers Start only when an executable is configured", () => {
      expect(build(calc, { running: false }).message?.actions).toEqual([{ id: "refresh", label: "Refresh" }]);
      expect(build(calcWithExe, { running: false }).message?.actions?.map((action) => action.label)).toEqual(["Start calc", "Refresh"]);
      expect(build(calc, { running: false }).message?.text).toBe("calc isn't running. Start it yourself to run tests.");
    });
    it("says nothing about an app that is not chosen yet", () => {
      const model = build({ launch: "attach" }, { running: false });
      expect(ids(model)).toEqual(["interpreter", "app", "mode"]);
      expect(model.message).toBeUndefined();
    });
    it("words the mode tile as a setting for test runs, not as a button", () => {
      const mode = build(calc, running).tiles[2];
      expect(mode).toMatchObject({ id: "mode", overline: "Testing tab runs", title: "Use the running app", chevron: true });
      expect(mode.subtitle).toBeUndefined();
      expect(mode.tooltip).toBe("When you run tests from the Testing tab, they use the app that is already running. They never start or close it.\nRuns from a terminal or CI use launch in wintestkit.yaml.");
      const fresh = build(launchable, { running: false }).tiles[2];
      expect(fresh).toMatchObject({ overline: "Testing tab runs", title: "Start a fresh copy for each test" });
      expect(fresh.tooltip).toBe("When you run tests from the Testing tab, each test starts a fresh copy of the app and closes it afterwards.\nRuns from a terminal or CI use launch in wintestkit.yaml.");
    });
    it("keeps Restart and Close out of the progress tiles too", () => {
      const closing = build(calcWithExe, { running: true, transition: { action: "close", kind: "stopping", since: 1 } });
      expect(ids(closing).slice(3)).toEqual(["close"]);
      const starting = build(calcWithExe, { running: false, transition: { action: "launch", kind: "starting", since: 1 } });
      expect(ids(starting).slice(3)).toEqual(["launch"]);
    });
  });
  it("keeps Launch and Close tiles in the mode that starts a fresh copy for each test", () => {
    const stopped = build(launchable, { running: false });
    expect(ids(stopped).slice(3)).toEqual(["launch"]);
    expect(stopped.tiles[3].title).toBe("Launch Demo");
    expect(stopped.tiles[1].menu).toBeUndefined();
    const running = build(launchable, { running: true, pids: [5] });
    expect(ids(running).slice(3)).toEqual(["restart", "close"]);
    expect(running.tiles[1].menu).toBeUndefined();
    expect(running.message).toBeUndefined();
  });
  describe("the administrator checkbox on Launch and Restart", () => {
    const tile = (state: Record<string, unknown>, administrator = false, config: Record<string, unknown> = launchable) =>
      buildTestAppModel({ project: { name: "demo" }, trusted: true, config, state: state as never, administrator }).tiles[3];
    const failure = { action: "launch", message: "No", at: 1 };
    const starts = [{ running: false }, { running: false, failure }, { running: true, pids: [5] }];
    it("says under Launch, Try again and Restart that the app starts as administrator, only while it is on", () => {
      for (const state of starts) {
        const administrator = { available: true, tooltip: "Run Demo as administrator" };
        expect(tile({ ...state, elevated: true }, true)).toMatchObject({ administrator: { ...administrator, on: true }, subtitle: "as administrator" });
        const off = tile({ ...state, elevated: true });
        expect([off.administrator, off.subtitle]).toEqual([{ ...administrator, on: false }, undefined]);
      }
    });
    it("is grey and off while VS Code isn't administrator, even when it was on before", () => {
      for (const state of starts) {
        const { administrator, subtitle } = tile({ ...state, elevated: false }, true);
        expect([administrator, subtitle]).toEqual([{ on: false, available: false, tooltip: "Needs VS Code as administrator. Click to restart it." }, undefined]);
      }
    });
    it("is not there without an app to start", () => {
      expect(tile({ running: false }, true, { launch: "attach" })?.administrator).toBeUndefined();
      expect(parseTestAppMessage({ type: "tile", id: "administrator" })).toEqual({ type: "tile", id: "administrator" });
    });
  });
  it("shows the shield on an app that runs as administrator; it says why nothing works on it", () => {
    const blocked = { running: true, pids: [5], elevated: false, appElevated: true, blocked: true };
    const model = build(launchable, blocked as never);
    const text = "Demo runs as administrator and VS Code doesn't, so Windows blocks the Spy, checks and tests. Restart VS Code as administrator, or close Demo and start it normally.";
    expect([model.message, model.tiles[1].shield]).toEqual([undefined, text]);
    for (const tile of model.tiles.slice(3)) {
      expect(tile).toMatchObject({
        locked: true,
        tooltip: "Demo runs as administrator and VS Code doesn't, so WinTestKit can't close it. Close it yourself, or restart VS Code as administrator.",
      });
      expect(tile.administrator).toBeUndefined();
    }
    const attached = build({ ...launchable, launch: "attach" }, blocked as never);
    expect([attached.message, attached.tiles[1].shield]).toEqual([undefined, text]);
    expect(attached.tiles[1].menu?.items.map((item) => item.label)).toEqual(["Refresh", "Choose another app"]);
    // Where VS Code is administrator too, everything works on it.
    expect(build(launchable, { running: true, pids: [5], elevated: true, appElevated: true } as never).tiles[1].shield).toBe("Demo runs as administrator.");
    for (const state of [{ running: true, pids: [5], elevated: true, appElevated: false }, { running: false, appElevated: true }])
      expect(build(launchable, state as never).tiles[1].shield).toBeUndefined();
  });
  it("names the app by its process or exe name everywhere, never by its window title", () => {
    const config = { "app.process": "calc.exe", "app.path": "C:/Apps/Calculator Pro/calc.exe", launch: "attach" };
    const lines = (model: ReturnType<typeof build>) => JSON.stringify([
      model.tiles.map((tile) => [tile.title, tile.subtitle, tile.menu?.items.map((item) => item.label)]),
      model.message?.text, model.message?.actions, model.badge,
    ]);
    const texts = [
      lines(build(config, { running: true, pids: [5], mainWindowTitle: "Untitled - Calculator" })),
      lines(build(config, { running: false, mainWindowTitle: "Untitled - Calculator" })),
      lines(build(config, { running: false, attachFailure: { at: 1 } })),
      lines(build({ ...config, launch: "per-test" }, { running: false, failure: { action: "launch", message: "no window", at: 1 } })),
      lines(build({ ...config, launch: "per-test" }, { running: false })),
    ];
    for (const text of texts) {
      expect(text).not.toContain("Calculator");
      expect(text).not.toContain("calc.exe");
      expect(text).toContain("calc");
    }
    expect(build({ "app.path": "C:/Apps/Demo.exe", launch: "attach" }, { running: true, pids: [1], mainWindowTitle: "Window title" }).tiles[1].title).toBe("Demo");
  });
  it("explains that starting a fresh copy needs an executable instead of saying it attaches", () => {
    const model = build(
      { "app.process": "CalculatorApp.exe", launch: "per-test" },
      { running: false },
    );
    expect(model.status.label).toBe("Needs an executable");
    expect(model.message?.text).toContain("Tests start a fresh copy of CalculatorApp");
    expect(model.message?.text).not.toContain("attaches");
    expect(ids(model).slice(3)).toEqual(["refresh"]);
  });
  describe("loading state shown in the clicked button", () => {
    const during = (
      action: "launch" | "restart" | "close",
      kind: "starting" | "stopping",
      stage?: "process" | "window",
      config: Record<string, unknown> = launchable,
    ) =>
      build(config, {
        running: kind === "stopping",
        transition: { action, kind, since: 1_000, stage },
      });
    const tail = (model: ReturnType<typeof during>) => model.tiles.slice(3);

    it("turns Launch into a spinning Starting tile with a simple status", () => {
      const first = during("launch", "starting");
      expect(first.status).toEqual({ label: "Starting…", tone: "busy" });
      expect(tail(first)).toEqual([
        expect.objectContaining({
          id: "launch",
          title: "Starting…",
          subtitle: "Starting process",
          codicon: "loading",
          busy: true,
          disabled: true,
        }),
      ]);
      expect(tail(during("launch", "starting", "process"))[0].subtitle).toBe(
        "Waiting for app",
      );
      expect(tail(during("launch", "starting", "window"))[0].subtitle).toBe(
        "Waiting for window",
      );
    });
    it("shows Restarting on the restart tile, closing first and then starting", () => {
      const closing = during("restart", "stopping");
      expect(closing.status.label).toBe("Restarting…");
      expect(tail(closing)).toEqual([
        expect.objectContaining({
          id: "restart",
          title: "Restarting…",
          subtitle: "Closing windows",
          busy: true,
        }),
        expect.objectContaining({
          id: "close",
          title: "Close",
          disabled: true,
        }),
      ]);
      expect(tail(during("restart", "starting", "window"))[0]).toMatchObject({
        title: "Restarting…",
        subtitle: "Waiting for window",
      });
    });
    it("shows Closing on the close tile and keeps Restart disabled beside it", () => {
      const model = during("close", "stopping");
      expect(model.status.label).toBe("Closing…");
      expect(tail(model)).toEqual([
        expect.objectContaining({
          id: "restart",
          title: "Restart",
          disabled: true,
        }),
        expect.objectContaining({
          id: "close",
          title: "Closing…",
          subtitle: "Closing windows",
          busy: true,
        }),
      ]);
      expect(
        ids(during("close", "stopping", undefined, attach)).slice(3),
      ).toEqual(["close"]);
    });
    it("has no separate progress section below the tiles", () => {
      const model = during("launch", "starting", "window");
      expect(model).not.toHaveProperty("progress");
      expect(model.message).toBeUndefined();
    });
  });
  it("says a failed launch once and folds its technical line away", () => {
    const fail = (message: string) => build(launchable, { running: false, failure: { action: "launch", message, at: 1 } }).message;
    expect(fail("Demo closed without showing a window. Check that it opens on its own.\nDetails: waited 30s; new windows: none.")).toMatchObject({
      text: "Demo closed without showing a window. Check that it opens on its own.",
      details: ["Waited 30s; new windows: none."],
    });
    expect(fail("access denied")).toMatchObject({ text: "Demo did not start: access denied" });
    expect(fail("access denied")?.details).toBeUndefined();
  });
  it("shows a failed launch with the reason, a way to retry and the output", () => {
    const model = build(launchable, {
      running: false,
      failure: {
        action: "launch",
        message: "Demo.exe did not show a window within 30s",
        at: 1,
      },
    });
    expect(model.status).toEqual({ label: "Failed", tone: "error" });
    expect(model.message?.text).toBe("Demo.exe did not show a window within 30s");
    expect(model.message?.action).toEqual({
      id: "output",
      label: "Show output",
    });
    expect(model.tiles.at(-1)).toMatchObject({
      id: "launch",
      title: "Try again",
    });
  });
  it("does not mistake a server error for a stopped application", () => {
    const model = build(launchable, {
      running: false,
      error: "Server disconnected",
    });
    expect(model.status.label).toBe("Status unavailable");
    expect(model.message).toMatchObject({
      tone: "error",
      text: "Server disconnected",
    });
    expect(model.tiles.at(-1)).toMatchObject({ id: "refresh", title: "Retry" });
  });
  it("asks which application to test when none is configured", () => {
    const model = build({ launch: "attach" }, { running: false });
    expect(model.tiles[1]).toMatchObject({
      id: "app",
      title: "Choose app",
      chevron: true,
    });
    expect(ids(model)).toEqual(["interpreter", "app", "mode"]);
    expect(model.message).toBeUndefined();
  });
  it("reports a configuration error instead of a stale status", () => {
    const model = buildTestAppModel({
      project,
      trusted: true,
      configError: "Error: bad yaml",
    });
    expect(model.status.label).toBe("Configuration error");
    expect(model.message?.text).toContain("bad yaml");
  });
});

describe("Test Target messages and manifest", () => {
  it("offers an environment check only for a classified environment failure", () => {
    const failed = buildTestAppModel({
      project,
      trusted: true,
      config: launchable,
      state: {
        running: false,
        failure: {
          action: "launch",
          message: "UI Automation is unavailable",
          environment: true,
          at: 0,
        },
      },
    });
    expect(failed.message?.action).toEqual({
      id: "doctor",
      label: "Check Environment",
    });
    expect(failed.message?.text).toContain("UI Automation is unavailable");
    expect(parseTestAppMessage({ type: "tile", id: "doctor" })).toEqual({
      type: "tile",
      id: "doctor",
    });
  });
  it("shows what each tile opens with its trailing icon", () => {
    const [interpreter, app, mode] = build(launchable, { running: false }).tiles;
    expect(interpreter).toMatchObject({ chevron: true, trailing: "list-selection" });
    expect(app).toMatchObject({ chevron: true, trailing: "list-selection" });
    expect(mode).toMatchObject({ chevron: true, trailing: "list-selection" });
    expect(build({}, { running: false }).tiles[1].trailing).toBe("list-selection");
  });
  it("clears the activity bar badge when the extension shuts down", () => {
    const projects = { onDidChange: () => ({ dispose() {} }), all: [] };
    const status = { onDidChangeApplication: () => ({ dispose() {} }) };
    const view = new TestAppView(projects as never, status as never, {} as never, {} as never);
    const fake = { badge: { value: 1, tooltip: "The last test run failed" } };
    (view as unknown as { view: typeof fake }).view = fake;
    view.dispose();
    expect(fake.badge).toBeUndefined();
  });
  it("builds the package strip from the setup problem", async () => {
    const health = await gatherHealth({
      interpreter: async () => "C:/py/python.exe", interpreterExists: () => true,
      packageInfo: async () => ({ installed: true, version: "0.1.1rc1" }),
      doctor: async () => [], project: async () => undefined, appRunning: () => false,
    });
    const problem = compatibilityProblem(health.package.issue ?? packageCompatibility("0.1.1rc1")!, { python: "venv", path: "C:/py/python.exe" });
    const setup = { health, installer: { busy: false }, interpreterName: "venv", problem, onDidChange: () => ({ dispose() {} }) };
    const projects: { root: { fsPath: string } }[] = [];
    const server = { problem: undefined as unknown };
    const view = new TestAppView({ onDidChange: () => ({ dispose() {} }), all: projects } as never, { onDidChangeApplication: () => ({ dispose() {} }) } as never, { problem: () => server.problem } as never, {} as never, undefined, setup as never);
    const strip = (view as unknown as { packageStatus(): unknown }).packageStatus();
    // The strip says what is wrong and carries the fix, next to the Python it fixes.
    expect(strip).toEqual({ state: "error", text: problem.title, tooltip: problem.message, action: { id: "installPackage", label: "Upgrade WinTestKit" } });
    // Just installed: the strip waits for the checks and doesn't offer the install again.
    setup.installer = { busy: false, checking: true } as never;
    expect((view as unknown as { packageStatus(): unknown }).packageStatus()).toEqual({ state: "busy", text: "Checking the installation\u2026" });
    // A failed install shows only while the package is still not usable.
    setup.installer = { busy: false, error: "pip failed" } as never;
    expect((view as unknown as { packageStatus(): unknown }).packageStatus()).toEqual({
      state: "error", text: "Install failed", tooltip: "pip failed", action: { id: "installPackage", label: "Try again" },
    });
    const fine = await gatherHealth({
      interpreter: async () => "C:/py/other.exe", interpreterExists: () => true,
      packageInfo: async () => ({ installed: true, version: "0.4.0rc6" }),
      doctor: async () => [], project: async () => undefined, appRunning: () => false,
    });
    (setup as { health: unknown }).health = fine;
    expect((view as unknown as { packageStatus(): unknown }).packageStatus()).toEqual({ state: "ok", text: "wintestkit 0.4.0rc6" });
    // A version only the server tells apart is fixed from the strip too.
    projects.push({ root: { fsPath: "C:/demo" } });
    server.problem = compatibilityProblem({ kind: "protocol", version: "0.4.0rc6", reportedProtocol: 1 } as never, { python: "venv", path: "C:/py/other.exe" });
    expect((view as unknown as { packageStatus(): unknown }).packageStatus()).toMatchObject({
      state: "error", text: "WinTestKit doesn't match this extension", action: { id: "installPackage", label: "Reinstall WinTestKit" },
    });
    view.dispose();
  });
  describe("several projects in the workspace", () => {
    const noop = () => ({ dispose() {} });
    const make = (names: string[]) => {
      const all = names.map((name) => ({ name, root: { fsPath: "C:/work/" + name, toString: () => "C:/work/" + name } }));
      const projects = {
        onDidChange: noop, all, pinned: undefined as unknown, projectFor: () => undefined,
        pin: vi.fn(async (project: unknown) => void (projects.pinned = project)),
      };
      const status = { onDidChangeApplication: noop, applicationState: () => undefined, refresh: vi.fn(async () => undefined) };
      vi.spyOn(configurationFiles, "readConfiguration").mockResolvedValue({});
      return { projects, status, view: new TestAppView(projects as never, status as never, { problem: () => undefined } as never, {} as never) };
    };
    it("names the project only when there is more than one", async () => {
      expect((await make(["alpha"]).view.model()).project).toBeUndefined();
      expect((await make(["alpha", "beta"]).view.model()).project).toEqual({ name: "alpha", path: "C:/work/alpha", pinned: false });
    });
    it("stays on the project the user chooses, and follows the open file again on request", async () => {
      const { projects, status, view } = make(["alpha", "beta"]);
      const pick = vi.mocked(vscode.window.showQuickPick);
      pick.mockImplementationOnce(async (items) => (await items).at(-1));
      view.handleMessage({ type: "tile", id: "project" });
      await vi.waitFor(() => expect(status.refresh).toHaveBeenCalledOnce());
      expect((await view.model()).project).toMatchObject({ name: "beta", pinned: true });
      pick.mockImplementationOnce(async (items) => (await items)[0]);
      view.handleMessage({ type: "tile", id: "project" });
      await vi.waitFor(() => expect(status.refresh).toHaveBeenCalledTimes(2));
      expect(projects.pinned).toBeUndefined();
      pick.mockResolvedValueOnce(undefined);
      view.handleMessage({ type: "tile", id: "project" });
      await vi.waitFor(() => expect(pick).toHaveBeenCalledTimes(3));
      expect(projects.pin).toHaveBeenCalledTimes(2);
    });
  });
  describe("development package controls", () => {
    const strip = { state: "ok" as const, text: "wintestkit 0.1.1" };
    const python = (devPackages?: { source: "remote" | "local"; wheel?: string }, extra: NonNullable<InterpreterView["strip"]> = strip) =>
      build(launchable, { running: false }, { interpreter: { name: "Python", path: "C:/python.exe", strip: extra, devPackages } });
    it("sit in the Python tile's menu, not in the grid, in every mode", () => {
      for (const config of [launchable, attach]) {
        const model = build(config, { running: false }, { interpreter: { name: "Python", path: "C:/python.exe", strip, devPackages: { source: "remote" } } });
        expect(ids(model)).not.toContain("installPackage");
        expect(ids(model)).not.toContain("packageSource");
        expect(model.tiles[0].strip).toEqual(strip);
        expect(model.tiles[0].menu).toEqual({
          open: "pythonMenu",
          title: "Python actions",
          tooltip: "Python actions",
          items: [
            { id: "packageSource", label: "Dev packages: Remote (PyPI)" },
            { id: "installPackage", label: "Install remote package" },
          ],
        });
      }
    });
    it("name the selected wheel when the package comes from a local wheel", () => {
      expect(python({ source: "local", wheel: "C:/build/wintestkit.whl" }).tiles[0].menu?.items).toEqual([
        { id: "packageSource", label: "Dev packages: Local wheel", detail: "C:/build/wintestkit.whl" },
        { id: "installPackage", label: "Install selected wheel" },
      ]);
    });
    it("do not exist in a normal build", () => {
      expect(python(undefined).tiles[0].menu).toBeUndefined();
    });
    it("leave the package strip and its button as they are", () => {
      const broken = { state: "missing" as const, text: "wintestkit not installed", action: { id: "installPackage" as const, label: "Install WinTestKit" } };
      expect(python({ source: "remote" }, broken).tiles[0].strip).toEqual(broken);
    });
  });
  describe("the tile menus", () => {
    const menuView = (model: ReturnType<typeof build>) => {
      const monitor = { onDidChange: () => ({ dispose() {} }) };
      const view = new TestAppView(
        { all: [{ root: { fsPath: "C:/work" }, name: "demo" }], onDidChange: () => ({ dispose() {} }) } as never,
        { onDidChangeApplication: () => ({ dispose() {} }) } as never,
        {} as never, {} as never, undefined, monitor as never,
      );
      vi.spyOn(view, "model").mockResolvedValue(model);
      return view;
    };
    const calc = { "app.process": "calc.exe", "app.path": "C:/Apps/calc.exe", launch: "attach" };
    beforeEach(() => {
      vi.mocked(vscode.commands.executeCommand).mockClear();
      vi.mocked(vscode.window.showQuickPick).mockReset();
    });
    it("opens the app actions under their title and runs the one chosen, as the tile would", async () => {
      const view = menuView(build(calc, { running: true, pids: [5] }));
      vi.mocked(vscode.window.showQuickPick).mockResolvedValueOnce({ id: "close" } as never);
      view.handleMessage({ type: "tile", id: "appMenu" });
      await vi.waitFor(() => expect(vscode.commands.executeCommand).toHaveBeenCalledWith("wintestkit.closeApp", { resourceUri: { fsPath: "C:/work" } }));
      const [items, options] = vi.mocked(vscode.window.showQuickPick).mock.calls[0] as unknown as [{ label: string }[], { title: string }];
      expect(items.map((item) => item.label)).toEqual(["Refresh", "Close calc\u2026", "Restart calc\u2026", "Restart calc as administrator\u2026", "Choose another app"]);
      expect(options.title).toBe("App actions");
      view.dispose();
    });
    it.each([["restart", "restartApp"], ["launchElevated", "launchAppAsAdministrator"]])("runs %s with its command", async (id, command) => {
      const view = menuView(build(calc, { running: true, pids: [5] }));
      vi.mocked(vscode.window.showQuickPick).mockResolvedValueOnce({ id } as never);
      view.handleMessage({ type: "tile", id: "appMenu" });
      await vi.waitFor(() => expect(vscode.commands.executeCommand).toHaveBeenCalledWith("wintestkit." + command, expect.anything()));
      view.dispose();
    });
    it("does nothing when the menu is dismissed or the tile has none", async () => {
      const view = menuView(build(calc, { running: true, pids: [5] }));
      view.handleMessage({ type: "tile", id: "appMenu" });
      await vi.waitFor(() => expect(vscode.window.showQuickPick).toHaveBeenCalled());
      await Promise.resolve();
      expect(vscode.commands.executeCommand).not.toHaveBeenCalled();
      const none = menuView(build(launchable, { running: false }));
      none.handleMessage({ type: "tile", id: "pythonMenu" });
      await Promise.resolve();
      expect(vscode.window.showQuickPick).toHaveBeenCalledTimes(1);
      view.dispose();
      none.dispose();
    });
  });
  it("accepts only known tiles", () => {
    expect(parseTestAppMessage({ type: "ready" })).toEqual({ type: "ready" });
    expect(parseTestAppMessage({ type: "tile", id: "launch" })).toEqual({
      type: "tile",
      id: "launch",
    });
    for (const invalid of [
      null,
      {},
      { type: "tile", id: "rm -rf" },
      { type: "tile" },
      { type: "action", id: "launch" },
    ])
      expect(parseTestAppMessage(invalid)).toBeUndefined();
  });
  it("is part of the one sidebar webview, with no leftover tree menus", () => {
    const manifest = JSON.parse(readFileSync("package.json", "utf8"));
    expect(manifest.contributes.views.wintestkit).toEqual([
      { id: "wintestkit.sidebar", name: "WinTestKit", type: "webview" },
    ]);
    expect(manifest.contributes.menus["view/item/context"]).toBeUndefined();
    expect(
      manifest.contributes.viewsWelcome?.some(
        (entry: { view: string }) => entry.view === "wintestkit.sidebar",
      ),
    ).toBeFalsy();
  });
  it("hands the messages the sidebar page sends to the part they are for", () => {
    const projects = { onDidChange: () => ({ dispose() {} }), all: [] };
    const status = { onDidChangeApplication: () => ({ dispose() {} }) };
    const view = new TestAppView(projects as never, status as never, {} as never, {} as never);
    const refresh = vi.spyOn(view, "refresh").mockImplementation(() => {});
    view.handleMessage({ type: "ready" });
    expect(refresh).toHaveBeenCalledOnce();
    // What Pages & Flows sends is not Test Target's.
    view.handleMessage({ type: "select", section: "flows" });
    view.handleMessage({ type: "unusedScan" });
    view.handleMessage(null);
    expect(refresh).toHaveBeenCalledOnce();
    view.dispose();
  });
});

describe("Application status transitions", () => {
  let configState: ReturnType<typeof vi.spyOn>;
  const key = {
    root: { fsPath: "/p", toString: () => "file:///p" },
    name: "p",
  } as Project;
  const created: vscode.Disposable[] = [];
  beforeEach(() => {
    vi.useFakeTimers();
    vi.clearAllMocks();
    configState = vi.spyOn(configurationFiles, "readConfigurationState").mockResolvedValue({ state: "missing" });
    mocks.request.mockResolvedValue({ running: false, pids: [] });
    mocks.getServer.mockResolvedValue({ client: { request: mocks.request } });
  });
  afterEach(() => {
    created.splice(0).forEach((item) => item.dispose());
    configState.mockRestore();
    vi.useRealTimers();
  });
  const make = () => {
    const servers = {
      get: mocks.getServer,
      state: () => "ready",
      problem: () => undefined,
      onDidChange: () => ({ dispose() {} }),
    } as unknown as ServerManager;
    const status = new StatusBar(servers, () => key);
    created.push(status);
    return status;
  };
  it("shows the invalid setting and restores status after it is fixed", async () => {
    vi.mocked(configurationFiles.readConfigurationState).mockResolvedValue({ state: "invalid", problem: { key: "replay_fps", label: "Replay capture rate", file: "wintestkit.local.yaml", kind: "notANumber", line: 2, detail: "replay_fps is empty." } });
    const status = make();
    await vi.advanceTimersByTimeAsync(0);
    expect(mocks.statusItem.text).toContain("WTK: invalid setting");
    expect(mocks.statusItem.tooltip).toBe("wintestkit.local.yaml, line 2: replay_fps is empty.");
    vi.mocked(configurationFiles.readConfigurationState).mockResolvedValue({ state: "missing" });
    await status.refresh();
    expect(mocks.statusItem.text).toContain("app stopped");
  });
  it("explains a setup problem in the tooltip in the sidebar's words", async () => {
    mocks.getServer.mockRejectedValue(new Error("raw failure at C:/py/python.exe"));
    const status = make();
    await vi.advanceTimersByTimeAsync(0);
    const problem = compatibilityProblem(packageCompatibility("0.1.1rc1")!, { python: "venv", path: "C:/py/python.exe" });
    status.setSetupProblem(problem);
    await vi.advanceTimersByTimeAsync(0);
    await status.refresh();
    expect(mocks.statusItem.tooltip).toBe(problem.message);
    expect(status.applicationState(key)?.error).toBe(problem.message);
    status.setSetupProblem(undefined);
  });
  it("reads the inspector connections of the app and its companions while it runs", async () => {
    vi.mocked(configurationFiles.readConfigurationState).mockResolvedValue({ state: "missing" });
    const request = vi.fn(async (method: string) => method === "app.status"
      ? { running: true, owned: false, pids: [12], companions: [{ process: "Helper.exe", pids: [40] }] }
      : { sessions: [{ processId: 12, count: 2, limit: 4 }] });
    mocks.getServer.mockResolvedValue({ client: { request }, initialized: { capabilities: { managedInspector: true, inspectorSessions: true } } });
    const status = make();
    await vi.advanceTimersByTimeAsync(0);
    expect(request).toHaveBeenCalledWith("inspect.sessions", { processIds: [12, 40] });
    expect(status.applicationState(key)?.sessions).toEqual({ 12: { count: 2, limit: 4 } });
  });
  it("tracks a launch from starting through its stages to done", async () => {
    const status = make();
    await vi.advanceTimersByTimeAsync(0);
    const changed = vi.fn();
    status.onDidChangeApplication(changed);
    status.beginTransition(key, "starting", 30_000);
    expect(status.applicationState(key)?.transition).toMatchObject({
      action: "launch",
      kind: "starting",
      timeoutMs: 30_000,
    });
    status.setStage(key, "window");
    expect(status.applicationState(key)?.transition?.stage).toBe("window");
    status.endTransition(key);
    expect(status.applicationState(key)?.transition).toBeUndefined();
    expect(changed).toHaveBeenCalledTimes(3);
  });
  it("remembers why an action failed until the app runs or another action starts", async () => {
    const status = make();
    await vi.advanceTimersByTimeAsync(0);
    status.beginTransition(key, "starting");
    status.endTransition(key, { action: "launch", message: "boom" });
    expect(status.applicationState(key)?.failure?.message).toBe("boom");
    await status.refresh(); // still stopped: the failure stays visible
    expect(status.applicationState(key)?.failure?.message).toBe("boom");
    mocks.request.mockResolvedValue({ running: true, pids: [1] });
    await status.refresh();
    expect(status.applicationState(key)?.failure).toBeUndefined();
    status.endTransition(key, { action: "close", message: "stuck" });
    status.beginTransition(key, "starting");
    expect(status.applicationState(key)?.failure).toBeUndefined();
  });
  it("keeps one start time while a restart goes from closing to starting", async () => {
    const status = make();
    await vi.advanceTimersByTimeAsync(0);
    status.beginTransition(key, "stopping", undefined, "restart");
    const first = status.applicationState(key)?.transition?.since;
    await vi.advanceTimersByTimeAsync(4_000);
    status.beginTransition(key, "starting", 30_000, "restart");
    expect(status.applicationState(key)?.transition).toMatchObject({
      action: "restart",
      kind: "starting",
      since: first,
    });
    status.beginTransition(key, "stopping", undefined, "close");
    expect(status.applicationState(key)?.transition?.since).toBeGreaterThan(
      first!,
    );
  });
  it("keeps the pids and window title from the status poll", async () => {
    mocks.request.mockResolvedValue({
      running: true,
      pids: [7],
      mainWindowTitle: "Demo",
    });
    const status = make();
    await vi.advanceTimersByTimeAsync(0);
    expect(status.applicationState(key)).toMatchObject({
      running: true,
      pids: [7],
      mainWindowTitle: "Demo",
    });
  });
});
it.each([true, false])("confirms launch mode only after a real picker choice (selected: %s)", async (selected) => {
  const values = new Map<string, unknown>();
  initializeRunMode({ get: (key: string) => values.get(key), update: async (key: string, value: unknown) => { values.set(key, value); } } as never);
  const read = vi.spyOn(configurationFiles, "readConfiguration").mockResolvedValue({ launch: "per-test" });
  const write = vi.spyOn(configurationFiles, "writeLocalSettings").mockResolvedValue();
  vi.mocked(vscode.window.showQuickPick).mockResolvedValueOnce(selected ? { id: "per-test" } as never : undefined);
  const confirmMode = vi.fn(async () => {});
  const view = new TestAppView(
    { all: [{ root: {}, name: "demo" }], onDidChange: () => ({ dispose() {} }) } as never,
    { onDidChangeApplication: () => ({ dispose() {} }) } as never,
    {} as never, {} as never, undefined,
    { confirmMode, onDidChange: () => ({ dispose() {} }) } as never,
  );
  view.handleMessage({ type: "tile", id: "mode" });
  await vi.waitFor(() => expect(read).toHaveBeenCalled());
  if (selected) await vi.waitFor(() => expect(confirmMode).toHaveBeenCalledOnce());
  else expect(confirmMode).not.toHaveBeenCalled();
  expect(write).not.toHaveBeenCalled();
  expect(vi.mocked(vscode.window.showQuickPick)).toHaveBeenCalledWith(expect.anything(), { title: "When you run tests from the Testing tab", placeHolder: "Terminal and CI runs keep using launch from wintestkit.yaml." });
  write.mockRestore();
  view.dispose();
  read.mockRestore();
});

/** A sidebar over a stub setup monitor, for the checklist's buttons. */
function checklistView(setup: Record<string, unknown> = {}, servers: object = {}) {
  const root = { fsPath: "C:/work", path: "/C:/work" };
  const monitor = {
    finish: vi.fn(async () => {}),
    confirmMode: vi.fn(async () => {}),
    check: vi.fn(async () => {}),
    skip: vi.fn(async () => {}),
    close: vi.fn(),
    onDidChange: () => ({ dispose() {} }),
    ...setup,
  };
  const view = new TestAppView(
    { all: [{ root, name: "demo" }], onDidChange: () => ({ dispose() {} }) } as never,
    { onDidChangeApplication: () => ({ dispose() {} }) } as never,
    servers as never, {} as never, undefined, monitor as never,
  );
  return { view, monitor, root };
}

describe("the sidebar while WinTestKit is off", () => {
  it("shows the page at once, fills in the projects, and reads them again only when they may have changed", async () => {
    const found = { folders: ["shop"], projects: [{ name: "shop", app: "Shop", appSource: "Shop.exe", pages: 1, flows: 0, tests: 2 }] };
    const read = vi.spyOn(welcome, "readWorkspace").mockResolvedValue(found);
    const icon = vi.spyOn(appIcon, "executableIcon").mockResolvedValue({ toString: () => "data:image/png;base64,AA==" } as never);
    const changed = new vscode.EventEmitter<void>();
    const shown = new vscode.EventEmitter<void>();
    const postMessage = vi.fn();
    const view = new TestAppView(
      { all: [], onDidChange: changed.event } as never,
      { onDidChangeApplication: () => ({ dispose() {} }) } as never,
      {} as never, {} as never, undefined, undefined, { enabled: false, onDidChange: () => ({ dispose() {} }) } as never,
    );
    view.attach({ visible: true, webview: { postMessage }, onDidChangeVisibility: shown.event, onDidDispose: () => ({ dispose() {} }) } as never);
    const cards = () => postMessage.mock.lastCall?.[0].model.welcome.workspace;
    view.handleMessage({ type: "ready" });
    await vi.waitFor(() => expect(postMessage).toHaveBeenCalled());
    expect(postMessage.mock.calls[0][0].model.welcome.workspace).toMatchObject({ reading: true, cards: [] });
    await vi.waitFor(() => expect(cards()).toMatchObject({ cards: [{ title: "shop", icon: "data:image/png;base64,AA==" }] }));
    expect(icon).toHaveBeenCalledExactlyOnceWith("Shop.exe");
    view.refresh();
    view.refresh();
    expect(read).toHaveBeenCalledOnce();
    read.mockResolvedValue({ folders: ["shop"], projects: [] });
    changed.fire();
    await vi.waitFor(() => expect(cards()).toMatchObject({ cards: [{ title: "shop", codicon: "folder" }] }));
    expect(read).toHaveBeenCalledTimes(2);
    shown.fire();
    await vi.waitFor(() => expect(read).toHaveBeenCalledTimes(3));
    view.dispose();
    read.mockRestore();
    icon.mockRestore();
  });
});

describe("the setup checklist's buttons", () => {
  beforeEach(() => {
    vi.mocked(vscode.commands.executeCommand).mockClear();
    mocks.findFiles.mockReset().mockResolvedValue([]);
    mocks.showDocument.mockClear();
  });

  it("creates a .venv, selects it and installs WinTestKit into it, not into the Python it came from", async () => {
    vi.mocked(describeInterpreter).mockResolvedValue({ name: "Python314", path: "C:/Python314/python.exe", overridden: false, shared: true });
    const installer = { createVenv: vi.fn(async (): Promise<string | undefined> => "C:/work/.venv/python.exe"), install: vi.fn(async () => true), checked: vi.fn(), error: undefined as string | undefined };
    const servers = { restartUsingInterpreter: vi.fn(async () => undefined) };
    const checkAgainNow = vi.fn(async () => {});
    const { view, root } = checklistView({ installer, checkAgainNow }, servers);
    view.handleMessage({ type: "tile", id: "createVenv" });
    await vi.waitFor(() => expect(installer.checked).toHaveBeenCalledOnce());
    expect(checkAgainNow).toHaveBeenCalledOnce();
    expect(installer.createVenv).toHaveBeenCalledWith(root, "C:/Python314/python.exe");
    expect(mocks.useInterpreter).toHaveBeenCalledWith(root, "C:/work/.venv/python.exe");
    expect(installer.install).toHaveBeenCalledWith(root, "C:/work/.venv/python.exe", true);
    expect(servers.restartUsingInterpreter).toHaveBeenCalledWith("C:/work/.venv/python.exe");
    mocks.error.mockReset().mockResolvedValue(undefined);
    installer.createVenv.mockResolvedValueOnce(undefined);
    installer.error = "No module named venv";
    view.handleMessage({ type: "tour", action: "createVenv" });
    await vi.waitFor(() => expect(mocks.error).toHaveBeenCalledWith("The .venv couldn't be created: No module named venv", "Try again", "Show Output"));
    expect(installer.install).toHaveBeenCalledOnce();
    vi.mocked(describeInterpreter).mockResolvedValue(undefined);
    view.dispose();
  });
  it("Continue accepts the launch mode that is set without changing any file", async () => {
    const write = vi.spyOn(configurationFiles, "writeLocalSettings").mockResolvedValue();
    const { view, monitor } = checklistView();
    view.handleMessage({ type: "tour", action: "confirmMode" });
    await vi.waitFor(() => expect(monitor.confirmMode).toHaveBeenCalledOnce());
    expect(write).not.toHaveBeenCalled();
    view.dispose();
    write.mockRestore();
  });

  it.each([["modeAttach", "attach"], ["modePerTest", "per-test"]] as const)("%s switches the launch mode and accepts it", async (action, launch) => {
    const write = vi.spyOn(configurationFiles, "writeLocalSettings").mockResolvedValue();
    const values = new Map<string, unknown>();
    initializeRunMode({ get: (key: string) => values.get(key), update: async (key: string, value: unknown) => { values.set(key, value); } } as never);
    const { view, monitor, root } = checklistView();
    view.handleMessage({ type: "tour", action });
    await vi.waitFor(() => expect(monitor.check).toHaveBeenCalledOnce());
    expect(write).not.toHaveBeenCalled();
    expect(pickedRunMode(root as never)).toBe(launch);
    expect(monitor.confirmMode).toHaveBeenCalledOnce();
    view.dispose();
    write.mockRestore();
  });

  it("Browse for .exe stores the app to launch and checks again", async () => {
    const write = vi.spyOn(configurationFiles, "writeLocalSettings").mockResolvedValue();
    mocks.openDialog.mockResolvedValueOnce([{ fsPath: "C:/Apps/Notepad.exe" }]);
    const { view, monitor } = checklistView();
    view.handleMessage({ type: "tour", action: "browseApp" });
    await vi.waitFor(() => expect(monitor.check).toHaveBeenCalledOnce());
    expect(write).toHaveBeenCalledWith(expect.anything(), { "app.path": "C:/Apps/Notepad.exe", "app.process": undefined, launch: "per-test" });
    view.dispose();
    write.mockRestore();
  });

  describe("choosing an app when the Testing tab already has a mode", () => {
    const choose = async (action: "browseApp" | "pickRunningApp", earlier: "attach" | "per-test") => {
      const write = vi.spyOn(configurationFiles, "writeLocalSettings").mockResolvedValue();
      const read = vi.spyOn(configurationFiles, "readConfiguration").mockResolvedValue({});
      const pick = vi.spyOn(runningApps, "pickRunningApplication").mockResolvedValue({ process: "Calc.exe", path: "C:/Apps/Calc.exe" } as never);
      mocks.openDialog.mockResolvedValueOnce([{ fsPath: "C:/Apps/Notepad.exe" }]);
      const values = new Map<string, unknown>();
      initializeRunMode({ get: (key: string) => values.get(key), update: async (key: string, value: unknown) => { values.set(key, value); } } as never);
      const servers = { get: async () => ({ client: { request: async () => ({ processes: [] }) } }) };
      const { view, monitor, root } = checklistView({}, servers);
      await setRunMode(root as never, earlier);
      view.handleMessage({ type: "tour", action });
      await vi.waitFor(() => expect(monitor.check).toHaveBeenCalledOnce());
      const saved = write.mock.calls[0][1].launch;
      const mode = pickedRunMode(root as never);
      view.dispose();
      for (const spy of [write, read, pick]) spy.mockRestore();
      return { saved, mode };
    };
    // Otherwise the tests would go on starting their own copy of an app that was picked because it runs.
    it("uses a running app as it is", async () => {
      expect(await choose("pickRunningApp", "per-test")).toEqual({ saved: "attach", mode: "attach" });
    });
    it("starts a chosen program for each test", async () => {
      expect(await choose("browseApp", "attach")).toEqual({ saved: "per-test", mode: "per-test" });
    });
  });

  it("Inspect the app finishes setup, then opens the Spy", async () => {
    const order: string[] = [];
    const { view } = checklistView({ finish: vi.fn(async () => { order.push("finish"); }) });
    vi.mocked(vscode.commands.executeCommand).mockImplementationOnce(async (command) => {
      order.push(command);
      return undefined;
    });
    view.handleMessage({ type: "tour", action: "inspectApp" });
    await vi.waitFor(() => expect(order).toEqual(["finish", "wintestkit.spy.focus"]));
    view.dispose();
  });

  it("Open tests finishes setup, then opens the first test file, nearest the project root first", async () => {
    const order: string[] = [];
    mocks.findFiles.mockResolvedValue([{ path: "/C:/work/tests/deep/test_b.py" }, { path: "/C:/work/tests/test_smoke.py" }]);
    const { view, root } = checklistView({ finish: vi.fn(async () => { order.push("finish"); }) });
    mocks.showDocument.mockImplementationOnce(async () => { order.push("open"); return undefined; });
    view.handleMessage({ type: "tour", action: "openTests" });
    await vi.waitFor(() => expect(mocks.showDocument).toHaveBeenCalledOnce());
    expect(order).toEqual(["finish", "open"]);
    expect(mocks.showDocument).toHaveBeenCalledWith({ path: "/C:/work/tests/test_smoke.py" });
    const [pattern, exclude] = mocks.findFiles.mock.calls[0] as unknown as [{ base: unknown; pattern: string }, string];
    expect(pattern.base).toBe(root);
    expect(pattern.pattern).toContain("test_*.py");
    expect(exclude).toContain(".venv");
    view.dispose();
  });

  it("Open tests shows the project folder when it has no test file yet", async () => {
    const { view, monitor, root } = checklistView();
    view.handleMessage({ type: "tour", action: "openTests" });
    await vi.waitFor(() => expect(vscode.commands.executeCommand).toHaveBeenCalledWith("revealInExplorer", root));
    expect(monitor.finish).toHaveBeenCalledOnce();
    expect(mocks.showDocument).not.toHaveBeenCalled();
    view.dispose();
  });

  it("starts the application only when Launch is pressed, never because a step was reached", async () => {
    const { view, monitor, root } = checklistView();
    view.handleMessage({ type: "tour", action: "confirmMode" });
    view.handleMessage({ type: "tour", action: "recheck" });
    await vi.waitFor(() => expect(monitor.check).toHaveBeenCalled());
    expect(vscode.commands.executeCommand).not.toHaveBeenCalledWith("wintestkit.launchApp", expect.anything());
    view.handleMessage({ type: "tour", action: "launch" });
    await vi.waitFor(() => expect(vscode.commands.executeCommand).toHaveBeenCalledWith("wintestkit.launchApp", { resourceUri: root }));
    view.dispose();
  });

  it("Skip setup and Close go to the monitor", async () => {
    const { view, monitor } = checklistView();
    view.handleMessage({ type: "tour", action: "skip" });
    view.handleMessage({ type: "tour", action: "close" });
    await vi.waitFor(() => expect(monitor.skip).toHaveBeenCalledOnce());
    expect(monitor.close).toHaveBeenCalledOnce();
    view.dispose();
  });
});


it.each(["launch", "restart", "refresh"] as const)("shows a plain %s failure with details", async (action) => {
  const read = vi.spyOn(configurationFiles, "readConfiguration").mockResolvedValue({ "app.process": "Sample.exe" });
  vi.mocked(vscode.commands.executeCommand).mockRejectedValueOnce(new Error("private failure"));
  const log = { error: vi.fn(), show: vi.fn(), appendLine: vi.fn() };
  const view = new TestAppView(
    { all: [{ root: {}, name: "demo" }], onDidChange: () => ({ dispose() {} }) } as never,
    { onDidChangeApplication: () => ({ dispose() {} }), refresh: vi.fn(async () => { throw new Error("private failure"); }) } as never,
    {} as never, {} as never, undefined, undefined, undefined, log as never,
  );
  view.handleMessage({ type: "tile", id: action });
  const verb = action === "refresh" ? "attach to" : action;
  await vi.waitFor(() => expect(mocks.error).toHaveBeenCalledWith(`Couldn't ${verb} Sample. Check the details and try again.`, "Details", "Save diagnostics"));
  expect(log.error).toHaveBeenCalledWith("Error: private failure");
  view.dispose();
  read.mockRestore();
});

it("shows only the invalid setting card and the correct action", () => {
  const problem = { key: "replay_fps", label: "Replay capture rate", file: "wintestkit.local.yaml", kind: "notANumber" as const, line: 2, detail: "replay_fps is empty." };
  const model = buildTestAppModel({ trusted: true, configurationProblem: problem, blocker: { title: "bad", detail: "bad" } });
  expect(model.tiles).toEqual([]);
  expect(model.message).toMatchObject({ text: "wintestkit.local.yaml, line 2: replay_fps is empty.", actions: [{ id: "fixConfiguration", label: "Go to setting" }] });
  expect(buildTestAppModel({ trusted: true, configurationProblem: { ...problem, kind: "parseError" } }).message?.actions?.[0].label).toBe("Open YAML");
});
