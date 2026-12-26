import { JSDOM } from "jsdom";
import { afterEach, describe, expect, it, onTestFinished, vi } from "vitest";
import { setFailureOutput } from "../../src/plainFailure";
import type * as vscode from "vscode";
import type { Projects } from "../../src/projects";
import type { Project } from "../../src/server/serverManager";
import type { DiscoveryStore } from "../../src/discovery/store";
import type { UnusedDefinitions } from "../../src/views/unusedDefinitions";
import { CheckResultsStore } from "../../src/editor/decorations";
import type { PresenceToolsState, UnusedToolsState } from "../../src/views/navigationDocument";
import { buildTree, type ElementNode } from "../../src/views/elementsTreeModel";
import type { DiscoveryResult } from "../../src/protocol/generated";
import { flowKey, type FlowRuns } from "../../src/editor/flowRuns";
import type { FlowStatus } from "../../src/editor/lensModel";
import { actionsFor, toNavNodes } from "../../src/views/navigationModel";
import type { ElementPreviews } from "../../src/editor/elementPreviews";

const mocks = vi.hoisted(() => ({
  logError: vi.fn(), showOutput: vi.fn(),
  providers: new Map<string, vscode.WebviewViewProvider>(),
  commands: new Map<string, (node: ElementNode) => Promise<void>>(),
  execute: vi.fn(),
  error: vi.fn(),
  show: vi.fn(async () => ({ revealRange: vi.fn() })),
  posted: [] as unknown[],
  listener: undefined as ((value: unknown) => void) | undefined,
  html: "",
  activeEditor: undefined as { document: { uri: { fsPath: string } } } | undefined,
  activeEditorListener: undefined as ((editor: unknown) => void) | undefined,
}));
vi.mock("vscode", () => ({
  EventEmitter: class {
    private readonly listeners = new Set<(value: unknown) => void>();
    event = (listener: (value: unknown) => void) => {
      this.listeners.add(listener);
      return { dispose: () => this.listeners.delete(listener) };
    };
    fire = (value?: unknown) => this.listeners.forEach((listener) => listener(value));
    dispose = () => this.listeners.clear();
  },
  TreeItem: class {
    constructor(
      public label: string,
      public collapsibleState: number,
    ) {}
  },
  TreeItemCollapsibleState: { Collapsed: 1, None: 0 },
  ThemeIcon: class {
    constructor(
      public id: string,
      public color?: { id: string },
    ) {}
  },
  ThemeColor: class {
    constructor(public id: string) {}
  },
  Range: class {
    constructor(
      public startLine: number,
      public startCharacter: number,
      public endLine: number,
      public endCharacter: number,
    ) {}
  },
  Uri: {
    file: (file: string) => ({ fsPath: file }),
    joinPath: (base: { fsPath: string }, ...parts: string[]) => ({
      fsPath: [base.fsPath, ...parts].join("/"),
    }),
  },
  TextEditorRevealType: { InCenterIfOutsideViewport: 1 },
  window: {
    get activeTextEditor() { return mocks.activeEditor; },
    onDidChangeActiveTextEditor: (listener: (editor: unknown) => void) => {
      mocks.activeEditorListener = listener;
      return { dispose: vi.fn() };
    },
    registerWebviewViewProvider: (
      id: string,
      provider: vscode.WebviewViewProvider,
    ) => {
      mocks.providers.set(id, provider);
      return { dispose: vi.fn() };
    },
    showTextDocument: mocks.show,
    showErrorMessage: mocks.error,
  },
  commands: {
    registerCommand: (
      id: string,
      handler: (node: ElementNode) => Promise<void>,
    ) => {
      mocks.commands.set(id, handler);
      return { dispose: vi.fn() };
    },
    executeCommand: mocks.execute,
  },
}));
import { ElementsTree } from "../../src/views/elementsTree";
import { renderBody } from "../../src/views/navigationDocument";
import { sidebarDocument } from "../../src/views/sidebarDocument";

const range = {
  start: { line: 2, character: 4 },
  end: { line: 2, character: 12 },
};
const project = { root: { fsPath: "/project" }, name: "project" } as Project;
const result: DiscoveryResult = {
  version: 1,
  root: "/project",
  errors: [],
  pages: [
    {
      id: "pages/main.py::Main",
      name: "Main",
      qualname: "Main",
      file: "/project/pages/main.py",
      bases: ["Page"],
      range,
      nameRange: range,
      elements: [],
    },
  ],
  flows: [
    {
      id: "flows/navigation.py::open_page",
      name: "open_page",
      file: "/project/flows/navigation.py",
      range,
      nameRange: range,
      runnable: true,
    },
    {
      id: "flows/navigation.py::open_dialog",
      name: "open_dialog",
      file: "/project/flows/navigation.py",
      range,
      nameRange: range,
      runnable: false,
    },
  ],
  tests: [
    {
      id: "tests/test_main.py::test_open",
      name: "test_open",
      file: "/project/tests/test_main.py",
      kind: "function",
      parent: null,
      range,
      nameRange: range,
    },
  ],
};
/** The sidebar page around the Pages & Flows part, as the extension builds it. */
function navigationDocument(options: {
  cspSource: string;
  nonce: string;
  iconsHref: string;
  section: "pages" | "flows";
  treeHtml: string;
}): string {
  return sidebarDocument({
    ...options,
    stylesHref: "https://styles/setup.css",
    scriptHref: "https://scripts/setup.js",
    treeStylesHref: "https://styles/tree.css",
    treeScriptHref: "https://scripts/tree.js",
  });
}
const trees: ElementsTree[] = [];
function createTree(
  host?: {
    globalState: vscode.Memento;
    workspaceState: vscode.Memento;
    extensionUri: vscode.Uri;
  },
  options: { result?: DiscoveryResult; unused?: unknown; previews?: Pick<ElementPreviews, "treeCapture">; presence?: unknown; status?: unknown } = {},
) {
  const subscribe = () => ({ dispose: vi.fn() });
  const projects = {
    all: [project],
    onDidChange: subscribe,
    projectFor: (uri: { fsPath: string }) =>
      uri.fsPath.startsWith("/other") ? { ...project, root: { fsPath: "/other" }, name: "other-project" } : project,
  };
  const discovery = {
    get: () => options.result ?? result,
    onDidChange: subscribe,
  } as unknown as DiscoveryStore;
  const checks = new CheckResultsStore(discovery);
  onTestFinished(() => checks.dispose());
  vi.spyOn(checks, "clear");
  const flows = {
    states: new Map<string, FlowStatus>(),
    onDidChange: subscribe,
  } as unknown as FlowRuns;
  const tree = new ElementsTree(
    projects as unknown as Projects,
    discovery,
    checks,
    flows,
    host,
    undefined,
    options.unused as UnusedDefinitions | undefined,
    undefined,
    options.previews,
    options.presence as ConstructorParameters<typeof ElementsTree>[9],
    options.status as ConstructorParameters<typeof ElementsTree>[10],
  );
  trees.push(tree);
  return { tree, projects, checks, flows };
}
afterEach(() => {
  trees.splice(0).forEach((tree) => tree.dispose());
  mocks.commands.clear();
  mocks.providers.clear();
  mocks.posted.length = 0;
  mocks.listener = undefined;
  mocks.activeEditor = undefined;
  mocks.activeEditorListener = undefined;
  vi.clearAllMocks();
});
function memoryState(initial?: Record<string, unknown>) {
  const values = new Map<string, unknown>(Object.entries(initial ?? {}));
  return {
    keys: () => [...values.keys()],
    get: <T>(key: string, fallback?: T) =>
      (values.has(key) ? values.get(key) : fallback) as T | undefined,
    update: (key: string, value: unknown) => {
      values.set(key, value);
      return Promise.resolve();
    },
  };
}
function hostFor(global: ReturnType<typeof memoryState> = memoryState()) {
  return {
    globalState: global as unknown as vscode.Memento,
    workspaceState: memoryState() as unknown as vscode.Memento,
    extensionUri: { fsPath: "C:/ext" } as vscode.Uri,
  };
}
function contextArguments(html: string): Array<Record<string, unknown>> {
  return [...html.matchAll(/data-vscode-context="([^"]*)"/g)].map((match) =>
    JSON.parse(
      match[1]
        .replaceAll("&quot;", '"')
        .replaceAll("&#39;", "'")
        .replaceAll("&lt;", "<")
        .replaceAll("&gt;", ">")
        .replaceAll("&amp;", "&"),
    ),
  );
}
function resolve(tree: ElementsTree) {
  const webview = {
    cspSource: "vscode-resource:",
    options: {},
    html: "",
    asWebviewUri: (uri: { fsPath: string }) => ({
      toString: () => "https://icons/" + uri.fsPath,
    }),
    postMessage: (message: unknown) => {
      mocks.posted.push(message);
      return Promise.resolve(true);
    },
    onDidReceiveMessage: (listener: (value: unknown) => void) => {
      mocks.listener = listener;
      return { dispose: vi.fn() };
    },
  };
  const view = {
    description: "",
    webview,
    onDidDispose: () => ({ dispose: vi.fn() }),
    onDidChangeVisibility: () => ({ dispose: vi.fn() }),
    visible: true,
    show: () => undefined,
  };
  tree.attach(view as unknown as vscode.WebviewView);
  mocks.listener = (value) => tree.handleMessage(value);
  mocks.html = navigationDocument({
    cspSource: webview.cspSource,
    nonce: "n",
    iconsHref: webview.asWebviewUri({ fsPath: "C:/ext/media/codicons/codicon.css" }).toString(),
    ...tree.initial(),
  });
  return view;
}
function bootClient() {
  const html = navigationDocument({
    cspSource: "vscode-resource:", nonce: "n", iconsHref: "https://icons/codicon.css",
    section: "pages", treeHtml: "",
  });
  const { window } = new JSDOM(html, { runScripts: "outside-only" });
  onTestFinished(() => window.close());
  const { document } = window;
  const posts: unknown[] = [];
  Object.assign(window, { acquireVsCodeApi: () => ({ postMessage: (message: unknown) => posts.push(message) }) });
  document.getElementById("pages")!.hidden = false;
  window.eval(document.querySelector("script[nonce]")!.textContent!);
  const button = (selector: string) => document.querySelector<HTMLButtonElement>(selector)!;
  return {
    posts,
    tabs: { pages: button('[data-section="pages"]'), flows: button('[data-section="flows"]') },
    tree: document.getElementById("tree")!,
    search: document.querySelector<HTMLInputElement>("#tree-search-input")!,
    searchClear: button("#tree-search-clear"),
    window,
    outside: document.body.appendChild(document.createElement("button")),
    scan: button("#unused-scan"),
    unused: button("#unused-toggle"),
    check: button("#presence-check"),
    open: button("#presence-filter"),
    clear: button("#results-clear"),
    active: () => document.activeElement,
    paint(section: string, unused?: UnusedToolsState, presence?: PresenceToolsState, canClear = false) {
      window.dispatchEvent(new window.MessageEvent("message", {
        data: { type: "render", section, html: "", unused, presence, canClear },
      }));
    },
    key(key: string) {
      document.activeElement!.dispatchEvent(new window.KeyboardEvent("keydown", { key, bubbles: true }));
    },
  };
}
describe("navigation view", () => {
  it("filters on the host and keeps a separate query per tab", () => {
    const { tree } = createTree(hostFor());
    resolve(tree);
    tree.handleMessage({ type: "search", query: " main " });
    expect(mocks.posted.at(-1)).toMatchObject({ search: "main" });
    expect((mocks.posted.at(-1) as { html: string }).html).toContain('<span class="match">Main</span>');
    tree.handleMessage({ type: "select", section: "flows" });
    expect(mocks.posted.at(-1)).toMatchObject({ section: "flows", search: "" });
    tree.handleMessage({ type: "search", query: "nothing" });
    expect((mocks.posted.at(-1) as { html: string }).html).toContain("No flows match “nothing”.");
    tree.handleMessage({ type: "select", section: "pages" });
    expect(mocks.posted.at(-1)).toMatchObject({ search: "main" });
    expect(tree.initial().search).toBe("main");
  });
  it("keeps the welcome message ahead of search results", () => {
    const { tree, projects } = createTree(hostFor());
    projects.all.length = 0;
    resolve(tree);
    tree.handleMessage({ type: "search", query: "missing" });
    expect((mocks.posted.at(-1) as { html: string }).html).toContain("Set up WinTestKit");
  });
  it("focuses a selected result and refreshes an unfocused search box", () => {
    const client = bootClient();
    client.search.focus();
    client.window.dispatchEvent(new client.window.MessageEvent("message", { data: { type: "render", section: "pages", html: '<div role="treeitem" tabindex="0"></div>', search: "" } }));
    client.key("ArrowDown");
    expect(client.active()).toBe(client.tree.querySelector('[role="treeitem"]'));
    client.window.dispatchEvent(new client.window.MessageEvent("message", { data: { type: "render", section: "pages", html: "", search: "updated" } }));
    expect(client.search.value).toBe("updated");
  });
  it("posts, clears and restores search text in the client", () => {
    const client = bootClient();
    client.search.focus();
    client.search.value = "abc";
    client.search.dispatchEvent(new client.window.Event("input", { bubbles: true }));
    expect(client.posts.at(-1)).toEqual({ type: "search", query: "abc" });
    client.window.dispatchEvent(new client.window.MessageEvent("message", { data: { type: "render", section: "pages", html: "", search: "ab" } }));
    expect(client.search.value).toBe("abc");
    client.key("Escape");
    expect(client.posts.at(-1)).toEqual({ type: "search", query: "" });
    client.search.value = "again";
    client.searchClear.click();
    expect(client.posts.at(-1)).toEqual({ type: "search", query: "" });
    expect(client.active()).toBe(client.search);
    client.window.dispatchEvent(new client.window.MessageEvent("message", { data: { type: "render", section: "flows", html: "", search: "flow" } }));
    expect(client.search.value).toBe("flow");
    expect(client.search.placeholder).toBe("Search flows");
    client.key("ArrowDown");
    expect(client.active()).toBe(client.tree);
    expect(client.posts.at(-1)).toEqual({ type: "key", key: "Home" });
  });
  it("resolves capture requests and open links from discovered tree IDs only", async () => {
    const discovery = structuredClone(result);
    discovery.pages[0].elements.push({
      id: "Main.username", name: "username", qualname: "Main.username", kind: "element",
      range, nameRange: range, locator: { name: "username" }, dynamic: false,
    });
    const capture = { qualname: "Main.username", message: "No picture yet. Run Check exists to take one." };
    const treeCapture = vi.fn(async () => capture);
    const { tree } = createTree(hostFor(), { result: discovery, previews: { treeCapture } });
    resolve(tree);
    const node = tree.getChildren()[0].children[0];
    tree.handleMessage({ type: "ready" });
    expect(mocks.posted.at(-1)).toMatchObject({ type: "render", captureSelection: undefined });
    tree.handleMessage({ type: "open", id: node.id });
    expect(mocks.posted.at(-1)).toMatchObject({ captureSelection: { id: node.id, qualname: "Main.username" } });
    tree.handleMessage({ type: "key", key: "Home" });
    expect(mocks.posted.at(-1)).toMatchObject({ captureSelection: undefined });
    tree.handleMessage({ type: "toggle", id: tree.getChildren()[0].id });
    tree.handleMessage({ type: "key", key: "ArrowDown" });
    expect(mocks.posted.at(-1)).toMatchObject({ captureSelection: { id: node.id, qualname: "Main.username" } });
    tree.handleMessage({ type: "capturePreview", id: node.id, requestId: 3 });
    await Promise.resolve();
    expect(treeCapture).toHaveBeenCalledWith("/project/pages/main.py", "Main.username");
    expect(mocks.posted.at(-1)).toEqual({ type: "capturePreview", id: node.id, requestId: 3, capture });
    mocks.execute.mockResolvedValue(undefined);
    tree.handleMessage({ type: "openCapture", id: node.id, view: "window" });
    expect(mocks.execute).toHaveBeenCalledWith("wintestkit.openElementCapture", {
      file: "/project/pages/main.py", qualname: "Main.username", view: "window",
    });
    treeCapture.mockClear();
    mocks.execute.mockClear();
    for (const id of ["unknown", tree.getChildren()[0].id]) {
      tree.handleMessage({ type: "capturePreview", id, requestId: 4 });
      tree.handleMessage({ type: "openCapture", id, view: "element" });
    }
    tree.handleMessage({ type: "capturePreview", id: node.id, requestId: "bad" });
    tree.handleMessage({ type: "openCapture", id: node.id, view: "bad" });
    expect(treeCapture).not.toHaveBeenCalled();
    tree.handleMessage({ type: "select", section: "flows" });
    expect(mocks.posted.at(-1)).toMatchObject({ captureSelection: undefined });
    expect(mocks.execute).not.toHaveBeenCalled();
  });
  it.each(["window", "elements"] as const)("resolves capture requests for a %s definition", async (kind) => {
    const discovery = structuredClone(result);
    discovery.pages[0].elements.splice(0, discovery.pages[0].elements.length, {
      id: "Main.thing", name: "thing", qualname: "Main.thing", kind,
      range, nameRange: range, locator: { name: "thing" }, dynamic: false,
    });
    const capture = { qualname: "Main.thing", message: "The picture wasn't saved: element has no on-screen rectangle" };
    const treeCapture = vi.fn(async () => capture);
    const { tree } = createTree(hostFor(), { result: discovery, previews: { treeCapture } });
    resolve(tree);
    const node = tree.getChildren()[0].children[0];
    tree.handleMessage({ type: "ready" });
    tree.handleMessage({ type: "open", id: node.id });
    expect(mocks.posted.at(-1)).toMatchObject({ captureSelection: { id: node.id, qualname: "Main.thing" } });
    tree.handleMessage({ type: "capturePreview", id: node.id, requestId: 5 });
    await Promise.resolve();
    expect(treeCapture).toHaveBeenCalledWith("/project/pages/main.py", "Main.thing");
    expect(mocks.posted.at(-1)).toEqual({ type: "capturePreview", id: node.id, requestId: 5, capture });
    mocks.execute.mockResolvedValue(undefined);
    tree.handleMessage({ type: "openCapture", id: node.id, view: "element" });
    expect(mocks.execute).toHaveBeenCalledWith("wintestkit.openElementCapture", {
      file: "/project/pages/main.py", qualname: "Main.thing", view: "element",
    });
  });
  it("does not publish capture results after the tree is disposed", async () => {
    const discovery = structuredClone(result);
    discovery.pages[0].elements.push({
      id: "Main.username", name: "username", qualname: "Main.username", kind: "element",
      range, nameRange: range, locator: { name: "username" }, dynamic: false,
    });
    let finish!: (value: undefined) => void;
    const treeCapture = vi.fn(() => new Promise<undefined>((resolve) => { finish = resolve; }));
    const { tree } = createTree(hostFor(), { result: discovery, previews: { treeCapture } });
    resolve(tree);
    tree.handleMessage({ type: "capturePreview", id: tree.getChildren()[0].children[0].id, requestId: 1 });
    tree.dispose();
    finish(undefined);
    await Promise.resolve();
    expect(mocks.posted).toEqual([]);
  });
  it("shows a whole page's check result on its row, in grey once the app has closed", async () => {
    const element = (name: string) => ({ id: "pages/main.py::Main." + name, name, qualname: "Main." + name, kind: "element" as const, elementType: "Element", range, nameRange: range, locator: { alternatives: [{ automation_id: name }] } });
    const page = { ...result.pages[0], elements: [element("ok"), element("cancel")] };
    const state = { running: true };
    let changed = () => {};
    const status = { applicationState: () => state, onDidChangeApplication: (listener: () => void) => { changed = listener; return { dispose: vi.fn() }; } };
    const { tree, checks } = createTree(hostFor(), { result: { ...result, pages: [page] } as unknown as DiscoveryResult, presence: presenceStub(["Main"]), status });
    resolve(tree);
    const html = () => {
      mocks.listener?.({ type: "ready" });
      return (mocks.posted.at(-1) as { html: string }).html;
    };
    const check = (index: number, outcome: "found" | "not_found") =>
      checks.set({ project, page, element: page.elements[index], result: { qualname: page.elements[index].qualname, status: outcome, durationMs: 1 } } as unknown as Parameters<typeof checks.set>[0]);
    check(0, "found");
    // One element says nothing about the page.
    expect(html()).not.toContain('class="checked"');
    check(1, "not_found");
    expect(html()).toContain('<span class="checked" data-failed="true" aria-hidden="true">1 of 2 not found</span><span class="presence" data-open="true"');
    expect(html()).toContain('aria-label="Main, 1 of 2 not found, Open now, ');
    const drawn = mocks.posted.length;
    await vi.waitFor(() => expect(mocks.posted.length).toBe(drawn + 1)); // the redraw those checks asked for
    state.running = false;
    const posted = mocks.posted.length;
    changed();
    // The row changes by itself, without anything else asking for a redraw.
    await vi.waitFor(() => expect(mocks.posted.length).toBe(posted + 1));
    expect((mocks.posted.at(-1) as { html: string }).html)
      .toContain('<span class="checked" aria-hidden="true">1 of 2 not found, app closed</span>');
    state.running = true;
    check(1, "found");
    expect(html()).toContain('<span class="checked" aria-hidden="true">2 found</span>');
    checks.clear();
    expect(html()).not.toContain('class="checked"');
  });
  /** Two folders of pages with two elements each, and a way to store a result for one of them. */
  function manyPages(count: number) {
    const pages = ["a", "b"].flatMap((folder) => Array.from({ length: count }, (_, index) => {
      const file = `pages/${folder}/p${index}.py`;
      const name = `${folder.toUpperCase()}${index}`;
      return {
        ...result.pages[0], id: `${file}::${name}`, name, qualname: name, file: "/project/" + file,
        elements: ["ok", "cancel"].map((element) => ({
          id: `${file}::${name}.${element}`, name: element, qualname: `${name}.${element}`, kind: "element" as const, elementType: "Element",
          range, nameRange: range, locator: { alternatives: [{ automation_id: element }] },
        })),
      };
    }));
    const store = (checks: CheckResultsStore, page: (typeof pages)[number], index: number, status: "found" | "not_found") =>
      checks.set({ project, page, element: page.elements[index], result: { qualname: page.elements[index].qualname, status, durationMs: 1 } } as unknown as Parameters<typeof checks.set>[0]);
    return { pages, store, discovery: { ...result, pages } as unknown as DiscoveryResult };
  }
  it("says on the row of an element which page's window has it now", async () => {
    const { pages, discovery } = manyPages(1);
    const { tree, checks } = createTree(hostFor(), { result: discovery });
    resolve(tree);
    for (const folder of tree.getChildren()) if (folder.kind === "folder") tree.handleMessage({ type: "toggle", id: folder.id });
    tree.handleMessage({ type: "search", query: "ok" });
    checks.set({ project, page: pages[0], element: pages[0].elements[0], result: {
      qualname: "A0.ok", status: "not_found", durationMs: 1,
      diagnostic: { relocations: [{ window: "Controls", path: "p", page: { name: "ControlsPage", file: "c.py", line: 3 } }] },
    } } as unknown as Parameters<typeof checks.set>[0]);
    await vi.waitFor(() => expect((mocks.posted.at(-1) as { html: string }).html).toContain('<span class="checked" data-failed="true" aria-hidden="true">Found in ControlsPage</span>'));
  });
  it("keeps a page's words current while the tree itself is reused", async () => {
    const { pages, store, discovery } = manyPages(1);
    let answered = () => {};
    const presence = { ...presenceStub(["A0"]), onDidChange: (listener: () => void) => { answered = listener; return { dispose: vi.fn() }; } };
    const { tree, checks } = createTree(hostFor(), { result: discovery, presence });
    resolve(tree);
    const built = tree.getChildren();
    const row = (label: string) => {
      const { html } = mocks.posted.at(-1) as { html: string };
      return new RegExp(`aria-label="(${label}, [^"]*)"`).exec(html)?.[1];
    };
    for (const folder of built[0].kind === "folder" ? built : []) tree.handleMessage({ type: "toggle", id: folder.id });
    store(checks, pages[0], 0, "found");
    store(checks, pages[0], 1, "not_found");
    await vi.waitFor(() => expect(row("A0")).toBe("A0, 1 of 2 not found, Open now, p0.py"));
    expect(row("B0")).toBe("B0, Not open, p0.py");
    // A search hides one of the two elements, but the page was still checked as a whole.
    tree.handleMessage({ type: "search", query: "cancel" });
    expect(row("A0")).toBe("A0, 1 of 2 not found, Open now, p0.py");
    tree.handleMessage({ type: "search", query: "" });
    store(checks, pages[0], 1, "found");
    await vi.waitFor(() => expect(row("A0")).toBe("A0, 2 found, Open now, p0.py"));
    // The app closed: its answers are gone.
    presence.get.mockReturnValue(undefined as never);
    presence.hasResults = false;
    answered();
    await vi.waitFor(() => expect(row("A0")).toBe("A0, 2 found, p0.py"));
    expect(row("B0")).toBe("B0, p0.py");
    expect(tree.getChildren()).toBe(built);
  });
  it("works out page results only for the pages on screen", () => {
    const { pages, store, discovery } = manyPages(100);
    const { tree, checks } = createTree(hostFor(), { result: discovery, presence: presenceStub([]) });
    resolve(tree);
    for (const page of pages) for (const index of [0, 1]) store(checks, page, index, "found");
    const read = vi.spyOn(checks.results, "get");
    const draw = () => {
      read.mockClear();
      tree.handleMessage({ type: "ready" });
      return [(mocks.posted.at(-1) as { html: string }).html.match(/>2 found</g)?.length ?? 0, read.mock.calls.length];
    };
    expect(draw()).toEqual([0, 0]);
    tree.handleMessage({ type: "toggle", id: tree.getChildren()[0].id });
    expect(draw()).toEqual([100, 200]);
  });
  function presenceStub(open: string[]) {
    return {
      get: vi.fn((_file: string, page: string) =>
        ({ status: open.includes(page) ? "present" : "absent", anchor: "ok", checkedAt: Date.UTC(2026, 0, 1) })),
      progress: { running: false, done: 2, total: 2 },
      hasResults: true,
      clear: vi.fn(),
      toggle: vi.fn(() => Promise.resolve()),
      onDidChange: () => ({ dispose: vi.fn() }),
    };
  }
  describe("unused definitions tools", () => {
    const element = (name: string, line: number) => ({
      id: "pages/main.py::Main." + name,
      name,
      qualname: "Main." + name,
      kind: "element" as const,
      range,
      nameRange: { ...range, start: { line, character: 4 } },
      locator: { controlType: "Button", name },
      dynamic: false,
    });
    const PAGE_ID = "/project|pages/main.py::Main";
    const withElements: DiscoveryResult = {
      ...result,
      pages: [
        { ...result.pages[0], elements: [element("used", 3), element("spare", 4), element("lonely", 5)] },
      ],
    };
    function unusedStub(initial: { scanned: boolean; ids?: string[]; scanning?: boolean }) {
      const state = { ...initial, ids: new Set(initial.ids ?? []) };
      return {
        state,
        scan: vi.fn(() => Promise.resolve({ cancelled: false, unavailable: 0 })),
        has: (_project: unknown, id: string) => state.ids.has(id),
        hasResult: () => state.scanned,
        get hasResults() { return state.scanned; },
        get scanning() { return state.scanning === true; },
        get count() { return state.ids.size; },
        onDidChange: () => ({ dispose: vi.fn() }),
      };
    }
    function render(stub: ReturnType<typeof unusedStub>, section?: string) {
      const { tree } = createTree(hostFor(), { result: withElements, unused: stub });
      resolve(tree);
      mocks.listener?.({ type: "toggle", id: PAGE_ID });
      if (section) mocks.listener?.({ type: "select", section });
      mocks.listener?.({ type: "ready" });
      return mocks.posted.at(-1) as { html: string; unused?: Record<string, unknown> };
    }
    it("marks definitions with no references and reports the scan state", () => {
      const stub = unusedStub({ scanned: true, ids: ["pages/main.py::Main.spare", "pages/main.py::Main.lonely"] });
      const payload = render(stub);
      expect(payload.unused).toEqual({ scanning: false, scanned: true, count: 2, filtering: false });
      expect(payload.html).toContain("spare");
      expect(payload.html.match(/possibly unused/g)?.length ?? 0).toBeGreaterThanOrEqual(2);
      expect(payload.html).toContain("used");
    });
    it("shows only unused definitions after the toggle and keeps the rest hidden", () => {
      const stub = unusedStub({ scanned: true, ids: ["pages/main.py::Main.spare"] });
      const { tree } = createTree(hostFor(), { result: withElements, unused: stub });
      resolve(tree);
      mocks.listener?.({ type: "toggle", id: PAGE_ID });
      mocks.listener?.({ type: "unusedToggle" });
      const payload = mocks.posted.at(-1) as { html: string; unused?: Record<string, unknown> };
      expect(payload.unused?.filtering).toBe(true);
      expect(payload.html).toContain("spare");
      expect(payload.html).not.toContain(">lonely<");
      expect(payload.html).not.toContain(">used<");
      mocks.listener?.({ type: "unusedToggle" });
      const restored = mocks.posted.at(-1) as { html: string };
      expect(restored.html).toContain(">lonely<");
    });
    it("adds search hints for the active filters and keeps expanded rows", () => {
      const unused = unusedStub({ scanned: true, ids: ["pages/main.py::Main.spare"] });
      const presence = presenceStub(["Main"]);
      const { tree } = createTree(hostFor(), { result: withElements, unused, presence });
      resolve(tree);
      tree.handleMessage({ type: "toggle", id: PAGE_ID });
      tree.handleMessage({ type: "search", query: "missing" });
      expect((mocks.posted.at(-1) as { html: string }).html).toContain("No pages or elements match “missing”.");
      tree.handleMessage({ type: "unusedToggle" });
      expect((mocks.posted.at(-1) as { html: string }).html).toContain("Turn off Unused to see more.");
      tree.handleMessage({ type: "presenceFilter" });
      expect((mocks.posted.at(-1) as { html: string }).html).toContain("Turn off Open or Unused to see more.");
      tree.handleMessage({ type: "unusedToggle" });
      expect((mocks.posted.at(-1) as { html: string }).html).toContain("Turn off Open to see more.");
      tree.handleMessage({ type: "search", query: "" });
      tree.handleMessage({ type: "presenceFilter" });
      expect((mocks.posted.at(-1) as { html: string }).html).toContain(">lonely<");
    });
    it("explains an empty filtered tree", () => {
      const stub = unusedStub({ scanned: true, ids: [] });
      const { tree } = createTree(hostFor(), { result: withElements, unused: stub });
      resolve(tree);
      mocks.listener?.({ type: "unusedToggle" });
      const payload = mocks.posted.at(-1) as { html: string };
      expect(payload.html).toContain("No unused definitions found");
    });
    it("ignores the toggle until a scan has produced results and does not start a second scan", () => {
      const stub = unusedStub({ scanned: false });
      const { tree } = createTree(hostFor(), { result: withElements, unused: stub });
      resolve(tree);
      mocks.listener?.({ type: "unusedToggle" });
      mocks.listener?.({ type: "ready" });
      expect((mocks.posted.at(-1) as { unused?: { filtering: boolean } }).unused?.filtering).toBe(false);
      mocks.listener?.({ type: "unusedScan" });
      expect(stub.scan).toHaveBeenCalledOnce();
      stub.state.scanning = true;
      mocks.listener?.({ type: "unusedScan" });
      expect(stub.scan).toHaveBeenCalledOnce();
    });
    it("only offers the tools on the Page Tree", () => {
      const payload = render(unusedStub({ scanned: true }), "flows");
      expect(payload.unused).toBeUndefined();
    });
    it("pairs the scan with its filter only after results, and hides both on Flows", () => {
      const client = bootClient();
      const { scan, unused, clear } = client;
      expect(scan.nextElementSibling).toBe(unused);
      expect(scan.closest('[role="toolbar"]')).toBe(clear.closest('[role="toolbar"]'));
      const initial = { scanning: false, scanned: false, count: 0, filtering: false };
      client.paint("pages", initial);
      expect(scan.closest("[hidden]")).toBeNull();
      expect(scan.querySelector(".tool-label")?.textContent).toBe("Find unused definitions");
      expect(unused.hidden).toBe(true);
      scan.click();
      client.paint("pages", { ...initial, scanning: true });
      expect(scan.disabled).toBe(true);
      expect(scan.querySelector(".codicon-modifier-spin")).not.toBeNull();
      expect(unused.hidden).toBe(true);
      client.paint("pages", { ...initial, scanned: true });
      expect(scan.querySelector(".tool-label")?.textContent).toBe("Rescan");
      expect(scan.getAttribute("aria-label")).toBe("Rescan unused definitions");
      expect(unused.hidden).toBe(false);
      expect(unused.querySelector(".badge")?.textContent).toBe("0");
      expect(unused.getAttribute("aria-pressed")).toBe("false");
      unused.click();
      expect(client.posts).toEqual([{ type: "ready" }, { type: "unusedScan" }, { type: "unusedToggle" }]);
      const results = { scanning: true, scanned: true, count: 3, filtering: true };
      client.paint("pages", results);
      expect(unused.querySelector(".badge")?.textContent).toBe("3");
      expect(unused.querySelector(".codicon-check")).not.toBeNull();
      expect(unused.getAttribute("aria-pressed")).toBe("true");
      expect(clear.disabled).toBe(true);
      client.paint("flows", results);
      expect(scan.closest("[hidden]")).not.toBeNull();
      expect(unused.closest("[hidden]")).not.toBeNull();
      expect(clear.closest("[hidden]")).toBeNull();
    });
    it("keeps counts independent and preserves the unused filter when checks are cleared", () => {
      const unused = unusedStub({ scanned: true });
      const presence = presenceStub(["Main"]);
      const { tree } = createTree(hostFor(), { result: withElements, unused, presence });
      resolve(tree);
      mocks.listener?.({ type: "unusedToggle" });
      mocks.listener?.({ type: "presenceFilter" });
      expect(mocks.posted.at(-1)).toMatchObject({
        presence: { count: 1, filtering: true }, unused: { count: 0, filtering: true },
        html: expect.stringContaining("Turn off Open or Unused"), canClear: true,
      });
      mocks.listener?.({ type: "select", section: "flows" });
      presence.hasResults = false;
      mocks.listener?.({ type: "clearResults" });
      mocks.listener?.({ type: "select", section: "pages" });
      expect(mocks.posted.at(-1)).toMatchObject({
        presence: { checked: false, filtering: false }, unused: { scanned: true, filtering: true }, canClear: false,
      });
    });
  });
  describe("Check open pages", () => {
    const withStart: DiscoveryResult = {
      ...result,
      pages: [
        result.pages[0],
        { ...result.pages[0], id: "pages/dialogs/about.py::About", name: "About", qualname: "About", file: "/project/pages/dialogs/about.py" },
      ],
      flows: [
        { ...result.flows![0], startPage: "pages/main.py::Main" },
        { ...result.flows![1], startPage: "pages/dialogs/about.py::About" },
      ],
    };
    const last = () => mocks.posted.at(-1) as { html: string; presence?: Record<string, unknown> };
    it("draws a stream of answers once for each burst, from a tree that is built once", async () => {
      const listeners: Array<() => void> = [];
      const presence = { ...presenceStub(["Main"]), onDidChange: (listener: () => void) => { listeners.push(listener); return { dispose: vi.fn() }; } };
      const { tree, checks } = createTree(hostFor(), { result: withStart, presence });
      resolve(tree);
      const built = tree.getChildren();
      mocks.posted.length = 0;
      for (let page = 0; page < 200; page++) { listeners.forEach((listener) => listener()); checks.setPageRunning("/project/pages/main.py", "Main", page % 2 === 0); }
      expect(mocks.posted).toHaveLength(0);
      await vi.waitFor(() => expect(mocks.posted).toHaveLength(1));
      await new Promise((resolve) => setTimeout(resolve, 20));
      expect(mocks.posted).toHaveLength(1);
      expect(last().html).toContain("1 page · 1 open");
      expect(tree.getChildren()).toBe(built);
    });
    it("makes no rows for what is inside a closed row, and still shows that it opens", () => {
      const nodes = buildTree([withStart]);
      const resultFor = vi.fn(() => undefined);
      const closed = toNavNodes(nodes, new Set(), resultFor);
      expect(resultFor).toHaveBeenCalledTimes(nodes.length);
      expect(closed.map((node) => [node.children.length, node.closed])).toEqual(nodes.map(() => [0, true]));
      const html = renderBody({ nodes: closed, expanded: new Set() });
      expect(html.match(/aria-expanded="false"/g)).toHaveLength(nodes.length);
      const [first] = nodes;
      const opened = toNavNodes(nodes, new Set([first.id]), resultFor);
      expect(opened[0].children.map((node) => node.id)).toEqual(first.children.map((node) => node.id));
    });
    it("takes the colour from a result whose app has closed", () => {
      const nodes = buildTree([withStart]);
      const none = () => undefined;
      const draw = (old: boolean) => toNavNodes(nodes, new Set(), () => ({ qualname: "x", status: "not_found", durationMs: 1, message: "Not found." }), none, none, none, () => old)[0];
      expect(draw(false)).toMatchObject({ icon: "error", color: "testing.iconFailed", tooltip: "Not found." });
      expect(draw(true)).toMatchObject({ icon: "error", color: undefined, tooltip: "Not found.\nChecked before the app closed." });
    });
    it("says which pages are open and which flows start on one", () => {
      const presence = presenceStub(["Main"]);
      const { tree } = createTree(hostFor(), { result: withStart, presence });
      resolve(tree);
      mocks.listener?.({ type: "toggle", id: "/project|folder|pages" });
      mocks.listener?.({ type: "toggle", id: "/project|folder|pages/dialogs" });
      const pages = last();
      expect(pages.presence).toEqual({ running: false, done: 2, total: 2, checked: true, count: 1, filtering: false });
      expect(pages.html).toContain("1 page · 1 open");
      expect(pages.html.match(/data-open="true" aria-hidden="true">Open now</g)).toHaveLength(1);
      expect(pages.html.match(/data-open="false" aria-hidden="true">Not open</g)).toHaveLength(1);
      expect(pages.html).toContain('aria-label="Main, Open now, main.py"');
      expect(pages.html).toContain("Not open (checked ");
      mocks.listener?.({ type: "select", section: "flows" });
      const flows = last();
      expect(flows.presence).toEqual(pages.presence);
      expect(flows.html.match(/data-open="true" aria-hidden="true">Ready</g)).toHaveLength(1);
      expect(flows.html).not.toContain("Not open<");
      expect(flows.html).toContain("Starts on Main: open (checked ");
      expect(flows.html).toContain("Starts on About: not open (checked ");
    });
    it("filters to open pages and flows once checked, and clears with the other results", () => {
      const presence = presenceStub(["About"]);
      const { tree, checks } = createTree(hostFor(), { result: withStart, presence });
      resolve(tree);
      mocks.listener?.({ type: "presenceFilter" });
      expect(last().presence?.filtering).toBe(true);
      expect(last().html).toContain('data-id="/project|folder|pages/dialogs"');
      expect(last().html).not.toContain('data-id="/project|folder|pages"');
      mocks.listener?.({ type: "select", section: "flows" });
      expect(last().html).toContain("open_dialog");
      expect(last().html).not.toContain("open_page");
      presence.get.mockReturnValue({ status: "absent", anchor: "ok", checkedAt: 0 });
      mocks.listener?.({ type: "ready" });
      expect(last().html).toContain("No flow starts on an open page");
      mocks.listener?.({ type: "presenceCheck" });
      expect(presence.toggle).toHaveBeenCalledOnce();
      mocks.listener?.({ type: "clearResults" });
      expect(checks.clear).toHaveBeenCalledOnce();
      expect(presence.clear).toHaveBeenCalledOnce();
      expect(last().presence?.filtering).toBe(false);
      presence.hasResults = false;
      mocks.listener?.({ type: "presenceFilter" });
      mocks.listener?.({ type: "ready" });
      expect(last().presence).toEqual(expect.objectContaining({ checked: false, filtering: false }));
    });
    it("restores expanded rows hidden by the Open filter", () => {
      const { tree } = createTree(hostFor(), { result: withStart, presence: presenceStub(["About"]) });
      resolve(tree);
      tree.handleMessage({ type: "toggle", id: "/project|folder|pages" });
      tree.handleMessage({ type: "presenceFilter" });
      expect(last().html).not.toContain('data-id="/project|folder|pages"');
      tree.handleMessage({ type: "presenceFilter" });
      expect(last().html).toContain('aria-label="Collapse pages"');
      expect(last().html).toContain('aria-label="Main, Not open, main.py"');
    });
    it("counts open pages, not the number of flows that start on them", () => {
      const discovery = { ...withStart, flows: withStart.flows!.map((flow) => ({ ...flow, startPage: "pages/main.py::Main" })) };
      const { tree } = createTree(hostFor(), { result: discovery, presence: presenceStub(["Main"]) });
      resolve(tree);
      mocks.listener?.({ type: "select", section: "flows" });
      expect(last().html.match(/>Ready</g)).toHaveLength(2);
      expect(last().presence?.count).toBe(1);
    });
    it("protects partial answers from clearing until the page check stops", () => {
      const presence = presenceStub(["Main"]);
      presence.progress = { running: true, done: 1, total: 2 };
      const { tree, checks } = createTree(hostFor(), { result: withStart, presence });
      resolve(tree);
      mocks.listener?.({ type: "ready" });
      expect(last()).toMatchObject({ canClear: false, presence: { checked: true, count: 1 } });
      mocks.listener?.({ type: "clearResults" });
      expect(checks.clear).not.toHaveBeenCalled();
      expect(presence.clear).not.toHaveBeenCalled();
    });
    it("shares the check, Stop progress and Open filter across both tabs", () => {
      const client = bootClient();
      const { check, open, clear } = client;
      const initial = { running: false, done: 0, total: 10, checked: false, count: 0, filtering: false };
      client.paint("pages", undefined, initial);
      expect(check.nextElementSibling).toBe(open);
      expect(check.querySelector(".tool-label")?.textContent).toBe("Check open pages");
      expect(open.hidden).toBe(true);
      expect(clear.disabled).toBe(true);
      check.click();
      const running = { ...initial, running: true, done: 5, checked: true };
      client.paint("flows", undefined, running);
      expect(check.querySelector(".tool-label")?.textContent).toBe("Stop 5/10");
      expect(check.querySelector(".codicon-debug-stop")).not.toBeNull();
      expect(check.style.getPropertyValue("--progress")).toBe("50%");
      expect(check.hasAttribute("aria-pressed")).toBe(false);
      expect(open.hidden).toBe(false);
      expect(open.querySelector(".badge")?.textContent).toBe("0");
      expect(open.getAttribute("aria-label")).toContain("flows that start on an open page");
      expect(clear.disabled).toBe(true);
      check.click();
      open.click();
      client.paint("pages", undefined, { ...running, running: false, count: 2, filtering: true }, true);
      expect(check.querySelector(".tool-label")?.textContent).toBe("Recheck");
      expect(check.getAttribute("aria-label")).toBe("Recheck open pages");
      expect(open.getAttribute("aria-pressed")).toBe("true");
      expect(open.querySelector(".codicon-check")).not.toBeNull();
      expect(open.querySelector(".badge")?.textContent).toBe("2");
      expect(clear.getAttribute("aria-label")).toBe("Clear checks");
      expect(clear.disabled).toBe(false);
      clear.click();
      expect(client.posts).toEqual([
        { type: "ready" }, { type: "presenceCheck" }, { type: "presenceCheck" },
        { type: "presenceFilter" }, { type: "clearResults" },
      ]);
    });
  });
  it("clears the stored check results from the Page Tree toolbar", () => {
    const { tree, checks } = createTree(hostFor());
    resolve(tree);
    checks.results.set("element", { qualname: "Main.element", status: "found", durationMs: 1 });
    mocks.listener?.({ type: "ready" });
    expect(mocks.posted.at(-1)).toMatchObject({ canClear: true });
    mocks.listener?.({ type: "clearResults" });
    expect(checks.clear).toHaveBeenCalledOnce();
    expect(mocks.posted.at(-1)).toMatchObject({ canClear: false });
  });
  it("has no initialization or Getting Started button: the guided setup in Test Target does that", () => {
    const body = renderBody({ nodes: [], expanded: new Set(), welcome: "Set up WinTestKit" });
    expect(body).toContain("Set up WinTestKit");
    expect(body).not.toContain("data-initialize");
    expect(body).not.toContain("data-getting-started");
    expect(body).not.toContain("<button");
  });
  it("dulls itself when the guided setup is showing", () => {
    const { tree } = createTree(hostFor());
    resolve(tree);
    const document = (mocks.html ?? "") as string;
    expect(document).toContain('message.type === "tour"');
    expect(document).toContain("tour-dim");
  });
  it("leaves the view description empty", () => {
    const { tree } = createTree(hostFor());
    const view = resolve(tree);
    expect(view.description).toBe("");
    mocks.activeEditor = { document: { uri: { fsPath: "/other/tests/test.py" } } };
    mocks.activeEditorListener?.(mocks.activeEditor);
    expect(view.description).toBe("");
  });
  it("leaves the view to the sidebar and keeps every section available", () => {
    const { tree } = createTree();
    expect(mocks.providers.size).toBe(0);
    expect(tree.getChildren().map((node) => node.label)).toEqual(["Main"]);
    expect(tree.getChildren(undefined, "flows")[0].kind).toBe("flow");
  });
  it("opens a flow at its definition", async () => {
    const { tree } = createTree();
    const flow = tree.getChildren(undefined, "flows")[0];
    expect(tree.getTreeItem(flow).command?.command).toBe(
      "wintestkit.elements.goTo",
    );
    await mocks.commands.get("wintestkit.elements.goTo")!(flow);
    expect(mocks.show).toHaveBeenLastCalledWith(
      { fsPath: flow.file },
      {
        selection: expect.objectContaining({ startLine: 2, startCharacter: 4 }),
      },
    );
  });
  it("opens an element source without switching to Spy", async () => {
    const { tree } = createTree();
    const element: ElementNode = {
      id: "pages/main.py::Main.username",
      elementId: "pages/main.py::Main.username",
      label: "username",
      qualname: "Main.username",
      file: "/project/pages/main.py",
      range,
      description: "Edit",
      kind: "element",
      icon: "symbol-field",
      children: [],
    };
    await mocks.commands.get("wintestkit.elements.goTo")!(element);
    expect(mocks.show).toHaveBeenCalledWith(
      { fsPath: element.file },
      { selection: expect.objectContaining({ startLine: 2, startCharacter: 4 }) },
    );
    expect(mocks.execute).not.toHaveBeenCalled();
    tree.dispose();
  });
  it("opens a window source without switching to Spy", async () => {
    createTree();
    const window: ElementNode = {
      id: "pages/main.py::Main.window",
      elementId: "pages/main.py::Main.window",
      label: "window",
      qualname: "Main.window",
      file: "/project/pages/main.py",
      range,
      description: "Window",
      kind: "window",
      icon: "window",
      children: [],
    };
    await mocks.commands.get("wintestkit.elements.goTo")!(window);
    expect(mocks.show).toHaveBeenCalledWith(
      { fsPath: window.file },
      { selection: expect.objectContaining({ startLine: 2, startCharacter: 4 }) },
    );
    expect(mocks.execute).not.toHaveBeenCalled();
  });
  it("shows the check message in the row tooltip", () => {
    const { tree, checks } = createTree();
    const message = "Not found: `clr:Name` needs the inspector; alreadyAttached. Close the other session.";
    checks.results.set("Main.username", { status: "error", durationMs: 1, qualname: "Main.username", message, code: "alreadyAttached", hint: "Close the other session." });
    expect(tree.getTreeItem({ id: "element", label: "username", description: "Edit", kind: "element", icon: "symbol-field", children: [], elementId: "Main.username" }).tooltip).toBe(message);
  });
  it("colors check status icons with the testing theme tokens", () => {
    const { tree, checks } = createTree();
    checks.results.set("Main.username", {
      status: "ambiguous",
      durationMs: 1,
      qualname: "Main.username",
    });
    expect(
      tree.getTreeItem({
        id: "element",
        label: "username",
        description: "Edit",
        kind: "element",
        icon: "symbol-field",
        children: [],
        elementId: "Main.username",
      }).iconPath,
    ).toMatchObject({
      id: "warning",
      color: { id: "list.warningForeground" },
    });
  });
  it("shows compact segmented Page Tree and Flows tabs and restores the last tab", () => {
    const global = memoryState({ "wintestkit.navigation.section": "flows" });
    const { tree } = createTree(hostFor(global));
    resolve(tree);
    expect(mocks.html).toContain('role="tablist"');
    expect(mocks.html).toContain(">Page Tree</span></button>");
    expect(mocks.html).toContain(">Flows</span></button>");
    expect(mocks.html).toContain(
      'codicon-list-tree tab-icon" aria-hidden="true"',
    );
    expect(mocks.html).toContain(
      'codicon-run-all tab-icon" aria-hidden="true"',
    );
    expect(mocks.html).toContain("min-height: 30px");
    expect(mocks.html).not.toContain("min-height: 56px");
    expect(mocks.html).toContain(
      "background: var(--vscode-list-inactiveSelectionBackground)",
    );
    expect(mocks.html).toContain("border-radius: 4px");
    expect(mocks.html).not.toContain(">Tests</button>");
    expect(mocks.html).toContain('data-section="flows" aria-selected="true"');
    expect(mocks.html).not.toContain("executeCommand");
    mocks.listener?.({ type: "select", section: "flows" });
    expect(global.get("wintestkit.navigation.section")).toBe("flows");
    expect(mocks.posted.at(-1)).toMatchObject({
      type: "render",
      section: "flows",
    });
    expect(mocks.posted.at(-1)).not.toHaveProperty("reveal");
    const restored = createTree(hostFor(global));
    resolve(restored.tree);
    expect(mocks.html).toContain('data-section="flows" aria-selected="true"');
  });
  it("falls back to Page Tree when the removed Tests tab was last selected", () => {
    const global = memoryState({ "wintestkit.navigation.section": "tests" });
    resolve(createTree(hostFor(global)).tree);
    expect(mocks.html).toContain('data-section="pages" aria-selected="true"');
  });
  it("routes rendered context-menu arguments into check and open", async () => {
    const element = {
      id: "Main.username",
      name: "username",
      qualname: "Main.username",
      kind: "element" as const,
      range,
      nameRange: range,
      locator: { name: "username" },
      dynamic: false,
    };
    result.pages[0].elements.push(element);
    try {
      const { tree } = createTree(hostFor());
      resolve(tree);
      const page = tree.getChildren()[0];
      mocks.listener?.({ type: "toggle", id: page.id });
      expect(mocks.posted.at(-1)).not.toHaveProperty("reveal");
      const openHtml = (mocks.posted.at(-1) as { html: string }).html;
      const pageContext = contextArguments(openHtml).find(
        (entry) => entry.webviewSection === "page",
      );
      const elementContext = contextArguments(openHtml).find(
        (entry) => entry.webviewSection === "element",
      );
      expect(pageContext).toEqual({
        webviewSection: "page",
        preventDefaultContextMenuItems: true,
        file: "/project/pages/main.py",
        page: "Main",
      });
      expect(elementContext).toEqual({
        webviewSection: "element",
        preventDefaultContextMenuItems: true,
        file: "/project/pages/main.py",
        qualname: "Main.username",
      });
      mocks.listener?.({
        type: "action",
        action: "check",
        id: page.children[0].id,
      });
      expect(mocks.execute).toHaveBeenCalledWith("wintestkit.checkElement", {
        file: elementContext?.file,
        qualname: elementContext?.qualname,
      });
      mocks.listener?.({ type: "action", action: "checkPage", id: page.id });
      expect(mocks.execute).toHaveBeenCalledWith("wintestkit.checkPage", {
        file: pageContext?.file,
        page: pageContext?.page,
      });
      mocks.execute.mockClear();
      mocks.listener?.({ type: "action", action: "highlight", id: page.id });
      expect(mocks.execute).not.toHaveBeenCalled();
      mocks.listener?.({ type: "open", id: page.id });
      expect(mocks.show).toHaveBeenCalledWith(
        { fsPath: pageContext?.file },
        expect.objectContaining({
          selection: expect.objectContaining({
            startLine: 2,
            startCharacter: 4,
          }),
        }),
      );
    } finally {
      result.pages[0].elements.pop();
    }
  });
  describe("Find in Spy", () => {
    const element = {
      id: "pages/main.py::Main.save", name: "save", qualname: "Main.save", kind: "element" as const,
      dynamic: false, locator: { automationId: "save" }, range, nameRange: range,
    };
    const checked: DiscoveryResult = { ...result, pages: [{ ...result.pages[0], elements: [element] }] };
    const located = { project, page: checked.pages[0], element };
    const setup = () => {
      const { tree, checks } = createTree(hostFor(), { result: checked });
      resolve(tree);
      const [page] = tree.getChildren();
      const row = (page.kind === "folder" ? page.children[0] : page).children[0];
      const drawn = () => tree.initial().treeHtml;
      for (let node: ElementNode | undefined = page; node && node.kind !== "element"; node = node.children[0])
        mocks.listener?.({ type: "toggle", id: node.id });
      mocks.execute.mockClear();
      return { checks, row, drawn };
    };
    it.each(["not_found", "ambiguous", "error", "not_responding"] as const)("is not offered after a check that says %s", (status) => {
      const { checks, row, drawn } = setup();
      expect(drawn()).toContain('data-action="check"');
      expect(drawn()).not.toContain("findInSpy");
      checks.set({ ...located, result: { qualname: "Main.save", status, durationMs: 1 } });
      expect(drawn()).not.toContain("findInSpy");
      mocks.listener?.({ type: "action", action: "findInSpy", id: row.id });
      expect(mocks.execute).not.toHaveBeenCalled();
    });
    it("comes after Highlight and Check once the element was found, and goes when the checks are cleared", () => {
      const { checks, row, drawn } = setup();
      checks.set({ ...located, result: { qualname: "Main.save", status: "found", durationMs: 1 } });
      expect([...drawn().matchAll(/data-action="(\w+)"/g)].map((match) => match[1]).slice(-3)).toEqual(["highlight", "check", "findInSpy"]);
      expect(drawn()).toContain("><span class=\"lead\">Find in </span>Spy</button>");
      mocks.listener?.({ type: "action", action: "findInSpy", id: row.id });
      expect(mocks.execute).toHaveBeenCalledExactlyOnceWith("wintestkit.spy.revealDefinition", { file: "/project/pages/main.py", qualname: "Main.save" });
      checks.clear();
      expect(drawn()).not.toContain("findInSpy");
    });
    it("looks for a mounted component's element under the page that was checked", () => {
      const { checks, row } = setup();
      const found = { qualname: "Main.save", status: "found" as const, durationMs: 1 };
      const checkedAs = { file: "/project/pages/host.py", qualname: "Host.box.save" };
      checks.setScopedResults(new Map([[row.id, found]]), new Map([[row.id, { ...located, result: found, checkedAs }]]));
      mocks.listener?.({ type: "action", action: "findInSpy", id: row.id });
      expect(mocks.execute).toHaveBeenCalledExactlyOnceWith("wintestkit.spy.revealDefinition", checkedAs);
    });
    it("sends the button's action from the sidebar page", () => {
      const client = bootClient();
      client.tree.innerHTML = '<div role="treeitem" data-id="row"><button data-action="findInSpy">Find in Spy</button></div>';
      client.tree.querySelector<HTMLButtonElement>("button")!.click();
      expect(client.posts).toContainEqual({ type: "action", action: "findInSpy", id: "row" });
    });
  });
  it("moves the keyboard focus and opens the focused definition", () => {
    const { tree } = createTree(hostFor());
    resolve(tree);
    mocks.listener?.({ type: "key", key: "ArrowDown" });
    expect(mocks.posted.at(-1)).toMatchObject({ type: "render", reveal: true });
    mocks.listener?.({ type: "key", key: "Enter" });
    expect(mocks.posted.at(-1)).toMatchObject({ type: "render", reveal: true });
    expect(mocks.show).toHaveBeenCalledWith(
      { fsPath: "/project/pages/main.py" },
      expect.objectContaining({
        selection: expect.objectContaining({ startLine: 2, startCharacter: 4 }),
      }),
    );
  });
  it("moves segment focus onto the newly selected tab and leaves focus outside it", () => {
    const client = bootClient();
    expect(client.posts[0]).toEqual({ type: "ready" });
    client.tabs.pages.focus();
    client.key("ArrowRight");
    expect(client.posts.at(-1)).toEqual({
      type: "segmentKey",
      key: "ArrowRight",
    });
    expect(client.active()).toBe(client.tabs.pages);
    client.paint("flows");
    expect(client.active()).toBe(client.tabs.flows);
    expect(client.tabs.flows.tabIndex).toBe(0);
    expect(client.tabs.pages.tabIndex).toBe(-1);
    expect(client.tabs.flows.getAttribute("aria-selected")).toBe("true");
    client.outside.focus();
    client.paint("pages");
    expect(client.active()).toBe(client.outside);
    expect(client.tabs.pages.getAttribute("aria-selected")).toBe("true");
    client.tree.focus();
    client.paint("pages");
    expect(client.active()).toBe(client.tree);
    expect(client.tabs.pages.getAttribute("aria-selected")).toBe("true");
  });
  it("offers Run only on runnable flows and sends the flow to the runner", async () => {
    const { tree } = createTree(hostFor());
    resolve(tree);
    mocks.listener?.({ type: "select", section: "flows" });
    const [runnable, other] = tree.getChildren(undefined, "flows");
    expect(actionsFor(runnable)).toEqual(["run"]);
    expect(actionsFor(other)).toEqual([]);
    mocks.listener?.({ type: "action", action: "run", id: runnable.id });
    await vi.waitFor(() =>
      expect(mocks.execute).toHaveBeenCalledWith("wintestkit.runFlow", {
        file: "/project/flows/navigation.py",
        name: "open_page",
      }),
    );
    mocks.execute.mockClear();
    mocks.listener?.({ type: "action", action: "run", id: other.id });
    expect(mocks.execute).not.toHaveBeenCalled();
  });
  it("shows a running spinner and the last result on a flow", () => {
    const { tree, flows } = createTree(hostFor());
    resolve(tree);
    mocks.listener?.({ type: "select", section: "flows" });
    const key = flowKey({
      file: "/project/flows/navigation.py",
      name: "open_page",
    });
    const html = () => (mocks.posted.at(-1) as { html: string }).html;
    const repaint = () =>
      mocks.listener?.({ type: "select", section: "flows" });
    flows.states.set(key, { status: "running" });
    repaint();
    expect(html()).toContain("codicon-loading codicon-modifier-spin");
    flows.states.set(key, { status: "failed", durationMs: 1, message: "boom" });
    repaint();
    expect(html()).toContain("codicon-error");
    expect(html()).toContain("testing-iconFailed");
  });
  it("reports open and action failures", async () => {
    setFailureOutput({ error: mocks.logError, show: mocks.showOutput, appendLine: vi.fn() } as never);
    const { tree } = createTree(hostFor());
    resolve(tree);
    const page = tree.getChildren()[0];
    mocks.listener?.({ type: "open", id: page.id });
    await vi.waitFor(() => expect(mocks.show).toHaveBeenCalled());
    expect(mocks.error).not.toHaveBeenCalled();
    mocks.show.mockRejectedValueOnce(new Error("Unable to read file"));
    mocks.listener?.({ type: "open", id: page.id });
    await vi.waitFor(() =>
      expect(mocks.error).toHaveBeenCalledWith("Couldn't complete that page action. Try again.", "Details", "Save diagnostics"),
    );
    expect(mocks.logError).toHaveBeenCalledWith("Error: Unable to read file");
    mocks.error.mockClear();
    mocks.execute.mockRejectedValueOnce(new Error("Check failed"));
    mocks.listener?.({ type: "action", action: "checkPage", id: page.id });
    await vi.waitFor(() =>
      expect(mocks.error).toHaveBeenCalledWith("Couldn't complete that page action. Try again.", "Details", "Save diagnostics"),
    );
    expect(mocks.logError).toHaveBeenCalledWith("Error: Check failed");
  });
});
