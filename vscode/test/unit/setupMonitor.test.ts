import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  execute: vi.fn(async (...args: unknown[]): Promise<unknown> => void args),
  interpreter: vi.fn(async (): Promise<string | undefined> => "C:/py/python.exe"),
  installed: vi.fn(async (): Promise<{ installed: boolean; version?: string }> => ({ installed: true, version: "0.4.0" })),
  config: vi.fn(async (): Promise<Record<string, unknown>> => ({ "app.path": "C:/Apps/Demo.exe" })),
  notices: undefined as unknown as ReturnType<typeof import("./notices").fakeNotices>,
  running: false,
  /** What the doctor says about the privilege level. */
  elevation: "ok",
  applicationListeners: [] as (() => void)[],
  launchFile: "wintestkit.yaml" as string | undefined,
  hasProject: true,
  projectsLoaded: true,
  interpreterListeners: [] as (() => void)[],
  saveListener: undefined as ((document: { uri: { fsPath: string } }) => void) | undefined,
}));

vi.mock("node:child_process", () => ({
  execFile: (_file: string, _args: string[], _options: unknown, callback: (error: null, stdout: string) => void) =>
    callback(null, JSON.stringify([
      { id: "platform", title: "Windows", status: "ok", detail: "ok" },
      { id: "elevation", title: "Privilege level", status: mocks.elevation, detail: "Demo runs as administrator." },
    ])),
}));
vi.mock("node:fs", () => ({ existsSync: () => true }));
vi.mock("../../src/python", () => ({
  getInterpreter: mocks.interpreter,
  checkWintestkit: mocks.installed,
  describeInterpreter: async () => ({ name: ".venv", path: "C:/py/python.exe", overridden: false }),
  onDidChangeInterpreter: async (listener: () => void) => {
    mocks.interpreterListeners.push(listener);
    return { dispose() {} };
  },
}));
vi.mock("../../src/settings/files", () => ({
  readConfigurationState: async () => {
    try { return { state: "valid", config: await mocks.config() }; }
    catch { return { state: "invalid", problem: { key: "replay_fps", label: "Replay capture rate", file: "wintestkit.local.yaml", kind: "notANumber", detail: "replay_fps is \"fast\"." } }; }
  },
  settingFile: async () => mocks.launchFile,
  openConfigurationProblem: vi.fn(),
}));
vi.mock("vscode", async () => {
  mocks.notices = (await import("./notices")).fakeNotices();
  class EventEmitter {
    private listeners = new Set<(value: unknown) => void>();
    event = (listener: (value: unknown) => void) => {
      this.listeners.add(listener);
      return { dispose: () => this.listeners.delete(listener) };
    };
    fire(value?: unknown) {
      this.listeners.forEach((listener) => listener(value));
    }
    dispose() {}
  }
  const noop = () => ({ dispose() {} });
  return {
    EventEmitter,
    ProgressLocation: mocks.notices.ProgressLocation,
    commands: { executeCommand: mocks.execute, registerCommand: mocks.notices.registerCommand },
    window: { activeTextEditor: undefined, withProgress: mocks.notices.withProgress },
    workspace: {
      workspaceFolders: [{ uri: { fsPath: "C:/work", toString: () => "file:///C:/work" } }],
      onDidChangeConfiguration: noop,
      onDidSaveTextDocument: (listener: typeof mocks.saveListener) => { mocks.saveListener = listener; return noop(); },
    },
  };
});
import { SetupMonitor } from "../../src/setup/monitor";
import { initializeRunMode, setRunMode } from "../../src/testing/runMode";
import { problemNotices, registerNoticeActions } from "../../src/setup/problemNotice";
import { EXTRA_STEPS } from "../../src/setup/tour";

const root = { fsPath: "C:/work", toString: () => "file:///C:/work" };
const project = { root, name: "work" };

const make = (options: { enabled?: boolean; memento?: Record<string, unknown> } = {}) => {
  const values = new Map<string, unknown>(Object.entries(options.memento ?? {}));
  const memento = {
    get: <T>(key: string, fallback?: T) => (values.has(key) ? (values.get(key) as T) : fallback),
    update: vi.fn(async (key: string, value: unknown) => void values.set(key, value)),
  };
  const projects = {
    get loaded() {
      return mocks.projectsLoaded;
    },
    get all() {
      return mocks.hasProject ? [project] : [];
    },
    projectFor: () => (mocks.hasProject ? project : undefined),
    onDidChange: () => ({ dispose() {} }),
  };
  const status = {
    onDidChangeApplication: (listener: () => void) => {
      mocks.applicationListeners.push(listener);
      return { dispose() {} };
    },
    applicationState: () => ({ running: mocks.running }),
    refresh: vi.fn(async () => {}),
  };
  const enablement = { enabled: options.enabled ?? true, onDidChange: () => ({ dispose() {} }) };
  const installer = { busy: false, error: undefined, onDidChange: () => ({ dispose() {} }) };
  const log = { warn: vi.fn(), debug: vi.fn() };
  const monitor = new SetupMonitor(
    projects as never,
    status as never,
    memento as never,
    log as never,
    enablement as never,
    installer as never,
    "0.4.0",
  );
  return { monitor, values, installer, memento, log };
};
const contexts = (key: string) =>
  mocks.execute.mock.calls.filter(([name, id]) => name === "setContext" && id === key).map(([, , value]) => value);
const settle = () => vi.advanceTimersByTimeAsync(50);

describe("setup monitor", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.clearAllMocks();
    problemNotices.reset();
    registerNoticeActions();
    mocks.notices.shown.length = 0;
    mocks.interpreter.mockResolvedValue("C:/py/python.exe");
    mocks.installed.mockResolvedValue({ installed: true, version: "0.4.0" });
    mocks.config.mockResolvedValue({ "app.path": "C:/Apps/Demo.exe" });
    mocks.execute.mockResolvedValue(undefined);
    mocks.running = false;
    mocks.elevation = "ok";
    mocks.applicationListeners.length = 0;
    mocks.launchFile = "wintestkit.yaml";
    mocks.hasProject = true;
    mocks.projectsLoaded = true;
    mocks.interpreterListeners.length = 0;
    mocks.saveListener = undefined;
  });
  afterEach(() => vi.useRealTimers());

  it("checks again after an install, also when a check from before it is still running", async () => {
    const { monitor } = make();
    await settle();
    let answer: ((value: { installed: boolean }) => void) | undefined;
    mocks.installed.mockImplementationOnce(() => new Promise((resolve) => { answer = resolve; }));
    const early = monitor.check();
    await settle();
    const after = monitor.checkAgainNow();
    answer?.({ installed: false });
    await early;
    expect(monitor.health?.package.state).not.toBe("ok");
    await after;
    expect(monitor.health?.package.state).toBe("ok");
    monitor.dispose();
  });

  it("waits for the projects to be found, so a set-up project does not flash as missing", async () => {
    // On a reload the project list is still empty for a moment; the project step passed before.
    mocks.projectsLoaded = false;
    mocks.hasProject = false;
    const { monitor } = make({
      memento: { "wintestkit.setup.passed": ["interpreter", "package", "project"] },
    });
    await settle();
    expect(monitor.health).toBeUndefined();
    expect(monitor.tour).toBeUndefined();
    expect(monitor.blocker).toBeUndefined();
    expect(mocks.notices.shown).toEqual([]);
    expect(contexts("wintestkit.setupBlocked")).not.toContain(true);
    mocks.hasProject = true;
    mocks.projectsLoaded = true;
    await monitor.check();
    expect(monitor.health?.project.state).toBe("ok");
    expect(monitor.tour?.step).not.toBe("project");
    monitor.dispose();
  });

  it("does not announce a missing application when configuration cannot be read", async () => {
    mocks.config.mockRejectedValue(new Error("invalid setting"));
    const { monitor } = make({ memento: { "wintestkit.setup.passed": ["interpreter", "package", "project", "app"], "wintestkit.tour.completed": true } });
    await settle();
    expect(monitor.health?.app.detail).toBe("Configuration could not be read");
    expect(mocks.notices.shown.map((notice) => notice.text)).toEqual(['wintestkit.local.yaml: replay_fps is "fast".']);
    monitor.dispose();
  });

  it("warns about an app that runs as administrator until it closes, and not when the user just started it so", async () => {
    const { monitor } = make({ memento: { "wintestkit.setup.passed": ["interpreter", "package", "machine", "project", "app", "launch"], "wintestkit.tour.completed": true } });
    await settle();
    const change = async (running: boolean) => {
      mocks.running = running;
      mocks.elevation = running ? "fail" : "ok";
      mocks.applicationListeners.forEach((listener) => listener());
    };
    await change(true);
    await vi.advanceTimersByTimeAsync(2000);
    expect(mocks.notices.shown.map((notice) => [notice.text, notice.closed])).toEqual([["Demo runs as administrator. Start the application and try again.", false]]);
    // It goes with the app, before the next check has run.
    await change(false);
    expect(mocks.notices.shown.map((notice) => notice.closed)).toEqual([true]);
    // It ran normally in between, so the warning is due again, but this time the user agreed to it.
    mocks.running = true;
    await monitor.check();
    monitor.administratorAccepted();
    await change(true);
    await monitor.check();
    expect(monitor.health?.launch.state).toBe("broken");
    expect(mocks.notices.shown).toHaveLength(1);
    monitor.dispose();
  });

  it("announces one problem until a save fixes it, then checks it again", async () => {
    mocks.config.mockRejectedValue(new Error("invalid setting"));
    const { monitor } = make();
    await settle();
    await monitor.check();
    expect(mocks.notices.shown.map((notice) => notice.closed)).toEqual([false]);
    mocks.config.mockResolvedValue({ "app.path": "C:/Apps/Demo.exe" });
    mocks.saveListener?.({ uri: { fsPath: "C:/work/wintestkit.local.yaml" } });
    await settle();
    expect(monitor.configurationProblem).toBeUndefined();
    expect(monitor.health?.app.state).toBe("ok");
    // The pop-up went away with its problem.
    expect(mocks.notices.shown.map((notice) => notice.closed)).toEqual([true]);
    mocks.config.mockRejectedValue(new Error("invalid setting"));
    mocks.saveListener?.({ uri: { fsPath: "C:/work/wintestkit.yaml" } });
    await settle();
    expect(mocks.notices.shown.map((notice) => notice.closed)).toEqual([true, false]);
    monitor.dispose();
  });

  it("shows one checklist even in an already configured workspace, open at the launch mode", async () => {
    const { monitor, values } = make();
    await settle();
    expect(monitor.tour).toMatchObject({ step: "mode", phase: "setup", kind: "todo", checklist: { done: 5, total: 7 } });
    expect(monitor.tour?.checklist?.rows.map((row) => row.state)).toEqual(["done", "done", "done", "done", "done", "open", "waiting"]);
    // The checklist is on screen, so there is no setup box as well.
    expect(monitor.issue).toBeUndefined();
    expect(values.get("wintestkit.tour.completed")).toBeUndefined();
    monitor.dispose();
  });

  it("accepts the launch mode that is already set with one step, then ends on the set-up card", async () => {
    mocks.running = true;
    const { monitor, values } = make();
    await settle();
    const mode = monitor.tour?.checklist?.rows.find((row) => row.step === "mode");
    expect(mode).toMatchObject({ state: "open", text: "Testing tab runs: Start a fresh copy for each test" });
    expect(mode?.buttons.map((button) => button.id)).toEqual(["confirmMode", "modeAttach"]);
    await monitor.check();
    expect(monitor.tour?.step).toBe("mode");
    await monitor.confirmMode();
    expect(values.get("wintestkit.tour.modeConfirmed")).toBe(true);
    expect(monitor.tour).toMatchObject({ step: "complete", kind: "done", checklist: { done: 7, total: 7 } });
    expect(monitor.tour?.checklist?.rows.at(-1)).toMatchObject({ label: "You're set up", value: "7 of 7", text: "Demo is running. What next?" });
    await monitor.finish();
    expect(monitor.tour).toBeUndefined();
    expect(values.get("wintestkit.tour.completed")).toBe(true);
    monitor.dispose();
  });

  it("names the file that sets the launch mode, and asks only when no file does", async () => {
    mocks.launchFile = "wintestkit.local.yaml";
    const local = make();
    await settle();
    expect(local.monitor.tour?.checklist?.rows.find((row) => row.step === "mode")?.note).toBeUndefined();
    local.monitor.dispose();
    mocks.launchFile = undefined;
    const unset = make();
    await settle();
    const mode = unset.monitor.tour?.checklist?.rows.find((row) => row.step === "mode");
    expect(mode?.note).toBeUndefined();
    expect(mode?.buttons.map((button) => button.id)).toEqual(["confirmMode", "modeAttach"]);
    unset.monitor.dispose();
  });

  it("refreshes the checklist using the picked mode over project configuration", async () => {
    const values = new Map<string, unknown>();
    initializeRunMode({ get: (key: string) => values.get(key), update: async (key: string, value: unknown) => { values.set(key, value); } } as never);
    const { monitor } = make();
    await settle();
    await setRunMode(root as never, "attach");
    expect(monitor.tour?.checklist?.rows.find((row) => row.step === "mode")?.text).toBe("Testing tab runs: Use the running app");
    monitor.dispose();
    initializeRunMode({ get: () => undefined, update: async () => {} } as never);
  });

  it("never starts the application by itself, however setup goes", async () => {
    const { monitor } = make();
    await settle();
    await monitor.confirmMode();
    await monitor.check();
    expect(monitor.tour?.checklist?.rows.at(-1)).toMatchObject({ state: "open" });
    expect(mocks.execute.mock.calls.map(([name]) => name)).not.toContain("wintestkit.launchApp");
    monitor.dispose();
  });

  it("follows the checks as the steps are fixed, and ignores the buttons that belong to another step", async () => {
    mocks.hasProject = false;
    mocks.interpreter.mockResolvedValue(undefined);
    const { monitor } = make();
    await settle();
    expect(monitor.tour).toMatchObject({ step: "interpreter", phase: "setup", checklist: { done: 0, total: 7 } });
    expect(monitor.focus).toEqual({ dim: false, spyLit: false });
    monitor.next();
    monitor.back();
    await monitor.finish();
    expect(monitor.tour?.step).toBe("interpreter");
    mocks.interpreter.mockResolvedValue("C:/py/python.exe");
    mocks.installed.mockResolvedValue({ installed: false });
    mocks.interpreterListeners.forEach((listener) => listener());
    await vi.advanceTimersByTimeAsync(2000);
    expect(monitor.tour).toMatchObject({ step: "package" });
    expect(monitor.tour?.checklist?.rows[0]).toMatchObject({ state: "done", value: ".venv" });
    monitor.dispose();
  });

  it("asks about the launch mode once, and remembers the answer", async () => {
    mocks.config.mockResolvedValue({ "app.path": "C:/Apps/Demo.exe", launch: "per-test" });
    const { monitor, values } = make();
    await settle();
    expect(monitor.tour).toMatchObject({ step: "mode" });
    await monitor.confirmMode();
    expect(values.get("wintestkit.tour.modeConfirmed")).toBe(true);
    expect(monitor.tour).toMatchObject({ step: "launch" });
    monitor.dispose();
  });

  it("says the application isn't running once it was started and closed again", async () => {
    mocks.running = true;
    const { monitor } = make({ memento: { "wintestkit.tour.modeConfirmed": true } });
    await settle();
    expect(monitor.tour?.step).toBe("complete");
    mocks.running = false;
    await monitor.check();
    expect(monitor.tour?.checklist?.rows.at(-1)).toMatchObject({ label: "You're set up", text: "Demo isn't running yet." });
    monitor.dispose();
  });

  it("starts the Spy tour only when asked, and finishes it or closes setup from there", async () => {
    mocks.running = true;
    const { monitor, values } = make({ memento: { "wintestkit.tour.modeConfirmed": true } });
    await settle();
    expect(monitor.tour?.step).toBe("complete");
    expect(values.get("wintestkit.tour.cursor")).toBeUndefined();
    monitor.startSpyTour();
    expect(monitor.tour).toMatchObject({ step: "spy", phase: "extras" });
    expect(values.get("wintestkit.tour.cursor")).toBe("spy");
    expect(monitor.focus).toEqual({ dim: false, spyLit: true });
    for (const step of EXTRA_STEPS.slice(1)) {
      monitor.next();
      expect(monitor.tour?.step).toBe(step);
      expect(values.get("wintestkit.tour.cursor")).toBe(step);
    }
    for (const step of [...EXTRA_STEPS.slice(0, -1)].reverse()) {
      monitor.back();
      expect(monitor.tour?.step).toBe(step);
      expect(values.get("wintestkit.tour.cursor")).toBe(step);
    }
    monitor.back();
    expect(monitor.tour?.step).toBe("complete");
    expect(values.get("wintestkit.tour.cursor")).toBeUndefined();
    await monitor.finish();
    expect(values.get("wintestkit.tour.completed")).toBe(true);
    expect(monitor.tour).toBeUndefined();
    monitor.dispose();
  });

  it("does not start the Spy tour before WinTestKit is enabled", async () => {
    const { monitor, values } = make({ enabled: false });
    await settle();
    monitor.startSpyTour();
    expect(monitor.tour).toBeUndefined();
    expect(values.get("wintestkit.tour.cursor")).toBeUndefined();
    monitor.dispose();
  });

  it("skips the tutorial without disabling WinTestKit or leaving anything to resume", async () => {
    const { monitor, values } = make({ memento: { "wintestkit.tour.seen": true } });
    await settle();
    expect(monitor.tour).toBeDefined();
    await monitor.skip();
    expect(values.get("wintestkit.tour.completed")).toBe(true);
    expect(values.get("wintestkit.tour.modeConfirmed")).toBe(true);
    expect(monitor.tour).toBeUndefined();
    expect(monitor.issue).toBeUndefined();
    expect(mocks.execute).not.toHaveBeenCalledWith("wintestkit.disable");
    await monitor.check();
    expect(monitor.tour).toBeUndefined();
    monitor.dispose();
  });

  it("pauses persisted extras at every step on reload until the Spy tour is started again", async () => {
    for (const step of EXTRA_STEPS) {
      mocks.running = true;
      const { monitor, values } = make({ memento: { "wintestkit.tour.modeConfirmed": true } });
      await settle();
      monitor.startSpyTour();
      for (const previous of EXTRA_STEPS) {
        if (previous === step) break;
        monitor.next();
      }
      expect(values.get("wintestkit.tour.cursor"), step).toBe(step);
      monitor.dispose();

      const reloaded = make({ memento: Object.fromEntries(values) }).monitor;
      await settle();
      expect(reloaded.tour, step).toBeUndefined();
      expect(reloaded.focus, step).toEqual({ dim: false, spyLit: false });
      mocks.running = false;
      await reloaded.check();
      expect(reloaded.tour, step).toBeUndefined();
      expect(reloaded.focus, step).toEqual({ dim: false, spyLit: false });
      reloaded.startSpyTour();
      expect(reloaded.tour, step).toMatchObject({ step: "spy", phase: "extras" });
      reloaded.back();
      expect(reloaded.tour?.step, step).toBe("complete");
      mocks.running = true;
      await reloaded.check();
      expect(reloaded.tour?.step, step).toBe("complete");
      reloaded.dispose();
    }
  });

  it("Open Setup Guide shows the checklist in place of paused extras", async () => {
    const { monitor, values } = make({ memento: {
      "wintestkit.tour.cursor": "spyLocators",
      "wintestkit.tour.modeConfirmed": true,
    } });
    await settle();
    expect(monitor.tour).toBeUndefined();
    await monitor.show();
    expect(monitor.tour).toMatchObject({ phase: "setup" });
    expect(values.get("wintestkit.tour.cursor")).toBeUndefined();
    expect(mocks.execute).toHaveBeenCalledWith("workbench.view.extension.wintestkit");
    monitor.dispose();
  });

  it("pauses extras when their progress cannot be saved and allows an explicit restart", async () => {
    mocks.running = true;
    const { monitor, values, memento, log } = make({ memento: { "wintestkit.tour.modeConfirmed": true } });
    await settle();
    memento.update.mockRejectedValueOnce(new Error("storage unavailable"));
    monitor.startSpyTour();
    await settle();
    expect(monitor.tour).toBeUndefined();
    expect(monitor.focus).toEqual({ dim: false, spyLit: false });
    expect(log.warn).toHaveBeenCalledWith(expect.stringContaining("Cannot save tutorial progress"));
    monitor.startSpyTour();
    expect(monitor.tour?.step).toBe("spy");
    expect(values.get("wintestkit.tour.cursor")).toBe("spy");
    monitor.next();
    memento.update.mockRejectedValueOnce(new Error("storage unavailable"));
    monitor.next();
    await settle();
    expect(monitor.tour).toBeUndefined();
    monitor.startSpyTour();
    expect(monitor.tour?.step).toBe("spy");
    monitor.back();
    monitor.back();
    expect(monitor.tour?.step).toBe("complete");
    monitor.dispose();
  });

  it.each([
    { action: "finish", extras: false },
    { action: "skip", extras: false },
    { action: "finish", extras: true },
    { action: "skip", extras: true },
  ] as const)("$action publishes completion before rejected persistence (extras: $extras)", async ({ action, extras }) => {
    mocks.running = true;
    const { monitor, memento } = make({ memento: { "wintestkit.tour.modeConfirmed": true } });
    await settle();
    if (extras) {
      monitor.startSpyTour();
      monitor.next();
    }
    const changed = vi.fn();
    monitor.onDidChange(changed);
    memento.update.mockClear();
    memento.update.mockImplementation(async () => {
      expect(changed).toHaveBeenCalled();
      expect(monitor.tour).toBeUndefined();
      expect(monitor.focus).toEqual({ dim: false, spyLit: false });
      throw new Error("storage unavailable");
    });
    const completion = monitor[action]();
    expect(changed).toHaveBeenCalledTimes(1);
    expect(monitor.tour).toBeUndefined();
    expect(monitor.focus).toEqual({ dim: false, spyLit: false });
    await expect(completion).rejects.toThrow("storage unavailable");
    expect(memento.update).toHaveBeenCalledWith("wintestkit.tour.completed", true);
    expect(memento.update).toHaveBeenCalledWith("wintestkit.tour.modeConfirmed", true);
    expect(memento.update).toHaveBeenCalledWith("wintestkit.tour.cursor", undefined);
    await monitor.check();
    expect(monitor.tour).toBeUndefined();
    monitor.dispose();
  });

  it("closing extras persists completion so reopening and reloading do not replay them", async () => {
    mocks.running = true;
    const { monitor, values } = make({ memento: {
      "wintestkit.tour.cursor": "spySelection",
      "wintestkit.tour.modeConfirmed": true,
    } });
    await settle();
    monitor.startSpyTour();
    monitor.next();
    monitor.close();
    expect(monitor.tour).toBeUndefined();
    await settle();
    // Open Setup Guide shows the checklist, never the extras again.
    await monitor.show();
    expect(monitor.tour?.phase).toBe("setup");
    monitor.dispose();
    expect(values.get("wintestkit.tour.completed")).toBe(true);
    expect(values.get("wintestkit.tour.cursor")).toBeUndefined();
    const reloaded = make({ memento: Object.fromEntries(values) }).monitor;
    await settle();
    expect(reloaded.tour).toBeUndefined();
    expect(reloaded.focus).toEqual({ dim: false, spyLit: false });
    reloaded.dispose();
  });

  it.each(["complete", "spyPick"])("closing %s catches failed completion writes without replay", async (cursor) => {
    mocks.running = true;
    const { monitor, memento, log } = make({ memento: {
      ...(cursor === "complete" ? {} : { "wintestkit.tour.cursor": cursor }),
      "wintestkit.tour.modeConfirmed": true,
    } });
    await settle();
    if (cursor !== "complete") monitor.startSpyTour();
    memento.update.mockRejectedValue(new Error("storage unavailable"));
    monitor.close();
    expect(monitor.tour).toBeUndefined();
    expect(monitor.focus).toEqual({ dim: false, spyLit: false });
    await settle();
    expect(log.warn).toHaveBeenCalledWith(expect.stringContaining("Cannot save tutorial completion"));
    await monitor.check();
    expect(monitor.tour).toBeUndefined();
    monitor.dispose();
  });

  it("counts closing the introduction on the last card as finishing setup", async () => {
    mocks.running = true;
    const { monitor, values } = make({ memento: { "wintestkit.tour.modeConfirmed": true } });
    await settle();
    monitor.close();
    expect(values.get("wintestkit.tour.completed")).toBe(true);
    expect(monitor.tour).toBeUndefined();
    monitor.dispose();
  });

  it("counts closing part way as skipping: the sidebar shows the setup box, and Open Setup Guide brings the checklist back", async () => {
    mocks.hasProject = false;
    mocks.interpreter.mockResolvedValue(undefined);
    const { monitor, values } = make();
    await settle();
    expect(contexts("wintestkit.setupBlocked").at(-1)).toBe(false);
    monitor.close();
    await settle();
    expect(values.get("wintestkit.tour.completed")).toBe(true);
    expect(monitor.tour).toBeUndefined();
    expect(monitor.blocker).toMatchObject({ step: "interpreter" });
    expect(monitor.issue).toMatchObject({ step: "interpreter", actions: [] });
    expect(contexts("wintestkit.setupBlocked").at(-1)).toBe(true);
    await monitor.show();
    expect(monitor.tour).toMatchObject({ step: "interpreter", phase: "setup" });
    expect(monitor.issue).toBeUndefined();
    expect(contexts("wintestkit.setupBlocked").at(-1)).toBe(false);
    monitor.close();
    expect(monitor.tour).toBeUndefined();
    monitor.dispose();
  });

  it("reopens the blocking step after the tutorial was skipped before it was ever done", async () => {
    mocks.hasProject = false;
    mocks.interpreter.mockResolvedValue(undefined);
    const { monitor } = make({ memento: { "wintestkit.tour.seen": true } });
    await settle();
    await monitor.skip();
    expect(monitor.tour).toBeUndefined();
    expect(monitor.blocker).toMatchObject({ step: "interpreter" });
    expect(contexts("wintestkit.setupBlocked").at(-1)).toBe(true);
    await monitor.show();
    expect(monitor.tour).toMatchObject({ step: "interpreter", phase: "setup" });
    expect(contexts("wintestkit.setupBlocked").at(-1)).toBe(false);
    monitor.dispose();
  });

  it("keeps the checklist closed after a reload once it was closed, and reopens it where the checks put it", async () => {
    mocks.hasProject = false;
    mocks.installed.mockResolvedValue({ installed: false });
    const { monitor, values } = make();
    await settle();
    expect(monitor.tour?.step).toBe("package");
    monitor.close();
    await settle();
    expect(monitor.tour).toBeUndefined();
    monitor.dispose();
    const reloaded = make({ memento: Object.fromEntries(values) }).monitor;
    await settle();
    expect(reloaded.tour).toBeUndefined();
    expect(reloaded.issue?.step).toBe("package");
    await reloaded.show();
    expect(reloaded.tour?.step).toBe("package");
    reloaded.dispose();
  });

  it("ignores an invalid stored tutorial cursor", async () => {
    const { monitor } = make({ memento: { "wintestkit.tour.cursor": "invalid" } });
    await settle();
    expect(monitor.tour?.step).toBe("mode");
    expect(monitor.tour?.phase).toBe("setup");
    monitor.dispose();
  });

  const finished = {
    "wintestkit.tour.seen": true,
    "wintestkit.tour.completed": true,
    "wintestkit.setup.passed": ["interpreter", "package", "machine", "project", "app", "launch"],
  };
  const breakPackage = async () => {
    mocks.installed.mockResolvedValue({ installed: false });
    mocks.interpreterListeners.forEach((listener) => listener());
    await vi.advanceTimersByTimeAsync(2000);
  };

  it("shows a step that stopped working after setup in the setup box, never the checklist", async () => {
    const { monitor } = make({ memento: finished });
    await settle();
    expect(monitor.tour).toBeUndefined();
    expect(monitor.issue).toBeUndefined();
    await breakPackage();
    expect(monitor.tour).toBeUndefined();
    expect(monitor.issue).toMatchObject({ step: "package", tone: "warn", text: ".venv doesn't have WinTestKit yet. Install it, or choose another Python." });
    mocks.installed.mockResolvedValue({ installed: true, version: "0.4.0" });
    await monitor.check();
    expect(monitor.issue).toBeUndefined();
    monitor.dispose();
  });

  it("moves the setup box to the next broken step and hides it after the last fix", async () => {
    const { monitor } = make({ memento: finished });
    await settle();
    mocks.installed.mockResolvedValue({ installed: false });
    mocks.config.mockResolvedValue({});
    await monitor.check();
    expect(monitor.issue?.step).toBe("package");
    mocks.installed.mockResolvedValue({ installed: true, version: "0.4.0" });
    await monitor.check();
    expect(monitor.issue).toMatchObject({ step: "app", actions: [] });
    expect(monitor.tour).toBeUndefined();
    mocks.config.mockResolvedValue({ "app.path": "C:/Apps/Demo.exe" });
    await monitor.check();
    expect(monitor.issue).toBeUndefined();
    monitor.dispose();
  });

  it("tells the user with a pop-up when the tour is closed, and the pop-up brings it back", async () => {
    const { monitor } = make({ memento: finished });
    await settle();
    monitor.close();
    await breakPackage();
    const [notice] = mocks.notices.shown;
    expect(notice).toMatchObject({ text: ".venv doesn't have WinTestKit yet. Install it, or choose another Python.", buttons: ["Install WinTestKit", "Choose Python", "Details"] });
    notice.choose("Install WinTestKit");
    await vi.advanceTimersByTimeAsync(10);
    expect(mocks.execute).toHaveBeenCalledWith("wintestkit.installCompatiblePackage", root);
    await monitor.check();
    expect(mocks.notices.shown).toHaveLength(1);
    monitor.dispose();
  });

  it("takes the pop-up about a step that stopped working away when the step works again", async () => {
    const { monitor } = make({ memento: finished });
    await settle();
    monitor.close();
    mocks.config.mockResolvedValue({});
    await monitor.check();
    expect(mocks.notices.shown.map((notice) => [notice.closed, notice.buttons])).toEqual([[false, ["Open WinTestKit", "Save diagnostics"]]]);
    mocks.config.mockResolvedValue({ "app.path": "C:/Apps/Demo.exe" });
    await monitor.check();
    await settle();
    expect(mocks.notices.shown.map((notice) => notice.closed)).toEqual([true]);
    monitor.dispose();
  });

  it("opens the sidebar with the guide showing", async () => {
    mocks.hasProject = false;
    mocks.interpreter.mockResolvedValue(undefined);
    const { monitor } = make();
    await settle();
    monitor.close();
    await monitor.show();
    expect(monitor.tour?.step).toBe("interpreter");
    expect(mocks.execute).toHaveBeenCalledWith("workbench.view.extension.wintestkit");
    monitor.dispose();
  });

  it("checks nothing until WinTestKit is enabled for the workspace", async () => {
    const { monitor } = make({ enabled: false });
    await settle();
    expect(mocks.interpreter).not.toHaveBeenCalled();
    expect(monitor.health).toBeUndefined();
    expect(monitor.tour).toBeUndefined();
    monitor.dispose();
  });
});
