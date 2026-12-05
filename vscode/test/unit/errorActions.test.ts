import { beforeEach, describe, expect, it, vi } from "vitest";
const mocks = vi.hoisted(() => ({ command: vi.fn(), warning: vi.fn(), info: vi.fn(), error: vi.fn() }));
vi.mock("vscode", () => ({ commands: { executeCommand: mocks.command }, window: { showWarningMessage: mocks.warning, showInformationMessage: mocks.info, showErrorMessage: mocks.error } }));
import { ACTIONS, availableActions, isoToFiletime, labelFor, runAction, showFailure, type ActionContext } from "../../src/errorActions";
import { managedFailure } from "../../src/spy/managedSession";
import { parseSpyRequest } from "../../src/spy/messages";

const failure = () => managedFailure({ message: "Technical", data: { code: "busy", hint: "Wait", title: "Stopped", nextStep: "Try again", actions: [...ACTIONS], app: "Example", pid: 123, creationTimeUtc: "2024-01-01T00:00:00.1234567Z", details: { reason: "busy", technical: "Technical detail" } } });
const context = (): ActionContext => ({ failure: failure(), appUnderTest: false, python: "python", output: { appendLine: vi.fn() }, local: vi.fn(), helper: vi.fn().mockResolvedValue([]) });
beforeEach(() => { vi.clearAllMocks(); });
describe("inspector error actions", () => {
  it("preserves fields and supplies old-server fallbacks", () => {
    expect(failure()).toMatchObject({ title: "Stopped", nextStep: "Try again", app: "Example", pid: 123, details: { reason: "busy", technical: "Technical detail" } });
    expect(managedFailure({ message: "Oops", data: { hint: "Again" } })).toMatchObject({ title: "Oops", nextStep: "Again", actions: ["retry", "details"] });
  });
  it("labels every action", () => {
    expect(ACTIONS.map(a => labelFor(a, "Example"))).toEqual(["Try again", "Close Example", "Restart Example", "Start Example", "Refresh", "Pick again", "Read again", "Install inspector", "Reinstall inspector", "Choose Python interpreter", "Check setup", "Open settings", "Save diagnostics", "Details", "Load more", "Attach"]);
    expect(labelFor("closeApp")).toBe("Close the app");
  });
  it("filters unavailable and unknown actions", () => {
    const f = failure(); f.pid = undefined; f.actions.push("unknown");
    expect(availableActions(f, { appUnderTest: false })).not.toContain("startApp");
    expect(availableActions(f, { appUnderTest: false })).not.toContain("closeApp");
    expect(availableActions(f, { appUnderTest: false })).not.toContain("unknown");
  });
  it("converts exact fractional FILETIME ticks", () => {
    expect(isoToFiletime("1601-01-01T00:00:00Z")).toBe("0");
    expect(isoToFiletime("1970-01-01T00:00:00.1234567Z")).toBe("116444736001234567");
    expect(isoToFiletime("1970-01-01T01:00:00.1234567+01:00")).toBe("116444736001234567");
    expect(() => isoToFiletime("bad")).toThrow();
  });
  it("dispatches commands and all local actions", async () => {
    const c = context(); c.appUnderTest = true;
    for (const action of ["retry", "refresh", "pickAgain", "readAgain", "loadMore", "attach"] as const) { await runAction(action, c); expect(c.local).toHaveBeenCalledWith(action); }
    for (const [action, command] of [["startApp", "wintestkit.launchApp"], ["installInspector", "wintestkit.installCompatiblePackage"], ["reinstallInspector", "wintestkit.installCompatiblePackage"], ["chooseInterpreter", "wintestkit.selectInterpreter"], ["checkSetup", "wintestkit.runDoctor"], ["openSettings", "wintestkit.openSettings"], ["saveDiagnostics", "wintestkit.saveDiagnostics"], ["restartApp", "wintestkit.restartApp"]] as const) { await runAction(action, c); expect(mocks.command).toHaveBeenCalledWith(command); }
    await runAction("details", c); expect(c.output.appendLine).toHaveBeenCalledWith(expect.stringContaining("Technical text: Technical detail")); expect(mocks.command).toHaveBeenCalledWith("wintestkit.showOutput");
  });
  it("closes the identified process gracefully and asks before force", async () => {
    const c = context(); const holder = { pid: 123, name: "Example", started: isoToFiletime(c.failure.creationTimeUtc!) };
    vi.mocked(c.helper!).mockResolvedValueOnce([holder]).mockResolvedValueOnce([]); mocks.warning.mockResolvedValueOnce("Force close");
    await runAction("closeApp", c);
    expect(c.helper).toHaveBeenNthCalledWith(1, "python", "close", [holder]); expect(c.helper).toHaveBeenNthCalledWith(2, "python", "force", [holder]);
  });
  it("uses the test app commands and tells users to restart other apps", async () => {
    const c = context(); await runAction("restartApp", c); expect(mocks.info).toHaveBeenCalledWith("Example is closed. Start it again to continue.");
    c.appUnderTest = true; c.isAppRunning = async () => false; mocks.info.mockResolvedValueOnce("Start Example"); await runAction("closeApp", c);
    expect(mocks.command).toHaveBeenCalledWith("wintestkit.closeApp"); expect(mocks.command).toHaveBeenCalledWith("wintestkit.launchApp");
  });
  it("validates error action messages", () => {
    expect(parseSpyRequest({ type: "errorAction", action: "retry", failureId: "1" })).toEqual({ type: "errorAction", action: "retry", failureId: "1" });
    expect(parseSpyRequest({ type: "errorAction", action: "bad", failureId: "1" })).toBeUndefined();
    expect(parseSpyRequest({ type: "errorAction", action: "retry", failureId: "1", pid: 3 })).toBeUndefined();
  });
  it("shows at most three actions and Details and dispatches the choice", async () => {
    const c = context(); mocks.error.mockResolvedValueOnce("Details"); await showFailure(c.failure, c);
    expect(mocks.error).toHaveBeenCalledWith("Stopped Try again", "Try again", "Close Example", "Restart Example", "Details");
    expect(mocks.command).toHaveBeenCalledWith("wintestkit.showOutput");
  });
});
