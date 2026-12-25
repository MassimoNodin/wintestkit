import { EventEmitter } from "node:events";
import { PassThrough } from "node:stream";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type * as vscode from "vscode";
import { commands } from "vscode";

const mocks = vi.hoisted(() => ({
  spawn: vi.fn(),
  installed: vi.fn(),
  interpreter: vi.fn(),
  trusted: true,
  showError: vi.fn(async (): Promise<string | undefined> => undefined),
  showInfo: vi.fn(() => Promise.resolve(undefined)),
  notices: undefined as unknown as ReturnType<typeof import("./notices").fakeNotices>,
}));
vi.mock("node:child_process", () => ({ spawn: mocks.spawn }));
vi.mock("../../src/python", () => ({
  checkWintestkit: mocks.installed,
  getInterpreter: mocks.interpreter,
  describeInterpreter: async () => ({ name: "venv", path: "python.exe" }),
}));
vi.mock("vscode", async () => {
  mocks.notices = (await import("./notices")).fakeNotices();
  return {
  ProgressLocation: mocks.notices.ProgressLocation,
  EventEmitter: class {
    event = () => ({ dispose() {} });
    fire() {}
    dispose() {}
  },
  workspace: {
    get isTrusted() {
      return mocks.trusted;
    },
    getConfiguration: () => ({ get: () => "info" }),
  },
  window: {
    showErrorMessage: mocks.showError,
    showInformationMessage: mocks.showInfo,
    withProgress: mocks.notices.withProgress,
  },
  commands: { executeCommand: vi.fn(), registerCommand: mocks.notices.registerCommand },
  };
});
import { ServerManager, type Project } from "../../src/server/serverManager";
import { ALLOW_PRERELEASE, PYTHON_REQUIREMENT } from "../../src/compatibility";
import { problemNotices, registerNoticeActions } from "../../src/setup/problemNotice";

class Child extends EventEmitter {
  stdin = new PassThrough();
  stdout = new PassThrough();
  stderr = new PassThrough();
  kill = vi.fn(() => {
    this.emit("exit", 0);
    this.emit("close", 0);
    return true;
  });
  requests: Record<string, unknown>[] = [];
  constructor(initializationError?: { code: number; message: string }, initialized: unknown = { protocolVersion: 1, wintestkitVersion: "0.4.0" }) {
    super();
    this.stdin.on("data", (chunk) => {
      const request = JSON.parse(String(chunk));
      this.requests.push(request);
      const result =
        request.method === "initialize" ? initialized : null;
      this.stdout.write(
        JSON.stringify({
          jsonrpc: "2.0",
          id: request.id,
          ...(request.method === "initialize" && initializationError
            ? { error: initializationError }
            : { result }),
        }) + "\n",
      );
    });
  }
}
const project = {
  root: { fsPath: "C:\demo", toString: () => "demo" },
  name: "demo",
} as Project;
const log = {
  info: vi.fn(),
  error: vi.fn(),
  debug: vi.fn(),
  show: vi.fn(),
} as unknown as vscode.LogOutputChannel;
let manager: ServerManager;
beforeEach(() => {
  vi.clearAllMocks();
  problemNotices.reset();
  registerNoticeActions();
  mocks.notices.shown.length = 0;
  mocks.trusted = true;
  mocks.interpreter.mockResolvedValue("python.exe");
  mocks.installed.mockResolvedValue({ installed: true, version: "0.4.0" });
  mocks.spawn.mockImplementation(() => new Child());
  manager = new ServerManager(log);
});
afterEach(async () => {
  await manager.shutdown();
  vi.useRealTimers();
});
describe("server manager", () => {
  it("waits for a starting server before a configuration restart", async () => {
    let resolveInterpreter!: (value: string) => void;
    mocks.interpreter.mockImplementationOnce(() => new Promise<string>((resolve) => { resolveInterpreter = resolve; }));
    const starting = manager.get(project);
    const reloading = manager.restart(project);
    expect(mocks.spawn).not.toHaveBeenCalled();
    resolveInterpreter("python.exe");
    await expect(starting).resolves.toBeDefined();
    await expect(reloading).resolves.toBeDefined();
    expect(mocks.spawn).toHaveBeenCalledTimes(2);
    expect(log.error).not.toHaveBeenCalledWith(expect.stringContaining("server stopped"));
  });

  it("restarts for a settings change only a server that was started", async () => {
    await expect(manager.restartIfStarted(project)).resolves.toBeUndefined();
    expect(mocks.spawn).not.toHaveBeenCalled();
    await manager.get(project);
    await expect(manager.restartIfStarted(project)).resolves.toBeDefined();
    expect(mocks.spawn).toHaveBeenCalledTimes(2);
  });
  it("restarts a server whose first start is still running, since it may have read the old settings", async () => {
    const starting = manager.get(project);
    await expect(manager.restartIfStarted(project)).resolves.toBeDefined();
    await expect(starting).resolves.toBeDefined();
    expect(mocks.spawn).toHaveBeenCalledTimes(2);
  });
  it("never brings back a removed project's server, and starts a new one when the project returns", async () => {
    await manager.shutdown();
    let listed = true;
    manager = new ServerManager(log, () => listed);
    const first = await manager.get(project);
    // The configuration is deleted: a restart is under way when the project leaves the list.
    const restarting = manager.restart(project);
    listed = false;
    const released = manager.release(project);
    await expect(restarting).rejects.toThrow("The project was removed");
    await released;
    await expect(manager.get(project)).rejects.toThrow("The project was removed");
    expect(mocks.spawn).toHaveBeenCalledTimes(1);
    expect(mocks.spawn.mock.results[0].value.kill).toHaveBeenCalled();
    expect(manager.state(project)).toBe("stopped");
    // The configuration is back: the next launch must not reach a server that started without it.
    listed = true;
    const second = await manager.get(project);
    expect(second).not.toBe(first);
    expect(mocks.spawn).toHaveBeenCalledTimes(2);
  });
  it("creates a fresh private capability for each spawned server", async () => {
    const old = process.env.WINTESTKIT_SPY_HOST_CAPABILITY;
    process.env.WINTESTKIT_SPY_HOST_CAPABILITY = "inherited-secret";
    try {
      const first = await manager.get(project);
      await manager.release(project);
      const second = await manager.get(project);
      const capabilities = mocks.spawn.mock.calls.map((call) => call[2].env.WINTESTKIT_SPY_HOST_CAPABILITY as string);
      expect(capabilities).toHaveLength(2);
      expect(Buffer.from(capabilities[0], "base64")).toHaveLength(32);
      expect(capabilities[0]).not.toBe(capabilities[1]);
      expect(capabilities).not.toContain("inherited-secret");
      expect(first.hostCapability).toBe(capabilities[0]); expect(second.hostCapability).toBe(capabilities[1]);
      expect(JSON.stringify(vi.mocked(log.info).mock.calls)).not.toContain(capabilities[0]);
    } finally {
      if (old === undefined) delete process.env.WINTESTKIT_SPY_HOST_CAPABILITY; else process.env.WINTESTKIT_SPY_HOST_CAPABILITY = old;
    }
  });
  it.each(["0.1.0", "0.5.0", ...(ALLOW_PRERELEASE ? [] : ["0.4.1rc1"]), "bad", undefined])("blocks incompatible probed package %s without retrying", async (version) => {
    vi.useFakeTimers();
    mocks.installed.mockResolvedValue({ installed: true, version });
    await expect(manager.get(project)).rejects.toThrow("requires " + PYTHON_REQUIREMENT);
    await vi.advanceTimersByTimeAsync(60000);
    await expect(manager.get(project)).rejects.toThrow("Selected interpreter: python.exe");
    expect(mocks.spawn).not.toHaveBeenCalled();
    expect(mocks.notices.shown).toHaveLength(1);
    expect(manager.state(project)).toBe("error");
  });
  it.each([
    null,
    {},
    { wintestkitVersion: "0.4.0", protocolVersion: 2 },
    { wintestkitVersion: "0.4.0", protocolVersion: "1" },
    { wintestkitVersion: "0.1.0", protocolVersion: 1 },
    { wintestkitVersion: "0.5.0", protocolVersion: 1 },
  ])("blocks incompatible initialize response %j without crash recovery", async (initialized) => {
    vi.useFakeTimers();
    mocks.spawn.mockImplementation(() => new Child(undefined, initialized));
    await expect(manager.get(project)).rejects.toThrow("WinTestKit extension");
    await vi.advanceTimersByTimeAsync(60000);
    await expect(manager.get(project)).rejects.toThrow("WinTestKit extension");
    const child = mocks.spawn.mock.results[0].value as Child;
    expect(child.requests.map((request) => request.method)).toEqual(["initialize"]);
    expect(child.kill).toHaveBeenCalledOnce();
    expect(mocks.spawn).toHaveBeenCalledOnce();
    expect(mocks.notices.shown).toHaveLength(1);
    expect(log.error).not.toHaveBeenCalledWith(expect.stringContaining("stopped unexpectedly"));
  });
  it.each([
    ["0.5.0", "Update extension", "wintestkit.updateExtension"],
    ["0.1.0", "Upgrade WinTestKit", "wintestkit.installCompatiblePackage"],
    ["0.5.0", "Choose Python", "wintestkit.selectInterpreter"],
  ])("with %s, routes the %s recovery action", async (version, choice, command) => {
    mocks.installed.mockResolvedValue({ installed: true, version });
    await expect(manager.get(project)).rejects.toThrow(version === "0.5.0" ? "too new" : "too old");
    mocks.notices.shown[0].choose(choice);
    await vi.waitFor(() => expect(commands.executeCommand).toHaveBeenCalledWith(
      command, ...(choice === "Update extension" ? [] : [project.root]),
    ));
  });
  it("words the pop-up like the sidebar and writes the details to the log on request", async () => {
    mocks.installed.mockResolvedValue({ installed: true, version: "0.1.0" });
    await expect(manager.get(project)).rejects.toThrow("too old");
    const { text: message, buttons } = mocks.notices.shown[0];
    mocks.notices.shown[0].choose("Details");
    expect(message).toContain("WinTestKit 0.1.0 in venv is too old for this extension");
    expect(message).not.toContain("python.exe");
    expect(message).not.toContain(PYTHON_REQUIREMENT);
    expect(buttons).toEqual(["Upgrade WinTestKit", "Choose Python", "Details"]);
    await vi.waitFor(() => expect(log.show).toHaveBeenCalled());
    expect(JSON.stringify(vi.mocked(log.info).mock.calls)).toContain("Interpreter: python.exe");
    expect(manager.problem(project)?.kind).toBe("tooOld");
  });
  it("pops up once for a problem, then again for a different one", async () => {
    mocks.installed.mockResolvedValue({ installed: true, version: "0.1.0" });
    await expect(manager.get(project)).rejects.toThrow("too old");
    await manager.restart(project).catch(() => undefined);
    await manager.get(project).catch(() => undefined);
    expect(mocks.notices.shown).toHaveLength(1);
    mocks.installed.mockResolvedValue({ installed: true, version: "0.5.0" });
    await manager.restart(project).catch(() => undefined);
    await manager.get(project).catch(() => undefined);
    expect(mocks.notices.shown.map((notice) => notice.closed)).toEqual([true, false]);
  });
  it("recovers after repairing the package in the selected interpreter", async () => {
    mocks.installed.mockResolvedValue({ installed: true, version: "0.1.0" });
    await expect(manager.get(project)).rejects.toThrow("too old");
    mocks.installed.mockResolvedValue({ installed: true, version: "0.4.0" });
    await manager.restartUsingInterpreter("python.exe");
    expect(manager.state(project)).toBe("ready");
    expect(mocks.notices.open()).toEqual([]);
  });
  it("recovers from incompatibility after changing interpreters", async () => {
    mocks.installed.mockResolvedValueOnce({ installed: true, version: "0.5.0" });
    await expect(manager.get(project)).rejects.toThrow("too new");
    mocks.interpreter.mockResolvedValue("compatible-python.exe");
    await manager.restartIfInterpreterChanged(project);
    expect((await manager.get(project)).python).toBe("compatible-python.exe");
  });
  it("coalesces starts, initializes once and shuts down gracefully", async () => {
    const [first, second] = await Promise.all([
      manager.get(project),
      manager.get(project),
    ]);
    expect(first).toBe(second);
    expect(mocks.spawn).toHaveBeenCalledOnce();
    expect(mocks.spawn.mock.calls[0][1]).toEqual([
      "-m",
      "wintestkit",
      "--log-level",
      "INFO",
      "serve",
      "--stdio",
    ]);
    const child = mocks.spawn.mock.results[0].value as Child;
    expect(child.requests[0].method).toBe("initialize");
    expect(manager.state(project)).toBe("ready");
    await manager.shutdown();
    expect(child.requests[1].method).toBe("shutdown");
    expect(child.kill).toHaveBeenCalledOnce();
  });
  it("never executes code in an untrusted workspace", async () => {
    mocks.trusted = false;
    await expect(manager.get(project)).rejects.toThrow("Trust the workspace");
    expect(mocks.interpreter).not.toHaveBeenCalled();
    expect(mocks.spawn).not.toHaveBeenCalled();
  });
  it("ignores duplicate interpreter events while the initial server is starting", async () => {
    let resolveInterpreter: (value: string) => void = () => {};
    mocks.interpreter.mockImplementationOnce(
      () =>
        new Promise<string>((resolve) => {
          resolveInterpreter = resolve;
        }),
    );
    const starting = manager.get(project);
    const changed = manager.restartIfInterpreterChanged(project);
    resolveInterpreter("python.exe");
    const connection = await starting;
    await changed;
    expect(mocks.spawn).toHaveBeenCalledOnce();
    expect(
      (mocks.spawn.mock.results[0].value as Child).kill,
    ).not.toHaveBeenCalled();
    expect(await manager.get(project)).toBe(connection);
  });
  it("restarts the server when the interpreter actually changes", async () => {
    await manager.get(project);
    mocks.interpreter.mockResolvedValue("other-python.exe");
    await manager.restartIfInterpreterChanged(project);
    expect(mocks.spawn).toHaveBeenCalledTimes(2);
    expect(
      (mocks.spawn.mock.results[0].value as Child).kill,
    ).toHaveBeenCalledOnce();
    expect((await manager.get(project)).python).toBe("other-python.exe");
  });
  it("reports a missing package without spawning or showing its own message", async () => {
    mocks.installed.mockResolvedValue({ installed: false });
    await expect(manager.get(project)).rejects.toThrow("not installed");
    await expect(manager.get(project)).rejects.toThrow("not installed");
    expect(manager.state(project)).toBe("not-installed");
    expect(mocks.showInfo).not.toHaveBeenCalled();
    expect(mocks.spawn).not.toHaveBeenCalled();
  });
  it("backs off after crashes and requires restart after three", async () => {
    vi.useFakeTimers();
    await manager.get(project);
    for (let index = 0; index < 3; index++) {
      const child = mocks.spawn.mock.results[index].value as Child;
      child.emit("exit", 1);
      child.emit("close", 1);
      if (index < 2) await vi.advanceTimersByTimeAsync(1000 * 2 ** index);
    }
    await expect(manager.get(project)).rejects.toThrow("repeated crashes");
    expect(mocks.spawn).toHaveBeenCalledTimes(3);
    await manager.restart(project);
    expect(mocks.spawn).toHaveBeenCalledTimes(4);
  });
  it("does not retry rejected initialization or count it as a crash", async () => {
    vi.useFakeTimers();
    const error = {
      code: -32001,
      message: "tool.wintestkit.timeout: expected a number",
    };
    mocks.spawn.mockImplementation(() => new Child(error));
    await expect(manager.get(project)).rejects.toMatchObject(error);
    const child = mocks.spawn.mock.results[0].value as Child;
    expect(child.kill).toHaveBeenCalledOnce();
    expect(manager.state(project)).toBe("error");
    await vi.advanceTimersByTimeAsync(60000);
    for (let attempt = 0; attempt < 4; attempt++)
      await expect(manager.get(project)).rejects.toMatchObject(error);
    expect(mocks.spawn).toHaveBeenCalledOnce();
    expect(mocks.showError).not.toHaveBeenCalled();
    expect(log.error).toHaveBeenCalledWith(
      expect.stringContaining("Server initialization rejected"),
    );
    expect(log.error).not.toHaveBeenCalledWith(
      expect.stringContaining("stopped unexpectedly"),
    );
    mocks.spawn.mockImplementation(() => new Child());
    await manager.restart(project);
    expect(manager.state(project)).toBe("ready");
    expect(mocks.spawn).toHaveBeenCalledTimes(2);
  });
  it("logs the project and exit details for actual process crashes", async () => {
    vi.useFakeTimers();
    await manager.get(project);
    const child = mocks.spawn.mock.results[0].value as Child;
    child.emit("close", 17, null);
    expect(log.error).toHaveBeenCalledWith(
      expect.stringContaining(
        "[demo] Server stopped unexpectedly for " +
          project.root.fsPath +
          " (exit code 17, signal null)",
      ),
    );
    await vi.advanceTimersByTimeAsync(1000);
    expect(mocks.spawn).toHaveBeenCalledTimes(2);
  });
  it("still retries an unresponsive backend after initialization times out", async () => {
    vi.useFakeTimers();
    mocks.spawn.mockImplementationOnce(() => {
      const child = new Child();
      child.stdin.removeAllListeners("data");
      return child;
    });
    const starting = expect(manager.get(project)).rejects.toThrow(
      "request timed out: initialize",
    );
    await vi.advanceTimersByTimeAsync(30000);
    await starting;
    expect(mocks.spawn).toHaveBeenCalledOnce();
    await vi.advanceTimersByTimeAsync(1000);
    expect(mocks.spawn).toHaveBeenCalledTimes(2);
    expect(manager.state(project)).toBe("ready");
  });
});
