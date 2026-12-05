import { readFileSync } from "node:fs";
import { runInNewContext } from "node:vm";
import { expect, it } from "vitest";

it("requests reopened nested rows once after their parent is read again", () => {
  const source = readFileSync("media/spy/spy.js", "utf8");
  const start = source.indexOf("  function managedRows(fields, root)");
  const end = source.indexOf("  sidebarTabs.forEach", start);
  const messages: unknown[] = [];
  const member = (name: string) => ({ name, memberKey: name, category: "clrProperty", visibility: "public", readable: true, pathSegment: { kind: "property" } });
  const value = { status: "ok", kind: "object" };
  const parent = { id: "1", member: member("Parent"), value, children: [{ id: "2", member: member("Child"), value, children: [] }] };
  const snapshot = { rows: [parent], bindings: [] };
  const context = { sidebarSearch: { value: "" }, sidebarShowAll: true, managedSnapshot: snapshot, expandedManaged: new Set(['["","Parent"]', '["","Parent","Child"]']), requestedManaged: new Set(), managedReadable: () => true, managedValueText: () => "", post: (type: string, data: object) => messages.push({ type, ...data }) };
  const render = runInNewContext(source.slice(start, end) + "\nmanagedRows", context);
  render(false);
  parent.children = [{ id: "3", member: member("Child"), value, children: undefined as unknown as never[] }];
  render(false); render(false);
  expect(messages).toEqual([{ type: "managedExpand", memberKey: "Child", scope: "1" }]);
});
