import { readFileSync } from "node:fs";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type * as vscode from "vscode";
import type { Projects } from "../../src/projects";
import type { DiscoveryStore } from "../../src/discovery/store";
import type { ServerManager } from "../../src/server/serverManager";
import type { CheckResultsStore } from "../../src/editor/decorations";
import type { DiscoveryResult, Diagnostic } from "../../src/protocol/generated";

const mocks = vi.hoisted(() => ({
  commands: new Map<string, (target?: unknown) => Promise<void>>(),
  executeCommand: vi.fn(),
  request: vi.fn(),
  discovery: vi.fn(),
  set: vi.fn(),
  feedback: vi.fn(),
  pageRunning: vi.fn(),
  scoped: vi.fn(),
  clear: vi.fn(),
  info: vi.fn(),
  warning: vi.fn(),
  error: vi.fn(),
  status: vi.fn(),
  progress: vi.fn(),
  progressDone: vi.fn(),
  report: vi.fn(),
  notifications: new Map<string, (value: unknown) => void>(),
  show: vi.fn(),
  log: vi.fn(),
  logError: vi.fn(),
}));
vi.mock("vscode", () => ({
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
  workspace: { getConfiguration: () => ({ get: () => 1500 }) },
  window: {
    showInformationMessage: mocks.info,
    showWarningMessage: mocks.warning,
    showErrorMessage: mocks.error,
    setStatusBarMessage: mocks.status,
    withProgress: (_options: unknown, action: (progress: { report: (value: unknown) => void }) => Promise<unknown>) => {
      mocks.progress();
      return action({ report: mocks.report }).finally(mocks.progressDone);
    },
  },
  ProgressLocation: { Notification: 15 },
}));
vi.mock("../../src/settings/files", () => ({
  readConfiguration: vi.fn(async () => ({ launch: "per-test" })),
}));
import { HighlightCommands } from "../../src/editor/highlightCommands";
import { RpcError } from "../../src/server/jsonrpc";
import { readConfiguration } from "../../src/settings/files";
const discovery = JSON.parse(
  readFileSync("../python/tests/contract/fixtures/discovery.json", "utf8"),
) as DiscoveryResult;
const diagnostic = JSON.parse(
  readFileSync("../python/tests/contract/fixtures/diagnostic.json", "utf8"),
) as Diagnostic;
const page = discovery.pages[0];
const target = { file: page.file, qualname: page.elements[0].qualname };
let commands: HighlightCommands;
beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(readConfiguration).mockResolvedValue({ launch: "per-test" });
  mocks.request.mockReset();
  mocks.info.mockReset();
  mocks.feedback.mockReturnValue(true);
  mocks.discovery.mockReturnValue(discovery);
  const project = { root: { toString: () => discovery.root }, name: "demo" };
  commands = new HighlightCommands(
    { projectFor: () => project } as unknown as Projects,
    { get: mocks.discovery } as unknown as DiscoveryStore,
    {
      get: async () => ({
        client: {
          request: mocks.request,
          onNotification: (method: string, handler: (value: unknown) => void) => {
            mocks.notifications.set(method, handler);
            return { dispose: () => mocks.notifications.delete(method) };
          },
        },
      }),
    } as unknown as ServerManager,
    {
      set: mocks.set,
      setFeedback: mocks.feedback,
      setPageRunning: mocks.pageRunning,
      setScopedResults: mocks.scoped,
      clearFeedback: mocks.clear,
    } as unknown as CheckResultsStore,
    {
      info: mocks.log,
      error: mocks.logError,
      show: mocks.show,
    } as unknown as vscode.LogOutputChannel,
    { get: () => 2400 } as never,
  );
});
afterEach(() => {
  commands.dispose();
  vi.useRealTimers();
});
describe("editor highlight commands", () => {
  it("highlights quickly without a progress notification", async () => {
    mocks.request.mockResolvedValue({
      status: "found",
      element: { controlType: "Button", name: "Sign in" },
      durationMs: 1,
    });
    await mocks.commands.get("wintestkit.highlightElement")?.(target);
    expect(mocks.request).toHaveBeenCalledWith("element.highlight", {
      ...target,
      durationMs: 2400,
    });
    expect(mocks.progress).not.toHaveBeenCalled();
    expect(mocks.feedback.mock.calls.map((call) => call[2].status)).toEqual([
      "running",
      "found",
    ]);
    expect(mocks.feedback.mock.calls[1][1]).toBe("highlight");
    expect(mocks.set).toHaveBeenCalledWith(
      expect.objectContaining({ element: page.elements[0] }),
    );
    expect(mocks.status).toHaveBeenCalledWith(
      '$(eye) Found Button "Sign in"',
      5000,
    );
  });
  it("offers launch and retries once when the app is absent", async () => {
    mocks.request
      .mockRejectedValueOnce(new RpcError(-32002, "Not running"))
      .mockResolvedValueOnce(null)
      .mockResolvedValueOnce({
        status: "found",
        element: { controlType: "Button", name: "Sign in" },
        durationMs: 1,
      });
    mocks.info.mockResolvedValue("Start the application");
    await mocks.commands.get("wintestkit.highlightElement")?.(target);
    expect(mocks.request.mock.calls.map((call) => call[0])).toEqual([
      "element.highlight",
      "element.highlight",
    ]);
    expect(mocks.executeCommand).toHaveBeenCalledWith(
      "wintestkit.launchAppStrict",
      { resourceUri: expect.anything() },
    );
  });
  it.each(["highlightElement", "checkElement"])('names a stopped app in %s feedback', async (command) => {
    vi.mocked(readConfiguration).mockResolvedValue({ "app.path": "C:/apps/Demo.exe" });
    mocks.request.mockRejectedValueOnce(new RpcError(-32002, "Not running"));
    mocks.info.mockResolvedValue(undefined);
    await mocks.commands.get(`wintestkit.${command}`)?.(target);
    const action = command === "highlightElement" ? "highlight" : "check";
    expect(mocks.feedback).toHaveBeenCalledWith(expect.anything(), action, expect.objectContaining({
      message: `Couldn't ${action} ${target.qualname}. Demo isn't running. Start it, then try again.`,
    }), expect.anything());
  });

  it("does not retry when the staged launch command fails", async () => {
    mocks.request.mockRejectedValueOnce(new RpcError(-32002, "Not running"));
    mocks.info.mockResolvedValue("Start the application");
    mocks.executeCommand.mockRejectedValueOnce(new Error("Launch failed"));
    await mocks.commands.get("wintestkit.highlightElement")?.(target);
    expect(mocks.request).toHaveBeenCalledOnce();
    expect(mocks.error).toHaveBeenCalledWith(`Couldn't highlight ${target.qualname}. Try again.`, "Details", "Save diagnostics");
    expect(mocks.logError).toHaveBeenCalledWith("Error: Launch failed");
  });
  it.each([0, 600])(
    "cleans up highlight before an undismissed launch prompt after %s ms",
    async (delay) => {
      vi.useFakeTimers();
      let rejectRequest!: (error: Error) => void;
      let dismissPrompt!: (value: undefined) => void;
      mocks.request.mockImplementationOnce(
        () =>
          new Promise((_resolve, reject) => {
            rejectRequest = reject;
          }),
      );
      mocks.info.mockImplementationOnce(
        () =>
          new Promise((resolve) => {
            dismissPrompt = resolve;
          }),
      );
      const operation = mocks.commands.get("wintestkit.highlightElement")?.(
        target,
      );
      await vi.advanceTimersByTimeAsync(delay);
      rejectRequest(new RpcError(-32002, "Not running"));
      await vi.advanceTimersByTimeAsync(0);
      expect(mocks.info).toHaveBeenCalledWith(
        "the application isn't running.",
        "Start the application",
      );
      expect(mocks.feedback.mock.calls.map((call) => call[2].status)).toEqual([
        "running",
        "error",
      ]);
      expect(mocks.progressDone).toHaveBeenCalledTimes(delay ? 1 : 0);
      await vi.advanceTimersByTimeAsync(1000);
      expect(mocks.progress).toHaveBeenCalledTimes(delay ? 1 : 0);
      dismissPrompt(undefined);
      await operation;
      expect(mocks.error).not.toHaveBeenCalled();
    },
  );
  it("does not repeat the launch prompt if the retry fails", async () => {
    mocks.request
      .mockRejectedValueOnce(new RpcError(-32002, "Not running"))
      .mockRejectedValueOnce(new RpcError(-32002, "Not running"));
    mocks.info.mockResolvedValue("Start the application");
    await mocks.commands.get("wintestkit.highlightElement")?.(target);
    expect(mocks.info).toHaveBeenCalledOnce();
    expect(mocks.error).toHaveBeenCalledWith(
      `Couldn't highlight ${target.qualname}. Try again.`,
      "Details",
      "Save diagnostics",
    );
    expect(mocks.feedback.mock.calls.map((call) => call[2].status)).toEqual([
      "running",
      "error",
      "running",
      "error",
    ]);
  });
  it("shows formatted details for unresolved locators", async () => {
    mocks.request.mockResolvedValue({
      status: "not_found",
      diagnostic,
      durationMs: 1,
    });
    mocks.warning.mockResolvedValue("Details");
    vi.mocked(readConfiguration).mockResolvedValueOnce({ "app.path": "C:/apps/Demo.exe" });
    await mocks.commands.get("wintestkit.highlightElement")?.(target);
    expect(mocks.warning).toHaveBeenCalledWith(
      `Couldn't find ${target.qualname} in Demo. Open the Spy to see what's there.`,
      "Open Spy",
      "Details",
    );
    expect(mocks.log).toHaveBeenCalledWith(
      expect.stringContaining("  Locator: "),
    );
    expect(mocks.show).toHaveBeenCalledOnce();
  });
  describe("an element that is now in another window", () => {
    const page = { name: "ControlsPage", file: "pages/controls.py", line: 3 };
    const move = { kind: "element", attribute: "save", owner: "Main", file: target.file, line: 7, endLine: 7 };
    const moved = (more: object = { page }) => ({
      status: "not_found", durationMs: 1,
      diagnostic: { ...diagnostic, kind: "not_found", relocations: [{ kind: "element", target: "Button", window: "Controls", path: "tree/path", ...more }], move },
    });
    it.each(["highlightElement", "checkElement"])("is offered to be moved after %s", async (command) => {
      mocks.request.mockResolvedValue(moved());
      mocks.warning.mockResolvedValue("Move It There");
      await mocks.commands.get("wintestkit." + command)?.(target);
      expect(mocks.warning).toHaveBeenCalledExactlyOnceWith(`${target.qualname} is now in ControlsPage.`, "Move It There", "Show in Spy", "Details");
      expect(mocks.executeCommand).toHaveBeenCalledWith("wintestkit.moveRelocation", { move, page });
    });
    it("can be shown where it is", async () => {
      mocks.request.mockResolvedValue(moved({}));
      mocks.warning.mockResolvedValue("Show in Spy");
      await mocks.commands.get("wintestkit.highlightElement")?.(target);
      // No page describes that window, so there is nowhere to move the line to.
      expect(mocks.warning).toHaveBeenCalledExactlyOnceWith(`${target.qualname} is now in another window: Controls.`, "Show in Spy", "Details");
      expect(mocks.executeCommand).toHaveBeenCalledWith("wintestkit.spy.revealRelocation", "tree/path");
    });
  });
  it("checks a single declaration without flashing", async () => {
    mocks.request.mockResolvedValue({ status: "found", durationMs: 1 });
    await mocks.commands.get("wintestkit.checkElement")?.(target);
    expect(mocks.request).toHaveBeenCalledExactlyOnceWith("element.check", target);
    expect(mocks.set).toHaveBeenCalledOnce();
    expect(mocks.feedback.mock.calls.map((call) => call[2].status)).toEqual([
      "running",
      "found",
    ]);
    expect(mocks.feedback.mock.calls[1][1]).toBe("check");
    expect(mocks.status).toHaveBeenCalledWith("$(check) Check: Found " + target.qualname, 5000);
    expect(mocks.progress).toHaveBeenCalledOnce();
    expect(mocks.progressDone).toHaveBeenCalledOnce();
  });
  it("checks an explicit CodeLens target even while discovery is unavailable", async () => {
    mocks.discovery.mockReturnValue(undefined);
    mocks.request.mockResolvedValue({ status: "found", durationMs: 1 });
    await mocks.commands.get("wintestkit.checkElement")?.(target);
    expect(mocks.request).toHaveBeenCalledExactlyOnceWith("element.check", target);
    expect(mocks.status).toHaveBeenCalledWith("$(check) Check: Found " + target.qualname, 5000);
    expect(mocks.set).not.toHaveBeenCalled();
  });
  it("keeps check progress visible until the server responds", async () => {
    let finish!: (value: unknown) => void;
    mocks.request.mockImplementationOnce(() => new Promise((resolve) => { finish = resolve; }));
    const operation = mocks.commands.get("wintestkit.checkElement")?.(target);
    await vi.waitFor(() => expect(mocks.request).toHaveBeenCalledOnce());
    expect(mocks.progress).toHaveBeenCalledOnce();
    expect(mocks.progressDone).not.toHaveBeenCalled();
    finish({ status: "found", durationMs: 1 });
    await operation;
    expect(mocks.progressDone).toHaveBeenCalledOnce();
  });
  it("shows unsuccessful check results even when inline feedback was invalidated", async () => {
    mocks.feedback.mockReturnValueOnce(true).mockReturnValueOnce(false);
    mocks.request.mockResolvedValue({ status: "not_found", durationMs: 1, message: "Element is not on this screen" });
    await mocks.commands.get("wintestkit.checkElement")?.(target);
    expect(mocks.warning).toHaveBeenCalledWith(`Couldn't find ${target.qualname}. Open the Spy to see what's there.`, "Open Spy", "Details");
    expect(mocks.set).not.toHaveBeenCalled();
  });
  it.each(["highlightElement", "checkElement"])(
    "reports request failures inline for %s",
    async (command) => {
      mocks.request.mockRejectedValue(new Error("Connection lost"));
      await mocks.commands.get("wintestkit." + command)?.(target);
      expect(mocks.feedback.mock.calls.map((call) => call[2].status)).toEqual([
        "running",
        "error",
      ]);
      const inlineMessage = `Couldn't ${command === "highlightElement" ? "highlight" : "check"} ${target.qualname}. Check that the app is running, then try again.`;
      expect(mocks.feedback.mock.calls[1][2].message).toBe(inlineMessage);
      expect(mocks.set).toHaveBeenCalledWith(
        expect.objectContaining({
          result: expect.objectContaining({
            status: "error",
            message: inlineMessage,
          }),
        }),
      );
      expect(mocks.error).toHaveBeenCalledWith(
        `Couldn't ${command === "highlightElement" ? "highlight" : "check"} ${target.qualname}. Try again.`,
        "Details",
        "Save diagnostics",
      );
      expect(mocks.logError).toHaveBeenCalledWith("Error: Connection lost");
    },
  );
  it("keeps progress inline while highlighting is pending", async () => {
    vi.useFakeTimers();
    let finish!: (value: unknown) => void;
    mocks.request.mockImplementation(
      () =>
        new Promise((resolve) => {
          finish = resolve;
        }),
    );
    const operation = mocks.commands.get("wintestkit.highlightElement")?.(
      target,
    );
    await vi.advanceTimersByTimeAsync(501);
    expect(mocks.feedback).toHaveBeenCalledOnce();
    expect(mocks.feedback.mock.calls[0][2].status).toBe("running");
    expect(mocks.progress).toHaveBeenCalledOnce();
    finish({
      status: "found",
      element: { controlType: "Button" },
      durationMs: 1,
    });
    await operation;
    expect(mocks.feedback.mock.calls[1][2].status).toBe("found");
  });
  it.each(["not_found", "ambiguous", "error"])(
    "reports %s from highlight and check",
    async (status) => {
      const result = {
        qualname: target.qualname,
        status,
        diagnostic,
        durationMs: 1,
      };
      mocks.request
        .mockResolvedValueOnce(result)
        .mockResolvedValueOnce(result);
      await mocks.commands.get("wintestkit.highlightElement")?.(target);
      await mocks.commands.get("wintestkit.checkElement")?.(target);
      expect(mocks.feedback.mock.calls.map((call) => call[2].status)).toEqual([
        "running",
        status,
        "running",
        status,
      ]);
    },
  );
  it("updates each element during a whole-page check", async () => {
    const elements = page.elements;
    mocks.request.mockResolvedValue({
      results: elements.map((element) => ({
        qualname: element.qualname,
        status: "found",
        durationMs: 1,
      })),
    });
    await mocks.commands.get("wintestkit.checkPage")?.({
      file: page.file,
      page: page.qualname,
    });
    expect(mocks.feedback).toHaveBeenCalledTimes(elements.length * 2);
    expect(mocks.set).toHaveBeenCalledTimes(elements.length);
  });
  it("shows which element a whole-page check is on, and fills the bar as it goes", async () => {
    mocks.report.mockClear();
    mocks.request.mockImplementation(async () => {
      const update = mocks.notifications.get("page.checkProgress");
      update?.({ file: page.file, page: "Other", done: 0, total: 2, element: "Other.x" });
      update?.({ file: page.file, page: page.qualname, done: 0, total: 2, element: page.qualname + ".first" });
      update?.({ file: page.file, page: page.qualname, done: 1, total: 2, element: page.qualname + ".second" });
      return { results: [] };
    });
    await mocks.commands.get("wintestkit.checkPage")?.({ file: page.file, page: page.qualname });
    expect(mocks.report.mock.calls).toEqual([
      [{ message: "1 of 2 \u00b7 first", increment: 0 }],
      [{ message: "2 of 2 \u00b7 second", increment: 50 }],
    ]);
    // It stops listening when the check ends.
    expect(mocks.notifications.has("page.checkProgress")).toBe(false);
    mocks.request.mockReset();
  });
  describe("a page that mounts components", () => {
    const base = page.elements[0];
    const element = (id: string, qualname: string, name: string) => ({ ...base, id, qualname, name });
    const mount = (name: string, pageId: string) => ({
      name, pageId, range: base.range, nameRange: base.nameRange,
    });
    const make = (id: string, qualname: string, elements: ReturnType<typeof element>[], children: ReturnType<typeof mount>[] = []) =>
      ({ ...page, id, qualname, name: qualname, elements, children });
    const host = make("h.py::Host", "Host", [element("h.py::Host.window", "Host.window", "window")],
      [mount("box", "c.py::Box"), mount("loop", "h.py::Host")]);
    const box = make("c.py::Box", "Box", [element("c.py::Box.field", "Box.field", "field")],
      [mount("inner", "i.py::Inner")]);
    const inner = make("i.py::Inner", "Inner", [element("i.py::Inner.leaf", "Inner.leaf", "leaf")]);
    const nested: DiscoveryResult = { ...discovery, pages: [host, box, inner] };
    it("covers the elements of every mounted component under the name the server reports", async () => {
      const { pageCheckTargets } = await import("../../src/editor/highlightCommands");
      const targets = pageCheckTargets({ root: { toString: () => discovery.root } } as never, nested, host);
      expect(targets.map((item) => [item.resultName, item.located.element.id])).toEqual([
        ["Host.window", "h.py::Host.window"],
        ["Host.box.field", "c.py::Box.field"],
        ["Host.box.inner.leaf", "i.py::Inner.leaf"],
      ]);
      expect(targets[2].located.page.id).toBe("i.py::Inner");
    });
    it("names rows exactly as the Page Tree does, and separately for each page that mounts the component", async () => {
      const { pageCheckTargets } = await import("../../src/editor/highlightCommands");
      const { buildTree } = await import("../../src/views/elementsTreeModel");
      const other = make("o.py::Other", "Other", [], [mount("box", "c.py::Box")]);
      const both: DiscoveryResult = { ...discovery, pages: [host, other, box, inner] };
      const rows = new Set<string>();
      const collect = (nodes: { id: string; children: unknown[] }[]) =>
        nodes.forEach((node) => {
          rows.add(node.id);
          collect(node.children as { id: string; children: unknown[] }[]);
        });
      collect(buildTree([both]));
      const project = { root: { toString: () => discovery.root } } as never;
      const hostRows = pageCheckTargets(project, both, host).map((item) => item.nodeId);
      const otherRows = pageCheckTargets(project, both, other).map((item) => item.nodeId);
      for (const id of [...hostRows, ...otherRows]) expect(rows.has(id), id).toBe(true);
      // The same component element has a different row under each page.
      expect(hostRows.filter((id) => otherRows.includes(id))).toEqual([]);
    });
    it("marks component elements with the results of a whole-page check", async () => {
      mocks.discovery.mockReturnValue(nested);
      mocks.request.mockResolvedValue({
        results: [
          { qualname: "Host.window", status: "found", durationMs: 1 },
          { qualname: "Host.box.field", status: "not_found", durationMs: 1 },
          { qualname: "Host.box.inner.leaf", status: "found", durationMs: 1 },
        ],
      });
      await mocks.commands.get("wintestkit.checkPage")?.({ file: page.file, page: "Host" });
      // The page's own element is filed under the element, as before.
      expect(
        mocks.set.mock.calls.map(([entry]) => [entry.element.id, entry.result.status]),
      ).toEqual([["h.py::Host.window", "found"]]);
      // A component's results belong to this page's rows only, never to the element itself.
      const scoped = mocks.scoped.mock.calls.at(-1)?.[0] as Map<string, { status: string; qualname: string }>;
      const row = (id: string) => discovery.root + "|" + id;
      const box = row("h.py::Host") + "|" + JSON.stringify(["box", "c.py::Box"]);
      const inner = box + "|" + JSON.stringify(["inner", "i.py::Inner"]);
      expect([...scoped].map(([id, result]) => [id, result.status, result.qualname])).toEqual([
        [box + "|" + row("c.py::Box.field"), "not_found", "Box.field"],
        [inner + "|" + row("i.py::Inner.leaf"), "found", "Inner.leaf"],
      ]);
      // Find in Spy looks for the component this page mounts, so it needs the name from the page.
      const entries = mocks.scoped.mock.calls.at(-1)?.[1] as Map<string, { checkedAs?: unknown }>;
      expect([...entries.values()].map((entry) => entry.checkedAs)).toEqual([
        { file: page.file, qualname: "Host.box.field" },
        { file: page.file, qualname: "Host.box.inner.leaf" },
      ]);
      // Only the page's own elements show as checking in the editor.
      expect(mocks.feedback.mock.calls.map(([entry]) => entry.element.id)).toEqual([
        "h.py::Host.window",
        "h.py::Host.window",
      ]);
    });
  });
  it("shows the page as checking until the whole-page check ends, even when it fails", async () => {
    const run = () =>
      mocks.commands.get("wintestkit.checkPage")?.({ file: page.file, page: page.qualname });
    mocks.request.mockResolvedValue({ results: [] });
    await run();
    expect(mocks.progress).toHaveBeenCalledOnce();
    expect(mocks.pageRunning.mock.calls.map((call) => call[2])).toEqual([true, false, false]);
    mocks.pageRunning.mockClear();
    mocks.request.mockRejectedValue(new Error("boom"));
    await run();
    expect(mocks.pageRunning.mock.calls.map((call) => call[2])).toEqual([true, false]);
  });
  it("keeps every element's previous result when the page check request itself fails", async () => {
    mocks.request.mockRejectedValue(new Error("request timed out: page.check"));
    await mocks.commands.get("wintestkit.checkPage")?.({ file: page.file, page: page.qualname });
    // Nothing was checked: no per-element error results or diagnostics, only the checking indicator is cleared.
    expect(mocks.set).not.toHaveBeenCalled();
    expect(mocks.scoped).not.toHaveBeenCalled();
    expect(mocks.feedback.mock.calls.map((call) => call[2].status)).toEqual(Array(page.elements.length).fill("running"));
    expect(mocks.clear).toHaveBeenCalledTimes(page.elements.length);
    expect(mocks.clear.mock.calls.every((call) => call[1] === "check" && call[2].status === "running")).toBe(true);
    // One notification carries the reason.
    expect(mocks.error).toHaveBeenCalledOnce();
    expect(mocks.error.mock.calls[0][0]).toBe(`Couldn't check ${page.qualname}. Try again.`);
    expect(mocks.logError).toHaveBeenCalledWith("Error: request timed out: page.check");
  });
  it("gives a whole-page check a timeout that grows with the number of elements", async () => {
    mocks.request.mockResolvedValue({ results: [] });
    await mocks.commands.get("wintestkit.checkPage")?.({ file: page.file, page: page.qualname });
    const call = mocks.request.mock.calls.find(([method]) => method === "page.check")!;
    const { pageCheckTimeoutMs } = await import("../../src/editor/checkTimeout");
    expect(call[2]).toBe(pageCheckTimeoutMs(page.elements.length));
    expect(call[2]).toBeGreaterThan(30_000);
    expect(pageCheckTimeoutMs(0)).toBe(30_000);
    expect(pageCheckTimeoutMs(10)).toBeGreaterThan(pageCheckTimeoutMs(5));
    expect(pageCheckTimeoutMs(100_000)).toBe(10 * 60 * 1000);
  });
  it("reports missing server results instead of leaving checking stuck", async () => {
    mocks.request.mockResolvedValue({ results: [] });
    await mocks.commands.get("wintestkit.checkElement")?.(target);
    expect(mocks.feedback.mock.calls[1][2]).toMatchObject({
      status: "error",
      message: `Couldn't check ${target.qualname}. Check that the app is running, then try again.`,
    });
  });
  it("asks for a package update instead of falling back to page-wide capture on old servers", async () => {
    mocks.request.mockRejectedValue(new RpcError(-32601, "Method not found"));
    await mocks.commands.get("wintestkit.checkElement")?.(target);
    expect(mocks.request).toHaveBeenCalledExactlyOnceWith("element.check", target);
    expect(mocks.feedback.mock.calls[1][2]).toMatchObject({
      status: "error", message: `Couldn't check ${target.qualname}. Update WinTestKit and try again.`,
    });
  });
  it.each(["highlightElement", "checkElement"])(
    "does not restore stale decorations for %s",
    async (command) => {
      const result = {
        qualname: target.qualname,
        status: "found",
        durationMs: 1,
      };
      mocks.request.mockResolvedValue(result);
      mocks.feedback.mockReturnValueOnce(true).mockReturnValueOnce(false);
      await mocks.commands.get("wintestkit." + command)?.(target);
      expect(mocks.set).not.toHaveBeenCalled();
    },
  );
});
