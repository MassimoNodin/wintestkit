import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { JSDOM } from "jsdom";
import { afterEach, describe, expect, it } from "vitest";

const { isWrapper } = createRequire(import.meta.url)("../../media/spy/treeLabels.js");
const read = (file: string) => readFileSync("media/" + file, "utf8");
const doms: JSDOM[] = [];
afterEach(() => doms.splice(0).forEach((dom) => dom.window.close()));

const node = (nodeId: string, type: string, hasChildren: boolean, name = "", controlType = "Custom") => ({
  nodeId,
  hasChildren,
  source: "wpf",
  wpfText: "",
  identity: { type: "System.Windows.Controls." + type, xName: name },
  info: { controlType, name: "", automationId: name, className: type, processId: 7 },
});

function openSpy() {
  const dom = new JSDOM(read("spy/spy.html").replace("{{viewClass}}", "spy-view"), { runScripts: "outside-only" });
  doms.push(dom);
  const sent: Record<string, unknown>[] = [];
  Object.assign(dom.window, {
    acquireVsCodeApi: () => ({ postMessage: (message: Record<string, unknown>) => sent.push(message), getState: () => undefined, setState() {} }),
    matchMedia: () => ({ matches: false, addEventListener() {} }),
  });
  dom.window.eval(["spy/treeLabels", "spy/actions", "spy/spy", "tree/tree"].map((name) => read(name + ".js")).join("\n"));
  const send = (data: unknown) => dom.window.dispatchEvent(new dom.window.MessageEvent("message", { data }));
  const kids = (nodeId: string, nodes: unknown[]) => send({ type: "children", nodeId, nodes, expanded: true });
  const row = (id: string) => dom.window.document.querySelector(`[data-node-id="${id}"]`) as HTMLElement;
  const joined = (id: string) => row(id).parentElement!.classList.contains("joined");
  send({ type: "roots", nodes: [{ nodeId: "w", hasChildren: true, info: { controlType: "Window", name: "Orders", className: "HwndWrapper", processName: "Orders.exe", processId: 7 } }] });
  kids("w", [node("grid", "Grid", true)]);
  return { dom, document: dom.window.document, sent, send, kids, row, joined };
}
function openChain() {
  const spy = openSpy();
  spy.kids("grid", [node("border", "Border", true)]);
  spy.kids("border", [node("dock", "DockPanel", true)]);
  spy.kids("dock", [node("title", "TextBlock", false, "Title", "Text"), node("save", "Button", false, "Save", "Button")]);
  return spy;
}

describe("wrappers that hold one thing", () => {
  it("takes only panels, borders and presenters without a name of their own", () => {
    expect(isWrapper(node("a", "Border", true))).toBe(true);
    expect(isWrapper(node("a", "WrapPanel", true))).toBe(true);
    expect(isWrapper(node("a", "Border", true, "Frame"))).toBe(false);
    expect(isWrapper(node("a", "Button", true, "", "Button"))).toBe(false);
    expect(isWrapper(node("a", "DataGrid", true, "", "DataGrid"))).toBe(false);
    expect(isWrapper({ ...node("a", "Grid", true, "", "Window"), windowNode: true })).toBe(false);
  });
  it("shares one row, and names the wrappers in it", () => {
    const { row, joined } = openChain();
    expect([joined("grid"), joined("border"), joined("dock")]).toEqual([true, true, false]);
    expect(row("dock").querySelector(".joined-names")?.textContent).toBe("Grid\u203aBorder\u203a");
    expect(row("dock").getAttribute("aria-label")).toBe('Grid \u203a Border \u203a WPFObject("DockPanel", "")');
    expect(row("dock").getAttribute("aria-level")).toBe("3");
    expect(row("title").getAttribute("aria-level")).toBe("4");
  });
  it("splits when the wrapper holds a second thing", () => {
    const { joined, kids, row } = openChain();
    kids("border", [node("dock", "DockPanel", true), node("other", "TextBlock", false, "Other", "Text")]);
    expect([joined("grid"), joined("border")]).toEqual([true, false]);
    expect(row("dock").querySelector(".joined-names")).toBeNull();
    expect(row("border").querySelector(".joined-names")?.textContent).toBe("Grid\u203a");
  });
  it("selects a wrapper by its name in the row, and then keeps its own row", () => {
    const { document, sent, row, joined } = openChain();
    (document.querySelector('[data-joined-id="border"]') as HTMLElement).click();
    expect(sent.filter((message) => message.type === "select").at(-1)).toMatchObject({ nodeId: "border" });
    expect(joined("border")).toBe(false);
    expect(document.activeElement).toBe(row("border"));
    (row("save").querySelector(".label") as HTMLElement).click();
    expect(joined("border")).toBe(false);
  });
  it("hands the keyboard to the row that took its place, and goes back past it", () => {
    const { dom, document, row, kids } = openSpy();
    row("grid").focus();
    kids("grid", [node("border", "Border", true)]);
    expect(document.activeElement).toBe(row("border"));
    expect(document.querySelectorAll('.node[tabindex="0"]')).toHaveLength(1);
    row("border").dispatchEvent(new dom.window.KeyboardEvent("keydown", { key: "ArrowLeft", bubbles: true }));
    expect(document.activeElement).toBe(row("w"));
  });
  it("keeps a wrapper that a page defines, or that the filter finds, in a row of its own", () => {
    const { dom, document, send, joined } = openChain();
    send({ type: "coverage", nodeIds: ["border"], covered: { border: { count: 1, first: "OrdersPage.frame" } } });
    expect([joined("grid"), joined("border")]).toEqual([true, false]);
    const search = document.getElementById("search") as HTMLInputElement;
    search.value = "grid";
    search.dispatchEvent(new dom.window.Event("input"));
    expect(joined("grid")).toBe(false);
  });
});

describe("the parents of a row", () => {
  const lit = (document: Document) => [...document.querySelectorAll(".on-path")].map((row) => (row as HTMLElement).dataset.nodeId);
  it("light up for the selected row, and not for a row pointed at", async () => {
    const { dom, document, row } = openChain();
    (row("save").querySelector(".label") as HTMLElement).click();
    await Promise.resolve();
    expect(lit(document)).toEqual(["process:7", "w", "grid", "border", "dock", "save"]);
    row("w").dispatchEvent(new dom.window.MouseEvent("mouseover", { bubbles: true }));
    expect(lit(document)).toEqual(["process:7", "w", "grid", "border", "dock", "save"]);
    (row("w").querySelector(".label") as HTMLElement).click();
    await Promise.resolve();
    expect(lit(document)).toEqual(["process:7", "w"]);
  });
  it("keep only the process at the top in the Spy", () => {
    const { dom, document } = openChain();
    const scroller = document.getElementById("tree-region")!;
    Object.defineProperty(scroller, "clientHeight", { value: 200 });
    // Rows of 20px each, in document order; a wrapper that shares a row has none.
    const rows = () => [...document.querySelectorAll("#tree .node")].filter((row) => !row.parentElement!.classList.contains("joined"));
    dom.window.Element.prototype.getClientRects = function (this: Element) { return (rows().includes(this) ? [{}] : []) as never; };
    dom.window.Element.prototype.getBoundingClientRect = function (this: Element) {
      if (this === scroller) return { top: 0, bottom: 200, left: 0 } as DOMRect;
      const own = rows().filter((row) => this.contains(row));
      const at = (row?: Element) => (row ? rows().indexOf(row) * 20 - scroller.scrollTop : 0);
      return { top: at(own[0]), bottom: own.length ? at(own.at(-1)) + 20 : 0, left: 0 } as DOMRect;
    };
    scroller.scrollTop = 65;
    scroller.dispatchEvent(new dom.window.Event("scroll"));
    expect([...document.querySelectorAll(".parent-row")].map((row) => row.textContent)).toEqual(['Process("Orders.exe")']);
  });
  it("stay at the top while the tree scrolls, and lead back to themselves", () => {
    const dom = new JSDOM(`<div id="tree" style="padding: 2px 10px 8px 14px"><div class="item" role="treeitem"><div class="line" id="a"><span class="label">orders</span><span class="actions">x</span></div>
      <div class="group">${[1, 2, 3, 4, 5, 6, 7, 8].map((n) => `<div class="item leaf"><div class="line" id="r${n}">row ${n}</div></div>`).join("")}</div></div></div>`, { runScripts: "outside-only" });
    doms.push(dom);
    const { document } = dom.window;
    const tree = document.getElementById("tree")!;
    Object.defineProperty(tree, "clientHeight", { value: 100 });
    // Rows of 20px each, in document order.
    dom.window.Element.prototype.getClientRects = () => [{}] as never;
    dom.window.Element.prototype.getBoundingClientRect = function (this: Element) {
      const lines = [...tree.querySelectorAll(".line:not(.parent-row)")];
      const own = this.matches(".line") ? [this] : [...this.querySelectorAll(".line:not(.parent-row)")];
      const top = this === tree ? 0 : lines.indexOf(own[0]) * 20 - tree.scrollTop;
      return { top, bottom: this === tree ? 100 : lines.indexOf(own.at(-1)!) * 20 + 20 - tree.scrollTop, left: 0 } as DOMRect;
    };
    dom.window.eval(read("tree/tree.js"));
    expect(document.querySelector(".parent-rows")).toBeNull();
    tree.scrollTop = 60;
    tree.dispatchEvent(new dom.window.Event("scroll"));
    const parents = document.querySelector<HTMLElement>(".parent-rows")!;
    // Over the padding with margins: a transform would make the tree scroll sideways.
    expect([parents.style.marginLeft, parents.style.marginRight, parents.style.top, parents.style.transform]).toEqual(["-14px", "-10px", "-2px", ""]);
    expect(parents.getAttribute("aria-hidden")).toBe("true");
    expect([...parents.children].map((row) => row.textContent)).toEqual(["orders"]);
    expect(parents.querySelector("[id]")).toBeNull();
    (parents.firstElementChild as HTMLElement).click();
    expect(tree.scrollTop).toBe(0);
    tree.dispatchEvent(new dom.window.Event("scroll"));
    expect(document.querySelector(".parent-rows")).toBeNull();
  });
  it("are always parents of the first row below them, also where one page ends and the next begins", () => {
    const page = (name: string) => `<div class="item"><div class="line"><span class="label">${name}</span></div><div class="group">${[1, 2, 3]
      .map((n) => `<div class="item"><div class="line"><span class="label">${name}.${n}</span></div></div>`).join("")}</div></div>`;
    const dom = new JSDOM(`<div id="tree"><div class="item"><div class="line"><span class="label">pages</span></div><div class="group">${page("a")}${page("b")}${page("c")}</div></div></div>`, { runScripts: "outside-only" });
    doms.push(dom);
    const { document } = dom.window;
    const tree = document.getElementById("tree")!;
    Object.defineProperty(tree, "clientHeight", { value: 200 });
    const lines = [...tree.querySelectorAll(".line")];
    dom.window.Element.prototype.getClientRects = () => [{}] as never;
    dom.window.Element.prototype.getBoundingClientRect = function (this: Element) {
      const own = lines.filter((line) => this.contains(line));
      const at = (line: Element) => lines.indexOf(line) * 20 - tree.scrollTop;
      return (this === tree ? { top: 0, bottom: 200, left: 0 } : { top: at(own[0]), bottom: at(own.at(-1)!) + 20, left: 0 }) as DOMRect;
    };
    dom.window.eval(read("tree/tree.js"));
    const seen = new Set<string>();
    for (let scroll = 5; scroll <= 180; scroll += 5) {
      tree.scrollTop = scroll;
      tree.dispatchEvent(new dom.window.Event("scroll"));
      const pinned = [...document.querySelectorAll(".parent-row")].map((row) => row.textContent!);
      const first = lines.find((line) => line.getBoundingClientRect().bottom > pinned.length * 24 + 4)!;
      const above: string[] = [];
      for (let item = first.parentElement!.parentElement!.closest(".item"); item; item = item.parentElement!.closest(".item")) above.unshift(item.querySelector(".label")!.textContent!);
      expect(above.slice(0, pinned.length), `scrolled by ${scroll}`).toEqual(pinned);
      seen.add(pinned.join(" > "));
    }
    expect([...seen]).toEqual(expect.arrayContaining(["pages", "pages > a", "pages > b"]));
  });
});
