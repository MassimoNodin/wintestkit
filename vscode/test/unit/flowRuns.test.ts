import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type * as vscode from "vscode";
import type { Projects } from "../../src/projects";
import type { DiscoveryStore } from "../../src/discovery/store";
import type { ServerManager, Project } from "../../src/server/serverManager";
import { RpcError } from "../../src/server/jsonrpc";

const mocks = vi.hoisted(() => ({
  commands: new Map<string, (target?: unknown) => Promise<void>>(),
  executeCommand: vi.fn(),
  rediscover: undefined as ((project: unknown) => void) | undefined,
  request: vi.fn(),
  info: vi.fn(),
  error: vi.fn(),
  status: vi.fn(),
  show: vi.fn(),
  log: vi.fn(),
  logError: vi.fn(),
  input: vi.fn(),
  showDocument: vi.fn(),
  readConfiguration: vi.fn(),
  flows: [] as unknown[],
}));
vi.mock("vscode", () => ({
  EventEmitter: class {
    private listeners: Array<() => void> = [];
    event = (listener: () => void) => {
      this.listeners.push(listener);
      return { dispose() {} };
    };
    fire = () => this.listeners.forEach((listener) => listener());
    dispose = vi.fn();
  },
  commands: {
    registerCommand: (
      name: string,
      handler: (target?: unknown) => Promise<void>,
    ) => {
      mocks.commands.set(name, handler);
      return { dispose() {} };
    },
    executeCommand: mocks.executeCommand,
  },
  Uri: { file: (file: string) => ({ fsPath: file }) },
  Position: class {
    constructor(readonly line: number, readonly character: number) {}
  },
  Range: class {
    constructor(readonly start: unknown, readonly end: unknown) {}
  },
  window: {
    showTextDocument: mocks.showDocument,
    showInformationMessage: mocks.info,
    showErrorMessage: mocks.error,
    setStatusBarMessage: mocks.status,
    showInputBox: mocks.input,
  },
}));
vi.mock("../../src/settings/files", () => ({
  readConfiguration: mocks.readConfiguration,
}));
vi.mock("../../src/testing/saveSources", () => ({ saveExecutionSources: vi.fn() }));
import path from "node:path";
import { FlowRuns, flowKey } from "../../src/editor/flowRuns";
import { saveExecutionSources } from "../../src/testing/saveSources";

const project = { root: { fsPath: "/project" }, name: "project" } as Project;
const target = { file: "/project/flows/tour.py", name: "tour" };
let flows: FlowRuns;
const run = () => mocks.commands.get("wintestkit.runFlow")!(target);
beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(saveExecutionSources).mockResolvedValue(true);
  mocks.readConfiguration.mockResolvedValue({ launch: "per-test" });
  mocks.commands.clear();
  mocks.flows = [];
  mocks.error.mockResolvedValue(undefined);
  flows = new FlowRuns(
    { projectFor: () => project } as unknown as Projects,
    {
      get: () => ({ flows: mocks.flows }),
      onDidChange: (listener: (project: unknown) => void) => {
        mocks.rediscover = listener;
        return { dispose() {} };
      },
    } as unknown as DiscoveryStore,
    {
      get: async () => ({ client: { request: mocks.request } }),
    } as unknown as ServerManager,
    { info: mocks.log, error: mocks.logError, show: mocks.show } as unknown as vscode.LogOutputChannel,
  );
});
afterEach(() => flows.dispose());

describe("flow runs", () => {
  it("runs a flow from the Pages & Flows context menu, which names it flowName", async () => {
    mocks.request.mockResolvedValue({ status: "passed", durationMs: 1 });
    await mocks.commands.get("wintestkit.runFlow")!({
      webviewSection: "flow",
      preventDefaultContextMenuItems: true,
      file: target.file,
      flowName: "tour",
    });
    expect(mocks.request).toHaveBeenCalledWith("flow.run", target, 600000);
    expect(flows.states.get(flowKey(target))?.status).toBe("passed");
  });
  it("ignores a second click while the flow's parameters are being asked for", async () => {
    mocks.flows = [{ name: "tour", file: target.file, parameters: [{ name: "user", type: "str", required: true }] }];
    let answer: (value: string) => void = () => undefined;
    mocks.input.mockReturnValueOnce(new Promise((resolve) => (answer = resolve)));
    mocks.request.mockResolvedValue({ status: "passed", durationMs: 1 });
    const first = run();
    await vi.waitFor(() => expect(mocks.input).toHaveBeenCalledOnce());
    await run();
    expect(mocks.info).toHaveBeenCalledWith("tour is already running.");
    expect(mocks.input).toHaveBeenCalledOnce();
    answer("ada");
    await first;
    expect(mocks.request).toHaveBeenCalledOnce();
    expect(mocks.request).toHaveBeenCalledWith("flow.run", { ...target, arguments: { user: "ada" } }, 600000);
  });
  it("does not execute a flow when saving was declined or failed", async () => {
    vi.mocked(saveExecutionSources).mockResolvedValue(false);
    await run();
    expect(mocks.request).not.toHaveBeenCalled();
    expect(flows.states.has(flowKey(target))).toBe(false);
  });
  it("runs the flow with a long timeout and records a pass", async () => {
    mocks.request.mockResolvedValue({ status: "passed", durationMs: 12.4 });
    await run();
    expect(mocks.request).toHaveBeenCalledWith("flow.run", target, 600000);
    expect(flows.states.get(flowKey(target))).toEqual({
      status: "passed",
      durationMs: 12.4,
    });
    expect(mocks.status).toHaveBeenCalledWith(
      expect.stringContaining("tour passed in 12 ms"),
      5000,
    );
    expect(mocks.error).not.toHaveBeenCalled();
  });
  it("shows the spinner state while running and notifies listeners", async () => {
    let finish: (value: unknown) => void = () => undefined;
    mocks.request.mockReturnValue(new Promise((resolve) => (finish = resolve)));
    const changed = vi.fn();
    flows.onDidChange(changed);
    const running = run();
    await vi.waitFor(() =>
      expect(flows.states.get(flowKey(target))).toEqual({ status: "running" }),
    );
    expect(changed).toHaveBeenCalled();
    await run();
    expect(mocks.info).toHaveBeenCalledWith("tour is already running.");
    expect(mocks.request).toHaveBeenCalledOnce();
    finish({ status: "passed", durationMs: 1 });
    await running;
    expect(flows.states.get(flowKey(target))?.status).toBe("passed");
  });
  it("reports a failed flow and can open the output", async () => {
    mocks.request.mockResolvedValue({
      status: "failed",
      durationMs: 3,
      message: "AssertionError: boom",
    });
    mocks.error.mockResolvedValue("Details");
    await run();
    expect(mocks.error).toHaveBeenCalledWith(
      "Flow tour stopped: something went wrong. Check the details and try again.",
      "Details",
      "Save diagnostics",
    );
    expect(mocks.show).toHaveBeenCalled();
    expect(mocks.log).toHaveBeenCalledWith("Flow tour failed: AssertionError: boom");
    expect(flows.states.get(flowKey(target))?.status).toBe("failed");
  });
  describe("a failure the server explains", () => {
    const failed = (failure: Record<string, unknown>) => ({
      status: "failed",
      durationMs: 3,
      message: "ElementNotFoundError: raw text with value hunter2",
      failure,
    });
    const page = { name: "PrintPage", file: "pages/print.py", line: 12 };
    it("says where it stopped and why, with the buttons for a missing element", async () => {
      mocks.request.mockResolvedValue(
        failed({ kind: "element_not_found", summary: "print_button wasn't found.", next: "Check its locator.", line: 53, page }),
      );
      await run();
      expect(mocks.error).toHaveBeenCalledWith(
        "tour stopped at line 53: print_button wasn't found. Check its locator.",
        "Open definition",
        "Details",
      );
      expect(JSON.stringify(mocks.error.mock.calls)).not.toContain("hunter2");
    });
    it("opens the page definition from its project-relative path", async () => {
      mocks.request.mockResolvedValue(failed({ kind: "ambiguous", summary: "ok matches 2 elements.", page }));
      mocks.error.mockResolvedValue("Open definition");
      await run();
      expect(mocks.showDocument).toHaveBeenCalledWith(
        { fsPath: path.resolve("/project", "pages/print.py") },
        { selection: { start: { line: 11, character: 0 }, end: { line: 11, character: 0 } } },
      );
    });
    it("keeps the flow's state with real paths for the lens and the line mark", async () => {
      mocks.request.mockResolvedValue(
        failed({ kind: "check_failed", summary: "The total is wrong.", file: "flows/tour.py", line: 7 }),
      );
      await run();
      const state = flows.states.get(flowKey(target));
      expect(state).toMatchObject({
        status: "failed",
        failure: { file: path.resolve("/project", "flows/tour.py"), line: 7 },
      });
    });
    it("a failed check opens its line, and offers no diagnostics", async () => {
      mocks.request.mockResolvedValue(
        failed({ kind: "check_failed", summary: "The total is wrong.", file: "flows/tour.py", line: 7 }),
      );
      mocks.error.mockResolvedValue("Open line");
      await run();
      expect(mocks.error).toHaveBeenCalledWith("tour stopped at line 7: The total is wrong.", "Open line", "Details");
      expect(mocks.showDocument).toHaveBeenCalledWith(
        { fsPath: path.resolve("/project", "flows/tour.py") },
        { selection: { start: { line: 6, character: 0 }, end: { line: 6, character: 0 } } },
      );
    });
    it("offers to start an app that isn't running", async () => {
      mocks.readConfiguration.mockResolvedValue({ "app.process": "calc.exe" });
      mocks.request.mockResolvedValue(
        failed({ kind: "app_not_running", summary: "calc isn't running.", next: "Start calc, then run the flow again." }),
      );
      mocks.error.mockResolvedValue("Start calc");
      await run();
      expect(mocks.error).toHaveBeenCalledWith(
        "tour stopped: calc isn't running. Start calc, then run the flow again.",
        "Start calc",
        "Details",
      );
      expect(mocks.executeCommand).toHaveBeenCalledWith("wintestkit.launchAppStrict", { resourceUri: project.root });
    });
    it("does not offer to start an app in attach mode", async () => {
      mocks.readConfiguration.mockResolvedValue({ launch: "attach", "app.process": "calc.exe" });
      mocks.request.mockResolvedValue(failed({ kind: "app_not_running", summary: "calc isn't running." }));
      await run();
      expect(mocks.error).toHaveBeenCalledWith("tour stopped: calc isn't running.", "Details");
    });
    it("an unexplained stop opens its line, the log or diagnostics", async () => {
      mocks.request.mockResolvedValue(
        failed({ kind: "other", summary: "tour stopped at line 9.", file: "flows/tour.py", line: 9 }),
      );
      mocks.error.mockResolvedValue("Save diagnostics");
      await run();
      expect(mocks.error).toHaveBeenCalledWith("tour stopped at line 9.", "Open line", "Details", "Save diagnostics");
      expect(mocks.executeCommand).toHaveBeenCalledWith("wintestkit.saveDiagnostics");
    });
    it("Details opens the log", async () => {
      mocks.request.mockResolvedValue(failed({ kind: "window_not_found", summary: "The Print window wasn't found." }));
      mocks.error.mockResolvedValue("Details");
      await run();
      expect(mocks.error).toHaveBeenCalledWith("tour stopped: The Print window wasn't found.", "Details");
      expect(mocks.show).toHaveBeenCalled();
    });
  });
  describe("flow arguments", () => {
    it("says which value it asks for, how many follow and what the flow does", async () => {
      mocks.flows = [{ name: "tour", file: target.file, summary: "Shows the user around.", parameters: [
        { name: "user", type: "str", required: true }, { name: "stops", type: "int", required: false, default: 3 },
      ] }];
      mocks.request.mockResolvedValue({ status: "passed", durationMs: 1 });
      mocks.input.mockResolvedValueOnce("ada").mockResolvedValueOnce("5");
      await run();
      expect(mocks.input.mock.calls.map(([options]) => [options.title, options.prompt])).toEqual([
        ["tour (1 of 2): user", "Shows the user around. Enter text (required)."],
        ["tour (2 of 2): stops", "Shows the user around. Enter a whole number (optional)."],
      ]);
      expect(mocks.request).toHaveBeenCalledWith("flow.run", { ...target, arguments: { user: "ada", stops: 5 } }, 600000);
      // A flow without a docstring, from an older package too, and with one value.
      mocks.input.mockClear();
      mocks.flows = [{ name: "tour", file: target.file, parameters: [{ name: "user", type: "str", required: true }] }];
      mocks.input.mockResolvedValueOnce(undefined);
      await run();
      expect(mocks.input.mock.calls[0][0]).toMatchObject({ title: "tour: user", prompt: "Enter text (required)." });
    });
    it("checks a number in the input box and never starts with a bad one", async () => {
      mocks.flows = [{ name: "tour", file: target.file, parameters: [{ name: "count", type: "int", required: true }] }];
      mocks.input.mockResolvedValueOnce("abc");
      await run();
      const options = mocks.input.mock.calls[0][0] as { validateInput: (text: string) => string | undefined };
      expect(options.validateInput("abc")).toBe("Enter a whole number, like 3.");
      expect(options.validateInput("3")).toBeUndefined();
      expect(mocks.error).not.toHaveBeenCalled();
      expect(mocks.request).not.toHaveBeenCalled();
    });
    it("asks for a decimal number the same way", async () => {
      mocks.flows = [{ name: "tour", file: target.file, parameters: [{ name: "ratio", type: "float", required: false }] }];
      mocks.input.mockResolvedValueOnce(undefined);
      await run();
      const options = mocks.input.mock.calls[0][0] as { validateInput: (text: string) => string | undefined };
      expect(options.validateInput("x")).toBe("Enter a number, like 1.5.");
      expect(options.validateInput("")).toBeUndefined();
      expect(options.validateInput("1.5")).toBeUndefined();
    });
  });
  it("offers to launch a stopped app and retries the flow", async () => {
    mocks.request
      .mockRejectedValueOnce(new RpcError(-32002, "App is not running"))
      .mockResolvedValueOnce({ status: "passed", durationMs: 1 });
    mocks.info.mockResolvedValue("Start the application");
    await run();
    expect(mocks.info).toHaveBeenCalledWith("the application isn't running.", "Start the application");
    expect(mocks.executeCommand).toHaveBeenCalledWith("wintestkit.launchAppStrict", {
      resourceUri: project.root,
    });
    expect(mocks.request).toHaveBeenCalledTimes(2);
    expect(flows.states.get(flowKey(target))?.status).toBe("passed");
  });
  it("doesn't look like it is running while it waits for an answer about a stopped app", async () => {
    let answer: (value: string | undefined) => void = () => undefined;
    mocks.request.mockRejectedValueOnce(new RpcError(-32002, "App is not running")).mockResolvedValue({ status: "passed", durationMs: 1 });
    mocks.info.mockReturnValueOnce(new Promise((resolve) => (answer = resolve)));
    const changed = vi.fn();
    flows.onDidChange(changed);
    const first = run();
    await vi.waitFor(() => expect(mocks.info).toHaveBeenCalledOnce());
    expect(flows.states.has(flowKey(target))).toBe(false);
    expect(changed).toHaveBeenCalledTimes(2);
    // Run again meanwhile: the answer to the first question doesn't start it twice.
    let finish: (value: unknown) => void = () => undefined;
    mocks.request.mockReturnValueOnce(new Promise((resolve) => (finish = resolve)));
    const second = run();
    await vi.waitFor(() => expect(mocks.request).toHaveBeenCalledTimes(2));
    answer("Start the application");
    await first;
    expect(mocks.request).toHaveBeenCalledTimes(2);
    expect(flows.states.get(flowKey(target))?.status).toBe("running");
    finish({ status: "passed", durationMs: 1 });
    await second;
    expect(flows.states.get(flowKey(target))?.status).toBe("passed");
  });
  it("does not retry after a failed staged launch", async () => {
    mocks.request.mockRejectedValueOnce(new RpcError(-32002, "App is not running"));
    mocks.info.mockResolvedValue("Start the application");
    mocks.executeCommand.mockRejectedValueOnce(new Error("Launch failed"));
    await run();
    expect(mocks.request).toHaveBeenCalledOnce();
    expect(mocks.error).toHaveBeenCalledWith("Couldn't run flow tour. Try again.", "Details", "Save diagnostics");
    expect(mocks.logError).toHaveBeenCalledWith("Error: Launch failed");
    expect(flows.states.has(flowKey(target))).toBe(false);
  });
  it("shows other errors and clears the running state", async () => {
    mocks.request.mockRejectedValue(
      new RpcError(-32003, "flow 'tour' cannot be run from the editor"),
    );
    await run();
    expect(mocks.error).toHaveBeenCalledWith("Couldn't run flow tour. Try again.", "Details", "Save diagnostics");
    expect(mocks.logError).toHaveBeenCalledWith(expect.stringContaining("flow 'tour' cannot be run from the editor"));
    expect(flows.states.has(flowKey(target))).toBe(false);
  });
  it("drops finished results when the project is rediscovered", async () => {
    mocks.request.mockResolvedValue({ status: "passed", durationMs: 1 });
    await run();
    flows.states.set(flowKey({ ...target, name: "slow" }), {
      status: "running",
    });
    mocks.rediscover?.(project);
    expect([...flows.states.keys()]).toEqual([
      flowKey({ ...target, name: "slow" }),
    ]);
  });
});
