import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({ info: vi.fn(), warning: vi.fn(), command: vi.fn(), fetch: vi.fn() }));
vi.mock("vscode", () => ({
  ProgressLocation: { Window: 10, Notification: 15 },
  window: {
    showInformationMessage: mocks.info,
    showWarningMessage: mocks.warning,
    withProgress: (_options: unknown, task: () => Promise<unknown>) => task(),
  },
  commands: { executeCommand: mocks.command },
}));

import { checkForUpdates, newerVersion } from "../../src/updates";

const log = { warn: vi.fn() } as never;
const other = process.arch === "arm64" ? "win32-x64" : "win32-arm64";
const version = (name: string, preRelease = true, targetPlatform = `win32-${process.arch}`) => ({
  version: name,
  targetPlatform,
  properties: preRelease ? [{ key: "Microsoft.VisualStudio.Code.PreRelease", value: "true" }] : [],
});
const marketplace = (...versions: ReturnType<typeof version>[]) =>
  mocks.fetch.mockResolvedValue({ ok: true, json: async () => ({ results: [{ extensions: [{ versions }] }] }) });

describe("looking for a newer version of the extension", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.stubGlobal("fetch", mocks.fetch);
    mocks.info.mockResolvedValue(undefined);
    mocks.warning.mockResolvedValue(undefined);
    mocks.command.mockResolvedValue(undefined);
  });
  afterEach(() => vi.unstubAllGlobals());

  it("compares version numbers, and keeps someone on a stable version there while a newer one exists", () => {
    const published = [{ version: "0.10.0", preRelease: true }, { version: "0.9.0", preRelease: false }, { version: "0.4.6", preRelease: true }, { version: "0.4.0", preRelease: false }];
    expect(newerVersion("0.10.0", published)).toBeUndefined();
    expect(newerVersion("0.11.0", published)).toBeUndefined();
    expect(newerVersion("0.4.6", published)?.version).toBe("0.10.0");
    expect(newerVersion("0.4.0", published)?.version).toBe("0.9.0");
    expect(newerVersion("0.9.0", published)).toEqual({ version: "0.10.0", preRelease: true });
  });

  it("says that the installed version is the newest", async () => {
    marketplace(version("0.4.7", true, other), version("0.4.6"), version("0.4.5"));
    await checkForUpdates("0.4.6", log);
    expect(mocks.info.mock.calls).toEqual([["WinTestKit 0.4.6 is the newest version."]]);
    expect(mocks.command).not.toHaveBeenCalled();
    // The question names the extension and nothing about the user.
    expect(JSON.parse(mocks.fetch.mock.calls[0][1].body).filters[0].criteria).toEqual([{ filterType: 7, value: "wintestkit.wintestkit" }]);
  });

  it("offers a newer version, installs it on Update and offers the restart it needs", async () => {
    marketplace(version("0.4.7"), version("0.4.6"));
    await checkForUpdates("0.4.6", log);
    expect(mocks.info).toHaveBeenCalledWith("WinTestKit 0.4.7 is available (pre-release). You have 0.4.6.", "Update");
    expect(mocks.command).not.toHaveBeenCalled();
    mocks.info.mockResolvedValueOnce("Update").mockResolvedValueOnce("Restart Extensions");
    await checkForUpdates("0.4.6", log);
    expect(mocks.command.mock.calls).toEqual([
      ["workbench.extensions.installExtension", "wintestkit.wintestkit", { installPreReleaseVersion: true }],
      ["workbench.action.restartExtensionHost"],
    ]);
  });

  it("opens the Extensions view when it can't look or can't install", async () => {
    mocks.fetch.mockRejectedValueOnce(new Error("offline"));
    mocks.warning.mockResolvedValueOnce("Open Extensions");
    await checkForUpdates("0.4.6", log);
    expect(mocks.warning.mock.calls[0][0]).toContain("Couldn't look for a newer version. You have WinTestKit 0.4.6.");
    expect(mocks.command.mock.calls).toEqual([["workbench.extensions.action.showExtensionsWithIds", ["wintestkit.wintestkit"]]]);
    marketplace(version("0.5.0", false));
    mocks.info.mockResolvedValueOnce("Update");
    mocks.command.mockClear();
    mocks.command.mockRejectedValueOnce(new Error("locked"));
    await checkForUpdates("0.4.6", log);
    expect(mocks.command).toHaveBeenLastCalledWith("workbench.extensions.action.showExtensionsWithIds", ["wintestkit.wintestkit"]);
  });
});
