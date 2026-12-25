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

function passed(name: string, extra: object = {}) {
  return { id: `tests/test_a.py::${name}`, file: "../tests/test_a.py", line: 3, name, outcome: "passed", duration: 1, steps: [], ...extra };
}

function page(run: object, tests: object[], hash = "") {
  const results = { version: 1, root: ROOT, startedAt: 999, finishedAt: 1100, duration: 101, tests, ...run };
  const dom = new JSDOM(TEMPLATE.replace("__WTK_DATA__", () => scriptSafeJson(results)), {
    runScripts: "dangerously",
    url: "http://localhost/index.html" + hash,
    beforeParse: (window) => void Object.assign(window, { matchMedia: () => ({ matches: false, addEventListener: () => {} }) }),
  });
  const document = dom.window.document;
  const texts = (selector: string) => [...document.querySelectorAll(selector)].map((node) => node.textContent?.replace(/\s+/g, " ").trim());
  const press = (selector: string, label: string) =>
    ([...document.querySelectorAll(selector)].find((node) => node.textContent?.includes(label)) as HTMLElement).click();
  return { document, texts, press, window: dom.window };
}

describe("report of a test that ran again", () => {
  const evidence = { duration: 1, screenshots: [], stdout: "", stderr: "", log: [], capturedLog: "" };
  const step = (target: string, status: string) => ({ seq: 1, action: "step", target, locator: "", args: {}, start: 1000, duration: 0.1, status });
  const failure = (message: string) => ({ ...evidence, outcome: "failed", message, error: { type: "AssertionError", message }, steps: [step("open the order", "failed")] });
  const flaky = () => passed("test_flaky", { attempts: [failure("the total was 0")], steps: [step("check the total", "passed")] });
  const broken = () => ({ ...passed("test_broken"), ...failure("not saved"), attempts: [failure("not saved"), failure("not saved")] });

  it("counts it once, by its last attempt, and lists the ones that passed only after a rerun", () => {
    const { texts } = page({}, [flaky(), broken(), passed("test_good")]);
    expect(texts(".counts > span")).toEqual(["2passed", "1failed", "0skipped", "1after a rerun"]);
    expect(texts(".failures .frow .nm")).toEqual(["test_broken"]);
    expect(texts(".flaky .nm")).toEqual(["test_flaky"]);
    expect(texts(".flaky .why")).toEqual(["Passed after 1 rerun. First attempt: Assertion failed: the total was 0"]);
    expect(texts(".alltests .row:not(.file) .nm")).toEqual(["test_flaky", "test_broken", "test_good"]);
  });

  it("opens the last attempt and shows each earlier one with its own steps", () => {
    const { texts, press, window } = page({}, [flaky()], "#t=" + encodeURIComponent("tests/test_a.py::test_flaky"));
    expect(texts(".pill")).toEqual(["Passed after 1 rerun"]);
    expect(texts('.tmeta [role="tab"]')).toEqual(["Attempt 1: failed", "Attempt 2: passed"]);
    expect(texts(".step .nm")).toEqual(["check the total"]);
    press('.tmeta [role="tab"]', "Attempt 1");
    expect(texts('.tmeta [aria-selected="true"]')).toEqual(["Attempt 1: failed"]);
    expect(texts(".step .nm")).toEqual(["open the order"]);
    expect(texts(".callout .headline")).toEqual(["the total was 0"]);
    expect(texts(".pill")).toEqual(["Passed after 1 rerun"]);
    expect(window.location.hash).toContain("a=1");
    press('.tmeta [role="tab"]', "Attempt 2");
    expect(texts(".step .nm")).toEqual(["check the total"]);
    expect(window.location.hash).not.toContain("a=");
  });

  it("opens the attempt that the address names, and says how often a failed test ran again", () => {
    const { texts } = page({}, [broken()], "#a=2&t=" + encodeURIComponent("tests/test_a.py::test_broken"));
    expect(texts(".pill")).toEqual(["Failed after 2 reruns"]);
    expect(texts('.tmeta [aria-selected="true"]')).toEqual(["Attempt 2: failed"]);
  });

  it("shows no attempts on a test that ran once", () => {
    const { document, texts } = page({}, [passed("test_good", { steps: [step("open", "passed")] })], "#t=" + encodeURIComponent("tests/test_a.py::test_good"));
    expect(texts(".pill")).toEqual(["Passed"]);
    expect(document.querySelector('.tmeta [role="tab"]')).toBeNull();
  });
});

describe("report of a run that is not complete", () => {
  const unloaded = {
    file: "../tests/test_orders.py",
    absoluteFile: `${ROOT}/tests/test_orders.py`,
    message: "ModuleNotFoundError: No module named 'nosuchmodule'",
    line: 0,
  };

  it("names a test file that couldn't be loaded, above everything else", () => {
    const { document, texts } = page({ exitCode: 2, collected: 1, collectErrors: [unloaded] }, []);
    expect(texts(".notices .nt")).toEqual(["tests/test_orders.py couldn't be loaded: No module named 'nosuchmodule'.", "The other test didn't run."]);
    expect(document.querySelector(".notices a")?.getAttribute("href")).toBe("vscode://file/C:/project/tests/test_orders.py:1");
    expect(texts(".failures h2, .failures .nothing")).toEqual(["No failed tests", "No test ran."]);
    expect(texts(".counts > span").at(-1)).toBe("1not loaded");
    expect(texts(".topbar")[0]).toContain("Incomplete run");
  });

  it("says that a run was stopped, after how many tests and during which", () => {
    const { document, texts } = page({ exitCode: 2, collected: 3, stoppedIn: "tests/test_a.py::test_slow[1]" }, [passed("test_first")]);
    expect(texts(".notices .nt")).toEqual(["The run was stopped after 1 of 3 tests, while test_slow[1] was running."]);
    expect(document.querySelector(".statusbar")?.getAttribute("aria-label")).toBe("1 passed, 0 failed, 0 skipped, 2 not run");
  });

  it("says both when the other files still ran and the run was stopped", () => {
    const { texts } = page({ exitCode: 1, collected: 4, collectErrors: [unloaded] }, [passed("test_first"), passed("test_second")]);
    expect(texts(".notices .nt").at(-1)).toBe("The run was stopped after 2 of 4 tests.");
  });

  it("adds nothing to a complete run, or to one saved by an older version", () => {
    for (const run of [{ exitCode: 0, collected: 1 }, {}]) {
      const { texts } = page(run, [passed("test_first")]);
      expect(texts(".notices")).toEqual([]);
      expect(texts(".failures h2")).toEqual(["No failures"]);
    }
  });
});
