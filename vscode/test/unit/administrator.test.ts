import { describe, expect, it, vi } from "vitest";
import type * as vscode from "vscode";
vi.mock("vscode", () => ({}));
vi.mock("../../src/testing/runMode", () => ({ effectiveRunMode: (_root: unknown, configured: unknown) => configured ?? "per-test" }));
import {
  administratorChosen, blockedText, chooseAdministrator, initializeAdministrator, onDidChangeAdministrator, restartQuestion, startsAsAdministrator,
} from "../../src/setup/administrator";

describe("an app that runs as administrator", () => {
  it("asks before VS Code restarts: what for, what closes, and that Windows asks too", () => {
    expect(restartQuestion("Orders")).toEqual({
      message: "Restart VS Code as administrator?",
      detail: "WinTestKit can only start and test Orders as administrator when VS Code is administrator too." +
        "\n\nAll VS Code windows close and open again, and running terminals stop.\n\nWindows then asks for your permission.",
      button: "Restart as administrator",
    });
    expect(restartQuestion("regedit", true).detail).toMatch(/^The Spy can only read regedit when VS Code is administrator too\./);
  });
  it("remembers the checkbox for each project, and counts it only where it is shown and works", async () => {
    const values = new Map<string, unknown>();
    initializeAdministrator({ get: (key: string) => values.get(key), update: async (key: string, value: unknown) => { values.set(key, value); } } as unknown as vscode.Memento);
    const root = (name: string) => ({ toString: () => name }) as vscode.Uri;
    const changed = vi.fn();
    const listening = onDidChangeAdministrator(changed);
    await chooseAdministrator(root("a"), true);
    expect([administratorChosen(root("a")), administratorChosen(root("b")), changed.mock.calls.length]).toEqual([true, false, 1]);
    expect([true, false, undefined].map((elevated) => startsAsAdministrator(root("a"), undefined, elevated))).toEqual([true, false, false]);
    expect(startsAsAdministrator(root("a"), "attach", true)).toBe(false);
    listening.dispose();
    await chooseAdministrator(root("a"), false);
    expect([administratorChosen(root("a")), changed.mock.calls.length]).toEqual([false, 1]);
    // Off leaves nothing behind.
    expect([...values.values()]).toEqual([undefined]);
  });
  it("says why nothing works on it, and what to do", () => {
    expect(blockedText("the application")).toMatch(/^The application runs as administrator and VS Code doesn't, so Windows blocks the Spy, checks and tests\./);
  });
});
