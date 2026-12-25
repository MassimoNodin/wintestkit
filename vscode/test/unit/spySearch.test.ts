import { readFileSync } from "node:fs";
import { JSDOM } from "jsdom";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

type Post = { type: string; [key: string]: unknown };
const info = (controlType: string, name: string, more = {}) => ({ controlType, name, processId: 42, ...more });
const button = { nodeId: "save", source: "wpf", hasChildren: false, info: info("Button", "Save"), identity: { type: "System.Windows.Controls.Button", xName: "SaveButton" } };
const label = { nodeId: "label", source: "uia", hasChildren: false, info: info("Text", "", { automationId: "lblSave" }) };

describe("the Spy's search of the whole app", () => {
  let dom: JSDOM;
  let posts: Post[];
  let resized = () => {};
  const low = { matches: false, addEventListener: (_event: string, listener: () => void) => { resized = listener; } };
  const send = (data: unknown) => dom.window.dispatchEvent(new dom.window.MessageEvent("message", { data }));
  const $ = <T extends HTMLElement = HTMLElement>(id: string) => dom.window.document.getElementById(id) as T;
  const type = (text: string) => {
    $<HTMLInputElement>("search").value = text;
    $("search").dispatchEvent(new dom.window.Event("input"));
  };
  const press = (id: string, key: string) => $(id).dispatchEvent(new dom.window.KeyboardEvent("keydown", { key, bubbles: true, cancelable: true }));
  const searches = () => posts.filter((post) => post.type === "searchApp");
  const answer = (more = {}) => send({ type: "searchResults", text: "save", complete: true, matches: [{ node: button, path: ['Window "Orders"', 'TabItem "Details"'] }, { node: label, path: [] }], ...more });
  beforeEach(() => {
    posts = [];
    dom = new JSDOM(readFileSync("media/spy/spy.html", "utf8").replace("{{viewClass}}", "spy-view"), { runScripts: "outside-only" });
    Object.assign(dom.window, { acquireVsCodeApi: () => ({ postMessage: (message: Post) => posts.push(message), getState: () => undefined, setState: () => undefined }), matchMedia: (query: string) => query.includes("max-height") ? low : ({ matches: false, addEventListener() {} }), requestAnimationFrame: (fn: () => void) => fn() });
    dom.window.eval(readFileSync("media/spy/treeLabels.js", "utf8") + "\n" + readFileSync("media/spy/spy.js", "utf8"));
    send({ type: "state", hasProject: true, appRunning: true, appPids: [42], targetName: "Orders", picking: false, showOtherApps: false });
    send({ type: "roots", nodes: [{ nodeId: "window", source: "wpf", hasChildren: true, info: info("Window", "Orders") }] });
  });
  afterEach(() => dom.window.close());

  it("is offered as soon as the box filters the loaded rows", () => {
    expect($("search-more").hidden).toBe(true);
    type("orders");
    expect($("search-more").hidden).toBe(false);
    expect($("search-more").textContent).toBe("Search the whole app for “orders”");
    $("search-more").click();
    expect(searches()).toEqual([{ type: "searchApp", text: "orders" }]);
  });
  it("moves up beside the buttons in a low panel, with the count, and back", () => {
    const place = () => [$("search").closest(".toolbar") !== null, $("object-count").closest(".toolbar") !== null];
    expect(place()).toEqual([false, false]);
    const order = [...$("tree-pane").children].map((child) => child.id || child.className);
    type("ord");
    $("search").focus();
    low.matches = true;
    resized();
    expect(place()).toEqual([true, true]);
    expect(dom.window.document.body.classList.contains("low")).toBe(true);
    expect(dom.window.document.activeElement?.id).toBe("search");
    expect($<HTMLInputElement>("search").value).toBe("ord");
    low.matches = false;
    resized();
    expect(place()).toEqual([false, false]);
    expect([...$("tree-pane").children].map((child) => child.id || child.className)).toEqual(order);
  });
  it("says that the app is closed above the windows of other apps, and starts it", () => {
    const state = (more: object) => send({ type: "state", hasProject: true, appRunning: false, appName: "Orders", appLaunchable: true, targetName: "Orders", picking: false, showOtherApps: true, ...more });
    expect($("app-closed").hidden).toBe(true);
    state({});
    expect($("app-closed").hidden).toBe(false);
    expect($("app-closed-text").textContent).toBe("Orders isn't running. These are other apps.");
    $("start-app").click();
    expect(posts.at(-1)).toEqual({ type: "startApp" });
    expect($<HTMLButtonElement>("start-app").disabled).toBe(true);
    state({ appLaunchable: false });
    expect($("start-app").hidden).toBe(true);
    state({ appRunning: true });
    expect($("app-closed").hidden).toBe(true);
    state({ showOtherApps: false });
    expect($("app-closed").hidden).toBe(true);
  });
  it("is the way on when no loaded row matches", () => {
    type("save");
    expect($("tree-empty-title").textContent).toBe("No matching objects");
    expect($("search-app").hidden).toBe(false);
    $("search-app").click();
    press("search", "Enter");
    expect(searches()).toEqual([{ type: "searchApp", text: "save" }, { type: "searchApp", text: "save" }]);
  });
  it("tells the host which app the selected row belongs to", () => {
    (dom.window.document.querySelector('[data-node-id="window"] .label') as HTMLElement).click();
    type("save");
    press("search", "Enter");
    expect(searches()).toEqual([{ type: "searchApp", text: "save", processId: 42 }]);
  });
  it("lists what it found with its place, and opens one in the tree", () => {
    type("save");
    answer();
    expect($("found").hidden).toBe(false);
    expect($("tree-region").hidden).toBe(true);
    expect($("found-title").textContent).toBe("2 objects match “save”");
    expect($("found-note").hidden).toBe(true);
    const rows = [...dom.window.document.querySelectorAll<HTMLElement>(".found-row")];
    expect(rows.map((row) => [...row.children].slice(1).map((part) => part.textContent))).toEqual([
      ["Save Button · SaveButton", 'in Window "Orders" › TabItem "Details"'],
      ["lblSave Text", ""],
    ]);
    rows[0].click();
    expect(posts.at(-1)).toEqual({ type: "openFound", nodeId: "save" });
    expect($("found").hidden).toBe(true);
    // The filter would hide the row that opens now.
    expect($<HTMLInputElement>("search").value).toBe("");
    // The other matches are one click away.
    expect($("search-more").textContent).toBe("Back to the results for “save”");
    $("search-more").click();
    expect($("found").hidden).toBe(false);
  });
  it("shows the AutomationId that matched, which the row in the tree doesn't", () => {
    type("save");
    answer({ matches: [{ node: { nodeId: "slider", source: "wpf", hasChildren: false, info: info("Slider", ""), identity: { type: "System.Windows.Controls.Slider", automationId: "saveSlider" } }, path: [] }] });
    expect(dom.window.document.querySelector(".found-name")?.textContent).toBe("saveSlider Slider");
  });
  it("closes with Escape, with its button and when the text changes", () => {
    type("save");
    answer();
    press("search", "Escape");
    expect($("found").hidden).toBe(true);
    answer();
    $("found-close").click();
    expect($("tree-region").hidden).toBe(false);
    answer();
    type("sav");
    expect($("found").hidden).toBe(true);
  });
  it("says why there is nothing, or that there may be more", () => {
    type("save");
    answer({ matches: [] });
    expect($("found-title").textContent).toBe("Nothing in the app matches “save”");
    expect($("found-note").textContent).toContain("Open the screen that has it");
    answer({ complete: false });
    expect($("found-title").textContent).toBe("2+ objects match “save”");
    expect($("found-note").textContent).toContain("There may be more");
    answer({ matches: [], complete: false, reason: "Select the app to search in the tree first." });
    expect($("found-title").textContent).toBe("Nothing searched");
    expect($("found-note").textContent).toBe("Select the app to search in the tree first.");
  });
  it("forgets the results when the app was started again", () => {
    answer();
    send({ type: "roots", nodes: [{ nodeId: "new", source: "wpf", hasChildren: true, info: info("Window", "Orders") }] });
    expect($("found").hidden).toBe(true);
    expect($("search-more").hidden).toBe(true);
  });
});
