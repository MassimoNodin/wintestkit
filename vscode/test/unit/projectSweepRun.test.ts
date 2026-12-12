import { beforeEach, describe, expect, it, vi } from "vitest";
import type { Projects } from "../../src/projects";
import type { DiscoveryStore } from "../../src/discovery/store";
import type { ServerManager, Project } from "../../src/server/serverManager";
import { RpcError } from "../../src/server/jsonrpc";

const mocks = vi.hoisted(() => ({
  commands: new Map<string, () => Promise<void>>(),
  request: vi.fn(),
  report: "",
  cancel: undefined as (() => void) | undefined,
}));
vi.mock("vscode", () => ({
  languages: { createDiagnosticCollection: () => ({ clear: vi.fn(), set: vi.fn(), dispose: vi.fn() }) },
  commands: {
    registerCommand: (name: string, handler: () => Promise<void>) => {
      mocks.commands.set(name, handler);
      return { dispose() {} };
    },
    executeCommand: vi.fn(),
  },
  window: {
    activeTextEditor: undefined,
    showWarningMessage: vi.fn(async () => "Run sweep"),
    showInformationMessage: vi.fn(async () => undefined),
    withProgress: async (
      _options: unknown,
      task: (progress: unknown, token: unknown) => Promise<void>,
    ) =>
      task(
        { report: vi.fn() },
        {
          onCancellationRequested: (listener: () => void) => {
            mocks.cancel = listener;
            return { dispose() {} };
          },
        },
      ),
  },
  ProgressLocation: { Notification: 15 },
  DiagnosticSeverity: { Warning: 1 },
  Range: class {},
  Diagnostic: class {},
  Uri: {
    file: (fsPath: string) => ({ fsPath }),
    parse: (value: string) => ({ value }),
    joinPath: (base: { fsPath: string }, ...parts: string[]) => ({ fsPath: [base.fsPath, ...parts].join("/") }),
  },
  workspace: {
    asRelativePath: (file: string) => file,
    fs: {
      createDirectory: vi.fn(),
      writeFile: vi.fn(async (_uri: unknown, data: Uint8Array) => {
        mocks.report = Buffer.from(data).toString("utf8");
      }),
    },
  },
}));
vi.mock("../../src/settings/files", () => ({ readConfiguration: vi.fn(async () => ({ launch: "per-test" })) }));
vi.mock("../../src/testing/saveSources", () => ({ saveExecutionSources: vi.fn() }));
vi.mock("../../src/editor/appRecovery", () => ({ recoverStoppedApp: vi.fn() }));
vi.mock("../../src/editor/checkAfterFlow", () => ({
  rememberedPageFlows: () =>
    ["A", "B", "C"].map((page) => ({ file: "C:/p/pages.py", page, flowFile: "C:/p/flows.py", flowName: "to_" + page })),
}));
import { ProjectSweep } from "../../src/editor/projectSweep";
import { saveExecutionSources } from "../../src/testing/saveSources";
import { recoverStoppedApp } from "../../src/editor/appRecovery";

const project = { root: { fsPath: "C:/p" }, name: "p" } as Project;
const discovery = {
  pages: ["A", "B", "C"].map((qualname) => ({ file: "C:/p/pages.py", qualname, elements: [] })),
  flows: ["A", "B", "C"].map((page) => ({ file: "C:/p/flows.py", name: "to_" + page, runnable: true, parameters: [] })),
};
const flowsRun = () =>
  mocks.request.mock.calls.filter(([method]) => method === "flow.run").map(([, params]) => (params as { name: string }).name);
const sweep = () => mocks.commands.get("wintestkit.sweepProject")!();

beforeEach(() => {
  vi.clearAllMocks();
  mocks.report = "";
  vi.mocked(saveExecutionSources).mockResolvedValue(true);
  vi.mocked(recoverStoppedApp).mockResolvedValue(false);
  new ProjectSweep(
    { projectFor: () => project, all: [project] } as unknown as Projects,
    { get: () => discovery } as unknown as DiscoveryStore,
    { get: async () => ({ client: { request: mocks.request } }) } as unknown as ServerManager,
    {} as never,
  );
});

describe("project sweep run", () => {
  it("saves the project's Python files first and runs nothing when that is declined", async () => {
    vi.mocked(saveExecutionSources).mockResolvedValue(false);
    await sweep();
    expect(saveExecutionSources).toHaveBeenCalledWith(expect.anything(), project);
    expect(mocks.request).not.toHaveBeenCalled();
  });
  it("stops at the first page when the app is gone and is not started again", async () => {
    mocks.request.mockRejectedValue(new RpcError(-32002, "App is not running"));
    await sweep();
    expect(flowsRun()).toEqual(["to_A"]);
    expect(recoverStoppedApp).toHaveBeenCalledOnce();
    expect(mocks.report).toContain("Status: Stopped: the app is not running (3 of 3 pages not visited)");
  });
  it("retries the page once the app was started again", async () => {
    vi.mocked(recoverStoppedApp).mockResolvedValueOnce(true);
    mocks.request.mockImplementation(async (method: string, params: { name?: string }) => {
      if (method === "flow.run" && params.name === "to_A" && flowsRun().length === 1)
        throw new RpcError(-32002, "App is not running");
      if (method === "flow.run") return { status: "passed", durationMs: 1 };
      return { results: [] };
    });
    await sweep();
    expect(flowsRun()).toEqual(["to_A", "to_A", "to_B", "to_C"]);
    expect(mocks.report).toContain("Status: Complete");
  });
  it("stops and still writes its report when starting the app again fails", async () => {
    vi.mocked(recoverStoppedApp).mockRejectedValueOnce(new Error("Launch failed"));
    mocks.request.mockRejectedValue(new RpcError(-32002, "App is not running"));
    await sweep();
    expect(flowsRun()).toEqual(["to_A"]);
    expect(mocks.report).toContain("Status: Stopped: the app is not running (3 of 3 pages not visited)");
  });
  it("keeps going past a failed flow while the app still runs", async () => {
    mocks.request.mockImplementation(async (method: string, params: { name?: string }) => {
      if (method === "app.status") return { running: true, pids: [1], owned: true };
      if (method === "flow.run") return params.name === "to_A" ? { status: "failed", durationMs: 1, message: "boom" } : { status: "passed", durationMs: 1 };
      return { results: [] };
    });
    await sweep();
    expect(flowsRun()).toEqual(["to_A", "to_B", "to_C"]);
    expect(mocks.report).toContain("- A: flow to_A failed: boom");
  });
  it("stops after a failed flow that took the app down with it", async () => {
    mocks.request.mockImplementation(async (method: string) => {
      if (method === "app.status") return { running: false, pids: [], owned: false };
      return { status: "failed", durationMs: 1, message: "crashed" };
    });
    await sweep();
    expect(flowsRun()).toEqual(["to_A"]);
    expect(mocks.report).toContain("(2 of 3 pages not visited)");
  });
  it("cancels without waiting for the flow that is running", async () => {
    mocks.request.mockImplementation((method: string) => {
      if (method === "flow.run") {
        queueMicrotask(() => mocks.cancel?.());
        return new Promise(() => undefined);
      }
      return Promise.resolve({ results: [] });
    });
    await sweep();
    expect(flowsRun()).toEqual(["to_A"]);
    expect(mocks.report).toContain("Status: Cancelled");
    expect(mocks.report).toContain("cancelled while flow to_A was running");
  });
});
