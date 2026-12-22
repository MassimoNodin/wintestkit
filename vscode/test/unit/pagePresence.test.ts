import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Projects } from "../../src/projects";
import type { DiscoveryStore } from "../../src/discovery/store";
import type { ServerManager, Project } from "../../src/server/serverManager";
import type { DiscoveryResult } from "../../src/protocol/generated";
import { RpcError } from "../../src/server/jsonrpc";

const mocks = vi.hoisted(() => ({
  commands: new Map<string, () => Promise<void>>(),
  request: vi.fn(),
  running: true,
  info: vi.fn(),
  warning: vi.fn(),
  status: vi.fn(),
  progress: vi.fn(),
  progressShown: vi.fn(),
  progressOpen: false,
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
        return { dispose: () => (this.listeners = this.listeners.filter((item) => item !== listener)) };
      },
    };
    cancel() {
      if (this.token.isCancellationRequested) return;
      this.token.isCancellationRequested = true;
      [...this.listeners].forEach((listener) => listener());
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
        options: unknown,
        task: (progress: { report: typeof mocks.progress }, token: unknown) => Promise<void>,
      ) => {
        mocks.progressShown(options);
        const source = new CancellationTokenSource();
        mocks.cancelFromProgress = () => source.cancel();
        mocks.progressOpen = true;
        try {
          return await task({ report: mocks.progress }, source.token);
        } finally {
          mocks.progressOpen = false;
        }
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
let appState: { running: boolean; error?: string } | undefined;
let applicationChanged: (project: Project) => void;
type Batch = { pages: Array<{ file: string; page: string }> };
type Options = { cancellation?: { onCancellationRequested(listener: () => void): unknown } };
/** Answers page.presence like the server, and app.status from mocks.running. */
const answer = (statuses: (index: number) => string) =>
  mocks.request.mockImplementation(async (method: string, params: Batch) =>
    method === "app.status"
      ? { running: mocks.running }
      : {
          results: params.pages.map((page) => ({
            ...page,
            status: statuses(Number(page.page.slice(4))),
            durationMs: 1,
            anchor: "ok",
          })),
        },
  );
const presenceCalls = () => mocks.request.mock.calls.filter(([method]) => method === "page.presence");
beforeEach(() => {
  vi.clearAllMocks();
  mocks.commands.clear();
  mocks.running = true;
  discovered = pages(7);
  answer(() => "absent");
  store = new PagePresenceStore(
    { all: [project] } as unknown as Projects,
    { get: () => ({ pages: discovered }) } as unknown as DiscoveryStore,
    { get: async () => ({ client: { request: mocks.request } }) } as unknown as ServerManager,
    undefined,
    { applicationState: () => appState, onDidChangeApplication: (listener: typeof applicationChanged) => { applicationChanged = listener; return { dispose() {} }; } } as never,
  );
});
afterEach(() => store.dispose());

describe("Check open pages", () => {
  it("forgets the answers when the app closes, not when its state is unknown", async () => {
    await mocks.commands.get("wintestkit.checkOpenPages")!();
    const state = (next: typeof appState) => { appState = next; applicationChanged(project); };
    state({ running: false });
    expect(store.hasResults).toBe(true);
    state({ running: true });
    state({ running: false, error: "The server isn't answering" });
    expect(store.hasResults).toBe(true);
    state({ running: false });
    expect(store.hasResults).toBe(false);
  });
  it("asks for every page in small batches and keeps each answer by page", async () => {
    answer((index) => (index % 2 ? "present" : "absent"));
    const changes = vi.fn();
    store.onDidChange(changes);
    await mocks.commands.get("wintestkit.checkOpenPages")!();
    expect(presenceCalls().map(([method, params]) => [method, params.pages.length])).toEqual([
      ["page.presence", PRESENCE_BATCH],
      ["page.presence", 7 - PRESENCE_BATCH],
    ]);
    expect(store.get("/project/pages/p1.py", "Page1")?.status).toBe("present");
    expect(store.get("/project/pages/p2.py", "Page2")?.status).toBe("absent");
    expect(store.progress).toEqual({ running: false, done: 7, total: 7 });
    expect(mocks.progress).toHaveBeenLastCalledWith({ message: "7 of 7", increment: (100 * 2) / 7 });
    expect(mocks.status).toHaveBeenCalledWith("$(check) 3 of 7 pages open", 5000);
    expect(mocks.recover).not.toHaveBeenCalled();
    expect(changes.mock.calls.length).toBeGreaterThanOrEqual(3);
    store.clear();
    expect(store.get("/project/pages/p1.py", "Page1")).toBeUndefined();
  });
  it.each([
    ["the button is pressed again", () => store.toggle()],
    ["the progress is cancelled", () => mocks.cancelFromProgress!()],
  ])("stops at once, without waiting for the batch, when %s", async (_case, stop) => {
    // Like the real client: the request rejects as soon as its cancellation fires.
    mocks.request.mockImplementation(async (method: string, params: Batch, _timeout: number, options: Options) => {
      if (method === "app.status") return { running: true };
      if (params.pages[0]?.page !== "Page5")
        return { results: params.pages.map((page) => ({ ...page, status: "present", durationMs: 1 })) };
      return new Promise((_resolve, reject) =>
        options.cancellation?.onCancellationRequested(() => reject(new RpcError(-32800, "request cancelled"))),
      );
    });
    const running = store.toggle();
    await vi.waitFor(() => expect(presenceCalls()).toHaveLength(2));
    await stop();
    await running;
    expect(presenceCalls()[1]?.[3]).toHaveProperty("cancellation");
    expect(store.progress).toEqual({ running: false, done: PRESENCE_BATCH, total: 7 });
    expect(mocks.status).toHaveBeenCalledWith("$(check) 5 of 5 pages open (stopped early)", 5000);
    expect(mocks.failure).not.toHaveBeenCalled();
  });
  it("asks to start a stopped app before showing any progress, and checks once it runs", async () => {
    mocks.running = false;
    mocks.recover.mockImplementation(async () => {
      expect(mocks.progressShown).not.toHaveBeenCalled();
      mocks.running = true;
      return true;
    });
    await store.toggle();
    expect(mocks.recover).toHaveBeenCalledWith(project, expect.anything(), expect.anything());
    expect(store.progress.done).toBe(7);
    vi.clearAllMocks();
    mocks.running = false;
    mocks.recover.mockResolvedValue(false);
    await store.toggle();
    expect(mocks.recover).toHaveBeenCalledOnce();
    expect(mocks.progressShown).not.toHaveBeenCalled();
    expect(presenceCalls()).toHaveLength(0);
    expect(store.progress.running).toBe(false);
  });
  it("pressing Check again while it asks to start the app replaces the question", async () => {
    mocks.running = false;
    const tokens: Array<{ isCancellationRequested: boolean }> = [];
    mocks.recover.mockImplementation(async (_project, _servers, token) => {
      tokens.push(token);
      return tokens.length > 1;
    });
    mocks.recover.mockImplementationOnce(async (_project, _servers, token) => {
      tokens.push(token);
      await new Promise<void>((resolve) => token.onCancellationRequested(resolve));
      return false;
    });
    const first = store.toggle();
    await vi.waitFor(() => expect(tokens).toHaveLength(1));
    expect(store.progress.running).toBe(false);
    await store.toggle();
    await first;
    expect(tokens.map((token) => token.isCancellationRequested)).toEqual([true, false]);
    expect(mocks.progressShown).toHaveBeenCalledOnce();
  });
  it("closes the progress when the app stops during the check, then asks, and checks again once started", async () => {
    mocks.request.mockImplementationOnce(async () => ({ running: true }));
    mocks.request.mockImplementationOnce(async () => {
      throw new RpcError(-32002, "App is not running.");
    });
    mocks.recover.mockImplementation(async () => {
      expect(mocks.progressOpen).toBe(false);
      return true;
    });
    await store.toggle();
    expect(mocks.recover).toHaveBeenCalledOnce();
    expect(mocks.progressShown).toHaveBeenCalledTimes(2);
    expect(store.progress).toEqual({ running: false, done: 7, total: 7 });
  });
  it("shows failures once the progress has closed: an update for an old server, details for others", async () => {
    const closed = () => expect(mocks.progressOpen).toBe(false);
    mocks.warning.mockImplementation(closed);
    mocks.failure.mockImplementation(closed);
    mocks.request.mockImplementation(async (method: string) => {
      if (method === "app.status") return { running: true };
      throw new RpcError(-32601, "method not found");
    });
    await store.toggle();
    expect(mocks.warning).toHaveBeenCalledWith("Update WinTestKit to check which pages are open.");
    mocks.request.mockImplementation(async (method: string) => {
      if (method === "app.status") return { running: true };
      throw new Error("pipe closed");
    });
    await store.toggle();
    expect(mocks.failure).toHaveBeenCalledWith(expect.stringContaining("Couldn't check which pages are open"), expect.any(Error), undefined);
    expect(store.progress.running).toBe(false);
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
