import { describe, expect, it, vi } from "vitest";
import type { Candidate, CheckResult, Diagnostic } from "../../src/protocol/generated";
const mocks = vi.hoisted(() => ({ execute: vi.fn(), receive: undefined as undefined | ((message: unknown) => void), accept: undefined as undefined | (() => void), button: undefined as undefined | ((event: unknown) => void), picker: {} as Record<string, unknown> }));
vi.mock("vscode", () => ({
  QuickPickItemKind: { Separator: -1 }, ThemeIcon: class { constructor(public id: string) {} }, ViewColumn: { Active: 1 },
  commands: { executeCommand: mocks.execute },
  window: {
    createQuickPick: () => { const picker = { items: [], selectedItems: [], show: vi.fn(), hide: vi.fn(), dispose: vi.fn(), onDidAccept: (fn: () => void) => { mocks.accept = fn; }, onDidTriggerItemButton: (fn: (event: unknown) => void) => { mocks.button = fn; }, onDidHide: vi.fn() }; mocks.picker = picker; return picker; },
    createWebviewPanel: () => ({ webview: { html: "", onDidReceiveMessage: (fn: (message: unknown) => void) => { mocks.receive = fn; } } }),
  },
}));
import { compareHtml, resultItems, showCheckResults, showComparison } from "../../src/editor/checkResults";
const diagnostic = (overrides: Partial<Diagnostic> = {}): Diagnostic => ({ kind: "not_found", message: "First sentence. Details: technical", locator: "", searchedIn: "", matchCount: 2, candidates: [], ...overrides });
const result = (status: CheckResult["status"], overrides: Partial<CheckResult> = {}): CheckResult => ({ status, qualname: `Main.${status}`, durationMs: 1, ...overrides });
const candidate = (name: string, path?: string): Candidate => ({ info: { name, automationId: "", controlType: "Button", className: "", frameworkId: "", processId: 1, rect: null, isEnabled: true, isOffscreen: false, hasKeyboardFocus: false, runtimeId: "" }, score: 1, mismatches: [], path });
describe("check results", () => {
  it("groups failures and explains relocation and other outcomes", () => {
    const relocation = { kind: "element" as const, target: "", path: "path", window: "Other" };
    const move = { kind: "element" as const, attribute: "a", owner: "Main", file: "a", line: 1, endLine: 2 };
    const items = resultItems([result("found"), result("error", { message: "Oops\nDetails" }), result("ambiguous", { matchCount: 3 }), result("not_found", { diagnostic: diagnostic({ relocations: [{ ...relocation, page: { name: "AboutDialog", file: "a", line: 1 } }], move }) }), result("not_found", { diagnostic: diagnostic({ relocations: [relocation] }) }), result("not_found", { diagnostic: diagnostic() }), result("not_responding")]);
    expect(items.map((item) => item.label)).toEqual(["Not found \u00b7 3", "not_found", "not_found", "not_found", "Matches several \u00b7 1", "ambiguous", "Not responding \u00b7 1", "not_responding", "Couldn't be checked \u00b7 1", "error", "Found \u00b7 1"]);
    expect(items[1]).toMatchObject({ description: "Found in AboutDialog instead", detail: "Move it to AboutDialog.", action: "move" });
    expect(items[2]).toMatchObject({ description: "Found in another window", detail: "Other" });
    expect(items[3]).toMatchObject({ description: "Not found on the current screen", detail: "First sentence." });
    expect(items[5]).toMatchObject({ description: "3 matches", action: "compare" });
    expect(items[9].detail).toBe("Oops");
  });
  it("opens the selected definition and runs the move action", () => {
    const entry = result("error"); const open = vi.fn(); showCheckResults([entry], "Main", open);
    mocks.picker.selectedItems = [resultItems([entry])[1]]; mocks.accept?.(); expect(open).toHaveBeenCalledWith(entry);
    const move = { kind: "element" as const, attribute: "a", owner: "Main", file: "a", line: 1, endLine: 2 };
    const page = { name: "About", file: "b", line: 1 };
    const moved = result("not_found", { diagnostic: diagnostic({ move, relocations: [{ kind: "element", target: "", window: "Other", path: "p", page }] }) });
    showCheckResults([moved], "Main", open); mocks.button?.({ item: resultItems([moved])[1] });
    expect(mocks.execute).toHaveBeenCalledWith("wintestkit.moveRelocation", { move, page });
  });
  it("shows only differing fields, escapes values and reveals full paths", () => {
    const candidates = [candidate('<script>&"', "Window \u203a Panel \u203a One"), candidate("Two")];
    const html = compareHtml("<bad>", candidates, 2, "nonce");
    expect(html).toContain("Only the Name differs"); expect(html).not.toContain("<th>AutomationId</th>");
    expect(html).toContain("&lt;script&gt;&amp;"); expect(html).toContain("&lt;bad&gt;"); expect(html).toContain("Panel \u203a One");
    showComparison(result("ambiguous", { diagnostic: diagnostic({ candidates: [candidates[0], candidates[1]] }) }));
    mocks.receive?.({ type: "showInSpy", index: 0 });
    expect(mocks.execute).toHaveBeenCalledWith("wintestkit.spy.revealRelocation", "Window \u203a Panel \u203a One");
  });
  it("describes the other outcomes and lists found names last", () => {
    const items = resultItems([result("found", { qualname: "Main.ok" }), result("found", { qualname: "Main.also" }), result("not_responding"), result("not_found", { diagnostic: diagnostic({ message: "word ".repeat(40) + "Details: x" }) })]);
    expect(items.map((item) => item.label)).toEqual(["Not found \u00b7 1", "not_found", "Not responding \u00b7 1", "not_responding", "Found \u00b7 2"]);
    expect(items[3].description).toBe("The app didn't respond");
    expect(items[1].detail!.length).toBeLessThanOrEqual(91); expect(items[1].detail!.endsWith("\u2026")).toBe(true);
    expect(items[4]).toMatchObject({ description: "ok, also" }); expect(items[4].result).toBeUndefined();
  });
  it("does nothing when the found item is chosen", () => {
    const open = vi.fn(); showCheckResults([result("found")], "Main", open);
    mocks.picker.selectedItems = [resultItems([result("found")])[0]]; mocks.accept?.();
    expect(open).not.toHaveBeenCalled(); expect(mocks.picker.hide).toHaveBeenCalled();
  });
  it("names several differing fields, quotes empty strings and hides Show in Spy without a path", () => {
    const first = candidate("One"); const second = candidate("", "A \u203a B"); second.info.className = "Other";
    const html = compareHtml("ok", [first, second], 2, "n");
    expect(html).toContain("These values differ"); expect(html).toContain("<th>Name</th>"); expect(html).toContain("<th>ClassName</th>");
    expect(html).toContain("<td>&quot;&quot;</td>"); expect(html.match(/Show in Spy/g)).toHaveLength(1);
    expect(html).toContain("Add a Name or index= to pick one.");
  });
  it("ignores unexpected messages from the compare panel", () => {
    mocks.execute.mockClear();
    showComparison(result("ambiguous", { diagnostic: diagnostic({ candidates: [candidate("A")] }) }));
    mocks.receive?.({ type: "showInSpy", index: 0 }); mocks.receive?.({ type: "other" }); mocks.receive?.({ type: "showInSpy", index: 9 });
    expect(mocks.execute).not.toHaveBeenCalled();
  });
});
