import { execFile } from "node:child_process";
import { existsSync } from "node:fs";
import * as vscode from "vscode";
import { friendlyApp } from "../appName";
import type { Enablement } from "../enablement";
import { currentProject, type Projects } from "../projects";
import {
  checkWintestkit,
  describeInterpreter,
  getInterpreter,
  onDidChangeInterpreter,
} from "../python";
import type { Project } from "../server/serverManager";
import { openConfigurationProblem, readConfigurationState, type ConfigurationProblem } from "../settings/files";
import { effectiveRunMode, onDidChangeRunMode } from "../testing/runMode";
import type { StatusBar } from "../statusBar";
import {
  blockingStep,
  gatherHealth,
  parseDoctor,
  STEPS,
  type DoctorCheck,
  type Health,
  type HealthProbes,
  type StepId,
  type StepView,
} from "./health";
import type { PackageInstaller } from "./install";
import { configurationSetupProblem, setupProblem, type SetupProblem as PythonProblem } from "./problem";
import { openNotice, problemNotices, runSetupAction, type Notice } from "./problemNotice";
import {
  EXTRA_STEPS,
  planTour,
  setupIssue,
  type ExtraStep,
  type SetupIssue,
  type TourContext,
  type TourView,
} from "./tour";
import { SetupTracker, type SetupProblem } from "./tracker";

const PASSED_KEY = "wintestkit.setup.passed";
const COMPLETED_KEY = "wintestkit.tour.completed";
const MODE_KEY = "wintestkit.tour.modeConfirmed";
const CURSOR_KEY = "wintestkit.tour.cursor";

function runDoctor(python: string, root: string): Promise<DoctorCheck[] | undefined> {
  return new Promise((resolve) => {
    execFile(
      python,
      ["-m", "wintestkit", "--root", root, "doctor", "--json"],
      {
        timeout: 30000,
        windowsHide: true,
        env: { ...process.env, PYTHONIOENCODING: "utf-8" },
      },
      // Doctor exits non-zero when a check fails but still prints every check.
      (_error, stdout) => resolve(parseDoctor(String(stdout ?? ""))),
    );
  });
}

/**
 * Keeps the setup guide honest. It re-runs the checks behind each setup step when something relevant
 * changes, and decides what the guided tour in the sidebar shows: the next step on a first run, or the
 * step that stopped working later.
 */
export class SetupMonitor implements vscode.Disposable {
  private readonly tracker: SetupTracker;
  private readonly changed = new vscode.EventEmitter<void>();
  readonly onDidChange = this.changed.event;
  private readonly subscriptions: vscode.Disposable[] = [];
  private current?: Health;
  private views?: Record<StepId, StepView>;
  private config: Record<string, unknown> = {};
  private configUnavailable = false;
  configurationProblem?: ConfigurationProblem;
  private pythonName?: string;
  private pythonVersion?: string;
  private checking?: Promise<void>;
  private checkAgain = false;
  private timer?: ReturnType<typeof setTimeout>;
  private appRunning = false;
  private disposed = false;
  private completed: boolean;
  private modeConfirmed: boolean;
  private closed = false;
  /** The user opened the checklist again after the first setup; until it is closed it shows every step not done. */
  private reopened = false;
  private extra?: ExtraStep;
  /** The pop-up about a step that stopped working; it closes when the step works again. */
  private announced?: { step: StepId; notice: Notice };
  constructor(
    private readonly projects: Projects,
    private readonly status: StatusBar,
    private readonly state: vscode.Memento,
    private readonly log: vscode.LogOutputChannel,
    private readonly enablement: Enablement,
    readonly installer: PackageInstaller,
    /** The wintestkit package version this extension was built for. */
    readonly requiredVersion: string | undefined,
  ) {
    this.tracker = new SetupTracker(state.get<StepId[]>(PASSED_KEY, []));
    this.completed = state.get<boolean>(COMPLETED_KEY, false);
    this.modeConfirmed = state.get<boolean>(MODE_KEY, false);
    // The Spy tour comes back paused after a reload, never in the middle of a step.
    if (EXTRA_STEPS.includes(state.get<string>(CURSOR_KEY) as ExtraStep)) {
      this.extra = EXTRA_STEPS[0];
      this.closed = true;
    }
    this.subscriptions.push(
      enablement.onDidChange(() => this.schedule(0)),
      projects.onDidChange(() => this.schedule()),
      onDidChangeRunMode(() => this.changed.fire()),
      installer.onDidChange(() => this.changed.fire()),
      vscode.workspace.onDidSaveTextDocument((document) => {
        if (/wintestkit(?:\.local)?\.yaml$/i.test(document.uri.fsPath)) {
          this.schedule(0);
          void this.status.refresh();
        }
      }),
      status.onDidChangeApplication(() => {
        const running = !!this.project() && !!status.applicationState(this.project()!)?.running;
        if (running !== this.appRunning) this.schedule();
        // Nothing is wrong with an app that has closed. The check that finds this out takes some seconds.
        if (!running && this.announced?.step === "launch") this.closeAnnouncement();
      }),
      vscode.workspace.onDidChangeConfiguration((event) => {
        if (event.affectsConfiguration("wintestkit")) this.schedule();
      }),
    );
    void onDidChangeInterpreter(() => this.schedule())
      .then((subscription) => {
        if (this.disposed) subscription.dispose();
        else this.subscriptions.push(subscription);
      })
      .catch((error) => log.warn(`Cannot watch the Python interpreter: ${String(error)}`));
    this.schedule(0);
  }

  get interpreterName(): string | undefined { return this.pythonName; }
  /** What is wrong with the selected Python or its WinTestKit package, worded once for every place that shows it. */
  get problem(): PythonProblem | undefined { return this.current && setupProblem(this.current, this.pythonName); }

  get health(): Health | undefined {
    return this.current;
  }
  /** The first step WinTestKit cannot work without, while it is not done. */
  get blocker(): { step: StepId; title: string; detail: string } | undefined {
    const health = this.current;
    const step = health && blockingStep(health);
    if (!step || !health) return undefined;
    // The Python steps say what is wrong in plain words; the other steps keep their own detail.
    const plain = step === "interpreter" || step === "package" ? this.problem?.message : undefined;
    return { step, title: STEPS[step].title, detail: plain ?? health[step].detail };
  }

  private context(): TourContext | undefined {
    if (!this.current || !this.views) return undefined;
    return {
      health: this.current,
      views: this.views,
      modeConfirmed: this.modeConfirmed,
      completed: this.completed,
      reopened: this.reopened,
      extra: this.extra,
      closed: this.closed,
      installing: this.installer.busy,
      checkingInstall: this.installer.checking,
      installError: this.installer.error,
      creatingVenv: this.installer.creatingVenv,
      launchMode: this.project() ? effectiveRunMode(this.project()!.root, this.config.launch) : "per-test",
      appName: friendlyApp(this.config),
      pythonName: this.pythonName,
      pythonVersion: this.pythonVersion,
      launchedBefore: this.tracker.passedSteps().includes("launch"),
    };
  }
  /** What the guided tour shows now, if anything. */
  get tour(): TourView | undefined {
    const context = this.context();
    return context && this.enablement.enabled ? planTour(context) : undefined;
  }
  /** What the sidebar's setup box shows while the checklist is not on screen. */
  get issue(): SetupIssue | undefined {
    const context = this.context();
    return context && this.enablement.enabled && !this.tour?.checklist ? setupIssue(context) : undefined;
  }

  private project(): Project | undefined {
    return currentProject(this.projects);
  }

  private schedule(delay = 800): void {
    if (this.disposed) return;
    clearTimeout(this.timer);
    this.timer = setTimeout(() => {
      void this.check();
    }, delay);
  }

  private probes(): HealthProbes {
    const project = this.project();
    const folder = project?.root ?? vscode.workspace.workspaceFolders?.[0]?.uri;
    const root = project?.root.fsPath ?? folder?.fsPath ?? "";
    return {
      interpreter: async () => (folder ? getInterpreter(folder) : undefined),
      interpreterExists: (python) => existsSync(python),
      packageInfo: (python) => checkWintestkit(python),
      doctor: (python) => runDoctor(python, root),
      project: async () => {
        if (!project) {
          this.configUnavailable = false;
          this.configurationProblem = undefined;
          return undefined;
        }
        const result = await readConfigurationState(project.root);
        this.configUnavailable = result.state === "invalid";
        this.configurationProblem = result.state === "invalid" ? result.problem : undefined;
        const config = result.state === "valid" ? result.config : undefined;
        this.config = config ?? {};
        return { name: project.name, config };
      },
      appRunning: () => !!project && !!this.status.applicationState(project)?.running,
    };
  }

  /** Runs the checks now; a request that arrives while one is running makes it run once more. */
  check(): Promise<void> {
    if (this.checking) {
      this.checkAgain = true;
      return this.checking;
    }
    this.checking = this.run().finally(() => {
      this.checking = undefined;
      if (this.checkAgain && !this.disposed) {
        this.checkAgain = false;
        this.schedule(0);
      }
    });
    return this.checking;
  }

  /** Runs the checks from the start, after one that is running now: that one may have looked too early. */
  async checkAgainNow(): Promise<void> {
    await this.checking;
    await this.check();
  }

  private async run(): Promise<void> {
    // Until the user enables WinTestKit for this workspace nothing is checked and nothing is shown.
    if (!this.enablement.enabled) {
      this.current = undefined;
      this.views = undefined;
      this.configurationProblem = undefined;
      this.configUnavailable = false;
      this.status.setSetupProblem?.(undefined);
      this.closeAnnouncement();
      await this.publishBlocked();
      this.changed.fire();
      return;
    }
    // The projects are found a moment after start-up. Checking before then would see "no project",
    // and a project that was set up before would flash as needing attention; projects.onDidChange
    // schedules the check once they are known.
    if (!this.projects.loaded) return;
    try {
      const project = this.project();
      this.appRunning = !!project && !!this.status.applicationState(project)?.running;
      const [health, python] = await Promise.all([gatherHealth(this.probes()), this.describePython()]);
      if (this.disposed) return;
      if (python?.shared) health.interpreter.shared = ["Python", python.version?.split(".").slice(0, 2).join(".")].filter(Boolean).join(" ");
      this.current = health;
      const { announce, passedChanged } = this.tracker.update(health);
      if (passedChanged) void this.state.update(PASSED_KEY, this.tracker.passedSteps())
        .then(undefined, (error) => this.log.warn(`Cannot save setup checks: ${String(error)}`));
      this.views = this.tracker.views(health);
      this.pythonName = python?.name;
      this.pythonVersion = python?.version;
      this.status.setSetupProblem?.(this.configurationProblem ? configurationSetupProblem(this.configurationProblem) : this.problem);
      await this.publishBlocked();
      this.changed.fire();
      if (project) this.notify(project);
      if (this.announced && this.views[this.announced.step] !== "attention") this.closeAnnouncement();
      // The Python steps are worded and announced by the setup problem, once per problem.
      const pythonStep = announce?.step === "interpreter" || announce?.step === "package";
      if (announce && !pythonStep && !this.tour && !this.configUnavailable) this.announce(announce);
    } catch (error) {
      this.log.warn(`Setup check failed: ${String(error)}`);
    }
  }

  /** One pop-up for the problem in front of the user, until it is solved. */
  private notify(project: Project): void {
    const settings = this.configurationProblem;
    const views = this.views;
    const attention = !!views && (views.interpreter === "attention" || views.package === "attention");
    const target = settings ? configurationSetupProblem(settings) : attention ? this.problem : undefined;
    if (!target) return void problemNotices.clear(project.root, "setup");
    if (!settings && this.tour) return;
    const opened = problemNotices.show(project.root, target, "setup", this.log, (action, root) =>
      action.command === "fixConfiguration" && settings ? openConfigurationProblem(root, settings) : runSetupAction(action, root));
    if (opened) this.log.warn(`${target.title}: ${target.message}`);
  }

  private async describePython(): Promise<{ name: string; version?: string; shared?: boolean } | undefined> {
    const folder = this.project()?.root ?? vscode.workspace.workspaceFolders?.[0]?.uri;
    try {
      return folder ? await describeInterpreter(folder) : undefined;
    } catch {
      return undefined;
    }
  }

  private async markCompleted(): Promise<void> {
    this.completed = true;
    this.reopened = false;
    this.modeConfirmed = true;
    this.extra = undefined;
    this.touch();
    await Promise.all([
      this.state.update(COMPLETED_KEY, true),
      this.state.update(MODE_KEY, true),
      this.state.update(CURSOR_KEY, undefined),
    ]);
  }

  /** Hides the other views while WinTestKit is not set up enough to work and the guide is closed. */
  private publishBlocked(): Thenable<unknown> {
    return vscode.commands.executeCommand(
      "setContext",
      "wintestkit.setupBlocked",
      !!this.blocker && !this.tour,
    );
  }

  private announce(problem: SetupProblem): void {
    const nextSteps: Record<StepId, string> = {
      interpreter: "Select a Python interpreter.",
      package: "Install wintestkit in the selected Python environment.",
      machine: "Open WinTestKit for the next step.",
      project: "Open or initialize a WinTestKit project.",
      app: "Choose the application to test.",
      launch: "Start the application and try again.",
    };
    const detail = problem.detail.trim();
    const message = /[.!?]\s+\S/.test(detail)
      ? detail
      : `${detail.replace(/[.!?]?$/, ".")} ${nextSteps[problem.step]}`;
    this.closeAnnouncement();
    const notice = openNotice(message, ["Open WinTestKit", "Save diagnostics"], (choice) => {
      const done = choice === "Save diagnostics" ? vscode.commands.executeCommand("wintestkit.saveDiagnostics") : this.reveal();
      void Promise.resolve(done).catch((error) => this.log.error(String(error)));
    });
    this.announced = { step: problem.step, notice };
  }

  /** The user agreed to start the app as administrator after reading what won't work then. */
  administratorAccepted(): void {
    this.tracker.told("launch");
  }

  private closeAnnouncement(): void {
    this.announced?.notice.close();
    this.announced = undefined;
  }

  /** Brings the sidebar forward as it is: the checklist during the first setup, the setup box after it. */
  async reveal(): Promise<void> {
    await vscode.commands.executeCommand("workbench.view.extension.wintestkit");
  }

  /** Open Setup Guide: brings the sidebar forward with the checklist open, even after the first setup. */
  async show(): Promise<void> {
    this.closed = false;
    if (this.completed) this.reopened = true;
    if (this.extra) {
      this.extra = undefined;
      this.saveCursor();
    }
    this.touch();
    await this.reveal();
  }

  /** Re-runs the checks and says what was found. */
  async recheck(): Promise<void> {
    await this.check();
  }

  // -- what the tour's buttons do to the tour itself -------------------------------------------

  private touch(): void {
    void this.publishBlocked().then(undefined, (error) => this.log.warn(`Cannot publish setup context: ${String(error)}`));
    this.changed.fire();
  }

  private saveCursor(): void {
    const cursor = this.extra;
    void this.state.update(CURSOR_KEY, cursor).then(undefined, (error) => {
      this.log.warn(`Cannot save tutorial progress: ${String(error)}`);
      if (this.extra && cursor === this.extra) {
        this.closed = true;
        this.touch();
      }
    });
  }

  /** One step back in the Spy tour; from its first step the tour ends without finishing setup. */
  back(): void {
    if (!this.extra) return;
    this.extra = EXTRA_STEPS[EXTRA_STEPS.indexOf(this.extra) - 1];
    this.saveCursor();
    this.touch();
  }

  next(): void {
    if (!this.extra) return;
    this.extra = EXTRA_STEPS[EXTRA_STEPS.indexOf(this.extra) + 1] ?? this.extra;
    this.saveCursor();
    this.touch();
  }

  /** Ends the Spy tour or the checklist. Closing an unfinished checklist is skipping it: Open Setup Guide brings it back. */
  close(): void {
    this.closed = false;
    void this.markCompleted().catch((error) => this.log.warn(`Cannot save tutorial completion: ${String(error)}`));
  }

  async confirmMode(): Promise<void> {
    this.modeConfirmed = true;
    await this.state.update(MODE_KEY, true);
    this.touch();
  }

  /** Starts the optional Spy tour. It never starts by itself. */
  startSpyTour(): void {
    if (!this.enablement.enabled) return;
    this.closed = false;
    this.extra = EXTRA_STEPS[0];
    this.saveCursor();
    this.touch();
  }

  async finish(): Promise<void> {
    if (this.tour?.step !== "complete" && !this.extra) return;
    await this.markCompleted();
  }

  async skip(): Promise<void> {
    this.closed = false;
    await this.markCompleted();
  }

  /** Whether another view should dull itself (only the Spy tour has a subject to light), and whether Spy's Pick button is the lit one. */
  get focus(): { dim: boolean; spyLit: boolean } {
    return { dim: false, spyLit: !!this.tour?.lit.includes("spy") };
  }

  dispose(): void {
    this.disposed = true;
    this.closeAnnouncement();
    clearTimeout(this.timer);
    this.subscriptions.forEach((subscription) => subscription.dispose());
    this.changed.dispose();
  }
}
