import * as path from "node:path";
import { friendlyApp } from "../appName";
import { companionList } from "./companions";
import type { IssueAction, SetupIssue, TourView } from "../setup/tour";
import { configurationSetupProblem, type SetupProblem } from "../setup/problem";
import { blockedText } from "../setup/administrator";
import { isStarterAppPath } from "../setup/health";
import { inspectorUse, type InspectorUse } from "../inspectorUse";
import type { ApplicationState, StartStage } from "../statusBar";
import type { ConfigurationProblem } from "./files";
import type { FoundProject, FoundWorkspace } from "./welcome";

export type Tone = "ok" | "busy" | "warn" | "error" | "idle";

/** What a tile does: pick tiles open a quick pick, action tiles run an application command. */
export type TileId =
  | "app"
  | "mode"
  | "interpreter"
  | "launch"
  | "launchElevated"
  | "administrator"
  | "restart"
  | "close"
  | "refresh"
  | "doctor"
  | "dismiss"
  | "output"
  | "openReport"
  | "dismissRun"
  | "enable"
  | "saveDiagnostics"
  | "installPackage"
  | "createVenv"
  | "updateExtension"
  | "initProject"
  | "recheck"
  | "companions"
  | "fixConfiguration"
  | "appMenu"
  | "pythonMenu"
  | "packageSource"
  | "project";

/** A program that belongs to the application under test (`app.companions`), under its tile. */
export interface CompanionRow {
  /** The exe name as configured. */
  process: string;
  title: string;
  /** Its process ids, "Started before the app" or "Not running"; empty while the application itself is not running. */
  status: string;
  /** Whether it runs, also when it was started before the app. */
  running: boolean;
  /** What is connected to the inspector in its processes; missing when nothing is. */
  sessions?: InspectorUse;
  /** Its program icon (a PNG data URI) while it runs and the icon can be read. */
  icon?: string;
  tooltip: string;
}

/** The strip under the interpreter tile: whether wintestkit is installed in it, and the button that fixes it. */
export interface TileStrip {
  state: "ok" | "missing" | "outdated" | "busy" | "error";
  text: string;
  tooltip?: string;
  action?: { id: TileId; label: string };
  /** A second way to fix it, when there is one. */
  other?: { id: TileId; label: string };
}

/** The menu button at a tile's corner: what it is called, which tile id opens it, and its entries in order. */
export interface TileMenu {
  /** The tile id the menu button sends; the host then shows `items` under `title`. */
  open: TileId;
  title: string;
  /** The button's tooltip. */
  tooltip: string;
  items: { id: TileId; label: string; detail?: string }[];
}

export interface Tile {
  id: TileId;
  strip?: TileStrip;
  /** A menu button beside the tile, for the actions that are not needed every day. */
  menu?: TileMenu;
  /**
   * The checkbox with the Windows shield at the tile's edge: whether this starts the app as administrator.
   * While VS Code isn't administrator (not `available`) only a grey shield is shown; a press offers to restart VS Code.
   */
  administrator?: { on: boolean; available: boolean; tooltip: string };
  /** The app runs as administrator: the shield is shown after the title, with this tooltip. */
  shield?: string;
  /** Listed under the application tile: its companion processes. */
  companions?: CompanionRow[];
  /** A muted small line above the title (the label of a setting whose value is the title). */
  overline?: string;
  title: string;
  /** What the folded Test Target says for this tile, where a word or two has to do; the title when missing. */
  short?: string;
  subtitle?: string;
  /** Colours the subtitle: the passed green for a running app. */
  subtitleTone?: "ok";
  /** Shown after the subtitle: what is connected to the inspector in the application's processes. */
  sessions?: InspectorUse;
  /** The application's own icon (a PNG data URI), shown instead of the codicon when known. */
  icon?: string;
  codicon: string;
  /** Colours the codicon: launch green, stop red, attach/project orange, and so on. */
  tone?: "launch" | "stop" | "link" | "project" | "busy" | "warn";
  chevron?: boolean;
  /** Draws attention: something about this tile explains a failure. */
  alert?: boolean;
  /** Shown but not pressable (it keeps its tooltip, which says why). */
  locked?: boolean;
  /** The codicon shown at the tile's trailing edge (default chevron-down): what pressing it opens. A tile with a `menu` shows the menu button there instead. */
  trailing?: string;
  disabled?: boolean;
  /** The action this tile started is running: it shows a spinner and a short status. */
  busy?: boolean;
  tooltip?: string;
}

/** What WinTestKit is, what turning it on does, and the projects in the open folders. */
export interface Welcome {
  title: string;
  text: string;
  /** Under the Enable button: what it does and what it leaves alone. */
  note: string;
  workspace: {
    title: string;
    /** The folders are still being read. */
    reading?: boolean;
    cards: WelcomeCard[];
  };
  features: { title: string; items: { codicon: string; title: string; text: string }[] };
}

/** A project, or what to know when there is none. */
export interface WelcomeCard {
  title: string;
  /** Where the project is, unless its name already says so. */
  folder?: string;
  text: string;
  /** The app's icon (a PNG data URI), shown instead of the codicon when known. */
  icon?: string;
  codicon: string;
  /** How many files the project has of each kind; the kinds it has none of are left out. */
  counts: { codicon: string; text: string }[];
}

export interface TestAppModel {
  kind: "disabled" | "blocked" | "empty" | "untrusted" | "app";
  /** The project everything below is about, when the workspace has more than one; `pinned` when the user chose it. */
  project?: { name: string; path: string; pinned: boolean };
  status: { label: string; tone: Tone };
  /** The page while WinTestKit is off, around its Enable button. */
  welcome?: Welcome;
  tiles: Tile[];
  /** The shield Windows shows for administrator rights (a PNG data URI), read from Windows. */
  shieldIcon?: string;
  message?: {
    tone: Tone;
    text: string;
    action?: { id: TileId; label: string };
    /** The box's buttons; a setup issue's step buttons run as the checklist's do. */
    actions?: ({ id: TileId; label: string } | IssueAction)[];
    details?: string[];
    /** A codicon shown before the text, in the tone's colour. */
    icon?: string;
    /** The tile id the message's dismiss button sends. */
    dismiss?: TileId;
  };
  /** The step of the guided tour to show: a callout, with the rest of the sidebar dulled. */
  tour?: TourView;
  /** The result of the last Testing-view run: an informational notice the user can close. */
  lastRun?: {
    passed: number;
    failed: number;
    skipped?: number;
    /** Test files that couldn't be imported. */
    unreadable?: number;
    /** When the run finished (ms since the epoch). */
    at: number;
    /** Whether there is a report to open. */
    report: boolean;
    open: TileId;
    dismiss: TileId;
  };
  /** Shown as a badge on the WinTestKit icon in the activity bar, with this tooltip. */
  badge?: string;
}

/** The Python interpreter the tests run with, as the first tile shows it. */
export interface InterpreterView {
  name: string;
  version?: string;
  path: string;
  overridden?: boolean;
  /** Whether wintestkit is installed in it. */
  strip?: TileStrip;
  /** Development builds only: where the wintestkit package is installed from. */
  devPackages?: { source: "remote" | "local"; wheel?: string };
}

/** The Python tile's menu: the development package controls, which have no place in the everyday grid. */
function pythonMenu(devPackages: NonNullable<InterpreterView["devPackages"]>): TileMenu {
  const local = devPackages.source === "local";
  return {
    open: "pythonMenu",
    title: "Python actions",
    tooltip: "Python actions",
    items: [
      {
        id: "packageSource",
        label: "Dev packages: " + (local ? "Local wheel" : "Remote (PyPI)"),
        detail: local ? devPackages.wheel : undefined,
      },
      { id: "installPackage", label: local ? "Install selected wheel" : "Install remote package" },
    ],
  };
}

export function interpreterTile(
  interpreter: InterpreterView | undefined,
  icon?: string,
): Tile {
  if (!interpreter)
    return {
      id: "interpreter",
      icon,
      title: "Select interpreter",
      codicon: "server-environment",
      tone: "warn",
      chevron: true,
      trailing: "list-selection",
      tooltip: "Choose the Python interpreter that runs your tests",
    };
  return {
    id: "interpreter",
    icon,
    title: interpreter.name,
    short: interpreter.version,
    subtitle: interpreter.version ? "Python " + interpreter.version : undefined,
    codicon: "server-environment",
    tone: "project",
    strip: interpreter.strip,
    ...(interpreter.devPackages ? { menu: pythonMenu(interpreter.devPackages) } : {}),
    chevron: true,
    trailing: "list-selection",
    tooltip:
      interpreter.path +
      (interpreter.overridden ? "\nSet by the wintestkit.pythonPath setting" : "") +
      "\nChoose a different Python interpreter",
  };
}

export interface TestAppInput {
  initializing?: boolean;
  configurationProblem?: ConfigurationProblem;
  setupProblem?: SetupProblem;
  /** The interpreter tests run with; none means none is selected. */
  interpreter?: InterpreterView;
  /** The Python logo, as an SVG data URI, for the interpreter tile. */
  pythonIcon?: string;
  /** A step WinTestKit cannot work without is not done and the checklist is not shown: the view is the setup box. */
  blocker?: { title: string; detail: string };
  /** The step of the guided tour to show. */
  tour?: TourView;
  /** What is wrong, for the setup box while the checklist is not shown. */
  issue?: SetupIssue;
  /** False until the user enables WinTestKit for this workspace; then the view is what it is, one button and the projects found. */
  enabled?: boolean;
  /** While it is off: what the open folders hold (undefined while they are read), and the apps' icons by `appSource`. */
  found?: FoundWorkspace;
  projectIcons?: Record<string, string | undefined>;
  project?: { name: string };
  trusted: boolean;
  /** Flat settings as read from the project's configuration files. */
  config?: Record<string, unknown>;
  configError?: string;
  state?: ApplicationState;
  /** The administrator checkbox of the project as remembered on this PC. */
  administrator?: boolean;
  shieldIcon?: string;
  icon?: string;
  /** Program icons of running companion processes, by configured exe name. */
  companionIcons?: Record<string, string | undefined>;
  /** The last run's totals, left out once the user has dismissed them. */
  lastRun?: { passed: number; failed: number; skipped?: number; unreadable?: number; at: number; report?: string };
}

/** `title` is the mode's one-sentence value (the setup checklist words it the same way); `description` is its tooltip. */
const MODES: Record<
  string,
  { title: string; short: string; codicon: string; description: string }
> = {
  attach: {
    title: "Use the running app",
    short: "Running app",
    codicon: "link",
    description:
      "When you run tests from the Testing tab, they use the app that is already running. They never start or close it.\nRuns from a terminal or CI use launch in wintestkit.yaml.",
  },
  "per-test": {
    title: "Start a fresh copy for each test",
    short: "Fresh copy",
    codicon: "rocket",
    description:
      "When you run tests from the Testing tab, each test starts a fresh copy of the app and closes it afterwards.\nRuns from a terminal or CI use launch in wintestkit.yaml.",
  },
};

/** The line above the mode's value on its tile. */
export const MODE_TITLE = "Testing tab runs";

/** What the settings say about the application under test, worded once for every place that names it. */
export interface AppTarget {
  /** The process name or exe base name, never a window title; "the application" when none is set. */
  name: string;
  /** Whether an application is chosen at all. */
  chosen: boolean;
  /** An executable is configured, so WinTestKit can start the app. */
  launchable: boolean;
  /** The configured file or process, as the settings spell it. */
  target?: string;
  modeId: string;
  companions: string[];
}

export function appTarget(config: Record<string, unknown>): AppTarget {
  const file =
    typeof config["app.path"] === "string" && config["app.path"].trim() && !isStarterAppPath(config["app.path"])
      ? config["app.path"]
      : undefined;
  const processName =
    typeof config["app.process"] === "string" && config["app.process"].trim()
      ? config["app.process"]
      : undefined;
  const target = file || processName;
  return {
    name: target ? friendlyApp({ "app.process": processName, "app.path": file }) : "the application",
    chosen: !!target,
    launchable: !!file,
    target,
    modeId: launchModeId(config.launch),
    companions: companionList(config["app.companions"]),
  };
}

/**
 * The entries of the app tile's menu (and, with other commands, the status bar's), in order. Windows doesn't
 * let WinTestKit close an app it is `blocked` from.
 */
export function appActionItems(
  name: string, running: boolean, launchable: boolean, companions: boolean,
  { blocked }: Pick<ApplicationState, "blocked"> = {},
) {
  const start = running ? "Restart" : "Start";
  return [
    { id: "refresh" as const, label: "Refresh" },
    ...(running && !blocked ? [{ id: "close" as const, label: `Close ${name}…` }] : []),
    ...(launchable && !blocked ? [
      { id: running ? "restart" as const : "launch" as const, label: `${start} ${name}` + (running ? "…" : "") },
      { id: "launchElevated" as const, label: `${start} ${name} as administrator…` },
    ] : []),
    { id: "app" as const, label: "Choose another app" },
    ...(companions ? [{ id: "companions" as const, label: "Companion processes" }] : []),
  ];
}

/**
 * A failed app action in one sentence, with its technical lines folded away. A reason that already
 * names the app stands alone: "calc did not start: calc closed without showing a window" says it twice.
 */
function failureText(verb: string, name: string | undefined, message: string): { text: string; details: string[] } {
  const [reason, ...rest] = message.split(/\r?\n/).map((line) => line.trim()).filter(Boolean);
  const own = !!name && !!reason && reason.toLowerCase().startsWith(name.toLowerCase());
  return {
    text: own ? reason : reason ? verb + ": " + reason : verb + ".",
    details: rest.map((line) => line.replace(/^Details:\s*/, "").replace(/^./, (first) => first.toUpperCase())),
  };
}

/** `per-session` was removed; projects that still name it get the same behaviour as `per-test`. */
export function launchModeId(value: unknown): string {
  const id = String(value ?? "per-test");
  return id === "per-session" ? "per-test" : id;
}

/** The two ways to get the app, in the order the picker shows them. */
export const modeChoices = ["per-test", "attach"].map((id) => ({
  id,
  ...MODES[id],
}));

const processIds = (pids: number[]): string =>
  (pids.length > 1 ? "PIDs " : "PID ") + pids.join(", ");

/** The rows under the application tile, one per companion process in the settings. */
export function companionRows(
  names: string[],
  appTitle: string,
  state: ApplicationState | undefined,
  icons: Record<string, string | undefined> = {},
): CompanionRow[] {
  const sameName = (left: string, right: string) => {
    const full = (name: string) => {
      const lowered = name.trim().toLowerCase();
      return lowered.includes(".") ? lowered : lowered + ".exe";
    };
    return full(left) === full(right);
  };
  return names.map((name) => {
    const entry = state?.running
      ? state.companions?.find((candidate) => sameName(candidate.process, name))
      : undefined;
    const pids = entry?.pids ?? [];
    const earlier = entry?.earlierPids ?? [];
    const status = !state?.running
      ? ""
      : pids.length
        ? processIds(pids)
        : earlier.length
          ? "Started before the app"
          : "Not running";
    return {
      process: name,
      title: path.win32.basename(name).replace(/\.exe$/i, ""),
      status,
      running: pids.length + earlier.length > 0,
      sessions: inspectorUse(pids, state?.sessions),
      icon: pids.length + earlier.length ? icons[name] : undefined,
      tooltip:
        `${name} belongs to ${appTitle}: Spy shows and picks its windows along with ` +
        `${appTitle}, and closing ${appTitle} closes it too.` +
        (earlier.length
          ? `\nAlready running before ${appTitle} started, so not counted as part of it and left open when it closes: ` +
            `${processIds(earlier)}.`
          : "") +
        "\nClick to change the companion processes.",
    };
  });
}

/** One short phrase for where a launch is, shown under the clicked button's title. */
function startingStatus(stage?: StartStage): string {
  if (stage === "window") return "Waiting for window";
  if (stage === "process") return "Waiting for app";
  return "Starting process";
}

/**
 * The sidebar's message box for a setup problem: its message and its details in a fold. A Python or package
 * problem's buttons are on the Python tile (its package strip, and the tile itself to choose another Python);
 * only a setting problem, which has no tile, keeps its button in the box.
 */
function problemMessage(problem: SetupProblem): NonNullable<TestAppModel["message"]> {
  const actions = problem.kind === "invalidSetting"
    ? problem.actions.map((action) => ({ id: action.command, label: action.label }))
    : undefined;
  return { tone: problem.tone === "warn" ? "warn" : "error", text: problem.message, actions, details: problem.details };
}

/** The setup box for an issue found after the first setup: the checklist step's words, and its buttons when no tile has them. */
function issueMessage(issue: SetupIssue): NonNullable<TestAppModel["message"]> {
  return { tone: issue.tone, text: issue.text, actions: issue.actions, details: issue.details.length ? issue.details : undefined };
}

/** The checklist while the project is being created: its button spins and cannot be pressed again. */
function initializing(tour: TourView): TourView {
  if (!tour.checklist) return tour;
  const rows = tour.checklist.rows.map((row) => ({
    ...row,
    buttons: row.buttons.map((button) =>
      button.id === "initProject" ? { ...button, label: "Initializing project\u2026", disabled: true, busy: true } : button),
  }));
  return { ...tour, checklist: { ...tour.checklist, rows } };
}

const files = (count: number, kind: string) => `${count} ${kind} ${count === 1 ? "file" : "files"}`;

function projectCard(project: FoundProject, icons: Record<string, string | undefined>): WelcomeCard {
  return {
    title: project.name,
    folder: project.folder,
    text: project.invalid
      ? "Its settings file has a mistake in it"
      : project.app
        ? `Tests ${project.app}`
        : "No app chosen yet",
    icon: project.appSource && icons[project.appSource],
    codicon: project.invalid ? "warning" : "window",
    counts: [
      { count: project.pages, kind: "page", codicon: "list-tree" },
      { count: project.flows, kind: "flow", codicon: "run-all" },
      { count: project.tests, kind: "test", codicon: "beaker" },
    ]
      .filter(({ count }) => count)
      .map(({ count, kind, codicon }) => ({ codicon, text: files(count, kind) })),
  };
}

/** The card that stands in for the projects when the open folders have none. */
function noProjectCard(folders: string[]): WelcomeCard {
  if (!folders.length)
    return { title: "No folder is open", text: "Open the folder for your tests first.", codicon: "folder-opened", counts: [] };
  return {
    title: folders.length === 1 ? folders[0] : `${folders.length} folders`,
    text: folders.length === 1
      ? "No UI tests here yet. The setup creates the first one."
      : "No UI tests here yet. The setup creates the first one in the folder you choose.",
    codicon: "folder",
    counts: [],
  };
}

function welcome(found: FoundWorkspace | undefined, icons: Record<string, string | undefined> = {}): Welcome {
  const projects = found?.projects ?? [];
  return {
    title: "WinTestKit",
    text: "UI tests for Windows desktop apps, written in Python.",
    note: "This checks your Python and starts WinTestKit's server. It installs nothing and changes no files. You can turn it off again in the \u22ef menu above.",
    workspace: {
      title: projects.length > 1 ? `${projects.length} projects in this workspace` : "In this workspace",
      ...(found ? {} : { reading: true }),
      cards: !found ? [] : projects.length ? projects.map((project) => projectCard(project, icons)) : [noProjectCard(found.folders)],
    },
    features: {
      title: "What you can do with it",
      items: [
        { codicon: "inspect", title: "Spy", text: "Point at a control to see its properties and use it in a test." },
        { codicon: "list-tree", title: "Pages and flows", text: "Describe a window once and use it in every test." },
        { codicon: "beaker", title: "Runs and reports", text: "Run from the Testing tab and see a picture of every action." },
      ],
    },
  };
}

export function buildTestAppModel(input: TestAppInput): TestAppModel {
  if (input.enabled === false)
    return {
      kind: "disabled",
      status: { label: "Off", tone: "idle" },
      welcome: welcome(input.found, input.projectIcons),
      tiles: [
        {
          id: "enable",
          title: "Enable for this workspace",
          codicon: "check",
          tone: "launch",
          tooltip: "Turn WinTestKit on for this workspace and start the guided setup",
        },
      ],
    };
  if (input.configurationProblem) {
    return {
      kind: "blocked", status: { label: "Invalid setting", tone: "warn" }, tiles: [],
      message: problemMessage(configurationSetupProblem(input.configurationProblem)),
    };
  }
  // A problem shows in one place: the checklist's step while the checklist is on screen, the setup box otherwise.
  const checklist = !!input.tour?.checklist;
  // While the checklist is at the package step it has the problem and its button; the Python tile doesn't repeat them.
  if (checklist && input.tour!.step === "package" && input.interpreter?.strip && input.interpreter.strip.state !== "ok")
    input = { ...input, interpreter: { ...input.interpreter, strip: undefined } };
  const box = !checklist && input.issue ? issueMessage(input.issue) : undefined;
  if (input.blocker && !input.tour)
    return {
      kind: "blocked",
      status: { label: "Setup needed", tone: "warn" },
      message: box ?? (input.setupProblem && problemMessage(input.setupProblem)),
      tiles: [
        interpreterTile(input.interpreter, input.pythonIcon),
        { id: "saveDiagnostics", title: "Save diagnostics", codicon: "save", tone: "link", tooltip: "Review and save local diagnostics" },
      ],
    };
  // The checklist shows Python and package problems at its own step; one it cannot see (the server's) keeps the box.
  const covered = checklist && (input.tour!.step === "interpreter" || input.tour!.step === "package");
  const model = buildModel(input, covered);
  if (input.tour) model.tour = input.initializing ? initializing(input.tour) : input.tour;
  if (box && model.kind === "app") model.message = box;
  if (model.kind === "app" && input.lastRun)
    model.lastRun = {
      passed: input.lastRun.passed,
      failed: input.lastRun.failed,
      ...(input.lastRun.skipped ? { skipped: input.lastRun.skipped } : {}),
      ...(input.lastRun.unreadable ? { unreadable: input.lastRun.unreadable } : {}),
      at: input.lastRun.at,
      report: !!input.lastRun.report,
      open: "openReport",
      dismiss: "dismissRun",
    };
  return model;
}

function buildModel(input: TestAppInput, problemShown = false): TestAppModel {
  const bare = (
    kind: TestAppModel["kind"],
    status: TestAppModel["status"],
    text: string,
    tiles: Tile[],
    tone: Tone = "idle",
  ): TestAppModel => ({
    kind,
    status,
    tiles,
    message: { tone, text },
  });
  if (!input.project && !input.tour)
    return bare(
      "empty",
      { label: "Not set up", tone: "idle" },
      "No WinTestKit project found in this workspace.",
      [],
    );
  if (!input.trusted)
    return bare(
      "untrusted",
      { label: "Workspace not trusted", tone: "warn" },
      "Trust this workspace to read its configuration and talk to the application.",
      [],
      "warn",
    );
  if (input.configError)
    return bare(
      "empty",
      { label: "Configuration error", tone: "error" },
      input.configError,
      [],
      "error",
    );
  if (!input.project)
    return {
      kind: "app",
      status: { label: "Setting up", tone: "busy" },
      tiles: [interpreterTile(input.interpreter, input.pythonIcon)],
    };

  const config = input.config ?? {};
  const app = appTarget(config);
  const { name, target, launchable, modeId, companions: companionNames } = app;
  const attaching = modeId === "attach";
  const mode = MODES[modeId] ?? {
    title: modeId,
    short: modeId,
    codicon: "history",
    description: modeId,
  };
  const state = input.state;
  const pids = state?.running ? state.pids : undefined;

  const appTitle = target ? name : "Test Target";
  const appTile: Tile = target
    ? {
        id: "app",
        title: appTitle,
        subtitle: pids?.length ? processIds(pids) : undefined,
        sessions: inspectorUse(pids ?? [], state?.sessions),
        ...(companionNames.length
          ? { companions: companionRows(companionNames, appTitle, state, input.companionIcons) }
          : {}),
        ...(state?.running && state.appElevated
          ? { shield: state.blocked ? blockedText(name) : `${name} runs as administrator.` }
          : {}),
        icon: input.icon,
        codicon: "window",
        // Choosing another app while this one runs only changes the target; it stays open.
        chevron: true,
        trailing: "list-selection",
        tooltip:
          target +
          (pids
            ? "\nChoose a different application. This one is running and stays open."
            : "\nChoose a different application"),
      }
    : {
        id: "app",
        title: "Choose app",
        codicon: "window",
        tone: "warn",
        chevron: true,
        trailing: "list-selection",
        tooltip: "Pick the application to test",
      };
  const modeTile: Tile = {
    id: "mode",
    overline: MODE_TITLE,
    title: mode.title,
    short: mode.short,
    codicon: mode.codicon,
    tone: "link",
    chevron: true,
    trailing: "list-selection",
    tooltip: mode.description,
  };
  const tiles: Tile[] = [interpreterTile(input.interpreter, input.pythonIcon), appTile, modeTile];
  const model: TestAppModel = {
    kind: "app",
    status: { label: "Checking\u2026", tone: "idle" },
    tiles,
    shieldIcon: input.shieldIcon,
  };
  const launchTitle = target ? "Launch " + name : "Launch";
  // In attach mode the app is the user's: it shows whether it runs, and Restart and Close live in its menu.
  const attachState = (running: boolean): void => {
    appTile.subtitle = running ? "\u25cf Running" : "Not running";
    if (running) appTile.subtitleTone = "ok";
    if (running && pids?.length) appTile.tooltip += "\n" + name + " is running (" + processIds(pids) + ")";
    if (target)
      appTile.menu = {
        open: "appMenu",
        title: "App actions",
        tooltip: "App actions",
        items: appActionItems(name, running, launchable, companionNames.length > 0, state),
      };
  };

  const asAdministrator = (): Pick<Tile, "administrator" | "subtitle"> => {
    if (!target) return {};
    const available = !!state?.elevated;
    const on = available && !!input.administrator;
    const tooltip = available ? `Run ${name} as administrator` : "Needs VS Code as administrator. Click to restart it.";
    return { administrator: { on, available, tooltip }, ...(on ? { subtitle: "as administrator" } : {}) };
  };

  const transition = state?.transition;
  if (transition) {
    const action = transition.action;
    const detail =
      transition.kind === "stopping"
        ? "Closing windows"
        : startingStatus(transition.stage);
    const labels = {
      launch: "Starting…",
      restart: "Restarting…",
      close: "Closing…",
    };
    model.status = { label: labels[action], tone: "busy" };
    const busy = (id: "launch" | "restart" | "close"): Tile => ({
      id,
      title: labels[id],
      subtitle: detail,
      codicon: "loading",
      tone: "busy",
      disabled: true,
      busy: true,
    });
    const idle = (
      id: "restart" | "close",
      title: string,
      codicon: string,
      tone: "launch" | "stop",
    ): Tile => ({ id, title, codicon, tone, disabled: true });
    if (attaching) tiles.push(busy(action));
    else if (action === "launch") tiles.push(busy("launch"));
    else if (action === "restart")
      tiles.push(busy("restart"), idle("close", "Close", "debug-stop", "stop"));
    else {
      if (launchable)
        tiles.push(idle("restart", "Restart", "debug-restart", "launch"));
      tiles.push(busy("close"));
    }
    return model;
  }

  if (!state) {
    if (!attaching)
      tiles.push({
        id: "launch",
        title: launchTitle,
        codicon: "debug-start",
        tone: "launch",
        disabled: true,
      });
    return model;
  }

  if (state.error) {
    model.status = { label: "Status unavailable", tone: "error" };
    // Retrying cannot fix a setup problem: the Python tile's button does.
    if (input.setupProblem) {
      if (!problemShown) model.message = problemMessage(input.setupProblem);
      return model;
    }
    model.message = { tone: "error", text: state.error, action: { id: "output", label: "Show output" } };
    tiles.push({
      id: "refresh",
      title: "Retry",
      codicon: "refresh",
      tone: "launch",
    });
    return model;
  }

  if (state.running) {
    model.status = { label: "Running", tone: "ok" };
    if (attaching) {
      attachState(true);
      return model;
    }
    // Windows doesn't let WinTestKit close an app it is blocked from.
    const locked = state.blocked
      ? {
          locked: true,
          tooltip: `${name} runs as administrator and VS Code doesn't, so WinTestKit can't close it. Close it yourself, or restart VS Code as administrator.`,
        }
      : {};
    if (launchable)
      tiles.push({
        id: "restart",
        title: "Restart",
        codicon: "debug-restart",
        tone: "launch",
        ...(state.blocked ? locked : asAdministrator()),
      });
    tiles.push({
      id: "close",
      title: "Close",
      codicon: "debug-stop",
      tone: "stop",
      ...locked,
    });
    return model;
  }

  if (state.failure) {
    model.status = { label: "Failed", tone: "error" };
    const subject = target ? name : "The app";
    const verb =
      state.failure.action === "close"
        ? "Closing " + (target ? name : "the app") + " failed"
        : subject + " did not start";
    const { text, details } = failureText(verb, target ? name : undefined, state.failure.message);
    model.message = {
      tone: "error",
      text,
      ...(details.length ? { details } : {}),
      action: state.failure.environment
        ? { id: "doctor", label: "Check Environment" }
        : { id: "output", label: "Show output" },
    };
    tiles.push(
      launchable
        ? {
            id: "launch",
            title: "Try again",
            codicon: "debug-start",
            tone: "launch",
            ...asAdministrator(),
          }
        : {
            id: "refresh",
            title: "Check again",
            codicon: "refresh",
            tone: "launch",
          },
    );
    return model;
  }

  // Attach mode never starts the app by itself: the buttons under the tiles are the user's to press.
  const waiting: { id: TileId; label: string }[] = [
    ...(launchable ? [{ id: "launch" as const, label: "Start " + name }] : []),
    { id: "refresh", label: "Refresh" },
  ];
  const startIt = launchable ? "Start it to run tests." : "Start it yourself to run tests.";
  if (attaching) {
    model.status = { label: "Waiting for the app", tone: "warn" };
    if (target) {
      attachState(false);
      model.message = {
        tone: "warn",
        text: name + " isn't running. " + startIt,
        actions: waiting,
      };
    }
  } else if (launchable) {
    model.status = { label: "Stopped", tone: "idle" };
    tiles.push({
      id: "launch",
      title: launchTitle,
      codicon: "debug-start",
      tone: "launch",
      disabled: !target,
      ...asAdministrator(),
    });
  } else {
    model.status = { label: "Needs an executable", tone: "warn" };
    if (target)
      model.message = {
        tone: "warn",
        text:
          "Tests start a fresh copy of " + name + ", so WinTestKit needs its executable. " +
          "Choose one with the app tile, or change Testing tab runs to use the running app.",
      };
    tiles.push({
      id: "refresh",
      title: "Check again",
      codicon: "refresh",
      tone: "launch",
      disabled: !target,
    });
  }
  if (state.attachFailure && attaching) {
    model.status = { label: "Tests need the app running", tone: "error" };
    Object.assign(modeTile, {
      subtitle: name + " wasn't running",
      codicon: "warning",
      tone: "stop",
      alert: true,
      tooltip:
        "The last test run failed: tests use the running app and never start it, and " +
        name +
        " wasn't running.\nClick to change when tests run.",
    });
    model.message = {
      tone: "error",
      text:
        "The last test run failed because " +
        name +
        " wasn't running. " + startIt,
      actions: waiting,
      icon: "warning",
      dismiss: "dismiss",
    };
    model.badge =
      "The last test run failed: " + name + " wasn't running.";
  }
  return model;
}
