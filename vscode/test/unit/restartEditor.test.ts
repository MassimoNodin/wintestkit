import { EventEmitter } from "node:events";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type * as vscode from "vscode";

const mocks = vi.hoisted(() => ({ spawn: vi.fn(), command: vi.fn(async () => undefined) }));
vi.mock("node:child_process", () => ({ spawn: mocks.spawn }));
vi.mock("vscode", () => ({ commands: { executeCommand: mocks.command } }));
import { cleanEnvironment, editorArguments, restartAsAdministrator } from "../../src/setup/restartEditor";

describe("opening the same VS Code again", () => {
  const env = { APPDATA: "C:\\Users\\me\\AppData\\Roaming" };
  const storage = (data: string, profile = "") => `${data}\\User\\${profile}globalStorage\\wintestkit.wintestkit`;
  const installed = "C:\\Users\\me\\.vscode\\extensions\\wintestkit.wintestkit-1.0.0";
  const usual = env.APPDATA + "\\Code";
  it("needs no options where everything is in its usual place", () => {
    expect(editorArguments(storage(usual), installed, env, "C:\\Users\\me")).toEqual([]);
    expect(editorArguments(storage(usual, "profiles\\-1a2b\\"), installed, env, "c:\\users\\ME")).toEqual([]);
  });
  it("names the folders of another place, but not for a portable VS Code", () => {
    const paths = [storage("D:\\my data"), "D:\\more\\extensions\\wintestkit.wintestkit-1.0.0"] as const;
    expect(editorArguments(...paths, env, "C:\\Users\\me")).toEqual(["--user-data-dir", "D:\\my data", "--extensions-dir", "D:\\more\\extensions"]);
    expect(editorArguments(...paths, { ...env, VSCODE_PORTABLE: "D:\\portable" }, "C:\\Users\\me")).toEqual([]);
  });
  it("leaves out the extensions folder of an extension that runs from its sources", () => {
    expect(editorArguments(storage(usual), "C:\\src\\vscode", env, "C:\\Users\\me")).toEqual([]);
  });
  it("keeps VS Code's own variables from the new one", () => {
    expect(cleanEnvironment({ PATH: "x", VSCODE_PID: "1", ELECTRON_RUN_AS_NODE: "1", MY_VSCODE_THING: "2" })).toEqual({ PATH: "x", MY_VSCODE_THING: "2" });
  });
});

describe("the restart", () => {
  const context = { globalStorageUri: { fsPath: "C:\\data\\User\\globalStorage\\w.w" }, extensionPath: "C:\\src\\vscode" } as vscode.ExtensionContext;
  const helper = () => Object.assign(new EventEmitter(), { stdout: new EventEmitter(), stderr: new EventEmitter(), kill: vi.fn(), unref: vi.fn() });
  let child: ReturnType<typeof helper>;
  beforeEach(() => {
    vi.useFakeTimers();
    vi.clearAllMocks();
    vi.stubEnv("VSCODE_PID", "4242");
    vi.stubEnv("VSCODE_PORTABLE", "C:\\portable");
    child = helper();
    mocks.spawn.mockReturnValue(child);
  });
  afterEach(() => { vi.useRealTimers(); vi.unstubAllEnvs(); });

  it("closes VS Code only once the process that opens it again is waiting", async () => {
    const restart = restartAsAdministrator("python.exe", context);
    const [program, args, options] = mocks.spawn.mock.calls[0];
    expect([program, args]).toEqual(["python.exe", ["-m", "wintestkit.restart_editor", "4242", process.execPath]]);
    expect(options).toMatchObject({ detached: true, windowsHide: true });
    expect(options.env).not.toHaveProperty("VSCODE_PID");
    await vi.advanceTimersByTimeAsync(5000);
    expect(mocks.command).not.toHaveBeenCalled();
    // Another press meanwhile doesn't start a second one.
    await restartAsAdministrator("python.exe", context);
    expect(mocks.spawn).toHaveBeenCalledOnce();
    child.stdout.emit("data", Buffer.from("ready\r\n"));
    await vi.advanceTimersByTimeAsync(0);
    expect(mocks.command).toHaveBeenCalledExactlyOnceWith("workbench.action.quit");
    expect([child.unref.mock.calls.length, child.kill.mock.calls.length]).toEqual([1, 0]);
    // VS Code stayed open, such as to save a file: nothing may start it again later.
    await vi.advanceTimersByTimeAsync(15_000);
    await restart;
    expect(child.kill).toHaveBeenCalledOnce();
  });
  it.each([
    ["ends", () => { child.stderr.emit("data", Buffer.from("No module named wintestkit.restart_editor\n")); child.emit("close", 1); }, "No module named wintestkit.restart_editor"],
    ["ends without a word", () => child.emit("close", 3), "The restart ended with code 3."],
    ["can't start", () => child.emit("error", new Error("ENOENT")), "ENOENT"],
    ["never gets ready", () => vi.advanceTimersByTime(20_000), "The restart didn't get ready in time."],
  ])("leaves VS Code open when that process %s", async (_name, fail, message) => {
    const restart = restartAsAdministrator("python.exe", context);
    fail();
    await expect(restart).rejects.toThrow(message);
    expect(mocks.command).not.toHaveBeenCalled();
    expect(child.kill).toHaveBeenCalled();
  });
  it("doesn't try when it can't tell which VS Code to wait for", async () => {
    vi.stubEnv("VSCODE_PID", "");
    await expect(restartAsAdministrator("python.exe", context)).rejects.toThrow("process id is not known");
    expect(mocks.spawn).not.toHaveBeenCalled();
  });
});
