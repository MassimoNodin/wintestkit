import * as path from "node:path";
import { companionList } from "./companions";
import type { TourView } from "../setup/tour";
import { configurationSetupProblem, type SetupProblem } from "../setup/problem";
import { isStarterAppPath } from "../setup/health";
import type { ApplicationState } from "../statusBar";
import type { ConfigurationProblem } from "./files";

export type Tone = "ok" | "busy" | "warn" | "error" | "idle";

/** What a tile does: pick tiles open a quick pick, action tiles run an application command. */
export type TileId =
  | "app"
  | "mode"
  | "interpreter"
  | "launch"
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
  | "resumeSetup"
  | "installPackage"
  | "updateExtension"
  | "initProject"
  | "recheck"
  | "companions"
  | "fixConfiguration";

/** A program that belongs to the application under test (`app.companions`), under its tile. */
export interface CompanionRow {
  /** The exe name as configured. */
  process: string;
  title: string;
  /** Its process ids, or "Not running"; empty while the application itself is not running. */
  status: string;
  running: boolean;
  /** Its program icon (a PNG data URI) while it runs and the icon can be read. */
  icon?: string;
  tooltip: string;
}

/** The strip under the interpreter tile: whether wintestkit is installed in it, and how to fix that. */
export interface TileStrip {
  source?: { value: "remote" | "local"; wheel?: string };
  state: "ok" | "missing" | "outdated" | "busy" | "error";
  text: string;
  tooltip?: string;
  action?: { id: TileId; label: string };
}

export interface Tile {
  id: TileId;
  strip?: TileStrip;
  /** Listed under the application tile: its companion processes. */
  companions?: CompanionRow[];
  title: string;
  subtitle?: string;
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
  /** The codicon shown at the tile's trailing edge (default chevron-down): what pressing it opens. */
  trailing?: string;
  disabled?: boolean;
  /** The action this tile started is running: it shows a spinner and a short status. */
  busy?: boolean;
  tooltip?: string;
}

export interface TestAppModel {
  kind: "disabled" | "blocked" | "empty" | "untrusted" | "app";
  status: { label: string; tone: Tone };
  tiles: Tile[];
  message?: {
    tone: Tone;
    text: string;
    action?: { id: TileId; label: string };
    actions?: { id: TileId; label: string }[];
    details?: string[];
    /** A codicon shown before the text, in the tone's colour. */
    icon?: string;
    /** The tile id the message's dismiss button sends. */
    dismiss?: TileId;
  };
  /** The guided setup is closed but not finished: a notice offers to resume it. */
  resume?: { tone: Tone; text: string; action: { id: TileId; label: string }; icon: string };
  /** The step of the guided tour to show: a callout, with the rest of the sidebar dulled. */
  tour?: TourView;
  /** The result of the last Testing-view run: an informational notice the user can close. */
  lastRun?: {
    passed: number;
    failed: number;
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
    subtitle: interpreter.version ? "Python " + interpreter.version : undefined,
    codicon: "server-environment",
    tone: "project",
    strip: interpreter.strip,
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
  /** A step WinTestKit cannot work without is not done and the guide is closed: the view is one button. */
  blocker?: { title: string; detail: string };
  /** The step of the guided tour to show. */
  tour?: TourView;
  /** The guide was closed with something left to do. */
  resumable?: boolean;
  /** False until the user enables WinTestKit for this workspace; then the view is one button. */
  enabled?: boolean;
  project?: { name: string };
  trusted: boolean;
  /** Flat settings as read from the project's configuration files. */
  config?: Record<string, unknown>;
  configError?: string;
  state?: ApplicationState;
  icon?: string;
  /** Program icons of running companion processes, by configured exe name. */
  companionIcons?: Record<string, string | undefined>;
  /** The last run's totals, left out once the user has dismissed them. */
  lastRun?: { passed: number; failed: number; at: number; report?: string };
}

const MODES: Record<
  string,
  { title: string; codicon: string; description: string }
> = {
  attach: {
    title: "Attach",
    codicon: "link",
    description:
      "Use the app that is already running. WinTestKit never starts or closes it.",
  },
  "per-test": {
    title: "Launch for tests",
    codicon: "rocket",
    description:
      "Start a fresh app for every test and close it afterwards. A copy that is already running is used, or closed first when Close running copy before launch is on.",
  },
};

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
    const pids = state?.running
      ? (state.companions?.find((entry) => sameName(entry.process, name))?.pids ?? [])
      : [];
    const status = !state?.running ? "" : pids.length ? processIds(pids) : "Not running";
    return {
      process: name,
      title: path.win32.basename(name).replace(/\.exe$/i, ""),
      status,
      running: pids.length > 0,
      icon: pids.length ? icons[name] : undefined,
      tooltip:
        `${name} belongs to ${appTitle}: Spy shows and picks its windows along with ` +
        `${appTitle}, and closing ${appTitle} closes it too.\nClick to change the companion processes.`,
    };
  });
}

/** One short phrase for where a launch is, shown under the clicked button's title. */
function startingStatus(stage?: "process" | "window"): string {
  if (stage === "window") return "Waiting for window";
  if (stage === "process") return "Waiting for app";
  return "Starting process";
}

/** The sidebar's message box for a setup problem: its message, its buttons, and its details in a fold. */
function problemMessage(problem: SetupProblem): NonNullable<TestAppModel["message"]> {
  const actions = problem.actions.map((action) => ({ id: action.command, label: action.label }));
  return { tone: problem.tone === "warn" ? "warn" : "error", text: problem.message, actions, details: problem.details };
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

export function buildTestAppModel(input: TestAppInput): TestAppModel {
  if (input.enabled === false)
    return {
      kind: "disabled",
      status: { label: "Off", tone: "idle" },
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
  if (input.blocker && !input.tour)
    return {
      kind: "blocked",
      status: { label: "Setup needed", tone: "warn" },
      message: input.setupProblem && problemMessage(input.setupProblem),
      tiles: [
        interpreterTile(input.interpreter, input.pythonIcon),
        {
          id: "resumeSetup",
          title: "Resume setup",
          subtitle: input.blocker.title + " needs attention",
          codicon: "checklist",
          tone: "warn",
          tooltip: input.blocker.detail,
        },
        { id: "saveDiagnostics", title: "Save diagnostics", codicon: "save", tone: "link", tooltip: "Review and save local diagnostics" },
      ],
    };
  const model = buildModel(input);
  if (input.tour) {
    model.tour = input.initializing ? initializing(input.tour) : input.tour;
    if (input.tour.step !== "package")
      model.tiles = model.tiles.map((tile) => tile.strip ? {
        ...tile, strip: { ...tile.strip, action: undefined, source: undefined },
      } : tile);
  }
  else if (input.resumable)
    model.resume = {
      tone: "warn",
      text: "Setup is not finished.",
      action: { id: "resumeSetup", label: "Resume setup" },
      icon: "checklist",
    };
  if (model.kind === "app" && input.lastRun)
    model.lastRun = {
      passed: input.lastRun.passed,
      failed: input.lastRun.failed,
      at: input.lastRun.at,
      report: !!input.lastRun.report,
      open: "openReport",
      dismiss: "dismissRun",
    };
  return model;
}

function buildModel(input: TestAppInput): TestAppModel {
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
  const file =
    typeof config["app.path"] === "string" && config["app.path"].trim() && !isStarterAppPath(config["app.path"])
      ? config["app.path"]
      : undefined;
  const processName =
    typeof config["app.process"] === "string" && config["app.process"].trim()
      ? config["app.process"]
      : undefined;
  const target = file || processName;
  const launchable = !!file;
  const modeId = launchModeId(config.launch);
  const mode = MODES[modeId] ?? {
    title: modeId,
    codicon: "history",
    description: modeId,
  };
  const state = input.state;
  const pids = state?.running ? state.pids : undefined;

  const appTitle = (path.win32.basename(target ?? "") || "Test Target").replace(/\.exe$/i, "");
  const companionNames = companionList(config["app.companions"]);
  const appTile: Tile = target
    ? {
        id: "app",
        title: appTitle,
        subtitle: pids?.length ? processIds(pids) : undefined,
        ...(companionNames.length
          ? { companions: companionRows(companionNames, appTitle, state, input.companionIcons) }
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
    title: mode.title,
    codicon: mode.codicon,
    tone: "link",
    chevron: true,
    trailing: "list-selection",
    tooltip: mode.description + "\nChoose how the app is started",
  };
  const tiles: Tile[] = [interpreterTile(input.interpreter, input.pythonIcon), appTile, modeTile];
  const model: TestAppModel = {
    kind: "app",
    status: { label: "Checking…", tone: "idle" },
    tiles,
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
    if (action === "launch") tiles.push(busy("launch"));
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
    tiles.push({
      id: "launch",
      title: "Launch",
      codicon: "debug-start",
      tone: "launch",
      disabled: true,
    });
    return model;
  }

  if (state.error) {
    model.status = { label: "Status unavailable", tone: "error" };
    model.message = input.setupProblem
      ? problemMessage(input.setupProblem)
      : { tone: "error", text: state.error, action: { id: "output", label: "Show output" } };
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
    if (launchable)
      tiles.push({
        id: "restart",
        title: "Restart",
        codicon: "debug-restart",
        tone: "launch",
      });
    tiles.push({
      id: "close",
      title: "Close",
      codicon: "debug-stop",
      tone: "stop",
    });
    return model;
  }

  if (state.failure) {
    model.status = { label: "Failed", tone: "error" };
    const verb =
      state.failure.action === "close"
        ? "Closing the app failed"
        : "The app did not start";
    model.message = {
      tone: "error",
      text: verb + ": " + state.failure.message,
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

  if (launchable) {
    model.status = { label: "Stopped", tone: "idle" };
    tiles.push({
      id: "launch",
      title: "Launch",
      codicon: "debug-start",
      tone: "launch",
      disabled: !target,
    });
  } else {
    const spawning = modeId !== "attach";
    model.status = {
      label: spawning ? "Needs an executable" : "Waiting for the app",
      tone: "warn",
    };
    if (target)
      model.message = {
        tone: "warn",
        text: spawning
          ? "Launch for tests starts the app, so it needs an executable. Choose one with the application tile, or switch the mode to Attach."
          : "WinTestKit attaches to " +
            (processName ?? "the app") +
            " but never starts it. Start the app yourself, or choose an executable to launch.",
      };
    tiles.push({
      id: "refresh",
      title: "Check again",
      codicon: "refresh",
      tone: "launch",
      disabled: !target,
    });
  }
  if (state.attachFailure && modeId === "attach") {
    const name = processName ?? "the app";
    model.status = { label: "Tests need the app running", tone: "error" };
    Object.assign(modeTile, {
      title: "Attach",
      subtitle: "App wasn't running",
      codicon: "warning",
      tone: "stop",
      alert: true,
      tooltip:
        "The last test run failed: the launch mode is Attach, so WinTestKit did not start " +
        name +
        " and it wasn't running.\nClick to change the launch mode.",
    });
    model.message = {
      tone: "error",
      text:
        "The last test run failed because " +
        name +
        " wasn't running. Attach mode never starts the app: start it yourself, or change the launch mode to Launch for tests.",
      action: { id: "mode", label: "Change launch mode" },
      icon: "warning",
      dismiss: "dismiss",
    };
    model.badge =
      "The last test run failed: " + name + " wasn't running in Attach mode.";
  }
  return model;
}
