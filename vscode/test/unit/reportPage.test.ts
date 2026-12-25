import { mkdir, mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import * as path from "node:path";
import { runInNewContext } from "node:vm";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import {
  buildReportHtml,
  readResults,
  scriptSafeJson,
  OBJECTS_LIMIT,
  TREE_TEXT_LIMIT,
} from "../../src/reportPage";

const TEMPLATE = path.resolve(__dirname, "../../../python/src/wintestkit/report/template.html");

let dir: string;
beforeEach(async () => {
  dir = await mkdtemp(path.join(tmpdir(), "wtk-report-"));
});
afterEach(async () => {
  await rm(dir, { recursive: true, force: true });
});

const save = (results: unknown) => writeFile(path.join(dir, "results.json"), JSON.stringify(results));
const embedded = (html: string): { tests: Record<string, unknown>[] } => {
  const match = /<script type="application\/json" id="wtk-data">([\s\S]*?)<\/script>/.exec(html);
  return JSON.parse(match![1]);
};

describe("report page built from results.json", () => {
  it("opens the requested test instead of a previous webview hash, and the run overview without either", async () => {
    const template = await readFile(TEMPLATE, "utf8");
    const script = template.slice(template.indexOf("function readHash("), template.indexOf("function writeHash("));
    const testId = 'tests/t.py::test_ok[a & "b"/雪]';
    const tests = [{ id: "failed", failIdx: 1, steps: [{}, {}] }, { id: testId, failIdx: -1, steps: [{}, {}, {}] }];
    const state = { view: "", sel: null as string | null, step: -1, tab: "", spacing: "", at: -1 };
    const location = { hash: "#t=failed&s=0&tab=replay&at=1.50&sp=steps" };
    const context = {
      URLSearchParams, st: state, requested: testId, location,
      byId: (id: string) => tests.find((test) => test.id === id),
      defaultStep: (test: { failIdx: number }) => (test.failIdx >= 0 ? test.failIdx : 0),
      replayTimeFor: () => 0, TAB_KEYS: ["summary", "matches", "tree", "output", "replay"],
    };
    runInNewContext(script + ";readHash(requested);", context);
    expect(state).toMatchObject({ view: "test", sel: testId, step: 0, tab: "summary", spacing: "time", at: 0 });
    runInNewContext(script + ";readHash();", context);
    expect(state).toMatchObject({ view: "test", sel: "failed", step: 0, tab: "replay", spacing: "steps", at: 1.5 });
    location.hash = "#t=failed&s=9&tab=nonsense";
    runInNewContext(script + ";readHash();", context);
    expect(state).toMatchObject({ sel: "failed", step: 1, tab: "summary" });
    location.hash = "";
    runInNewContext(script + ";readHash();", context);
    expect(state).toMatchObject({ view: "overview", sel: null });
    expect(template).toContain('readHash(decodeURIComponent(document.querySelector(\'meta[name="wtk-test"]\')?.content||\'\'))');
  });

  it("fills the template with the saved results", async () => {
    await save({ version: 1, tests: [{ id: "t.py::a", name: "a", outcome: "passed" }] });
    const html = await buildReportHtml(dir, await readFile(TEMPLATE, "utf8"));
    expect(html).not.toContain("__WTK_DATA__");
    expect(embedded(html).tests[0]).toMatchObject({ id: "t.py::a", outcome: "passed" });
  });

  it.each(["png"])("preserves %s screenshot and replay paths", async (extension) => {
    const test = {
      id: "t.py::a", outcome: "failed",
      screenshots: [`artifacts/window.${extension}`, `artifacts/desktop.${extension}`],
      steps: [{ screenshot: `artifacts/steps/1.${extension}` }],
      replay: { frames: [{ time: 0, path: `artifacts/replay/000000.${extension}` }] },
    };
    await save({ version: 1, tests: [test] });
    const html = await buildReportHtml(dir, await readFile(TEMPLATE, "utf8"));
    expect(embedded(html).tests[0]).toEqual(test);
  });

  it("keeps test content from ending the script element or being run", async () => {
    await save({ version: 1, tests: [{ id: "x", message: "</script><img src=x onerror=alert(1)>$&" }] });
    const html = await buildReportHtml(dir, "<script type=\"application/json\" id=\"wtk-data\">__WTK_DATA__</script>");
    expect(html.match(/<\/script>/g)).toHaveLength(1);
    expect(html).not.toContain("<img");
    expect(embedded(html).tests[0].message).toBe("</script><img src=x onerror=alert(1)>$&");
    expect(scriptSafeJson({ a: "<b>" })).toBe('{"a":"\\u003cb>"}');
  });

  it("embeds each UI tree from inside the report folder, capped like the Python report", async () => {
    await mkdir(path.join(dir, "artifacts"));
    await writeFile(path.join(dir, "artifacts", "tree.txt"), 'Window "App"\n');
    await writeFile(path.join(dir, "artifacts", "big.txt"), "x".repeat(TREE_TEXT_LIMIT + 10));
    await save({
      version: 1,
      tests: [
        { id: "a", treeDump: "artifacts/tree.txt" },
        { id: "b", treeDump: "artifacts/big.txt" },
        { id: "c", treeDump: "../outside.txt" },
        { id: "d", treeDump: "artifacts/missing.txt" },
        { id: "e", attempts: [{ treeDump: "artifacts/tree.txt" }] },
      ],
    });
    const tests = embedded(await buildReportHtml(dir, "<script type=\"application/json\" id=\"wtk-data\">__WTK_DATA__</script>")).tests;
    expect(tests[4].attempts).toMatchObject([{ treeText: 'Window "App"\n' }]);
    expect(tests[0]).toMatchObject({ treeText: 'Window "App"\n', treeTextTruncated: false });
    expect(tests[1].treeTextTruncated).toBe(true);
    expect((tests[1].treeText as string).length).toBe(TREE_TEXT_LIMIT);
    for (const untouched of tests.slice(2)) expect(untouched).not.toHaveProperty("treeText");
  });

  it("embeds each WPF object snapshot whole, only from inside the report folder", async () => {
    await mkdir(path.join(dir, "artifacts"));
    const snapshot = { version: 1, columns: [], objects: 1, processes: [{ pid: 1, roots: [{ t: "Window", l: "WPFObject(\"Window\")" }] }] };
    await writeFile(path.join(dir, "artifacts", "objects.json"), JSON.stringify(snapshot));
    await writeFile(path.join(dir, "artifacts", "big.json"), JSON.stringify({ pad: "x".repeat(OBJECTS_LIMIT) }));
    await writeFile(path.join(dir, "artifacts", "bad.json"), "{");
    await save({
      version: 1,
      tests: [
        { id: "a", objectsSnapshot: "artifacts/objects.json" },
        { id: "b", objectsSnapshot: "artifacts/big.json" },
        { id: "c", objectsSnapshot: "artifacts/bad.json" },
        { id: "d", objectsSnapshot: "../outside.json" },
      ],
    });
    const tests = embedded(await buildReportHtml(dir, "<script type=\"application/json\" id=\"wtk-data\">__WTK_DATA__</script>")).tests;
    expect(tests[0].objectsTree).toEqual(snapshot);
    for (const left of tests.slice(1)) expect(left).not.toHaveProperty("objectsTree");
  });

  it("rejects missing or unsupported results", async () => {
    await expect(readResults(dir)).rejects.toThrow();
    await save({ version: 2 });
    await expect(readResults(dir)).rejects.toThrow("version 1");
    await writeFile(path.join(dir, "results.json"), "[]");
    await expect(readResults(dir)).rejects.toThrow("not a JSON object");
  });
});
