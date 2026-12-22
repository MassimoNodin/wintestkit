import { describe, expect, it, vi } from "vitest";
import type * as vscode from "vscode";
const references = vi.hoisted(() => vi.fn());
vi.mock("vscode", () => {
  class Emitter {
    event = () => ({ dispose() {} });
    fire() {}
    dispose() {}
  }
  class Source {
    token = { isCancellationRequested: false };
    cancel() { this.token.isCancellationRequested = true; }
    dispose() {}
  }
  return {
    EventEmitter: Emitter,
    CancellationTokenSource: Source,
    ProgressLocation: { Notification: 15 },
    Position: class { constructor(readonly line: number, readonly character: number) {} },
    Uri: { file: (path: string) => ({ toString: () => "file://" + path }) },
    commands: { executeCommand: references },
    window: {
      withProgress: (_options: unknown, work: (progress: unknown, token: unknown) => Promise<void>) =>
        work({ report() {} }, { onCancellationRequested: () => ({ dispose() {} }) }),
    },
    workspace: { onDidChangeTextDocument: () => ({ dispose() {} }) },
  };
});
import { isUnusedFromReferences, UnusedDefinitions } from "../../src/views/unusedDefinitions";

it("checks every definition of a large project", async () => {
  const project = { root: { toString: () => "file:///project" } };
  const elements = Array.from({ length: 1000 }, (_, line) => ({
    id: "Page.e" + line, name: "e" + line, kind: "element", nameRange: { start: { line, character: 4 } },
  }));
  references.mockImplementation(async (_command: string, uri: unknown, position: { line: number }) => {
    const declaration = { uri, range: { contains: () => true } };
    // Only the last one has no use.
    return position.line === 999 ? [declaration] : [declaration, { uri: { toString: () => "file:///test.py" }, range: { contains: () => false } }];
  });
  const unused = new UnusedDefinitions(
    { all: [project], onDidChange: () => ({ dispose() {} }) } as never,
    { get: () => ({ pages: [{ file: "/project/page.py", elements }] }), onDidChange: () => ({ dispose() {} }) } as never,
  );
  expect(await unused.scan()).toEqual({ cancelled: false, unavailable: 0 });
  expect(references).toHaveBeenCalledTimes(1000);
  expect([unused.count, unused.has(project as never, "Page.e999")]).toEqual([1, true]);
  unused.dispose();
});

describe("unused definition reference classification", () => {
  const uri = { toString: () => "file:///project/page.py" } as vscode.Uri;
  const position = { line: 2, character: 4 } as vscode.Position;
  const declaration = { uri, range: { contains: (value: vscode.Position) => value === position } } as vscode.Location;
  it("marks a declaration with no other references as unused", () => {
    expect(isUnusedFromReferences([declaration], uri, position)).toBe(true);
  });
  it("does not mark definitions with references elsewhere as unused", () => {
    const usage = { uri: { toString: () => "file:///project/test.py" }, range: { contains: () => false } } as unknown as vscode.Location;
    expect(isUnusedFromReferences([declaration, usage], uri, position)).toBe(false);
  });
  it("treats an empty provider answer as unknown, not unused", () => {
    expect(isUnusedFromReferences([], uri, position)).toBeUndefined();
  });
  it("leaves unavailable provider results unknown", () => {
    expect(isUnusedFromReferences(undefined, uri, position)).toBeUndefined();
  });
});
