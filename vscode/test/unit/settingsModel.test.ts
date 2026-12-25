import * as path from "node:path";
import { describe, expect, it } from "vitest";
import {
  flattenSettings,
  parseSettings,
  settingProblems,
  isMachinePath,
  repositoryPath,
  settingFields,
  settingSections,
  settingsScope,
  updateSetting,
} from "../../src/settings/model";

describe("YAML configuration editing", () => {
  it("shows preferences only in User Settings and rejects them in YAML", () => {
    const sections = settingSections("local");
    expect(sections.map((section) => section.group)).toEqual(["Application", "Test runs", "Evidence", "Reporting", "Debugging", "Editor", "Advanced"]);
    const prefs = settingFields.filter((field) => field.preference);
    expect(prefs.map((field) => field.key)).toEqual(["highlight.durationMs", "codeLens.mode", "reports.keep", "reports.openOnFailure", "run.extraArgs"]);
    const debugging = sections.find((section) => section.group === "Debugging")!.fields.map((field) => field.key);
    expect(debugging.indexOf("highlight.durationMs")).toBe(debugging.indexOf("highlight_thickness") + 1);
    expect(settingSections("shared").flatMap((section) => section.fields).some((field) => field.preference)).toBe(false);
    for (const field of prefs) {
      expect(sections.find((section) => section.group === field.group)?.fields).toContain(field);
      expect(() => parseSettings(JSON.stringify({ [field.key]: field.default }))).toThrow("unknown setting");
      for (const scope of ["local", "shared"] as const)
        expect(() => updateSetting("{}", scope, field.key, field.default, false)).toThrow();
    }
  });
  it("preserves comments and unrelated fields while changing a setting", () => {
    const source =
      "# My settings\ntimeout: 10 # Keep this note\napp:\n  process: App.exe\n";
    const edited = updateSetting(source, "shared", "timeout", 25, false);
    expect(edited).toContain("# My settings");
    expect(edited).toContain("# Keep this note");
    expect(parseSettings(edited).toJS()).toEqual({
      timeout: 25,
      app: { process: "App.exe" },
    });
  });
  it("allows a project-relative executable and arguments in the repository file", () => {
    const source = updateSetting("{}", "shared", "app.path", "bin/Debug/App.exe", false);
    expect(parseSettings(source).toJS()).toEqual({
      app: { path: "bin/Debug/App.exe" },
    });
    const withArgs = updateSetting(source, "shared", "app.args", ["--test-mode"], false);
    expect(parseSettings(withArgs).toJS()).toEqual({
      app: { path: "bin/Debug/App.exe", args: ["--test-mode"] },
    });
  });
  it("stores companion processes as program names in either file, never paths", () => {
    for (const scope of ["shared", "local"] as const) {
      const source = updateSetting("app:\n  process: App.exe\n", scope, "app.companions", ["Helper.exe"], false);
      expect(parseSettings(source).toJS()).toEqual({ app: { process: "App.exe", companions: ["Helper.exe"] } });
    }
    for (const bad of [["C:/Tools/Helper.exe"], ["bin\\Helper.exe"], [" "]])
      expect(() => updateSetting("{}", "shared", "app.companions", bad, false)).toThrow("not paths");
    const keys = settingSections("shared").flatMap((section) => section.fields.map((field) => field.key));
    expect(keys.indexOf("app.companions")).toBe(keys.indexOf("app.process") + 1);
  });
  it("allows an absolute executable in the repository file, which the page warns about", () => {
    for (const absolute of ["C:/App.exe", "C:\\Apps\\App.exe", "\\\\host\\share\\App.exe", "/App.exe"]) {
      expect(isMachinePath(absolute)).toBe(true);
      const source = updateSetting("{}", "shared", "app.path", absolute, false);
      expect(parseSettings(source).toJS()).toEqual({ app: { path: absolute } });
    }
    expect(isMachinePath("bin/Debug/App.exe")).toBe(false);
  });
  it("stores a browsed executable relative to the project when it is inside it", () => {
    const root = path.resolve("project");
    expect(repositoryPath(root, path.join(root, "bin", "Debug", "App.exe"))).toBe(
      "bin/Debug/App.exe",
    );
    // Outside the project there is no relative path, so the absolute path is stored.
    const elsewhere = path.resolve("elsewhere", "App.exe");
    expect(repositoryPath(root, elsewhere)).toBe(elsewhere);
    expect(repositoryPath(root, root)).toBe(root);
  });
  it("keeps absolute executable paths and personal controls in User Settings", () => {
    expect(() =>
      updateSetting("{}", "shared", "slow_mo_ms", 100, false),
    ).toThrow(/yours only/);
    const source = updateSetting(
      "{}",
      "local",
      "app.path",
      "C:\\Apps\\App.exe",
      false,
    );
    expect(
      flattenSettings(parseSettings(source).toJS())["app.path"],
    ).toBe("C:\\Apps\\App.exe");
    expect(
      parseSettings(
        updateSetting(source, "local", "app.path", null, true)).toJS(),
    ).toEqual({});
  });
  it.each([
    "timeout: [",
    "timeout: 1\ntimeout: 2",
    "- nope",
    "timeout: .inf",
    "app: nope",
    "app: !!omap []",
    "app:\n  env: !!omap []",
    "foo: true",
  ])("rejects invalid shared YAML: %s", (source) => {
    expect(() => parseSettings(source)).toThrow();
  });
  it.each([
    ["timeout", 0],
    ["timeout", -1],
    ["slow_mo_ms", 1.5],
    ["launch", "invalid"],
    ["python_paths", [3]],
    ["app.env", { TOKEN: 123 }],
  ])("validates %s", (key, value) => {
    const source = key.startsWith("app.") ? "app:\n  env: {}\n" : "{}";
    if (key === "app.env")
      expect(() =>
        parseSettings("app:\n  env:\n    TOKEN: 123"),
      ).toThrow();
    else
      expect(() =>
        updateSetting(source, "local", key as string, value, false),
      ).toThrow();
  });
  it("starts an empty file with one setting per line, as the docs show them", () => {
    const header = "# Local machine overrides. This file is ignored by Git.\n";
    const first = updateSetting(header + "{}\n", "local", "app.path", "C:/Apps/App.exe", false);
    expect(first).toBe(header + "app:\n  path: C:/Apps/App.exe\n");
    expect(updateSetting(first, "local", "launch", "per-test", false)).toBe(first + "launch: per-test\n");
    expect(updateSetting("", "local", "timeout", 5, false)).toBe("timeout: 5\n");
    expect(updateSetting("{}\n", "shared", "app.args", ["--demo"], false)).toBe("app:\n  args:\n    - --demo\n");
  });
  it("leaves every line alone that doesn't hold the changed setting", () => {
    const lines = [
      "# Shared settings",
      "app:",
      "    path:   bin/App.exe      # built by CI",
      "    args: [\"--scenario\", \"openControls\"]",
      "    companions: [",
      "        Helper.exe,",
      "        Updater.exe",
      "    ]",
      "",
      "",
      "# Waiting",
      "timeout: 5   # seconds",
      "replay: on",
      "",
      "highlight_color: '#1E90FF'",
      "",
    ];
    const source = lines.join("\n");
    const change = (key: string, value: unknown, remove = false) => updateSetting(source, "shared", key, value, remove).split("\n");
    const timeout = [...lines];
    timeout[11] = "timeout: 7 # seconds";
    expect(change("timeout", 7)).toEqual(timeout);
    expect(change("timeout", undefined, true)).toEqual([...lines.slice(0, 8), ...lines.slice(12)]);
    expect(change("app.args", ["--fast"])).toEqual(lines.map((line) => line.includes("args") ? "    args: [--fast]" : line));
    // A new setting goes to the end of its group, written like the lines around it.
    expect(change("app.process", "App.exe")).toEqual([...lines.slice(0, 8), "    process: App.exe", ...lines.slice(8)]);
    expect(change("launch", "attach")).toEqual([...lines.slice(0, 15), "launch: attach", ""]);
    expect(change("replay", "retain-on-failure")).toEqual(lines.map((line) => line === "replay: on" ? "replay: retain-on-failure" : line));
    // Windows line ends stay too.
    expect(updateSetting(source.replaceAll("\n", "\r\n"), "shared", "timeout", 7, false)).toBe(timeout.join("\r\n"));
  });
  it("keeps long values on their line, and lists without extra indent", () => {
    const long = "C:/Program Files/A rather long company name/An application with a long name/bin/Release/net10.0-windows/App.exe";
    const source = `app:\n  path: ${long}\n  args:\n  - --one\n  - --two\n`;
    expect(updateSetting(source, "shared", "timeout", 5, false)).toBe(source + "timeout: 5\n");
    expect(updateSetting(source, "shared", "app.args", ["--three"], false)).toBe(`app:\n  path: ${long}\n  args:\n  - --three\n`);
  });
  it("keeps the port, the property names and the limits of a replay, and refuses what the Python loader refuses", () => {
    const source =
      "app:\n  path: App.exe\n  webview_debug_port: 9223\n" +
      "property_aliases:\n  Status: DataContext.Status\nreplay_max_frames: 500\nreplay_max_bytes: 1048576\n";
    const edited = updateSetting(source, "local", "timeout", 5, false);
    expect(parseSettings(edited).toJS()).toEqual({
      app: { path: "App.exe", webview_debug_port: 9223 },
      property_aliases: { Status: "DataContext.Status" },
      replay_max_frames: 500,
      replay_max_bytes: 1048576,
      timeout: 5,
    });
    for (const invalid of [
      "app:\n  elevated: true\n",
      "app:\n  webview_debug_port: 70000\n",
      "property_aliases:\n  Status: 3\n",
      "replay_max_frames: 1.5\n",
      "replay_max_bytes: 0\n",
    ])
      expect(() => parseSettings(invalid)).toThrow();
  });
  it("reads a bare replay on/off as the mode, like the Python loader", () => {
    expect(parseSettings("replay: on\n").toJS()).toEqual({ replay: "on" });
    expect(parseSettings("replay: Off\n").toJS()).toEqual({ replay: "off" });
    const edited = updateSetting("replay: on\n", "shared", "timeout", 5, false);
    expect(parseSettings(edited).toJS()).toEqual({ replay: "on", timeout: 5 });
    expect(parseSettings("screenshots: off\n").toJS()).toEqual({ screenshots: "off" });
    // Quotes make it a text, and these settings take true or false.
    expect(() => parseSettings("highlight_actions: 'on'\n")).toThrow("Use true or false.");
  });
  it("corrects one setting while another one is still wrong", () => {
    const source = "launch: sometimes\ntimeot: 5\nreplay_fps: 99\n";
    const edited = updateSetting(source, "shared", "launch", "attach", false);
    expect(parseSettings(edited, false).toJS()).toEqual({ launch: "attach", timeot: 5, replay_fps: 99 });
    expect(() => updateSetting(source, "shared", "launch", "never", false)).toThrow('launch is "never". Use per-test or attach.');
  });
  it("says what every setting takes, in the words of the Python loader", () => {
    const messages = (config: Record<string, unknown>) => settingProblems(config).map((problem) => problem.message);
    expect(messages({ launch: "sometimes", timeout: "ten", replay_fps: 99, slow_mo_ms: 1.5, highlight_thickness: 40, screenshots_desktop: "yes" })).toEqual([
      'launch is "sometimes". Use per-test or attach.',
      'timeout is "ten". Use a number greater than 0.',
      "replay_fps is 99. Use a number greater than 0 and at most 30.",
      "slow_mo_ms is 1.5. Use a whole number of 0 or more.",
      "highlight_thickness is 40. Use a whole number from 1 to 20.",
      'screenshots_desktop is "yes". Use true or false.',
    ]);
    expect(messages({ app: { path: "C:\temp\App.exe".replace("\\t", "\t"), companions: ["C:/x/Helper.exe"], args: "--demo", process: "" } })).toEqual([
      expect.stringContaining("Use single quotes for Windows paths."),
      'app.companions is "C:/x/Helper.exe". Use program names such as Helper.exe, not paths.',
      'app.args is "--demo". Use a list of texts, one on each line after a dash.',
      "app.process is empty. Use a text, or remove the setting.",
    ]);
    // A wrong value that can be a secret isn't repeated.
    expect(messages({ app: { env: { TOKEN: 12345 } }, inspector: { redact_names: ["Salary", ""] } }).join()).not.toMatch(/12345|Salary/);
  });
  it.each([
    ["timeot", "timeout"], ["time_out", "timeout"], ["process", "app.process"], ["app.launch", "launch"], ["report-directory", "report_dir"], ["app.companons", "app.companions"], ["colour_scheme", undefined],
  ])("suggests the setting that %s probably means", (key, meant) => {
    const [group, name] = key.split(".");
    const [problem] = settingProblems(name ? { [group]: { [name]: 1 } } : { [key]: 1 });
    expect(problem).toEqual({ key, unknown: true, message: `${key} is an unknown setting. ${meant ? `Did you mean ${meant}?` : "Check the spelling or remove it."}` });
  });
  it("accepts only whole numbers where Python reads an integer", () => {
    expect(() => updateSetting("{}", "local", "highlight_thickness", 2.5, false)).toThrow("whole number");
    expect(parseSettings(updateSetting("{}", "local", "highlight_thickness", 4, false)).toJS()).toEqual({ highlight_thickness: 4 });
    expect(settingFields.filter((field) => field.integer && !field.preference).map((field) => field.key).sort()).toEqual(["app.webview_debug_port", "highlight_thickness", "inspector.max_connections", "replay_max_bytes", "replay_max_frames", "slow_mo_ms"]);
  });
  it("edits an empty YAML document as an ordinary mapping", () => {
    const source = updateSetting("", "local", "app.path", "C:/App.exe", false);
    expect(parseSettings(source).toJS()).toEqual({
      app: { path: "C:/App.exe" },
    });
    expect(
      parseSettings(
        updateSetting("", "shared", "timeout", 15, false)).toJS(),
    ).toEqual({ timeout: 15 });
  });
  it("lists every local setting, starting with the executable path under Application", () => {
    const local = settingSections("local");
    expect(local[0].fields[0].key).toBe("app.path");
    expect(local.map((section) => section.group)).toEqual([
      "Application",
      "Test runs",
      "Evidence",
      "Reporting",
      "Debugging",
      "Editor",
      "Advanced",
    ]);
    const keys = local
      .flatMap((section) => section.fields)
      .map((field) => field.key);
    expect(keys.sort()).toEqual(settingFields.map((field) => field.key).sort());
  });
  it("describes every setting for both User and Repository Settings", () => {
    for (const field of settingFields) {
      expect(field.description.user.trim(), field.key).not.toBe("");
      expect(field.description.repository.trim(), field.key).not.toBe("");
    }
    // Where the file matters, the text says which one it is for.
    const path = settingFields.find((field) => field.key === "app.path")?.description;
    expect(path?.user).not.toBe(path?.repository);
  });
  it("groups evidence controls separately and bounds replay FPS like the backend", () => {
    const evidence = settingSections("shared").find((group) => group.group === "Evidence");
    expect(evidence?.fields.map((field) => field.key)).toEqual([
      "screenshots", "screenshots_desktop", "object_previews", "object_previews_share", "replay", "replay_fps", "replay_scope", "replay_color", "replay_max_frames", "replay_max_bytes",
    ]);
    expect(settingFields.find((field) => field.key === "replay_fps")).toMatchObject({ minimum: 0, maximum: 30 });
    for (const fps of [0, -1, 30.01])
      expect(() => updateSetting("{}", "shared", "replay_fps", fps, false)).toThrow();
    expect(() => updateSetting("{}", "shared", "replay_fps", 30, false)).not.toThrow();
  });
  it("allows portable object previews to be disabled in shared or local settings", () => {
    for (const scope of ["shared", "local"] as const) {
      const source = updateSetting("{}", scope, "object_previews", false, false);
      expect(parseSettings(source).toJS()).toEqual({ object_previews: false });
      expect(() =>
        updateSetting(source, scope, "object_previews", "false", false),
      ).toThrow(/true or false/);
    }
    expect(settingFields.find((field) => field.key === "object_previews")).toMatchObject({
      kind: "boolean",
      default: true,
      group: "Evidence",
    });
  });
  it("keeps the repository-wide share decision out of local files and behind captures", () => {
    const share = settingFields.find((field) => field.key === "object_previews_share");
    expect(share).toMatchObject({
      kind: "boolean", default: false, repositoryOnly: true, requires: "object_previews",
    });
    expect(updateSetting("{}", "shared", "object_previews_share", true, false)).toContain("true");
    expect(() => updateSetting("{}", "local", "object_previews_share", true, false)).toThrow(
      /kept in Git only/,
    );
    // It is shown in both pages (User Settings as a pointer), never in a local-only list.
    for (const scope of ["shared", "local"] as const)
      expect(
        settingSections(scope).flatMap((group) => group.fields.map((field) => field.key)),
      ).toContain("object_previews_share");
  });
  it("keeps machine-only options out of shared sections", () => {
    const shared = settingSections("shared");
    const keys = shared.flatMap((section) =>
      section.fields.map((field) => field.key),
    );
    expect(keys).toContain("timeout");
    expect(keys).toContain("app.process");
    expect(keys).toContain("app.path");
    expect(keys).toContain("app.args");
    expect(keys).not.toContain("app.cwd");
    for (const field of settingFields.filter((field) => field.localOnly))
      expect(keys).not.toContain(field.key);
    expect(shared.map((section) => section.group)).toContain("Debugging");
    expect(keys).toContain("inspector.enabled");
  });
  it("distinguishes shared and ignored local files", () => {
    expect(settingsScope("/project/wintestkit.local.yaml")).toBe("local");
    expect(settingsScope("/project/wintestkit.yaml")).toBe("shared");
  });
  it("stores the highlight color as a quoted #RRGGBB value in User Settings only", () => {
    const source = updateSetting("{}", "local", "highlight_color", "#1E90FF", false);
    expect(parseSettings(source).toJS()).toEqual({ highlight_color: "#1E90FF" });
    expect(source).toMatch(/highlight_color: ["']#1E90FF["']/);
    for (const bad of ["red", "#FFF", "1E90FF", "#GG0000", 16711680])
      expect(() => updateSetting("{}", "local", "highlight_color", bad, false)).toThrow(
        /Use a colour such as '#FF0000'/,
      );
    expect(() => updateSetting("{}", "shared", "highlight_color", "#1E90FF", false)).toThrow(
      /yours only/,
    );
    expect(settingFields.find((field) => field.key === "highlight_color")).toMatchObject({
      kind: "color",
      default: "#FF0000",
      group: "Debugging",
    });
  });
});
