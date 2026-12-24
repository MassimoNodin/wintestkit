import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  decorate: vi.fn(),
  line: "short",
  file: "c:\\demo\\pages\\main.py",
  problems: vi.fn(),
  styles: [] as unknown[],
  styleOptions: [] as object[],
}));
vi.mock("vscode", () => ({
  languages: { createDiagnosticCollection: () => ({ clear: vi.fn(), set: mocks.problems, dispose: vi.fn() }) },
  Uri: { file: (fsPath: string) => ({ fsPath }) },
  workspace: { asRelativePath: (p: string) => p },
  MarkdownString: class { value = ""; isTrusted: unknown; appendMarkdown(s: string) { this.value += s; } },
  ThemeColor: class {},
  Range: class {
    constructor(readonly startLine: number, readonly startCharacter: number, readonly endLine: number, readonly endCharacter: number) {}
  },
  Diagnostic: class {
    source?: string;
    constructor(readonly range: unknown, readonly message: string, readonly severity: number) {}
  },
  DiagnosticSeverity: { Warning: 1 },
  window: {
    visibleTextEditors: [{ document: { uri: { get fsPath() { return mocks.file; } }, lineCount: 20, lineAt: () => ({ text: mocks.line }) }, setDecorations: mocks.decorate }],
    createTextEditorDecorationType: (options: object) => {
      mocks.styleOptions.push(options);
      const style = { dispose: vi.fn() };
      mocks.styles.push(style);
      return style;
    },
    onDidChangeVisibleTextEditors: () => ({ dispose: vi.fn() }),
  },
}));
import { CheckDecorations } from "../../src/editor/decorations";

beforeEach(() => vi.useFakeTimers());
afterEach(() => vi.useRealTimers());

const entry = (status: string, extra: object = {}) => ({
  page: { file: "C:/demo/pages/main.py" },
  element: { range: { start: { line: 4 } }, nameRange: { start: { line: 4, character: 0 }, end: { line: 4, character: 6 } } },
  result: { status, ...extra },
});
const create = (...entries: ReturnType<typeof entry>[]) => {
  let refresh = () => {};
  const decorations = new CheckDecorations({
    entries: new Map(entries.map((item, index) => [String(index), item])),
    scopedEntries: new Map(),
    onDidChange: (listener: () => void) => { refresh = listener; return { dispose: vi.fn() }; },
  } as never);
  refresh();
  vi.runAllTimers();
  return decorations;
};

describe("Windows backend editor paths", () => {
  it("decorates a native lowercase-drive document for a POSIX backend path", () => {
    mocks.decorate.mockClear();
    mocks.styles.length = 0;
    const decorations = create(entry("not_found"));
    expect(mocks.decorate).toHaveBeenCalledWith(mocks.styles[0], [expect.objectContaining({
      renderOptions: { after: { contentText: "  \u2717 not found" } },
    })]);
    decorations.dispose();
  });
});

describe("check decorations", () => {
  it("shows the check message in the hover", () => {
    mocks.decorate.mockClear();
    const message = "Not found: `clr:Name` needs the inspector; alreadyAttached. Close the other session.";
    const decorations = create(entry("not_found", { message, code: "alreadyAttached", hint: "Close the other session.", diagnostic: { message: "old" } }));
    expect(mocks.decorate.mock.calls.flatMap(([, list]) => list)).toContainEqual(expect.objectContaining({ hoverMessage: message }));
    decorations.dispose();
  });

  it("draws no gutter icon for any status", () => {
    mocks.styleOptions.length = 0;
    create(entry("found")).dispose();
    expect(mocks.styleOptions).toHaveLength(2);
    for (const options of mocks.styleOptions) {
      expect(options).not.toHaveProperty("gutterIconPath");
      expect(options).not.toHaveProperty("gutterIconSize");
    }
  });

  it("puts the text after the code on the element's first line, never before it", () => {
    mocks.decorate.mockClear();
    mocks.styles.length = 0;
    const decorations = create(entry("not_found"));
    const options = mocks.decorate.mock.calls.flatMap(([, list]) => list as Array<{ range: Record<string, number> }>);
    expect(options).toHaveLength(1);
    expect(options[0].range).toMatchObject({ startLine: 4, endLine: 4 });
    expect(options[0].range.startCharacter).toBeGreaterThan(1_000_000);
    expect(options[0].range.endCharacter).toBe(options[0].range.startCharacter);
    decorations.dispose();
  });

  it("places long-line marks immediately after the name", () => {
    mocks.line = "x".repeat(101);
    mocks.decorate.mockClear();
    const decorations = create(entry("not_found"));
    const options = mocks.decorate.mock.calls.flatMap(([, list]) => list as Array<{ range: Record<string, number> }>);
    expect(options[0].range).toMatchObject({ startLine: 4, endLine: 4, startCharacter: 6, endCharacter: 6 });
    decorations.dispose();
    mocks.line = "short";
  });

  it("marks ambiguous elements but leaves failed checks to the warning", () => {
    mocks.decorate.mockClear();
    mocks.styles.length = 0;
    const decorations = create(
      entry("found"),
      entry("ambiguous", { diagnostic: { matchCount: 3 } }),
      entry("error"),
    );
    const decorated = mocks.decorate.mock.calls.filter(([, options]) => options.length);
    expect(decorated.map(([, options]) => options[0].renderOptions.after.contentText)).toEqual([
      "  \u26a0 3 matches",
    ]);
    decorations.dispose();
  });
});


describe("relocated elements", () => {
  const move = { kind: "mount", attribute: "address", owner: "Home", file: "C:/demo/pages/main.py", line: 3, endLine: 3 };
  const relocation = { kind: "component_root", path: "Dialog > box", window: "Dialog window", sameWindow: false, page: { name: "Edit", file: "pages/edit.py", line: 1 } };
  const moved = (page = true) => entry("not_found", { diagnostic: { message: "missing", searchedIn: "Home window", move, relocations: [{ ...relocation, page: page ? relocation.page : undefined }] } });
  it("shows destination, links and details, and groups the mount problem", () => {
    mocks.decorate.mockClear(); mocks.problems.mockClear();
    const item = moved(); Object.assign(item.element, { name: "street", qualname: "Address.street" });
    const second = moved(); Object.assign(second.element, { name: "city", qualname: "Address.city" });
    const decorations = create(item, second);
    const options = mocks.decorate.mock.calls.flatMap(([, list]) => list);
    expect(options[0].renderOptions.after.contentText).toBe("  \u2192 in Edit");
    expect(options[0].hoverMessage.value).toContain("which the Edit page describes");
    expect(options[0].hoverMessage.value).toContain("Move to Edit");
    expect(options[0].hoverMessage.value).toContain(" \u00b7 ");
    expect(options[0].hoverMessage.value).toContain("Details:");
    expect(mocks.problems.mock.calls[0][1]).toHaveLength(1);
    expect(mocks.problems.mock.calls[0][1][0].message).toBe("The address box was found in Edit, not Home. Move it there.");
    decorations.dispose();
  });
  it("shows another window without a page", () => {
    mocks.decorate.mockClear();
    const item = moved(false); Object.assign(item.element, { name: "street" });
    const decorations = create(item);
    const option = mocks.decorate.mock.calls.flatMap(([, list]) => list)[0];
    expect(option.renderOptions.after.contentText).toBe("  \u2192 in another window");
    expect(option.hoverMessage.value).not.toContain("page describes");
    decorations.dispose();
  });
  it("marks the line of an element that was checked itself, though its mount is what has to move", () => {
    mocks.decorate.mockClear(); mocks.problems.mockClear();
    const item = moved(); item.page.file = "C:/demo/pages/main.py";
    const { file } = move;
    Object.assign(move, { file: "C:/demo/pages/other.py" });
    const decorations = create(item);
    Object.assign(move, { file });
    const options = mocks.decorate.mock.calls.flatMap(([, list]) => list);
    expect(options.map((option) => option.range.startLine)).toEqual([4]);
    expect(mocks.problems.mock.calls.map(([uri]) => uri.fsPath)).toEqual(["C:/demo/pages/other.py"]);
    decorations.dispose();
  });
  it("draws the results of a whole page once", () => {
    mocks.decorate.mockClear(); mocks.problems.mockClear(); mocks.styles.length = 0;
    const entries = new Map<string, unknown>(); let changed = () => {};
    const decorations = new CheckDecorations({ entries, scopedEntries: new Map(), onDidChange: (listener: () => void) => { changed = listener; return { dispose() {} }; } } as never);
    for (let index = 0; index < 50; index++) { entries.set(String(index), entry("not_found")); changed(); }
    vi.runAllTimers();
    expect(mocks.decorate).toHaveBeenCalledTimes(mocks.styles.length);
    expect(mocks.problems).toHaveBeenCalledOnce();
    expect(mocks.problems.mock.calls[0][1]).toHaveLength(50);
    decorations.dispose();
  });
  it("keeps scoped results on the mount, not the shared component", () => {
    mocks.decorate.mockClear(); mocks.problems.mockClear();
    mocks.line = "    address = AddressBox()";
    const item = moved(); Object.assign(item.element, { name: "street", qualname: "Address.street" });
    item.page.file = "C:/demo/components/address.py";
    const second = moved(); Object.assign(second.element, { name: "city", qualname: "Address.city" });
    second.page.file = item.page.file;
    let refresh = () => {};
    const decorations = new CheckDecorations({ entries: new Map(), scopedEntries: new Map([["a", item], ["b", second]]), onDidChange: (listener: () => void) => { refresh = listener; return { dispose() {} }; } } as never);
    refresh();
    vi.runAllTimers();
    const options = mocks.decorate.mock.calls.flatMap(([, list]) => list);
    expect(options).toHaveLength(1);
    expect(options[0].range.startLine).toBe(2);
    expect(options[0].hoverMessage.value).toContain("Move to Edit");
    expect(mocks.problems.mock.calls[0][0].fsPath).toBe(move.file);
    expect(mocks.problems.mock.calls[0][1]).toHaveLength(1);
    expect(mocks.problems.mock.calls[0][1][0].range).toMatchObject({ startLine: 2, startCharacter: 4, endCharacter: 11 });
    mocks.decorate.mockClear(); mocks.problems.mockClear();
    mocks.file = "C:/demo/components/address.py";
    refresh();
    vi.runAllTimers();
    expect(mocks.decorate.mock.calls.flatMap(([, list]) => list)).toHaveLength(0);
    expect(mocks.problems.mock.calls.every(([uri]) => uri.fsPath !== mocks.file)).toBe(true);
    decorations.dispose(); mocks.line = "short"; mocks.file = "c:\\demo\\pages\\main.py";
  });
});
