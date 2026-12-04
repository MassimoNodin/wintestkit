import { readFileSync } from "node:fs";
import { JSDOM } from "jsdom";
import { expect, it } from "vitest";

it("reads indexed rows and retains their drafts across redraws", () => {
  const dom = new JSDOM(readFileSync("media/spy/spy.html", "utf8").replace("{{viewClass}}", "spy-view"), { runScripts: "outside-only" });
  const posts: unknown[] = [];
  Object.assign(dom.window, { acquireVsCodeApi: () => ({ postMessage: (message: unknown) => posts.push(message), getState: () => ({ sidebarShowAll: true }), setState() {} }), matchMedia: () => ({ matches: false, addEventListener() {} }), requestAnimationFrame: (fn: () => void) => fn() });
  dom.window.eval(readFileSync("media/spy/treeLabels.js", "utf8") + "\n" + readFileSync("media/spy/spy.js", "utf8"));
  const send = (data: unknown) => dom.window.dispatchEvent(new dom.window.MessageEvent("message", { data }));
  const info = { controlType: "Button", name: "Fixture", processId: 1 };
  const properties = { source: "wpf", info, properties: {}, indexedHelpers: [{ name: "wValue", parameters: [{ name: "Row", type: "int" }, { name: "Column", type: "int" }] }] };
  send({ type: "roots", nodes: [{ nodeId: "n", source: "wpf", hasChildren: false, info }] });
  send({ type: "selected", nodeId: "n", properties });
  const doc = dom.window.document;
  const row = (name: string) => doc.querySelector(`[data-name="${name}"]`) as HTMLTableRowElement;
  row("wValue(Row, Column)").click();
  let inputs = doc.querySelectorAll<HTMLInputElement>(".invoke-field input");
  inputs[0].value = "2"; inputs[0].dispatchEvent(new dom.window.Event("input"));
  inputs[1].value = "3"; inputs[1].dispatchEvent(new dom.window.Event("input"));
  send({ type: "allProperties", nodeId: "n", properties });
  inputs = doc.querySelectorAll<HTMLInputElement>(".invoke-field input"); expect(inputs[0].value).toBe("2");
  (doc.querySelector("#invoke-submit") as HTMLButtonElement).click();
  expect(posts).toContainEqual({ type: "helperRead", name: "wValue", arguments: [2, 3] });
  send({ type: "helperReadResult", nodeId: "n", name: "wValue", value: "cell" });
  expect(row("wValue(Row, Column)").textContent).toContain("cell");
  send({ type: "helperReadResult", nodeId: "n", name: "wValue", error: "bad index" });
  expect(row("wValue(Row, Column)").querySelector(".error")?.textContent).toBe("bad index");
  const member = { memberKey: "idx", name: "Item", category: "clrProperty", readable: true, visibility: "public", pathSegment: { kind: "property", name: "Item" }, parameters: [{ name: "index", type: "System.Int32" }] };
  send({ type: "managedPanel", sequence: 1, visible: true, state: "ready", object: { objectId: "o", type: { fullName: "Example", assemblyName: "A", baseTypes: [] } }, rows: [{ member }] });
  row("Item[Int32 index]").click();
  const input = doc.querySelector<HTMLInputElement>(".invoke-field input")!; input.value = "4"; input.dispatchEvent(new dom.window.Event("input"));
  (doc.querySelector("#invoke-submit") as HTMLButtonElement).click();
  expect(posts).toContainEqual({ type: "managedIndexRead", memberKey: "idx", arguments: [{ kind: "value", text: "4" }] });
  send({ type: "managedPanel", sequence: 2, visible: true, state: "ready", object: { objectId: "o", type: { fullName: "Example", assemblyName: "A", baseTypes: [] } }, rows: [{ member: { ...member, unsupportedReason: "Unsupported type" } }] });
  expect((row("Item[Int32 index]").querySelector("button[aria-label='Enter…']") as HTMLButtonElement).disabled).toBe(true);
  dom.window.close();
});

