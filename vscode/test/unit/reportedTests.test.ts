import { mkdtemp, rm, writeFile } from "node:fs/promises";
import * as os from "node:os";
import * as path from "node:path";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { namesOf, ReportedTests } from "../../src/reportedTests";

let dir: string;
beforeEach(async () => { dir = await mkdtemp(path.join(os.tmpdir(), "wtk-reported-")); });
afterEach(() => rm(dir, { recursive: true, force: true }));
const save = (name: string, value: unknown) => writeFile(path.join(dir, name), typeof value === "string" ? value : JSON.stringify(value));
const results = (...ids: string[]) => ({ version: 1, tests: ids.map((id) => ({ id })) });

describe("tests with a stored report", () => {
  it("answers for a test, its class and its file exactly as comparing every id would", async () => {
    const ids = ["a.py::Login::test_ok[user::x[1]]", "a.py::test_b", "dir/b.py::test_b[2]", "dir/b.py::test_b"];
    const asked = ["a.py", "a.py::Login", "a.py::Login::test_ok", "a.py::Login::test_ok[user", ids[0], "a.py::Log", "a.p", "dir", "dir/b.py", "dir/b.py::test_b", "a.py::test_", "a.py:"];
    const names = new Set(ids.flatMap((id) => [...namesOf(id)]));
    for (const name of asked)
      expect([name, names.has(name)]).toEqual([name, ids.some((id) => id === name || id.startsWith(name + "::") || id.startsWith(name + "["))]);
  });
  it("reads the short list instead of the results when there is one", async () => {
    await save("results.json", "{ not read");
    await save("tests.json", ["a.py::test_a", 3]);
    expect(await new ReportedTests().ids(dir)).toEqual(["a.py::test_a"]);
  });
  it("reads the results when there is no list", async () => {
    await save("results.json", results("a.py::test_a"));
    expect([...(await new ReportedTests().names("p", [dir]))]).toEqual(["a.py::test_a", "a.py"]);
  });
  it("reads a report once until it is written again", async () => {
    const reported = new ReportedTests();
    await save("results.json", results("a.py::test_a"));
    const first = await reported.names("p", [dir]);
    expect(await reported.names("p", [dir])).toBe(first);
    await save("results.json", results("a.py::test_a", "a.py::test_b"));
    expect(await reported.names("p", [dir])).toEqual(new Set(["a.py::test_a", "a.py", "a.py::test_b"]));
  });
  it("reads a half-written report again, and a deleted one as empty", async () => {
    const reported = new ReportedTests();
    await save("results.json", '{"version": 1, "tests": [');
    expect(await reported.ids(dir)).toEqual([]);
    await save("results.json", results("a.py::test_a"));
    expect(await reported.ids(dir)).toEqual(["a.py::test_a"]);
    await rm(path.join(dir, "results.json"));
    expect(await reported.ids(dir)).toEqual([]);
  });
});
