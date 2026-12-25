import { describe, expect, it } from "vitest";
import path from "node:path";
import {
  argumentProblem,
  failureActions,
  failureLensText,
  failureMark,
  failureMessage,
  resolveFailure,
  shortSummary,
} from "../../src/editor/flowFailure";
import type { FlowFailure } from "../../src/protocol/generated";

const page = { name: "PrintPage", file: "pages/print.py", line: 12 };
const failure = (overrides: Partial<FlowFailure>): FlowFailure => ({
  kind: "element_not_found",
  summary: "print_button wasn't found.",
  ...overrides,
});

describe("flow failure text", () => {
  it("says where the flow stopped, why, and what to do", () => {
    expect(failureMessage("tour", failure({ line: 53, next: "Check its locator." }))).toBe(
      "tour stopped at line 53: print_button wasn't found. Check its locator.",
    );
  });
  it("drops the line when there is none", () => {
    expect(failureMessage("tour", failure({}))).toBe("tour stopped: print_button wasn't found.");
  });
  it("uses the generic summary as it is, since it already names the flow and line", () => {
    expect(failureMessage("tour", failure({ kind: "other", summary: "tour stopped at line 9.", line: 9 }))).toBe(
      "tour stopped at line 9.",
    );
  });
  it("shortens a summary at a word boundary and drops its final period", () => {
    expect(shortSummary("print_button wasn't found.")).toBe("print_button wasn't found");
    const long = "The Print dialog window never appeared before the flow gave up waiting for it.";
    const short = shortSummary(long);
    expect(short).toBe("The Print dialog window never appeared before the flow gave\u2026");
    expect(short.length).toBeLessThanOrEqual(61);
  });
  it("words the lens with the line and the short summary", () => {
    expect(failureLensText(failure({ line: 53 }))).toBe("Flow failed at line 53: print_button wasn't found");
    expect(failureLensText(failure({}))).toBe("Flow failed: print_button wasn't found");
    expect(failureLensText(failure({ kind: "other", summary: "tour stopped at line 9.", line: 9 }))).toBe(
      "Flow failed at line 9",
    );
    expect(failureLensText(failure({ kind: "other", summary: 'tour stopped at line 9: A window "Print" of Orders.exe is in front of the control.', line: 9 }))).toBe(
      'Flow failed at line 9: A window "Print" of Orders.exe is in front of the control',
    );
  });
  it.each([
    ["element_not_found", "\u2715 stopped here: not found"],
    ["ambiguous", "\u2715 stopped here: several matches"],
    ["window_not_found", "\u2715 stopped here: window not found"],
    ["check_failed", "\u2715 stopped here: check failed"],
    ["app_not_running", "\u2715 stopped here: app not running"],
    ["other", "\u2715 stopped here"],
    ["bad_argument", "\u2715 stopped here"],
  ] as const)("marks a %s failure", (kind, text) => {
    expect(failureMark(failure({ kind }))).toBe(text);
  });
});

describe("flow failure buttons", () => {
  it.each(["element_not_found", "ambiguous", "window_not_found"] as const)(
    "%s offers the definition when the page is known",
    (kind) => {
      expect(failureActions(failure({ kind, page }))).toEqual(["definition", "details"]);
      expect(failureActions(failure({ kind }))).toEqual(["details"]);
    },
  );
  it("check_failed opens the line", () => {
    expect(failureActions(failure({ kind: "check_failed", file: "/p/flow.py", line: 4 }))).toEqual(["line", "details"]);
    expect(failureActions(failure({ kind: "check_failed" }))).toEqual(["details"]);
  });
  it("app_not_running offers to start the app unless it cannot be started", () => {
    expect(failureActions(failure({ kind: "app_not_running" }))).toEqual(["start", "details"]);
    expect(failureActions(failure({ kind: "app_not_running" }), false)).toEqual(["details"]);
  });
  it("only an unexplained failure offers diagnostics", () => {
    expect(failureActions(failure({ kind: "other", file: "/p/flow.py", line: 4 }))).toEqual([
      "line",
      "details",
      "diagnostics",
    ]);
    expect(failureActions(failure({ kind: "other" }))).toEqual(["details", "diagnostics"]);
    expect(failureActions(failure({ kind: "bad_argument" }))).toEqual(["details"]);
  });
});

describe("resolving a failure's paths", () => {
  const root = path.resolve("project");
  it("makes project-relative paths absolute", () => {
    expect(resolveFailure(failure({ page, file: "flows/tour.py", line: 3 }), root)).toEqual({
      kind: "element_not_found",
      summary: "print_button wasn't found.",
      page: { ...page, file: path.join(root, "pages", "print.py") },
      file: path.join(root, "flows", "tour.py"),
      line: 3,
    });
  });
  it("drops a path that leaves the project", () => {
    const resolved = resolveFailure(
      failure({ page: { ...page, file: "../other/print.py" }, file: "../other/tour.py", line: 3 }),
      root,
    );
    expect(resolved.page).toBeUndefined();
    expect(resolved.file).toBeUndefined();
    // The line is still worth saying; without a file there is nothing to open or mark.
    expect(resolved.line).toBe(3);
  });
});

describe("flow argument input", () => {
  it("explains a bad whole number or number", () => {
    expect(argumentProblem("int", true, "x")).toBe("Enter a whole number, like 3.");
    expect(argumentProblem("int", true, "2.5")).toBe("Enter a whole number, like 3.");
    expect(argumentProblem("int", true, "-3")).toBeUndefined();
    expect(argumentProblem("float", true, "abc")).toBe("Enter a number, like 1.5.");
    expect(argumentProblem("float", true, " ")).toBe("Enter a number, like 1.5.");
    expect(argumentProblem("float", true, "1.5")).toBeUndefined();
  });
  it("accepts an empty optional value and any text", () => {
    expect(argumentProblem("int", false, "")).toBeUndefined();
    expect(argumentProblem("int", true, "")).toBe("Enter a whole number, like 3.");
    expect(argumentProblem("str", true, "anything")).toBeUndefined();
  });
  it("never repeats the typed value", () => {
    expect(argumentProblem("int", true, "secret-value")).not.toContain("secret-value");
  });
});
