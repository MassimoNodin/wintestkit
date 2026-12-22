import { beforeEach, describe, expect, it, vi } from "vitest";
import { recoverStoppedApp } from "../../src/editor/appRecovery";
import { readConfiguration } from "../../src/settings/files";
import { initializeRunMode, setRunMode } from "../../src/testing/runMode";
import type { Project, ServerManager } from "../../src/server/serverManager";

const mocks = vi.hoisted(() => ({
  info: vi.fn(),
  execute: vi.fn(),
  request: vi.fn(),
}));
vi.mock("vscode", () => ({
  window: { showInformationMessage: mocks.info },
  commands: { executeCommand: mocks.execute },
}));
vi.mock("../../src/settings/files", () => ({
  readConfiguration: vi.fn(),
}));

const project = { root: { fsPath: "/project" }, name: "demo" } as Project;
const servers = {
  get: async () => ({ client: { request: mocks.request } }),
} as unknown as ServerManager;

beforeEach(() => {
  vi.clearAllMocks();
});

describe("stopped app recovery", () => {
  it("uses the picked Testing tab mode over the project setting", async () => {
    const values = new Map<string, unknown>();
    initializeRunMode({ get: (key: string) => values.get(key), update: async (key: string, value: unknown) => { values.set(key, value); } } as never);
    await setRunMode(project.root, "attach");
    vi.mocked(readConfiguration).mockResolvedValue({ launch: "per-test" });
    mocks.info.mockResolvedValue("Refresh");
    mocks.request.mockResolvedValue({ running: true });
    await expect(recoverStoppedApp(project, servers)).resolves.toBe(true);
    expect(mocks.execute).not.toHaveBeenCalled();
    expect(mocks.request).toHaveBeenCalledWith("app.status");
    initializeRunMode({ get: () => undefined, update: async () => {} } as never);
  });
  it("uses the staged launch command in Launch for tests mode", async () => {
    vi.mocked(readConfiguration).mockResolvedValue({ launch: "per-test" });
    mocks.info.mockResolvedValue("Start the application");
    await expect(recoverStoppedApp(project, servers)).resolves.toBe(true);
    expect(mocks.execute).toHaveBeenCalledWith("wintestkit.launchAppStrict", {
      resourceUri: project.root,
    });
    expect(mocks.request).not.toHaveBeenCalled();
  });

  it("only retries Attach mode after external start and a successful refresh", async () => {
    vi.mocked(readConfiguration).mockResolvedValue({
      launch: "attach",
      "app.process": "Demo.exe",
    });
    mocks.info.mockResolvedValue("Refresh");
    mocks.request.mockResolvedValue({ running: true });
    await expect(recoverStoppedApp(project, servers)).resolves.toBe(true);
    expect(mocks.info).toHaveBeenCalledWith(
      expect.stringContaining("Start it yourself"),
      "Refresh",
    );
    expect(mocks.request).toHaveBeenCalledWith("app.status");
    expect(mocks.execute).not.toHaveBeenCalled();
  });

  it("starts the app in Attach mode when its executable is known", async () => {
    vi.mocked(readConfiguration).mockResolvedValue({ launch: "attach", "app.path": "C:/Demo.exe" });
    mocks.info.mockImplementation(async (_text: string, start: string) => start);
    await expect(recoverStoppedApp(project, servers)).resolves.toBe(true);
    expect(mocks.info).toHaveBeenCalledWith("Demo isn't running.", "Start Demo", "Refresh");
    expect(mocks.execute).toHaveBeenCalledWith("wintestkit.launchAppStrict", { resourceUri: project.root });
  });

  it("does not retry Attach mode while the app remains stopped", async () => {
    vi.mocked(readConfiguration).mockResolvedValue({ launch: "attach" });
    mocks.info.mockResolvedValue("Refresh");
    mocks.request.mockResolvedValue({ running: false });
    await expect(recoverStoppedApp(project, servers)).resolves.toBe(false);
    expect(mocks.execute).not.toHaveBeenCalled();
    expect(mocks.request).toHaveBeenCalledWith("app.status");
  });

  it("stops waiting when cancelled, and a later click on Start still starts the app", async () => {
    vi.mocked(readConfiguration).mockResolvedValue({ launch: "per-test" });
    let click!: (choice: string | undefined) => void;
    mocks.info.mockReturnValue(new Promise((resolve) => (click = resolve)));
    let cancel!: () => void;
    let cancelled = false;
    const token = {
      get isCancellationRequested() {
        return cancelled;
      },
      onCancellationRequested: (listener: () => void) => {
        cancel = () => {
          cancelled = true;
          listener();
        };
        return { dispose() {} };
      },
    };
    const recovery = recoverStoppedApp(project, servers, token as never);
    await vi.waitFor(() => expect(mocks.info).toHaveBeenCalled());
    cancel();
    await expect(recovery).resolves.toBe(false);
    click("Start the application");
    await vi.waitFor(() =>
      expect(mocks.execute).toHaveBeenCalledWith("wintestkit.launchApp", { resourceUri: project.root }),
    );
    expect(mocks.execute).not.toHaveBeenCalledWith("wintestkit.launchAppStrict", expect.anything());
    mocks.info.mockClear();
    await expect(recoverStoppedApp(project, servers, token as never)).resolves.toBe(false);
    expect(mocks.info).not.toHaveBeenCalled();
  });

  it("does not report recovery after launch command rejects", async () => {
    vi.mocked(readConfiguration).mockResolvedValue({ launch: "per-test" });
    mocks.info.mockResolvedValue("Start the application");
    mocks.execute.mockRejectedValue(new Error("launch failed"));
    await expect(recoverStoppedApp(project, servers)).rejects.toThrow(
      "launch failed",
    );
  });
});
