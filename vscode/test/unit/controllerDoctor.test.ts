import { describe, expect, it, vi } from "vitest";
import type * as vscode from "vscode";
import type { Project } from "../../src/server/serverManager";

const mocks = vi.hoisted(() => ({ warning: vi.fn() }));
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
vi.mock("../../src/testing/debug", () => ({ runDebugSession: vi.fn(async () => 3) }));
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
      lastMessages: new Map(),
      log: { error: vi.fn(), warn: vi.fn(), info: vi.fn() },
    }) as { runProject(project: Project, items: vscode.TestItem[], run: vscode.TestRun, token: vscode.CancellationToken, debug: boolean, recording: boolean): Promise<void> };
    const run = { name: "run", errored: vi.fn(), skipped: vi.fn(), appendOutput: vi.fn() } as unknown as vscode.TestRun;
    const token = { isCancellationRequested: false, onCancellationRequested: () => ({ dispose() {} }) } as unknown as vscode.CancellationToken;
    const outcome = await Promise.race([
      controller.runProject(project, [item], run, token, true, false).then(() => "ended"),
      new Promise((resolve) => setTimeout(() => resolve("still waiting"), 2000)),
    ]);
    expect(mocks.warning).toHaveBeenCalledWith("WinTestKit's environment checks blocked this run.", "Check Environment");
    expect(outcome).toBe("ended");
  });
});
