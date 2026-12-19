import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  error: vi.fn(async (...args: unknown[]): Promise<string | undefined> => void args),
  warning: vi.fn(async (...args: unknown[]): Promise<string | undefined> => void args),
}));
vi.mock("vscode", () => ({
  window: { showErrorMessage: mocks.error, showWarningMessage: mocks.warning },
  commands: { executeCommand: vi.fn(async () => undefined) },
}));
import * as vscode from "vscode";
import { compatibilityProblem, notInstalledProblem } from "../../src/setup/problem";
import { ProblemNotices } from "../../src/setup/problemNotice";
import { packageCompatibility } from "../../src/compatibility";

const root = (name: string) => ({ toString: () => `file:///${name}` }) as never;
const logMock = { info: vi.fn(), show: vi.fn(), error: vi.fn() };
const log = logMock as never;
const old = (path = "C:/a/python.exe") => compatibilityProblem(packageCompatibility("0.1.1rc1")!, { python: "venv", path });
const settle = () => new Promise((resolve) => setTimeout(resolve, 0));

describe("setup problem pop-ups", () => {
  let notices: ProblemNotices;
  beforeEach(() => {
    vi.clearAllMocks();
    notices = new ProblemNotices();
  });

  it("shows the problem's message and buttons, and no path or version range", () => {
    expect(notices.show(root("one"), old(), "setup", log)).toBe(true);
    const [message, ...buttons] = mocks.error.mock.calls[0] as string[];
    expect(message).toBe("WinTestKit 0.1.1rc1 in venv is too old for this extension. Upgrade it, or choose another Python.");
    expect(buttons).toEqual(["Upgrade WinTestKit", "Choose Python", "Details"]);
    expect(message).not.toMatch(/python\.exe|>=/);
  });
  it("words every other problem with its message", () => {
    const missing = notInstalledProblem({ python: "venv", path: "C:/a/python.exe" });
    expect(missing.notice).toBeUndefined();
    notices.show(root("one"), missing, "setup", log);
    expect(mocks.warning.mock.calls[0][0]).toBe(missing.message);
  });
  it("uses a warning for a problem that only needs an install", () => {
    notices.show(root("one"), notInstalledProblem({ python: "venv", path: "C:/a/python.exe" }), "setup", log);
    expect(mocks.warning).toHaveBeenCalledOnce();
    expect(mocks.error).not.toHaveBeenCalled();
  });
  it("shows a problem once per project and interpreter until it is solved", () => {
    expect(notices.show(root("one"), old(), "setup", log)).toBe(true);
    expect(notices.show(root("one"), old(), "setup", log)).toBe(false);
    expect(notices.show(root("two"), old(), "setup", log)).toBe(true);
    expect(notices.show(root("one"), old("C:/b/python.exe"), "setup", log)).toBe(true);
    notices.clear(root("two"), "setup");
    expect(notices.show(root("two"), old(), "setup", log)).toBe(true);
    expect(mocks.error).toHaveBeenCalledTimes(4);
  });
  it("shows a different problem for the same interpreter", () => {
    notices.show(root("one"), old(), "setup", log);
    expect(notices.show(root("one"), notInstalledProblem({ python: "venv", path: "C:/a/python.exe" }), "setup", log)).toBe(true);
  });
  it("shows what the setup checks and the server both found only once", () => {
    expect(notices.show(root("one"), old(), "setup", log)).toBe(true);
    expect(notices.show(root("one"), old(), "server", log)).toBe(false);
    expect(mocks.error).toHaveBeenCalledOnce();
  });
  it("writes the details to the log and opens it on Details", async () => {
    mocks.error.mockResolvedValueOnce("Details");
    notices.show(root("one"), old(), "setup", log);
    await settle();
    expect(logMock.show).toHaveBeenCalledOnce();
    const lines = logMock.info.mock.calls.map((call: unknown[]) => String(call[0])).join("\n");
    expect(lines).toContain("Installed: wintestkit 0.1.1rc1");
    expect(lines).toContain("Interpreter: C:/a/python.exe");
  });
  it("runs the button that was chosen", async () => {
    mocks.error.mockResolvedValueOnce("Choose Python");
    notices.show(root("one"), old(), "setup", log);
    await settle();
    expect(vscode.commands.executeCommand).toHaveBeenCalledWith("wintestkit.selectInterpreter", expect.anything());
  });
});
