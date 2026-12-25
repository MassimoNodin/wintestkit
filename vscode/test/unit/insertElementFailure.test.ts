import { describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({ handler: undefined as ((suggestion: unknown) => Promise<void>) | undefined, error: vi.fn(), log: vi.fn(), show: vi.fn() }));
vi.mock("vscode", () => ({
  commands: { registerCommand: (_name: string, handler: typeof mocks.handler) => { mocks.handler = handler; return { dispose() {} }; } },
  window: { showQuickPick: vi.fn(async (items: Promise<unknown[]>) => (await items)[0]), showInputBox: vi.fn(async () => "button"), showErrorMessage: mocks.error },
  workspace: { isTrusted: true, fs: { stat: vi.fn(async () => ({})) }, openTextDocument: vi.fn(async () => { throw new Error("private failure"); }) },
  QuickPickItemKind: { Separator: -1 },
  Uri: { file: (file: string) => ({ fsPath: file }) },
}));
import { pageChoices, registerInsertElement } from "../../src/spy/insertElement";

describe("the pages offered for an element", () => {
  const project = { root: { fsPath: "/project" }, name: "sample" } as never;
  const page = (name: string, file: string) => ({ project, page: { id: file + "::" + name, name, file: "/project/" + file, elements: [] } as never });
  const pages = [page("Controls", "dialogs.py"), page("Closed", "dialogs.py"), page("Main", "main.py"), page("Side", "side.py")];
  const labels = (items: { label: string; kind?: number }[]) => items.map((item) => (item.kind === -1 ? "-- " + item.label : item.label));
  it("puts the pages of the control's window first, then those of the open file", () => {
    expect(labels(pageChoices(pages, new Set(["main.py::Main"]), "/project/dialogs.py"))).toEqual([
      "-- Pages for this window", "Main", "-- Open in the editor", "Controls", "Closed", "-- Other pages", "Side", "-- ", "$(add) New page…",
    ]);
  });
  it("lists the pages without headings when nothing sets them apart", () => {
    expect(labels(pageChoices(pages, new Set()))).toEqual(["Controls", "Closed", "Main", "Side", "$(add) New page…"]);
  });
});
describe("Spy insertion errors", () => {
  it("names the element and keeps the failure in Details", async () => {
    const page = { name: "Page", file: "page.py", elements: [] };
    const project = { root: { fsPath: "/project" }, name: "sample" };
    registerInsertElement({ all: [project] } as never, { get: () => ({ pages: [page] }) } as never, { error: mocks.log, show: mocks.show } as never);
    // Force an error after the element name is selected.
    await mocks.handler?.({ code: "element", attributeName: "button" });
    expect(mocks.error).toHaveBeenCalledWith("Couldn't add Page.button to the file. Try again.", "Details", "Save diagnostics");
    expect(mocks.log).toHaveBeenCalledWith("Error: private failure");
  });
});
