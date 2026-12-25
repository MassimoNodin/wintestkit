import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { buildLenses, describeLocator } from "../../src/editor/lensModel";
import { formatDiagnostic } from "../../src/editor/diagnostics";
import type {
  ActionFeedback,
  ActionStatus,
  FlowStatus,
} from "../../src/editor/lensModel";
import type {
  DiscoveryResult,
  LocatorData,
  Range,
} from "../../src/protocol/generated";

const cases = JSON.parse(
  readFileSync("../python/tests/contract/fixtures/describe_cases.json", "utf8"),
) as { locator: LocatorData; describe: string }[];
const range = (line: number): Range => ({
  start: { line, character: 0 },
  end: { line: line + 1, character: 5 },
});
describe("editor lens model", () => {
  const discovery = JSON.parse(
    readFileSync("../python/tests/contract/fixtures/discovery.json", "utf8"),
  ) as DiscoveryResult;
  const page = discovery.pages[0];
  const element = page.elements.find((element) => element.kind !== "window")!;
  it.each([
    ["running", "Highlighting…", "Checking…"],
    ["found", "Highlighted", "Found"],
    ["not_found", "Highlight: Not found", "Not found"],
    ["ambiguous", "Highlight: Multiple matches", "Multiple matches"],
    ["error", "Highlight failed", "Check failed"],
  ] as const)(
    "shows %s feedback and preserves retry actions",
    (status, highlight, check) => {
      const result: ActionStatus =
        status === "running"
          ? { status }
          : { status, durationMs: 1, message: "Details" };
      const feedback = new Map<string, ActionFeedback>([
        [element.id, { highlight: result, check: result }],
      ]);
      const lenses = buildLenses(discovery, page.file, feedback);
      for (const [command, label] of [
        ["highlightElement", highlight],
        ["checkElement", check],
      ]) {
        const lens = lenses.find(
          (lens) =>
            lens.command === "wintestkit." + command &&
            (lens.args[0] as { qualname?: string }).qualname ===
              element.qualname,
        )!;
        expect(lens.title).toContain(label);
        expect(lens.title).toMatch(/^\$\([^)]+\)\u00a0\u00a0\S/);
        expect(lens.args).toEqual([
          { file: page.file, qualname: element.qualname },
        ]);
        if (status !== "running") expect(lens.tooltip).toBe("Details");
      }
    },
  );
  it("says where an element is now that its page can't find", () => {
    const moved = {
      status: "not_found" as const, durationMs: 1, message: "Not found",
      diagnostic: { relocations: [{ window: "Controls", path: "p", page: { name: "ControlsPage", file: "c.py", line: 3 } }] },
    } as unknown as ActionStatus;
    const lenses = buildLenses(discovery, page.file, new Map([[element.id, { highlight: moved, check: moved }]]));
    const title = (command: string) => lenses.find((item) => item.command === command && (item.args[0] as { qualname?: string }).qualname === element.qualname)?.title;
    expect(title("wintestkit.highlightElement")).toBe("$(warning)\u00a0\u00a0Highlight: Found in ControlsPage");
    expect(title("wintestkit.checkElement")).toBe("$(warning)\u00a0\u00a0Found in ControlsPage");
  });
  it("shows the full check message in the lens tooltip", () => {
    const message = "Not found: `clr:Name` needs the inspector; alreadyAttached. Close the other session.";
    const check = { status: "error" as const, durationMs: 1, message, code: "alreadyAttached", hint: "Close the other session." };
    const lens = buildLenses(discovery, page.file, new Map([[element.id, { check }]])).find(
      (item) => item.command === "wintestkit.checkElement" && (item.args[0] as { qualname: string }).qualname === element.qualname,
    );
    expect(lens?.tooltip).toBe(message);
  });
  it("says how old a result is, and that the app has closed since", () => {
    const title = (status: "found" | "not_found" | "running", appClosed: boolean) =>
      buildLenses(discovery, page.file, new Map([[element.id, { check: status === "running" ? { status } : { status, durationMs: 1 } }]]),
        undefined, false, undefined, (id, action) => id === element.id && action === "check" ? { text: "12 min ago", appClosed } : undefined)
        .find((lens) => lens.command === "wintestkit.checkElement" && (lens.args[0] as { qualname: string }).qualname === element.qualname)!.title;
    expect(title("found", false)).toBe("$(pass-filled)\u00a0\u00a0Found 12 min ago");
    expect(title("not_found", false)).toBe("$(error)\u00a0\u00a0Not found 12 min ago");
    expect(title("not_found", true)).toBe("$(history)\u00a0\u00a0Not found 12 min ago, app closed");
    expect(title("running", true)).toBe("$(loading~spin)\u00a0\u00a0Checking…");
  });
  it("keeps highlight and check feedback independent", () => {
    const lenses = buildLenses(
      discovery,
      page.file,
      new Map([
        [element.id, { highlight: { status: "found", durationMs: 1 } }],
      ]),
    );
    expect(
      lenses.find(
        (lens) =>
          lens.line === element.range.start.line &&
          lens.command === "wintestkit.checkElement",
      )?.title,
    ).toBe("$(check)\u00a0\u00a0Check exists");
    expect(
      lenses.find((lens) => lens.command === "wintestkit.checkPage")?.title,
    ).toContain("Check all elements in this class exist");
  });
  it("spins the page lens while all of its elements are being checked", () => {
    const lens = (running: boolean) =>
      buildLenses(discovery, page.file, new Map(), undefined, false, () => running).find(
        (lens) => lens.command === "wintestkit.checkPage",
      )!;
    expect(lens(true).title).toBe("$(loading~spin)  Checking all elements…");
    expect(lens(true).args).toEqual([{ file: page.file, page: page.qualname }]);
    expect(lens(false).title).toContain("Check all elements in this class exist");
  });
  it("supports class-only lenses while preserving default element lenses", () => {
    const all = buildLenses(discovery, page.file);
    const compact = buildLenses(discovery, page.file, new Map(), undefined, true);
    expect(all.some((lens) => lens.command === "wintestkit.checkElement")).toBe(true);
    expect(compact.map((lens) => lens.command)).toEqual(["wintestkit.checkPage"]);
  });
  it("matches the Python locator format in every shared case", () => {
    const mismatches = cases
      .map((fixture) => ({ expected: fixture.describe, actual: describeLocator(fixture.locator) }))
      .filter((pair) => pair.actual !== pair.expected);
    expect(mismatches).toEqual([]);
  });
  it("leads with the declared element kind, but not a generic one", () => {
    const locator = {
      controlType: "Edit",
      name: "Country",
      written: { name: "Name" },
    };
    expect(describeLocator(locator, "ComboBox")).toBe('ComboBox[Name="Country"]');
    expect(describeLocator(locator, "Element")).toBe('Edit[Name="Country"]');
    expect(describeLocator(locator, "Elements")).toBe('Edit[Name="Country"]');
    expect(describeLocator({ name: "x" }, "Button")).toBe('Button[Name="x"]');
  });
  it("renders all entry types including dynamic elements and decorated tests", () => {
    const result: DiscoveryResult = {
      version: 1,
      root: "C:/demo",
      errors: [],
      pages: [
        {
          id: "Main",
          file: "C:/demo/page.py",
          name: "Main",
          qualname: "Main",
          bases: ["Page"],
          range: range(1),
          nameRange: range(1),
          elements: [
            {
              id: "window",
              name: "window",
              qualname: "Main.window",
              kind: "window",
              range: range(2),
              nameRange: range(2),
              locator: { window: { title: "Demo" } },
              dynamic: false,
            },
            {
              id: "button",
              name: "button",
              qualname: "Main.button",
              kind: "element",
              range: range(3),
              nameRange: range(3),
              locator: { name: "Go" },
              dynamic: true,
            },
            {
              id: "items",
              name: "items",
              qualname: "Main.items",
              kind: "elements",
              range: range(4),
              nameRange: range(4),
              locator: {},
              dynamic: false,
            },
          ],
        },
      ],
      tests: [
        {
          id: "test",
          file: "C:/demo/page.py",
          name: "test",
          kind: "function",
          parent: null,
          range: range(8),
          nameRange: range(9),
        },
        {
          id: "class",
          file: "C:/demo/page.py",
          name: "TestClass",
          kind: "class",
          parent: null,
          range: range(10),
          nameRange: range(10),
        },
      ],
    };
    const lenses = buildLenses(result, "C:/demo/page.py");
    expect(lenses).toHaveLength(7);
    expect(lenses.filter((lens) => lens.line === 2)).toHaveLength(2);
    // Tests get their run and debug actions from VS Code's Testing view, not CodeLens.
    expect(lenses.filter((lens) => lens.line >= 8)).toEqual([]);
    expect(buildLenses(result, "C:/elsewhere.py")).toEqual([]);
  });
  it("adds a Run flow lens to runnable flows only and shows their status", () => {
    const flow = (name: string, line: number, runnable?: boolean) => ({
      id: "flows/tour.py::" + name,
      file: "C:/demo/flows/tour.py",
      name,
      range: range(line),
      nameRange: range(line),
      runnable,
    });
    const result: DiscoveryResult = {
      version: 1,
      root: "C:/demo",
      errors: [],
      pages: [],
      tests: [],
      flows: [flow("tour", 3, true), flow("open_page", 6, false), flow("old", 9)],
    };
    const lenses = buildLenses(result, "C:/demo/flows/tour.py");
    expect(lenses).toEqual([
      expect.objectContaining({
        line: 3,
        title: "$(play)  Run flow",
        command: "wintestkit.runFlow",
        args: [{ file: "C:/demo/flows/tour.py", name: "tour" }],
      }),
    ]);
    expect(buildLenses(result, "C:/other.py")).toEqual([]);
    const titleFor = (status?: FlowStatus) =>
      buildLenses(result, "C:/demo/flows/tour.py", new Map(), () => status)[0];
    expect(titleFor({ status: "running" }).title).toContain("Running flow");
    expect(titleFor({ status: "passed", durationMs: 1 }).title).toContain(
      "Flow passed",
    );
    const failed = titleFor({ status: "failed", durationMs: 1, message: "boom" });
    expect(failed.title).toContain("Flow failed");
    expect(failed.tooltip).toBe("boom");
    expect(failed.command).toBe("wintestkit.runFlow");
  });
  it("explains a failed flow in its lens and adds the actions that apply", () => {
    const result: DiscoveryResult = {
      version: 1,
      root: "C:/demo",
      errors: [],
      pages: [],
      tests: [],
      flows: [
        {
          id: "flows/tour.py::tour",
          file: "C:/demo/flows/tour.py",
          name: "tour",
          range: range(3),
          nameRange: range(3),
          runnable: true,
        },
      ],
    };
    const lensesFor = (status: FlowStatus) =>
      buildLenses(result, "C:/demo/flows/tour.py", new Map(), () => status);
    const failed = lensesFor({
      status: "failed",
      durationMs: 1,
      message: "ElementNotFoundError: secret",
      failure: {
        kind: "element_not_found",
        summary: "print_button wasn't found.",
        next: "Check its locator.",
        line: 53,
        page: { name: "PrintPage", file: "C:/demo/pages/print.py", line: 12 },
      },
    });
    expect(failed.map((lens) => lens.title)).toEqual([
      "$(error)\u00a0\u00a0Flow failed at line 53: print_button wasn't found",
      "$(go-to-file)\u00a0\u00a0Open definition",
      "$(debug-rerun)\u00a0\u00a0Run again",
    ]);
    expect(failed[0].tooltip).toBe("print_button wasn't found. Check its locator.");
    expect(failed[1]).toMatchObject({
      command: "vscode.open",
      open: { file: "C:/demo/pages/print.py", line: 12 },
    });
    expect(failed[2]).toMatchObject({
      command: "wintestkit.runFlow",
      args: [{ file: "C:/demo/flows/tour.py", name: "tour" }],
    });
    const checked = lensesFor({
      status: "failed",
      durationMs: 1,
      failure: { kind: "check_failed", summary: "The total is wrong.", line: 7 },
    });
    expect(checked.map((lens) => lens.title)).toEqual([
      "$(error)\u00a0\u00a0Flow failed at line 7: The total is wrong",
      "$(debug-rerun)\u00a0\u00a0Run again",
    ]);
    // Without an explanation from the server the old lens stays.
    expect(lensesFor({ status: "failed", durationMs: 1, message: "boom" })).toHaveLength(1);
  });
  it("formats detailed diagnostics without losing candidate mismatches", () => {
    const text = formatDiagnostic({
      kind: "not_found",
      message: "Missing",
      locator: "Button",
      searchedIn: "Demo",
      matchCount: 0,
      candidates: [
        {
          info: {
            controlType: "Button",
            name: "Go",
            automationId: "",
            className: "Button",
            frameworkId: "WPF",
            processId: 1,
            isEnabled: true,
            isOffscreen: false,
            hasKeyboardFocus: false,
            rect: { left: 1, top: 2, width: 3, height: 4 },
            runtimeId: "1",
          },
          score: 1,
          mismatches: [{ property: "name", expected: "Stop", actual: "Go" }],
        },
      ],
    });
    expect(text).toContain('1. Button "Go" [class=Button] at (1,2 3x4)');
    expect(text).toContain("name: expected Stop, got Go");
    expect(text.split("\n")).toHaveLength(5);
  });
});
