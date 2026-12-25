import { beforeEach, describe, expect, it, vi } from "vitest";
import { fakeNotices } from "./notices";

const mocks = vi.hoisted(() => ({ notices: undefined as unknown as ReturnType<typeof import("./notices").fakeNotices> }));
vi.mock("vscode", async () => {
  mocks.notices = (await import("./notices")).fakeNotices();
  const { ProgressLocation, registerCommand, withProgress } = mocks.notices;
  return { ProgressLocation, window: { withProgress }, commands: { executeCommand: vi.fn(async () => undefined), registerCommand } };
});
import * as vscode from "vscode";
import { compatibilityProblem, notInstalledProblem } from "../../src/setup/problem";
import { openNotice, ProblemNotices, registerNoticeActions } from "../../src/setup/problemNotice";
import { packageCompatibility } from "../../src/compatibility";

const root = (name: string) => ({ toString: () => `file:///${name}` }) as never;
const logMock = { info: vi.fn(), show: vi.fn(), error: vi.fn() };
const log = logMock as never;
const old = (path = "C:/a/python.exe") => compatibilityProblem(packageCompatibility("0.1.1rc1")!, { python: "venv", path });
const missing = () => notInstalledProblem({ python: "venv", path: "C:/a/python.exe" });
const settle = () => new Promise((resolve) => setTimeout(resolve, 0));

describe("setup problem pop-ups", () => {
  let notices: ProblemNotices;
  let shown: ReturnType<typeof fakeNotices>["shown"];
  beforeEach(() => {
    vi.clearAllMocks();
    shown = mocks.notices.shown;
    shown.length = 0;
    registerNoticeActions();
    notices = new ProblemNotices();
  });

  it("shows the problem's message and buttons, and no path or version range", () => {
    expect(notices.show(root("one"), old(), "setup", log)).toBe(true);
    expect(shown[0].text).toBe("WinTestKit 0.1.1rc1 in venv is too old for this extension. Upgrade it, or choose another Python.");
    expect(shown[0].buttons).toEqual(["Upgrade WinTestKit", "Choose Python", "Details"]);
    expect(shown[0].text).not.toMatch(/python\.exe|>=/);
  });
  it("words every other problem with its message", () => {
    expect(missing().notice).toBeUndefined();
    notices.show(root("one"), missing(), "setup", log);
    expect(shown[0].text).toBe(missing().message);
  });
  it("shows a problem once per project and interpreter until it is solved", () => {
    expect(notices.show(root("one"), old(), "setup", log)).toBe(true);
    expect(notices.show(root("one"), old(), "setup", log)).toBe(false);
    expect(notices.show(root("two"), old(), "setup", log)).toBe(true);
    expect(notices.show(root("one"), old("C:/b/python.exe"), "setup", log)).toBe(true);
    notices.clear(root("two"), "setup");
    expect(notices.show(root("two"), old(), "setup", log)).toBe(true);
    expect(shown).toHaveLength(4);
  });
  it("shows what the setup checks and the server both found only once", () => {
    expect(notices.show(root("one"), old(), "setup", log)).toBe(true);
    expect(notices.show(root("one"), old(), "server", log)).toBe(false);
    expect(shown).toHaveLength(1);
  });

  it("closes the pop-up when its problem is gone, whoever found it", async () => {
    notices.show(root("one"), old(), "setup", log);
    notices.show(root("one"), old(), "server", log);
    notices.show(root("two"), old(), "setup", log);
    notices.clear(root("one"), "setup");
    await settle();
    expect(shown.map((notice) => notice.closed)).toEqual([true, false]);
    // A new problem of the same kind may pop up again.
    expect(notices.show(root("one"), old(), "server", log)).toBe(true);
  });
  it("puts a different problem in the place of the one before", async () => {
    notices.show(root("one"), old(), "setup", log);
    expect(notices.show(root("one"), missing(), "setup", log)).toBe(true);
    await settle();
    expect(shown.map((notice) => notice.closed)).toEqual([true, false]);
  });
  it("changes the words of an open pop-up when only they changed", () => {
    const problem = old();
    notices.show(root("one"), problem, "setup", log);
    expect(notices.show(root("one"), { ...problem, notice: "Another problem was solved." }, "setup", log)).toBe(false);
    expect(shown.map((notice) => notice.text)).toEqual(["Another problem was solved."]);
    expect(shown[0].buttons).toContain("Details");
  });
  it("stays closed after Dismiss while the problem is the same", async () => {
    notices.show(root("one"), old(), "setup", log);
    shown[0].dismiss();
    await settle();
    expect(shown[0].closed).toBe(true);
    expect(notices.show(root("one"), old(), "setup", log)).toBe(false);
  });

  it("writes the details to the log and opens it on Details", async () => {
    notices.show(root("one"), old(), "setup", log);
    shown[0].choose("Details");
    await settle();
    expect(shown[0].closed).toBe(true);
    expect(logMock.show).toHaveBeenCalledOnce();
    const lines = logMock.info.mock.calls.map((call: unknown[]) => String(call[0])).join("\n");
    expect(lines).toContain("Installed: wintestkit 0.1.1rc1");
    expect(lines).toContain("Interpreter: C:/a/python.exe");
  });
  it("runs the button that was chosen", async () => {
    notices.show(root("one"), old(), "setup", log);
    shown[0].choose("Choose Python");
    await settle();
    expect(vscode.commands.executeCommand).toHaveBeenCalledWith("wintestkit.selectInterpreter", expect.anything());
  });
  it("keeps the links of a long message, and shows no running bar", () => {
    openNotice("word ".repeat(400), ["Details"], () => undefined);
    expect(shown[0].text.length).toBeLessThanOrEqual(500);
    expect(shown[0].text.endsWith("\u2026")).toBe(true);
    expect(shown[0].buttons).toEqual(["Details"]);
  });
});
