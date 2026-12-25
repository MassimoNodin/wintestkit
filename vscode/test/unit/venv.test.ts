import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import * as path from "node:path";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  setting: undefined as string | undefined,
  inspected: {} as Record<string, unknown>,
  update: vi.fn(async () => undefined),
  select: vi.fn(async () => undefined),
}));
vi.mock("vscode", () => ({
  ConfigurationTarget: { Global: 1, Workspace: 2, WorkspaceFolder: 3 },
  workspace: { getConfiguration: () => ({ get: () => mocks.setting, inspect: () => mocks.inspected, update: mocks.update }) },
}));
vi.mock("@vscode/python-extension", () => ({
  PythonExtension: { api: async () => ({ environments: { updateActiveEnvironmentPath: mocks.select } }) },
}));
import { createVenv, useInterpreter } from "../../src/setup/venv";

let folder: string;
beforeEach(() => {
  folder = mkdtempSync(path.join(tmpdir(), "wtk-venv-"));
  mocks.setting = undefined;
  mocks.inspected = {};
  vi.clearAllMocks();
});
afterEach(() => rmSync(folder, { recursive: true, force: true }));

describe("the project's .venv", () => {
  const executable = () => path.join(folder, ".venv", "Scripts", "python.exe");
  const make = () => {
    mkdirSync(path.dirname(executable()), { recursive: true });
    writeFileSync(executable(), "");
  };
  it("is created with the chosen Python and kept out of Git", async () => {
    const run = vi.fn(async () => make());
    expect(await createVenv(folder, "C:/Python314/python.exe", run)).toBe(executable());
    expect(run).toHaveBeenCalledWith("C:/Python314/python.exe", ["-m", "venv", path.join(folder, ".venv")]);
    expect(readFileSync(path.join(folder, ".venv", ".gitignore"), "utf8")).toBe("*\n");
  });
  it("is used as it is when it exists", async () => {
    make();
    const run = vi.fn();
    expect(await createVenv(folder, "python.exe", run)).toBe(executable());
    expect(run).not.toHaveBeenCalled();
    expect(existsSync(path.join(folder, ".venv", ".gitignore"))).toBe(false);
  });
  it("never writes into a .venv folder that is something else", async () => {
    mkdirSync(path.join(folder, ".venv"));
    const run = vi.fn();
    await expect(createVenv(folder, "python.exe", run)).rejects.toThrow("already has a .venv without a Python in it");
    expect(run).not.toHaveBeenCalled();
  });
  it("says so when Python made nothing", async () => {
    await expect(createVenv(folder, "python.exe", async () => undefined)).rejects.toThrow("without creating .venv");
  });
});

describe("selecting the new environment", () => {
  const root = { fsPath: "C:/work" } as never;
  it("uses VS Code's own selection", async () => {
    await useInterpreter(root, "C:/work/.venv/Scripts/python.exe");
    expect(mocks.select).toHaveBeenCalledWith("C:/work/.venv/Scripts/python.exe", root);
    expect(mocks.update).not.toHaveBeenCalled();
  });
  it("changes wintestkit.pythonPath for this workspace when that setting is what counts", async () => {
    mocks.setting = "C:/Python314/python.exe";
    mocks.inspected = { globalValue: mocks.setting };
    await useInterpreter(root, "new.exe");
    expect(mocks.update).toHaveBeenLastCalledWith("pythonPath", "new.exe", 2);
    mocks.inspected = { workspaceFolderValue: mocks.setting };
    await useInterpreter(root, "new.exe");
    expect(mocks.update).toHaveBeenLastCalledWith("pythonPath", "new.exe", 3);
    expect(mocks.select).not.toHaveBeenCalled();
  });
});
