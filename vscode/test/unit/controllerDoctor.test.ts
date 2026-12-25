import { describe, expect, it, vi } from "vitest";
import type * as vscode from "vscode";
import type { Project } from "../../src/server/serverManager";
import type { TestSelection } from "../../src/testing/selection";

const mocks = vi.hoisted(() => ({ warning: vi.fn(), process: vi.fn<(...args: unknown[]) => Promise<number>>().mockResolvedValue(0), debug: vi.fn<(...args: unknown[]) => Promise<number>>().mockResolvedValue(3) }));
vi.mock("vscode", () => ({
  Uri: { file: (file: string) => ({ fsPath: file }) },
  Range: class {},
  TestMessage: class {
    constructor(readonly message: string) {}
  },
  workspace: { getConfiguration: () => ({ get: (_key: string, fallback: unknown) => fallback }) },
  window: { showWarningMessage: mocks.warning },
  commands: { executeCommand: vi.fn() },
}));
vi.mock("../../src/python", () => ({ getInterpreter: vi.fn(async () => "python.exe") }));
vi.mock("../../src/testing/saveSources", () => ({ saveExecutionSources: vi.fn(async () => true) }));
vi.mock("../../src/settings/files", () => ({ readConfiguration: vi.fn(async () => ({})) }));
// Exit code 3: WinTestKit's environment checks blocked the run.
vi.mock("../../src/testing/debug", () => ({ runDebugSession: mocks.debug }));
vi.mock("../../src/testing/runner", async (importOriginal) => ({ ...await importOriginal<typeof import("../../src/testing/runner")>(), runProcess: mocks.process }));
import { TestController } from "../../src/testing/controller";

describe("a run the environment checks blocked", () => {
  it("ends without waiting for the Check Environment notification to be dismissed", async () => {
    mocks.warning.mockReturnValue(new Promise(() => undefined));
    const project = { root: { fsPath: "/project", toString: () => "file:///project" } } as unknown as Project;
    const item = { id: "/project|test" } as vscode.TestItem;
    const controller = Object.assign(Object.create(TestController.prototype), {
      metadata: new WeakMap([[item, { project, nodeid: "test" }]]),
      items: new Map([[item.id, item]]),
      projects: {},
      preferences: { get: () => [] },
      lastMessages: new Map(),
      log: { error: vi.fn(), warn: vi.fn(), info: vi.fn() },
    }) as { runProject(project: Project, selection: TestSelection, run: vscode.TestRun, token: vscode.CancellationToken, debug: boolean, recording: boolean): Promise<void> };
    const run = { name: "run", errored: vi.fn(), skipped: vi.fn(), appendOutput: vi.fn() } as unknown as vscode.TestRun;
    const token = { isCancellationRequested: false, onCancellationRequested: () => ({ dispose() {} }) } as unknown as vscode.CancellationToken;
    const outcome = await Promise.race([
      controller.runProject(project, { items: [item], targets: [item] }, run, token, true, false).then(() => "ended"),
      new Promise((resolve) => setTimeout(() => resolve("still waiting"), 2000)),
    ]);
    expect(mocks.warning).toHaveBeenCalledWith("WinTestKit's environment checks blocked this run.", "Check Environment");
    expect(outcome).toBe("ended");
  });
});

describe("protected run arguments", () => {
  it.each([[false, false], [true, false], [false, true]])("reports ignored arguments for debug %s recording %s", async (debug, recording) => {
    const project = { root: { fsPath: "/project", toString: () => "file:///project" } } as unknown as Project;
    const item = { id: "/project|test" } as vscode.TestItem;
    const blocked = ["--report", "out", "--report=x", "--no-report", "--no-html", "--events", "u", "--no-rep", "--wtk-report=x"];
    const extra = ["--timeout", "5", ...blocked.slice(0, 8), "--", blocked[8], "-k", "ok"];
    const log = { error: vi.fn(), warn: vi.fn(), info: vi.fn() };
    const controller = Object.assign(Object.create(TestController.prototype), {
      metadata: new WeakMap([[item, { project, nodeid: "test" }]]), items: new Map([[item.id, item]]),
      projects: {}, lastMessages: new Map(), log, preferences: { get: (key: string) => key === "run.extraArgs" ? extra : [] },
      startRunReport: vi.fn(async () => undefined),
    }) as { runProject(project: Project, selection: TestSelection, run: vscode.TestRun, token: vscode.CancellationToken, debug: boolean, recording: boolean): Promise<void> };
    const run = { name: "run", errored: vi.fn(), skipped: vi.fn(), appendOutput: vi.fn() } as unknown as vscode.TestRun;
    const token = { isCancellationRequested: false, onCancellationRequested: () => ({ dispose() {} }) } as unknown as vscode.CancellationToken;
    mocks.process.mockClear(); mocks.debug.mockClear();
    await controller.runProject(project, { items: [item], targets: [item] }, run, token, debug, recording);
    const message = `Ignored ${blocked.join(" ")} from Additional run arguments: the Testing view needs its own report.`;
    expect(run.appendOutput).toHaveBeenCalledWith(message + "\r\n");
    expect(log.warn).toHaveBeenCalledWith(message);
    if (debug) expect(mocks.debug.mock.calls[0][7]).toEqual({ extraArgs: ["--timeout", "5", "--", "-k", "ok"] });
    else {
      const args = mocks.process.mock.calls[0][2] as string[];
      expect(args.slice(args.indexOf("--"))).toEqual(["--", "--continue-on-collection-errors", "-k", "ok", "test"]);
      expect(args).not.toContain("--highlight");
      expect(args).toContain("--timeout");
      if (recording) expect(args.indexOf("retain-on-failure")).toBeLessThan(args.indexOf("--"));
    }
  });
});

it("uses the report retention preference when a report starts", async () => {
  const prune = vi.fn(async () => {});
  const controller = Object.assign(Object.create(TestController.prototype), {
    preferences: { get: () => 7 }, reports: { history: { start: vi.fn(), prune } },
    activeRunNames: new Set(), log: { warn: vi.fn() },
  }) as { startRunReport(project: Project, name: string): Promise<string | undefined> };
  await controller.startRunReport({ root: { fsPath: "/project", toString: () => "file:///project" }, name: "demo" } as Project, "run");
  expect(prune).toHaveBeenCalledWith(7, new Set());
});
