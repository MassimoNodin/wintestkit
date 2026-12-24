import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({ execFile: vi.fn(), executeTask: vi.fn() }));
vi.mock("node:child_process", () => ({ execFile: mocks.execFile }));
vi.mock("vscode", () => ({
  workspace: { isTrusted: true, getConfiguration: () => ({ get: () => "C:/venv/python.exe" }), getWorkspaceFolder: () => undefined },
  tasks: { executeTask: mocks.executeTask },
  TaskScope: { Workspace: 2 }, TaskRevealKind: { Always: 1 }, TaskPanelKind: { Dedicated: 2 },
  ProcessExecution: class { constructor(readonly process: string, readonly args: string[], readonly options: unknown) {} },
  Task: class { presentationOptions: unknown; constructor(readonly definition: unknown, readonly scope: unknown, readonly name: string, readonly source: string, readonly execution: unknown) {} },
}));
vi.mock("@vscode/python-extension", () => ({ PythonExtension: {} }));

import { installArguments, installedExtras, requirePip, runTerminal } from "../../src/python";
import { ALLOW_PRERELEASE, PYTHON_REQUIREMENT, upgradeRequirement } from "../../src/compatibility";

beforeEach(() => vi.clearAllMocks());

it("constrains production package installation to the supported range", () => {
  expect(installArguments([])).toEqual([
    "-m", "pip", "install", "--upgrade", "--force-reinstall", ...(ALLOW_PRERELEASE ? ["--pre"] : []), upgradeRequirement([]),
  ]);
});

it("keeps the libraries of installed extras in step with the package", async () => {
  mocks.execFile.mockImplementationOnce((_file, _args, _options, callback) => callback(null, "mcp\r\nweb\r\n"));
  const extras = await installedExtras("python.exe");
  expect(extras).toEqual(["mcp", "web"]);
  expect(installArguments(extras).at(-1)).toMatch(/^wintestkit\[inspector,mcp,web\]==/);
  mocks.execFile.mockImplementationOnce((_file, _args, _options, callback) => callback(null, ""));
  expect(await installedExtras("python.exe")).toEqual([]);
  mocks.execFile.mockImplementationOnce((_file, _args, _options, callback) => callback(new Error("No package metadata"), ""));
  expect(await installedExtras("python.exe")).toEqual([]);
});

describe("installer selection", () => {
  it("uses pip when available", async () => {
    mocks.execFile.mockImplementation((_file, _args, _options, callback) => callback(null));
    const args = installArguments([]);
    expect(await requirePip("python.exe", args)).toEqual({ executable: "python.exe", args });
    expect(mocks.execFile).toHaveBeenCalledExactlyOnceWith("python.exe", ["-I", "-m", "pip", "--version"], { timeout: 10000, windowsHide: true }, expect.any(Function));
  });
  it.each([false, true])("uses uv with prerelease=%s", async (prerelease) => {
    mocks.execFile.mockImplementation((file, _args, _options, callback) => callback(file === "uv" ? null : new Error("missing")));
    const args = ["-m", "pip", "install", ...(prerelease ? ["--pre"] : []), upgradeRequirement([])];
    expect(await requirePip("python.exe", args)).toEqual({ executable: "uv", args: ["pip", "install", "--python", "python.exe", "--upgrade", "--reinstall-package", "wintestkit", "--reinstall-package", "wintestkit-inspector", ...(prerelease ? ["--prerelease", "allow"] : []), upgradeRequirement([])] });
  });
  it("checks profile locations after PATH", async () => {
    vi.stubEnv("USERPROFILE", "C:/Users/test");
    mocks.execFile.mockImplementation((file, _args, _options, callback) => callback(String(file).includes(".cargo") ? null : new Error("missing")));
    const result = await requirePip("python.exe", installArguments([]));
    expect(result.executable).toContain(".cargo");
    expect(mocks.execFile.mock.calls.map((call) => call[0])).toHaveLength(4);
    vi.unstubAllEnvs();
  });
  it("keeps manual guidance when neither is available", async () => {
    mocks.execFile.mockImplementation((_file, _args, _options, callback) => callback(new Error("missing")));
    await expect(requirePip("C:/O'Brien/python.exe", ["--pre", PYTHON_REQUIREMENT])).rejects.toThrow("uv pip install --python 'C:/O''Brien/python.exe' --upgrade --prerelease allow '" + PYTHON_REQUIREMENT + "'");
  });
});

describe("commands run in a terminal", () => {
  it("runs as a task, whose terminal stays open so the result can be read", async () => {
    await runTerminal({ fsPath: "C:/demo" } as never, ["-m", "wintestkit", "doctor"], "Check Environment");
    const task = mocks.executeTask.mock.calls[0][0];
    expect(task.name).toBe("Check Environment");
    expect(task.execution).toMatchObject({ process: "C:/venv/python.exe", args: ["-m", "wintestkit", "doctor"], options: { cwd: "C:/demo" } });
    expect(task.presentationOptions).toMatchObject({ reveal: 1 });
  });
});
