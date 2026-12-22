import { describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({ docs: new Map<string, unknown>(), apply: vi.fn(), execute: vi.fn(), message: vi.fn(), warn: vi.fn(), show: vi.fn(), commands: new Map<string, (...args: never[]) => unknown>() }));
vi.mock("vscode", () => {
  class Position { constructor(readonly line: number, readonly character: number) {} }
  class Range {
    start: Position; end: Position;
    constructor(a: number | Position, b: number | Position, c?: number, d?: number) { this.start = typeof a === "number" ? new Position(a, b as number) : a; this.end = typeof a === "number" ? new Position(c!, d!) : b as Position; }
    intersection(other: Range) { return this.start.line <= other.end.line && this.end.line >= other.start.line ? this : undefined; }
  }
  class WorkspaceEdit { operations: unknown[] = []; delete(...args: unknown[]) { this.operations.push(["delete", ...args]); } insert(...args: unknown[]) { this.operations.push(["insert", ...args]); } }
  return {
    Position, Range, WorkspaceEdit, EndOfLine: { CRLF: 2 }, Uri: { file: (fsPath: string) => ({ fsPath }) },
    CodeActionKind: { QuickFix: {} }, CodeAction: class { command?: unknown; constructor(readonly title: string) {} },
    languages: { registerCodeActionsProvider: () => ({ dispose() {} }) },
    commands: { registerCommand: (name: string, fn: (...args: never[]) => unknown) => { mocks.commands.set(name, fn); return { dispose() {} }; }, executeCommand: mocks.execute },
    workspace: { openTextDocument: async (uri: { fsPath: string }) => mocks.docs.get(uri.fsPath), asRelativePath: (path: string) => path.replace("C:/demo/", ""), applyEdit: mocks.apply },
    window: { showInformationMessage: mocks.message, showWarningMessage: mocks.warn, showTextDocument: mocks.show },
  };
});
import { RelocationActions } from "../../src/editor/relocationActions";
import * as vscode from "vscode";

function document(path: string, text: string) {
  const lines = text.split("\n");
  return { uri: { fsPath: path }, lineCount: lines.length, eol: 1, lineAt: (i: number) => ({ text: lines[i], range: { end: new vscode.Position(i, lines[i].length) } }) };
}
const move = { kind: "element", attribute: "about_ok", owner: "Home", file: "C:/demo/home.py", line: 2, endLine: 3 };
const page = { name: "About", file: "C:/demo/pages/about.py", line: 1 };
function setup(header = "class About:") {
  mocks.docs.clear(); mocks.apply.mockReset().mockResolvedValue(true); mocks.execute.mockReset().mockResolvedValue([]); mocks.message.mockReset(); mocks.warn.mockReset(); mocks.show.mockReset();
  const source = document(move.file, "class Home:\n    about_ok = Element(\n        name='OK')\n    other = 1");
  mocks.docs.set(move.file, source); mocks.docs.set(page.file, document(page.file, `${header}\n    existing = 1\n\n\nclass Next:\n    pass`));
  const entry = { page: { file: move.file }, element: { name: "about_ok", qualname: "Home.about_ok", range: { start: { line: 1, character: 4 }, end: { line: 2, character: 20 } } }, result: { diagnostic: { move, relocations: [{ path: "window > button", window: "window", kind: "element", page }] } } };
  return { source, provider: new RelocationActions({ entries: new Map([["x", entry]]) } as never) };
}
describe("relocation actions", () => {
  it("offers move, spy and check in order and applies a multi-line edit at once", async () => {
    const { source, provider } = setup();
    const actions = await provider.provideCodeActions(source as never, new vscode.Range(1, 0, 1, 10));
    expect(actions.map((a) => a.title)).toEqual(["Move about_ok to About (pages/about.py)", "Show where it was found in the Spy", "Check about_ok again"]);
    await provider.move({ move: move as never, page });
    const edit = mocks.apply.mock.calls[0][0] as { operations: unknown[][] };
    expect(edit.operations[0]).toMatchObject(["delete", { fsPath: move.file }, { start: { line: 1, character: 0 }, end: { line: 3, character: 0 } }]);
    expect(edit.operations[1]).toMatchObject(["insert", { fsPath: page.file }, { line: 2, character: 0 }, "    about_ok = Element(\n        name='OK')\n"]);
    // A change that needs confirming opens VS Code's refactor preview with nothing ticked, so Apply does nothing.
    expect(JSON.stringify(edit.operations)).not.toContain("needsConfirmation");
    expect(mocks.message).toHaveBeenCalledWith("Moved about_ok to About in pages/about.py. Save to keep it, or press Ctrl+Z to undo.");
    provider.dispose();
  });
  it("does not offer a move when the destination class changed", async () => {
    const { source, provider } = setup("class Changed:");
    expect((await provider.provideCodeActions(source as never, new vscode.Range(1, 0, 1, 5))).map((a) => a.title)).toEqual(["Show where it was found in the Spy", "Check about_ok again"]);
  });
  it("reports references outside the two pages after applying", async () => {
    const { provider } = setup();
    mocks.execute.mockResolvedValue([{ uri: { fsPath: "C:/demo/test.py" }, range: { start: { line: 2 } } }]);
    await provider.move({ move: move as never, page });
    expect(mocks.message).toHaveBeenCalledWith("Moved about_ok to About in pages/about.py. Save to keep it, or press Ctrl+Z to undo. 1 place still uses Home.about_ok.", "Show uses");
    // The old place holds other code after the edit, so the uses are looked up first.
    expect(mocks.execute.mock.invocationCallOrder[0]).toBeLessThan(mocks.apply.mock.invocationCallOrder[0]);
  });
  it("opens the moved line, below any import the move added", async () => {
    const { provider } = setup();
    mocks.apply.mockImplementation(async () => {
      const destination = mocks.docs.get(page.file) as ReturnType<typeof document>;
      Object.assign(destination, document(page.file, "from widgets import Element\nclass About:\n    existing = 1\n    about_ok = Element()"));
      return true;
    });
    await provider.move({ move: move as never, page });
    expect(mocks.show).toHaveBeenCalledWith({ fsPath: page.file }, { selection: expect.objectContaining({ start: { line: 3, character: 4 } }) });
  });
  it("does not move onto a name the page already has", async () => {
    const { provider } = setup();
    mocks.docs.set(page.file, document(page.file, "class About:\n    about_ok: Button = Button()\n"));
    mocks.warn.mockResolvedValue("Show it");
    await provider.move({ move: move as never, page });
    expect(mocks.apply).not.toHaveBeenCalled();
    expect(mocks.warn).toHaveBeenCalledWith("About already has about_ok. Rename one of them, then move it.", "Show it");
    expect(mocks.show).toHaveBeenCalledWith({ fsPath: page.file }, { selection: expect.objectContaining({ start: { line: 1, character: 4 } }) });
  });
  it("ignores the same name inside a method of the page", async () => {
    const { provider } = setup();
    mocks.docs.set(page.file, document(page.file, "class About:\n    def close(self):\n        about_ok = 1\n"));
    await provider.move({ move: move as never, page });
    expect(mocks.apply).toHaveBeenCalledOnce();
  });
  it("says so when the code changed since the check", async () => {
    const { provider } = setup("class Changed:");
    await provider.move({ move: move as never, page });
    expect(mocks.apply).not.toHaveBeenCalled();
    expect(mocks.warn).toHaveBeenCalledWith("Couldn't move about_ok. The code changed since the check. Check it again.");
  });
  it.each([
    ["from widgets import Element", "class About:\n    pass", "from widgets import Element\n"],
    ["from widgets import Element", "from widgets import Other\nclass About:\n    pass", ", Element"],
    ["from widgets import Element", "from widgets import Element\nclass About:\n    pass", undefined],
    ["from widgets import Element", "from widgets import (\n    Element,\n)\nclass About:\n    pass", undefined],
    ["from .widgets import Element as Widget", "class About:\n    pass", "from .widgets import Element as Widget\n"],
  ])("copies needed imports: %s", async (importLine, destination, expected) => {
    const { provider } = setup();
    const alias = importLine.includes(" as Widget") ? "Widget" : "Element";
    mocks.docs.set(move.file, document(move.file, `${importLine}\nclass Home:\n    about_ok = ${alias}()`));
    mocks.docs.set(page.file, document(page.file, destination));
    const request = { move: { ...move, line: 3, endLine: 3 }, page: { ...page, line: destination.split("\n").findIndex((line) => line.startsWith("class About:")) + 1 } };
    await provider.move(request as never);
    const operations = (mocks.apply.mock.calls[0][0] as { operations: unknown[][] }).operations;
    const extra = operations.slice(2);
    if (expected) expect(extra).toEqual([expect.arrayContaining([expected])]);
    else expect(extra).toHaveLength(0);
  });
  it("does not add imports for a same-file move", async () => {
    const { provider } = setup();
    mocks.docs.set(move.file, document(move.file, "from widgets import Element\nclass Home:\n    about_ok = Element()\nclass About:\n    pass"));
    await provider.move({ move: { ...move, line: 3, endLine: 3 }, page: { ...page, file: move.file, line: 4 } } as never);
    expect((mocks.apply.mock.calls[0][0] as { operations: unknown[][] }).operations).toHaveLength(2);
  });
  it("deduplicates moves and paths and groups action kinds", async () => {
    const { source } = setup();
    const relocation = { path: "one", page, sameWindow: false };
    const entry = { page: { file: move.file }, element: { name: "about_ok", qualname: "Home.about_ok", range: { start: { line: 1, character: 0 }, end: { line: 2, character: 0 } } }, result: { diagnostic: { move, relocations: [relocation, relocation, { ...relocation, path: "two" }] } } };
    const provider = new RelocationActions({ entries: new Map([["a", entry], ["b", entry]]) } as never);
    expect((await provider.provideCodeActions(source as never, new vscode.Range(1, 0, 1, 2))).map((action) => action.title)).toEqual(["Move about_ok to About (pages/about.py)", "Show where it was found in the Spy", "Show where it was found in the Spy", "Check about_ok again"]);
  });
  it("does not offer scoped actions on the shared component", async () => {
    const { source } = setup();
    const entry = { page: { file: move.file }, element: { name: "about_ok", qualname: "Box.about_ok", range: { start: { line: 1, character: 0 }, end: { line: 2, character: 0 } } }, result: { diagnostic: { move: { ...move, kind: "mount", file: "C:/demo/page.py" }, relocations: [{ path: "one", page }] } } };
    const provider = new RelocationActions({ entries: new Map(), scopedEntries: new Map([["a", entry]]) } as never);
    expect(await provider.provideCodeActions(source as never, new vscode.Range(1, 0, 1, 2))).toEqual([]);
  });
});
