import { beforeEach, describe, expect, it, vi } from "vitest";
import type { FlowRuns } from "../../src/editor/flowRuns";
import type { FlowStatus } from "../../src/editor/lensModel";

const mocks = vi.hoisted(() => ({
  editors: [] as Array<{ document: { uri: { fsPath: string }; lineCount: number }; setDecorations: ReturnType<typeof vi.fn> }>,
  edited: undefined as ((event: unknown) => void) | undefined,
  closed: undefined as ((document: unknown) => void) | undefined,
  style: { dispose: vi.fn() },
}));
vi.mock("vscode", () => ({
  ThemeColor: class {
    constructor(readonly id: string) {}
  },
  Range: class {
    constructor(readonly startLine: number, readonly startCharacter: number, readonly endLine: number, readonly endCharacter: number) {}
  },
  window: {
    createTextEditorDecorationType: () => mocks.style,
    onDidChangeVisibleTextEditors: () => ({ dispose() {} }),
    get visibleTextEditors() {
      return mocks.editors;
    },
  },
  workspace: {
    onDidChangeTextDocument: (listener: (event: unknown) => void) => {
      mocks.edited = listener;
      return { dispose() {} };
    },
    onDidCloseTextDocument: (listener: (document: unknown) => void) => {
      mocks.closed = listener;
      return { dispose() {} };
    },
  },
}));
import { FlowFailureMarks } from "../../src/editor/flowMarks";

const file = "C:\\project\\flows\\tour.py";
const failed = (kind: "element_not_found" | "other" = "element_not_found"): FlowStatus => ({
  status: "failed",
  durationMs: 1,
  failure: { kind, summary: "print_button wasn't found.", file, line: 5 },
});
let states: Map<string, FlowStatus>;
let fire: () => void;
let marks: FlowFailureMarks;
const editor = (path: string) => ({ document: { uri: { fsPath: path }, lineCount: 20 }, setDecorations: vi.fn() });
const lastOptions = (shown: ReturnType<typeof editor>) =>
  shown.setDecorations.mock.calls.at(-1)?.[1] as Array<{ range: { startLine: number }; renderOptions: { after: { contentText: string } } }>;

beforeEach(() => {
  states = new Map();
  mocks.editors = [];
  const listeners: Array<() => void> = [];
  fire = () => listeners.forEach((listener) => listener());
  marks = new FlowFailureMarks({
    states,
    onDidChange: (listener: () => void) => {
      listeners.push(listener);
      return { dispose() {} };
    },
  } as unknown as FlowRuns);
});

describe("flow failure line mark", () => {
  it("marks the line where the flow stopped, with the reason", () => {
    const shown = editor("c:\\project\\flows\\TOUR.py");
    mocks.editors = [shown];
    states.set("tour", failed());
    fire();
    expect(lastOptions(shown)).toHaveLength(1);
    expect(lastOptions(shown)[0].range.startLine).toBe(4);
    expect(lastOptions(shown)[0].renderOptions.after.contentText).toBe("  \u2715 stopped here: not found");
  });
  it("says only 'stopped here' for an unexplained stop, and leaves other files alone", () => {
    const shown = editor(file);
    const other = editor("C:\\project\\flows\\other.py");
    mocks.editors = [shown, other];
    states.set("tour", failed("other"));
    fire();
    expect(lastOptions(shown)[0].renderOptions.after.contentText).toBe("  \u2715 stopped here");
    expect(lastOptions(other)).toEqual([]);
  });
  it("clears when the flow runs again", () => {
    const shown = editor(file);
    mocks.editors = [shown];
    states.set("tour", failed());
    fire();
    states.set("tour", { status: "running" });
    fire();
    expect(lastOptions(shown)).toEqual([]);
  });
  it("clears when the document is edited, and stays clear for that result", () => {
    const shown = editor(file);
    mocks.editors = [shown];
    states.set("tour", failed());
    fire();
    mocks.edited?.({ document: { uri: { fsPath: file } }, contentChanges: [{}] });
    expect(lastOptions(shown)).toEqual([]);
    fire();
    expect(lastOptions(shown)).toEqual([]);
    // A new failure is marked again.
    states.set("tour", failed());
    fire();
    expect(lastOptions(shown)).toHaveLength(1);
  });
  it("ignores an edit that changes nothing, and an edit elsewhere", () => {
    const shown = editor(file);
    mocks.editors = [shown];
    states.set("tour", failed());
    fire();
    mocks.edited?.({ document: { uri: { fsPath: file } }, contentChanges: [] });
    mocks.edited?.({ document: { uri: { fsPath: "C:\\project\\other.py" } }, contentChanges: [{}] });
    fire();
    expect(lastOptions(shown)).toHaveLength(1);
  });
  it("clears when the document closes", () => {
    const shown = editor(file);
    mocks.editors = [shown];
    states.set("tour", failed());
    fire();
    mocks.closed?.({ uri: { fsPath: file } });
    expect(lastOptions(shown)).toEqual([]);
  });
  it("does not mark a failure that names no line", () => {
    const shown = editor(file);
    mocks.editors = [shown];
    states.set("tour", { status: "failed", durationMs: 1, failure: { kind: "app_not_running", summary: "x" } });
    fire();
    expect(lastOptions(shown)).toEqual([]);
    marks.dispose();
  });
});
