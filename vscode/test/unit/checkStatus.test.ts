import { describe, expect, it } from "vitest";
import { pageCheckProgress, pageCheckWords, summarizeChecks } from "../../src/editor/checkStatus";
import type { CheckResult } from "../../src/protocol/generated";
const result = (status: CheckResult["status"]): CheckResult => ({ status, qualname: "Main.ok", durationMs: 1 });
describe("pageCheckWords", () => {
  it("counts what was found, or what was not", () => {
    expect(pageCheckWords(["found", "found"])).toEqual({ text: "2 found", failed: false });
    expect(pageCheckWords(["found", "not_found", "not_found"])).toEqual({ text: "2 of 3 not found", failed: true });
    expect(pageCheckWords(["found", "not_found", "ambiguous"])).toEqual({ text: "2 of 3 to fix", failed: true });
    // An app that doesn't answer says nothing about the locators.
    expect(pageCheckWords(["found", "not_responding", "error"])).toEqual({ text: "2 of 3 not checked", failed: true });
    expect(pageCheckWords(["found", "not_found", "error"])).toEqual({ text: "1 of 3 not found", failed: true });
  });
});
describe("summarizeChecks", () => {
  it("starts with the count the page's row shows, then says what it is made of", () => {
    expect(summarizeChecks([result("found"), result("not_found"), result("ambiguous"), result("not_responding"), result("error")], "module.Main"))
      .toBe("2 of 5 elements in Main to fix: 1 not found, 1 matches several. 2 not checked: 1 not responding, 1 couldn't be checked.");
    expect(summarizeChecks([result("found"), result("not_found"), result("not_found")], "Main")).toBe("2 of 3 elements in Main not found.");
    expect(summarizeChecks([result("found"), result("error")], "Main")).toBe("1 of 2 elements in Main not checked: 1 couldn't be checked.");
  });
  it("counts what was found when there is nothing to fix", () => {
    expect(summarizeChecks([], "Main")).toBe("Checked 0 elements in Main: 0 found.");
  });
  it("counts several matches and uses a singular noun", () => {
    expect(summarizeChecks([result("found"), result("ambiguous"), result("ambiguous")], "Main")).toBe("2 of 3 elements in Main to fix: 2 matches several.");
    expect(summarizeChecks([result("ambiguous")], "Main")).toBe("1 of 1 element in Main to fix: 1 matches several.");
    expect(summarizeChecks([result("found")], "Main")).toBe("Checked 1 element in Main: 1 found.");
  });
});
describe("pageCheckProgress", () => {
  const file = "C:/work/pages/main.py";
  it("names the element being checked and how far the check has got", () => {
    expect(pageCheckProgress({ file, page: "Main", done: 2, total: 12, element: "Main.box.submit" }, file, "Main"))
      .toEqual({ done: 2, total: 12, message: "3 of 12 \u00b7 box.submit" });
    expect(pageCheckProgress({ file, page: "Main", done: 0, total: 1 }, file, "Main")?.message).toBe("1 of 1");
  });
  it("ignores another page's check and anything malformed", () => {
    expect(pageCheckProgress({ file, page: "Other", done: 1, total: 2 }, file, "Main")).toBeUndefined();
    expect(pageCheckProgress({ file: "C:/other.py", page: "Main", done: 1, total: 2 }, file, "Main")).toBeUndefined();
    for (const bad of [undefined, null, {}, { file, page: "Main", done: 3, total: 2 }, { file, page: "Main", done: 0, total: 0 }, { file, page: "Main", done: "1", total: 2 }])
      expect(pageCheckProgress(bad, file, "Main")).toBeUndefined();
  });
});
