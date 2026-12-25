import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  execute: vi.fn(async () => undefined),
  register: vi.fn(),
  info: vi.fn(async (): Promise<string | undefined> => undefined),
}));
vi.mock("vscode", () => {
  class EventEmitter {
    private listeners = new Set<(value: unknown) => void>();
    event = (listener: (value: unknown) => void) => {
      this.listeners.add(listener);
      return { dispose: () => this.listeners.delete(listener) };
    };
    fire(value: unknown) {
      this.listeners.forEach((listener) => listener(value));
    }
    dispose() {}
  }
  return { EventEmitter, commands: { executeCommand: mocks.execute, registerCommand: mocks.register }, window: { showInformationMessage: mocks.info } };
});
import { readFileSync } from "node:fs";
import { Enablement, offerEnable, registerWhenOn, WORKS_WHILE_OFF } from "../../src/enablement";

const memento = (initial?: boolean) => {
  const values = new Map<string, unknown>(initial === undefined ? [] : [["wintestkit.enabled", initial]]);
  return {
    get: <T>(key: string, fallback?: T) => (values.has(key) ? (values.get(key) as T) : fallback),
    update: async (key: string, value: unknown) => void values.set(key, value),
  };
};

describe("enabling WinTestKit for a workspace", () => {
  beforeEach(() => vi.clearAllMocks());
  it("is off until the user turns it on, and publishes that as a context key", async () => {
    const enablement = new Enablement(memento() as never);
    expect(enablement.enabled).toBe(false);
    expect(mocks.execute).toHaveBeenCalledWith("setContext", "wintestkit.enabled", false);
    const changed = vi.fn();
    enablement.onDidChange(changed);
    await enablement.set(true);
    expect(enablement.enabled).toBe(true);
    expect(mocks.execute).toHaveBeenLastCalledWith("setContext", "wintestkit.enabled", true);
    expect(changed).toHaveBeenCalledWith(true);
    await enablement.set(true);
    expect(changed).toHaveBeenCalledOnce();
    await enablement.set(false);
    expect(changed).toHaveBeenLastCalledWith(false);
  });
  it("answers a command of a view with the way to turn WinTestKit on", async () => {
    const run = vi.fn();
    const projects = { off: true };
    registerWhenOn(projects, "wintestkit.spy.startPick", run);
    const command = (mocks.register.mock.calls[0] as unknown as [string, (value: number) => unknown])[1];
    await command(1);
    expect(run).not.toHaveBeenCalled();
    expect(mocks.info).toHaveBeenCalledWith("WinTestKit is off in this workspace.", "Enable");
    projects.off = false;
    await command(2);
    expect(run).toHaveBeenCalledWith(2);
  });
  it("remembers the choice for the workspace", () => {
    expect(new Enablement(memento(true) as never).enabled).toBe(true);
  });
});

describe("commands while WinTestKit is off", () => {
  beforeEach(() => vi.clearAllMocks());
  const manifest = JSON.parse(readFileSync("package.json", "utf8"));
  it("lists only Enable and what works without a project in the palette", () => {
    const palette = new Map<string, string>(manifest.contributes.menus.commandPalette.map((entry: { command: string; when: string }) => [entry.command, entry.when]));
    for (const { command } of manifest.contributes.commands as { command: string }[]) {
      if (command === "wintestkit.enable") expect(palette.get(command)).toBe("!wintestkit.enabled");
      else if (WORKS_WHILE_OFF.has(command) && command !== "wintestkit.disable") expect(palette.has(command), command).toBe(false);
      else expect(palette.get(command), command).toMatch(/^(false|wintestkit\.enabled( && .+)?)$/);
    }
  });
  it("answers any other command with an Enable button", async () => {
    mocks.info.mockResolvedValueOnce("Enable");
    await offerEnable();
    expect(mocks.info).toHaveBeenCalledWith("WinTestKit is off in this workspace.", "Enable");
    expect(mocks.execute).toHaveBeenCalledWith("wintestkit.enable");
    mocks.execute.mockClear();
    await offerEnable();
    expect(mocks.execute).not.toHaveBeenCalled();
  });
  it("starts for a project that has either configuration file", () => {
    expect(manifest.activationEvents).toEqual(["workspaceContains:**/pyproject.toml", "workspaceContains:**/wintestkit.yaml"]);
  });
});
