import { describe, expect, it } from "vitest";
import { summarizeChecks } from "../../src/editor/checkStatus";
import type { CheckResult } from "../../src/protocol/generated";
const result = (status: CheckResult["status"]): CheckResult => ({ status, qualname: "Main.ok", durationMs: 1 });
describe("summarizeChecks", () => {
  it("includes each outcome separately", () => {
    expect(summarizeChecks([result("found"), result("not_found"), result("ambiguous"), result("not_responding"), result("error")], "module.Main"))
      .toBe("Checked 5 elements in Main: 1 found, 1 not found, 1 matches several, 1 not responding, 1 couldn't be checked.");
  });
  it("omits zero outcomes except found", () => {
    expect(summarizeChecks([], "Main")).toBe("Checked 0 elements in Main: 0 found.");
    expect(summarizeChecks([result("ambiguous")], "Main")).toBe("Checked 1 element in Main: 0 found, 1 matches several.");
  });
  it("counts several matches on their own and uses a singular noun", () => {
    expect(summarizeChecks([result("found"), result("ambiguous"), result("ambiguous")], "Main")).toBe("Checked 3 elements in Main: 1 found, 2 matches several.");
    expect(summarizeChecks([result("found")], "Main")).toBe("Checked 1 element in Main: 1 found.");
  });
});
