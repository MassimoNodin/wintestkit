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
    Position: class { constructor(readonly line: number, readonly character: number) {} },
    Range: class { constructor(readonly start: unknown, readonly end: unknown) {} },
    commands: { executeCommand: vi.fn(async () => undefined) },
    window: { showTextDocument: vi.fn(async () => undefined) },
    workspace: {
      openTextDocument: async (uri: unknown) => ({ uri }),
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
  openConfigurationProblem,
  usableConfiguration,
  writeLocalSettings,
  settingLine,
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
  const invalid = async () => {
    const result = await readConfigurationState(root);
    if (result.state !== "invalid") throw new Error("expected invalid settings");
    return result.problem;
  };
  const messages = async () => {
    const problem = await invalid();
    return [problem, ...(problem.more ?? [])].map(configurationProblemMessage);
  };

  it("distinguishes missing, valid and invalid files, and says how the settings page calls a setting", async () => {
    expect(await readConfigurationState(root)).toEqual({ state: "missing" });
    files.set("/project/wintestkit.yaml", "replay_fps: 15\n");
    expect(await readConfigurationState(root)).toMatchObject({ state: "valid", config: { replay_fps: 15 } });
    files.set("/project/wintestkit.local.yaml", "# mine\n\nreplay_fps: fast\n");
    expect(await invalid()).toMatchObject({ key: "replay_fps", label: "Replay capture rate (FPS)", kind: "notANumber", file: "wintestkit.local.yaml", line: 3, rule: { minimum: 0, maximum: 30, default: 15 } });
    expect(await messages()).toEqual(['wintestkit.local.yaml, line 3: replay_fps is "fast". Use a number greater than 0 and at most 30.']);
  });
  it("names every problem at once, with the file and the line of each", async () => {
    files.set("/project/pyproject.toml", '[tool.wintestkit]\ntimeout = 5\n\n[tool.wintestkit.app]\nelevated = "yes"\n');
    files.set("/project/wintestkit.yaml", "launch: sometimes\napp:\n  path: App.exe\n  close_timeout: 0\n");
    files.set("/project/wintestkit.local.yaml", "timeot: 5\n");
    expect(await messages()).toEqual([
      'pyproject.toml, line 5: app.elevated is "yes". Use true or false.',
      'wintestkit.yaml, line 1: launch is "sometimes". Use per-test or attach.',
      "wintestkit.yaml, line 4: app.close_timeout is 0. Use a number greater than 0.",
      "wintestkit.local.yaml, line 1: timeot is an unknown setting. Did you mean timeout?",
    ]);
  });
  it("lets another file replace a wrong value, as the Python loader does", async () => {
    files.set("/project/wintestkit.yaml", "launch: sometimes\n");
    files.set("/project/wintestkit.local.yaml", "launch: attach\n");
    expect(await readConfigurationState(root)).toMatchObject({ state: "valid", config: { launch: "attach" } });
  });
  it("leaves out only what is wrong when the settings page shows the values in use", async () => {
    files.set("/project/wintestkit.yaml", "launch: sometimes\ntimeout: 20\n");
    await expect(readConfiguration(root)).rejects.toThrow("wintestkit.yaml, line 1: launch is");
    expect(await usableConfiguration(root)).toMatchObject({ launch: "per-test", timeout: 20 });
  });
  it("repairs an invalid value while preserving the rest of the YAML", async () => {
    const source = "replay_fps: fast\ntimeout: 20\n";
    const repaired = updateSetting(source, "local", "replay_fps", 15, false);
    files.set("/project/wintestkit.local.yaml", repaired);
    expect(await readConfigurationState(root)).toMatchObject({ state: "valid", config: { replay_fps: 15, timeout: 20 } });
  });
  it.each([
    ['app:\n  path: "C:\\Users\\me\\App.exe"\n', `line 2: "\\U" isn't allowed in double quotes. Use single quotes for Windows paths: path: 'C:\\Users\\me\\App.exe'`],
    ["app:\n  path: C:/x: y\n", 'line 2: a ":" isn\'t allowed here. Check the indentation, or put the value in quotes.'],
    ["launch: attach\n\ttimeout: 3\n", "line 2: a tab isn't allowed here. Use spaces."],
    ["timeout: 1\ntimeout: 2\n", "line 2: timeout is there twice. Remove one of them."],
    ["app:\n   path: x\n  process: y\n", "line 3: the indentation doesn't match the lines above. Align the settings of one group."],
    ["app:\n  path: 'C:/x\ntimeout: 3\n", "line 2: a closing quote is missing."],
    ["launch attach\ntimeout: 3\n", 'line 1: a ":" is missing. Write each setting as name: value.'],
    ["app: [\n", 'line 2: a closing "]" is missing.'],
    ["- launch\n", "line 1: There are no settings in this file. Write each as name: value."],
  ])("says why a YAML file can't be read: %j", async (source, message) => {
    files.set("/project/wintestkit.local.yaml", source);
    expect(await invalid()).toMatchObject({ kind: "parseError", key: "" });
    expect(await messages()).toEqual([`wintestkit.local.yaml, ${message}`]);
  });
  it("says why a TOML file can't be read", async () => {
    files.set("/project/pyproject.toml", "[tool.wintestkit]\nlaunch = sometimes\n");
    expect(await messages()).toEqual(["pyproject.toml, line 2: this can't be read (invalid value). Check the quotes, brackets and equals signs."]);
  });
  it("opens the file at the line when the settings page has no control for the problem", async () => {
    files.set("/project/wintestkit.yaml", "launch: sometimes\ntimeot: 5\n");
    const problem = await invalid();
    await openConfigurationProblem(root, problem);
    expect(vscode.commands.executeCommand).toHaveBeenCalledWith("wintestkit.openSettings", root, false, "launch");
    await openConfigurationProblem(root, problem.more![0]);
    expect(vscode.window.showTextDocument).toHaveBeenCalledWith(expect.anything(), { selection: expect.objectContaining({ start: { line: 1, character: 0 } }) });
  });
});

describe("the line that sets a setting", () => {
  it("is found in YAML and in TOML, and is unknown for a setting that isn't there", () => {
    const yaml = "# app.elevated: true\nreplay_max_frames: 5\napp:\n  process: elevated\n  elevated: true\n";
    expect(settingLine("wintestkit.yaml", yaml, "app.elevated")).toBe(5);
    expect(settingLine("wintestkit.yaml", yaml, "replay_max_frames")).toBe(2);
    expect(settingLine("wintestkit.yaml", yaml, "app.webview_debug_port")).toBeUndefined();
    expect(settingLine("pyproject.toml", "[tool.wintestkit.app]\nelevated = true\n", "app.elevated")).toBe(2);
    expect(settingLine("pyproject.toml", "[tool.wintestkit]\n", "app.elevated")).toBeUndefined();
  });
});
