import * as path from "node:path";
import type { PreferenceKey } from "../preferences";
import { parseDocument, isMap, isScalar, type Document } from "yaml";

export type SettingsScope = "shared" | "local";
export type SettingGroup =
  "Application" | "Test runs" | "Evidence" | "Reporting" | "Debugging" | "Editor" | "Advanced";
/** What a setting does, worded for each file it can be edited in. */
export interface SettingDescription {
  /** User Settings: wintestkit.local.yaml, this machine only, ignored by Git. */
  user: string;
  /** Repository Settings: wintestkit.yaml, committed and shared with everyone. */
  repository: string;
}
export interface SettingField {
  key: string;
  label: string;
  kind: "string" | "number" | "boolean" | "list" | "select" | "color";
  description: SettingDescription;
  /** An example shown in an empty text box, worded for the file: paths differ between them. */
  placeholder?: SettingDescription;
  default?: unknown;
  choices?: string[];
  choiceLabels?: Record<string, string>;
  preference?: PreferenceKey;
  localOnly?: boolean;
  /**
   * A decision for the whole repository: it can only be written to wintestkit.yaml, and User Settings
   * show where it stands with a button to Repository Settings instead of a control.
   */
  repositoryOnly?: boolean;
  /** For a boolean repository-only setting: how User Settings say where it stands, on or off. */
  standing?: { on: string; off: string };
  /** A boolean setting that stays disabled until this other one is on. */
  requires?: string;
  minimum?: number;
  maximum?: number;
  /** A number Python reads as an integer, so a fraction would stop the project from loading. */
  integer?: boolean;
  group?: SettingGroup;
}
/** A setting that means the same in both files. */
const same = (text: string): SettingDescription => ({
  user: text,
  repository: text,
});
export const settingFields: SettingField[] = [
  { key: "inspector.enabled", label: "Enable managed inspector", kind: "boolean", description: same("Allow managed inspection of WPF applications; enabled by default."), default: true, group: "Debugging" },
  { key: "inspector.attach", label: "Managed inspector attachment", kind: "select", description: same("On-launch attaches after the first WPF window; on-demand attaches when needed; manual requires explicit attachment."), default: "on-launch", choices: ["manual", "on-demand", "on-launch"], group: "Debugging" },
  { key: "inspector.attach_timeout", label: "Inspector attach timeout (seconds)", kind: "number", description: same("Maximum time to wait for attachment, up to 10 seconds."), default: 10, minimum: 0, maximum: 10, group: "Debugging" },
  { key: "inspector.request_timeout", label: "Inspector request timeout (seconds)", kind: "number", description: same("Maximum time to wait for a request, up to 2 seconds."), default: 2, minimum: 0, maximum: 2, group: "Debugging" },
  { key: "inspector.redact_names", label: "Additional redacted names (JSON array)", kind: "list", description: same("Additional sensitive name substrings to redact."), default: [], group: "Debugging" },
  { key: "inspector.writes.allow", label: "Allowed managed writes (JSON array)", kind: "list", description: same("Repository-only allowlist of exact runtime type members: Namespace.Type.Property or Namespace.Type.Method(System.String,System.Int64). An empty list denies all writes; protected and redacted members remain denied."), default: [], repositoryOnly: true, group: "Debugging" },
  {
    key: "app.path",
    label: "Application executable",
    kind: "string",
    placeholder: {
      user: "C:\\Program Files\\Contoso\\Orders.exe",
      repository: "bin/Debug/Orders.exe",
    },
    description: {
      user: "The .exe to start for tests on this machine.",
      repository:
        "The .exe to start for tests. A path relative to the project folder is recommended.",
    },
    group: "Application",
  },
  {
    key: "app.process",
    label: "Process name",
    kind: "string",
    placeholder: same("Orders.exe"),
    description: {
      user: "Process to find or attach to on this machine.",
      repository: "Process to find or attach to, for example Orders.exe.",
    },
    group: "Application",
  },
  {
    key: "app.companions",
    label: "Companion processes (JSON array)",
    kind: "list",
    placeholder: same('["Helper.exe"]'),
    description: {
      user:
        "Other programs that belong to the app on this machine, such as a window it opens from a separate .exe. Spy shows and picks their windows with the app's, and closing the app closes them. Choose… lists the running programs.",
      repository:
        "Other programs that belong to the app, such as a window it opens from a separate .exe. Spy shows and picks their windows with the app's, and closing the app closes them. Choose… lists the running programs.",
    },
    default: [],
    group: "Application",
  },
  {
    key: "app.args",
    label: "Application arguments (JSON array)",
    kind: "list",
    description: {
      user: 'Arguments for this machine, for example ["--demo"].',
      repository: 'Arguments for everyone, for example ["--demo"].',
    },
    default: [],
    group: "Application",
  },
  {
    key: "app.cwd",
    label: "Working directory",
    kind: "string",
    placeholder: same("C:\\Program Files\\Contoso"),
    description: same("Folder the application starts in."),
    localOnly: true,
    group: "Application",
  },
  {
    key: "launch",
    label: "Application lifecycle",
    kind: "select",
    description: same(
      "How tests get the app when run from a terminal or CI. Runs from the Testing tab use the choice in the WinTestKit side bar.",
    ),
    default: "per-test",
    choices: ["per-test", "attach"],
    group: "Application",
  },
  {
    key: "app.startup_timeout",
    label: "Startup timeout (seconds)",
    kind: "number",
    description: {
      user: "Seconds to wait for the window. Raise it on a slow machine.",
      repository: "Seconds to wait for the application's window to appear.",
    },
    default: 30,
    minimum: 0.001,
    group: "Application",
  },
  {
    key: "app.close_existing",
    label: "Close running copy before launch",
    kind: "boolean",
    description: {
      user: "Close an already running copy of the app before tests launch a fresh one. Off: tests attach to it and leave it running.",
      repository: "Close an already running copy of the app before tests launch a fresh one. Off: tests attach to it and leave it running. WinTestKit never force-kills an app it did not start.",
    },
    default: false,
    group: "Application",
  },
  {
    key: "app.close_timeout",
    label: "Close timeout (seconds)",
    kind: "number",
    description: {
      user: "Seconds to wait for the app to close. Raise it on a slow machine.",
      repository:
        "Seconds to wait for the app to close; only an app WinTestKit launched is then stopped.",
    },
    default: 10,
    minimum: 0.001,
    group: "Application",
  },
  {
    key: "timeout",
    label: "Action / assertion timeout (seconds)",
    kind: "number",
    description: {
      user: "Seconds an action or assertion waits. Raise it on a slow machine.",
      repository: "Seconds an action or assertion waits before it fails.",
    },
    default: 10,
    minimum: 0.001,
    group: "Test runs",
  },
  {
    key: "backend",
    label: "Backend",
    kind: "select",
    description: same("Auto uses the in-process WPF agent for WPF windows and UI Automation elsewhere; UIA uses UI Automation everywhere."),
    default: "auto",
    choices: ["auto", "uia"],
    group: "Test runs",
  },
  {
    key: "input_mode",
    label: "Input mode",
    kind: "select",
    description: same("Use simulated mouse input (default) or UI Automation patterns."),
    default: "mouse",
    choices: ["pattern", "mouse"],
    group: "Test runs",
  },
  {
    key: "actionability",
    label: "Action waiting",
    kind: "select",
    description: same(
      "Strict (default): actions wait for the element to exist, be enabled and be visible, up to the timeout, before any input is sent. Exists: actions wait only for the element to exist, and fail at once when it is disabled or hidden.",
    ),
    default: "strict",
    choices: ["exists", "strict"],
    group: "Test runs",
  },
  {
    key: "screenshots",
    label: "Screenshot policy",
    kind: "select",
    description: same("Never, on failure, or after every step."),
    default: "on-failure",
    choices: ["off", "on-failure", "every-step"],
    group: "Evidence",
  },
  {
    key: "screenshots_desktop",
    label: "Capture the whole desktop on failure",
    kind: "boolean",
    description: same(
      "Also save a screenshot of the whole desktop when a test fails. It can show other applications.",
    ),
    default: false,
    group: "Evidence",
  },
  {
    key: "object_previews",
    label: "Save Check Element captures",
    kind: "boolean",
    description: same(
      "Save element and app images when Check exists succeeds. Images may show sensitive data.",
    ),
    default: true,
    group: "Evidence",
  },
  {
    key: "object_previews_share",
    label: "Share Check Element captures in the repository",
    kind: "boolean",
    description: {
      user: "Whether saved captures are committed with the project is decided once for the whole repository, in Repository Settings.",
      repository:
        "Commit saved captures (the object-previews folder) so everyone sees them. Off keeps them on each machine and ignored by Git. Images may show sensitive data.",
    },
    default: false,
    repositoryOnly: true,
    standing: {
      on: "Currently shared in the repository.",
      off: "Currently not shared: kept on each machine and ignored by Git.",
    },
    requires: "object_previews",
    group: "Evidence",
  },
  {
    key: "replay",
    label: "Test replay recording",
    kind: "select",
    description: same("Record screenshots for playback in the report."),
    default: "off",
    choices: ["off", "on", "retain-on-failure"],
    group: "Evidence",
  },
  {
    key: "replay_fps",
    label: "Replay capture rate (FPS)",
    kind: "number",
    description: same("Frames per second recorded for replays."),
    default: 15,
    minimum: 0,
    maximum: 30,
    group: "Evidence",
  },
  {
    key: "replay_scope",
    label: "Replay capture scope",
    kind: "select",
    description: same("Record the app window or the whole desktop."),
    default: "window",
    choices: ["window", "desktop"],
    group: "Evidence",
  },
  {
    key: "replay_color",
    label: "Replay action color",
    kind: "color",
    description: same("Outline color for the element each action used, in the report's replay."),
    default: "#0064C2",
    group: "Evidence",
  },
  {
    key: "report_dir",
    label: "Report directory",
    kind: "string",
    description: same("Folder for the HTML report and its images."),
    default: "wtk-report",
    group: "Test runs",
  },
  {
    key: "python_paths",
    label: "Python import paths (JSON array)",
    kind: "list",
    description: same("Folders added to Python's import path."),
    default: ["."],
    group: "Test runs",
  },
  {
    key: "highlight_actions",
    label: "Flash elements during test runs",
    kind: "boolean",
    description: same("Flash each element before a test acts on it in runs from VS Code and the command line."),
    default: false,
    localOnly: true,
    group: "Debugging",
  },
  {
    key: "highlight_color",
    label: "Highlight color",
    kind: "color",
    description: same("Outline color for flashes, highlights and Spy."),
    default: "#FF0000",
    localOnly: true,
    group: "Debugging",
  },
  {
    key: "highlight_thickness",
    label: "Highlight thickness (pixels)",
    kind: "number",
    description: same("Outline thickness for flashes, highlights and Spy."),
    default: 3,
    minimum: 1,
    maximum: 20,
    integer: true,
    localOnly: true,
    group: "Debugging",
  },
  { key: "highlight.durationMs", preference: "highlight.durationMs", label: "Highlight duration (milliseconds)", kind: "number", minimum: 200, maximum: 10000, integer: true, default: 1500, group: "Debugging", description: same("How long Highlight Element outlines an element. Saved in VS Code for you, not in project files.") },
  {
    key: "slow_mo_ms",
    label: "Slow motion (milliseconds)",
    kind: "number",
    description: same("Pause after each action to follow runs easily."),
    default: 0,
    minimum: 0,
    integer: true,
    localOnly: true,
    group: "Debugging",
  },
  { key: "codeLens.mode", preference: "codeLens.mode", label: "CodeLens", kind: "select", choices: ["all", "classes", "off"], choiceLabels: { all: "All", classes: "Classes only", off: "Off" }, default: "all", group: "Editor", description: same("Choose which CodeLens links appear above page classes and elements in Python files. Classes only keeps the class check link; Page Tree controls stay available. Off hides the links. Saved in VS Code for you, not in project files.") },
  { key: "reports.keep", preference: "reports.keep", label: "Reports to retain", kind: "number", minimum: 1, integer: true, default: 20, group: "Reporting", description: same("How many runs started from the Testing view keep their own report. Test Results buttons open these reports; older ones are deleted. Saved in VS Code for you, not in project files.") },
  { key: "reports.openOnFailure", preference: "reports.openOnFailure", label: "Open report on failure", kind: "boolean", default: true, group: "Reporting", description: same("Open the HTML report in the editor when a run has failures. Off shows a notification instead. Saved in VS Code for you, not in project files.") },
  { key: "run.extraArgs", preference: "run.extraArgs", label: "Additional run arguments (JSON array)", kind: "list", default: [], group: "Advanced", description: same('Extra arguments for wtk run when you run tests from VS Code, for example ["-x"]. Arguments that change the report or event stream (--report, --no-report, --no-html, --events) are not allowed. Saved in VS Code for you, not in project files.') },
];

const positiveInteger = (entry: unknown) => Number.isInteger(entry) && (entry as number) > 0;
/**
 * Settings the Python loader reads that have no control on this page. They are checked like Python
 * checks them and kept as written, so a file that uses them still opens and saves.
 */
const preservedSettings: Record<string, { valid: (entry: unknown) => boolean; message: string }> = {
  "app.elevated": { valid: (entry) => typeof entry === "boolean", message: "app.elevated must be true or false." },
  "app.webview_debug_port": {
    valid: (entry) => Number.isInteger(entry) && (entry as number) >= 1 && (entry as number) <= 65535,
    message: "app.webview_debug_port must be a port number from 1 to 65535.",
  },
  property_aliases: {
    valid: (entry) =>
      isMapping(entry) &&
      Object.entries(entry).every(([alias, target]) => alias.length > 0 && typeof target === "string"),
    message: "property_aliases must map alias names to property names.",
  },
  replay_max_frames: { valid: positiveInteger, message: "replay_max_frames must be a positive whole number." },
  replay_max_bytes: { valid: positiveInteger, message: "replay_max_bytes must be a positive whole number." },
};

export interface SettingSection {
  group: SettingGroup;
  fields: SettingField[];
}

export function settingSections(scope: SettingsScope): SettingSection[] {
  const editable = settingFields.filter(
    (field) => scope === "local" || (!field.localOnly && !field.preference),
  );
  const groups: SettingGroup[] = [
    "Application",
    "Test runs",
    "Evidence",
    "Reporting",
    "Debugging",
    "Editor",
    "Advanced",
  ];
  return groups
    .map((group) => ({
      group,
      fields: editable.filter((field) => field.group === group),
    }))
    .filter((section) => section.fields.length);
}

export function settingsScope(filename: string): SettingsScope {
  return filename.endsWith("wintestkit.local.yaml") ? "local" : "shared";
}

export class SettingValidationError extends Error {
  constructor(readonly key: string, message: string) { super(message); }
}

export function parseSettings(source: string, validate = true) {
  const document = parseDocument(source, { version: "1.1", uniqueKeys: true });
  if (document.errors.length) throw new Error(document.errors[0].message);
  if (document.contents !== null && !isMap(document.contents))
    throw new Error("Configuration must be a YAML mapping.");
  // YAML 1.1 reads a bare on/off as a boolean, but `replay: on` names a mode, as Python reads it.
  const replay = document.get("replay", true);
  if (isScalar(replay) && typeof replay.value === "boolean" && /^(?:on|off)$/i.test(replay.source ?? ""))
    replay.value = (replay.source as string).toLowerCase();
  const value: unknown = document.toJS({ maxAliasCount: 50 }) ?? {};
  if (validate) validateSettings(value);
  return document;
}

/** A key-value mapping: a plain object, or a null-prototype table as the TOML parser builds. */
function isMapping(value: unknown): value is Record<string, unknown> {
  if (!value || typeof value !== "object" || Array.isArray(value)) return false;
  const prototype = Object.getPrototypeOf(value);
  return prototype === Object.prototype || prototype === null;
}

export function flattenSettings(
  value: Record<string, unknown>,
): Record<string, unknown> {
  const flat: Record<string, unknown> = {};
  for (const [key, entry] of Object.entries(value)) {
    if (
      (key === "app" || key === "inspector") &&
      entry &&
      typeof entry === "object" &&
      !Array.isArray(entry)
    )
      for (const [name, setting] of Object.entries(entry)) {
        if (key === "inspector" && name === "writes" && isMapping(setting)) {
          for (const [writeKey, writeSetting] of Object.entries(setting))
            flat["inspector.writes." + writeKey] = writeSetting;
        } else flat[key + "." + name] = setting;
      }
    else flat[key] = entry;
  }
  return flat;
}

/**
 * The path as stored in the repository file: relative to the project folder, with forward slashes,
 * when the file is inside it. A file elsewhere is stored as the absolute path, which the page warns
 * about because it only works where the file is in the same place.
 */
export function repositoryPath(root: string, file: string): string {
  const relative = path.relative(root, file);
  if (!relative || relative.startsWith("..") || path.isAbsolute(relative))
    return file;
  return relative.split(path.sep).join("/");
}

/** Drive, UNC and rooted paths only make sense on one machine. */
export function isMachinePath(value: string): boolean {
  return /^(?:[a-zA-Z]:|[\\/])/.test(value);
}

export function validateSettings(
  value: unknown,
): asserts value is Record<string, unknown> {
  if (!value || typeof value !== "object" || Array.isArray(value))
    throw new Error("Configuration must be a mapping.");
  const config = value as Record<string, unknown>;
  if (config.app !== undefined && !isMapping(config.app))
    throw new SettingValidationError("app", "app must be a mapping.");
  if (config.inspector !== undefined && !isMapping(config.inspector))
    throw new SettingValidationError("inspector", "inspector must be a mapping.");
  const flat = flattenSettings(config);
  for (const [key, entry] of Object.entries(flat)) {
    if (key === "app.env") {
      if (
        !isMapping(entry) ||
        Object.values(entry).some((item) => typeof item !== "string")
      )
        throw new SettingValidationError(key, "app.env must map names to strings.");
      continue;
    }
    const preserved = preservedSettings[key];
    if (preserved) {
      if (!preserved.valid(entry)) throw new SettingValidationError(key, preserved.message);
      continue;
    }
    const field = settingFields.find((field) => field.key === key && !field.preference);
    if (!field) throw new SettingValidationError(key, "Unknown setting: " + key);
    if (field.kind === "boolean" && typeof entry !== "boolean")
      throw new SettingValidationError(key, key + " must be true or false.");
    if (
      field.kind === "number" &&
      (typeof entry !== "number" ||
        !Number.isFinite(entry) ||
        entry < (field.minimum ?? 0) ||
        (key === "replay_fps" && entry <= 0) ||
        ((key === "inspector.attach_timeout" || key === "inspector.request_timeout") && entry <= 0) ||
        (field.maximum !== undefined && entry > field.maximum) ||
        (field.integer && !Number.isInteger(entry)))
    )
      throw new SettingValidationError(
        key, key +
          " must be a valid " +
          (field.integer ? "whole number" : "positive number") +
          ".",
      );
    if (
      (field.kind === "string" || field.kind === "select") &&
      (typeof entry !== "string" || !entry.length)
    )
      throw new SettingValidationError(key, key + " must be a non-empty string.");
    if (field.kind === "select" && !field.choices?.includes(entry as string))
      throw new SettingValidationError(key, "Invalid " + key);
    if (
      field.kind === "color" &&
      (typeof entry !== "string" || !/^#[0-9a-fA-F]{6}$/.test(entry))
    )
      throw new SettingValidationError(key, key + " must be a #RRGGBB colour.");
    if (
      field.kind === "list" &&
      (!Array.isArray(entry) || (key === "inspector.redact_names" && entry.length > 32) || entry.some((item) => typeof item !== "string" || (key === "inspector.redact_names" && (!item.length || item.length > 128))))
    )
      throw new SettingValidationError(key, key === "inspector.redact_names" ? "inspector.redact_names must be an array of at most 32 non-empty strings, each at most 128 characters." : key + " must be a JSON array of strings.");
    if (key === "app.companions" && (entry as string[]).some((item) => !item.trim() || /[\\/:]/.test(item)))
      throw new SettingValidationError(key, 'app.companions lists program names such as "Helper.exe", not paths.');
  }
}

export function updateSetting(
  source: string,
  scope: SettingsScope,
  key: string,
  value: unknown,
  remove: boolean,
): string {
  const field = settingFields.find((field) => field.key === key && !field.preference);
  if (!field || (scope === "shared" && field.localOnly))
    throw new Error("Edit this setting in local machine settings.");
  if (scope === "local" && field.repositoryOnly)
    throw new Error("Edit this setting in Repository Settings.");
  const document: Document = parseSettings(source, false);
  if (document.contents === null) document.contents = document.createNode({});
  const parent = key.split(".")[0];
  if (!remove && key.includes(".") && !document.has(parent))
    document.set(parent, document.createNode({}));
  if (!remove && key === "inspector.writes.allow" && !document.hasIn(["inspector", "writes"]))
    document.setIn(["inspector", "writes"], document.createNode({}));
  if (remove) document.deleteIn(key.split("."));
  else document.setIn(key.split("."), value);
  const writes = document.getIn(["inspector", "writes"], true);
  if (isMap(writes) && writes.items.length === 0)
    document.deleteIn(["inspector", "writes"]);
  if (
    isMap(document.get("app", true)) &&
    (document.get("app", true) as { items: unknown[] }).items.length === 0
  )
    document.delete("app");
  if (isMap(document.get("inspector", true)) && (document.get("inspector", true) as { items: unknown[] }).items.length === 0)
    document.delete("inspector");
  validateSettings(document.toJS({ maxAliasCount: 50 }));
  return document.toString();
}
