import { readFileSync } from "node:fs";
import * as path from "node:path";
import { JSDOM } from "jsdom";
import { describe, expect, it } from "vitest";
import { scriptSafeJson } from "../../src/reportPage";

const TEMPLATE = readFileSync(
  path.resolve(__dirname, "../../../python/src/wintestkit/report/template.html"),
  "utf8",
);

const ROOT = "C:/project";
const SUBJECT = 'Home.grid.WPFObject("DataGridColumnHeader", "Price")';
const LOCATOR =
  'Element[ClrClassName="DataGridColumnHeader", wpf:NameText="Price", depth=1, tree=objects, within=Element[WPFControlName="Grid"]]';
const MESSAGE =
  `Couldn't find ${SUBJECT} in Demo. Check its locator or open the Spy to see what's there.\n` +
  'Details: locator Element[ClrClassName="DataGridColumnHeader"]; searched in DataGrid #Grid; ' +
  'searched 3 text-bearing objects within 1 level (first 200 at most) (closest: HeaderItem "Name"); ' +
  'children of type "DataGridColumnHeader": #1 "", #2 "" (waited 10.0s)';
const DIAGNOSTIC = {
  kind: "not_found",
  message: MESSAGE,
  locator: LOCATOR,
  searchedIn: "DataGrid #Grid",
  matchCount: 0,
  candidates: [
    {
      info: { name: "Name", controlType: "HeaderItem", className: "DataGridColumnHeader", automationId: "" },
      score: 1,
      mismatches: [{ property: "wpf:NameText", expected: '"Price"', actual: "(not read)" }],
    },
  ],
};
const ERROR = { type: "ElementNotFoundError", message: MESSAGE, diagnostic: DIAGNOSTIC };
const FRAMES = [
  { file: "../tests/test_a.py", absoluteFile: `${ROOT}/tests/test_a.py`, line: 40, function: "test_a", code: "home.price_header.click()" },
  { file: "../pages/home.py", absoluteFile: `${ROOT}/pages/home.py`, line: 21, function: "price_header", code: 'return WPFObject(self.grid, "DataGridColumnHeader", "Price")' },
];

function step(seq: number, extra: object = {}) {
  return { seq, action: "click", target: `Home.b${seq}`, locator: 'Button[Name="B"]', args: {}, start: 1000 + seq, duration: 0.1, status: "passed", ...extra };
}

function page(test: object, host = false, hash = "") {
  const results = { version: 1, root: ROOT, startedAt: 999, finishedAt: 1100, duration: 101, tests: [test] };
  const messages: unknown[] = [];
  const dom = new JSDOM(TEMPLATE.replace("__WTK_DATA__", () => scriptSafeJson(results)), {
    runScripts: "dangerously",
    url: "http://localhost/index.html" + hash,
    beforeParse(window) {
      Object.assign(window, {
        matchMedia: () => ({ matches: false, addEventListener: () => {} }),
        ...(host ? { acquireVsCodeApi: () => ({ postMessage: (message: unknown) => messages.push(message) }) } : {}),
      });
    },
  });
  const document = dom.window.document;
  const texts = (selector: string) => [...document.querySelectorAll(selector)].map((node) => node.textContent?.replace(/\s+/g, " ").trim());
  return { document, texts, messages };
}

const failedTest = (steps: object[], location: object | undefined = { ...FRAMES[1], frames: FRAMES }) => ({
  id: "tests/test_a.py::test_a",
  file: "../tests/test_a.py",
  absoluteFile: `${ROOT}/tests/test_a.py`,
  line: 30,
  name: "test_a",
  outcome: "failed",
  duration: 12,
  message: MESSAGE,
  error: ERROR,
  steps,
  ...(location ? { location } : {}),
});

describe("report failure summary", () => {
  it("leads with a short headline, where it failed with its code, and the facts that explain it", () => {
    const { texts } = page(failedTest([step(1), step(2, { action: "find", target: SUBJECT, locator: LOCATOR, status: "failed", duration: 10, error: ERROR })]));
    expect(texts(".broke .headline")).toEqual([`Couldn't find ${SUBJECT} in Demo.`]);
    expect(texts(".broke .advice")).toEqual(["Check its locator or open the Spy to see what's there."]);
    expect(texts(".broke .chip")).toEqual(["Element not found", "waited 10.0 s", "step 2 of 2"]);
    expect(texts(".where .path")).toEqual(["pages/home.py:22", "tests/test_a.py:41"]);
    expect(texts(".where .code")).toEqual([FRAMES[1].code, FRAMES[0].code]);
    const facts = texts(".facts > dt");
    expect(facts).toEqual(["Where", "Looked for", "In", "Found there", "Searched", "Closest"]);
    expect(texts(".locs code")).toEqual([
      'Element[ClrClassName="DataGridColumnHeader", wpf:NameText="Price", depth=1, tree=objects]',
      'within Element[WPFControlName="Grid"]',
    ]);
    expect(texts(".facts > dd").at(-1)).toBe('HeaderItem "Name" — wpf:NameText could not be read (wanted "Price")');
  });

  it("marks the failed step with its kind and location, and the panel repeats only the headline", () => {
    const { document, texts } = page(failedTest([step(1), step(2, { action: "find", target: SUBJECT, locator: LOCATOR, status: "failed", duration: 10, error: ERROR })]));
    const failed = document.querySelector(".steps tbody tr.failed");
    expect(failed?.querySelector(".why")?.textContent).toContain("Element not found after 10.0 s at pages/home.py:22");
    expect(texts("#panel .kv.soft dd")[0]).toBe(`Couldn't find ${SUBJECT} in Demo.`);
    expect(document.querySelector("#panel")?.textContent).not.toContain("Details:");
  });

  it("adds the failure as the last step for an older run that did not record it", () => {
    const { texts } = page(failedTest([step(1), step(2)], { file: "../pages/home.py", line: 21 }));
    const rows = texts(".steps tbody tr.failed");
    expect(rows).toHaveLength(1);
    expect(rows[0]).toContain(`Couldn't find ${SUBJECT} in Demo.`);
    expect(texts(".where .path")).toEqual(["pages/home.py:22"]);
  });

  it("asks VS Code to open a source line, and links with vscode:// in a saved report", () => {
    const hosted = page(failedTest([]), true);
    (hosted.document.querySelector(".where button") as HTMLButtonElement).click();
    expect(hosted.messages).toContainEqual({ type: "wtk-open", file: `${ROOT}/pages/home.py`, line: 22 });
    const saved = page(failedTest([]));
    expect(saved.document.querySelector(".where a")?.getAttribute("href")).toBe("vscode://file/C:/project/pages/home.py:22");
  });
});

const COLUMNS = ["Standard/Label", "Standard/Visible", ".NET/ClrClassName", ".NET/WPFControlText", ".NET/wItemCount", ".NET/WinFormsControlName"];
const header = (text: string, index: number) => ({ t: "DataGridColumnHeader", l: `WPFObject("DataGridColumnHeader", "", ${index})`, v: [`WPFObject("DataGridColumnHeader", "", ${index})`, true, "DataGridColumnHeader", text, null, null] });
const OBJECTS = {
  version: 1,
  columns: COLUMNS,
  objects: 5,
  seconds: 1.2,
  truncated: true,
  reason: "more than 5 objects",
  notCaptured: ["UI Automation/HelpText"],
  processes: [{ pid: 7, process: "Demo.exe", roots: [{
    t: "MainWindow", l: 'WPFObject("HwndSource: MainWindow", "Demo")', x: "Demo", v: ['WPFObject("HwndSource: MainWindow", "Demo")', true, "MainWindow", "Demo", null, null],
    c: [{ t: "DataGrid", n: "Grid", l: 'WPFObject("Grid")', v: ['WPFObject("Grid")', true, "DataGrid", null, null, null], more: true,
      c: [header("", 1), header("", 2), { t: "TextBlock", l: 'WPFObject("TextBlock", "Price")', x: "Price", v: ['WPFObject("TextBlock", "Price")', false, "TextBlock", "Price", null, null] }] }],
  }] }],
};

describe("report UI tree with a WPF object snapshot", () => {
  const test = () => ({ ...failedTest([]), objectsTree: OBJECTS, treeText: ['Window "Demo"', '  Button "OK"'].join(String.fromCharCode(10)) });

  it("opens on the WPF objects, selecting the object the failed lookup searched in", () => {
    const { document, texts } = page(test(), false, "#p=tree");
    expect(texts("#panel .seg button")).toEqual(["WPF objects5", "UI Automation"]);
    expect(document.querySelector("#panel .psub")?.textContent).toContain("WPF object tree");
    const scope = document.querySelector(".tnode.scope");
    expect(scope?.textContent).toContain("DataGrid#Gridsearched here");
    expect(scope?.classList.contains("sel")).toBe(true);
    // Its children are listed (the scope is opened), and the cut-off is said.
    expect(texts(".ttree.wpf .tnode").filter((row) => row?.startsWith("DataGridColumnHeader"))).toHaveLength(2);
    expect(texts(".ttree.wpf .tnode").at(-1)).toContain("not captured (snapshot limit)");
    expect(texts(".tnote")).toEqual(["5 objects in 1.2s · truncated: more than 5 objects", "Not in the snapshot: UI Automation/HelpText."]);
    expect(document.querySelector(".tnode.dim")?.textContent).toContain('TextBlock"Price"');
  });

  it("shows the Basic rows of the selected object, leaving out rows that do not apply", () => {
    const { texts } = page(test(), false, "#p=tree");
    expect(texts("#panel .box .pgroup")).toEqual(["Standard", ".NET"]);
    expect(texts("#panel .box dt")).toEqual(["Label", "Visible", "ClrClassName", "WPFControlText"]);
    expect(texts("#panel .box code")).toEqual(['WPFObject("Grid")']);
  });

  it("searches types, texts and names, and still offers the UI Automation tree", () => {
    const { document, texts } = page(test(), false, "#p=tree");
    const input = document.querySelector("#panel input") as HTMLInputElement;
    input.value = "price";
    input.dispatchEvent(new document.defaultView!.Event("input"));
    expect(texts(".ttree.wpf .tnode")).toEqual(['MainWindow"Demo"', "DataGrid#Gridsearched here", 'TextBlock"Price"']);
    (document.querySelectorAll("#panel .seg button")[1] as HTMLButtonElement).click();
    expect(document.querySelector("#panel .psub")?.textContent).toContain("UI Automation tree");
    expect(document.querySelector(".ttree.wpf")).toBeNull();
  });
});
