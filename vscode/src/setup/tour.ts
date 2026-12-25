import { blockedText, sentence } from "./administrator";
import { setupProblem, type SetupProblem } from "./problem";
import { blockingStep, type Health, type StepId, type StepView } from "./health";

/** The checklist, in order. `mode` is a choice, not a check; the rest follow the health checks. */
export const SETUP_STEPS = [
  "interpreter",
  "package",
  "machine",
  "project",
  "app",
  "mode",
  "launch",
] as const;
export type SetupStep = (typeof SETUP_STEPS)[number];

/** What the optional Spy tour covers. */
export const EXTRA_STEPS = [
  "spy", "spyPick", "spyBrowse", "spySelection", "spyDefinitions", "spyLocators", "spyProperties", "test",
] as const;
export type ExtraStep = (typeof EXTRA_STEPS)[number];
export type SpyTourTarget = "pick" | "tree-pane" | "selection-summary" | "details" | "properties-pane" | "locator-panel" | "definitions-group";

/** `complete` is the checklist with every step done. */
export type TourStep = SetupStep | "complete" | ExtraStep;

export const TOUR_ACTIONS = [
  "back",
  "next",
  "close",
  "disable",
  "skip",
  "pickInterpreter",
  "installPackage",
  "createVenv",
  "recheck",
  "showDetails",
  "initProject",
  "browseApp",
  "pickRunningApp",
  "confirmMode",
  "modePerTest",
  "modeAttach",
  "launch",
  "finish",
  "inspectApp",
  "openTests",
  "openSpy",
] as const;
export type TourAction = (typeof TOUR_ACTIONS)[number];

/** A part of the sidebar the tour can point at. */
export type TourArea = "spy";

export interface TourButton {
  id: TourAction;
  label: string;
  primary?: boolean;
  disabled?: boolean;
  busy?: boolean;
}

/** One line of the checklist: a tick and its short value, or, for the first step not done, its explanation and buttons. */
export interface ChecklistRow {
  step: SetupStep;
  label: string;
  /** `open` is the first step not done; the steps after it wait. */
  state: "done" | "open" | "waiting";
  /** The open step worked before and stopped. */
  attention?: boolean;
  /** Done: what was found, in a few words. */
  value?: string;
  /** Open: one or two plain sentences. */
  title?: string;
  text?: string;
  /** Open: muted line under the sentence, such as where a setting comes from. */
  note?: string;
  /** Open: the setup problem's buttons (the first is the repair) and its technical lines. */
  problem?: { actions: { id: SetupProblem["actions"][number]["command"]; label: string }[]; details: string[] };
  /** Open: technical lines in a Details fold, when there is no setup problem. */
  details?: string[];
  /** Open: what the user can press. */
  buttons: TourButton[];
}

export interface Checklist {
  title: string;
  done: number;
  total: number;
  rows: ChecklistRow[];
  /** A muted line under the rows. */
  note?: string;
}

export interface TourView {
  step: TourStep;
  /** `setup` is the checklist, `extras` is the Spy tour. */
  phase: "setup" | "extras";
  kind: "todo" | "attention" | "done";
  /** "Step 2 of 8" in the Spy tour. */
  progress?: { index: number; total: number };
  title: string;
  text: string;
  /** The setup checklist; the Spy tour has none. */
  checklist?: Checklist;
  /** The areas that stay lit; everything else is dulled. */
  lit: TourArea[];
  /** The whole Test Target panel is the subject, so nothing in it is lit. */
  panel: boolean;
  buttons: TourButton[];
  canBack: boolean;
  canNext: boolean;
  spyTarget?: SpyTourTarget;
}

export interface TourContext {
  health: Health;
  views: Record<StepId, StepView>;
  /** The user has confirmed or changed how the app is launched. */
  modeConfirmed: boolean;
  /** The first setup was finished or skipped; from then on problems show in the sidebar's box, not the checklist. */
  completed: boolean;
  /** The user opened the checklist again (Open Setup Guide) after the first setup. */
  reopened?: boolean;
  /** Where the Spy tour is, once the user started it. */
  extra?: ExtraStep;
  closed: boolean;
  installing: boolean;
  /** The package was just installed and the checks have not looked at it yet. */
  checkingInstall?: boolean;
  /** `attach` never starts the application itself. */
  launchMode: string;
  /** The file that sets the launch mode, when one does. */
  launchFile?: string;
  /** The application, as it is called everywhere (the process name or exe name). */
  appName: string;
  pythonName?: string;
  pythonVersion?: string;
  /** The application ran at some point, so a closed application is not a step left to do. */
  launchedBefore: boolean;
  /** Why the package could not be installed, from the last attempt. */
  installError?: string;
  /** The .venv for this project is being created, or that is what failed. */
  creatingVenv?: boolean;
}

const LABELS: Record<SetupStep, string> = {
  interpreter: "Python",
  package: "WinTestKit",
  machine: "This machine can run UI tests",
  project: "Project",
  app: "Application",
  mode: "Testing tab runs",
  launch: "First launch",
};

const stateOf = (ctx: TourContext, step: SetupStep): StepView =>
  step === "mode" ? (ctx.modeConfirmed ? "ok" : "todo") : ctx.views[step];

/** A step is done when its check passes; an application that ran once and was closed is still a first launch done. */
const isDone = (ctx: TourContext, step: SetupStep): boolean =>
  stateOf(ctx, step) === "ok" || (step === "launch" && ctx.launchedBefore && ctx.views.launch !== "attention");

/**
 * The first step not done. After setup only a step that stopped working counts, or the step WinTestKit
 * cannot work without: a checklist skipped before that step was ever done would otherwise leave the
 * sidebar blocked with nothing for **Resume setup** to open.
 */
export function firstOpenStep(ctx: TourContext): SetupStep | undefined {
  if (!ctx.completed) return SETUP_STEPS.find((step) => !isDone(ctx, step));
  const blocker = blockingStep(ctx.health);
  return SETUP_STEPS.find(
    (step) => step !== "mode" && (stateOf(ctx, step) === "attention" || step === blocker),
  );
}

/**
 * The checklist is the first setup only. After it was finished or skipped it shows again only when the user
 * opens it (Open Setup Guide), and then it walks every step that is not done, like the first time.
 */
export function planTour(ctx: TourContext): TourView | undefined {
  if (ctx.closed) return undefined;
  if (ctx.extra) return extraView(ctx.extra);
  if (ctx.completed && !ctx.reopened) return undefined;
  ctx = { ...ctx, completed: false };
  const open = firstOpenStep(ctx);
  const rows = SETUP_STEPS.map((step) => row(ctx, step, open));
  const done = rows.filter((entry) => entry.state === "done").length;
  const openRow = rows.find((entry) => entry.state === "open");
  return {
    step: open ?? "complete",
    phase: "setup",
    kind: openRow?.attention ? "attention" : open ? "todo" : "done",
    title: "Set up WinTestKit",
    text: openRow?.text ?? rows[rows.length - 1].text ?? "",
    checklist: {
      title: "Set up WinTestKit",
      done: open ? done : SETUP_STEPS.length,
      total: SETUP_STEPS.length,
      rows,
      ...(open && ctx.health.launch.state !== "ok" ? { note: "Nothing runs until you launch." } : {}),
    },
    lit: [],
    panel: false,
    buttons: [],
    canBack: false,
    canNext: false,
  };
}

/** A button of the setup box: a setup problem's button runs as a tile does, a checklist step's button as the checklist does. */
export interface IssueAction {
  id: SetupProblem["actions"][number]["command"] | TourAction;
  label: string;
  /** Sent as a checklist action rather than a tile. */
  tour?: boolean;
  disabled?: boolean;
  busy?: boolean;
}

/** What is wrong after the first setup, as the sidebar's box shows it: the same words and buttons as the checklist step. */
export interface SetupIssue {
  step: SetupStep;
  tone: "warn" | "error";
  text: string;
  actions: IssueAction[];
  details: string[];
}

/** The steps whose fix is on a tile: the Python tile (and its package strip) or the app tile. */
const TILE_FIXES: ReadonlySet<SetupStep> = new Set<SetupStep>(["interpreter", "package", "app"]);

/**
 * The one problem to show in the sidebar's box when the checklist is not on screen: the first step that
 * stopped working, or that WinTestKit cannot work without. The last one, an app that runs as administrator,
 * is not among them: the sidebar has it from the app's own status, which changes as soon as the app closes.
 */
export function setupIssue(ctx: TourContext): SetupIssue | undefined {
  const step = firstOpenStep({ ...ctx, completed: true });
  if (!step || step === "launch") return undefined;
  const body = openBody(ctx, step);
  const problem = (step === "interpreter" || step === "package") && !ctx.installing && !ctx.checkingInstall && !ctx.installError
    ? setupProblem(ctx.health, ctx.pythonName)
    : undefined;
  // Python, package and app problems are fixed on their own tile: the box only explains them.
  const actions: IssueAction[] = TILE_FIXES.has(step)
    ? []
    : body.problem
      ? body.problem.actions.map((action) => ({ id: action.id, label: action.label }))
      : body.buttons.map((button) => ({ id: button.id, label: button.label, tour: true, disabled: button.disabled, busy: button.busy }));
  return {
    step,
    tone: problem ? problem.tone : body.attention ? "error" : "warn",
    text: body.text ?? "",
    actions,
    details: body.problem?.details ?? body.details ?? [],
  };
}


function row(ctx: TourContext, step: SetupStep, open: SetupStep | undefined): ChecklistRow {
  const base = { step, label: LABELS[step] };
  if (step === open) return { ...base, state: "open", ...openBody(ctx, step) };
  // With nothing open, the last row is where the checklist ends.
  if (!open && step === "launch") return { ...base, label: "You're set up", state: "done", value: `${SETUP_STEPS.length} of ${SETUP_STEPS.length}`, ...ready(ctx) };
  if (isDone(ctx, step)) return { ...base, state: "done", value: doneValue(ctx, step), buttons: [] };
  return { ...base, state: "waiting", buttons: [] };
}

function doneValue(ctx: TourContext, step: SetupStep): string | undefined {
  const h = ctx.health;
  switch (step) {
    case "interpreter":
      return [ctx.pythonName, ctx.pythonVersion].filter(Boolean).join(" \u00b7 ") || undefined;
    case "package":
      return h.package.version;
    case "project":
      return h.project.detail;
    case "app":
      return ctx.appName;
    case "mode":
      return ctx.launchMode === "attach" ? "Use the running app" : "Start a fresh copy for each test";
    case "launch":
      return h.launch.state === "ok" ? "Running" : "Not running now";
    default:
      return undefined;
  }
}

type Body = Pick<ChecklistRow, "attention" | "title" | "text" | "note" | "problem" | "details" | "buttons">;

/** What the checklist's problem card carries of a setup problem: its buttons and its technical lines. */
function problemBody(problem: SetupProblem): Body {
  return {
    title: problem.cardTitle,
    text: problem.message,
    problem: {
      actions: problem.actions.map((action) => ({ id: action.command, label: action.label })),
      details: problem.details,
    },
    buttons: [],
  };
}

function openBody(ctx: TourContext, step: SetupStep): Body {
  const h = ctx.health;
  const state = stateOf(ctx, step);
  const attention = state === "attention";
  const name = ctx.appName;
  const problem = setupProblem(h, ctx.pythonName);
  switch (step) {
    case "interpreter":
      return {
        ...(problem
          ? problemBody(problem)
          : { text: "Which Python should run your tests?", buttons: [{ id: "pickInterpreter", label: "Choose Python", primary: true }] }),
        attention,
      };
    case "package":
      if (ctx.installing && ctx.creatingVenv)
        return { text: "The project's .venv is being created. WinTestKit is installed into it next.", buttons: [{ id: "createVenv", label: "Creating .venv\u2026", primary: true, disabled: true, busy: true }] };
      if (ctx.installing)
        return { text: "WinTestKit is being installed. This can take a minute.", buttons: [{ id: "installPackage", label: "Installing\u2026", primary: true, disabled: true, busy: true }] };
      if (ctx.checkingInstall)
        return { text: "WinTestKit is installed. Checking that it works\u2026", buttons: [{ id: "installPackage", label: "Checking\u2026", primary: true, disabled: true, busy: true }] };
      if (ctx.installError)
        return {
          attention: true,
          text: ctx.creatingVenv
            ? "The .venv couldn't be created. Try again, or choose another Python."
            : "WinTestKit couldn't be installed. Try again, or choose another Python.",
          details: [ctx.installError],
          buttons: [
            { id: ctx.creatingVenv ? "createVenv" : "installPackage", label: "Try again", primary: true },
            { id: "pickInterpreter", label: "Choose Python" },
          ],
        };
      return {
        ...(problem
          ? problemBody(problem)
          : { text: "Install WinTestKit in the selected Python.", buttons: [{ id: "installPackage" as const, label: "Install WinTestKit", primary: true }] }),
        attention,
      };
    case "machine":
      return attention
        ? {
            attention: true,
            text: "A check on this machine failed. See what it found, fix it, then check again.",
            details: [h.machine.detail],
            buttons: [
              { id: "showDetails", label: "See what failed", primary: true },
              { id: "recheck", label: "Check again" },
            ],
          }
        : {
            text: "WinTestKit is checking that this machine has an unlocked, interactive Windows desktop.",
            details: [h.machine.detail],
            buttons: [{ id: "recheck", label: "Check again", primary: true }],
          };
    case "project":
      return {
        attention,
        text: attention
          ? "This folder's WinTestKit files are gone. Create them again; nothing that exists is overwritten."
          : "Create the test project: pages, flows and a smoke test. Nothing that exists is overwritten.",
        details: attention ? [h.project.detail] : undefined,
        buttons: [{ id: "initProject", label: "Initialize project", primary: true }],
      };
    case "app": {
      // Only a chosen app can be missing. Without one the step asks, also when there was one before.
      const missing = h.app.state === "broken";
      return {
        attention: missing,
        text: missing ? "The app chosen for this project can't be found. Choose it again." : "Which app do your tests drive?",
        details: missing ? [h.app.detail] : undefined,
        buttons: [
          { id: "browseApp", label: "Browse for .exe", primary: true },
          { id: "pickRunningApp", label: "Pick a running app" },
        ],
      };
    }
    case "mode": {
      const attach = ctx.launchMode === "attach";
      return {
        text: `Testing tab runs: ${attach ? "Use the running app" : "Start a fresh copy for each test"}`,
        buttons: [
          { id: "confirmMode", label: "Continue", primary: true },
          attach
            ? { id: "modePerTest", label: "Start a fresh copy instead" }
            : { id: "modeAttach", label: "Use the running app instead" },
        ],
      };
    }
    case "launch":
      return attention
        ? {
            attention: true,
            text: blockedText(name),
            details: [h.launch.detail],
            buttons: [{ id: "recheck", label: "Check again", primary: true }],
          }
        : ctx.launchMode === "attach"
          ? { text: `Start ${name} yourself. WinTestKit will notice it.`, buttons: [{ id: "recheck", label: "Check again", primary: true }] }
          : { text: `Launch ${name} once to check that WinTestKit can see it.`, buttons: [{ id: "launch", label: `Launch ${name}`, primary: true }] };
  }
}

/** The last row once every step is done. */
function ready(ctx: TourContext): Pick<ChecklistRow, "text" | "buttons"> {
  const running = ctx.health.launch.state === "ok";
  return {
    text: running ? `${sentence(ctx.appName)} is running. What next?` : `${sentence(ctx.appName)} isn't running yet.`,
    buttons: [
      { id: "inspectApp", label: "Inspect the app", primary: true },
      { id: "openTests", label: "Open tests" },
      { id: "close", label: "Hide guide" },
    ],
  };
}

function extraView(extra: ExtraStep): TourView {
  const index = EXTRA_STEPS.indexOf(extra);
  const content: Record<ExtraStep, { title: string; text: string; spyTarget?: SpyTourTarget }> = {
    spy: {
      title: "Meet Spy",
      text: "Spy shows the controls of your application, their properties, and the locators your tests can use for them. This tour only shows you around: the buttons of Spy work again when you finish or close it.",
    },
    spyPick: {
      title: "Pick a control",
      text: "Pick element takes a control straight from the application: Ctrl+Click selects it there, and Spy shows it in the tree. Esc stops picking.\n\nThe two buttons beside it read the tree again and fold all of it.",
      spyTarget: "pick",
    },
    spyBrowse: {
      title: "Explore Objects",
      text: "The tree holds every window of the application and the controls inside it. Selecting an object shows its properties. The filter searches the objects read so far.",
      spyTarget: "tree-pane",
    },
    spySelection: {
      title: "Confirm your selection",
      text: "The name and type of the selected object are shown here. Highlight outlines it in the application, so you can see that it is the right one.",
      spyTarget: "selection-summary",
    },
    spyProperties: {
      title: "Inspect Properties",
      text: "The Properties view follows your selection in the right sidebar, with its preview, properties, fields and methods. While it is open, Spy shows only the tree. When it is closed, Open Properties in Spy opens it again.",
      spyTarget: "properties-pane",
    },
    spyDefinitions: {
      title: "Find existing definitions",
      text: "Defined in pages lists where your pages already define the selected control, so you don't define it twice. In the tree such a control has the Python logo beside it; point at the logo to see the definition's name.",
      spyTarget: "definitions-group",
    },
    spyLocators: {
      title: "Create a locator",
      text: "The suggested locator is the Python code that finds the selected control, and Spy says whether it finds only that one. Copy locator copies it, and Add to page writes it into one of your pages.",
      spyTarget: "locator-panel",
    },
    test: {
      title: "Run your tests",
      text: "Your tests are listed in the Testing tab ($(beaker)) in the Activity Bar, and the play button beside a test runs it. Test Target in the WinTestKit sidebar then shows the result, with a link to the report.",
    },
  };
  return {
    ...content[extra],
    step: extra,
    phase: "extras",
    kind: "todo",
    progress: { index: index + 1, total: EXTRA_STEPS.length },
    lit: ["spy"],
    panel: false,
    buttons: index === EXTRA_STEPS.length - 1
      ? [{ id: "finish", label: "Finish", primary: true }]
      : [{ id: "next", label: "Next", primary: true }],
    canBack: true,
    canNext: false,
  };
}
