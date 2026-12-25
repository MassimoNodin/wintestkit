import { describe, expect, it, vi } from "vitest";
import { runStatusMenu, statusMenuActions, statusMenuApp } from "../../src/statusMenu";

describe("WinTestKit status menu", () => {
  it("shows state-appropriate lifecycle actions and test entry points", () => {
    const stopped = statusMenuActions(false);
    const running = statusMenuActions(true);
    expect(stopped.map((item) => item.label)).toContain("Launch App");
    expect(stopped.map((item) => item.label)).not.toContain("Close App");
    expect(running.map((item) => item.label)).toContain("Close App");
    expect(running.map((item) => item.label)).toContain("Restart App");
    for (const actions of [stopped, running]) {
      expect(actions.map((item) => item.command)).toContain("testing.runAll");
      expect(actions.map((item) => item.command)).toContain("wintestkit.openTesting");
    }
  });
  describe("names the app like the sidebar does", () => {
    const calc = { name: "calc", attach: true, launchable: true, companions: false };
    const labels = (running: boolean, app: Parameters<typeof statusMenuActions>[1]) => statusMenuActions(running, app).map((item) => item.label).slice(0, 5);
    it("offers the same app actions as the app tile's menu while tests use the running app", () => {
      expect(labels(true, calc)).toEqual(["Refresh", "Close calc\u2026", "Restart calc\u2026", "Restart calc as administrator\u2026", "Choose another app"]);
      expect(statusMenuActions(true, calc).slice(0, 5).map((item) => item.command)).toEqual([
        "wintestkit.refreshApp", "wintestkit.closeApp", "wintestkit.restartApp", "wintestkit.launchAppAsAdministrator", "wintestkit.chooseApp",
      ]);
      expect(labels(true, { ...calc, launchable: false })).toEqual(["Refresh", "Close calc\u2026", "Choose another app", "Run all tests", "Open Testing view"]);
      expect(statusMenuActions(true, { ...calc, companions: true })[5].label).toBe("Companion processes");
      expect(statusMenuActions(true, { ...calc, companions: true })[5].command).toBe("wintestkit.chooseCompanions");
    });
    it("offers Refresh and Start when the app is not running", () => {
      expect(labels(false, calc)).toEqual(["Refresh", "Start calc", "Start calc as administrator\u2026", "Choose another app", "Run all tests"]);
    });
    it("leaves out what Windows blocks, and the administrator start when every start is one", () => {
      const names = (state: Parameters<typeof statusMenuActions>[2]) => statusMenuActions(true, calc, state).map((item) => item.label).slice(0, 3);
      expect(names({ blocked: true })).toEqual(["Refresh", "Choose another app", "Run all tests"]);
      expect(names({ elevated: true })).toEqual(["Refresh", "Close calc\u2026", "Restart calc\u2026"]);
    });
    it("keeps Launch, Restart and Close when each test gets a fresh copy, with the app's name", () => {
      const fresh = { ...calc, attach: false };
      expect(labels(false, fresh)[0]).toBe("Launch calc");
      expect(labels(true, fresh).slice(0, 2)).toEqual(["Restart calc", "Close calc"]);
    });
    it("reads the app from the settings: process name first, never a window title", () => {
      expect(statusMenuApp({ "app.process": "calc.exe", launch: "attach" })).toEqual({ name: "calc", attach: true, launchable: false, companions: false });
      expect(statusMenuApp({ "app.path": "C:/Apps/Demo.exe", "app.companions": ["Helper.exe"] })).toEqual({ name: "Demo", attach: false, launchable: true, companions: true });
      expect(statusMenuApp({})).toBeUndefined();
    });
  });
  it("does not execute a command when the user dismisses the quick pick", async () => {
    const execute = vi.fn(async () => undefined);
    await runStatusMenu(statusMenuActions(false), async () => undefined, execute);
    expect(execute).not.toHaveBeenCalled();
  });
  it("executes the selected command", async () => {
    const execute = vi.fn(async () => undefined);
    await runStatusMenu(statusMenuActions(false), async (actions) => actions[1], execute);
    expect(execute).toHaveBeenCalledWith("testing.runAll");
  });
});
