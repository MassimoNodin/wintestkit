import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import vm from "node:vm";
import { describe, expect, it } from "vitest";
import { buildTestAppModel } from "../../src/settings/testAppModel";

/** The classes of the nodes a page scrolled to, in order. */
const scrolled: string[] = [];
class Node {
  id = "";
  className = "";
  dataset: Record<string, string> = {};
  children: Node[] = [];
  parentElement?: Node;
  get rows(): Node[] { return this.children; }
  get cells(): Node[] { return this.children; }
  get nextSibling(): Node | undefined { const siblings = this.parentElement?.children ?? []; return siblings[siblings.indexOf(this) + 1]; }
  insertBefore(node: Node, before?: Node) { if (node.parentElement) node.parentElement.children = node.parentElement.children.filter((child) => child !== node); node.parentElement = this; const index = before ? this.children.indexOf(before) : -1; this.children.splice(index < 0 ? this.children.length : index, 0, node); }
  get nextElementSibling() { return this.nextSibling; }
  before(node: Node) { this.parentElement?.insertBefore(node, this); }
  closest() { return this.parentElement; }
  contains(node?: Node): boolean { return node === this || this.children.some((child) => child.contains(node)); }
  scrollIntoView = () => { scrolled.push(this.className); };
  inert = false;
  disabled = false;
  hidden = false;
  open = false;
  value = "";
  textContent = "";
  src = "";
  alt = "";
  title = "";
  scrollTop = 0;
  offsetWidth = 0;
  offsetHeight = 0;
  clientWidth = 900;
  clientHeight = 220;
  scrollHeight = 0;
  naturalWidth = 0;
  naturalHeight = 0;
  rect?: { top: number; bottom: number; left: number; right: number };
  style: Record<string, unknown> & { values: Map<string, string>; setProperty: (name: string, value: string) => void } = {
    values: new Map<string, string>(),
    setProperty: (name: string, value: string) => { this.style.values.set(name, value); },
  };
  listeners: Record<string, () => void> = {};
  classList = {
    add: (...names: string[]) => {
      names.forEach((name) => this.classList.toggle(name, true));
    },
    remove: (...names: string[]) => {
      names.forEach((name) => this.classList.toggle(name, false));
    },
    contains: (name: string) => this.className.split(" ").includes(name),
    toggle: (name: string, enabled: boolean) => {
      const names = new Set(this.className.split(" ").filter(Boolean));
      if (enabled) names.add(name);
      else names.delete(name);
      this.className = [...names].join(" ");
    },
  };
  append(...nodes: (Node | string)[]) {
    for (const node of nodes) if (typeof node !== "string") this.insertBefore(node);
  }
  replaceChildren() {
    this.children = [];
    this.scrollTop = 0;
  }
  attributes: Record<string, string> = {};
  setAttribute(name: string, value: string) { this.attributes[name] = value; }
  addEventListener(type: string, callback: () => void) {
    this.listeners[type] = callback;
  }
  getBoundingClientRect() {
    return this.rect ?? {
      top: this.dataset.area ? 20 : 0,
      bottom: this.dataset.area ? 60 : 120,
      left: 0,
      right: 240,
    };
  }
  querySelectorAll(selector: string): Node[] {
    return this.children.flatMap((node) => [
      ...(selector === "[data-area]" && node.dataset.area ? [node] : []),
      ...node.querySelectorAll(selector),
    ]);
  }
  querySelector(selector: string): Node | undefined {
    return (
      this.children.find((node) =>
        node.classList.contains(selector.slice(1)),
      ) ??
      this.children.map((node) => node.querySelector(selector)).find(Boolean)
    );
  }
}

function client(file: "setup" | "spy", viewport: { width?: number; propertiesView?: boolean; state?: unknown } = {}) {
  const nodes = new Map<string, Node>();
  const element = (id: string) => {
    if (!nodes.has(id)) nodes.set(id, new Node());
    return nodes.get(id)!;
  };
  const body = new Node();
  if (viewport.propertiesView) body.className = "properties-view";
  const scroll = new Node(); scroll.append(element("property-groups"), element("managed-panel")); element("property-groups").append(element("wpf-uia-group"), element("wpf-uia-empty"));
  const filterRow = new Node(), filterBox = new Node(); filterBox.append(element("search")); filterRow.append(filterBox, new Node()); new Node().append(element("object-count"));
  let resize = () => {};
  let receive = (event: { data: unknown }) => {
    void event;
  };
  const posts: unknown[] = [];
  const captures = new Map<string, ((event: unknown) => void)[]>();
  const api = {
    state: viewport.state,
    getState() { return this.state; },
    setState(value: unknown) { this.state = value; },
    postMessage(message: unknown) { posts.push(message); },
  };
  vm.runInNewContext(
    readFileSync("media/" + file + "/" + file + ".js", "utf8"),
    {
      WtkTreeLabels: createRequire(import.meta.url)("../../media/spy/treeLabels.js"),
      document: {
        body,
        getElementById: element,
        createElement: () => new Node(),
        createElementNS: () => new Node(),
        addEventListener: (type: string, listener: (event: unknown) => void) => captures.set(type, [...(captures.get(type) ?? []), listener]),
      },
      window: {
        innerHeight: 320,
        innerWidth: viewport.width,
        vscodeApi: api,
        addEventListener: (type: string, callback: typeof receive) => {
          if (type === "message") receive = callback;
          if (type === "resize") resize = callback as unknown as typeof resize;
        },
        matchMedia: () => ({ matches: false, addEventListener() {} }),
        getComputedStyle: () => ({}),
      },
      acquireVsCodeApi: () => api,
      requestAnimationFrame: (callback: () => void) => callback(),
    },
  );
  const dispatch = (type: string, id: string, key?: string, tutorial = false) => {
    let prevented = false;
    let stopped = false;
    const event = {
      type, key,
      target: { closest: () => tutorial ? element("extra-tutorial") : undefined },
      preventDefault: () => { prevented = true; },
      stopImmediatePropagation: () => { stopped = true; },
    };
    for (const listener of captures.get(type) ?? []) {
      listener(event);
      if (stopped) break;
    }
    if (!stopped) element(id).listeners[type]?.();
    return { prevented, stopped };
  };
  return { api, body, element, posts, dispatch, resize: () => resize(), send: (data: unknown) => receive({ data }) };
}

const tour = {
  phase: "setup",
  step: "package",
  kind: "todo",
  title: "Install WinTestKit",
  text: "Install the package",
  lit: ["interpreter"],
  panel: false,
  buttons: [],
  canBack: true,
  canNext: false,
};
const stepRow = (step: string, label: string, state: string, extra: Record<string, unknown> = {}) => ({ step, label, state, buttons: [], ...extra });
const checklistTour = {
  phase: "setup",
  step: "app",
  kind: "todo",
  title: "Set up WinTestKit",
  text: "Which app do your tests drive?",
  lit: [],
  panel: false,
  buttons: [],
  canBack: false,
  canNext: false,
  checklist: {
    title: "Set up WinTestKit",
    note: "Nothing runs until you launch.",
    done: 4,
    total: 7,
    rows: [
      stepRow("interpreter", "Python", "done", { value: ".venv \u00b7 3.13.5" }),
      stepRow("package", "WinTestKit", "done", { value: "0.4.0" }),
      stepRow("machine", "This machine can run UI tests", "done"),
      stepRow("project", "Project", "done", { value: "demo" }),
      stepRow("app", "Application", "open", {
        text: "Which app do your tests drive?",
        buttons: [{ id: "browseApp", label: "Browse for .exe", primary: true }, { id: "pickRunningApp", label: "Pick a running app" }],
      }),
      stepRow("mode", "Testing tab runs", "waiting"),
      stepRow("launch", "First launch", "waiting"),
    ],
  },
};
const model = {
  kind: "app",
  tiles: [
    { id: "interpreter", title: "Python", codicon: "code" },
    { id: "app", title: "Application", codicon: "window" },
  ],
  tour: checklistTour,
};
/** Every node under `node` that has the class, in document order. */
const find = (node: Node, name: string): Node[] =>
  node.children.flatMap((child) => [...(child.classList.contains(name) ? [child] : []), ...find(child, name)]);
/** The checklist with some rows replaced by step. */
const withRows = (rows: Record<string, Record<string, unknown>>, extra: Record<string, unknown> = {}) => ({
  ...checklistTour,
  ...extra,
  checklist: {
    ...checklistTour.checklist,
    ...(extra.checklist as object | undefined),
    rows: checklistTour.checklist.rows.map((row) => (rows[row.step] ? { ...row, ...rows[row.step] } : row)),
  },
});

describe("the page before WinTestKit is enabled", () => {
  it("has the logo, one button, the projects and what WinTestKit does", () => {
    const page = client("setup");
    const icon = "data:image/png;base64,AA==";
    const project = { name: "orders", folder: "apps/orders", app: "Orders", appSource: "Orders.exe", pages: 3, flows: 0, tests: 1 };
    const found = { folders: ["work"], projects: [project, { ...project, name: "stock", appSource: undefined }] };
    page.send({ type: "model", model: buildTestAppModel({ enabled: false, trusted: true, found, projectIcons: { "Orders.exe": icon } }) });
    const card = page.element("card");
    expect(find(card, "welcome-head")[0].children[0].children).toHaveLength(10);
    const cards = find(card, "welcome-card");
    expect(cards.map((node) => find(node, "tile-title")[0].textContent)).toEqual(["orders", "stock"]);
    expect(find(cards[0], "tile-icon")[0].children[0].src).toBe(icon);
    expect(find(cards[1], "codicon-window")).toHaveLength(1);
    expect(find(cards[0], "welcome-count").map((node) => node.children[1].textContent)).toEqual(["3 page files", "1 test file"]);
    expect(find(card, "welcome-feature")).toHaveLength(3);
    expect(find(card, "tile")).toHaveLength(0);
    find(card, "welcome-enable")[0].listeners.click();
    expect(page.posts).toContainEqual({ type: "tile", id: "enable" });
    expect(page.element("pages").hidden).toBe(true);
  });
  it("shows that it is looking while the folders are read", () => {
    const page = client("setup");
    page.send({ type: "model", model: buildTestAppModel({ enabled: false, trusted: true }) });
    expect(find(page.element("card"), "welcome-reading")[0].children[1].textContent).toBe("Looking for projects\u2026");
    expect(find(page.element("card"), "welcome-card")).toHaveLength(0);
  });
});

describe("introduction clients", () => {
  it("blocks each pointer, key and edit event outside the Spy tutorial without disabling the controls", () => {
    for (const type of ["click", "dblclick", "auxclick", "pointerdown", "pointerup", "keydown", "beforeinput", "input", "change", "contextmenu", "dragstart", "drop"]) {
      const spy = client("spy");
      const tutorial = { ...tour, phase: "extras", step: "spyPick", spyTarget: "pick" };
      spy.send({ type: "tour", dim: false, spyLit: true, tutorial });
      expect(spy.dispatch(type, "pick", "Enter"), type).toEqual({ prevented: true, stopped: true });
      expect(spy.element("pick").disabled, type).toBe(false);
      expect(spy.body.inert, type).toBe(false);
      expect(spy.element("pick").classList.contains("tutorial-spotlight"), type).toBe(true);
      expect(spy.dispatch(type, "", "Enter", true), type).toEqual({ prevented: false, stopped: false });
      spy.send({ type: "tour", dim: false, spyLit: false });
      expect(spy.dispatch(type, "", "Enter"), type).toEqual({ prevented: false, stopped: false });
    }
  });
  it("preserves hover, scrolling, and focus navigation in the read-only Spy tutorial", () => {
    const spy = client("spy");
    spy.send({ type: "tour", dim: false, spyLit: true, tutorial: { ...tour, phase: "extras" } });
    for (const type of ["mouseover", "pointerover", "mousemove", "wheel"])
      expect(spy.dispatch(type, "")).toEqual({ prevented: false, stopped: false });
    for (const key of ["Tab", "PageUp", "PageDown"])
      expect(spy.dispatch("keydown", "", key)).toEqual({ prevented: false, stopped: false });
    const before = spy.posts.length;
    spy.element("refresh").listeners.click();
    expect(spy.posts).toHaveLength(before);
    spy.send({ type: "tour", dim: false, spyLit: false });
    spy.dispatch("click", "refresh");
    expect(spy.posts.at(-1)).toEqual({ type: "refresh" });
  });
  it("hands the tutorial off from the sidebar to the Spy panel", () => {
    const sidebar = client("setup");
    const tutorial = { ...tour, step: "spy", phase: "extras", title: "Meet Spy", text: "Explore its features." };
    sidebar.send({ type: "model", model: { ...model, tour: tutorial } });
    const guide = sidebar.element("setup-guide");
    expect(guide.querySelector(".tutorial-handoff-arrow")?.textContent).toBe("↘");
    expect(guide.querySelector(".callout-title")?.textContent).toBe("Continue in WinTestKit Spy below");
    expect(sidebar.element("card").querySelectorAll("[data-area]").every((node) => !node.inert)).toBe(true);
    guide.querySelector(".secondary")?.listeners.click();
    expect(sidebar.posts.at(-1)).toEqual({ type: "tour", action: "openSpy" });
    const spy = client("spy");
    spy.send({ type: "tour", dim: false, spyLit: true, tutorial });
    expect(spy.element("extra-tutorial").hidden).toBe(false);
    expect(spy.element("extra-tutorial-body").querySelector(".tutorial-title")?.textContent).toBe("Meet Spy");
    expect(spy.element("extra-tutorial-body").querySelector(".tutorial-cancel")).toBeUndefined();
    expect(spy.element("extra-tutorial-body").querySelector(".tutorial-skip")).toBeUndefined();
    spy.send({ type: "tour", dim: false, spyLit: false });
    expect(spy.element("extra-tutorial").hidden).toBe(true);
  });

  it("keeps all three pick controls sharp and restores them on the next step", () => {
    const spy = client("spy");
    const tutorial = { ...tour, phase: "extras", step: "spyPick", spyTarget: "pick" };
    spy.send({ type: "tour", dim: false, spyLit: true, tutorial });
    for (const id of ["pick", "refresh", "collapse"]) {
      expect(spy.element(id).classList.contains("tutorial-spotlight")).toBe(true);
      expect(spy.dispatch("click", id)).toEqual({ prevented: true, stopped: true });
    }
    expect(spy.element("other-apps").classList.contains("tutorial-spotlight")).toBe(false);
    spy.send({ type: "tour", dim: false, spyLit: true, tutorial: { ...tutorial, step: "spyBrowse", spyTarget: "tree-pane" } });
    for (const id of ["pick", "refresh", "collapse"])
      expect(spy.element(id).classList.contains("tutorial-spotlight")).toBe(false);
  });

  it("renders WPF identity and managed groups before a collapsed UIA peer", () => {
    const fixture = client("spy");
    const info = { name: "Save", controlType: "Button" };
    const properties = { source: "wpf", info, properties: { ClrFullClassName: "Demo.Button", "x:Name": "Save", AutomationId: "save", Name: "Save", ControlType: "Button" }, ancestors: [], uiaMapped: true, uia: { properties: { Name: "Peer" } } };
    fixture.send({ type: "managedPanel", sequence: 1, visible: true, state: "ready", object: { type: { fullName: "Demo.Button", assemblyName: "Demo", baseTypes: [] } }, rows: [] });
    fixture.send({ type: "selected", nodeId: "wpf", properties });
    expect(fixture.element("wpf-section").hidden).toBe(false);
    expect(fixture.element("wpf-properties").children.map((row) => row.cells[0].textContent)).toEqual(["ClrFullClassName", "x:Name"]);
    expect(fixture.element("property-groups").children.indexOf(fixture.element("managed-panel"))).toBeLessThan(fixture.element("property-groups").children.indexOf(fixture.element("wpf-uia-group")));
    expect(fixture.element("managed-groups").children.every((group) => group.open)).toBe(true);
    expect(fixture.element("wpf-uia-group").hidden).toBe(false);
    expect(fixture.element("wpf-uia-group").open).toBe(false);
    fixture.send({ type: "selected", nodeId: "other", properties: { ...properties, uiaMapped: false } });
    expect(fixture.element("wpf-uia-group").hidden).toBe(true);
    expect(fixture.element("wpf-section").hidden).toBe(false);
    fixture.send({ type: "selected", nodeId: "uia", properties: { info, properties: {}, ancestors: [] } });
    expect(fixture.element("wpf-section").hidden).toBe(true);
    expect(fixture.element("uia-automation-group").hidden).toBe(false);
    expect(fixture.element("managed-panel").parentElement).toBe(fixture.element("property-groups").parentElement);
  });
  it("highlights the selection summary and Highlight without lighting Properties", () => {
    const spy = client("spy");
    spy.send({ type: "selected", nodeId: "pane", properties: { info: { name: "VS Code", controlType: "Pane" }, properties: {} } });
    spy.send({ type: "tour", dim: false, spyLit: true, tutorial: { ...tour, phase: "extras", step: "spySelection", spyTarget: "selection-summary" } });
    for (const id of ["selection-summary", "highlight"])
      expect(spy.element(id).classList.contains("tutorial-spotlight")).toBe(true);
    expect(spy.element("properties-pane").classList.contains("tutorial-spotlight")).toBe(false);
    spy.send({ type: "tour", dim: false, spyLit: false });
    for (const id of ["selection-summary", "highlight"])
      expect(spy.element(id).classList.contains("tutorial-spotlight")).toBe(false);
  });

  it("outlines the visible definitions scroll area rather than its clipped contents", () => {
    const spy = client("spy", { width: 900 });
    spy.send({ type: "selected", nodeId: "pane", properties: { info: { name: "VS Code", controlType: "Pane" }, properties: {} } });
    spy.element("definitions-pane").rect = { top: 100, bottom: 170, left: 16, right: 351 };
    spy.element("definitions-group").rect = { top: 100, bottom: 184, left: 16, right: 341 };
    const guide = spy.element("extra-tutorial");
    guide.offsetWidth = 320;
    guide.offsetHeight = 150;
    spy.send({ type: "tour", dim: false, spyLit: true, tutorial: { ...tour, phase: "extras", step: "spyDefinitions", spyTarget: "definitions-group" } });
    expect(spy.element("definitions-pane").classList.contains("tutorial-spotlight")).toBe(true);
    expect(spy.element("definitions-group").classList.contains("tutorial-spotlight")).toBe(false);
    expect(spy.element("locator-panel").classList.contains("tutorial-spotlight")).toBe(false);
    expect([guide.dataset.side, guide.style.left, guide.style.top]).toEqual(["right", "363px", "60px"]);
    spy.send({ type: "tour", dim: false, spyLit: false });
    expect(spy.element("definitions-pane").classList.contains("tutorial-spotlight")).toBe(false);
  });

  it("unfolds the definitions for the card that is about them", () => {
    const spy = client("spy");
    spy.send({ type: "selected", nodeId: "save", properties: { info: { name: "Save", controlType: "Button" }, properties: {} } });
    spy.send({ type: "definitions", nodeId: "save", state: "ready", definitions: [], errors: [], pageCount: 1, appRunning: true });
    expect(spy.element("definitions-pane").hidden).toBe(true);
    spy.send({ type: "tour", dim: false, spyLit: true, tutorial: { ...tour, phase: "extras", step: "spyDefinitions", spyTarget: "definitions-group" } });
    expect(spy.element("definitions-pane").hidden).toBe(false);
    expect(spy.element("definitions-pane").classList.contains("tutorial-spotlight")).toBe(true);
  });

  it("draws the Testing view's beaker SVG where the text names it", () => {
    const spy = client("spy");
    spy.send({ type: "tour", dim: false, spyLit: true, tutorial: { ...tour, phase: "extras", step: "test", text: "Open the Testing tab ($(beaker)) now." } });
    const icon = spy.element("extra-tutorial-body").querySelector(".tutorial-icon") as unknown as { innerHTML: string };
    expect(icon.innerHTML).toContain('<svg width="16" height="16" viewBox="0 0 16 16"');
    expect(icon.innerHTML).toContain("M12 0.998993C12.276");
    expect(icon.innerHTML).not.toContain("$(beaker)");
  });

  it("falls back to the inspector when definitions are hidden", () => {
    const spy = client("spy");
    spy.element("definitions-group").hidden = true;
    spy.send({ type: "tour", dim: false, spyLit: true, tutorial: { ...tour, phase: "extras", step: "spyDefinitions", spyTarget: "definitions-group" } });
    expect(spy.element("details").classList.contains("tutorial-spotlight")).toBe(true);
    expect(spy.element("definitions-pane").classList.contains("tutorial-spotlight")).toBe(false);
  });

  it("spotlights the selected object instead of a Properties pane Spy does not show", () => {
    const spy = client("spy");
    spy.element("details").clientWidth = 560;
    (spy.element("properties-pane") as unknown as { getClientRects: () => unknown[] }).getClientRects = () => [];
    spy.send({ type: "tour", dim: false, spyLit: true, tutorial: { ...tour, phase: "extras", step: "spyProperties", spyTarget: "properties-pane" } });
    expect(spy.element("details").classList.contains("tutorial-spotlight")).toBe(true);
    expect(spy.element("properties-pane").classList.contains("tutorial-spotlight")).toBe(false);
    // The section reflows with a container query; the tutorial no longer restacks it.
    expect(spy.element("details").classList.contains("inspector-narrow")).toBe(false);
  });

  it("moves the feature spotlight and keeps tutorial navigation working", () => {
    const spy = client("spy");
    const tutorial = { ...tour, phase: "extras", step: "spyPick", spyTarget: "pick", buttons: [{ id: "next", label: "Next" }] };
    spy.send({ type: "tour", dim: false, spyLit: true, tutorial });
    expect(spy.element("pick").classList.contains("tutorial-spotlight")).toBe(true);
    spy.element("extra-tutorial-body").scrollTop = 35;
    spy.send({ type: "tour", dim: false, spyLit: true, tutorial });
    expect(spy.element("extra-tutorial-body").scrollTop).toBe(35);
    const actions = spy.element("extra-tutorial-body").querySelector(".tutorial-actions")!;
    actions.children[0].listeners.click();
    expect(spy.posts.at(-1)).toEqual({ type: "tour", action: "back" });
    actions.children[1].listeners.click();
    expect(spy.posts.at(-1)).toEqual({ type: "tour", action: "next" });
    spy.send({ type: "tour", dim: false, spyLit: true, tutorial: { ...tutorial, step: "spyBrowse", spyTarget: "tree-pane" } });
    expect(spy.element("extra-tutorial-body").scrollTop).toBe(0);
    expect(spy.element("pick").classList.contains("tutorial-spotlight")).toBe(false);
    expect(spy.element("tree-pane").classList.contains("tutorial-spotlight")).toBe(true);
    spy.element("locator-panel").hidden = true;
    spy.send({ type: "tour", dim: false, spyLit: true, tutorial: { ...tutorial, step: "spyLocators", spyTarget: "locator-panel" } });
    expect(spy.element("tree-pane").classList.contains("tutorial-spotlight")).toBe(false);
    expect(spy.element("details").classList.contains("tutorial-spotlight")).toBe(true);
    spy.send({ type: "tour", dim: false, spyLit: false });
    expect(spy.element("details").classList.contains("tutorial-spotlight")).toBe(false);
  });

  it("shows and clears definitions and the separate property section together", () => {
    const spy = client("spy");
    expect(spy.element("property-groups").hidden).toBe(true);
    expect(spy.element("definitions-group").hidden).toBe(true);
    expect(spy.element("details-empty").hidden).toBe(false);
    spy.send({ type: "selected", nodeId: "pane", properties: { info: { name: "VS Code", controlType: "Pane" }, properties: {} } });
    expect(spy.element("property-groups").hidden).toBe(false);
    expect(spy.element("definitions-group").hidden).toBe(false);
    expect(spy.element("details-empty").hidden).toBe(true);
    expect(spy.element("properties").children.length).toBeGreaterThan(0);
    spy.send({ type: "roots", nodes: [] });
    expect(spy.element("property-groups").hidden).toBe(true);
    expect(spy.element("definitions-group").hidden).toBe(true);
    expect(spy.element("details-empty").hidden).toBe(false);
  });

  describe("Spy tutorial card", () => {
    const tutorial = { ...tour, phase: "extras", buttons: [{ id: "next", label: "Next" }] };
    function open(step: string, spyTarget?: string) {
      const spy = client("spy", { width: 900 });
      const guide = spy.element("extra-tutorial");
      guide.offsetWidth = 320;
      guide.offsetHeight = 150;
      spy.element("pick").rect = { top: 8, bottom: 36, left: 10, right: 120 };
      spy.element("tree-pane").rect = { top: 50, bottom: 320, left: 10, right: 400 };
      spy.element("details").rect = { top: 50, bottom: 320, left: 480, right: 890 };
      spy.element("properties-pane").rect = { top: 50, bottom: 320, left: 480, right: 890 };
      spy.send({ type: "tour", dim: false, spyLit: true, tutorial: { ...tutorial, step, spyTarget } });
      return { spy, guide };
    }
    const at = (guide: Node) => [guide.dataset.side, guide.style.left, guide.style.top];
    it("sits below a control at the top and points at it", () => {
      const { spy, guide } = open("spyPick", "pick");
      expect(at(guide)).toEqual(["bottom", "8px", "48px"]);
      expect(guide.style.values.get("--arrow-x")).toBe("57px");
      expect(spy.element("tutorial-scrim").hidden).toBe(false);
    });
    it("moves beside a part too tall to sit below, on the side with room", () => {
      const tree = open("spyBrowse", "tree-pane");
      expect(at(tree.guide)).toEqual(["right", "412px", "110px"]);
      expect(tree.guide.style.values.get("--arrow-y")).toBe("75px");
      const details = open("spyProperties", "properties-pane");
      expect(at(details.guide)).toEqual(["left", "148px", "110px"]);
      expect(details.spy.element("properties-pane").classList.contains("tutorial-spotlight")).toBe(true);
    });
    it("blurs the background of the centered introduction without a spotlight", () => {
      const { spy, guide } = open("spy");
      expect(at(guide)).toEqual([undefined, "290px", "85px"]);
      expect(spy.element("tutorial-scrim").hidden).toBe(false);
      expect(readFileSync("media/spy/spy.css", "utf8")).toContain("backdrop-filter: blur(3px)");
    });
    it("omits skip and cancel controls from the tutorial card", () => {
      const { spy } = open("spy");
      const body = spy.element("extra-tutorial-body");
      expect(body.querySelector(".tutorial-foot")).toBeUndefined();
      expect(body.querySelector(".tutorial-skip")).toBeUndefined();
      expect(body.querySelector(".tutorial-cancel")).toBeUndefined();
      expect(body.querySelector(".tutorial-actions")).toBeDefined();
    });
    it("takes the dulling away with the card", () => {
      const { spy } = open("spyBrowse", "tree-pane");
      spy.send({ type: "tour", dim: false, spyLit: false });
      expect(spy.element("tutorial-scrim").hidden).toBe(true);
      expect(spy.element("tree-pane").classList.contains("tutorial-spotlight")).toBe(false);
    });
  });

  it("draws one card: the title, how many steps are done, and a row for each step", () => {
    const page = client("setup");
    page.send({ type: "model", model });
    const guide = page.element("setup-guide");
    expect(find(guide, "checklist-title")[0].textContent).toBe("Set up WinTestKit");
    expect(find(guide, "checklist-count")[0].textContent).toBe("4 of 7");
    const rows = find(guide, "check-row");
    expect(rows.map((row) => row.dataset.state)).toEqual(["done", "done", "done", "done", "open", "waiting", "waiting"]);
    expect(rows.map((row) => find(row, "check-label")[0].textContent)).toEqual([
      "Python", "WinTestKit", "This machine can run UI tests", "Project", "Application", "Testing tab runs", "First launch",
    ]);
    expect(rows.map((row) => find(row, "check-mark")[0].classList.contains("codicon-check")))
      .toEqual([true, true, true, true, false, false, false]);
    expect(find(rows[5], "check-mark")[0].classList.contains("codicon-circle-large-outline")).toBe(true);
    expect(find(rows[0], "check-value")[0].textContent).toBe(".venv \u00b7 3.13.5");
    expect(find(rows[2], "check-value")).toEqual([]);
    expect(find(guide, "checklist-note")[0].textContent).toBe("Nothing runs until you launch.");
  });

  it("leaves the note out when the checklist has none", () => {
    const page = client("setup");
    page.send({ type: "model", model: { ...model, tour: { ...checklistTour, checklist: { ...checklistTour.checklist, note: undefined } } } });
    expect(find(page.element("setup-guide"), "checklist-foot")).toHaveLength(1);
    expect(find(page.element("setup-guide"), "checklist-note")).toEqual([]);
  });

  it("gives only the first step not done its explanation and buttons", () => {
    const page = client("setup");
    page.send({ type: "model", model });
    const rows = find(page.element("setup-guide"), "check-row");
    expect(rows.map((row) => find(row, "check-body").length)).toEqual([0, 0, 0, 0, 1, 0, 0]);
    expect(find(rows[4], "check-text")[0].textContent).toBe("Which app do your tests drive?");
    const buttons = find(rows[4], "check-actions")[0].children;
    expect(buttons.map((button) => [button.textContent, button.className])).toEqual([
      ["Browse for .exe", "primary"], ["Pick a running app", "secondary"],
    ]);
    buttons[1].listeners.click();
    expect(page.posts.at(-1)).toEqual({ type: "tour", action: "pickRunningApp" });
    buttons[0].listeners.click();
    expect(page.posts.at(-1)).toEqual({ type: "tour", action: "browseApp" });
  });

  it("shows a setup problem as its title, message, buttons and a Details fold, like the strip", () => {
    const page = client("setup");
    const problem = {
      actions: [{ id: "installPackage", label: "Install WinTestKit" }, { id: "interpreter", label: "Choose Python" }],
      details: ["Installed: wintestkit is not installed", "Interpreter: C:/py/python.exe"],
    };
    page.send({ type: "model", model: { ...model, tour: withRows({ package: { state: "open", title: "Install WinTestKit", text: ".venv doesn't have WinTestKit yet.", problem } }) } });
    const row = find(page.element("setup-guide"), "check-row")[1];
    expect(find(row, "check-title")[0].textContent).toBe("Install WinTestKit");
    expect(find(row, "check-text")[0].textContent).toBe(".venv doesn't have WinTestKit yet.");
    const buttons = find(row, "check-actions")[0].children;
    expect(buttons.map((button) => [button.textContent, button.className])).toEqual([["Install WinTestKit", "primary"], ["Choose Python", "secondary"]]);
    buttons[0].listeners.click();
    expect(page.posts.at(-1)).toEqual({ type: "tile", id: "installPackage" });
    buttons[1].listeners.click();
    expect(page.posts.at(-1)).toEqual({ type: "tile", id: "interpreter" });
    const details = find(row, "check-details")[0];
    expect(details.children[0].textContent).toBe("Details");
    expect(find(details, "check-detail-line").map((line) => line.textContent)).toEqual(problem.details);
    expect(find(page.element("setup-guide"), "check-details")).toHaveLength(1);
  });

  it("puts where a setting comes from under the sentence, and a step that stopped working in red", () => {
    const page = client("setup");
    page.send({ type: "model", model: { ...model, tour: withRows({ app: { state: "done", text: undefined, buttons: [] }, mode: {
      state: "open", text: "Start a fresh copy of notepad for each test.", note: "Set in wintestkit.yaml.",
      buttons: [{ id: "confirmMode", label: "Continue", primary: true }, { id: "modeAttach", label: "Use the running app instead" }],
    } }) } });
    const mode = find(page.element("setup-guide"), "check-row")[5];
    expect(find(mode, "check-note")[0].textContent).toBe("Set in wintestkit.yaml.");
    expect(find(mode, "check-actions")[0].children.map((button) => button.textContent)).toEqual(["Continue", "Use the running app instead"]);
    find(mode, "check-actions")[0].children[0].listeners.click();
    expect(page.posts.at(-1)).toEqual({ type: "tour", action: "confirmMode" });
    page.send({ type: "model", model: { ...model, tour: withRows({ app: { attention: true, text: "The app can't be found." } }, { kind: "attention" }) } });
    const guide = page.element("setup-guide");
    expect(find(guide, "check-row")[4].dataset.state).toBe("attention");
    expect(find(find(guide, "check-row")[4], "check-mark")[0].classList.contains("codicon-warning")).toBe(true);
    expect(find(guide, "checklist")[0]?.dataset.kind ?? guide.children[0].dataset.kind).toBe("attention");
  });

  it("ends on the last row: You're set up, 7 of 7, and the three next steps", () => {
    const page = client("setup");
    const done = checklistTour.checklist.rows.map((row) => ({ ...row, state: "done", text: undefined, buttons: [] }));
    done[6] = {
      ...done[6], label: "You're set up", value: "7 of 7", text: "notepad is running. What next?",
      buttons: [
        { id: "inspectApp", label: "Inspect the app", primary: true },
        { id: "openTests", label: "Open tests" },
        { id: "close", label: "Hide guide" },
      ],
    } as never;
    page.send({ type: "model", model: { ...model, tour: { ...checklistTour, step: "complete", kind: "done", checklist: { ...checklistTour.checklist, done: 7, rows: done } } } });
    const guide = page.element("setup-guide");
    expect(find(guide, "checklist-count")[0].textContent).toBe("7 of 7");
    const last = find(guide, "check-row")[6];
    expect(find(last, "check-label")[0].textContent).toBe("You're set up");
    expect(find(last, "check-value")[0].textContent).toBe("7 of 7");
    expect(find(last, "check-text")[0].textContent).toBe("notepad is running. What next?");
    const buttons = find(last, "check-actions")[0].children;
    expect(buttons.map((button) => button.textContent)).toEqual(["Inspect the app", "Open tests", "Hide guide"]);
    buttons.forEach((button) => button.listeners.click());
    expect(page.posts.slice(-3)).toEqual([
      { type: "tour", action: "inspectApp" }, { type: "tour", action: "openTests" }, { type: "tour", action: "close" },
    ]);
    expect(find(guide, "checklist-skip")).toEqual([]);
  });

  it("keeps Skip setup available while setup is open", () => {
    const page = client("setup");
    page.send({ type: "model", model });
    const skip = find(page.element("setup-guide"), "checklist-skip")[0];
    expect(skip.textContent).toBe("Skip setup");
    skip.listeners.click();
    expect(page.posts.at(-1)).toEqual({ type: "tour", action: "skip" });
    expect(find(page.element("setup-guide"), "danger")).toEqual([]);
  });

  it("shows application controls only after project creation, without unrelated package extras", () => {
    const page = client("setup");
    const input = {
      trusted: true,
      interpreter: {
        name: "Python", version: "3.14.7", path: "C:/python.exe",
        strip: {
          state: "missing" as const, text: "WinTestKit isn't installed",
          action: { id: "installPackage" as const, label: "Install WinTestKit" },
        },
      },
      tour: { ...checklistTour, step: "project" as const, phase: "setup" as const, kind: "todo" as const },
    };
    const showProject = () => page.send({ type: "model", model: buildTestAppModel(input as never) });
    showProject();
    const card = page.element("card");
    expect(card.querySelectorAll("[data-area]").map((node) => node.dataset.area)).toEqual(["interpreter", "package"]);
    expect(card.querySelector(".tile-title")?.textContent).toBe("Python");
    expect(card.querySelector(".tile-subtitle")?.textContent).toBe("Python 3.14.7");
    expect(card.querySelector(".strip-text")?.textContent).toBe("WinTestKit isn't installed");
    // The fix is on the Python tile, except at the package step: there the checklist's card has it.
    expect(card.querySelector(".strip-action")?.textContent).toBe("Install WinTestKit");
    expect(page.element("pages").hidden).toBe(true);
    page.send({ type: "model", model: buildTestAppModel({ ...input, tour: { ...input.tour, step: "package" as const } } as never) });
    expect(card.querySelector(".strip-action")).toBeUndefined();
    page.send({ type: "model", model: buildTestAppModel({ ...input, project: { name: "demo" }, tour: { ...input.tour, step: "app" as const } } as never) });
    expect(card.querySelectorAll("[data-area]").map((node) => node.dataset.area)).toEqual(["interpreter", "package", "app", "mode", "launch"]);
    expect(card.querySelector(".strip-action")?.textContent).toBe("Install WinTestKit");
  });

  it("immediately spins the Initialize project button and prevents repeated clicks", () => {
    const page = client("setup");
    const init = { id: "initProject", label: "Initialize project", primary: true };
    const projectTour = withRows({ project: { state: "open", text: "Create the test project.", buttons: [init] } }, { step: "project" });
    page.send({ type: "model", model: { ...model, tiles: [], tour: projectTour } });
    const button = find(page.element("setup-guide"), "check-actions")[0].children[0];
    button.listeners.click();
    expect(button.textContent).toBe("Initializing project\u2026");
    expect(button).toMatchObject({ disabled: true });
    expect(button.querySelector(".codicon-loading")?.classList.contains("codicon-modifier-spin")).toBe(true);
    button.listeners.click();
    expect(page.posts).toEqual([{ type: "ready" }, { type: "tour", action: "initProject" }]);
    const busy = withRows({ project: { state: "open", buttons: [{ ...init, label: "Initializing project\u2026", disabled: true, busy: true }] } }, { step: "project" });
    page.send({ type: "model", model: { ...model, tiles: [], tour: busy } });
    const spinning = find(page.element("setup-guide"), "check-actions")[0].children[0];
    expect(spinning).toMatchObject({ disabled: true });
    expect(spinning.querySelector(".codicon-loading")?.classList.contains("codicon-modifier-spin")).toBe(true);
    page.send({ type: "model", model: { ...model, tiles: [], tour: projectTour } });
    expect(find(page.element("setup-guide"), "check-actions")[0].children[0]).toMatchObject({ disabled: false });
  });
  it("has no package source dropdown in the grid: the development controls are in the Python tile's menu", () => {
    const page = client("setup");
    const strip = { state: "missing", text: "not installed" };
    page.send({ type: "model", model: { ...model, tiles: [{ ...model.tiles[0], strip }] } });
    expect(page.element("card").querySelector(".package-source-select")).toBeUndefined();
    expect(page.element("card").querySelector(".tile-menu")).toBeUndefined();
    const python = buildTestAppModel({
      trusted: true,
      interpreter: { name: "Python", path: "C:/python.exe", strip: { state: "ok", text: "wintestkit 0.1.1" }, devPackages: { source: "remote" } },
      tour: checklistTour as never,
    }).tiles[0];
    page.send({ type: "model", model: { ...model, tiles: [python] } });
    expect(page.element("card").querySelector(".package-source-select")).toBeUndefined();
    expect(page.element("card").querySelector(".strip-action")).toBeUndefined();
    const menu = page.element("card").querySelector(".tile-menu")!;
    expect(menu.title).toBe("Python actions");
    menu.listeners.click();
    expect(page.posts.at(-1)).toEqual({ type: "tile", id: "pythonMenu" });
  });
  it("gives the app tile a real menu button with a tooltip, beside the tile and not inside it", () => {
    const page = client("setup");
    const app = buildTestAppModel({
      project: { name: "demo" }, trusted: true, config: { "app.process": "calc.exe", launch: "attach" },
      state: { running: true, pids: [5] },
    });
    page.send({ type: "model", model: { ...app, tour: undefined } });
    const card = page.element("card");
    expect(card.querySelectorAll("[data-area]").map((node) => node.dataset.area)).toEqual(["interpreter", "app", "mode"]);
    const [group] = find(card, "has-menu");
    expect(group.children.map((node) => node.className.split(" ")[0])).toEqual(["tile", "tile-menu"]);
    const menu = find(card, "tile-menu")[0];
    expect(menu.title).toBe("App actions");
    expect(find(menu, "codicon-menu")).toHaveLength(1);
    expect(find(find(card, "tile")[0], "tile-menu")).toEqual([]);
    // One menu icon per tile: the button takes the decorative icon's place.
    expect(find(group, "tile-chevron")).toEqual([]);
    expect(find(card, "tile-chevron")).toHaveLength(2);
    // The running word is drawn in the passed colour; the mode shows its label above its value.
    expect(find(card, "tile-subtitle").find((node) => node.textContent === "\u25cf Running")?.dataset.tone).toBe("ok");
    const overline = find(card, "tile-overline")[0];
    expect(overline.textContent).toBe("Testing tab runs");
    expect(overline.parentElement!.children.map((node) => [node.className, node.textContent])).toEqual([
      ["tile-overline", "Testing tab runs"],
      ["tile-title", "Use the running app"],
    ]);
    menu.listeners.click();
    expect(page.posts.at(-1)).toEqual({ type: "tile", id: "appMenu" });
    // Pressing the tile itself still chooses the app.
    group.children[0].listeners.click();
    expect(page.posts.at(-1)).toEqual({ type: "tile", id: "app" });
  });
  it("shows the app that is not running with Start as the main button and Refresh as the other", () => {
    const page = client("setup");
    const waiting = buildTestAppModel({
      project: { name: "demo" }, trusted: true,
      config: { "app.process": "calc.exe", "app.path": "C:/Apps/calc.exe", launch: "attach" },
      state: { running: false },
    });
    page.send({ type: "model", model: { ...waiting, tour: undefined } });
    // The app actions stay in reach while the app is not running, without a Close entry.
    expect(find(page.element("card"), "tile-menu")).toHaveLength(1);
    expect(find(page.element("card"), "tile-subtitle").find((node) => node.textContent === "Not running")?.dataset.tone).toBeUndefined();
    const notices = page.element("target-notices");
    expect(find(notices, "hint-text")[0].textContent).toBe("calc isn't running. Start it to run tests.");
    const buttons = find(notices, "hint-actions")[0].children;
    expect(buttons.map((button) => [button.className, button.textContent])).toEqual([
      ["primary", "Start calc"],
      ["secondary", "Refresh"],
    ]);
    buttons[0].listeners.click();
    expect(page.posts.at(-1)).toEqual({ type: "tile", id: "launch" });
  });
  it("has a checkbox with the Windows shield on Launch, and only a grey shield that restarts VS Code while it isn't administrator", () => {
    const page = client("setup");
    const shieldIcon = "data:image/png;base64,QUJD";
    const show = (elevated: boolean, administrator: boolean, icon?: string) => page.send({ type: "model", model: buildTestAppModel({
      project: { name: "demo" }, trusted: true, config: { "app.path": "C:/Apps/calc.exe" }, state: { running: false, elevated }, administrator, shieldIcon: icon,
    }) });
    const toggle = () => find(page.element("card"), "administrator-toggle")[0];
    const looks = () => [toggle().title, toggle().dataset.available, toggle().attributes["aria-checked"], find(toggle(), "codicon-check").length, find(toggle(), "administrator-restart").length];
    show(false, true);
    expect(looks()).toEqual(["Needs VS Code as administrator. Click to restart it.", "false", undefined, 0, 1]);
    expect(find(toggle(), "administrator-box")).toHaveLength(0);
    expect(find(toggle(), "codicon-shield")).toHaveLength(1);
    toggle().listeners.click();
    expect(page.posts.at(-1)).toEqual({ type: "tile", id: "administrator" });
    show(true, true, shieldIcon);
    expect(looks()).toEqual(["Run calc as administrator", "true", "true", 1, 0]);
    expect((find(toggle(), "administrator-shield")[0] as unknown as { src: string }).src).toBe(shieldIcon);
    expect(find(page.element("card"), "tile-subtitle").map((node) => node.textContent)).toContain("as administrator");
    show(true, false, shieldIcon);
    expect(looks()).toEqual(["Run calc as administrator", "true", "false", 0, 0]);
  });
  it.each([[false], [true]])("shows the shield after the name of an app that runs as administrator (folded: %s)", (targetFolded) => {
    const page = client("setup", { state: { targetFolded } });
    const show = (appElevated: boolean) => page.send({ type: "model", model: buildTestAppModel({
      project: { name: "demo" }, trusted: true, config: { "app.path": "C:/Apps/calc.exe" }, state: { running: true, pids: [5], elevated: true, appElevated },
    }) });
    show(true);
    expect(find(page.element("card"), "administrator-shield").map((node) => node.title).filter(Boolean)).toEqual(["calc runs as administrator."]);
    show(false);
    expect(find(page.element("card"), "administrator-shield").filter((node) => node.title)).toEqual([]);
  });
  describe("folded Test Target", () => {
    const folded = { state: { targetFolded: true } };
    const build = (extra: Record<string, unknown> = {}, config: Record<string, unknown> = {}, strip: Record<string, unknown> = { state: "ok", text: "wintestkit 0.4.0" }) =>
      buildTestAppModel({
        project: { name: "demo" }, trusted: true,
        interpreter: { name: "Python314", version: "3.14.2", path: "C:/python.exe", strip: strip as never },
        config: { "app.path": "C:/Apps/calc.exe", "app.companions": ["One.exe", "Two.exe"], launch: "per-test", ...config },
        state: { running: true, pids: [5], companions: [{ process: "One.exe", pids: [6] }] },
        ...extra,
      });
    const areas = (page: ReturnType<typeof client>) =>
      page.element("card").querySelectorAll("[data-area]").map((node) => node.dataset.area);
    const texts = (page: ReturnType<typeof client>, name: string) =>
      find(page.element("card"), name).map((node) => node.textContent);

    it("folds and unfolds with the button on the divider, and remembers it beside the page's other state", () => {
      const page = client("setup", { state: { capturePreviewOpen: true } });
      page.send({ type: "model", model: build() });
      expect(page.element("target-fold").hidden).toBe(false);
      expect(find(page.element("card"), "folded")).toHaveLength(0);
      page.element("target-fold").listeners.click();
      expect(find(page.element("card"), "folded")).toHaveLength(1);
      expect(page.element("target-fold").title).toBe("Unfold Test Target");
      expect(page.api.state).toEqual({ capturePreviewOpen: true, targetFolded: true });
      page.element("target-fold").listeners.click();
      expect(find(page.element("card"), "tile")).toHaveLength(5);
      expect(page.api.state).toEqual({ capturePreviewOpen: true, targetFolded: false });
    });
    it("still shows every part, and each does what its tile does", () => {
      const page = client("setup", folded);
      page.send({ type: "model", model: build() });
      expect(areas(page)).toEqual(["app", "restart", "close", "interpreter", "companions", "mode"]);
      expect(texts(page, "folded-name")).toEqual(["calc"]);
      expect(texts(page, "folded-state")).toEqual(["PID 5"]);
      expect(texts(page, "folded-text")).toEqual(["3.14.2", "1 of 2 running", "Fresh copy"]);
      for (const node of page.element("card").querySelectorAll("[data-area]")) {
        node.listeners.click();
        expect(page.posts.at(-1)).toEqual({ type: "tile", id: node.dataset.area });
      }
    });
    it("shows the inspector connections beside each process id, folded or not", () => {
      const state = {
        running: true, pids: [5], companions: [{ process: "One.exe", pids: [6] }],
        sessions: { 5: { count: 3, limit: 4 }, 6: { count: 1, limit: 4 } },
      };
      // The number is the last child, after its icon.
      const numbers = (page: ReturnType<typeof client>) =>
        find(page.element("card"), "session-count").map((node) => node.children.at(-1)?.textContent);
      const page = client("setup");
      page.send({ type: "model", model: build({ state }) });
      expect(numbers(page)).toEqual(["3/4", "1/4"]);
      expect(find(find(page.element("card"), "tile-status")[0], "tile-subtitle")[0].textContent).toBe("PID 5");
      const small = client("setup", folded);
      small.send({ type: "model", model: build({ state }) });
      expect(numbers(small)).toEqual(["3/4"]);
    });
    it("offers Launch while the app is stopped, and spins the action that runs", () => {
      const page = client("setup", folded);
      page.send({ type: "model", model: build({ state: { running: false } }) });
      expect(areas(page).slice(0, 3)).toEqual(["app", "launch", "administrator"]);
      expect(areas(page).slice(0, 2)).toEqual(["app", "launch"]);
      expect(texts(page, "folded-state")).toEqual(["Not running"]);
      page.send({ type: "model", model: build({ state: { running: false, transition: { action: "launch", kind: "starting" } } }) });
      expect(texts(page, "folded-state")).toEqual(["Starting\u2026"]);
      const [action] = find(page.element("card"), "folded-action");
      expect(action.disabled).toBe(true);
      expect(find(action, "codicon-loading")).toHaveLength(1);
    });
    it("keeps the app's menu as a button when tests use the running app", () => {
      const page = client("setup", folded);
      page.send({ type: "model", model: build({}, { launch: "attach" }) });
      const [menu] = find(page.element("card"), "folded-action");
      expect(menu.title).toBe("App actions");
      menu.listeners.click();
      expect(page.posts.at(-1)).toEqual({ type: "tile", id: "appMenu" });
      expect(texts(page, "folded-text").at(-1)).toBe("Running app");
    });
    it("never folds away a package problem or its button", () => {
      const page = client("setup", folded);
      page.send({ type: "model", model: build({}, {}, { state: "missing", text: "WinTestKit isn't installed", action: { id: "installPackage", label: "Install WinTestKit" } }) });
      expect(texts(page, "strip-text")).toEqual(["WinTestKit isn't installed"]);
      find(page.element("card"), "strip-action")[0].listeners.click();
      expect(page.posts.at(-1)).toEqual({ type: "tile", id: "installPackage" });
    });
    it("leaves the tiles whole while the setup checklist is shown", () => {
      const page = client("setup", folded);
      page.send({ type: "model", model: { ...build(), tour: checklistTour } });
      expect(page.element("target-fold").hidden).toBe(true);
      expect(find(page.element("card"), "folded")).toHaveLength(0);
      expect(find(page.element("card"), "tile")).toHaveLength(5);
    });
  });
  describe("a short window", () => {
    const config = { "app.path": "C:/Apps/calc.exe", launch: "per-test" };
    const build = (state: Record<string, unknown>) => buildTestAppModel({ project: { name: "demo" }, trusted: true, config, state: state as never });
    const short = (state?: unknown) => {
      const page = client("setup", { state });
      page.element("test-target").scrollHeight = 400;
      scrolled.length = 0;
      return page;
    };
    it("folds the tiles by itself when they do not fit, and unfolds when they do", () => {
      const page = short();
      page.send({ type: "model", model: build({ running: false }) });
      expect(find(page.element("card"), "folded")).toHaveLength(1);
      expect(page.element("target-fold").title).toBe("Unfold Test Target");
      // It is not the user's choice, so it is not remembered.
      expect(page.api.state).toBeUndefined();
      page.element("test-target").scrollHeight = 200;
      page.resize();
      expect(find(page.element("card"), "folded")).toHaveLength(0);
      page.element("test-target").scrollHeight = 400;
      page.resize();
      expect(find(page.element("card"), "folded")).toHaveLength(1);
    });
    it("keeps the step to do now in sight when the window gets smaller", () => {
      const page = short();
      page.send({ type: "model", model: { ...build({}), tour: checklistTour } });
      scrolled.length = 0;
      page.resize();
      expect(scrolled).toEqual(["check-row"]);
    });
    it("leaves the tiles whole for a user who unfolded them, and scrolls to the action that runs and to its error", () => {
      const page = short();
      page.send({ type: "model", model: build({ running: false }) });
      page.element("target-fold").listeners.click();
      expect(page.api.state).toEqual({ targetFolded: false });
      expect(find(page.element("card"), "folded")).toHaveLength(0);
      page.send({ type: "model", model: build({ running: false, transition: { action: "launch", kind: "starting" } }) });
      expect(scrolled).toEqual(["tile busy"]);
      page.send({ type: "model", model: build({ running: false, failure: { action: "launch", message: "calc closed" } }) });
      expect(scrolled.at(-1)).toContain("hint");
      const before = scrolled.length;
      page.send({ type: "model", model: { ...build({ running: false, failure: { action: "launch", message: "calc closed" } }), badge: "x" } });
      expect(scrolled).toHaveLength(before);
    });
    it("gives the setup checklist the whole sidebar and scrolls to each new step", () => {
      const page = short();
      page.send({ type: "model", model: { ...build({ running: false }), tour: checklistTour } });
      expect(page.element("pages").hidden).toBe(true);
      expect(page.body.classList.contains("setting-up")).toBe(true);
      expect(scrolled).toEqual(["check-row"]);
      page.send({ type: "model", model: { ...build({ running: true, pids: [4] }), tour: checklistTour } });
      expect(scrolled).toEqual(["check-row"]);
      page.send({ type: "model", model: { ...build({ running: false }), tour: { ...checklistTour, step: "mode" } } });
      expect(scrolled).toEqual(["check-row", "check-row"]);
      page.send({ type: "model", model: { ...build({ running: false }), tour: { ...checklistTour, step: "complete" } } });
      expect(page.element("pages").hidden).toBe(false);
    });
  });
  it("keeps the package strip interactive and installs through its button", () => {
    const page = client("setup");
    page.send({
      type: "model",
      model: {
        ...model,
        tiles: [{
          ...model.tiles[0],
          strip: { state: "missing", text: "wintestkit not installed", action: { id: "installPackage", label: "Install" } },
        }],
      },
    });
    const card = page.element("card");
    const install = card.querySelector(".strip-action");
    expect(card.querySelector(".tile-group")?.dataset.state).toBe("missing");
    expect(card.querySelector(".strip")?.classList.contains("stacked")).toBe(true);
    expect(install?.textContent).toBe("Install");
    install?.listeners.click();
    expect(page.posts.at(-1)).toEqual({ type: "tile", id: "installPackage" });
  });
  it("shows the second way to fix the package beside the first", () => {
    const page = client("setup");
    const strip = { state: "missing", text: "WinTestKit isn't installed", action: { id: "createVenv", label: "Create .venv for this project" }, other: { id: "installPackage", label: "Install into Python 3.14 (shared)" } };
    page.send({ type: "model", model: { ...model, tiles: [{ ...model.tiles[0], strip }] } });
    const buttons = find(page.element("card"), "strip-action");
    expect(buttons.map((button) => button.textContent)).toEqual([strip.action.label, strip.other.label]);
    buttons[1].listeners.click();
    expect(page.posts.at(-1)).toEqual({ type: "tile", id: "installPackage" });
  });
  it("runs a setup box's step buttons as the checklist does, and spins one that is busy", () => {
    const page = client("setup");
    const actions = [
      { id: "installPackage", label: "Install WinTestKit" },
      { id: "browseApp", label: "Browse for .exe", tour: true },
      { id: "installPackage", label: "Installing\u2026", tour: true, disabled: true, busy: true },
    ];
    page.send({ type: "model", model: { ...model, tour: undefined, message: { tone: "error", text: "Problem", actions } } });
    const buttons = find(page.element("target-notices"), "hint-actions")[0].children;
    buttons[0].listeners.click();
    expect(page.posts.at(-1)).toEqual({ type: "tile", id: "installPackage" });
    buttons[1].listeners.click();
    expect(page.posts.at(-1)).toEqual({ type: "tour", action: "browseApp" });
    expect(buttons[2]).toMatchObject({ disabled: true });
    expect(buttons[2].querySelector(".codicon-loading")).toBeDefined();
    const before = page.posts.length;
    buttons[2].listeners.click();
    expect(page.posts.length).toBe(before);
  });
  it("keeps a Details fold open when the sidebar is drawn again", () => {
    const page = client("setup");
    const box = (text: string) => ({ ...model, tour: undefined, message: { tone: "error", text, actions: [], details: ["line"] } });
    page.send({ type: "model", model: box("Problem") });
    const details = () => find(page.element("target-notices"), "hint-details")[0];
    details().open = true;
    details().listeners.toggle();
    // The same model again draws nothing; a changed one draws the box again with the fold still open.
    page.send({ type: "model", model: box("Problem") });
    expect(details().open).toBe(true);
    page.send({ type: "model", model: { ...box("Problem"), lastRun: { passed: 1, failed: 0, at: 1, report: false, open: "openReport", dismiss: "dismissRun" } } });
    expect(details().open).toBe(true);
    details().open = false;
    details().listeners.toggle();
    page.send({ type: "model", model: box("Problem") });
    expect(details().open).toBe(false);
  });
  it("never dims a tile or makes it inert, and has no detail line or arrows of the old tour", () => {
    const page = client("setup");
    page.send({ type: "model", model });
    const areas = page.element("card").querySelectorAll("[data-area]");
    expect(areas.every((node) => !node.inert && !node.classList.contains("dimmed") && !node.classList.contains("lit"))).toBe(true);
    expect(find(page.element("setup-guide"), "nav")).toEqual([]);
    expect(find(page.element("setup-guide"), "callout")).toEqual([]);
    expect(page.element("card").classList.contains("touring")).toBe(false);
  });
  it("keeps the guide below the controls and preserves Test Target scrolling on refresh", () => {
    const page = client("setup");
    const card = page.element("card");
    const target = page.element("test-target");
    const guide = page.element("setup-guide");
    page.send({ type: "model", model });
    expect(find(card, "checklist")).toEqual([]);
    expect(find(guide, "checklist")).toHaveLength(1);
    expect(guide.style.values.has("--guide-top")).toBe(false);
    target.scrollTop = 45;
    guide.children[0].scrollTop = 30;
    page.send({ type: "model", model });
    expect(target.scrollTop).toBe(45);
    expect(guide.children[0].scrollTop).toBe(30);
    page.send({ type: "model", model: { ...model, tour: { ...checklistTour, step: "mode" } } });
    expect(guide.children[0].scrollTop).toBe(0);
    page.send({ type: "model", model: { ...model, tour: undefined } });
    expect(guide.children).toEqual([]);
    expect(target.scrollTop).toBe(45);
  });
  it("shows the checklist when no tiles exist", () => {
    const page = client("setup");
    page.send({ type: "model", model: { ...model, tiles: [] } });
    expect(find(page.element("setup-guide"), "checklist")).toHaveLength(1);
  });
  it("points the optional Spy tour to the bottom panel from a plain card", () => {
    const page = client("setup");
    page.send({ type: "model", model: { ...model, tour: { ...tour, step: "spy", phase: "extras" } } });
    const guide = page.element("setup-guide");
    expect(find(guide, "checklist")).toEqual([]);
    expect(find(guide, "callout-step")[0].textContent).toBe("Optional Extra Feature Tutorial");
  });

  describe("all properties list", () => {
    type Page = ReturnType<typeof client>;
    const scalar = (name: string, value: unknown) => ({ name, typeName: "str", kind: "scalar", value });
    const array = (name: string, ...children: unknown[]) => ({ name, typeName: "tuple", kind: "array", children });
    const element = (name: string, ...children: unknown[]) => ({ name, typeName: "UIAElement", kind: "object", children });
    const select = (page: Page, inspection: unknown[], properties: Record<string, string> = {}) =>
      page.send({ type: "selected", nodeId: "control", properties: {
        info: { name: "Control", controlType: "Button" }, properties, inspection,
      } });
    const rows = (page: Page) => page.element("all-properties").children;
    const part = (row: (typeof rows extends (p: Page) => infer R ? R : never)[number], name: string) =>
      row.children[0].children[0].children.find((node) => node.className.split(" ").includes(name));
    const names = (page: Page) => rows(page).map((row) => part(row, "property-name")?.textContent);
    const visible = (page: Page) => rows(page).filter((row) => !row.hidden).map((row) => part(row, "property-name")?.textContent);
    const toggle = (page: Page, rowIndex: number) => part(rows(page)[rowIndex], "property-toggle")!.listeners.click();
    const nested = array("Rect", scalar("0", 1), scalar("1", 2));

    it("is one list: the separate Inspection section is gone", () => {
      const html = readFileSync("media/spy/spy.html", "utf8");
      expect(html).not.toContain("inspection-section");
      expect(html).not.toContain("inspection-tree");
      expect(html).toContain('id="all-properties"');
    });

    it("is a plain section, with nothing to open or close", () => {
      const html = readFileSync("media/spy/spy.html", "utf8");
      const section = html.slice(html.indexOf('id="all-properties-section"') - 60, html.indexOf('id="all-properties"'));
      expect(section).toContain("<section");
      expect(section).toContain("<h3>All properties</h3>");
      expect(section).not.toContain("<details");
      expect(section).not.toContain("<summary");
      expect(readFileSync("media/spy/spy.js", "utf8")).not.toContain("all-properties-section");
    });

    it("lists nothing until there is something to list, not placeholder properties", () => {
      const page = client("spy");
      select(page, []);
      expect(rows(page)).toHaveLength(0);
      expect(JSON.stringify(rows(page))).not.toMatch(/HelpText|ItemStatus|ItemType/);
    });

    it("sorts the properties alphabetically, ignoring case", () => {
      const page = client("spy");
      select(page, [scalar("Zeta", "z"), scalar("beta", "b"), scalar("Alpha", "a"), scalar("HelpText", "h")]);
      expect(names(page)).toEqual(["Alpha", "beta", "HelpText", "Zeta"]);
    });

    it("keeps flat values the server sent without a description", () => {
      const page = client("spy");
      select(page, [scalar("Name", "n")], { Legacy: "flat", Name: "n" });
      expect(names(page)).toEqual(["Legacy", "Name"]);
      expect(rows(page)[0].children[1].textContent).toBe("flat");
    });

    it("shows a nested value collapsed, with an arrow, a count and its summary", () => {
      const page = client("spy");
      select(page, [array("RuntimeId", scalar("0", 42), scalar("1", 7))]);
      const [row, first, second] = rows(page);
      expect(row.dataset.expanded).toBe("false");
      expect(part(row, "property-toggle")?.className).toContain("codicon-chevron-right");
      expect(part(row, "property-count")?.textContent).toBe("\u00b7 2 nested");
      expect(row.children[1].textContent).toBe("42, 7");
      expect([first.hidden, second.hidden]).toEqual([true, true]);
    });

    it("opens and closes the nested values in place, marked as belonging to their parent", () => {
      const page = client("spy");
      select(page, [array("RuntimeId", scalar("0", 42), scalar("1", 7)), scalar("Zeta", "n")]);
      toggle(page, 0);
      const [parent, first, second, after] = rows(page);
      expect(parent.dataset.expanded).toBe("true");
      expect(part(parent, "property-toggle")?.className).toContain("codicon-chevron-down");
      expect([first.hidden, second.hidden]).toEqual([false, false]);
      expect(first.className).toContain("nested");
      expect(first.dataset.depth).toBe("1");
      expect(part(first, "nested-marker")?.textContent).toBe("\u21b3");
      expect(first.children[0].title).toBe("RuntimeId › 0");
      expect(first.children[1].textContent).toBe("42");
      expect(after.className).not.toContain("nested"); // the next property is not part of it
      expect(visible(page)).toEqual(["RuntimeId", "0", "1", "Zeta"]);
      toggle(page, 0);
      expect(visible(page)).toEqual(["RuntimeId", "Zeta"]);
    });

    it("supports nesting inside nesting, each level opening on its own", () => {
      const page = client("spy");
      select(page, [array("ControllerFor", element("0", scalar("Name", "Save"), nested))]);
      expect(visible(page)).toEqual(["ControllerFor"]);
      toggle(page, 0); // the element
      expect(visible(page)).toEqual(["ControllerFor", "0"]);
      const all = rows(page);
      expect(all.map((row) => row.dataset.depth)).toEqual(["0", "1", "2", "2", "3", "3"]);
      expect(all[1].children[1].textContent).toBe('"Save"'); // an element reads as its type and name
      toggle(page, 1); // the element's own parts
      expect(visible(page)).toEqual(["ControllerFor", "0", "Name", "Rect"]);
      toggle(page, 3); // the array inside the element
      expect(visible(page)).toEqual(["ControllerFor", "0", "Name", "Rect", "0", "1"]);
      expect(rows(page)[4].dataset.path).toBe("ControllerFor/0/Rect/0");
      expect(rows(page)[4].children[0].title).toBe("ControllerFor › 0 › Rect › 0");
      toggle(page, 0); // closing the top hides every level below it
      expect(visible(page)).toEqual(["ControllerFor"]);
      toggle(page, 0); // and they come back as they were left
      expect(visible(page)).toEqual(["ControllerFor", "0", "Name", "Rect", "0", "1"]);
    });

    it("sorts the named parts of an element but keeps array items in order", () => {
      const page = client("spy");
      select(page, [array("Items", element("0", scalar("Name", "n"), scalar("AutomationId", "a"), scalar("ClassName", "c")),
        scalar("1", "x"), scalar("2", "y"))]);
      toggle(page, 0);
      toggle(page, 1);
      expect(names(page)).toEqual(["Items", "0", "AutomationId", "ClassName", "Name", "1", "2"]);
    });

    it("describes an element by its type and name, and an empty array as empty", () => {
      const page = client("spy");
      select(page, [element("LabeledBy", scalar("ControlType", "Text"), scalar("Name", "Label")),
        { name: "ControllerFor", typeName: "UIAElementArray", kind: "array", status: "Empty" },
        array("Views", element("0", scalar("Name", "a")), element("1", scalar("Name", "b")))]);
      const byName = Object.fromEntries(rows(page).map((row) => [part(row, "property-name")?.textContent, row.children[1].textContent]));
      expect(byName).toMatchObject({ LabeledBy: 'Text "Label"', ControllerFor: "Empty", Views: "2 items" });
      expect(part(rows(page)[0], "property-toggle")).toBeUndefined(); // nothing to open
    });

    it("renders property data as text, never as markup", () => {
      const page = client("spy");
      select(page, [scalar("<script>unsafe</script>", "<img src=x onerror=unsafe>")]);
      expect(names(page)).toEqual(["<script>unsafe</script>"]);
      expect(rows(page)[0].children[1].textContent).toBe("<img src=x onerror=unsafe>");
    });

    it("loads the complete list into the same place", () => {
      const page = client("spy");
      select(page, [scalar("HelpText", "h")]);
      page.send({ type: "allProperties", nodeId: "control", properties: {
        info: {}, properties: {}, inspection: [scalar("Name", "n"), scalar("AutomationId", "a"), array("RuntimeId", scalar("0", 1))],
      } });
      expect(visible(page)).toEqual(["AutomationId", "Name", "RuntimeId"]);
    });

    it("says so when the display limit cuts the list", () => {
      const page = client("spy");
      select(page, Array.from({ length: 4100 }, (_, index) => scalar("P" + String(index).padStart(4, "0"), "v")));
      expect(rows(page)).toHaveLength(4001);
      expect(rows(page).at(-1)?.children[0].textContent).toContain("Display limit reached");
    });

    it("forgets what was open when another object is selected", () => {
      const page = client("spy");
      select(page, [array("RuntimeId", scalar("0", 1))]);
      toggle(page, 0);
      page.send({ type: "selected", nodeId: "other", properties: {
        info: { name: "Other", controlType: "Button" }, properties: {}, inspection: [array("RuntimeId", scalar("0", 1))] } });
      expect(visible(page)).toEqual(["RuntimeId"]);
    });
  });

  describe("All properties list", () => {
    it("has no pin buttons: pinning belongs to the Properties sidebar's Basic view", () => {
      const page = client("spy");
      page.send({ type: "selected", nodeId: "control", properties: { info: { name: "C", controlType: "Button" }, properties: { HelpText: "h" },
        inspection: [{ name: "RuntimeId", typeName: "tuple", kind: "array", children: [{ name: "0", kind: "scalar", value: 1 }] }] } });
      for (const row of page.element("all-properties").children) expect(row.children[2].children).toHaveLength(0);
    });
  });

  describe("suggested locator", () => {
    const select = (page: ReturnType<typeof client>, nodeId = "control") =>
      page.send({ type: "selected", nodeId, properties: { info: { name: nodeId, controlType: "Button" }, properties: {} } });
    const generate = (page: ReturnType<typeof client>) => page.element("generate").listeners.click();
    const requests = (page: ReturnType<typeof client>) =>
      page.posts.filter((post) => (post as { type?: string }).type === "generateLocator");
    it("offers only the button, without the actions, instead of generating by itself", () => {
      const page = client("spy");
      select(page);
      expect(page.element("locator-slot").hidden).toBe(false);
      expect(page.element("generate").hidden).toBe(false);
      expect(page.element("generate").disabled).toBe(false);
      expect(page.element("locator-busy").hidden).toBe(true);
      expect(page.element("locator-result").hidden).toBe(true);
      expect(page.element("locator-actions").hidden).toBe(true);
      expect(requests(page)).toHaveLength(0);
    });

    it("shows a spinner while generating and the locator when it arrives", () => {
      const page = client("spy");
      select(page);
      generate(page);
      expect(requests(page)).toEqual([{ type: "generateLocator", nodeId: "control" }]);
      expect(page.element("locator-busy").hidden).toBe(false);
      expect(page.element("locator-slot").hidden).toBe(false);
      expect(page.element("generate").hidden).toBe(true);
      expect(page.element("locator-result").hidden).toBe(true);
      expect(page.element("locator-actions").hidden).toBe(true);
      page.send({ type: "suggestion", nodeId: "control", suggestion: {
        helpers: [], code: 'Button("Name", "Save")', attributeName: "save", unique: true, matchCount: 1, strategy: "name",
      } });
      expect(page.element("locator-busy").hidden).toBe(true);
      expect(page.element("generate").hidden).toBe(true);
      expect(page.element("locator-slot").hidden).toBe(true); // no empty row between the title and the code
      expect(page.element("locator-result").hidden).toBe(false);
      expect(page.element("locator-actions").hidden).toBe(false);
      expect(page.element("code").textContent).toBe('save = Button("Name", "Save")');
      expect(page.element("badge").hidden).toBe(false);
      expect(page.element("copy").disabled).toBe(false);
      expect(page.element("add").disabled).toBe(false);
    });

    it("keeps the spinner when the details arrive after the button was pressed", () => {
      const page = client("spy");
      select(page);
      generate(page);
      select(page);
      expect(page.element("locator-busy").hidden).toBe(false);
    });

    it("explains a failure and lets the user try again", () => {
      const page = client("spy");
      select(page);
      generate(page);
      page.send({ type: "suggestionUnavailable", nodeId: "control", reason: "pipe closed" });
      expect(page.element("locator-busy").hidden).toBe(true);
      // Plain words in the group; the technical reason only in the tooltip.
      expect(page.element("locator-result").hidden).toBe(true);
      expect(page.element("locator-failure").hidden).toBe(false);
      expect(page.element("locator-failure").title).toBe("pipe closed");
      expect(page.element("code").textContent).toBe("");
      expect(page.element("locator-slot").hidden).toBe(false);
      expect(page.element("generate").hidden).toBe(false);
      expect(page.element("generate").disabled).toBe(false);
      expect(page.element("generate-label").textContent).toBe("Try again");
      expect(page.element("locator-actions").hidden).toBe(true);
      generate(page);
      expect(requests(page)).toHaveLength(2);
      expect(page.element("locator-busy").hidden).toBe(false);
    });

    it("ignores a locator for an object that is no longer selected", () => {
      const page = client("spy");
      select(page, "next");
      generate(page);
      page.send({ type: "suggestion", nodeId: "control", suggestion: {
        helpers: [], code: "Button()", attributeName: "old", unique: true, matchCount: 1, strategy: "name",
      } });
      expect(page.element("locator-busy").hidden).toBe(false);
      expect(page.element("code").textContent).toBe("");
    });

    it("does nothing when there is no selection", () => {
      const page = client("spy");
      generate(page);
      expect(requests(page)).toHaveLength(0);
    });
  });

  describe("object preview", () => {
    const element = "data:image/webp;base64,ZWxlbWVudA==";
    const context = "data:image/webp;base64,d2luZG93";
    const select = (page: ReturnType<typeof client>, nodeId = "control") =>
      page.send({ type: "selected", nodeId, properties: { info: { name: nodeId, controlType: "Button" }, properties: {} } });
    const click = (page: ReturnType<typeof client>, id: string) => page.element(id).listeners.click();

    it("shows the element by default and switches to the outlined window and back", () => {
      const page = client("spy", { propertiesView: true });
      select(page);
      expect(page.element("object-preview").hidden).toBe(false);
      expect(page.element("object-preview-image").hidden).toBe(true);
      expect(page.element("object-preview-status").textContent).toContain("Capturing");
      page.send({ type: "objectPreview", nodeId: "control", preview: { elementDataUrl: element, windowDataUrl: context } });
      expect(page.element("object-preview-image").src).toBe(element);
      expect(page.element("object-preview-image").hidden).toBe(false);
      expect(page.element("object-preview-status").textContent).toBe("");
      click(page, "preview-context");
      expect(page.element("object-preview-image").src).toBe(context);
      expect(page.element("object-preview-status").textContent).toContain("outlined in the highlight color");
      click(page, "preview-element");
      expect(page.element("object-preview-image").src).toBe(element);
    });

    it("fills the frame, keeping a small capture's pixels sharp when it is shown larger", () => {
      const page = client("spy", { propertiesView: true });
      const image = page.element("object-preview-image");
      image.naturalWidth = 40;
      image.naturalHeight = 20;
      image.listeners.load();
      expect(image.style.width).toBeUndefined();
      expect(image.classList.contains("magnified")).toBe(true);
      image.naturalWidth = 1920;
      image.naturalHeight = 1080;
      image.listeners.load();
      expect(image.classList.contains("magnified")).toBe(false);
    });

    it("keeps the chosen view when another object is selected", () => {
      const page = client("spy", { propertiesView: true });
      select(page);
      page.send({ type: "objectPreview", nodeId: "control", preview: { elementDataUrl: element, windowDataUrl: context } });
      click(page, "preview-context");
      select(page, "next");
      page.send({ type: "objectPreview", nodeId: "next", preview: { elementDataUrl: element, windowDataUrl: context } });
      expect(page.element("object-preview-image").src).toBe(context);
    });

    it("opens whichever view is showing in the image viewer, and only once there is an image", () => {
      const page = client("spy", { propertiesView: true });
      select(page);
      expect(page.element("preview-open").disabled).toBe(true);
      click(page, "preview-open");
      expect(page.posts.some((post) => (post as { type?: string }).type === "openPreview")).toBe(false);
      page.send({ type: "objectPreview", nodeId: "control", preview: { elementDataUrl: element, windowDataUrl: context } });
      expect(page.element("preview-open").disabled).toBe(false);
      click(page, "preview-open");
      expect(page.posts.at(-1)).toEqual({ type: "openPreview", view: "element", dataUrl: element });
      click(page, "preview-context");
      page.element("object-preview-image").listeners.click();
      expect(page.posts.at(-1)).toEqual({ type: "openPreview", view: "window", dataUrl: context });
    });

    it("ignores a preview for an object that is no longer selected", () => {
      const page = client("spy", { propertiesView: true });
      select(page, "next");
      page.send({ type: "objectPreview", nodeId: "control", preview: { elementDataUrl: element, windowDataUrl: context } });
      expect(page.element("object-preview-image").hidden).toBe(true);
    });

    it("explains why there is no image and rejects anything that is not a WebP data URL", () => {
      const page = client("spy", { propertiesView: true });
      select(page);
      page.send({ type: "objectPreview", nodeId: "control", reason: "The window cannot be captured." });
      expect(page.element("object-preview-image").hidden).toBe(true);
      expect(page.element("object-preview-status").textContent).toBe("The window cannot be captured.");
      expect(page.element("object-preview-status").title).toBe("");
      page.send({ type: "objectPreview", nodeId: "control", preview: {
        elementDataUrl: "https://example.test/a.png", windowDataUrl: context,
      }, reason: "Unsafe image." });
      expect(page.element("object-preview-image").hidden).toBe(true);
      expect(page.element("object-preview-status").textContent).toBe("Unsafe image.");
    });
  });

  it("ignores removed offline-preview messages and keeps live selection working", () => {
    const page = client("spy");
    page.send({ type: "savedDefinition", id: "pages/Page.py::Page.button", qualname: "Page.button" });
    expect(page.element("selection-name").textContent).not.toBe("Page.button");
    page.send({ type: "selected", nodeId: "control", properties: { info: { name: "Live button" }, properties: {} } });
    expect(page.element("selection-name").textContent).toBe("Live button");
  });

  it("keeps partial enumeration warnings visible alongside retained nodes", () => {
    const page = client("spy");
    page.send({ type: "enumerationIncomplete", message: "Incomplete object enumeration. Window closed" });
    page.send({ type: "roots", nodes: [] });
    expect(page.element("enumeration-status").hidden).toBe(false);
    expect(page.element("enumeration-status").textContent).toContain("Window closed");
  });

  it("fails open without a local actionable callout and preserves Spy tutorial hover", () => {
    const page = client("spy");
    page.send({ type: "tour", dim: true, spyLit: false });
    expect(page.body.inert).toBe(false);
    expect(page.body.classList.contains("tour-dim")).toBe(false);
    page.send({ type: "tour", dim: true, spyLit: true });
    expect(page.body.inert).toBe(false);
    expect(page.body.classList.contains("tour-dim")).toBe(false);
    expect(page.element("pick").classList.contains("tour-lit")).toBe(true);
    page.send({ type: "tour", dim: false, spyLit: false });
    expect(page.body.inert).toBe(false);
    expect(page.element("pick").classList.contains("tour-lit")).toBe(false);
  });
});
