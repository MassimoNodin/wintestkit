import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Projects } from "../../src/projects";
import type { DiscoveryStore } from "../../src/discovery/store";
import type { ServerManager, Project } from "../../src/server/serverManager";
import type { DiscoveryResult } from "../../src/protocol/generated";
import { RpcError } from "../../src/server/jsonrpc";

const mocks = vi.hoisted(() => ({
  commands: new Map<string, () => Promise<void>>(),
  request: vi.fn(),
  info: vi.fn(),
  warning: vi.fn(),
  status: vi.fn(),
  progress: vi.fn(),
  recover: vi.fn(),
  failure: vi.fn(),
  cancelFromProgress: undefined as (() => void) | undefined,
}));
vi.mock("vscode", () => {
  class EventEmitter {
    private listeners: Array<() => void> = [];
    event = (listener: () => void) => {
      this.listeners.push(listener);
      return { dispose() {} };
    };
    fire = () => this.listeners.forEach((listener) => listener());
    dispose = vi.fn();
  }
  class CancellationTokenSource {
    private listeners: Array<() => void> = [];
    token = {
      isCancellationRequested: false,
      onCancellationRequested: (listener: () => void) => {
        this.listeners.push(listener);
        return { dispose() {} };
      },
    };
    cancel() {
      this.token.isCancellationRequested = true;
      this.listeners.forEach((listener) => listener());
    }
    dispose() {}
  }
  return {
    EventEmitter,
    CancellationTokenSource,
    ProgressLocation: { Notification: 15 },
    commands: {
      registerCommand: (name: string, handler: () => Promise<void>) => {
        mocks.commands.set(name, handler);
        return { dispose() {} };
      },
    },
    window: {
      showInformationMessage: mocks.info,
      showWarningMessage: mocks.warning,
      setStatusBarMessage: mocks.status,
      withProgress: async (
        _options: unknown,
        task: (progress: { report: typeof mocks.progress }, token: unknown) => Promise<void>,
      ) => {
        const source = new CancellationTokenSource();
        mocks.cancelFromProgress = () => source.cancel();
        return task({ report: mocks.progress }, source.token);
      },
    },
  };
});
vi.mock("../../src/editor/appRecovery", () => ({ recoverStoppedApp: mocks.recover }));
vi.mock("../../src/plainFailure", () => ({ plainFailure: mocks.failure }));
import { PRESENCE_BATCH, PagePresenceStore, describePresence } from "../../src/editor/pagePresence";

const range = { start: { line: 0, character: 0 }, end: { line: 0, character: 1 } };
const project = { root: { fsPath: "/project" }, name: "project" } as Project;
const pages = (count: number): DiscoveryResult["pages"] =>
  Array.from({ length: count }, (_, index) => ({
    id: `pages/p${index}.py::Page${index}`,
    name: `Page${index}`,
    qualname: `Page${index}`,
    file: `/project/pages/p${index}.py`,
    bases: ["Page"],
    range,
    nameRange: range,
    elements: [],
  }));
let discovered: DiscoveryResult["pages"] = [];
let store: PagePresenceStore;
const answer = (statuses: (index: number) => string) =>
  mocks.request.mockImplementation(async (_method: string, params: { pages: Array<{ file: string; page: string }> }) => ({
    results: params.pages.map((page) => ({
      ...page,
      status: statuses(Number(page.page.slice(4))),
      durationMs: 1,
      anchor: "ok",
    })),
  }));
beforeEach(() => {
  vi.clearAllMocks();
  mocks.commands.clear();
  discovered = pages(7);
  store = new PagePresenceStore(
    { all: [project] } as unknown as Projects,
    { get: () => ({ pages: discovered }) } as unknown as DiscoveryStore,
    { get: async () => ({ client: { request: mocks.request } }) } as unknown as ServerManager,
  );
});
afterEach(() => store.dispose());

describe("Check open pages", () => {
  it("asks for every page in small batches and keeps each answer by page", async () => {
    answer((index) => (index % 2 ? "present" : "absent"));
    const changes = vi.fn();
    store.onDidChange(changes);
    await mocks.commands.get("wintestkit.checkOpenPages")!();
    expect(mocks.request.mock.calls.map(([method, params]) => [method, params.pages.length])).toEqual([
      ["page.presence", PRESENCE_BATCH],
      ["page.presence", 7 - PRESENCE_BATCH],
    ]);
    expect(store.get("/project/pages/p1.py", "Page1")?.status).toBe("present");
    expect(store.get("/project/pages/p2.py", "Page2")?.status).toBe("absent");
    expect(store.progress).toEqual({ running: false, done: 7, total: 7 });
    expect(mocks.progress).toHaveBeenLastCalledWith({ message: "7 of 7", increment: (100 * 2) / 7 });
    expect(mocks.status).toHaveBeenCalledWith("$(check) 3 of 7 pages open", 5000);
    expect(changes.mock.calls.length).toBeGreaterThanOrEqual(3);
    store.clear();
    expect(store.get("/project/pages/p1.py", "Page1")).toBeUndefined();
  });
  it("stops between batches when the button is pressed again or the progress is cancelled", async () => {
    let release!: () => void;
    mocks.request.mockImplementationOnce(async (_method: string, params: { pages: Array<{ file: string; page: string }> }) => {
      await new Promise<void>((resolve) => (release = resolve));
      return { results: params.pages.map((page) => ({ ...page, status: "present", durationMs: 1 })) };
    });
    const running = store.toggle();
    await vi.waitFor(() => expect(store.progress.running).toBe(true));
    await store.toggle();
    release();
    await running;
    expect(mocks.request).toHaveBeenCalledOnce();
    expect(store.progress).toEqual({ running: false, done: PRESENCE_BATCH, total: 7 });
    expect(mocks.status).toHaveBeenCalledWith("$(check) 5 of 5 pages open (stopped early)", 5000);
  });
  it("offers to start a stopped app and retries the batch", async () => {
    mocks.request.mockRejectedValueOnce(new RpcError(-32002, "App is not running."));
    answer(() => "absent");
    mocks.recover.mockResolvedValue(true);
    await store.toggle();
    expect(mocks.recover).toHaveBeenCalledWith(project, expect.anything());
    expect(store.progress.done).toBe(7);
    mocks.request.mockReset();
    mocks.request.mockRejectedValue(new RpcError(-32002, "App is not running."));
    mocks.recover.mockResolvedValue(false);
    await store.toggle();
    expect(store.progress).toEqual({ running: false, done: 0, total: 7 });
  });
  it("asks for an update when the server predates the check, and reports other failures", async () => {
    mocks.request.mockRejectedValue(new RpcError(-32601, "method not found"));
    await store.toggle();
    expect(mocks.warning).toHaveBeenCalledWith("Update WinTestKit to check which pages are open.");
    mocks.request.mockRejectedValue(new Error("pipe closed"));
    await store.toggle();
    expect(mocks.failure).toHaveBeenCalledWith(expect.stringContaining("Couldn't check which pages are open"), expect.any(Error), undefined);
  });
  it("says so when there are no pages, and describes each answer for a tooltip", async () => {
    discovered = [];
    await store.toggle();
    expect(mocks.request).not.toHaveBeenCalled();
    expect(mocks.info).toHaveBeenCalledWith(expect.stringContaining("no pages to check"));
    const at = Date.UTC(2026, 0, 1, 10, 0, 0);
    expect(describePresence({ status: "present", anchor: "heading", checkedAt: at })).toMatch(/^Open on screen: found heading \(checked /);
    expect(describePresence({ status: "present", checkedAt: at })).toMatch(/^Open on screen: found its window/);
    expect(describePresence({ status: "absent", checkedAt: at })).toMatch(/^Not open \(checked /);
    expect(describePresence({ status: "not_responding", checkedAt: at })).toMatch(/^The app wasn't responding\./);
    expect(describePresence({ status: "error", message: "Boom.", checkedAt: at })).toMatch(/^Boom\. \(checked /);
  });
});
