import { readFileSync } from "node:fs";
import { JSDOM, VirtualConsole } from "jsdom";
import { expect, it } from "vitest";
import { DEFAULT_BASIC_PROPERTIES } from "../../src/spy/basicProperties";

it("expands a WPF window and displays an attachment failure", () => {
  const errors: Error[] = [];
  const virtualConsole = new VirtualConsole();
  virtualConsole.on("jsdomError", (error) => errors.push(error));
  const dom = new JSDOM(readFileSync("media/spy/spy.html", "utf8").replace("{{viewClass}}", "spy-view"), { runScripts: "outside-only", virtualConsole });
  const posts: unknown[] = [];
  Object.assign(dom.window, { acquireVsCodeApi: () => ({ postMessage: (message: unknown) => posts.push(message) }), matchMedia: () => ({ matches: false, addEventListener() {} }), requestAnimationFrame: (fn: () => void) => fn() });
  dom.window.eval((readFileSync("media/spy/treeLabels.js", "utf8") + "\n" + readFileSync("media/spy/spy.js", "utf8")));
  const send = (data: unknown) => dom.window.dispatchEvent(new dom.window.MessageEvent("message", { data }));
  const root = { nodeId: "window", source: "wpf", hasChildren: true, info: { controlType: "Window", name: "Fixture", processId: 42 } };
  send({ type: "roots", nodes: [root] });
  (dom.window.document.querySelector('[data-node-id="window"] .toggle') as HTMLButtonElement).click();
  expect(posts).toContainEqual({ type: "expand", nodeId: "window" });
  send({ type: "children", nodeId: "window", nodes: [], blocked: { code: "attachFailed", title: "Inspector unavailable.", nextStep: "Try again.", actions: ["retry", "details"], actionLabels: { retry: "Try again", details: "Details" }, failureId: "tree-1" } });
  expect(dom.window.document.querySelector("#tree")?.textContent).toContain("Inspector unavailable.");
  expect(dom.window.document.querySelector("#tree")?.textContent).toContain("Try again.");
  expect([...dom.window.document.querySelectorAll("#tree .failure-actions button")].map(button => button.textContent)).toEqual(["Try again", "Details"]);
  const retry = [...dom.window.document.querySelectorAll("#tree button")].find((button) => button.textContent === "Try again");
  (retry as HTMLButtonElement | undefined)?.click();
  expect(posts).toContainEqual({ type: "errorAction", action: "retry", failureId: "tree-1" });
  expect(posts).toContainEqual(expect.objectContaining({ type: "expandedPaths", paths: expect.arrayContaining([[{ controlType: "Process", name: "Fixture", automationId: "process:fixture", className: "" }, { controlType: "Window", name: "Fixture", automationId: "", className: "" }]]) }));
  expect(errors).toEqual([]);
  dom.window.close();
});

it("rebuilds expanded branches and clears old selections when roots are replaced", () => {
  const dom = new JSDOM(readFileSync("media/spy/spy.html", "utf8").replace("{{viewClass}}", "properties-view"), { runScripts: "outside-only" });
  const posts: unknown[] = [];
  Object.assign(dom.window, { acquireVsCodeApi: () => ({ postMessage: (message: unknown) => posts.push(message) }), matchMedia: () => ({ matches: false, addEventListener() {} }), requestAnimationFrame: (fn: () => void) => fn() });
  dom.window.eval((readFileSync("media/spy/treeLabels.js", "utf8") + "\n" + readFileSync("media/spy/spy.js", "utf8")));
  const send = (data: unknown) => dom.window.dispatchEvent(new dom.window.MessageEvent("message", { data }));
  const info = { controlType: "Window", name: "App", processId: 42 };
  const root = (nodeId: string) => ({ nodeId, source: "wpf", hasChildren: true, info });
  const child = (nodeId: string) => ({ nodeId, source: "wpf", hasChildren: false, info: { controlType: "Button", name: "Save" } });
  send({ type: "roots", nodes: [root("old")] });
  (dom.window.document.querySelector('[data-node-id="old"] .toggle') as HTMLButtonElement).click();
  send({ type: "children", nodeId: "old", nodes: [child("old-child")] });
  // The side panel mirrors the tree; it never reports expansion or asks for children itself.
  expect(posts.map((post) => (post as { type: string }).type)).toEqual(["propertiesReady"]);
  send({ type: "selected", nodeId: "old-child", properties: { source: "wpf", info: child("old-child").info, properties: {} } });
  send({ type: "objectPreview", nodeId: "old-child", reason: "No preview: the window couldn't be captured. Try again.\nDetails: device lost" });
  // The status says why in plain words; what is technical stays in the tooltip.
  expect(dom.window.document.querySelector("#object-preview-status")?.textContent).toBe("No preview: the window couldn't be captured. Try again.");
  expect(dom.window.document.querySelector("#object-preview-status")?.getAttribute("title")).toBe("device lost");
  send({ type: "roots", nodes: [root("new")] });
  expect(dom.window.document.querySelector('[data-node-id="old-child"]')).toBeNull();
  send({ type: "children", nodeId: "new", nodes: [child("new-child")], expanded: true });
  send({ type: "selected", nodeId: "new-child", properties: { source: "wpf", info: child("new-child").info, properties: {} } });
  send({ type: "selectionRestored", nodeId: "new-child" });
  send({ type: "objectPreview", nodeId: "new-child", reason: "Capture unavailable. Retry." });
  expect(dom.window.document.querySelector('[data-node-id="new-child"]')).not.toBeNull();
  expect(dom.window.document.querySelector("#selection-name")?.textContent).toBe("Save");
  expect(dom.window.document.querySelector("#object-preview-status")?.textContent).toBe("Capture unavailable. Retry.");
  dom.window.close();
});


it("offers an upgrade while compatibility blocks Spy", () => {
  const dom = new JSDOM(readFileSync("media/spy/spy.html", "utf8").replace("{{viewClass}}", "spy-view"), { runScripts: "outside-only" });
  const posts: unknown[] = [];
  Object.assign(dom.window, { acquireVsCodeApi: () => ({ postMessage: (message: unknown) => posts.push(message) }), matchMedia: () => ({ matches: false, addEventListener() {} }), requestAnimationFrame: (fn: () => void) => fn() });
  dom.window.eval((readFileSync("media/spy/treeLabels.js", "utf8") + "\n" + readFileSync("media/spy/spy.js", "utf8")));
  const send = (data: unknown) => dom.window.dispatchEvent(new dom.window.MessageEvent("message", { data }));
  send({ type: "compatibilityBlocked", message: "Package is too old", label: "Upgrade now" });
  const button = dom.window.document.querySelector("#upgrade-package") as HTMLButtonElement;
  expect(dom.window.document.querySelector("#tree-empty")?.textContent).toContain("Package is too old");
  expect(button.hidden).toBe(false);
  expect(button.textContent).toBe("Upgrade now");
  button.click();
  expect(posts).toContainEqual({ type: "upgradePackage" });
  // While the install runs the button says so and can't be pressed again; a failed install gives it back.
  send({ type: "packageInstalling", busy: true });
  expect(button.textContent?.trim()).toBe("Installing\u2026");
  expect(button.disabled).toBe(true);
  expect(button.querySelector(".codicon-loading")).not.toBeNull();
  const before = posts.length;
  button.click();
  expect(posts.length).toBe(before);
  send({ type: "packageInstalling", busy: false });
  expect(button.textContent).toBe("Upgrade now");
  expect(button.disabled).toBe(false);
  // Spy blocked again while an install already runs: the button starts out busy.
  send({ type: "compatibilityBlocked", message: "Package is too old", label: "Upgrade now", busy: true });
  expect(button.disabled).toBe(true);
  send({ type: "roots", nodes: [] });
  expect(button.hidden).toBe(true);
  dom.window.close();
});


it("renders plain managed failures and actions", () => {
  const dom = new JSDOM(readFileSync("media/spy/spy.html", "utf8").replace("{{viewClass}}", "properties-view"), { runScripts: "outside-only" });
  Object.assign(dom.window, { acquireVsCodeApi: () => ({ postMessage() {} }), matchMedia: () => ({ matches: false, addEventListener() {} }), requestAnimationFrame: (fn: () => void) => fn() });
  dom.window.eval((readFileSync("media/spy/treeLabels.js", "utf8") + "\n" + readFileSync("media/spy/spy.js", "utf8")));
  for (const [code, state, hint] of [["alreadyAttached", "attach failed", "Another session owns the agent."], ["inspectorDisabled", "not enabled", "Enable the inspector."], ["newCode", "attach failed", "Unknown reason."]]) {
    dom.window.dispatchEvent(new dom.window.MessageEvent("message", { data: { type: "managedPanel", sequence: 1, visible: true, state, failure: { code, title: "Could not connect.", nextStep: hint, actions: ["details"], actionLabels: { details: "Details" }, failureId: "panel-1" } } }));
    expect(dom.window.document.querySelector("#managed-state")?.textContent).toBe(state === "attach failed" ? "Couldn't connect" : state);
    expect(dom.window.document.querySelector("#managed-explanation")?.textContent).toBe(`Could not connect. ${hint}`);
    expect(dom.window.document.querySelector("#managed-failure-actions button")?.textContent).toBe("Details");
  }
  dom.window.close();
});

it("groups windows and keeps process rows when windows change", () => {
  const dom = new JSDOM(readFileSync("media/spy/spy.html", "utf8").replace("{{viewClass}}", "spy-view"), { runScripts: "outside-only" });
  const posts: { type: string; nodeId?: string; path?: unknown[] }[] = [];
  Object.assign(dom.window, { acquireVsCodeApi: () => ({ postMessage: (message: typeof posts[number]) => posts.push(message) }), matchMedia: () => ({ matches: false, addEventListener() {} }), requestAnimationFrame: (fn: () => void) => fn() });
  dom.window.eval(readFileSync("media/spy/treeLabels.js", "utf8") + "\n" + readFileSync("media/spy/spy.js", "utf8"));
  const send = (data: unknown) => dom.window.dispatchEvent(new dom.window.MessageEvent("message", { data }));
  const doc = dom.window.document;
  const win = (nodeId: string, pid: number, name: string) => ({ nodeId, hasChildren: true, info: { controlType: "Window", name, className: "Window", processId: pid, processName: "Fixture.exe" } });
  const a = win("a", 42, "First"), b = win("b", 42, "Second"), c = win("c", 9, "Other"), u = win("u", 0, "Unknown");
  send({ type: "roots", nodes: [a, b, c, u] });
  const process = doc.querySelector('[data-node-id="process:42"]')!;
  expect(process.textContent).toContain('Process("Fixture.exe")');
  expect(process.textContent).toContain("PID 42");
  expect(process.getAttribute("aria-level")).toBe("1");
  expect(doc.querySelector('[data-node-id="a"]')?.getAttribute("aria-level")).toBe("2");
  expect(doc.querySelector('[data-node-id="b"]')?.getAttribute("aria-setsize")).toBe("2");
  expect(doc.querySelector('[data-node-id="process:0"]')?.textContent).toContain('Process("unknown")');
  expect(doc.querySelectorAll('#tree > li')).toHaveLength(3);
  dom.window.HTMLElement.prototype.getClientRects = () => [new dom.window.DOMRect()] as unknown as DOMRectList;
  const key = (row: Element, value: string) => row.dispatchEvent(new dom.window.KeyboardEvent("keydown", { key: value, bubbles: true }));
  (process as HTMLElement).focus();
  key(process, "ArrowRight");
  expect(doc.activeElement?.getAttribute("data-node-id")).toBe("a");
  key(doc.activeElement!, "ArrowLeft");
  expect(doc.activeElement).toBe(process);
  key(process, "End");
  expect(doc.activeElement?.getAttribute("data-node-id")).toBe("u");
  key(doc.activeElement!, "Home");
  expect(doc.activeElement).toBe(process);
  send({ type: "rootIcons", icons: { 42: "data:image/png;base64,AAAA" } });
  const image = process.querySelector("img")!; image.dispatchEvent(new dom.window.Event("load")); expect(image.hidden).toBe(false);
  posts.length = 0;
  (process.querySelector(".label") as HTMLButtonElement).click();
  expect(posts).toEqual([{ type: "select", nodeId: "process:42" }]);
  expect(doc.querySelector("#selection-name")?.textContent).toBe("Fixture");
  expect(doc.querySelector("#selection-type")?.textContent).toBe("Process \u00b7 2 windows");
  // A process has no path, Highlight, definitions or locator.
  expect((doc.querySelector("#selection-path") as HTMLElement).hidden || doc.querySelector("#selection-path")?.textContent === "").toBe(true);
  expect((doc.querySelector("#highlight") as HTMLElement).hidden).toBe(true);
  expect((doc.querySelector("#definitions-group") as HTMLElement).hidden).toBe(true);
  expect((doc.querySelector("#locator-panel") as HTMLElement).hidden).toBe(true);
  (process.querySelector(".toggle") as HTMLButtonElement).click();
  const search = doc.querySelector("#search") as HTMLInputElement; search.value = "Second"; search.dispatchEvent(new dom.window.Event("input"));
  expect(process.getAttribute("aria-expanded")).toBe("true");
  search.value = ""; search.dispatchEvent(new dom.window.Event("input"));
  send({ type: "children", nodeId: "a", nodes: [], expanded: true });
  expect(process.getAttribute("aria-expanded")).toBe("true");
  (doc.querySelector('[data-node-id="b"] .label') as HTMLButtonElement).click();
  expect(posts.find((post) => post.type === "select" && post.nodeId === "b")?.path?.[0]).toEqual({ controlType: "Process", automationId: "process:fixture", name: "Fixture", className: "" });
  send({ type: "roots", nodes: [b, c, u] });
  expect(doc.querySelector('[data-node-id="process:42"]')).toBe(process);
  expect(doc.querySelector('[data-node-id="a"]')).toBeNull();
  send({ type: "roots", nodes: [c, u] });
  expect(doc.querySelector('[data-node-id="process:42"]')).toBeNull();
  dom.window.close();
});


it("preserves rows and reports counts for an unchanged refresh", () => {
  const dom = new JSDOM(readFileSync("media/spy/spy.html", "utf8").replace("{{viewClass}}", "spy-view"), { runScripts: "outside-only" });
  const posts: unknown[] = [];
  Object.assign(dom.window, { acquireVsCodeApi: () => ({ postMessage: (message: unknown) => posts.push(message) }), matchMedia: () => ({ matches: false, addEventListener() {} }), requestAnimationFrame: (fn: () => void) => fn() });
  dom.window.eval(readFileSync("media/spy/treeLabels.js", "utf8") + "\n" + readFileSync("media/spy/spy.js", "utf8"));
  const send = (data: unknown) => dom.window.dispatchEvent(new dom.window.MessageEvent("message", { data }));
  const doc = dom.window.document;
  const root = { nodeId: "window", hasChildren: true, info: { controlType: "Window", name: "Fixture", processId: 42 } };
  const child = { nodeId: "child", hasChildren: false, info: { controlType: "Button", name: "Save" } };
  send({ type: "roots", nodes: [root] });
  (doc.querySelector('[data-node-id="window"] .toggle') as HTMLButtonElement).click();
  send({ type: "children", nodeId: "window", nodes: [child] });
  const row = doc.querySelector('[data-node-id="child"]');
  const scroller = doc.querySelector("#tree-region") as HTMLElement;
  scroller.scrollTop = 33;
  send({ type: "rootsDiff", nodes: [root], revision: 1, refresh: true });
  expect(posts).toContainEqual({ type: "refreshChildren", nodeId: "window", revision: 1 });
  send({ type: "childrenDiff", nodeId: "window", nodes: [child], revision: 1 });
  expect(doc.querySelector('[data-node-id="child"]')).toBe(row);
  expect(scroller.scrollTop).toBe(33);
  expect(JSON.parse((doc.querySelector("#tree") as HTMLElement).dataset.refreshCounts!)).toEqual({ added: 0, removed: 0, kept: 3, redrawn: 0 });
  expect((doc.querySelector("#refresh-counts") as HTMLElement).hidden).toBe(true);
  send({ type: "state", hasProject: true, showRefreshCounts: true });
  expect((doc.querySelector("#refresh-counts") as HTMLElement).hidden).toBe(false);
  send({ type: "rootsDiff", nodes: [root], revision: 2, refresh: true });
  send({ type: "childrenDiff", nodeId: "window", nodes: [{ ...child, info: { ...child.info, name: "Changed" } }, { ...child, nodeId: "new" }], revision: 2 });
  expect(doc.querySelector('[data-node-id="child"]')).toBe(row);
  expect(row?.textContent).toContain("Changed");
  expect(doc.querySelectorAll('[data-node-id="new"]')).toHaveLength(1);
  send({ type: "rootsDiff", nodes: [], revision: 3, refresh: true });
  expect(doc.querySelector('[data-node-id="process:42"]')).toBeNull();
  dom.window.close();
});


it("applies server sibling order without recreating rows", () => {
  const dom = new JSDOM(readFileSync("media/spy/spy.html", "utf8").replace("{{viewClass}}", "spy-view"), { runScripts: "outside-only" });
  Object.assign(dom.window, { acquireVsCodeApi: () => ({ postMessage() {} }), matchMedia: () => ({ matches: false, addEventListener() {} }), requestAnimationFrame: (fn: () => void) => fn() });
  dom.window.eval(readFileSync("media/spy/treeLabels.js", "utf8") + "\n" + readFileSync("media/spy/spy.js", "utf8"));
  const send = (data: unknown) => dom.window.dispatchEvent(new dom.window.MessageEvent("message", { data }));
  const doc = dom.window.document;
  const root = { nodeId: "window", hasChildren: true, info: { controlType: "Window", name: "Fixture", processId: 42 } };
  const item = (nodeId: string) => ({ nodeId, hasChildren: false, info: { controlType: "ListBoxItem", name: nodeId } });
  send({ type: "roots", nodes: [root] });
  (doc.querySelector('[data-node-id="window"] .toggle') as HTMLButtonElement).click();
  send({ type: "children", nodeId: "window", nodes: [item("a"), item("b"), item("c")] });
  const rows = ["a", "b", "c"].map((id) => doc.querySelector(`[data-node-id="${id}"]`));
  send({ type: "rootsDiff", nodes: [root], revision: 1, refresh: true });
  send({ type: "childrenDiff", nodeId: "window", nodes: [item("c"), item("a"), item("b")], revision: 1 });
  const ordered = Array.from(doc.querySelectorAll('[data-node-id="a"], [data-node-id="b"], [data-node-id="c"]'));
  expect(ordered.map((row) => row.getAttribute("data-node-id"))).toEqual(["c", "a", "b"]);
  expect(ordered[0]).toBe(rows[2]);
  expect(ordered[1]).toBe(rows[0]);
  expect(ordered[2]).toBe(rows[1]);
  dom.window.close();
});

it("diffs siblings and drops removed subtrees without replacing surviving rows", () => {
  const dom = new JSDOM(readFileSync("media/spy/spy.html", "utf8").replace("{{viewClass}}", "spy-view"), { runScripts: "outside-only" });
  const posts: { type: string; nodeId?: string }[] = [];
  Object.assign(dom.window, { acquireVsCodeApi: () => ({ postMessage: (message: typeof posts[number]) => posts.push(message) }), matchMedia: () => ({ matches: false, addEventListener() {} }), requestAnimationFrame: (fn: () => void) => fn() });
  dom.window.eval(readFileSync("media/spy/treeLabels.js", "utf8") + "\n" + readFileSync("media/spy/spy.js", "utf8"));
  const send = (data: unknown) => dom.window.dispatchEvent(new dom.window.MessageEvent("message", { data }));
  const doc = dom.window.document;
  const win = (id: string) => ({ nodeId: id, hasChildren: true, info: { controlType: "Window", name: id, processId: 42 } });
  const button = (id: string) => ({ nodeId: id, hasChildren: false, info: { controlType: "Button", name: "Save" } });
  send({ type: "roots", nodes: [win("a"), win("b")] });
  (doc.querySelector('[data-node-id="a"] .toggle') as HTMLButtonElement).click();
  send({ type: "children", nodeId: "a", nodes: [button("first")] });
  (doc.querySelector('[data-node-id="first"] .label') as HTMLButtonElement).click();
  send({ type: "selected", nodeId: "first", properties: { info: button("first").info, properties: {} } });
  const first = doc.querySelector('[data-node-id="first"]');
  const process = doc.querySelector('[data-node-id="process:42"]');
  posts.length = 0;
  send({ type: "rootsDiff", nodes: [win("a"), win("c")], revision: 1, refresh: true });
  send({ type: "childrenDiff", nodeId: "a", nodes: [button("new"), button("first")], revision: 1 });
  expect(doc.querySelector('[data-node-id="process:42"]')).toBe(process);
  expect(doc.querySelector('[data-node-id="b"]')).toBeNull();
  expect(doc.querySelectorAll('[data-node-id="c"]')).toHaveLength(1);
  expect(doc.querySelector('[data-node-id="first"]')).toBe(first);
  expect(first?.getAttribute("aria-selected")).toBe("true");
  expect(first?.textContent).toContain('"Save", 2');
  expect(posts.some((message) => message.type === "select")).toBe(false);
  send({ type: "rootsDiff", nodes: [win("c")], revision: 2, refresh: true });
  expect(doc.querySelector('[data-node-id="first"]')).toBeNull();
  expect(posts).toContainEqual({ type: "selectionRemoved" });
  expect(doc.querySelector('[data-node-id="process:42"]')).toBe(process);
  dom.window.close();
});


it("keeps expanded WPF rows across changing identities and incomplete refreshes", () => {
  const dom = new JSDOM(readFileSync("media/spy/spy.html", "utf8").replace("{{viewClass}}", "spy-view"), { runScripts: "outside-only" });
  const posts: unknown[] = [];
  Object.assign(dom.window, { acquireVsCodeApi: () => ({ postMessage: (message: unknown) => posts.push(message) }), matchMedia: () => ({ matches: false, addEventListener() {} }), requestAnimationFrame: (fn: () => void) => fn() });
  dom.window.eval(readFileSync("media/spy/treeLabels.js", "utf8") + "\n" + readFileSync("media/spy/spy.js", "utf8"));
  const send = (data: unknown) => dom.window.dispatchEvent(new dom.window.MessageEvent("message", { data }));
  const doc = dom.window.document;
  const root = { nodeId: "window", hasChildren: true, info: { controlType: "Window", name: "App", processId: 42 } };
  const wpf = (nodeId: string, type: string) => ({ nodeId, source: "wpf", hasChildren: true, identity: { type }, info: { controlType: type, name: "" } });
  const border = wpf("border-old", "Border"), adorner = wpf("adorner-old", "AdornerDecorator");
  send({ type: "roots", nodes: [root] });
  (doc.querySelector('[data-node-id="window"] .toggle') as HTMLButtonElement).click();
  send({ type: "children", nodeId: "window", nodes: [border] });
  (doc.querySelector('[data-node-id="border-old"] .toggle') as HTMLButtonElement).click();
  send({ type: "children", nodeId: "border-old", nodes: [adorner] });
  const row = doc.querySelector('[data-node-id="border-old"]');
  send({ type: "rootsDiff", nodes: [root], revision: 1, refresh: true });
  send({ type: "childrenDiff", nodeId: "window", nodes: [wpf("border-new", "Border")], revision: 1 });
  expect(doc.querySelector('[data-node-id="border-new"]')).toBe(row);
  expect(posts).toContainEqual({ type: "refreshChildren", nodeId: "border-new", revision: 1 });
  send({ type: "childrenDiff", nodeId: "border-new", nodes: [wpf("adorner-new", "AdornerDecorator")], revision: 1 });
  expect(doc.querySelector('[data-node-id="adorner-new"]')).not.toBeNull();
  expect(JSON.parse((doc.querySelector("#tree") as HTMLElement).dataset.refreshCounts!)).toEqual({ added: 0, removed: 0, kept: 4, redrawn: 0 });
  for (const [index, result] of [{ nodes: [] }, { nodes: [], blocked: { code: "unavailable", hint: "no" } }, { nodes: [border], nextPageToken: "more" }].entries()) {
    const revision = index + 2;
    send({ type: "rootsDiff", nodes: [root], revision, refresh: true });
    send({ type: "childrenDiff", nodeId: "window", revision, ...result });
    expect(doc.querySelector('[data-node-id="border-new"]')).toBe(row);
    expect(doc.querySelector('[data-node-id="adorner-new"]')).not.toBeNull();
    expect(JSON.parse((doc.querySelector("#tree") as HTMLElement).dataset.refreshCounts!).removed).toBe(0);
  }
  dom.window.close();
});

it("shows only one icon on process rows", () => {
  const dom = new JSDOM(readFileSync("media/spy/spy.html", "utf8").replace("{{viewClass}}", "spy-view"), { runScripts: "outside-only" });
  Object.assign(dom.window, { acquireVsCodeApi: () => ({ postMessage() {} }), matchMedia: () => ({ matches: false, addEventListener() {} }), requestAnimationFrame: (fn: () => void) => fn() });
  dom.window.eval(readFileSync("media/spy/treeLabels.js", "utf8") + "\n" + readFileSync("media/spy/spy.js", "utf8"));
  const send = (data: unknown) => dom.window.dispatchEvent(new dom.window.MessageEvent("message", { data }));
  send({ type: "roots", nodes: [{ nodeId: "window", hasChildren: true, info: { controlType: "Window", name: "App", processId: 42 } }] });
  const process = dom.window.document.querySelector('[data-node-id="process:42"]')!;
  const icon = process.querySelector(".control-icon") as HTMLElement;
  expect(icon.classList.contains("codicon-gear")).toBe(true);
  send({ type: "rootIcons", icons: { 42: "data:image/png;base64,YQ==" } });
  const image = process.querySelector(".app-icon") as HTMLImageElement;
  image.dispatchEvent(new dom.window.Event("load"));
  expect(icon.hidden).toBe(true);
  expect(image.hidden).toBe(false);
  dom.window.close();
});


it("marks apps that run as administrator, and says at the row of one it can't read what to do", () => {
  const dom = new JSDOM(readFileSync("media/spy/spy.html", "utf8").replace("{{viewClass}}", "spy-view"), { runScripts: "outside-only" });
  const posts: Record<string, unknown>[] = [];
  Object.assign(dom.window, { acquireVsCodeApi: () => ({ postMessage: (message: Record<string, unknown>) => posts.push(message) }), matchMedia: () => ({ matches: false, addEventListener() {} }), requestAnimationFrame: (fn: () => void) => fn() });
  dom.window.eval(readFileSync("media/spy/treeLabels.js", "utf8") + "\n" + readFileSync("media/spy/spy.js", "utf8"));
  const send = (data: unknown) => dom.window.dispatchEvent(new dom.window.MessageEvent("message", { data }));
  const doc = dom.window.document;
  const win = (nodeId: string, processId: number, processName: string, administrator?: string) =>
    ({ nodeId, hasChildren: true, info: { controlType: "Window", name: nodeId, processId, processName, ...(administrator ? { administrator } : {}) } });
  const nodes = [win("plain", 1, "Plain.exe"), win("orders", 2, "Orders.exe", "blocked"), win("regedit", 3, "regedit.exe", "blocked"), win("tool", 4, "Tool.exe", "readable")];
  send({ type: "roots", nodes });
  const row = (pid: number) => doc.querySelector(`[data-node-id="process:${pid}"]`) as HTMLElement;
  const marker = (pid: number) => row(pid).querySelector<HTMLImageElement>(".administrator-marker");
  const reason = (name: string) => name + " runs as administrator and VS Code doesn't, so Windows won't let the Spy read it.";
  expect([1, 2, 3, 4].map((pid) => marker(pid)?.title)).toEqual([undefined, reason("Orders"), reason("regedit"), "Tool runs as administrator."]);
  // Only an app it can read starts open, and its windows are the only ones shown.
  expect([1, 2, 3, 4].map((pid) => row(pid).getAttribute("aria-expanded"))).toEqual(["true", "false", "false", "true"]);
  expect(["plain", "orders", "regedit", "tool"].map((id) => !!doc.querySelector(`[data-node-id="${id}"]`))).toEqual([true, false, false, true]);
  const shield = "data:image/png;base64,QUJD";
  send({ type: "rootIcons", icons: {}, shield });
  expect([2, 3, 4].map((pid) => marker(pid)?.src)).toEqual([shield, shield, shield]);

  send({ type: "openBlocked", processId: 3 });
  expect([2, 3].map((pid) => row(pid).getAttribute("aria-expanded"))).toEqual(["false", "true"]);
  const message = row(3).parentElement!.querySelector(".app-blocked")!;
  expect([...message.children].map((child) => child.textContent)).toEqual([reason("regedit"), "Restart VS Code as administrator"]);
  message.querySelector("button")!.click();
  expect(posts.at(-1)).toEqual({ type: "restartAsAdministrator", name: "regedit" });

  // The next read keeps the open row and its message.
  send({ type: "roots", nodes });
  expect([row(3).getAttribute("aria-expanded"), row(3).parentElement!.querySelectorAll(".app-blocked").length]).toEqual(["true", 1]);
  dom.window.close();
});

it("reveals an in-place picked path without replacing other branches", () => {
  const dom = new JSDOM(readFileSync("media/spy/spy.html", "utf8").replace("{{viewClass}}", "spy-view"), { runScripts: "outside-only" });
  Object.assign(dom.window, { acquireVsCodeApi: () => ({ postMessage() {} }), matchMedia: () => ({ matches: false, addEventListener() {} }), requestAnimationFrame: (callback: () => void) => callback() });
  dom.window.HTMLElement.prototype.scrollIntoView = () => {};
  dom.window.eval(readFileSync("media/spy/treeLabels.js", "utf8") + "\n" + readFileSync("media/spy/spy.js", "utf8"));
  const send = (data: unknown) => dom.window.dispatchEvent(new dom.window.MessageEvent("message", { data }));
  const doc = dom.window.document;
  const node = (nodeId: string, controlType: string, name: string, hasChildren: boolean, wpfOrdinal = 1) => ({ nodeId, source: "wpf", hasChildren, info: { controlType, name, processId: 42 }, identity: { type: controlType }, wpfText: name, wpfOrdinal });
  const main = node("main", "Window", "Main", true), duplicate = node("duplicate", "Window", "Duplicate items", true);
  const other = node("other", "Border", "", true), first = node("first", "ListBoxItem", "Beta", true), second = node("second", "ListBoxItem", "Beta", true, 2), text = node("text", "TextBlock", "Beta", false);
  send({ type: "roots", nodes: [main, duplicate] });
  (doc.querySelector('[data-node-id="main"] .toggle') as HTMLButtonElement).click();
  send({ type: "children", nodeId: "main", nodes: [other] });
  const otherRow = doc.querySelector('[data-node-id="other"]');
  send({ type: "rootsDiff", nodes: [main, duplicate], revision: 1 });
  send({ type: "childrenDiff", nodeId: "duplicate", nodes: [first, second], revision: 1 });
  send({ type: "childrenDiff", nodeId: "second", nodes: [text], revision: 1 });
  send({ type: "picked", node: text });
  expect(doc.querySelector('[data-node-id="main"]')?.getAttribute("aria-expanded")).toBe("true");
  expect(doc.querySelector('[data-node-id="other"]')).toBe(otherRow);
  expect(doc.querySelector('[data-node-id="duplicate"]')?.getAttribute("aria-expanded")).toBe("true");
  expect(doc.querySelector('[data-node-id="second"]')?.getAttribute("aria-expanded")).toBe("true");
  expect(doc.querySelector('[data-node-id="text"]')?.getAttribute("aria-selected")).toBe("true");
  // The ordinal is wpf:Ordinal: the agent counted the siblings of the same type.
  expect(doc.querySelector('[data-node-id="first"]')?.textContent).toContain('"Beta", 1');
  expect(doc.querySelector('[data-node-id="second"]')?.textContent).toContain('"Beta", 2');
  dom.window.close();
});


it("does not reconcile ambiguous WPF sibling identities", () => {
  const dom = new JSDOM(readFileSync("media/spy/spy.html", "utf8").replace("{{viewClass}}", "spy-view"), { runScripts: "outside-only" });
  Object.assign(dom.window, { acquireVsCodeApi: () => ({ postMessage() {} }), matchMedia: () => ({ matches: false, addEventListener() {} }), requestAnimationFrame: (callback: () => void) => callback() });
  dom.window.HTMLElement.prototype.scrollIntoView = () => {};
  dom.window.eval(readFileSync("media/spy/treeLabels.js", "utf8") + "\n" + readFileSync("media/spy/spy.js", "utf8"));
  const send = (data: unknown) => dom.window.dispatchEvent(new dom.window.MessageEvent("message", { data }));
  const doc = dom.window.document;
  const root = { nodeId: "root", hasChildren: true, info: { controlType: "Window", name: "App", processId: 42 } };
  const item = (nodeId: string) => ({ nodeId, source: "wpf", hasChildren: true, identity: { type: "System.Windows.Controls.ListBoxItem" }, info: { controlType: "ListBoxItem", name: "" } });
  send({ type: "roots", nodes: [root] });
  send({ type: "children", nodeId: "root", nodes: [item("old-first"), item("old-second")] });
  const first = doc.querySelector('[data-node-id="old-first"]');
  const second = doc.querySelector('[data-node-id="old-second"]');
  send({ type: "rootsDiff", nodes: [root], revision: 1 });
  send({ type: "childrenDiff", nodeId: "root", nodes: [item("new-first"), item("new-second")], revision: 1 });
  expect(doc.querySelector('[data-node-id="old-first"]')).toBe(first);
  expect(doc.querySelector('[data-node-id="old-second"]')).toBe(second);
  expect(doc.querySelector('[data-node-id="new-first"]')).not.toBe(first);
  expect(doc.querySelector('[data-node-id="new-second"]')).not.toBe(second);
  dom.window.close();
});


it("keeps the preview in Properties and gives Spy the tree alone while Properties shows the object", () => {
  const html = readFileSync("media/spy/spy.html", "utf8");
  const css = readFileSync("media/spy/spy.css", "utf8");
  expect(css).toMatch(/body\.spy-view #properties-pane,\s*body\.spy-view #object-preview \{\s*display: none !important;/);
  expect(css).toMatch(/body\.spy-view\.properties-visible #splitter,\s*body\.spy-view\.properties-visible #details \{\s*display: none !important;/);
  for (const surface of ["spy-view", "properties-view"]) {
    const dom = new JSDOM(html.replace("{{viewClass}}", surface), { runScripts: "outside-only" });
    const posts: unknown[] = [];
    Object.assign(dom.window, { acquireVsCodeApi: () => ({ postMessage: (message: unknown) => posts.push(message) }), matchMedia: () => ({ matches: false, addEventListener() {} }), requestAnimationFrame: (fn: () => void) => fn() });
    dom.window.eval(readFileSync("media/spy/treeLabels.js", "utf8") + "\n" + readFileSync("media/spy/spy.js", "utf8"));
    const doc = dom.window.document;
    // One section: heading, identity, definitions, locator and preview come before the tabs.
    const sheet = doc.querySelector("#selection-sheet")!;
    expect(sheet.compareDocumentPosition(doc.querySelector("#sidebar-inspector")!) & dom.window.Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(sheet.contains(doc.querySelector("#object-preview"))).toBe(true);
    const send = (data: unknown) => dom.window.dispatchEvent(new dom.window.MessageEvent("message", { data }));
    send({ type: "propertiesVisibility", visible: true });
    expect(doc.body.classList.contains("properties-visible")).toBe(surface === "spy-view");
    send({ type: "propertiesVisibility", visible: false });
    expect(doc.body.classList.contains("properties-visible")).toBe(false);
    send({ type: "roots", nodes: [{ nodeId: "w", source: "uia", hasChildren: true, info: { controlType: "Window", name: "App", processId: 42 } }] });
    send({ type: "children", nodeId: "w", nodes: [{ nodeId: "a", source: "uia", hasChildren: false, info: { controlType: "Button", name: "A" } }], expanded: true });
    send({ type: "selected", nodeId: "a", properties: { info: { controlType: "Button", name: "A" }, properties: {}, ancestors: [] } });
    send({ type: "objectPreview", nodeId: "a", reason: "Unavailable" });
    expect((doc.querySelector("#object-preview") as HTMLElement).hidden).toBe(surface !== "properties-view");
    if (surface === "properties-view") {
      (doc.querySelector("#preview-retry") as HTMLButtonElement).click();
      expect(posts).toContainEqual({ type: "retryPreview" });
      send({ type: "selectionCleared" });
      expect((doc.querySelector("#object-preview") as HTMLElement).hidden).toBe(true);
    }
    dom.window.close();
  }
});

it("renders searchable sidebar tabs and remembers the property mode", () => {
  const dom = new JSDOM(readFileSync("media/spy/spy.html", "utf8").replace("{{viewClass}}", "properties-view"), { runScripts: "outside-only" });
  const posts: unknown[] = []; let state: Record<string, unknown> = { sidebarShowAll: false, methodsList: "net" };
  Object.assign(dom.window, { acquireVsCodeApi: () => ({ postMessage: (message: unknown) => posts.push(message), getState: () => state, setState: (next: Record<string, unknown>) => { state = next; } }), matchMedia: () => ({ matches: false, addEventListener() {} }), requestAnimationFrame: (fn: () => void) => fn() });
  dom.window.eval(["treeLabels", "actions", "spy"].map((name) => readFileSync(`media/spy/${name}.js`, "utf8")).join("\n"));
  const send = (data: unknown) => dom.window.dispatchEvent(new dom.window.MessageEvent("message", { data }));
  const doc = dom.window.document;
  const win = { nodeId: "win", source: "wpf", hasChildren: true, info: { controlType: "Window", name: "Fixture", processId: 1 } };
  const child = { nodeId: "child", source: "wpf", hasChildren: false, wpfText: "Save", wpfNameText: "Save", info: { controlType: "Button", name: "Save", isEnabled: true, rect: { left: 10, top: 20, width: 30, height: 40 } } };
  send({ type: "state", basicProperties: [...DEFAULT_BASIC_PROPERTIES], basicDefaults: [...DEFAULT_BASIC_PROPERTIES] });
  send({ type: "roots", nodes: [win] });
  send({ type: "children", nodeId: "win", nodes: [child], expanded: true });
  send({ type: "selected", nodeId: "child", properties: { source: "wpf", info: child.info, properties: { ClrFullClassName: "Example.Button", Visible: "True", Custom: "custom value" }, uiaMapped: false } });
  const names = () => [...doc.querySelectorAll<HTMLTableRowElement>("#sidebar-rows tr[data-name]")].map((row) => row.dataset.name);
  expect(names()).toEqual(["Enabled", "Height", "Label", "Parent", "Visible", "Width", "ClrClassName", "ClrFullClassName", "WPFControlName", "WPFControlOrdinalNo", "WPFControlText"]);
  expect(doc.querySelector('[data-name="WPFControlText"] td')?.textContent).toBe("Unknown");
  send({ type: "definitions", nodeId: "child", state: "ready", definitions: [{ kind: "element", qualname: "Page.save", file: "page.py", line: 1, pages: [], pageCount: 1 }] });
  expect(doc.querySelector('[data-name="MappedName"]')).toBeNull();
  (doc.querySelector('[data-name="Parent"] td button') as HTMLButtonElement).click();
  expect(posts).toContainEqual(expect.objectContaining({ type: "select", nodeId: "win" }));
  send({ type: "selected", nodeId: "child", properties: { source: "wpf", info: child.info, properties: { ClrFullClassName: "Example.Button", Custom: "custom value" }, uiaMapped: false } });
  (doc.querySelector("#sidebar-mode") as HTMLInputElement).click();
  expect(state.sidebarShowAll).toBe(true);
  // The label chain starts at the process and is built from the tree.
  const chain = 'Sys.Process("Fixture").Window("").WPFObject("Button", "Save", 1)';
  expect(doc.querySelector('[data-name="FullName"] td')?.textContent).toBe(chain);
  expect(posts).toContainEqual({ type: "generateLocator", nodeId: "child" });
  const locator = { unique: true, strategy: "automationId", helpers: [], window: { code: "Window('Name', 'Fixture')" }, code: "Button('AutomationId', 'save')" };
  send({ type: "suggestion", nodeId: "child", suggestion: locator });
  // A suggested locator does not replace the label chain.
  expect(doc.querySelector('[data-name="FullName"] td')?.textContent).toBe(chain);
  send({ type: "selectionPending", nodeId: "win" });
  send({ type: "suggestion", nodeId: "child", suggestion: locator });
  send({ type: "selected", nodeId: "win", properties: { source: "wpf", info: win.info, properties: { WPFControlText: "" }, uiaMapped: false } });
  expect(doc.querySelector('[data-name="FullName"] td')?.textContent).toBe('Sys.Process("Fixture").Window("")');
  (doc.querySelector("#sidebar-mode") as HTMLInputElement).click();
  expect(doc.querySelector('[data-name="WPFControlText"] td')?.textContent).toBe("(empty)");
  (doc.querySelector("#sidebar-mode") as HTMLInputElement).click();
  send({ type: "selected", nodeId: "child", properties: { source: "wpf", info: child.info, properties: { ClrFullClassName: "Example.Button", Custom: "custom value" }, uiaMapped: false } });
  expect(doc.querySelector("#sidebar-rows")?.textContent).not.toContain("UI Automation");
  const search = doc.querySelector("#sidebar-search") as HTMLInputElement; search.value = "custom value"; search.dispatchEvent(new dom.window.Event("input"));
  expect(names()).toEqual(["Custom"]);
  send({ type: "managedPanel", sequence: 2, visible: true, state: "ready", object: { objectId: "o", type: { fullName: "Example", assemblyName: "A", baseTypes: [] } }, rows: [{ member: { memberKey: "field:Count", name: "Count", category: "clrField", visibility: "public", readable: true, pathSegment: {}, declaringType: "Example", declaredType: "Int32" }, value: { status: "ok", scalar: 7 } }] });
  (doc.querySelector('[data-sidebar-tab="fields"]') as HTMLButtonElement).click();
  expect(names()).toEqual([]);
  search.value = "7"; search.dispatchEvent(new dom.window.Event("input")); expect(names()).toEqual(["Count"]);
  (doc.querySelector('[data-sidebar-tab="methods"]') as HTMLButtonElement).click();
  expect(posts).toContainEqual({ type: "managedMethods", action: "activate" });
  expect(doc.querySelector("#sidebar-empty")?.textContent).toContain("not loaded");
  const method = { name: "<Run>", declaringType: "Example.Base", returnType: "System.Void", visibility: "public", isStatic: true, unsupportedReason: "generic", parameters: [{ name: "count", type: "System.Int32" }] };
  send({ type: "managedPanel", sequence: 3, visible: true, state: "ready", object: { objectId: "o", type: { fullName: "Example", assemblyName: "A", baseTypes: [] } }, rows: [], methods: { status: "ready", items: [method, { ...method, parameters: [{ name: "text", type: "System.String" }] }], page: { complete: false, nextToken: true } } });
  search.value = ""; search.dispatchEvent(new dom.window.Event("input"));
  expect(names()).toEqual(["<Run>(System.Int32 count)", "<Run>(System.String text)"]);
  expect(doc.querySelector('[data-name="<Run>(System.Int32 count)"] td')?.textContent).toBe("Void");
  expect(doc.querySelector("#sidebar-rows")?.textContent).not.toContain("generic");
  expect(doc.querySelector("#sidebar-rows img")).toBeNull();
  expect(doc.querySelector("#sidebar-rows")?.textContent).toContain("Partial list");
  [...doc.querySelectorAll<HTMLButtonElement>("#sidebar-rows button")].find((button) => button.textContent === "Load more methods")!.click();
  expect(posts).toContainEqual({ type: "managedMethods", action: "more" });
  search.value = "string"; search.dispatchEvent(new dom.window.Event("input")); expect(names()).toEqual(["<Run>(System.String text)"]);
  search.value = ""; search.dispatchEvent(new dom.window.Event("input"));
  const supported = { ...method, key: "safe-key", unsupportedReason: undefined, parameters: [{ name: "count", type: "System.Int64" }] };
  send({ type: "managedPanel", sequence: 4, visible: true, state: "ready", object: { objectId: "o", type: { fullName: "Example", assemblyName: "A", baseTypes: [] } }, rows: [], methods: { status: "ready", canInvoke: true, items: [supported, method] } });
  // The options are not drawn until the method runs without them; the unsupported method cannot run and is folded.
  expect(doc.querySelector("#sidebar-rows input")).toBeNull();
  expect(names()).toEqual(["<Run>(System.Int64 count)"]);
  [...doc.querySelectorAll<HTMLButtonElement>("#sidebar-rows .sidebar-group button")].at(-1)!.click();
  const play = (name: string) => doc.querySelector<HTMLButtonElement>(`[data-name="${name}"] [data-part="run"]`)!;
  expect(play("<Run>(System.Int32 count)").disabled).toBe(true);
  const item = play("<Run>(System.Int64 count)"); expect(item.disabled).toBe(false); item.click();
  const input = doc.querySelector<HTMLInputElement>("#sidebar-rows input")!; input.value = "9223372036854775807"; input.dispatchEvent(new dom.window.Event("input"));
  play("<Run>(System.Int64 count)").click(); expect(posts).toContainEqual({ type: "managedInvoke", memberKey: "safe-key", arguments: [{ kind: "value", text: "9223372036854775807" }] });
  expect(doc.querySelectorAll("#sidebar-rows details")).toHaveLength(0);
  send({ type: "managedPanel", sequence: 5, visible: true, state: "ready", object: { objectId: "o", type: { fullName: "Example", assemblyName: "A", baseTypes: [] } }, rows: [], methods: { status: "error", items: [], page: { complete: false, nextToken: true } } });
  [...doc.querySelectorAll<HTMLButtonElement>("#sidebar-rows button")].find((button) => button.textContent === "Try again")!.click();
  expect(posts).toContainEqual({ type: "managedMethods", action: "retry" });
  dom.window.close();
});

it("offers managed row actions, tooltips, pins, and readiness controls", () => {
  const dom = new JSDOM(readFileSync("media/spy/spy.html", "utf8").replace("{{viewClass}}", "properties-view"), { runScripts: "outside-only" });
  const posts: unknown[] = []; let state: Record<string, unknown> = { sidebarShowAll: true };
  Object.assign(dom.window, { acquireVsCodeApi: () => ({ postMessage: (message: unknown) => posts.push(message), getState: () => state, setState: (next: Record<string, unknown>) => { state = next; } }), matchMedia: () => ({ matches: false, addEventListener() {} }), requestAnimationFrame: (fn: () => void) => fn() });
  dom.window.eval(readFileSync("media/spy/treeLabels.js", "utf8") + "\n" + readFileSync("media/spy/spy.js", "utf8"));
  const send = (data: unknown) => dom.window.dispatchEvent(new dom.window.MessageEvent("message", { data }));
  const doc = dom.window.document;
  const node = { nodeId: "n", source: "wpf", hasChildren: false, info: { controlType: "Button", name: "Save", processId: 1 } };
  send({ type: "roots", nodes: [node] });
  send({ type: "selected", nodeId: "n", properties: { source: "wpf", info: node.info, properties: {} } });
  send({ type: "managedPanel", sequence: 1, visible: true, state: "attach failed", failure: { code: "attachFailed", hint: "Try again" } });
  expect(doc.querySelector("#wpf-details-note")?.textContent).toContain("Try again");
  expect((doc.querySelector("#wpf-details-attach") as HTMLButtonElement).hidden).toBe(true);
  const member = { memberKey: "clr:Title", name: "Title", category: "clrProperty", visibility: "public", readable: true, pathSegment: { kind: "property", name: "Title" }, declaringType: "Example", declaredType: "String" };
  const snapshot = { type: "managedPanel", sequence: 2, visible: true, state: "ready", object: { objectId: "o", type: { fullName: "Example", assemblyName: "A", baseTypes: [] } }, bindings: [{ memberKey: "clr:Title", kind: "Binding", status: "active", path: "Name" }], rows: [{ member, value: { status: "ok", kind: "string", scalar: "Hello", runtimeType: "System.String" } }, { member: { ...member, memberKey: "clr:Secret", name: "Secret", pathSegment: { kind: "property", name: "Secret" } }, value: { status: "redacted", scalar: "secret" } }] };
  send(snapshot);
  expect((doc.querySelector("#wpf-details-note") as HTMLElement).hidden).toBe(true);
  expect((doc.querySelector("#sidebar-actions") as HTMLElement).hidden).toBe(false);
  const row = doc.querySelector('[data-name="Title"]') as HTMLTableRowElement;
  expect(doc.querySelector("#sidebar-description")).toBeNull();
  expect((row.cells[0] as HTMLElement).title).toContain("Runtime type: System.String");
  expect((row.cells[0] as HTMLElement).title).toContain("Binding: Binding; active; Name");
  row.cells[0]!.click(); row.cells[1]!.click();
  expect(posts).toContainEqual({ type: "managedCopy", kind: "value", memberKey: "clr:Title" });
  row.querySelector<HTMLButtonElement>('[aria-label="Read again"]')!.click();
  expect(posts).toContainEqual({ type: "managedRead", memberKey: "clr:Title" });
  expect(doc.querySelector("#sidebar-row-menu, .row-menu-button")).toBeNull();
  const secret = doc.querySelector('[data-name="Secret"]') as HTMLTableRowElement;
  expect(secret.textContent).not.toContain("secret");
  (doc.querySelector("#sidebar-export") as HTMLButtonElement).click(); expect(posts).toContainEqual({ type: "managedCopy", kind: "export" });
  dom.window.close();
});

const spyDom = (viewClass: "spy-view" | "properties-view") => {
  const dom = new JSDOM(readFileSync("media/spy/spy.html", "utf8").replace("{{viewClass}}", viewClass), { runScripts: "outside-only" });
  const posts: { type: string; [key: string]: unknown }[] = [];
  Object.assign(dom.window, { acquireVsCodeApi: () => ({ postMessage: (message: { type: string }) => posts.push(message), getState: () => ({}), setState() {} }), matchMedia: () => ({ matches: false, addEventListener() {} }), requestAnimationFrame: (fn: () => void) => fn() });
  dom.window.HTMLElement.prototype.scrollIntoView = () => {};
  dom.window.eval(readFileSync("media/spy/treeLabels.js", "utf8") + "\n" + readFileSync("media/spy/spy.js", "utf8"));
  const send = (data: unknown) => dom.window.dispatchEvent(new dom.window.MessageEvent("message", { data }));
  return { dom, doc: dom.window.document, posts, send };
};
// A WPF window row as the host describes it once the agent knows its root visual, and nodes below it.
const windowRow = (nodeId: string, rootType: string, xName: string, title: string, extra: Record<string, unknown> = {}) => ({ nodeId, source: "wpf", windowNode: true, hasChildren: true, info: { controlType: "Window", name: title, className: "HwndWrapper[App;;1]", processId: 42, processName: "App.exe" }, identity: { type: "Fixture." + rootType, ...(xName ? { xName } : {}) }, wpfText: title, ...extra });
const wpfNode = (nodeId: string, type: string, text: string | undefined, wpfOrdinal: number, xName = "", hasChildren = true) => ({ nodeId, source: "wpf", hasChildren, info: { controlType: type, name: text ?? "", processId: 42 }, identity: { type: "System.Windows.Controls." + type, ...(xName ? { xName } : {}) }, ...(text === undefined ? {} : { wpfText: text, wpfNameText: text }), wpfOrdinal });

it("labels WPF windows as window nodes below the process and their root visual as the only child", () => {
  const { doc, send } = spyDom("spy-view");
  const options = windowRow("w1", "SettingsView", "SettingsViewWindow", "Options");
  const plain = windowRow("w2", "MainView", "", "Main title");
  const same = windowRow("w3", "MainView", "", "Other");
  send({ type: "roots", nodes: [options, plain, same] });
  const text = (id: string) => doc.querySelector(`[data-node-id="${id}"] .label`)?.textContent;
  expect(text("process:42")).toContain('Process("App.exe")');
  expect(text("w1")).toContain('WPFObject("HwndSource: SettingsViewWindow", "Options")');
  expect(text("w2")).toContain('WPFObject("HwndSource: MainView", "Main title")');
  expect(text("w3")).toContain('WPFObject("HwndSource: MainView", "Other")');
  send({ type: "children", nodeId: "w1", nodes: [wpfNode("root", "Window", "Options", 1, "SettingsViewWindow")], expanded: true });
  send({ type: "children", nodeId: "root", nodes: [wpfNode("save", "Button", "Save", 1), wpfNode("cancel", "Button", "Cancel", 2)], expanded: true });
  expect(text("root")).toContain('WPFObject("SettingsViewWindow")');
  expect(text("cancel")).toContain('WPFObject("Button", "Cancel")');
  expect(doc.querySelector('[data-node-id="root"]')?.getAttribute("aria-level")).toBe("3");
});

it("marks labels read with template parts shown as not pasteable and tells the host about the toggle", () => {
  const { doc, posts, send } = spyDom("spy-view");
  send({ type: "roots", nodes: [windowRow("w1", "MainView", "", "Main")] });
  send({ type: "children", nodeId: "w1", nodes: [wpfNode("root", "MainView", "Main", 1)], expanded: true });
  const row = doc.querySelector('[data-node-id="root"]')!;
  const button = doc.querySelector<HTMLButtonElement>("#template-parts")!;
  expect(button.getAttribute("aria-pressed")).toBe("false");
  expect(row.classList.contains("unpasteable")).toBe(false);
  button.click();
  expect(posts).toContainEqual({ type: "showTemplateParts", enabled: true });
  send({ type: "state", showTemplateParts: true });
  expect(button.getAttribute("aria-pressed")).toBe("true");
  expect(row.classList.contains("unpasteable")).toBe(true);
  expect(row.getAttribute("aria-label")).toContain("not pasteable");
  // The process row is not part of the tree of objects: it stays as it is.
  expect(doc.querySelector('[data-node-id="process:42"]')?.classList.contains("unpasteable")).toBe(false);
  send({ type: "state", showTemplateParts: false });
  expect(row.classList.contains("unpasteable")).toBe(false);
});

it("toggles the parent boxes next to the template parts and follows the host's state", () => {
  const { doc, posts, send } = spyDom("spy-view");
  const button = doc.querySelector<HTMLButtonElement>("#parent-boxes")!;
  expect(button.previousElementSibling?.id).toBe("template-parts");
  expect([button.textContent!.trim(), button.getAttribute("aria-pressed")]).toEqual(["Parent boxes", "false"]);
  button.click();
  expect(posts).toContainEqual({ type: "showParentBoxes", enabled: true });
  expect(button.getAttribute("aria-pressed")).toBe("true");
  send({ type: "state", showParentBoxes: false });
  expect(button.getAttribute("aria-pressed")).toBe("false");
});

it("toggles the page boxes next to the parent boxes and says which pages are open", () => {
  const { doc, posts, send } = spyDom("spy-view");
  const button = doc.querySelector<HTMLButtonElement>("#page-boxes")!;
  const status = doc.querySelector<HTMLElement>("#open-pages")!;
  expect(button.parentElement!.previousElementSibling?.id).toBe("parent-boxes");
  expect([button.textContent!.trim(), button.getAttribute("aria-pressed"), status.hidden]).toEqual(["Page boxes", "false", true]);
  button.click();
  expect(posts).toContainEqual({ type: "showPageBoxes", enabled: true });
  expect([button.getAttribute("aria-pressed"), status.hidden, status.textContent]).toEqual(["true", false, "Looking for the open page…"]);
  const pages = [{ page: "LoginPage", elements: 14, onScreen: 12 }, { page: "TopBar", elements: 1, onScreen: 1 }];
  send({ type: "pageBoxes", pageBoxes: { pages } });
  expect(status.textContent).toBe("LoginPage: 12 of 14 elements on screen, TopBar: 1 of 1 element on screen");
  send({ type: "pageBoxes", pageBoxes: { pages: [] } });
  expect(status.textContent).toBe("None of your pages is open in the app.");
  send({ type: "pageBoxes", pageBoxes: { pages: [], message: "The app isn't running." } });
  expect(status.textContent).toBe("The app isn't running.");
  // A new webview learns all of it from the state. While picking there are no boxes to describe.
  send({ type: "state", showPageBoxes: true, pageBoxes: { pages: pages.slice(0, 1) } });
  expect(status.textContent).toBe("LoginPage: 12 of 14 elements on screen");
  send({ type: "state", showPageBoxes: true, picking: true });
  expect(status.hidden).toBe(true);
  send({ type: "state", showPageBoxes: false });
  expect([button.getAttribute("aria-pressed"), status.hidden]).toEqual(["false", true]);
});

it("shows how far loading the page boxes is, in words and as a bar", () => {
  const { doc, send } = spyDom("spy-view");
  const status = doc.querySelector<HTMLElement>("#open-pages")!;
  const bar = doc.querySelector<HTMLProgressElement>("#page-boxes-progress")!;
  const shown = () => [status.textContent, bar.hidden, bar.value, bar.max, status.getAttribute("aria-live")];
  send({ type: "state", showPageBoxes: true });
  expect(bar.hidden).toBe(true);
  send({ type: "pageBoxes", pageBoxes: { pages: [], progress: { done: 31, total: 77 } } });
  expect(shown()).toEqual(["Looking for the open page\u2026 31 of 77 checked", false, 31, 77, "off"]);
  send({ type: "pageBoxes", pageBoxes: { pages: [], progress: { done: 23, total: 42, pages: ["OrdersPage"] } } });
  expect(shown()).toEqual(["OrdersPage: 23 of 42 elements checked", false, 23, 42, "off"]);
  send({ type: "pageBoxes", pageBoxes: { pages: [], progress: { done: 5, total: 51, pages: ["OrdersPage", "FiltersPage"] } } });
  expect(shown()).toEqual(["2 open pages: 5 of 51 elements checked", false, 5, 51, "off"]);
  send({ type: "state", showPageBoxes: true, picking: true });
  expect([status.hidden, bar.hidden]).toEqual([true, true]);
  send({ type: "state", showPageBoxes: true, picking: false, pageBoxes: { pages: [{ page: "OrdersPage", elements: 42, onScreen: 36 }] } });
  expect([status.textContent, bar.hidden, status.getAttribute("aria-live")]).toEqual(["OrdersPage: 36 of 42 elements on screen", true, "polite"]);
});

it("offers the color of the page boxes in their button while they are on", () => {
  const { doc, posts, send } = spyDom("spy-view");
  const color = doc.querySelector<HTMLInputElement>("#page-boxes-color")!;
  expect([color.previousElementSibling?.id, color.hidden]).toEqual(["page-boxes", true]);
  send({ type: "state", showPageBoxes: true, pageBoxesColor: "#00aaff" });
  expect([color.hidden, color.value]).toEqual([false, "#00aaff"]);
  color.value = "#123456";
  color.dispatchEvent(new (doc.defaultView!.Event)("change"));
  expect(posts.filter((message) => message.type !== "ready")).toContainEqual({ type: "pageBoxesColor", color: "#123456" });
  expect(posts).not.toContainEqual(expect.objectContaining({ type: "showPageBoxes" }));
  send({ type: "state", showPageBoxes: false });
  expect(color.hidden).toBe(true);
});

it("dims the part of a label every row repeats and marks an object your pages define with a Python icon", () => {
  const { doc, send } = spyDom("spy-view");
  send({ type: "state", appPids: [42], appName: "Demo" });
  send({ type: "roots", nodes: [windowRow("w1", "MainView", "", "Main")] });
  send({ type: "children", nodeId: "w1", nodes: [wpfNode("root", "MainView", "Main", 1)], expanded: true });
  send({ type: "children", nodeId: "root", nodes: [wpfNode("save", "Button", 'Save "as", now', 1), wpfNode("cancel", "Button", "Cancel", 2)], expanded: true });
  const label = (id: string) => doc.querySelector(`[data-node-id="${id}"] .tree-name`)!;
  expect(label("save").textContent).toBe('WPFObject("Button", "Save \\"as\\", now")');
  expect(label("save").querySelector(".label-name")?.textContent).toBe('"Save \\"as\\", now"');
  expect(label("process:42").textContent).toMatch(/^Process\("/);
  expect(label("process:42").querySelector(".label-common")).toBeNull();
  send({ type: "coverage", nodeIds: ["save"], covered: { save: { count: 3, first: "MainPage.save" } } });
  const marker = doc.querySelector<HTMLElement>('[data-node-id="save"] .defined-marker')!;
  expect([marker.textContent, marker.querySelectorAll("svg path").length]).toEqual(["", 2]);
  expect([...marker.querySelectorAll("stop")].map((stop) => stop.getAttribute("stop-color"))).toEqual(["#387eb8", "#366994", "#ffe052", "#ffc331"]);
  expect(marker.getAttribute("aria-label")).toBe("Defined 3 times in your pages, for example MainPage.save");
  expect(marker.title).toBe(marker.getAttribute("aria-label"));
  expect(doc.querySelector('[data-node-id="cancel"] .defined-marker')).toBeNull();
  send({ type: "coverage", nodeIds: ["save"], covered: { save: { count: 1, first: "MainPage.save" } } });
  expect(doc.querySelectorAll('[data-node-id="save"] .defined-marker svg')).toHaveLength(1);
  expect(marker.title).toBe("Defined in your pages: MainPage.save");
  send({ type: "coverage", nodeIds: ["save"], covered: {} });
  expect(doc.querySelector(".defined-marker")).toBeNull();
  expect(label("save").textContent).toBe('WPFObject("Button", "Save \\"as\\", now")');
});

it("counts what the filter matches, without the parents shown around it", () => {
  const { doc, dom, send } = spyDom("spy-view");
  send({ type: "roots", nodes: [windowRow("w1", "MainView", "", "Main")] });
  send({ type: "children", nodeId: "w1", nodes: [wpfNode("save", "Button", "Save", 1), wpfNode("cancel", "Button", "Cancel", 2)], expanded: true });
  const search = doc.querySelector<HTMLInputElement>("#search")!;
  expect(doc.querySelector("#object-count")?.textContent).toBe("4 loaded");
  search.value = "cancel";
  search.dispatchEvent(new dom.window.Event("input"));
  expect(doc.querySelector("#object-count")?.textContent).toBe("1 of 4");
});

it("marks the rows of outlined objects with the colour of their box", () => {
  const { doc, send } = spyDom("spy-view");
  send({ type: "roots", nodes: [windowRow("w1", "MainView", "", "Main")] });
  send({ type: "children", nodeId: "w1", nodes: [wpfNode("root", "MainView", "Main", 1)], expanded: true });
  send({ type: "children", nodeId: "root", nodes: [wpfNode("save", "Button", "Save", 1), wpfNode("cancel", "Button", "Cancel", 2)], expanded: true });
  const marks = () => Object.fromEntries([...doc.querySelectorAll<HTMLElement>(".box-marker")].map((mark) =>
    [mark.closest<HTMLElement>(".node")!.dataset.nodeId, [mark.style.backgroundColor, mark.title]]));
  const blue = { color: "#1565C0", label: 'Window "Main" › MainView', nodeIds: ["w1", "root"] };
  const red = { color: "#C62828", label: 'Button "Save"', nodeIds: ["save"] };
  // An object whose row is not loaded is marked once it is.
  send({ type: "parentBoxes", boxes: [blue, { color: "#2E7D32", label: "Border", nodeIds: ["later"] }, red] });
  const outer = ["rgb(21, 101, 192)", 'Box in the application: Window "Main" › MainView'];
  const selected = ["rgb(198, 40, 40)", 'Box in the application: Button "Save"'];
  expect(marks()).toEqual({ w1: outer, root: outer, save: selected });
  expect(doc.querySelector('[data-node-id="save"] .label')?.textContent).toContain('"Save"');
  send({ type: "children", nodeId: "cancel", nodes: [wpfNode("later", "Border", "", 1)], expanded: true });
  expect(marks().later[0]).toBe("rgb(46, 125, 50)");
  // Reading the boxes again can change which objects share one.
  send({ type: "parentBoxes", boxes: [{ ...blue, nodeIds: ["w1"] }, { ...red, nodeIds: ["root"] }] });
  expect(Object.keys(marks())).toEqual(["w1", "root"]);
  expect(marks().root[0]).toBe("rgb(198, 40, 40)");
  send({ type: "parentBoxes", boxes: [] });
  expect(marks()).toEqual({});
});

it("asks for a heavier box while the mouse is over the row of an outlined object", () => {
  const { doc, posts, send } = spyDom("spy-view");
  send({ type: "roots", nodes: [windowRow("w1", "MainView", "", "Main")] });
  send({ type: "children", nodeId: "w1", nodes: [wpfNode("root", "MainView", "Main", 1)], expanded: true });
  send({ type: "children", nodeId: "root", nodes: [wpfNode("save", "Button", "Save", 1), wpfNode("cancel", "Button", "Cancel", 2)], expanded: true });
  const hovers = () => posts.filter((message) => message.type === "hoverParentBox").map((message) => message.nodeId);
  const over = (nodeId: string) =>
    doc.querySelector(`[data-node-id="${nodeId}"] .label span`)!.dispatchEvent(new doc.defaultView!.MouseEvent("mouseover", { bubbles: true }));
  over("save"); // no boxes on screen: nothing to ask for
  expect(hovers()).toEqual([]);
  const boxes = () => [{ color: "#1565C0", label: "Window", nodeIds: ["w1", "root"] }, { color: "#C62828", label: "Button", nodeIds: ["save"] }];
  send({ type: "parentBoxes", boxes: boxes() });
  expect(hovers()).toEqual(["save"]); // the mouse was already there, for example after a click on the row
  over("root");
  over("w1"); // shares its box with the row before
  over("cancel"); // has none
  expect(hovers()).toEqual(["save", "root", undefined]);
  over("save");
  doc.querySelector("#tree")!.dispatchEvent(new doc.defaultView!.MouseEvent("mouseleave"));
  expect(hovers()).toEqual(["save", "root", undefined, "save", undefined]);
  over("save");
  send({ type: "parentBoxes", boxes: boxes() }); // new boxes start without emphasis
  expect(hovers().slice(5)).toEqual(["save", "save"]);
});

it("copies the label chain and a from_label snippet of the selected object", () => {
  const { doc, posts, send } = spyDom("properties-view");
  const win = windowRow("w1", "MainView", "MainWindow", 'Say "hi"');
  const button = wpfNode("save", "Button", "it's", 2, "", false);
  send({ type: "state", basicProperties: [...DEFAULT_BASIC_PROPERTIES], basicDefaults: [...DEFAULT_BASIC_PROPERTIES] });
  send({ type: "roots", nodes: [win] });
  send({ type: "children", nodeId: "w1", nodes: [wpfNode("root", "MainView", 'Say "hi"', 1, "MainWindow")], expanded: true });
  send({ type: "children", nodeId: "root", nodes: [button, wpfNode("other", "Button", "it's", 1, "", false)], expanded: true });
  send({ type: "selected", nodeId: "save", properties: { source: "wpf", info: button.info, properties: { ClrFullClassName: "System.Windows.Controls.Button" }, uiaMapped: false } });
  (doc.querySelector("#sidebar-mode") as HTMLInputElement).click();
  const chain = 'Process("App.exe").WPFObject("HwndSource: MainWindow", "Say \\"hi\\"").WPFObject("MainWindow").WPFObject("Button", "it\'s", 2)';
  expect(doc.querySelector('[data-name="FullName"] td')?.textContent).toBe('Sys.Process("App").WPFObject("HwndSource: MainWindow").WPFObject("MainWindow").WPFObject("Button", "it\'s", 2)');
  expect(doc.querySelector('[data-name="Label"] td')?.textContent).toBe('WPFObject("Button", "it\'s", 2)');
  expect(doc.querySelector('[data-name="Parent"] td')?.textContent).toBe('WPFObject("MainWindow")');
  const chainItem = doc.querySelector<HTMLButtonElement>("#sidebar-copy-chain")!, codeItem = doc.querySelector<HTMLButtonElement>("#sidebar-copy-code")!;
  expect([chainItem.disabled, codeItem.disabled]).toEqual([false, false]);
  chainItem.click();
  codeItem.click();
  expect(posts).toContainEqual({ type: "copy", text: chain });
  // The snippet is a Python literal that reads back as the same chain.
  expect(posts).toContainEqual({ type: "copy", text: "from_label(app, '" + chain.replace(/\\/g, "\\\\").replace(/'/g, "\\'") + "')" });
  // With template parts shown the same label cannot be pasted: nothing is offered.
  send({ type: "state", showTemplateParts: true });
  send({ type: "selected", nodeId: "save", properties: { source: "wpf", info: button.info, properties: { ClrFullClassName: "System.Windows.Controls.Button" }, uiaMapped: false } });
  expect([chainItem.disabled, codeItem.disabled]).toEqual([true, true]);
  expect(doc.querySelector('[data-name="FullName"] td')?.textContent).toBe('Sys.Process("App").WPFObject("HwndSource: MainWindow").WPFObject("MainWindow").WPFObject("Button", "it\'s", 2)');
});

it("offers no copy actions for UI Automation objects", () => {
  const { doc, send } = spyDom("properties-view");
  const uia = { nodeId: "u", source: "uia", hasChildren: false, info: { controlType: "Button", name: "Save", processId: 42, processName: "App.exe" } };
  send({ type: "state", basicProperties: [...DEFAULT_BASIC_PROPERTIES], basicDefaults: [...DEFAULT_BASIC_PROPERTIES] });
  send({ type: "roots", nodes: [{ nodeId: "w", source: "uia", hasChildren: true, info: { controlType: "Window", name: "App", className: "C", processId: 42, processName: "App.exe" } }] });
  send({ type: "children", nodeId: "w", nodes: [uia], expanded: true });
  send({ type: "selected", nodeId: "u", properties: { source: "uia", info: uia.info, properties: {}, inspection: [] } });
  expect(doc.querySelector<HTMLButtonElement>("#sidebar-copy-chain")!.disabled).toBe(true);
  expect(doc.querySelector<HTMLButtonElement>("#sidebar-copy-code")!.disabled).toBe(true);
});

it.each(["spy-view", "properties-view"])("shows gone element actions in %s", (surface) => {
  const dom = new JSDOM(readFileSync("media/spy/spy.html", "utf8").replace("{{viewClass}}", surface), { runScripts: "outside-only" });
  const posts: unknown[] = [];
  Object.assign(dom.window, { acquireVsCodeApi: () => ({ postMessage: (message: unknown) => posts.push(message) }), matchMedia: () => ({ matches: false, addEventListener() {} }), requestAnimationFrame: (fn: () => void) => fn() });
  dom.window.eval(readFileSync("media/spy/treeLabels.js", "utf8") + "\n" + readFileSync("media/spy/spy.js", "utf8"));
  const send = (data: unknown) => dom.window.dispatchEvent(new dom.window.MessageEvent("message", { data }));
  send({ type: "selectionPending", nodeId: "gone" });
  send({ type: "progress", taskId: 1, target: "details", nodeId: "gone", done: true, failed: true });
  send({ type: "objectPreview", nodeId: "gone", reason: "No preview: this element is gone. Refresh Spy or pick it again." });
  send({ type: "error", message: "This element is gone (its window may have closed).", failure: { title: "This element is gone (its window may have closed).", nextStep: "Refresh the Spy tree or pick the element again.", actions: ["refresh", "pickAgain"], actionLabels: { refresh: "Refresh", pickAgain: "Pick again" }, failureId: "gone" } });
  // Said once, in the section that shows the selected object, in plain words with the host's recovery actions.
  const target = dom.window.document.querySelector("#details-empty")!;
  expect((target as HTMLElement).hidden).toBe(false);
  expect(target.textContent).toContain("This object is gone. Pick it again.");
  expect(target.textContent).not.toContain("Try again");
  expect(dom.window.document.querySelector("#hint")?.textContent).not.toContain("gone");
  const buttons = [...target.querySelectorAll("button")];
  expect(buttons.map(button => button.textContent)).toEqual(["Refresh", "Pick again"]);
  buttons.forEach(button => button.click());
  expect(posts).toContainEqual({ type: "errorAction", action: "refresh", failureId: "gone" });
  expect(posts).toContainEqual({ type: "errorAction", action: "pickAgain", failureId: "gone" });
  expect(dom.window.document.querySelector("#properties-view-status")?.textContent).toBe("");
  if (surface === "properties-view") {
    expect((dom.window.document.querySelector("#object-preview") as HTMLElement).hidden).toBe(true);
  }
  send({ type: "roots", nodes: [] });
  expect(dom.window.document.querySelector("#hint")?.textContent).not.toContain("This element is gone");
  expect(dom.window.document.querySelector("#properties-view-status")?.textContent).not.toContain("This element is gone");
  dom.window.close();
});

it("shows and clears a structured tree failure on refresh", () => {
  const { doc, send } = spyDom("spy-view");
  const failure = { code: "elementGone", title: "This element is gone.", nextStep: "Refresh or pick it again.", actions: ["refresh", "pickAgain"] };
  send({ type: "progress", taskId: 1, target: "tree", done: true, failed: true });
  send({ type: "error", message: "Not found: internal detail", failure });
  const empty = doc.querySelector<HTMLElement>("#tree-empty")!;
  expect(doc.querySelector("#tree-empty-title")?.textContent).toBe("This element is gone.");
  expect(doc.querySelector("#tree-empty-description")?.textContent).toContain("Refresh or pick it again.");
  expect([...empty.querySelectorAll(".failure-actions button")].map(button => button.textContent)).toEqual(["Refresh", "Pick again"]);
  // The empty tree says it, so the line below the tree doesn't say it again.
  expect(doc.querySelector<HTMLElement>("#hint")?.hidden).toBe(true);
  send({ type: "roots", nodes: [] });
  expect(empty.textContent).not.toContain("This element is gone.");
  expect(doc.querySelector("#hint")?.textContent).not.toContain("This element is gone.");
});

it("covers the tree only for whole-tree loads, not one row's children", () => {
  const dom = new JSDOM(readFileSync("media/spy/spy.html", "utf8").replace("{{viewClass}}", "spy-view"), { runScripts: "outside-only" });
  Object.assign(dom.window, { acquireVsCodeApi: () => ({ postMessage() {} }), matchMedia: () => ({ matches: false, addEventListener() {} }), requestAnimationFrame: (fn: () => void) => fn() });
  dom.window.eval((readFileSync("media/spy/treeLabels.js", "utf8") + "\n" + readFileSync("media/spy/spy.js", "utf8")));
  const send = (data: unknown) => dom.window.dispatchEvent(new dom.window.MessageEvent("message", { data }));
  const overlay = () => dom.window.document.getElementById("tree-overlay") as HTMLElement;
  send({ type: "roots", nodes: [{ nodeId: "window", source: "wpf", hasChildren: true, info: { controlType: "Window", name: "Fixture", processId: 42 } }] });
  (dom.window.document.querySelector('[data-node-id="window"] .toggle') as HTMLButtonElement).click();
  send({ type: "progress", taskId: 1, title: "Loading children", phase: "Reading child controls", completed: 1, total: 2, done: false, nodeId: "window", target: "tree" });
  expect(overlay().hidden).toBe(true);
  expect(dom.window.document.querySelector('[data-node-id="window"]')?.getAttribute("aria-busy")).toBe("true");
  send({ type: "progress", taskId: 1, done: true, nodeId: "window", target: "tree" });
  send({ type: "progress", taskId: 2, title: "Loading objects", phase: "Reading root windows", completed: 1, total: 2, done: false, target: "tree" });
  expect(overlay().hidden).toBe(false);
  expect(dom.window.document.getElementById("tree-overlay-title")?.textContent).toBe("Reloading objects…");
  // Reopening the last selection runs inside the load: the cover names it, with its own progress.
  send({ type: "progress", taskId: 3, title: "Reopening your last selection", phase: 'Opening Pane "Orders"', completed: 2, total: 5, done: false, target: "tree" });
  expect(dom.window.document.getElementById("tree-overlay-title")?.textContent).toBe("Reopening your last selection…");
  expect(dom.window.document.getElementById("tree-overlay-detail")?.textContent).toBe('Opening Pane "Orders" · 2/5');
  send({ type: "progress", taskId: 2, title: "Loading objects", done: true, target: "tree" });
  expect(dom.window.document.getElementById("tree-stage")?.dataset.busy).toBe("true");
  send({ type: "progress", taskId: 3, title: "Reopening your last selection", done: true, target: "tree" });
  expect(overlay().hidden).toBe(true);
  dom.window.close();
});

it("shows what is connected to a process left of its PID", () => {
  const dom = new JSDOM(readFileSync("media/spy/spy.html", "utf8").replace("{{viewClass}}", "spy-view"), { runScripts: "outside-only" });
  Object.assign(dom.window, { acquireVsCodeApi: () => ({ postMessage() {} }), matchMedia: () => ({ matches: false, addEventListener() {} }), requestAnimationFrame: (fn: () => void) => fn() });
  dom.window.eval((readFileSync("media/spy/treeLabels.js", "utf8") + "\n" + readFileSync("media/spy/spy.js", "utf8")));
  const send = (data: unknown) => dom.window.dispatchEvent(new dom.window.MessageEvent("message", { data }));
  const window = (nodeId: string, processId: number) => ({ nodeId, source: "wpf", hasChildren: true, info: { controlType: "Window", name: nodeId, processName: nodeId + ".exe", processId } });
  const row = (pid: number) => dom.window.document.querySelector(`[data-node-id="process:${pid}"]`) as HTMLElement;
  const count = (pid: number) => row(pid).querySelector(".session-count") as HTMLElement;
  send({ type: "inspectorUse", processes: { 42: { text: "2/4", label: "2 of 4 inspector connections in use", tooltip: "2 of 4" } } });
  send({ type: "roots", nodes: [window("one", 42), window("two", 43)] });
  expect(count(42).hidden).toBe(false);
  expect(count(42).textContent).toBe("2/4");
  expect(count(42).title).toBe("2 of 4");
  expect(count(42).nextElementSibling?.textContent).toBe("PID 42");
  expect(row(42).getAttribute("aria-description")).toBe("2 of 4 inspector connections in use");
  expect(count(43).hidden).toBe(true);
  send({ type: "inspectorUse", processes: { 43: { text: "1/4", label: "1 of 4 inspector connections in use", tooltip: "1 of 4" } } });
  expect([count(42).hidden, count(43).hidden, count(43).textContent]).toEqual([true, false, "1/4"]);
  expect(row(42).hasAttribute("aria-description")).toBe(false);
  expect(dom.window.document.querySelector('[data-node-id="one"] .session-count')).toBeNull();
  dom.window.close();
});

it("shows the locator each listed definition is bound to and opens its declaration and mount keyword", () => {
  const dom = new JSDOM(readFileSync("media/spy/spy.html", "utf8").replace("{{viewClass}}", "properties-view"), { runScripts: "outside-only" });
  const posts: unknown[] = [];
  Object.assign(dom.window, { acquireVsCodeApi: () => ({ postMessage: (message: unknown) => posts.push(message), getState: () => ({}), setState() {} }), matchMedia: () => ({ matches: false, addEventListener() {} }), requestAnimationFrame: (fn: () => void) => fn() });
  dom.window.eval(readFileSync("media/spy/treeLabels.js", "utf8") + "\n" + readFileSync("media/spy/spy.js", "utf8"));
  const send = (data: unknown) => dom.window.dispatchEvent(new dom.window.MessageEvent("message", { data }));
  const doc = dom.window.document;
  const file = "C:/demo/pages/main.py";
  const rightRoot = {
    id: "pages/main.py::SuggestionBox.root", qualname: "SuggestionBox.root", kind: "element", file, line: 5,
    locator: 'Element[AutomationId="SuggestionRight"]', window: 'Window[Name="Demo"]',
    override: { keyword: "root", file, line: 12, range: { start: { line: 11, character: 12 }, end: { line: 11, character: 60 } } },
    pages: ["FixturePage.right.root", "FixturePage.second.root"], pageCount: 4, bindings: [], bindingsTruncated: false,
  };
  const suggestion = {
    id: "pages/main.py::SuggestionBox.suggestion", qualname: "SuggestionBox.suggestion", kind: "element", file, line: 6,
    locator: 'Button[Name="Scoped suggestion", within=Element[AutomationId="SuggestionRight"]]',
    override: { keyword: "root", file, line: 12 }, windowOverride: { keyword: "window", file: "C:/demo/pages/other.py", line: 3 },
    pages: ["FixturePage.right.suggestion"], pageCount: 1, bindings: [], bindingsTruncated: false,
  };
  const win = { nodeId: "win", source: "wpf", hasChildren: true, info: { controlType: "Window", name: "Fixture", processId: 1 } };
  const node = { nodeId: "n", source: "wpf", hasChildren: false, info: { controlType: "Button", name: "Save", isEnabled: true } };
  send({ type: "roots", nodes: [win] });
  send({ type: "children", nodeId: "win", nodes: [node], expanded: true });
  send({ type: "selected", nodeId: "n", properties: { source: "wpf", info: node.info, properties: {}, uiaMapped: false } });
  send({ type: "definitions", nodeId: "n", state: "ready", definitions: [suggestion, rightRoot] });
  const rows = doc.querySelectorAll("#definitions-list li");
  expect(rows).toHaveLength(1); // one row per file, as before
  const main = rows[0].querySelector<HTMLButtonElement>("button.definition")!;
  // The caption names each declaration once; the locator line is the one this node is bound to.
  expect(main.querySelector(".definition-caption")?.textContent).toBe("SuggestionBox.root, SuggestionBox.suggestion");
  expect([...main.querySelectorAll(".definition-locator")].map((line) => line.textContent)).toEqual([rightRoot.locator, suggestion.locator]);
  expect(main.title).toContain('Bound as Element[AutomationId="SuggestionRight"] in Window[Name="Demo"]');
  expect(main.title).toContain("Reached as FixturePage.right.root, FixturePage.second.root and 2 more");
  main.click();
  expect(posts.at(-1)).toEqual({ type: "openDefinition", id: rightRoot.id, index: 1 });
  const keywords = [...rows[0].querySelectorAll<HTMLButtonElement>("button.definition-override")];
  expect(keywords.map((button) => button.textContent)).toEqual([
    "Open root= in main.py:12",
    "Open root= in main.py:12",
    "Open window= in other.py:3",
  ]);
  keywords[1].click();
  expect(posts.at(-1)).toEqual({ type: "openDefinition", id: suggestion.id, index: 0, target: "override" });
  keywords[2].click();
  expect(posts.at(-1)).toEqual({ type: "openDefinition", id: suggestion.id, index: 0, target: "windowOverride" });
  // A mount-only root is declared at its keyword: one place, one button.
  send({ type: "definitions", nodeId: "n", state: "ready", definitions: [{ ...rightRoot, line: 12, override: { keyword: "root", file, line: 12 } }] });
  expect(doc.querySelectorAll("#definitions-list button.definition-override")).toHaveLength(0);
  // An older server sends neither locators nor overrides: the row is as it was.
  send({ type: "definitions", nodeId: "n", state: "ready", definitions: [{ kind: "element", qualname: "Page.save", file: "page.py", line: 1, pages: [], pageCount: 1 }] });
  expect(doc.querySelectorAll("#definitions-list .definition-locator")).toHaveLength(0);
  expect(doc.querySelectorAll("#definitions-list button")).toHaveLength(1);
  dom.window.close();
});

it("offers Show Other Apps when only the selected app is shown and it isn't running", () => {
  const dom = new JSDOM(readFileSync("media/spy/spy.html", "utf8").replace("{{viewClass}}", "spy-view"), { runScripts: "outside-only" });
  const posts: unknown[] = [];
  Object.assign(dom.window, { acquireVsCodeApi: () => ({ postMessage: (message: unknown) => posts.push(message), getState: () => undefined, setState() {} }), matchMedia: () => ({ matches: false, addEventListener() {} }), requestAnimationFrame: (fn: () => void) => fn() });
  dom.window.eval((readFileSync("media/spy/treeLabels.js", "utf8") + "\n" + readFileSync("media/spy/spy.js", "utf8")));
  const send = (data: unknown) => dom.window.dispatchEvent(new dom.window.MessageEvent("message", { data }));
  send({ type: "state", hasProject: true, appRunning: false, appName: "Calculator", showOtherApps: false });
  send({ type: "roots", nodes: [] });
  const button = dom.window.document.querySelector("#empty-other-apps") as HTMLButtonElement;
  expect(dom.window.document.querySelector("#tree-empty-title")?.textContent).toBe("Application not running");
  expect(button.hidden).toBe(false);
  expect(button.textContent?.trim()).toBe("Show Other Apps");
  button.click();
  expect(posts).toContainEqual({ type: "showOtherApps", enabled: true });
  expect(dom.window.document.querySelector("#other-apps")?.getAttribute("aria-pressed")).toBe("true");
  expect(button.hidden).toBe(true);
  dom.window.close();
});
