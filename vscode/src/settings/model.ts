import * as path from "node:path";
import type { PreferenceKey } from "../preferences";
import { parseDocument, isMap, isScalar, isSeq, type Document, type ToStringOptions } from "yaml";
import { unreadableYaml } from "./unreadable";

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
  /** What a message calls the setting, when its label doesn't read as a name. */
  name?: string;
  /** `map` is a mapping of names to text, typed as one NAME=value per line. */
  kind: "string" | "number" | "boolean" | "list" | "map" | "select" | "color";
  description: SettingDescription;
  /** An example shown in an empty text box, worded for the file: paths differ between them. */
  placeholder?: SettingDescription;
  default?: unknown;
  choices?: string[];
  /** What the page calls each choice; the files keep the choice itself. */
  choiceLabels?: Record<string, string>;
  preference?: PreferenceKey;
  localOnly?: boolean;
  /**
   * A decision for the whole repository: it can only be written to wintestkit.yaml, and User Settings
   * show where it stands with a button to Repository Settings instead of a control.
   */
  repositoryOnly?: boolean;
  /** A boolean setting that stays disabled until this other one is on. */
  requires?: string;
  minimum?: number;
  maximum?: number;
  /** A number Python reads as an integer, so a fraction would stop the project from loading. */
  integer?: boolean;
  /** The page shows the number divided by this, such as bytes as MB; the files keep the whole number. */
  scale?: number;
  /** The values of both files count together, instead of yours replacing the one in Git. */
  merged?: boolean;
  /** How one line of a map is written, for its messages. */
  line?: string;
  group?: SettingGroup;
}
/** A setting that means the same in both files. */
const same = (text: string): SettingDescription => ({
  user: text,
  repository: text,
});
export const settingFields: SettingField[] = [
  { key: "inspector.enabled", label: "Enable managed inspector", kind: "boolean", description: same("Lets WinTestKit load its inspector into a WPF app, so Spy and tests can read the app's own objects."), default: true, group: "Debugging" },
  { key: "inspector.attach", label: "When the inspector attaches", kind: "select", description: same("At launch means as soon as the app's first WPF window opens."), default: "on-launch", choices: ["manual", "on-demand", "on-launch"], choiceLabels: { manual: "Manually", "on-demand": "When needed", "on-launch": "At launch" }, group: "Debugging" },
  { key: "inspector.attach_timeout", label: "Inspector attach timeout (seconds)", kind: "number", description: same("Seconds to wait for the inspector to attach, up to 10."), default: 10, minimum: 0, maximum: 10, group: "Debugging" },
  { key: "inspector.request_timeout", label: "Inspector request timeout (seconds)", kind: "number", description: same("Seconds to wait for each answer from the inspector, up to 2."), default: 2, minimum: 0, maximum: 2, group: "Debugging" },
  { key: "inspector.max_connections", label: "Inspector connections per process", kind: "number", description: same("How many VS Code windows, test runs and MCP servers can inspect the same process at once, up to 16. Lowering it disconnects nothing."), default: 4, minimum: 1, maximum: 16, integer: true, localOnly: true, group: "Debugging" },
  { key: "inspector.redact_names", label: "Additional redacted names", kind: "list", description: { user: "Values are also hidden when their name contains one of these words. One per line. The words in Git count too.", repository: "Values are also hidden when their name contains one of these words. One per line." }, default: [], merged: true, group: "Debugging" },
  { key: "inspector.writes.allow", label: "Allowed managed writes", kind: "list", description: same("What tests may change inside the app, by exact runtime type: Namespace.Type.Property or Namespace.Type.Method(System.String,System.Int64). One per line. An empty list denies all writes; protected and redacted members are always denied."), default: [], repositoryOnly: true, group: "Debugging" },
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
    label: "Companion processes",
    kind: "list",
    placeholder: same("Helper.exe"),
    description: same("Other programs that belong to the app. One per line."),
    default: [],
    group: "Application",
  },
  {
    key: "app.args",
    label: "Application arguments",
    kind: "list",
    description: {
      user: "Passed to the app when it starts on this machine, for example --demo. One per line.",
      repository: "Passed to the app when it starts, for example --demo. One per line.",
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
    key: "app.env",
    label: "Environment variables",
    kind: "map",
    placeholder: same("ORDERS_MODE=test"),
    description: {
      user: "Set for the app when WinTestKit starts it. One NAME=value per line.",
      repository: "Set for the app when WinTestKit starts it. One NAME=value per line. Everyone with the repository can read them, so no passwords.",
    },
    default: {},
    line: "NAME=value",
    group: "Application",
  },
  {
    key: "app.webview_debug_port",
    label: "Web page debugging port",
    kind: "number",
    placeholder: same("9223"),
    description: same("Lets tests use the web pages inside the app (WebView2). When WinTestKit starts the app, it opens this port, from 1 to 65535. Empty: no port."),
    minimum: 1,
    maximum: 65535,
    integer: true,
    group: "Application",
  },
  {
    key: "launch",
    label: "How terminal and CI runs get the app",
    kind: "select",
    description: same("The Testing tab has its own choice, in the side bar."),
    default: "per-test",
    choices: ["per-test", "attach"],
    choiceLabels: { "per-test": "Start a fresh copy", attach: "Use the running app" },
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
    label: "How elements are found",
    kind: "select",
    description: same("Automatic reads WPF windows directly and uses UI Automation elsewhere."),
    default: "auto",
    choices: ["auto", "uia"],
    choiceLabels: { auto: "Automatic", uia: "UI Automation only" },
    group: "Test runs",
  },
  {
    key: "input_mode",
    label: "Input mode",
    kind: "select",
    description: same("How tests click."),
    default: "mouse",
    choices: ["pattern", "mouse"],
    choiceLabels: { pattern: "UI Automation", mouse: "Real mouse" },
    group: "Test runs",
  },
  {
    key: "actionability",
    label: "Before each action, wait until the element",
    kind: "select",
    description: same("If it is only there but disabled or hidden, the action fails at once."),
    default: "strict",
    choices: ["exists", "strict"],
    choiceLabels: { exists: "is there", strict: "can be used" },
    group: "Test runs",
  },
  {
    key: "property_aliases",
    label: "Your own property names",
    kind: "map",
    placeholder: same("OrderStatus=DataContext.Status"),
    description: {
      user: "Short names for properties in locators and checks. One name=property per line. The names in Git count too; yours wins for the same name.",
      repository: "Short names for properties in locators and checks. One name=property per line.",
    },
    default: {},
    line: "name=property",
    merged: true,
    group: "Test runs",
  },
  {
    key: "screenshots",
    label: "When to take screenshots",
    kind: "select",
    description: same("They are saved with the report."),
    default: "on-failure",
    choices: ["off", "on-failure", "every-step"],
    choiceLabels: { off: "Never", "on-failure": "When a test fails", "every-step": "After every step" },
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
    requires: "object_previews",
    group: "Evidence",
  },
  {
    key: "replay",
    label: "Test replay recording",
    kind: "select",
    description: same("Records the screen during a test, to play back in the report."),
    default: "off",
    choices: ["off", "on", "retain-on-failure"],
    choiceLabels: { off: "Off", on: "Every test", "retain-on-failure": "Failed tests only" },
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
    label: "What a replay shows",
    kind: "select",
    description: same("The whole desktop can show other applications."),
    default: "window",
    choices: ["window", "desktop"],
    choiceLabels: { window: "App window", desktop: "Whole desktop" },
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
    key: "replay_max_frames",
    label: "Longest replay (frames)",
    kind: "number",
    description: same("A longer test keeps its last frames, or its first ones when the whole screen is recorded. 3000 are 3 min 20 s at 15 frames per second."),
    default: 3000,
    minimum: 1,
    integer: true,
    group: "Evidence",
  },
  {
    key: "replay_max_bytes",
    label: "Largest replay (MB)",
    kind: "number",
    description: same("When the pictures take more space, the oldest are removed. The files keep the number in bytes."),
    default: 104857600,
    minimum: 1,
    integer: true,
    scale: 1048576,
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
    label: "Python import paths",
    kind: "list",
    description: same("Folders Python also imports from. One per line."),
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
  { key: "codeLens.mode", preference: "codeLens.mode", label: "CodeLens", kind: "select", choices: ["all", "classes", "off"], choiceLabels: { all: "All", classes: "Classes only", off: "Off" }, default: "all", group: "Editor", description: same("Links above page classes and elements in Python files. Saved in VS Code for you, not in project files.") },
  { key: "reports.keep", preference: "reports.keep", label: "Reports to retain", kind: "number", minimum: 1, integer: true, default: 20, group: "Reporting", description: same("How many runs started from the Testing tab keep their report. Older reports are deleted. Saved in VS Code for you, not in project files.") },
  { key: "reports.openOnFailure", preference: "reports.openOnFailure", label: "Open report on failure", kind: "boolean", default: true, group: "Reporting", description: same("Open the HTML report in the editor when a run has failures. Off shows a notification instead. Saved in VS Code for you, not in project files.") },
  { key: "run.extraArgs", preference: "run.extraArgs", label: "Additional run arguments", kind: "list", default: [], group: "Advanced", description: same("Passed to wtk run when you run tests from VS Code, for example -x. One per line. --report, --no-report, --no-html and --events are not allowed. Saved in VS Code for you, not in project files.") },
];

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
  if (document.errors.length) {
    const { line, reason } = unreadableYaml(source, document.errors[0]);
    throw new Error(`line ${line}: ${reason}`);
  }
  if (document.contents !== null && !isMap(document.contents))
    throw new Error("There are no settings in this file. Write each as name: value.");
  // YAML 1.1 reads a bare on/off as a boolean, but `replay: on` and `screenshots: off` name a mode, as Python reads them.
  for (const field of settingFields) {
    if (!field.choices?.includes("off")) continue;
    const mode = document.get(field.key, true);
    if (isScalar(mode) && typeof mode.value === "boolean" && /^(?:on|off)$/i.test(mode.source ?? ""))
      mode.value = (mode.source as string).toLowerCase();
  }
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

/** A wrong value as a message shows it. */
function shown(value: unknown): string {
  if (value === null || value === undefined || value === "") return "empty";
  const text = typeof value === "string" ? `"${value}"` : typeof value === "object" ? JSON.stringify(value) : String(value);
  return text.length <= 60 ? text : text.slice(0, 59) + "\u2026";
}

/** What a message says about a wrong value; `advice` says what the setting takes. */
const wrongValue = (key: string, value: unknown, advice: string) => `${key} is ${shown(value)}. ${advice}`;

function wholeNumber(key: string, value: unknown, least: number, most?: number): string | undefined {
  if (Number.isInteger(value) && (value as number) >= least && (most === undefined || (value as number) <= most)) return undefined;
  return wrongValue(key, value, `Use a whole number ${most === undefined ? `of ${least} or more` : `from ${least} to ${most}`}.`);
}

const pathSettings = ["app.path", "app.cwd", "report_dir"];

/** What is wrong with the value of a setting this page knows, in the words the Python loader uses. */
function fieldProblem(field: SettingField, entry: unknown): string | undefined {
  const { key } = field;
  const wrong = (advice: string) => wrongValue(key, entry, advice);
  switch (field.kind) {
    case "boolean":
      return typeof entry === "boolean" ? undefined : wrong("Use true or false.");
    case "number":
      if (field.integer) return wholeNumber(key, entry, field.minimum ?? 0, field.maximum);
      return typeof entry === "number" && Number.isFinite(entry) && entry > 0 && entry <= (field.maximum ?? Infinity)
        ? undefined
        : wrong(`Use a number greater than 0${field.maximum === undefined ? "" : ` and at most ${field.maximum}`}.`);
    case "select": {
      const choices = field.choices ?? [];
      return choices.includes(entry as string) ? undefined : wrong(`Use ${[choices.slice(0, -1).join(", "), choices.at(-1)].filter(Boolean).join(" or ")}.`);
    }
    case "color":
      // Without quotes the colour is a YAML comment, so the value is empty.
      return typeof entry === "string" && /^#[0-9a-fA-F]{6}$/.test(entry) ? undefined : wrong("Use a colour such as '#FF0000'. The quotes are needed in YAML.");
    case "list": {
      const texts = Array.isArray(entry) && entry.every((item) => typeof item === "string") ? (entry as string[]) : undefined;
      if (key === "inspector.redact_names")
        // The names say what is secret, so the message doesn't repeat them.
        return texts && texts.length <= 32 && texts.every((item) => item.length && item.length <= 128)
          ? undefined
          : `${key} isn't valid. Use a list of at most 32 names, each at most 128 characters long.`;
      if (!texts) return wrong("Use a list of texts, one on each line after a dash.");
      const file = key === "app.companions" ? texts.find((item) => !item.trim() || /[\\/:]/.test(item)) : undefined;
      return file === undefined ? undefined : wrongValue(key, file, "Use program names such as Helper.exe, not paths.");
    }
    case "map": {
      if (key === "property_aliases") {
        if (!isMapping(entry)) return wrong("Use lines of alias: property name.");
        const alias = Object.entries(entry).find(([name, target]) => !name.length || typeof target !== "string");
        return alias && `In ${key}, ${shown(alias[0])}: ${shown(alias[1])} isn't an alias with a property name.`;
      }
      // A value can be a secret, so a message only gives the name.
      if (!isMapping(entry)) return `${key} isn't valid. Put lines of NAME: 'value' below it.`;
      const text = Object.entries(entry).find(([, value]) => typeof value !== "string");
      return text && `${text[0]} in ${key} isn't a text. Put its value in quotes.`;
    }
    default:
      if (typeof entry !== "string" || !entry.length) return wrong("Use a text, or remove the setting.");
      return pathSettings.includes(key) && [...entry].some((character) => character < " ")
        ? `${key} has a "\\t", "\\n" or similar in double quotes, where it isn't a folder but a special character. Use single quotes for Windows paths.`
        : undefined;
  }
}

/** How alike two names are, from 0 to 1: the share of their letters they have in the same order. */
function likeness(left: string, right: string): number {
  let row = new Array<number>(right.length + 1).fill(0);
  for (const letter of left) {
    const next = [0];
    for (let index = 0; index < right.length; index++)
      next.push(letter === right[index] ? row[index] + 1 : Math.max(row[index + 1], next[index]));
    row = next;
  }
  return (2 * row[right.length]) / (left.length + right.length);
}

function unknownSetting(key: string): string {
  const known = settingFields.filter((field) => !field.preference).map((field) => field.key);
  const wanted = key.toLowerCase().replace(/-/g, "_");
  const last = (name: string) => name.slice(name.lastIndexOf(".") + 1);
  // The right name in the wrong group, or else the name that is nearly the same.
  const similar =
    known.find((name) => last(name) === last(wanted)) ??
    known.map((name) => ({ name, like: likeness(wanted, name) })).filter(({ like }) => like >= 0.75).sort((a, b) => b.like - a.like)[0]?.name;
  return `${key} is an unknown setting. ${similar ? `Did you mean ${similar}?` : "Check the spelling or remove it."}`;
}

export interface SettingProblem {
  key: string;
  message: string;
  /** The name isn't a setting, so there is no control to correct it with. */
  unknown?: boolean;
}

/** Everything that is wrong in the settings of one file, in the words the Python loader uses. */
export function settingProblems(config: Record<string, unknown>): SettingProblem[] {
  const problems: SettingProblem[] = [];
  const add = (key: string, message: string | undefined, unknown?: boolean) => {
    if (message) problems.push({ key, message, ...(unknown ? { unknown } : {}) });
  };
  const groups = ["app", "inspector"];
  for (const key of groups)
    if (config[key] !== undefined && !isMapping(config[key])) add(key, wrongValue(key, config[key], "Put its settings below it, indented."));
  for (const [key, entry] of Object.entries(flattenSettings(config))) {
    if (groups.includes(key)) continue;
    const field = settingFields.find((candidate) => candidate.key === key && !candidate.preference);
    if (key === "inspector.writes") add(key, wrongValue(key, entry, "Put only the list allow below it."));
    else if (field) add(key, fieldProblem(field, entry));
    else add(key, unknownSetting(key), true);
  }
  return problems;
}

export function validateSettings(
  value: unknown,
): asserts value is Record<string, unknown> {
  if (!value || typeof value !== "object" || Array.isArray(value))
    throw new Error("There are no settings in this file. Write each as name: value.");
  const [problem] = settingProblems(value as Record<string, unknown>);
  if (problem) throw new SettingValidationError(problem.key, problem.message);
}

/** How the file is written, so that new lines look like the ones around them. */
function writingStyle(source: string): ToStringOptions {
  const indent = /^( +)[^\s#-]/m.exec(source)?.[1].length ?? 2;
  return {
    lineWidth: 0,
    indent,
    indentSeq: !/^( *)[^\s#-][^\n]*:[ \t]*\n\1- /m.test(source),
    flowCollectionPadding: !/[:-] +(?:\[[^\s\]]|\{[^\s}])/.test(source),
  };
}

/** The file's text. A bare `replay: on`, which parseSettings reads as the mode, stays bare. */
function writeDocument(document: Document, style: ToStringOptions): string {
  const replay = document.get("replay", true);
  if (!isScalar(replay) || replay.type !== "PLAIN" || replay.value !== replay.source?.toLowerCase() || !/^(?:on|off)$/.test(String(replay.value)))
    return document.toString(style);
  const mode = replay.value;
  replay.value = mode === "on";
  try {
    return document.toString(style);
  } finally {
    replay.value = mode;
  }
}

/**
 * Puts the changed lines into `source` and leaves every other line as it is. `before` and `after` are the
 * same file written by the YAML library, without and with the change: it writes spaces and blank lines its
 * own way, which would otherwise change lines that have nothing to do with the setting.
 */
function changedLinesOnly(source: string, before: string, after: string): string | undefined {
  const bare = (text: string) => text.replace(/\s+/g, "");
  if (bare(source) !== bare(before)) return undefined;
  const old = before.split("\n");
  const now = after.split("\n");
  let top = 0;
  while (top < old.length && top < now.length && old[top] === now[top]) top++;
  let bottom = 0;
  while (bottom < old.length - top && bottom < now.length - top && old[old.length - 1 - bottom] === now[now.length - 1 - bottom]) bottom++;
  const lines = source.split("\n");
  /** The line of `source` where line `index` of `before` starts. */
  const line = (index: number): number | undefined => {
    let left = bare(old.slice(0, index).join("\n")).length;
    let at = 0;
    while (left > 0) left -= bare(lines[at++]).length;
    if (left < 0) return undefined;
    if (index > 0 && !old[index - 1].trim()) while (at < lines.length - 1 && !lines[at].trim()) at++;
    return at;
  };
  const start = line(top);
  const end = line(old.length - bottom);
  if (start === undefined || end === undefined || end < start) return undefined;
  return [...lines.slice(0, start), ...now.slice(top, now.length - bottom), ...lines.slice(end)].join("\n");
}

/** Changes one setting in the text of a YAML file. The other lines, comments and line ends stay as they are. */
export function updateSetting(
  source: string,
  scope: SettingsScope,
  key: string,
  value: unknown,
  remove: boolean,
): string {
  const field = settingFields.find((field) => field.key === key && !field.preference);
  if (!field || (scope === "shared" && field.localOnly))
    throw new Error("This setting is yours only: it can't be kept in Git.");
  if (scope === "local" && field.repositoryOnly)
    throw new Error("This setting is kept in Git only, for everyone.");
  const crlf = source.includes("\r\n");
  const text = crlf ? source.replaceAll("\r\n", "\n") : source;
  const document: Document = parseSettings(text, false);
  const style = writingStyle(text);
  const before = writeDocument(document, style);
  if (document.contents === null) document.contents = document.createNode({});
  // An empty file holds `{}`: the first setting starts a list of lines, not a line of JSON.
  if (isMap(document.contents) && !document.contents.items.length) document.contents.flow = false;
  const parent = key.split(".")[0];
  if (!remove && key.includes(".") && !document.has(parent))
    document.set(parent, document.createNode({}));
  if (!remove && key === "inspector.writes.allow" && !document.hasIn(["inspector", "writes"]))
    document.setIn(["inspector", "writes"], document.createNode({}));
  if (remove) document.deleteIn(key.split("."));
  else {
    const old = document.getIn(key.split("."), true);
    document.setIn(key.split("."), value);
    // A list written as [a, b] stays that way.
    const list = isSeq(old) && old.flow ? document.createNode(value) : undefined;
    if (isSeq(list)) {
      list.flow = true;
      document.setIn(key.split("."), list);
    }
  }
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
  const settings = document.toJS({ maxAliasCount: 50 });
  // Another setting that is wrong doesn't stop this one from being corrected.
  const problem = settingProblems(settings).find((candidate) => candidate.key === key);
  if (problem) throw new SettingValidationError(key, problem.message);
  const after = writeDocument(document, style);
  let result = changedLinesOnly(text, before, after) ?? after;
  try {
    if (JSON.stringify(parseSettings(result, false).toJS({ maxAliasCount: 50 })) !== JSON.stringify(settings)) result = after;
  } catch {
    result = after;
  }
  return crlf ? result.replaceAll("\n", "\r\n") : result;
}
