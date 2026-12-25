import { existsSync, readFileSync } from "node:fs";
import * as path from "node:path";
import { describe, expect, it } from "vitest";
import type * as vscode from "vscode";
import { MAX_TARGET_CHARACTERS, selectTests, withTestTargets } from "../../src/testing/selection";

interface Row {
  id: string;
  parent?: Row;
  children: Map<string, Row> & { size: number };
}
/** A tree of rows: `{ "a.py": { test_x: {}, test_y: {} } }`. */
type Tree = { [name: string]: Tree };
function rows(tree: Tree, parent?: Row): Map<string, Row> {
  const result = new Map<string, Row>();
  for (const [name, inner] of Object.entries(tree)) {
    const id = !parent || parent.id === "group" ? name : `${parent.id}::${name}`;
    const row: Row = { id, parent, children: new Map() };
    row.children = rows(inner, row);
    result.set(id, row);
  }
  return result;
}
const tree = (): Map<string, Row> => rows({
  "a.py": { test_1: {}, test_2: {} },
  "b.py": { TestLogin: { test_ok: {}, test_bad: {} }, test_other: {} },
});
function select(roots: Map<string, Row>, include?: string[], exclude?: string[]) {
  const find = (id: string, from = roots): Row => {
    for (const row of from.values()) {
      if (row.id === id) return row;
      if (id.startsWith(row.id)) return find(id, row.children);
    }
    throw new Error(id);
  };
  const as = (ids?: string[]) => ids?.map((id) => find(id)) as unknown as vscode.TestItem[] | undefined;
  const result = selectTests(
    { include: as(include), exclude: as(exclude) },
    roots as unknown as vscode.TestItemCollection,
    (item) => (item.id === "group" ? undefined : "project"),
  );
  const selection = result.get("project");
  const ids = (items?: vscode.TestItem[]) => items?.map((item) => item.id) ?? [];
  return { tests: ids(selection?.items), targets: ids(selection?.targets) };
}

describe("the tests a run asks pytest for", () => {
  it("names each file once for Run All", () => {
    const { tests, targets } = select(tree());
    expect(tests).toHaveLength(5);
    expect(targets).toEqual(["a.py", "b.py"]);
  });
  it("looks through the row that groups a project's files", () => {
    const grouped = rows({ group: { "a.py": { test_1: {} } } });
    expect(select(grouped).targets).toEqual(["a.py"]);
  });
  it("keeps one test one test, even the only one in its file", () => {
    expect(select(rows({ "a.py": { test_1: {} } }), ["a.py::test_1"]).targets).toEqual(["a.py::test_1"]);
  });
  it("names a class of which every test was chosen, and the others one by one", () => {
    expect(select(tree(), ["b.py"], ["b.py::test_other"]).targets).toEqual(["b.py::TestLogin"]);
    expect(select(tree(), undefined, ["b.py::TestLogin::test_bad"])).toEqual({
      tests: ["a.py::test_1", "a.py::test_2", "b.py::TestLogin::test_ok", "b.py::test_other"],
      targets: ["a.py", "b.py::TestLogin::test_ok", "b.py::test_other"],
    });
  });
  it("asks for a test once when its file was chosen too", () => {
    for (const include of [["a.py::test_1", "a.py"], ["a.py", "a.py::test_1"]])
      expect(select(tree(), include).targets).toEqual(["a.py"]);
  });
  it("leaves out a test whose file is excluded", () => {
    expect(select(tree(), ["a.py::test_1"], ["a.py"])).toEqual({ tests: [], targets: [] });
  });
});

describe("a long list of tests", () => {
  it("goes on the command line while it fits", async () => {
    expect(await withTestTargets(["a.py", "b.py"], async (targets) => targets)).toEqual(["a.py", "b.py"]);
  });
  it("goes in a file otherwise, which is gone after the run", async () => {
    const targets = Array.from({ length: 2000 }, (_, n) => `tests/test_größe_${n}.py::test_order`);
    expect(targets.join(" ").length).toBeGreaterThan(MAX_TARGET_CHARACTERS);
    let file = "";
    await withTestTargets(targets, async (passed) => {
      expect(passed).toHaveLength(1);
      expect(passed[0].startsWith("@")).toBe(true);
      file = passed[0].slice(1);
      expect(readFileSync(file, "utf8").trimEnd().split("\n")).toEqual(targets);
    });
    expect(existsSync(path.dirname(file))).toBe(false);
  });
  it("removes the file when the run fails", async () => {
    let file = "";
    await expect(withTestTargets(["a.py"], async (passed) => {
      file = passed[0].slice(1);
      throw new Error("no");
    }, 1)).rejects.toThrow("no");
    expect(existsSync(file)).toBe(false);
  });
});
