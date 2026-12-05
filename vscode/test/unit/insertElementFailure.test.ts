import { describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({ handler: undefined as ((suggestion: unknown) => Promise<void>) | undefined, error: vi.fn(), log: vi.fn(), show: vi.fn() }));
vi.mock("vscode", () => ({
  commands: { registerCommand: (_name: string, handler: typeof mocks.handler) => { mocks.handler = handler; return { dispose() {} }; } },
  window: { showQuickPick: vi.fn(async (items: unknown[]) => items[0]), showInputBox: vi.fn(async () => "button"), showErrorMessage: mocks.error },
  workspace: { isTrusted: true, fs: { stat: vi.fn(async () => ({})) }, openTextDocument: vi.fn(async () => { throw new Error("private failure"); }) },
  Uri: { file: (file: string) => ({ fsPath: file }) },
}));
import { registerInsertElement } from "../../src/spy/insertElement";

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
