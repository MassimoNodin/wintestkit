import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  trusted: true,
  extras: vi.fn(async (): Promise<string[]> => []),
  localArgs: vi.fn(async () => ["-m", "pip", "install", "--upgrade", "C:/dev/wintestkit-0.1.2-py3-none-any.whl"]),
  execFile: vi.fn(),
  helper: vi.fn(),
  venv: vi.fn(async (): Promise<string> => "C:/work/.venv/Scripts/python.exe"),
  warning: vi.fn(),
  requirePip: vi.fn(async (executable: string, args: string[]) => ({ executable, args })),
  check: vi.fn(async (): Promise<{ installed: boolean; version?: string }> => ({ installed: true, version: "0.4.0" })),
  args: vi.fn((): string[] | undefined => ["-m", "pip", "install", "--upgrade", "--force-reinstall", "wintestkit>=0.1.1,<0.2.0"]),
}));
vi.mock("node:child_process", () => ({ execFile: (...args: unknown[]) => {
  const command = args[1] as string[];
  if (command[0] === "-I") {
    Promise.resolve(mocks.helper(command[2], command[3] && JSON.parse(command[3]))).then(
      (result) => (args[3] as (error: unknown, stdout: string, stderr: string) => void)(null, JSON.stringify(result), ""),
      (error) => (args[3] as (error: unknown, stdout: string, stderr: string) => void)(error, "", String(error)),
    );
  } else mocks.execFile(...args);
} }));
vi.mock("../../src/python", () => ({ installedExtras: mocks.extras, installArguments: mocks.args, checkWintestkit: mocks.check, requirePip: mocks.requirePip }));
vi.mock("../../src/setup/devPackages", () => ({
  DevPackages: class {
    view = () => ({ source: "local" });
    arguments = mocks.localArgs;
    select = vi.fn();
  },
}));
vi.mock("vscode", () => {
  class EventEmitter {
    private listeners = new Set<(value: unknown) => void>();
    event = (listener: (value: unknown) => void) => {
      this.listeners.add(listener);
      return { dispose: () => this.listeners.delete(listener) };
    };
    fire(value?: unknown) {
      this.listeners.forEach((listener) => listener(value));
    }
    dispose() {}
  }
  return { EventEmitter, window: { showWarningMessage: mocks.warning }, workspace: { get isTrusted() { return mocks.trusted; } } };
});
vi.mock("../../src/setup/venv", () => ({ createVenv: mocks.venv }));
import { installFailure, PackageInstaller } from "../../src/setup/install";
import { compareReleaseVersions as compareVersions } from "../../src/compatibility";

describe("package versions", () => {
  it("compares numbers, not text", () => {
    expect(compareVersions("0.10.0", "0.9.9")).toBeGreaterThan(0);
    expect(compareVersions("0.4.0", "0.4.0")).toBe(0);
    expect(compareVersions("0.1", "0.1.0")).toBe(0);
    expect(compareVersions("1.0.0", "0.99.99")).toBeGreaterThan(0);
    expect(compareVersions("0.4.0+local", "0.4.0")).toBe(0);
  });
  it("finds the reason in pip's output", () => {
    expect(installFailure("Collecting x\nERROR: No matching distribution found for wintestkit\n")).toBe(
      "ERROR: No matching distribution found for wintestkit",
    );
    expect(installFailure("something\nwent wrong")).toBe("something went wrong");
    expect(installFailure("")).toBe("pip did not say why");
  });
});

describe("installing the package", () => {
  it.each([{ installed: false }, { installed: true }])("rejects an unverifiable post-install package %j", async (installed) => {
    finish(null);
    mocks.check.mockResolvedValue(installed);
    const installer = new PackageInstaller(log);
    expect(await installer.install(folder, "python.exe")).toBe(false);
    expect(installer.error).toBeTruthy();
  });
  it.each(["0.1.0", "invalid"])("does not report success if pip leaves incompatible %s installed", async (version) => {
    finish(null);
    mocks.check.mockResolvedValue({ installed: true, version });
    const installer = new PackageInstaller(log);
    expect(await installer.install(folder, "python.exe")).toBe(false);
    expect(installer.error).toMatch(/WinTestKit|Python/);
    expect(installer.error).not.toContain("python.exe");
    expect(installer.error).not.toContain("requires wintestkit");
  });
  const log = { info: vi.fn() } as never;
  const folder = { fsPath: "C:/work" } as never;
  beforeEach(() => {
    vi.clearAllMocks();
    mocks.trusted = true;
    mocks.helper.mockReset().mockResolvedValue([]);
    mocks.warning.mockReset();
    mocks.requirePip.mockImplementation(async (executable, args) => ({ executable, args }));
    mocks.check.mockResolvedValue({ installed: true, version: "0.4.0" });
    mocks.args.mockReturnValue(["-m", "pip", "install", "--upgrade", "--force-reinstall", "wintestkit>=0.1.1,<0.2.0"]);
  });
  afterEach(() => vi.unstubAllGlobals());
  const finish = (error: Error | null, stdout = "", stderr = "") =>
    mocks.execFile.mockImplementation((_file, _args, _options, callback) => callback(error, stdout, stderr));

  it("runs pip in the chosen interpreter without a terminal, and reports being busy meanwhile", async () => {
    let done: (() => void) | undefined;
    mocks.execFile.mockImplementation((_file, _args, _options, callback) => {
      done = () => callback(null, "Successfully installed", "");
    });
    const installer = new PackageInstaller(log);
    const changed = vi.fn();
    installer.onDidChange(changed);
    const result = installer.install(folder, "C:/py/python.exe");
    expect(installer.checking).toBe(false);
    await vi.waitFor(() => expect(done).toBeDefined());
    expect(await installer.install(folder, "C:/py/python.exe")).toBe(false);
    done?.();
    expect(await result).toBe(true);
    expect(installer.busy).toBe(false);
    expect(installer.error).toBeUndefined();
    // Until the setup checks have looked at the new package, the step stays "checking".
    expect(installer.checking).toBe(true);
    expect(mocks.execFile).toHaveBeenCalledOnce();
    expect(mocks.execFile.mock.calls[0][0]).toBe("C:/py/python.exe");
    expect(mocks.requirePip).toHaveBeenCalledWith("C:/py/python.exe", mocks.execFile.mock.calls[0][1]);
    expect(mocks.execFile.mock.calls[0][1]).toEqual(["-m", "pip", "install", "--upgrade", "--force-reinstall", "wintestkit>=0.1.1,<0.2.0"]);
    expect(changed).toHaveBeenCalledTimes(2);
    installer.checked();
    expect(installer.checking).toBe(false);
    expect(changed).toHaveBeenCalledTimes(3);
    installer.checked();
    expect(changed).toHaveBeenCalledTimes(3);
  });

  it("creates the project's .venv, and says whether that or the package failed", async () => {
    const installer = new PackageInstaller(log);
    expect(await installer.createVenv(folder, "C:/py/python.exe")).toBe("C:/work/.venv/Scripts/python.exe");
    expect(mocks.venv).toHaveBeenCalledWith("C:/work", "C:/py/python.exe");
    mocks.venv.mockRejectedValueOnce(new Error("No module named venv"));
    expect(await installer.createVenv(folder, "C:/py/python.exe")).toBeUndefined();
    expect(installer).toMatchObject({ busy: false, creatingVenv: true, error: "No module named venv" });
    finish(new Error("exit 1"), "", "ERROR: no network");
    expect(await installer.install(folder, "C:/py/python.exe")).toBe(false);
    expect(installer.creatingVenv).toBe(false);
  });
  it("upgrades the extras that are installed", async () => {
    finish(null);
    mocks.extras.mockResolvedValueOnce(["mcp", "web"]);
    await new PackageInstaller(log).install(folder, "C:/py/python.exe", true);
    expect(mocks.extras).toHaveBeenCalledWith("C:/py/python.exe");
    expect(mocks.args).toHaveBeenCalledWith(["mcp", "web"]);
    await new PackageInstaller(log).install(folder, "C:/py/python.exe", true);
    expect(mocks.args).toHaveBeenLastCalledWith([]);
  });

  it("cancels when a holder is not closed", async () => {
    const holders = [{ pid: 123, name: "App.exe", started: "123456789012345678" }];
    mocks.helper.mockResolvedValueOnce(holders);
    mocks.warning.mockResolvedValueOnce(undefined);
    const installer = new PackageInstaller(log);
    expect(await installer.install(folder, "python.exe")).toBe(false);
    expect(mocks.execFile).not.toHaveBeenCalled();
  });

  it("closes holders before installing", async () => {
    const holders = [{ pid: 123, name: "App.exe", started: "123456789012345678" }];
    mocks.helper.mockResolvedValueOnce(holders).mockResolvedValueOnce([]);
    mocks.warning.mockResolvedValueOnce("Close and install");
    finish(null);
    expect(await new PackageInstaller(log).install(folder, "python.exe")).toBe(true);
    expect(mocks.helper).toHaveBeenCalledWith("close", holders);
  });

  it("asks before force closing remaining holders", async () => {
    const holders = [{ pid: 123, name: "App.exe", started: "123456789012345678" }];
    mocks.helper.mockResolvedValueOnce(holders).mockResolvedValueOnce(holders).mockResolvedValueOnce([]);
    mocks.warning.mockResolvedValueOnce("Close and install").mockResolvedValueOnce("Force close");
    finish(null);
    expect(await new PackageInstaller(log).install(folder, "python.exe")).toBe(true);
    expect(mocks.helper).toHaveBeenCalledWith("force", holders);
    expect(mocks.warning).toHaveBeenCalledTimes(2);
  });

  it("reports locked inspector files with holder names", async () => {
    const holders = [{ pid: 123, name: "App.exe", started: "123456789012345678" }];
    mocks.helper.mockResolvedValueOnce([]).mockResolvedValueOnce(holders);
    finish(new Error("failed"), "", "ERROR: WinError 5 Access is denied wintestkit_inspector");
    const installer = new PackageInstaller(log);
    expect(await installer.install(folder, "python.exe")).toBe(false);
    expect(installer.error).toContain("App.exe (PID 123)");
    expect(installer.error).not.toContain("WinError");
  });

  it("runs and logs the selected uv command", async () => {
    const args = ["pip", "install", "--python", "C:/py/python.exe", "wintestkit"];
    mocks.requirePip.mockResolvedValue({ executable: "C:/uv.exe", args });
    finish(null, "installed");
    const installer = new PackageInstaller(log);
    expect(await installer.install(folder, "C:/py/python.exe")).toBe(true);
    expect(mocks.execFile).toHaveBeenCalledWith("C:/uv.exe", args, expect.any(Object), expect.any(Function));
    expect((log as { info: ReturnType<typeof vi.fn> }).info).toHaveBeenCalledWith(expect.stringContaining('"C:/uv.exe" "pip" "install"'));
    expect((log as { info: ReturnType<typeof vi.fn> }).info).toHaveBeenCalledWith(expect.stringContaining("Install succeeded"));
  });

  it("keeps the reason when pip fails, and clears it on the next attempt", async () => {
    finish(new Error("exit 1"), "", "ERROR: Could not find a version that satisfies the requirement wintestkit");
    const installer = new PackageInstaller(log);
    expect(await installer.install(folder, "python.exe")).toBe(false);
    expect(installer.error).toContain("Could not find a version");
    finish(null);
    expect(await installer.install(folder, "python.exe")).toBe(true);
    expect(installer.error).toBeUndefined();
  });

  it("ignores saved development selections and local handlers in production", async () => {
    vi.stubGlobal("__WTK_DEV__", false);
    finish(null);
    const installer = new PackageInstaller(log, {} as never);
    expect(installer.development).toBeUndefined();
    await installer.selectSource(folder, "local");
    expect(await installer.install(folder, "python.exe")).toBe(true);
    expect(mocks.localArgs).not.toHaveBeenCalled();
    expect(mocks.execFile.mock.calls[0][1]).toEqual(["-m", "pip", "install", "--upgrade", "--force-reinstall", "wintestkit>=0.1.1,<0.2.0"]);
  });
  it("uses the selected wheel only in a development build", async () => {
    vi.stubGlobal("__WTK_DEV__", true);
    finish(null);
    const installer = new PackageInstaller(log, {} as never);
    expect(installer.development).toBeDefined();
    expect(await installer.install(folder, "python.exe")).toBe(true);
    expect(mocks.args).not.toHaveBeenCalled();
    expect(mocks.execFile.mock.calls[0][1]).toEqual(await mocks.localArgs());
  });
  it("will not run pip in an untrusted workspace", async () => {
    mocks.trusted = false;
    const installer = new PackageInstaller(log);
    await expect(installer.install(folder, "python.exe")).rejects.toThrow("Trust");
    expect(mocks.execFile).not.toHaveBeenCalled();
    expect(mocks.requirePip).not.toHaveBeenCalled();
  });
  it("does nothing when installation argument selection is cancelled", async () => {
    mocks.args.mockReturnValue(undefined);
    const installer = new PackageInstaller(log);
    expect(await installer.install(folder, "python.exe")).toBe(false);
    expect(mocks.execFile).not.toHaveBeenCalled();
    expect(mocks.requirePip).not.toHaveBeenCalled();
    expect(installer.busy).toBe(false);
  });
  it("fails without installing or checking packages when the pip probe fails", async () => {
    mocks.requirePip.mockRejectedValue(new Error("pip unavailable; use uv pip install --python 'python.exe'"));
    const installer = new PackageInstaller(log);
    expect(await installer.install(folder, "python.exe")).toBe(false);
    expect(installer.error).toContain("uv pip install --python");
    expect(installer.busy).toBe(false);
    expect(mocks.execFile).not.toHaveBeenCalled();
    expect(mocks.check).not.toHaveBeenCalled();
  });
});
