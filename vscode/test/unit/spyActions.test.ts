import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { JSDOM, VirtualConsole } from "jsdom";
import { afterEach, describe, expect, it } from "vitest";
import { parseSpyRequest } from "../../src/spy/messages";

type Values = Record<string, unknown>;
type Field = { kind: string; name?: string; names?: string[] };
const { ACTIONS, describe: describeAction, read } = createRequire(import.meta.url)("../../media/spy/actions.js") as {
  ACTIONS: Record<string, [string, Field[], (args: Values, values: Values) => string]>;
  describe(type: string, action: string, range?: unknown): { label: string; what: string; fields: Field[]; done(args: Values, values: Values): string } | undefined;
  read(fields: Field[], values: Values): { args?: Values; problem?: { part: string; text: string; missing?: boolean } };
};
const schema = JSON.parse(readFileSync("../schemas/rpc.schema.json", "utf8")) as { definitions?: Record<string, { enum?: string[] }>; $defs?: Record<string, { enum?: string[] }> };
const names = (schema.definitions ?? schema.$defs)!.LiveActionName.enum!;

const BUTTON_ACTIONS = { type: "Button", groups: [
  { name: "Mouse", actions: ["click", "hover", "scroll", "drag_to", "drag_by"] },
  { name: "Keyboard", actions: ["press"] },
  { name: "Its window", actions: ["activate", "close"] },
] };
const info = { controlType: "Button", name: "Save", processId: 7 };
let opened: JSDOM | undefined;
afterEach(() => { opened?.window.close(); opened = undefined; });

/** The Properties view with a button selected and its Methods tab open. */
function open({ state = {}, actions = BUTTON_ACTIONS as unknown, properties = { source: "uia", info, properties: {} } as unknown } = {}) {
  const errors: string[] = [], posts: Record<string, unknown>[] = [];
  const virtualConsole = new VirtualConsole();
  virtualConsole.on("jsdomError", (error) => errors.push(error.message));
  const dom = opened = new JSDOM(readFileSync("media/spy/spy.html", "utf8").replaceAll("{{viewClass}}", "properties-view"), { runScripts: "outside-only", virtualConsole });
  let saved: Record<string, unknown> = state;
  Object.assign(dom.window, {
    acquireVsCodeApi: () => ({ postMessage: (message: Record<string, unknown>) => posts.push(message), getState: () => saved, setState: (next: Record<string, unknown>) => { saved = next; } }),
    matchMedia: () => ({ matches: false, addEventListener() {} }), requestAnimationFrame: (run: () => void) => run(),
  });
  dom.window.eval(["treeLabels", "actions", "spy"].map((name) => readFileSync(`media/spy/${name}.js`, "utf8")).join("\n"));
  const doc = dom.window.document;
  const send = (data: unknown) => dom.window.dispatchEvent(new dom.window.MessageEvent("message", { data }));
  send({ type: "roots", nodes: [{ nodeId: "n", source: "uia", hasChildren: false, info }] });
  send({ type: "selected", nodeId: "n", properties });
  const tab = (name: string) => (doc.querySelector(`[data-sidebar-tab="${name}"]`) as HTMLButtonElement).click();
  tab("methods");
  if (actions) send({ type: "liveActions", nodeId: "n", actions });
  const row = (name: string) => doc.querySelector(`#sidebar-rows tr.sidebar-row[data-name="${name}"]`) as HTMLTableRowElement;
  const part = (name: string, action = "") => doc.querySelector(action ? `tr.option-row[data-for="act:${action}"] [data-part="${name}"]` : `tr.option-row [data-part="${name}"]`) as HTMLInputElement;
  const run = (name: string) => { const button = row(name).querySelector('[data-part="run"]') as HTMLButtonElement; button.focus(); button.click(); };
  const toggle = (name: string) => row(name).querySelector('[data-part="toggle"]') as HTMLButtonElement;
  const type = (input: HTMLInputElement, text: string) => { input.value = text; input.dispatchEvent(new dom.window.Event("input", { bubbles: true })); };
  const key = (target: Element, name: string) => target.dispatchEvent(new dom.window.KeyboardEvent("keydown", { key: name, bubbles: true, cancelable: true }));
  return {
    dom, doc, posts, send, tab, row, part, run, toggle, type, key, errors, saved: () => saved,
    acts: () => posts.filter((post) => post.type === "liveAct"), of: (kind: string) => posts.filter((post) => post.type === kind),
    names: () => [...doc.querySelectorAll<HTMLElement>("#sidebar-rows tr.sidebar-row")].map((item) => item.dataset.name),
    headings: () => [...doc.querySelectorAll("#sidebar-rows tr.sidebar-group")].map((item) => item.textContent),
    result: () => doc.querySelector("#sidebar-rows tr.option-result")?.textContent ?? null, empty: () => doc.getElementById("sidebar-empty") as HTMLElement,
  };
}

describe("action descriptions", () => {
  it("covers every action the server can list, and no other", () => {
    expect(names.filter((name) => !Object.hasOwn(ACTIONS, name))).toEqual([]);
    expect(Object.keys(ACTIONS).map((key) => key.split(".").pop()!).filter((name) => !names.includes(name))).toEqual([]);
    expect(names).not.toContain("highlight");
  });

  it("ignores an action it does not know", () => {
    expect(describeAction("Button", "fly")).toBeUndefined();
    expect(describeAction("Button", "constructor")).toBeUndefined();
  });

  it("gives a type its own options", () => {
    expect(describeAction("RadioButton", "select")?.label).toBe("select");
    expect(describeAction("ComboBox", "select")?.label).toBe("select\u2026");
    expect(describeAction("TreeView", "select")?.fields.map((field) => field.name)).toEqual(["path"]);
    expect(describeAction("Window", "type")?.fields.map((field) => field.name)).toEqual(["text"]);
    expect(describeAction("Window", "close")?.what).toBe("Ask the window to close");
  });

  it.each([
    ["Button", "click", {}, {}, "Clicked"],
    ["Button", "click", { button: "right", x: "10", modifiers: ["Ctrl", "Shift"], mode: "mouse" }, { button: "right", x: 10, modifiers: "Ctrl+Shift", mode: "mouse" }, "Right-clicked at 10, centre with Ctrl+Shift"],
    ["Button", "scroll", {}, { clicks: 3 }, "Scrolled down 3"],
    ["Button", "drag_by", { dy: " -40 " }, { dy: -40 }, "Dragged by 0, -40"],
    ["Button", "drag_to", { target: { nodeId: "m", label: "Grid" }, targetX: "1", targetY: "2" }, { target: "m", targetX: 1, targetY: 2 }, "Dragged onto Grid"],
    ["TextBox", "type", { text: "a b" }, { text: "a b", clear: true, keys: false }, 'Typed "a b"'],
    ["ListBox", "select", { items: "0, 2", add: true }, { items: "0, 2", add: true }, "Selected 0, 2"],
    ["Slider", "set_value", { value: "2.5" }, { value: 2.5 }, "Set to 2.5"],
    ["DatePicker", "set_date", { date: "2026-12-24" }, { date: "2026-12-24" }, "Set to 2026-12-24"],
    ["Window", "resize", { width: "800", height: "600" }, { width: 800, height: 600 }, "Resized"],
  ])("reads the options of %s.%s %#", (type, action, values, args, sentence) => {
    const { fields, done } = describeAction(type, action)!;
    expect(read(fields, values)).toEqual({ args });
    expect(done(args, values)).toBe(sentence);
  });

  it.each([
    ["Button", "press", {}, "keys", true],
    ["Button", "press", { keys: "  " }, "keys", true],
    ["Button", "drag_to", {}, "target", true],
    ["Button", "drag_by", {}, "dx", true],
    ["Button", "drag", { x: "1", dx: "5" }, "y", true],
    ["Window", "move", { y: "1" }, "x", true],
    ["Button", "click", { x: "1.5" }, "x", undefined],
    ["Slider", "set_value", {}, "value", true],
    ["Slider", "set_value", { value: "much" }, "value", undefined],
  ])("says what is wrong with the options of %s.%s %#", (type, action, values, part, missing) => {
    const { problem } = read(describeAction(type, action)!.fields, values);
    expect(problem).toMatchObject({ part, ...(missing ? { missing } : {}) });
    expect(problem!.missing).toBe(missing);
  });
});

describe("the actions on the Methods tab", () => {
  it("lists them first, by the server's groups, without asking for the .NET methods", () => {
    const view = open();
    expect(view.of("liveActions")).toEqual([{ type: "liveActions", nodeId: "n" }]);
    expect(view.of("managedMethods")).toEqual([]);
    expect(view.headings()).toEqual(["Mouse", "Keyboard", "Its window"]);
    expect(view.names()).toEqual(["click", "hover", "scroll", "drag_to", "drag_by", "press", "activate", "close"]);
    expect([view.doc.getElementById("sidebar-name-heading")?.textContent, view.doc.getElementById("sidebar-value-heading")?.textContent]).toEqual(["Action", "What it does"]);
    expect(view.row("click").cells[1].textContent).toBe("Left-click its centre");
    expect(view.row("press").querySelector(".sidebar-own-name")?.textContent).toBe("press\u2026");
    // Only an action with options has a chevron.
    expect(view.toggle("click")).not.toBeNull();
    expect(view.toggle("hover")).toBeNull();
    expect(view.empty().hidden).toBe(true);
    expect(view.errors).toEqual([]);
  });

  it("switches to the .NET methods and back, and remembers the choice", () => {
    const view = open();
    const choice = (title: string) => [...view.doc.querySelectorAll<HTMLButtonElement>("#sidebar-methods-row button")].find((button) => button.textContent === title)!;
    expect(choice("WinTestKit actions").getAttribute("aria-checked")).toBe("true");
    choice(".NET methods").click();
    expect(view.of("managedMethods")).toEqual([{ type: "managedMethods", action: "activate" }]);
    expect(view.names()).toEqual([]);
    expect(view.doc.getElementById("sidebar-value-heading")?.textContent).toBe("Returns");
    expect(view.saved()).toMatchObject({ methodsList: "net" });
    view.tab("properties");
    expect((view.doc.getElementById("sidebar-methods-row") as HTMLElement).hidden).toBe(true);
    view.tab("methods");
    choice("WinTestKit actions").click();
    expect(view.of("managedMethods").map((post) => post.action)).toEqual(["activate", "deactivate", "activate", "deactivate"]);
    expect(view.names()).toContain("click");
    expect(view.errors).toEqual([]);
  });

  it("performs an action at once and says how it went", () => {
    const view = open();
    view.run("click");
    const [act] = view.acts();
    expect(act).toEqual({ type: "liveAct", id: act.id, nodeId: "n", action: "click", arguments: {} });
    expect(view.result()).toBe("Running\u2026");
    // One at a time: the others wait, and the button keeps the focus.
    expect(view.row("hover").querySelector('[data-part="run"]')?.getAttribute("aria-disabled")).toBe("true");
    expect(view.doc.activeElement).toBe(view.row("click").querySelector('[data-part="run"]'));
    view.run("hover");
    expect(view.acts()).toHaveLength(1);
    view.send({ type: "liveActResult", id: (act.id as number) + 1, status: "passed", duration: 9 });
    expect(view.result()).toBe("Running\u2026");
    view.send({ type: "liveActResult", id: act.id, status: "passed", duration: 0.31 });
    expect(view.result()).toBe("Clicked0.3 s");
    expect(view.doc.getElementById("copy-announcer")?.textContent).toBe("Clicked");
    view.run("hover");
    expect(view.doc.querySelectorAll("tr.option-result")).toHaveLength(1);
    view.send({ type: "liveActResult", id: view.acts()[1].id, status: "failed", duration: 0.02, message: "Save is disabled, so nothing was sent.\nDetails: IsEnabled is False" });
    expect(view.doc.querySelector(".option-status.failed .option-status-text")?.firstChild?.textContent).toBe("Save is disabled, so nothing was sent.");
    expect(view.doc.querySelector(".option-status small")?.textContent).toBe("IsEnabled is False");
    expect(view.doc.querySelector(".option-status-time")?.textContent).toBe("< 0.1 s");
    expect(view.errors).toEqual([]);
  });

  it("asks for a value that is missing before it sends anything", () => {
    const view = open();
    view.run("press");
    expect(view.doc.activeElement).toBe(view.part("keys"));
    expect(view.result()).toBeNull();
    view.run("press");
    expect(view.result()).toBe("Enter a value for Keys.");
    expect(view.part("keys").getAttribute("aria-invalid")).toBe("true");
    view.type(view.part("keys"), "Ctrl+A Delete");
    view.key(view.part("keys"), "Enter");
    expect(view.acts().map((post) => post.arguments)).toEqual([{ keys: "Ctrl+A Delete" }]);
    view.send({ type: "liveActResult", id: view.acts()[0].id, status: "passed", duration: 0.2 });
    // The options stay open for another go, with what was typed.
    expect(view.part("keys").value).toBe("Ctrl+A Delete");
    view.part("keys").focus();
    view.key(view.part("keys"), "Escape");
    expect(view.part("keys")).toBeNull();
    expect(view.doc.activeElement).toBe(view.toggle("press"));
  });

  it("sends what the options say, and keeps several open", () => {
    const view = open();
    view.toggle("click").click();
    view.row("scroll").cells[0].click();
    expect([...view.doc.querySelectorAll('tr.option-row[data-for="act:click"] th')].map((name) => name.textContent)).toEqual(["Button", "Position", "Hold keys", "Input"]);
    view.part("button=middle", "click").click();
    view.type(view.part("x", "click"), "4");
    view.part("modifiers=Alt", "click").click();
    view.part("modifiers=Ctrl", "click").click();
    view.run("click");
    expect(view.acts()[0].arguments).toEqual({ button: "middle", x: 4, modifiers: "Ctrl+Alt" });
    view.send({ type: "liveActResult", id: view.acts()[0].id, status: "passed", duration: 0.2 });
    expect(view.result()).toBe("Middle-clicked at 4, centre with Ctrl+Alt0.2 s");
    view.key(view.part("direction=down", "scroll"), "ArrowRight");
    view.part("clicks+", "scroll").click();
    view.run("scroll");
    expect(view.acts()[1].arguments).toEqual({ direction: "left", clicks: 4 });
    expect(view.errors).toEqual([]);
  });

  it("picks the object to drop on without losing the selection", () => {
    const view = open();
    view.run("drag_to");
    expect(view.part("target").textContent).toBe("Pick element");
    view.part("target").click();
    expect(view.of("pickDropTarget")).toEqual([{ type: "pickDropTarget", nodeId: "n" }]);
    view.send({ type: "dropTarget", nodeId: "n", picking: true });
    expect(view.part("target").textContent).toBe("Stop picking");
    view.part("target").click();
    expect(view.of("stopPick")).toEqual([{ type: "stopPick" }]);
    view.send({ type: "dropTarget", nodeId: "n", picking: false, reason: "That app can't be read." });
    expect(view.result()).toBe("That app can't be read.");
    view.send({ type: "dropTarget", nodeId: "n", picking: false, node: { nodeId: "m", source: "wpf", hasChildren: false, identity: { type: "App.Grid", xName: "Orders" }, info: { controlType: "DataGrid", name: "Orders" } } });
    expect(view.result()).toBeNull();
    expect(view.part("target").textContent).toContain("Orders");
    view.run("drag_to");
    expect(view.acts()[0]).toMatchObject({ action: "drag_to", arguments: { target: "m" } });
    expect(view.errors).toEqual([]);
  });

  it("shows a slider with its limits, and reads them again after it moved", () => {
    const view = open({ actions: { type: "Slider", groups: [{ name: "Slider", actions: ["set_value", "increase"] }], range: { minimum: 0, maximum: 10, value: 2, step: 1 } } });
    view.toggle("set_value").click();
    const slider = view.part("value:slider");
    expect([slider.min, slider.max, slider.value, view.part("value").value]).toEqual(["0", "10", "2", "2"]);
    view.type(slider, "7");
    expect(view.part("value").value).toBe("7");
    view.run("set_value");
    expect(view.acts()[0].arguments).toEqual({ value: 7 });
    view.send({ type: "liveActResult", id: view.acts()[0].id, status: "passed", duration: 0.2 });
    expect(view.of("liveActions")).toHaveLength(2);
    // The list stays while it is read again.
    expect(view.names()).toEqual(["set_value", "increase"]);
  });

  it("searches names and descriptions", () => {
    const view = open(), search = view.doc.getElementById("sidebar-search") as HTMLInputElement;
    view.type(search, "wheel");
    expect(view.names()).toEqual(["scroll"]);
    view.type(search, "nothing like it");
    expect(view.empty().textContent).toBe("No matching actions.");
  });

  it("says why there is nothing to list", () => {
    const view = open({ actions: null });
    expect(view.empty().textContent).toBe("Loading actions\u2026");
    view.send({ type: "liveActions", nodeId: "other", reason: "not this one" });
    expect(view.empty().textContent).toBe("Loading actions\u2026");
    view.send({ type: "liveActions", nodeId: "n", reason: "These actions need a newer wintestkit package." });
    expect(view.empty().textContent).toBe("These actions need a newer wintestkit package.");
    // Selecting the object again asks again: the package may have been upgraded meanwhile.
    view.send({ type: "selected", nodeId: "n", properties: { source: "uia", info, properties: {} } });
    expect(view.of("liveActions")).toHaveLength(2);
    const process = open({ properties: { source: "uia", info: { controlType: "Process" }, properties: {}, process: { ProcessName: { value: "demo" } } }, actions: null });
    expect(process.of("liveActions")).toEqual([]);
    expect(process.empty().textContent).toBe("Select an object in a window to see what you can do with it.");
  });

  it("works without the .NET inspector, and does not talk about it", () => {
    const view = open({ properties: { source: "wpf", info, properties: { ClrFullClassName: "App.Button" } } });
    view.send({ type: "managedPanel", sequence: 1, visible: true, state: "not attached", rows: [], methods: { status: "idle", items: [] } });
    expect((view.doc.getElementById("wpf-details-note") as HTMLElement).hidden).toBe(true);
    expect(view.names()).toContain("click");
    view.tab("properties");
    expect((view.doc.getElementById("wpf-details-note") as HTMLElement).hidden).toBe(false);
  });

  it("starts afresh with another object", () => {
    const view = open();
    view.toggle("click").click();
    view.type(view.part("x", "click"), "4");
    view.run("click");
    view.send({ type: "selectionPending", nodeId: "k" });
    view.send({ type: "selected", nodeId: "k", properties: { source: "uia", info, properties: {} } });
    view.send({ type: "liveActions", nodeId: "k", actions: BUTTON_ACTIONS });
    view.send({ type: "liveActResult", id: view.acts()[0].id, status: "passed", duration: 0.2 });
    expect(view.result()).toBeNull();
    view.toggle("click").click();
    expect(view.part("x", "click").value).toBe("");
  });

  describe("while the application's values arrive", () => {
    const properties = { source: "wpf", info, properties: { ClrFullClassName: "App.Button" } };
    const values = (sequence: number) => ({ type: "managedPanel", sequence, visible: true, state: "ready", object: { objectId: "o", type: { fullName: "App.Button", assemblyName: "App", baseTypes: [] } }, rows: [], methods: { status: "idle", items: [] } });
    const later = () => new Promise((resolve) => setTimeout(resolve, 5));
    const mouse = (view: ReturnType<typeof open>, target: EventTarget, type: string, buttons = 0) => target.dispatchEvent(new view.dom.window.MouseEvent(type, { bubbles: true, buttons }));
    const play = (view: ReturnType<typeof open>, name: string) => view.row(name).querySelector('[data-part="run"]') as HTMLButtonElement;

    it("keeps the rows, with what is being entered", () => {
      const view = open({ properties });
      view.toggle("scroll").click();
      const button = play(view, "click"), clicks = view.part("clicks", "scroll");
      clicks.value = "12"; // not taken over until the field is left
      view.send(values(1)); view.send(values(2)); view.send({ type: "managedReadComplete" });
      expect(play(view, "click")).toBe(button);
      expect(view.part("clicks", "scroll")).toBe(clicks);
      expect(clicks.value).toBe("12");
    });

    it("shows no line above the actions that would move them", () => {
      const view = open({ properties }), status = view.doc.getElementById("properties-view-status") as HTMLElement;
      view.send({ type: "propertiesLoading", nodeId: "n", loading: true });
      expect(status.hidden).toBe(true);
      view.tab("properties");
      view.send({ type: "propertiesLoading", nodeId: "n", loading: true });
      expect(status.hidden).toBe(false);
      view.tab("methods");
      view.send({ type: "propertiesLoading", nodeId: "n", loading: false });
      expect(status.hidden).toBe(true);
    });

    it("leaves a button in place from the press to the click, and draws what is new after it", async () => {
      const view = open({ properties }), button = play(view, "click");
      mouse(view, button, "pointerdown", 1);
      view.send({ type: "liveActions", nodeId: "n", actions: { type: "Button", groups: [{ name: "Mouse", actions: ["click", "double_click"] }] } });
      expect(play(view, "click")).toBe(button);
      mouse(view, button, "pointerup"); button.click();
      expect(view.acts().map((act) => act.action)).toEqual(["click"]);
      await later();
      expect(view.names()).toEqual(["click", "double_click"]);
    });

    it("does the same for the .NET methods", async () => {
      const view = open({ properties });
      (view.doc.querySelector('[data-part="list=net"]') as HTMLElement).click();
      const methods = (sequence: number) => ({ ...values(sequence), methods: { status: "ready", canInvoke: true, items: [{ methodKey: "m", name: "Focus", returnType: "System.Boolean", parameters: [] }] } });
      view.send(methods(1));
      const row = view.doc.querySelector("#sidebar-rows tr.sidebar-row")!;
      mouse(view, row, "pointerdown", 1);
      view.send(methods(2));
      expect(row.isConnected).toBe(true);
      mouse(view, view.dom.window, "pointermove"); // released outside the page
      await later();
      expect(row.isConnected).toBe(false);
    });

    it("does not hold on to the rows of another object", () => {
      const view = open({ properties }), button = play(view, "close");
      mouse(view, button, "pointerdown", 1);
      view.send({ type: "selectionPending", nodeId: "k" });
      view.send({ type: "selected", nodeId: "k", properties });
      expect(button.isConnected).toBe(false);
    });
  });
});

describe("action requests", () => {
  it("accepts only the shapes the page sends", () => {
    const act = { type: "liveAct", id: 1, nodeId: "n", action: "click", arguments: { x: 1, clear: true, keys: "Ctrl+A" } };
    expect(parseSpyRequest(act)).toEqual(act);
    expect(parseSpyRequest({ type: "liveActions", nodeId: "n" })).toEqual({ type: "liveActions", nodeId: "n" });
    expect(parseSpyRequest({ type: "pickDropTarget", nodeId: "n" })).toEqual({ type: "pickDropTarget", nodeId: "n" });
    for (const bad of [
      { ...act, id: "1" }, { ...act, action: "Click!" }, { ...act, arguments: [1] }, { ...act, arguments: { x: { y: 1 } } }, { ...act, arguments: { x: NaN } },
      { ...act, arguments: { "a b": 1 } }, { ...act, arguments: { text: "x".repeat(4097) } }, { ...act, nodeId: "" }, { ...act, extra: 1 },
      { type: "liveActions" }, { type: "liveActions", nodeId: "n", more: 1 }, { type: "pickDropTarget", nodeId: 4 },
    ]) expect(parseSpyRequest(bad), JSON.stringify(bad).slice(0, 80)).toBeUndefined();
  });
});
