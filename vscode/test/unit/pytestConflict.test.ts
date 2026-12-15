import { beforeEach, describe, expect, it, vi } from "vitest";
import type * as vscode from "vscode";
import type { Projects } from "../../src/projects";
const mocks = vi.hoisted(() => ({
  choice: vi.fn(),
  update: vi.fn(),
  changed: undefined as ((event: { affectsConfiguration(key: string): boolean }) => void) | undefined,
  reset: undefined as (() => Promise<void>) | undefined,
}));
vi.mock("vscode", () => ({
  workspace: {
    getWorkspaceFolder: () => ({ uri: { toString: () => "workspace" } }),
    getConfiguration: () => ({ get: () => true, update: mocks.update }),
    onDidChangeConfiguration: (callback: (event: { affectsConfiguration(key: string): boolean }) => void) => {
      mocks.changed = callback;
      return { dispose() {} };
    },
  },
  window: { showInformationMessage: mocks.choice },
  commands: { registerCommand: (_id: string, fn: () => Promise<void>) => { mocks.reset = fn; return { dispose() {} }; } },
  ConfigurationTarget: { WorkspaceFolder: 3, Global: 1 },
}));
import { PytestConflict } from "../../src/pytestConflict";
beforeEach(() => vi.clearAllMocks());
describe("duplicate pytest explorer prompt", () => {
  it.each(["Turn Off", "Keep Both", "Don't Ask Again"])(
    "honors %s and asks once per workspace",
    async (choice) => {
      mocks.choice.mockResolvedValue(choice);
      const stateUpdate = vi.fn(async () => {});
      const projects = {
        all: [{ root: {}, name: "demo" }],
        onDidChange: () => ({ dispose() {} }),
      } as unknown as Projects;
      const preferences = { get: vi.fn(() => false), set: vi.fn(async () => {}), clear: vi.fn(async () => {}) };
      const conflict = new PytestConflict(
        projects,
        { get: () => [], update: stateUpdate } as unknown as vscode.Memento,
        { error: vi.fn() } as unknown as vscode.LogOutputChannel,
        preferences as never,
      );
      await vi.waitFor(() => expect(mocks.choice).toHaveBeenCalledOnce());
      await Promise.resolve();
      mocks.changed?.({ affectsConfiguration: () => true });
      await Promise.resolve();
      expect(mocks.choice).toHaveBeenCalledOnce();
      expect(stateUpdate).toHaveBeenCalledWith("wintestkit.pytestConflict", [
        "workspace",
      ]);
      if (choice === "Turn Off")
        expect(mocks.update).toHaveBeenCalledWith("pytestEnabled", false, 3);
      else if (choice === "Don't Ask Again")
        expect(preferences.set).toHaveBeenCalledWith("pytestPrompt.dontAsk", true);
      else expect(mocks.update).not.toHaveBeenCalled();
      conflict.dispose();
    },
  );
});

describe("pytest prompt preference", () => {
  it("does not ask when the preference is set", async () => {
    const projects = { all: [{ root: {} }], onDidChange: () => ({ dispose() {} }) } as unknown as Projects;
    const conflict = new PytestConflict(projects, { get: () => [], update: vi.fn() } as never, { error: vi.fn() } as never, { get: () => true } as never);
    await Promise.resolve();
    expect(mocks.choice).not.toHaveBeenCalled();
    conflict.dispose();
  });
  it("skips prompting and asks again after reset", async () => {
    let dontAsk = true;
    const preferences = { get: () => dontAsk, clear: vi.fn(async () => { dontAsk = false; }) };
    const stateUpdate = vi.fn(async () => {});
    mocks.choice.mockResolvedValue(undefined);
    const projects = { all: [{ root: {} }], onDidChange: () => ({ dispose() {} }) } as unknown as Projects;
    const conflict = new PytestConflict(projects, { get: () => ["workspace"], update: stateUpdate } as never, { error: vi.fn() } as never, preferences as never);
    await Promise.resolve();
    expect(mocks.choice).not.toHaveBeenCalled();
    await mocks.reset?.();
    await vi.waitFor(() => expect(mocks.choice).toHaveBeenCalledTimes(2));
    expect(preferences.clear).toHaveBeenCalledWith("pytestPrompt.dontAsk");
    expect(stateUpdate).toHaveBeenCalledWith("wintestkit.pytestConflict", []);
    expect(mocks.choice).toHaveBeenCalledWith("WinTestKit will ask again about Python test discovery.");
    conflict.dispose();
  });
});
