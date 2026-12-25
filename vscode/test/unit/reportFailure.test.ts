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

function page(test: { id: string; [key: string]: unknown }, host = false, hash = "#t=" + encodeURIComponent(test.id), globals: object = {}) {
  const results = { version: 1, root: ROOT, startedAt: 999, finishedAt: 1100, duration: 101, tests: [test] };
  const messages: unknown[] = [];
  const dom = new JSDOM(TEMPLATE.replace("__WTK_DATA__", () => scriptSafeJson(results)), {
    runScripts: "dangerously",
    url: "http://localhost/index.html" + hash,
    beforeParse(window) {
      Object.assign(window, {
        matchMedia: () => ({ matches: false, addEventListener: () => {} }),
        ...(host ? { acquireVsCodeApi: () => ({ postMessage: (message: unknown) => messages.push(message) }) } : {}),
        ...globals,
      });
    },
  });
  const document = dom.window.document;
  const texts = (selector: string) => [...document.querySelectorAll(selector)].map((node) => node.textContent?.replace(/\s+/g, " ").trim());
  return { document, texts, messages, window: dom.window };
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
  const failing = () => failedTest([step(1), step(2, { action: "find", target: SUBJECT, locator: LOCATOR, status: "failed", duration: 10, error: ERROR })]);

  it("leads with a short headline, where it failed with its code, and the facts that explain it", () => {
    const { texts } = page(failing());
    expect(texts(".callout .headline")).toEqual([`Couldn't find ${SUBJECT} in Demo.`]);
    expect(texts(".callout .advice")).toEqual(["Check its locator or open the Spy to see what's there."]);
    expect(texts(".callout .chip")).toEqual(["Element not found"]);
    expect(texts(".where .path")).toEqual(["pages/home.py:22", "tests/test_a.py:41"]);
    expect(texts(".where .code")).toEqual([FRAMES[1].code, FRAMES[0].code]);
    expect(texts(".facts > dt")).toEqual(["Where", "Looked for", "In", "Found there", "Searched", "Closest"]);
    expect(texts(".locs code")).toEqual([
      'Element[ClrClassName="DataGridColumnHeader", wpf:NameText="Price", depth=1, tree=objects]',
      'within Element[WPFControlName="Grid"]',
    ]);
    expect(texts(".facts .closest")).toEqual(['HeaderItem "Name"']);
    expect(texts(".closest-line > span:first-child")).toEqual(['HeaderItem "Name": wpf:NameText could not be read (wanted "Price")']);
    expect(texts(".closest-line .links button")).toEqual(["Compare with your locator"]);
  });

  it("opens the failed test on its failing step, marked with its kind and how long it waited", () => {
    const { document, texts } = page(failing());
    expect(texts(".step.sel .nm")).toEqual([`find ${SUBJECT}`]);
    expect(document.querySelector(".step.failed .why")?.textContent).toBe("Element not found after 10.0 s");
    expect(texts("#dhead h2")).toEqual([`Step 2 · find ${SUBJECT}`]);
    expect(document.querySelector('#dtabs [aria-selected="true"]')?.textContent).toBe("Summary");
  });

  it("compares the closest match with the locator on the Candidates tab, without the raw details", () => {
    const { document, texts } = page(failing(), false, "#t=" + encodeURIComponent("tests/test_a.py::test_a") + "&tab=matches");
    expect(texts(".dbody .sec")).toEqual(["Closest of 3 text-bearing objects within 1 level (first 200 at most)"]);
    expect(texts(".cand .mh .mono")).toEqual(['HeaderItem "Name"']);
    expect(texts(".cmp .v")).toEqual(['wpf:NameText "Price"', "wpf:NameText could not be read"]);
    expect(document.querySelector("#dbody")?.textContent).not.toContain("Details:");
  });

  it("explains why a tab has nothing for a step that did not fail", () => {
    const { document, texts } = page(failing(), false, "#t=" + encodeURIComponent("tests/test_a.py::test_a") + "&s=0&tab=matches");
    expect(texts("#dhead h2")).toEqual(["Step 1 · click Home.b1"]);
    expect(texts(".unavailable b")).toEqual(["Only the step that failed has candidates"]);
    expect(document.querySelector('[data-k="tab-matches"]')?.getAttribute("aria-disabled")).toBe("true");
  });

  it("calls elements that share nothing with the locator candidates, not matches", () => {
    const wanted = [{ property: "id", expected: '"PrintButton"', actual: '"UpButton"' }];
    const button = (name: string, automationId: string) => ({ info: { name, controlType: "Button", className: "Button", automationId }, score: 0, mismatches: wanted });
    const diagnostic = { kind: "not_found", locator: 'Window[Name="Demo"] >> Button[AutomationId="PrintButton"]', searchedIn: "Demo", matchCount: 0,
      candidates: [button("Line up", "UpButton"), button("Line down", "DownButton")] };
    const message = `Couldn't find Home.print. Check its locator.\nDetails: locator Button; searched in Demo; searched 29 elements (first 200 objects within 12 levels at most) (closest: Button "Line up" — id differs)`;
    const error = { type: "ElementNotFoundError", message, diagnostic };
    const test = (changes: object = {}) => ({ ...failedTest([step(1, { action: "click", target: "Home.print", status: "failed", error })]), message, error: { ...error, diagnostic: { ...diagnostic, ...changes } } });
    const { document, texts } = page(test());
    expect(texts(".closest-line")).toEqual(["None is close to your locatorSee all 2 candidates"]);
    (document.querySelector(".closest-line button") as HTMLButtonElement).click();
    expect(texts('[data-k="tab-matches"]')).toEqual(["Candidates2"]);
    expect(texts(".none-close b")).toEqual(['Nothing has the AutomationId "PrintButton".']);
    expect(texts(".none-close p")).toEqual(["29 elements searched. These are the same type:"]);
    expect(texts(".cand .mh")).toEqual(['Button "Line up"UpButton', 'Button "Line down"DownButton']);
    expect(document.querySelector(".cand .rank, .cand .pct, .cand .tie, .cand.on")).toBeNull();
    // A row still opens to compare its properties.
    (document.querySelector('[data-k="cand-1"]') as HTMLButtonElement).click();
    expect(texts(".cand.on .cmp .v")).toEqual(['id "PrintButton"', 'id "UpButton"']);

    const other = page(test({ locator: 'Edit[AutomationId="PrintButton"]' }), false, "#t=" + encodeURIComponent("tests/test_a.py::test_a") + "&tab=matches");
    expect(other.texts(".none-close p")).toEqual(["29 elements searched. These were there:"]);
    const several = page(test({ kind: "ambiguous", matchCount: 2 }), false, "#t=" + encodeURIComponent("tests/test_a.py::test_a") + "&tab=matches");
    expect(several.texts('[data-k="tab-matches"]')).toEqual(["Matches2"]);
    expect(several.texts(".dbody .sec")).toEqual(["2 elements matched"]);
  });

  it("asks about a near miss instead of saying that nothing is close", () => {
    const candidate = (info: object, ...mismatches: [string, string, string][]) => ({ info, score: 0, mismatches: mismatches.map(([property, expected, actual]) => ({ property, expected, actual })) });
    const id = "FancyAutomationIdd";
    const near = candidate({ name: "Fancy action", controlType: "Button", className: "Button", automationId: "FancyAutomationId" }, ["id", `"${id}"`, '"FancyAutomationId"']);
    const far = candidate({ name: "Ready", controlType: "Text", className: "TextBlock", automationId: "ActionEffect" }, ["id", `"${id}"`, '"ActionEffect"']);
    const show = (candidates: object[], hint?: string, tab = "") => {
      const message = `Couldn't find Main.fancy.\nDetails: locator Element; searched in Demo; searched 144 elements`;
      const error = { type: "ElementNotFoundError", message, diagnostic: { kind: "not_found", locator: `Element[AutomationId="${id}"]`, searchedIn: "Demo", matchCount: 0, candidates, ...(hint ? { hint } : {}) } };
      return page({ ...failedTest([step(1, { status: "failed", error })]), message, error }, false, "#t=" + encodeURIComponent("tests/test_a.py::test_a") + tab);
    };
    const hint = 'did you mean Element("AutomationId", "FancyAutomationId") in window "Demo"?';
    const { texts } = show([near, far], hint);
    expect(texts(".closest-line")).toEqual(['Button "Fancy action" has the AutomationId "FancyAutomationId". Did you mean that one?Compare all 2 candidates']);
    expect(texts("dt")).not.toContain("Hint");
    // The Candidates tab opens the one it is about.
    expect(show([far, near], hint, "&tab=matches").texts(".cand.on .cmp .v")).toEqual([`id "${id}"`, 'id "FancyAutomationId"']);

    // A hint about something that isn't among the candidates, such as an element of another window.
    const elsewhere = 'did you mean Element("AutomationId", "FancyAutomationId") in window "Settings"?';
    const none = show([far], elsewhere);
    expect(none.texts(".closest-line")).toEqual(["None is close to your locatorSee the candidate"]);
    expect(none.texts(".facts dd").at(-1)).toBe(elsewhere);

    // The name instead of the ID, and texts that differ only in a number, which are no typo.
    const named = candidate({ name: "Save order", controlType: "Button", className: "Button", automationId: "Save" }, ["name", '"Save ordr"', '"Save order"']);
    expect(show([named]).texts(".closest-line")[0]).toContain('Button #Save has the Name "Save order". Did you mean that one?');
    expect(show([candidate({ name: "Row 2", controlType: "Button" }, ["name", '"Row 1"', '"Row 2"'])]).texts(".closest-line")[0]).toContain("None is close");
  });

  it("adds the failure as the last step for an older run that did not record it", () => {
    const { texts } = page(failedTest([step(1), step(2)], { file: "../pages/home.py", line: 21 }));
    const rows = texts(".step.failed");
    expect(rows).toHaveLength(1);
    expect(rows[0]).toContain(`Couldn't find ${SUBJECT} in Demo.`);
    expect(texts("#dhead h2")).toEqual(["Outside any step"]);
    expect(texts(".where .path")).toEqual(["pages/home.py:22"]);
  });

  it("asks VS Code to open a source line, and links with vscode:// in a saved report", () => {
    const hosted = page(failedTest([]), true);
    (hosted.document.querySelector(".where button") as HTMLButtonElement).click();
    expect(hosted.messages).toContainEqual({ type: "wtk-open", file: `${ROOT}/pages/home.py`, line: 22 });
    const saved = page(failedTest([]));
    expect(saved.document.querySelector(".where a")?.getAttribute("href")).toBe("vscode://file/C:/project/pages/home.py:22");
  });

  it("shows a failed check's expected and actual once, and names the element it read", () => {
    const message = 'Home.total didn\'t satisfy "6" after 3 s. Check the element, or wait longer with timeout=.\n  Check: expect(Home.total).to_have_text("6")\n' +
      '  Expected: "6"\n  Actual: "5"\n  Locator: Text[AutomationId="Total"]';
    const error = { type: "ExpectationError", message };
    const { texts } = page({ ...failedTest([step(1, { action: "expect.to_have_text", target: "Home.total", args: { expected: "6" }, status: "failed", error })]), message, error });
    expect(texts(".step.sel .nm")).toEqual(['check Home.total has text "6"']);
    expect(texts(".facts > dt")).toEqual(["Where", "Expected", "Actual", "Element"]);
    expect(texts(".facts > dd.diff")).toEqual(['"6"', '"5"']);
    expect(texts(".facts .mono")).toContain('Text[AutomationId="Total"]');
  });

  it("names a plain assert outside any step by its line, and reads its two sides as actual and expected", () => {
    const message = "assert ['a', 'b'] == ['a', 'c']\n  At index 1 diff: 'b' != 'c'";
    const error = { type: "AssertionError", message };
    const { texts } = page({ ...failedTest([], { ...FRAMES[0], code: "assert letters == WANTED" }), message, error });
    expect(texts(".step.failed .nm")).toEqual(["assert letters == WANTED"]);
    expect(texts(".steps .pane-heading .end")).toEqual(["1 step · 12.0 s"]);
    expect(texts(".callout .advice")).toEqual(["At index 1 diff: 'b' != 'c'"]);
    expect(texts(".facts > dd.diff")).toEqual(["['a', 'c']", "['a', 'b']"]);
  });
});

describe("report step names", () => {
  const named = (steps: object[]) => {
    const test = { id: "tests/test_c.py::test_c", file: "../tests/test_c.py", line: 1, name: "test_c", outcome: "passed", duration: 1, steps };
    return page(test).texts(".steps .step .nm");
  };

  it("names positive and negated matcher families and hides secret values", () => {
    const cases = [
      ["to_exist", "exists", "does not exist", undefined],
      ["to_be_visible", "is visible", "is not visible", undefined],
      ["to_be_enabled", "is enabled", "is not enabled", undefined],
      ["to_have_value", 'has value "blue green blue"', 'does not have value "blue green blue"', "blue green blue"],
      ["to_contain_text", 'contains text "blue"', 'does not contain text "blue"', "blue"],
      ["to_match_text", 'matches text "blue"', 'does not match text "blue"', "blue"],
      ["to_have_text", "has text", "does not have text", "***"],
    ];
    const steps = cases.flatMap(([method, , , value], index) => [
      step(index * 2, { action: `expect.${method}`, target: "Page.element", args: { expected: value } }),
      step(index * 2 + 1, { action: `expect.not_${method}`, target: "Page.element", args: { expected: value } }),
    ]);
    expect(named(steps)).toEqual(cases.flatMap(([, positive, negative]) => [
      `check Page.element ${positive}`, `check Page.element ${negative}`,
    ]));
  });

  it("reads each step as the test wrote it, keeping hidden input hidden", () => {
    expect(named([
      step(1, { action: "app.start", target: "Demo" }),
      step(2, { action: "type", target: "Home.name", args: { text: "***", clear: true, keys: false } }),
      step(3, { action: "select", target: "Home.list", args: { item: "Fabrikam" } }),
      step(4, { action: "expect.not_to_be_visible", target: "Home.spinner" }),
      step(5, { action: "step", target: "Add 12 and 30" }),
      step(6, { action: "double_click", target: "Home.row", args: { mode: "input" } }),
      step(7, { action: "Flows.open_order", target: "1042" }),
    ])).toEqual([
      "Start Demo and verify it is running",
      "type into Home.name",
      'select "Fabrikam" in Home.list',
      "check Home.spinner is not visible",
      "Add 12 and 30",
      "double click Home.row",
      "Flows.open_order 1042",
    ]);
  });
});

describe("report layout", () => {
  const passed = (extra: object = {}) => ({ id: "tests/test_b.py::test_b", file: "../tests/test_b.py", line: 3, name: "test_b", outcome: "passed", duration: 2, steps: [step(1), step(2)], ...extra });

  it("opens on the run overview: failures with their reason, every test, and the run facts", () => {
    const results = { version: 1, root: ROOT, startedAt: 999, finishedAt: 1100, duration: 101, command: "pytest tests",
      environment: { machine: "BOX", python: "3.13.1" }, tests: [passed(), failedTest([])] };
    const dom = new JSDOM(TEMPLATE.replace("__WTK_DATA__", () => scriptSafeJson(results)), {
      runScripts: "dangerously", url: "http://localhost/index.html",
      beforeParse(window) { Object.assign(window, { matchMedia: () => ({ matches: false, addEventListener: () => {} }) }); },
    });
    const document = dom.window.document;
    const texts = (selector: string) => [...document.querySelectorAll(selector)].map((node) => node.textContent?.replace(/\s+/g, " ").trim());
    expect(texts(".ov-head h1")).toEqual(["Run overview"]);
    expect(texts(".failures .frow .nm")).toEqual(["test_a"]);
    expect(texts(".failures .frow .why")).toEqual([`Element not found: Couldn't find ${SUBJECT} in Demo.`]);
    expect(texts(".alltests .row .nm")).toEqual(["tests/test_b.py", "test_b", "tests/test_a.py", "test_a"]);
    expect(texts(".runfacts dt")).toEqual(["Started", "Finished", "Duration", "Command", "Folder", "Computer", "Python"]);
    // The test list starts folded to its strip, since All tests already lists them.
    expect(document.querySelector("#body")?.classList.contains("list-closed")).toBe(true);
    (document.querySelector(".failures .frow") as HTMLButtonElement).click();
    expect(texts(".thead h1")).toEqual(["test_a"]);
    expect(document.querySelector("#body")?.classList.contains("list-closed")).toBe(false);
  });

  it("opens a passed test on its first step, with each log entry under the step it was written in", () => {
    const entries = [
      { level: "warning", text: "Slow save", details: {}, timestamp: 1002.05 },
      { level: "info", text: "Form after the edit", details: {}, timestamp: 1002.5, picture: "artifacts/pictures/a.webp" },
    ];
    const { document, texts } = page(passed({ log: entries }));
    expect(texts(".step.sel .n")).toEqual(["1"]);
    expect(texts('.step[data-step="1"] .badges .tag').map((tag) => tag?.trim())).toEqual(["1", "1"]);
    (document.querySelector('.step[data-step="1"]') as HTMLElement).click();
    (document.querySelector('[data-k="tab-output"]') as HTMLButtonElement).click();
    expect(texts(".log li > div > span:not(.sr)")).toEqual(["Slow save", "Form after the edit"]);
    // In a saved report the picture opens in this browser tab, not a new one.
    const link = document.querySelector(".log a.pic");
    expect(link?.getAttribute("href")).toBe("artifacts/pictures/a.webp");
    expect(link?.hasAttribute("target")).toBe(false);
  });

  it("asks VS Code to open a logged picture in the report's own editor group", () => {
    const entry = { level: "info", text: "Picture", details: {}, timestamp: 1001.05, picture: "artifacts/pictures/a.webp" };
    const { document, messages } = page(passed({ log: [entry] }), true, "#t=" + encodeURIComponent("tests/test_b.py::test_b") + "&tab=output");
    (document.querySelector(".log button.pic") as HTMLButtonElement).click();
    expect(messages).toContainEqual({ type: "wtk-open-artifact", path: "artifacts/pictures/a.webp" });
    expect(document.querySelector("#export-html")).not.toBeNull();
    expect(document.querySelector("#theme-toggle")).toBeNull();
  });

  it("plays the replay from the selected step and moves the step selection with it", () => {
    const replay = { startedAt: 1000.5, duration: 3, frames: [{ time: 0, path: "artifacts/replay/0.png" }, { time: 0.6, path: "artifacts/replay/1.png" }, { time: 1.6, path: "artifacts/replay/2.png" }] };
    const { document, texts } = page(passed({ replay }), false, "#t=" + encodeURIComponent("tests/test_b.py::test_b") + "&s=1&tab=replay");
    expect(document.querySelector(".stage img")?.getAttribute("src")).toBe("artifacts/replay/1.png");
    expect(texts(".nowstep")).toEqual(["Step 2 · click Home.b2"]);
    (document.querySelector('[data-k="rprev"]') as HTMLButtonElement).click();
    expect(texts(".step.sel .n")).toEqual(["1"]);
    expect(document.querySelector(".stage img")?.getAttribute("src")).toBe("artifacts/replay/0.png");
    expect(document.defaultView?.location.hash).toContain("tab=replay");
  });

  describe("interactions on the replay", () => {
    const placed = (time: number, name: string, extra: object = {}) => ({ time, path: `artifacts/replay/${name}.webp`, left: 50, top: 50, width: 400, height: 300, ...extra });
    const click = { time: 1002.8, kind: "click", x: 150, y: 120, button: "left", count: 1, target: { left: 100, top: 100, width: 100, height: 40 } };
    // Frame 3 ("pre") was taken after the click asked for it and before its input went out at 2.3 s.
    const frames = [placed(0, "0"), placed(0.6, "1"), placed(1.6, "2"), placed(2.25, "pre"), placed(2.6, "3", { after: [2] })];
    const own = [{ step: 2, interaction: 0, at: 2.3, before: 3, capturedAt: 2.27 }];
    const replay = { startedAt: 1000.5, duration: 3, frames, actions: own };
    const withActs = (interactions: object[], shown: object[], hash: string, globals: object = {}, actions: object[] = own) =>
      page(passed({ steps: [step(1), step(2, { duration: 1, interactions })], replay: { ...replay, frames: shown, actions } }), false,
        "#t=" + encodeURIComponent("tests/test_b.py::test_b") + hash, globals);
    const open = (hash: string, shown: object[] = frames, actions: object[] = own) => withActs([click], shown, hash, {}, actions);
    const style = (node: Element | null) => (node as HTMLElement | null)?.style;
    const img = (document: Document) => document.querySelector(".stage img") as HTMLImageElement;
    const load = (document: Document) => img(document).dispatchEvent(new (document.defaultView as unknown as typeof globalThis).Event("load"));
    const atOf = (document: Document) => Number(new URLSearchParams(document.defaultView?.location.hash.slice(1)).get("at"));
    // The playhead's position: the replay lasts 3 s, so its left edge is at/3 of the track.
    const headAt = (document: Document) => (Number.parseFloat(style(document.querySelector(".track .head"))?.left ?? "") / 100) * 3;
    const button = (document: Document, key: string) => document.querySelector(`[data-k="${key}"]`) as HTMLButtonElement;

    it("opens a step on its first action, outlined on the picture taken just before the input", () => {
      const { document, texts } = open("&s=1&tab=replay");
      expect(document.defaultView?.location.hash).toContain("at=2.300");
      expect(img(document).getAttribute("src")).toBe("artifacts/replay/pre.webp");
      expect(document.querySelector(".acts")?.children).toHaveLength(0); // not until that picture is on screen
      load(document);
      const box = document.querySelector(".acts .box");
      expect(box?.classList.contains("soon")).toBe(false);
      expect([style(box)?.left, style(box)?.width]).toEqual(["12.5%", "25%"]);
      expect(Number.parseFloat(style(box)?.top ?? "")).toBeCloseTo((50 / 300) * 100, 3);
      // Only the element is outlined; the caption names the action.
      expect(document.querySelector(".acts")?.children).toHaveLength(1);
      expect(texts(".nowstep")).toEqual(["Step 2 · click Home.b2 · Click"]);
      expect(document.querySelectorAll(".track .ticks i")).toHaveLength(1);
      button(document, "racts").click();
      expect(document.querySelector(".acts")?.children).toHaveLength(0);
      expect(document.querySelector(".track .ticks")?.hasAttribute("hidden")).toBe(true);
    });

    it("shows the action coming, dashed, from when its picture was taken", () => {
      const { document, texts } = open("&s=1&tab=replay&at=2.27");
      expect(img(document).getAttribute("src")).toBe("artifacts/replay/pre.webp");
      load(document);
      expect(document.querySelector(".acts .box")?.classList.contains("soon")).toBe(true);
      expect(texts(".nowstep")).toEqual(["Step 2 · click Home.b2 · before Click"]);
      expect(open("&s=1&tab=replay&at=2.20").document.querySelector(".stage img")?.getAttribute("src")).toBe("artifacts/replay/2.webp");
    });

    it("shows the result after the input, naming the action but not drawing it there", () => {
      const { document, texts } = open("&s=1&tab=replay&at=2.70");
      expect(img(document).getAttribute("src")).toBe("artifacts/replay/3.webp");
      load(document);
      expect(document.querySelector(".acts")?.children).toHaveLength(0);
      expect(texts(".nowstep")).toEqual(["Step 2 · click Home.b2 · after Click"]);
    });

    it("never draws an action on a picture that wasn't taken for it", () => {
      const missing = [{ step: 2, interaction: 0, at: 2.3, missing: "timeout" }];
      const { document, texts } = open("&s=1&tab=replay&at=2.30", frames, missing);
      expect(img(document).getAttribute("src")).toBe("artifacts/replay/pre.webp"); // the last one taken
      load(document);
      expect(document.querySelector(".acts")?.children).toHaveLength(0);
      expect(texts(".nowstep")).toEqual(["Step 2 · click Home.b2 · Click (no picture of the screen before it: the screen could not be captured in time)"]);
      const outside = open("&s=1&tab=replay&at=2.30", frames, [{ ...own[0], outside: true }]);
      load(outside.document);
      expect(outside.document.querySelector(".acts")?.children).toHaveLength(0);
      expect(outside.texts(".nowstep")).toEqual(["Step 2 · click Home.b2 · Click (not in the recorded picture)"]);
      const hidden = withActs([{ time: 1002.8, kind: "select", hidden: true }], frames, "&s=1&tab=replay&at=2.30");
      load(hidden.document);
      expect(hidden.texts(".nowstep")).toEqual(["Step 2 · click Home.b2 · Select (the element wasn't visible)"]);
    });

    it("keeps the window in place when a frame reaches past it, such as an open list", () => {
      // The picture before the click has a list open that hangs 100 px below the window.
      const tall = [placed(0, "0"), placed(0.6, "1"), placed(1.6, "2"), placed(2.25, "pre", { height: 400 }), placed(2.6, "3", { after: [2] })];
      const loaded = (document: Document) => {
        load(document);
        return [img(document).style.top, img(document).style.width, img(document).style.height];
      };
      const before = open("&s=1&tab=replay&at=1.00", tall).document;
      expect(style(before.querySelector(".stage .frame"))?.getPropertyValue("--ar")).toBe("1");
      expect(loaded(before)).toEqual(["0%", "100%", "75%"]);
      const during = open("&s=1&tab=replay&at=2.30", tall).document;
      expect(loaded(during)).toEqual(["0%", "100%", "100%"]);
      expect(Number.parseFloat(style(during.querySelector(".acts .box"))?.top ?? "")).toBeCloseTo((50 / 400) * 100, 3);
    });

    it("draws actions in the colour the test was recorded with", () => {
      const colour = (document: Document) => [".stage", ".track"].map((at) => style(document.querySelector(at))?.getPropertyValue("--act"));
      const tinted = page(passed({ steps: [step(1), step(2, { duration: 1, interactions: [click] })], replay: { ...replay, color: "#D6409F" } }), false,
        "#t=" + encodeURIComponent("tests/test_b.py::test_b") + "&s=1&tab=replay").document;
      expect(colour(tinted)).toEqual(["#D6409F", "#D6409F"]);
      // Without one, or with anything but #RRGGBB, the stylesheet's blue stays.
      const plain = page(passed({ steps: [step(1), step(2, { duration: 1, interactions: [click] })], replay: { ...replay, color: "red;x:y" } }), false,
        "#t=" + encodeURIComponent("tests/test_b.py::test_b") + "&s=1&tab=replay").document;
      expect(colour(plain)).toEqual(["", ""]);
    });

    it("outlines a small square at the point when the element's bounds weren't recorded", () => {
      const bare = withActs([{ time: 1002.8, kind: "click", x: 150, y: 120, button: "left", count: 1 }], frames, "&s=1&tab=replay&at=2.30");
      load(bare.document);
      const spot = bare.document.querySelector(".acts .spot");
      expect([bare.document.querySelector(".acts .box"), style(spot)?.left]).toEqual([null, "25%"]);
      expect(Number.parseFloat(style(spot)?.top ?? "")).toBeCloseTo((70 / 300) * 100, 3);
      const drag = withActs([{ ...click, kind: "drag", toX: 300, toY: 200 }], frames, "&s=1&tab=replay&at=2.30");
      load(drag.document);
      expect([...(drag.document.querySelector(".acts")?.children ?? [])].map((node) => node.getAttribute("class") ?? node.tagName)).toEqual(["svg", "box", "spot"]);
      expect(style(drag.document.querySelector(".acts .spot"))?.left).toBe("62.5%");
      expect(drag.texts(".nowstep")).toEqual(["Step 2 · click Home.b2 · Drag"]);
    });

    it("shows a whole-screen recording from its video, in the replay and as a step's screen", () => {
      const clip = { path: "artifacts/replay/000000.mp4" };
      const video = [placed(0, "0", { ...clip, offset: 0 }), placed(1.6, "1", { ...clip, offset: 1.6 }), placed(2.25, "2", { ...clip, offset: 2.2667 }), placed(2.6, "3", { ...clip, offset: 2.6, after: [2] })];
      const { document, texts } = open("&s=1&tab=replay&at=2.30", video, [{ ...own[0], before: 2 }]);
      const player = document.querySelector(".stage video") as HTMLVideoElement;
      expect([player.hidden, player.getAttribute("src")]).toEqual([false, clip.path]);
      expect(img(document).hidden).toBe(true);
      // Until the video has reached that moment, the action is only named.
      expect(document.querySelector(".acts")?.children).toHaveLength(0);
      expect(texts(".nowstep")).toEqual(["Step 2 · click Home.b2 · Click"]);
      const summary = open("&s=1", video).document;
      expect(summary.querySelector(".shot video")?.getAttribute("src")).toBe(clip.path);
      expect(summary.querySelector(".shot img")).toBeNull();
    });

    it("says what happened in the caption when a recording can't place it", () => {
      const unplaced = frames.map(({ time, path }) => ({ time, path }));
      const { document, texts } = open("&s=1&tab=replay&at=2.30", unplaced);
      load(document);
      expect(document.querySelector(".acts")?.children).toHaveLength(0);
      expect(texts(".nowstep")).toEqual(["Step 2 · click Home.b2 · Click"]);
    });

    it("shows the first frame after a step as its screen, and says when only an earlier one exists", () => {
      const { document, texts } = open("&s=1");
      expect(document.querySelector(".shot img")?.getAttribute("src")).toBe("artifacts/replay/3.webp");
      expect(texts(".shot .cap > span:first-child")).toEqual(["Screen after this step"]);
      (document.querySelector('.step[data-step="0"]') as HTMLElement).click();
      expect(texts(".shot .cap > span:first-child")).toEqual(["Last screen recorded before this step ended"]);
    });

    it("moves between actions, stopping on the picture taken just before each", () => {
      // The expand at 2.4 s has its own picture, taken at 2.35 s after the click's list opened.
      const expand = { time: 1002.9, kind: "expand", target: { left: 100, top: 100, width: 100, height: 40 } };
      const both = [...frames.slice(0, 4), placed(2.35, "mid"), frames[4]];
      const actions = [own[0], { step: 2, interaction: 1, at: 2.4, before: 4 }];
      const { document, texts, window } = withActs([click, expand], both, "&s=0&tab=replay&at=1.00", {}, actions);
      expect(texts(".step.sel .n")).toEqual(["1"]);
      button(document, "ranext").click();
      expect(atOf(document)).toBe(2.3);
      expect(img(document).getAttribute("src")).toBe("artifacts/replay/pre.webp");
      expect(texts(".step.sel .n")).toEqual(["2"]);
      button(document, "ranext").click();
      expect(atOf(document)).toBe(2.4);
      expect(img(document).getAttribute("src")).toBe("artifacts/replay/mid.webp");
      button(document, "ranext").click();
      expect(atOf(document)).toBe(2.4);
      button(document, "raprev").click();
      expect(atOf(document)).toBe(2.3);
      button(document, "raprev").click();
      expect(atOf(document)).toBe(2.3);
      document.dispatchEvent(new window.KeyboardEvent("keydown", { key: "ArrowRight", shiftKey: true, bubbles: true }));
      expect(atOf(document)).toBe(2.4);
    });

    it("stops playback on each action's picture once it is on screen, unless turned off", () => {
      const played = (slow: boolean) => {
        const queued: ((now: number) => void)[] = [];
        const requestAnimationFrame = (callback: (now: number) => void) => queued.push(callback);
        const { document, window } = withActs([click], frames, "&s=1&tab=replay&at=2.20", { requestAnimationFrame, cancelAnimationFrame: () => {} });
        if (!slow) button(document, "rslow").click();
        const start = window.performance.now();
        window.performance.now = () => start; // playback reads its own start time, which must match on a slow machine too
        const tick = (ms: number) => queued.splice(0).forEach((callback) => callback(start + ms));
        button(document, "rplay").click();
        tick(150); // passes the click at 2.3 s
        const stops = [headAt(document)];
        tick(2000); // its picture hasn't loaded yet: still waiting for it
        stops.push(headAt(document));
        load(document);
        tick(2100);
        tick(2500); // on screen for 0.4 s
        stops.push(headAt(document));
        tick(2800); // 0.7 s: playback moves on
        tick(2900);
        stops.push(headAt(document));
        button(document, "rplay").click();
        return stops;
      };
      const [crossed, waiting, shown, after] = played(true);
      expect(crossed).toBeCloseTo(2.3, 4);
      expect(waiting).toBeCloseTo(2.3, 4);
      expect(shown).toBeCloseTo(2.3, 4);
      expect(after).toBeGreaterThan(2.35);
      expect(played(false)[0]).toBeCloseTo(2.35, 2); // goes straight past it
    });

    it("keeps the play button's icon in place while playing, so a press on the icon still pauses", () => {
      const queued: ((now: number) => void)[] = [];
      const requestAnimationFrame = (callback: (now: number) => void) => queued.push(callback);
      const { document, window } = withActs([click], frames, "&s=1&tab=replay&at=0", { requestAnimationFrame, cancelAnimationFrame: () => {} });
      button(document, "rplay").click();
      const icon = button(document, "rplay").querySelector("svg");
      expect(icon).not.toBeNull();
      queued.splice(0).forEach((tick) => tick(window.performance.now() + 100));
      expect(button(document, "rplay").querySelector("svg")).toBe(icon);
      expect(button(document, "rplay").textContent).toBe("Pause");
      icon?.dispatchEvent(new window.MouseEvent("click", { bubbles: true }));
      expect(button(document, "rplay").textContent).toBe("Play");
    });

    it("dims the stage while a picture is still loading", async () => {
      const { document } = open("&s=1&tab=replay&at=2.30");
      const frame = document.querySelector(".stage .frame") as HTMLElement;
      expect(frame.classList.contains("pending")).toBe(false); // a quick swap does not flicker
      await new Promise((resolve) => setTimeout(resolve, 200));
      expect(frame.classList.contains("pending")).toBe(true);
      load(document);
      expect(frame.classList.contains("pending")).toBe(false);
      expect(img(document).style.width).toBe("100%");
    });

    it("says why a recorded screen video can't be shown, in the replay and the step's screen", () => {
      const clip = { path: "artifacts/replay/000000.mp4" };
      const video = [placed(0, "0", { ...clip, offset: 0 }), placed(2.6, "1", { ...clip, offset: 2.6, after: [2] })];
      const { document, texts, window } = withActs([click], video, "&s=1&tab=replay&at=2.40", {}, [{ ...own[0], before: 0 }]);
      document.querySelector(".stage video")?.dispatchEvent(new window.Event("error"));
      expect(texts(".stage .media-error")).toEqual([
        "The recorded screen can't be shown here: the video could not be loaded. Open the report's index.html in a web browser to watch it.",
      ]);
      expect((document.querySelector(".stage .frame") as HTMLElement).hidden).toBe(true);
      const summary = withActs([click], video, "&s=1");
      summary.document.querySelector(".shot video")?.dispatchEvent(new summary.window.Event("error"));
      expect(summary.document.querySelector(".shot video")).toBeNull();
      expect(summary.texts(".shot .still-error")).toEqual(["The recorded screen can't be shown here. Open the report in a web browser to see it."]);
    });

    it("counts the keys typed as characters without saying which", () => {
      const unplaced = frames.map(({ time, path }) => ({ time, path }));
      const typed = { time: 1002.8, kind: "keys", count: 7 };
      expect(withActs([typed], unplaced, "&s=1&tab=replay&at=2.30").texts(".nowstep")).toEqual(["Step 2 · click Home.b2 · Press 7 keys"]);
      const shortcut = { time: 1002.8, kind: "keys", keys: "Ctrl+S" };
      expect(withActs([shortcut], unplaced, "&s=1&tab=replay&at=2.30").texts(".nowstep")).toEqual(["Step 2 · click Home.b2 · Press Ctrl+S"]);
    });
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
  const TREE = "#t=" + encodeURIComponent("tests/test_a.py::test_a") + "&tab=tree";

  it("opens on the WPF objects, down to the object the failed lookup searched in", () => {
    const { document, texts } = page(test(), false, TREE);
    expect(texts(".treebar .seg button")).toEqual(["WPF objects5", "UI Automation"]);
    expect(document.querySelector(".treeabout")?.textContent).toContain("WPF object tree");
    const scope = document.querySelector(".trow.scope");
    expect(scope?.textContent).toContain("DataGrid#Gridsearched here");
    // Nothing is selected until the reader picks a row.
    expect(document.querySelector(".trow.sel")).toBeNull();
    expect(document.querySelector(".tprops")).toBeNull();
    // Its children are listed (the scope is opened), and the cut-off is said.
    expect(texts('.uitree[data-kind="wpf"] .trow').filter((row) => row?.startsWith("DataGridColumnHeader"))).toHaveLength(2);
    expect(texts('.uitree[data-kind="wpf"] .trow').at(-1)).toContain("not captured (snapshot limit)");
    expect(texts(".tnote")).toEqual(["Truncated at 5 objects: more than 5 objects.", "Not in the snapshot: UI Automation/HelpText."]);
    expect(document.querySelector(".trow.dim")?.textContent).toContain('TextBlock"Price"');
  });

  it("shows the Basic rows of the selected object, leaving out rows that do not apply", () => {
    const { document, texts } = page(test(), false, TREE);
    (document.querySelector(".trow.scope") as HTMLElement).click();
    expect(texts(".tprops .pgroup")).toEqual(["Standard", ".NET"]);
    expect(texts(".tprops dt")).toEqual(["Label", "Visible", "ClrClassName", "WPFControlText"]);
    expect(texts(".tprops code")).toEqual(['WPFObject("Grid")']);
  });

  it("searches types, texts and names, and still offers the UI Automation tree", () => {
    const { document, texts } = page(test(), false, TREE);
    const input = document.querySelector(".treebar input") as HTMLInputElement;
    input.value = "price";
    input.dispatchEvent(new document.defaultView!.Event("input"));
    expect(texts('.uitree[data-kind="wpf"] .trow')).toEqual(['MainWindow"Demo"', "DataGrid#Gridsearched here", 'TextBlock"Price"']);
    expect(texts(".treebar .search .ct")).toEqual(["1 match"]);
    expect((document.activeElement as HTMLInputElement).value).toBe("price");
    (document.querySelectorAll(".treebar .seg button")[1] as HTMLButtonElement).click();
    expect(document.querySelector(".treeabout")?.textContent).toContain("UI Automation tree");
    expect(document.querySelector('.uitree[data-kind="wpf"]')).toBeNull();
  });

  it("marks an object only when it is the candidate", () => {
    const text = (extra: object = {}) => ({ t: "TextBlock", l: 'WPFObject("TextBlock", "Ready")', x: "Ready", v: [], ...extra });
    const info = (runtimeId: string, name: string, className = "TextBlock", controlType = "Text") => ({ runtimeId, name, className, controlType, automationId: "" });
    const marked = (roots: object[], infos: object[], changes: object = {}, candidates?: string[]) => {
      const diagnostic = { ...DIAGNOSTIC, searchedIn: "Demo", candidates: infos.map((one, i) => ({ info: one, score: i ? 0 : 1, mismatches: [{ property: "id", expected: '"Total"', actual: '"Other"' }] })), ...changes };
      const objectsTree = { ...OBJECTS, truncated: false, processes: [{ pid: 7, process: "Demo.exe", roots: [{ t: "MainWindow", l: "", v: [], c: roots }] }], ...(candidates ? { candidates } : {}) };
      const { document } = page({ ...failedTest([]), objectsTree, error: { ...ERROR, diagnostic } }, false, TREE);
      return [...document.querySelectorAll(".uitree .trow")].map((row, i) => [i, /closest|candidate \d|match \d/.exec(row.textContent ?? "")?.[0]]).filter(([, mark]) => mark);
    };
    const button = { t: "FancyButton", l: "", x: "Fancy action", v: [], r: "7.1" };
    // The snapshot says which object it is, although three of them look alike and the button has a type of its own.
    expect(marked([text(), text({ r: "7.2" }), text(), button], [info("7.1", "Fancy action", "Button", "Button"), info("7.2", "Ready")], {}, ["7.1", "7.2"]))
      .toEqual([[2, "candidate 2"], [4, "closest"]]);
    // An object that the snapshot knows but didn't reach isn't replaced by one that looks like it.
    expect(marked([text()], [info("7.2", "Ready")], {}, ["7.2"])).toEqual([]);
    // An older report has no such names: a mark when only one can be meant, else none.
    expect(marked([text(), text(), text()], [info("7.2", "Ready")])).toEqual([]);
    expect(marked([text({ x: "Total" }), text()], [info("7.2", "Ready")])).toEqual([[2, "closest"]]);
    expect(marked([text(), text()], [info("7.2", "Ready"), info("7.3", "Ready")], { kind: "ambiguous", matchCount: 2 })).toEqual([[1, "match 1"], [2, "match 2"]]);
  });

  it("keeps the tree on the failing step and says so on the others", () => {
    const { texts } = page({ ...test(), steps: [step(1)] }, false, "#t=" + encodeURIComponent("tests/test_a.py::test_a") + "&s=0&tab=tree");
    expect(texts(".unavailable b")).toEqual(["The UI tree belongs to the failing step"]);
    expect(texts(".unavailable")[0]).toContain("It was saved when the test failed.");
  });
});
