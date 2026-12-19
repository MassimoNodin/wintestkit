import { beforeEach, describe, expect, it, vi } from "vitest";
const files = vi.hoisted(() => new Map<string, string>());
vi.mock("vscode", () => {
  class FileSystemError extends Error {
    code = "FileNotFound";
  }
  return {
    FileSystemError,
    Uri: {
      joinPath: (root: { fsPath: string }, name: string) => ({
        fsPath: root.fsPath + "/" + name,
      }),
    },
    workspace: {
      fs: {
        readFile: async (uri: { fsPath: string }) => {
          if (!files.has(uri.fsPath)) throw new FileSystemError();
          return Buffer.from(files.get(uri.fsPath)!);
        },
        writeFile: async (uri: { fsPath: string }, data: Uint8Array) => {
          files.set(uri.fsPath, Buffer.from(data).toString("utf8"));
        },
      },
    },
  };
});
import * as vscode from "vscode";
import { updateSetting } from "../../src/settings/model";
import {
  readConfiguration,
  readConfigurationState,
  configurationProblemMessage,
  writeLocalSettings,
} from "../../src/settings/files";
const root = { fsPath: "/project" } as vscode.Uri;
describe("configuration file resolution", () => {
  beforeEach(() => files.clear());
  it("merges defaults, legacy TOML, shared YAML and local TOML/YAML in order", async () => {
    files.set(
      "/project/pyproject.toml",
      '[tool.wintestkit]\ntimeout = 11\n[tool.wintestkit.app]\nprocess = "Legacy.exe"',
    );
    files.set(
      "/project/wintestkit.yaml",
      "timeout: 12\napp:\n  process: Shared.exe\n",
    );
    files.set(
      "/project/wintestkit.local.toml",
      "[tool.wintestkit]\ntimeout = 13\n",
    );
    files.set(
      "/project/wintestkit.local.yaml",
      "timeout: 14\napp:\n  path: C:/Apps/Local.exe\n",
    );
    const config = await readConfiguration(root);
    expect(config.timeout).toBe(14);
    expect(config["app.process"]).toBe("Shared.exe");
    expect(config["app.path"]).toBe("C:/Apps/Local.exe");
    expect(config.launch).toBe("per-test");
  });
  it("resolves the current backend, input and inspector defaults and overrides", async () => {
    const defaults = { backend: "auto", input_mode: "mouse", "inspector.enabled": true, "inspector.attach": "on-launch" };
    expect(await readConfiguration(root)).toMatchObject(defaults);
    files.set("/project/wintestkit.yaml", "backend: uia\ninput_mode: pattern\ninspector:\n  enabled: false\n  attach: manual\n");
    expect(await readConfiguration(root)).toMatchObject({ backend: "uia", input_mode: "pattern", "inspector.enabled": false, "inspector.attach": "manual" });
    files.clear();
    expect(await readConfiguration(root)).toMatchObject(defaults);
  });
  it("previews an unsaved document without writing it", async () => {
    files.set("/project/wintestkit.yaml", "timeout: 10\n");
    const config = await readConfiguration(root, {
      "wintestkit.yaml": "timeout: 20\n",
    });
    expect(config.timeout).toBe(20);
    expect(files.get("/project/wintestkit.yaml")).toBe("timeout: 10\n");
  });
  it("reports invalid local configuration instead of ignoring it", async () => {
    files.set("/project/wintestkit.local.yaml", "timeout: nope\n");
    await expect(readConfiguration(root)).rejects.toThrow(/timeout/);
  });
});

describe("writing local settings", () => {
  beforeEach(() => {
    files.clear();
    // Every ignore pattern is already present, so the .gitignore is left alone.
    files.set(
      "/project/.gitignore",
      [
        "wintestkit.local.toml",
        "wintestkit.local.yaml",
        ".venv/",
        "__pycache__/",
        ".pytest_cache/",
        ".ruff_cache/",
        "wtk-report/",
        "wtk-results/",
      ].join("\n"),
    );
  });
  it("creates the local file and sets, replaces and removes settings", async () => {
    await writeLocalSettings(root, {
      "app.path": "C:/Apps/Demo.exe",
      launch: "attach",
    });
    let config = await readConfiguration(root);
    expect(config["app.path"]).toBe("C:/Apps/Demo.exe");
    expect(config.launch).toBe("attach");
    await writeLocalSettings(root, {
      "app.process": "Demo.exe",
      "app.path": undefined,
    });
    config = await readConfiguration(root);
    expect(config["app.process"]).toBe("Demo.exe");
    expect(config["app.path"]).toBeUndefined();
    expect(config.launch).toBe("attach");
    expect(files.get("/project/wintestkit.local.yaml")).toContain(
      "Local machine overrides",
    );
  });
  it("refuses a value that is not valid for the setting", async () => {
    await expect(
      writeLocalSettings(root, { launch: "sometimes" }),
    ).rejects.toThrow();
    expect(files.has("/project/wintestkit.local.yaml")).toBe(false);
  });
});

describe("configuration diagnosis", () => {
  beforeEach(() => files.clear());
  it("distinguishes missing, valid and invalid files and strips units from labels", async () => {
    expect(await readConfigurationState(root)).toEqual({ state: "missing" });
    files.set("/project/wintestkit.yaml", "replay_fps: 15\n");
    expect(await readConfigurationState(root)).toMatchObject({ state: "valid", config: { replay_fps: 15 } });
    files.set("/project/wintestkit.local.yaml", "replay_fps: fast\n");
    const result = await readConfigurationState(root);
    expect(result).toMatchObject({ state: "invalid", problem: { key: "replay_fps", label: "Replay capture rate", kind: "notANumber", file: "wintestkit.local.yaml", rule: { minimum: 0, maximum: 30, default: 15 } } });
    if (result.state === "invalid") expect(configurationProblemMessage(result.problem)).toBe("Replay capture rate in wintestkit.local.yaml isn't a number.");
  });
  it("repairs an invalid value while preserving the rest of the YAML", async () => {
    const source = "replay_fps: fast\ntimeout: 20\n";
    const repaired = updateSetting(source, "local", "replay_fps", 15, false);
    files.set("/project/wintestkit.local.yaml", repaired);
    expect(await readConfigurationState(root)).toMatchObject({ state: "valid", config: { replay_fps: 15, timeout: 20 } });
  });
  it("reports parse locations and the other message kinds", async () => {
    files.set("/project/wintestkit.local.yaml", "app: [\n");
    const result = await readConfigurationState(root);
    expect(result).toMatchObject({ state: "invalid", problem: { kind: "parseError", line: 2, column: 1 } });
    if (result.state !== "invalid") throw new Error("expected invalid");
    expect(configurationProblemMessage(result.problem)).toBe("wintestkit.local.yaml can't be read: line 2, column 1.");
    const problem = { ...result.problem, label: "Replay capture rate", rule: { minimum: 0, maximum: 30 } };
    expect(configurationProblemMessage({ ...problem, kind: "outOfRange" })).toBe("Replay capture rate in wintestkit.local.yaml is outside 0–30.");
    expect(configurationProblemMessage({ ...problem, kind: "notAllowed" })).toBe("Replay capture rate in wintestkit.local.yaml isn't one of the allowed values.");
    expect(configurationProblemMessage({ ...problem, kind: "wrongType" })).toContain("isn't valid");
  });
});
