import * as vscode from "vscode";
import { readSessionCounts, type SessionCounts } from "./inspectorUse";
import { configurationSetupProblem, type SetupProblem } from "./setup/problem";
import type { AppStatusResult } from "./protocol/generated";
import { ServerManager, type Project } from "./server/serverManager";
import { readConfiguration, readConfigurationState } from "./settings/files";
import { runStatusMenu, statusMenuActions, statusMenuApp } from "./statusMenu";
import { effectiveRunMode } from "./testing/runMode";

/** `permission`: Windows asks whether the app may start as administrator. */
export type StartStage = "permission" | "process" | "window";

export interface ApplicationState {
  running: boolean;
  /** The app the project is set to test, to tell when that changes. */
  app?: string;
  /** The last test run failed because attach mode found the app not running. */
  attachFailure?: { at: number };
  owned?: boolean;
  error?: string;
  pids?: number[];
  /**
   * While the app runs: each of its companion processes (`app.companions`) with its process ids.
   * `earlierPids` ran before the app was started, so they aren't part of it.
   */
  companions?: { process: string; pids: number[]; earlierPids?: number[] }[];
  mainWindowTitle?: string;
  /** WinTestKit runs as administrator, as VS Code does, and so does every app it starts. */
  elevated?: boolean;
  /** The app runs as administrator and WinTestKit doesn't, so Windows blocks the Spy, checks and tests. */
  blocked?: boolean;
  /** While the app runs: what is connected to the inspector in each of its processes and its companions'. */
  sessions?: SessionCounts;
  /** An app action in progress: the server is busy, so this is tracked here, not polled. */
  transition?: {
    /** The action the user asked for; a restart passes through stopping, then starting. */
    action: "launch" | "restart" | "close";
    kind: "starting" | "stopping";
    since: number;
    timeoutMs?: number;
    stage?: StartStage;
  };
  /** The last app action that failed, until the app runs or another action starts. */
  failure?: {
    action: "launch" | "restart" | "close";
    message: string;
    environment?: boolean;
    at: number;
  };
}

export class StatusBar implements vscode.Disposable {
  private readonly changed = new vscode.EventEmitter<Project>();
  readonly onDidChangeApplication = this.changed.event;
  private readonly applications = new Map<string, ApplicationState>();
  private readonly item = vscode.window.createStatusBarItem(
    vscode.StatusBarAlignment.Left,
    100,
  );
  private readonly subscriptions: vscode.Disposable[];
  private readonly timer: ReturnType<typeof setInterval>;
  private setupProblem?: SetupProblem;
  /** The setup problem the tooltip explains, as the sidebar and the pop-up word it. */
  setSetupProblem(problem: SetupProblem | undefined): void {
    const changed = this.setupProblem?.signature !== problem?.signature;
    this.setupProblem = problem;
    if (changed && !this.disposed) void this.refresh();
  }
  private updating = false;
  private pendingRefresh = false;
  private disposed = false;
  constructor(
    private readonly servers: ServerManager,
    private readonly project: () => Project | undefined,
  ) {
    this.item.command = "wintestkit.statusMenu";
    this.item.tooltip = "WinTestKit application and server status";
    this.subscriptions = [
      servers.onDidChange(() => {
        void this.refresh();
      }),
      vscode.window.onDidChangeWindowState((state) => {
        if (state.focused) void this.refresh();
      }),
      vscode.window.onDidChangeActiveTextEditor(() => {
        void this.refresh();
      }),
      vscode.commands.registerCommand("wintestkit.statusMenu", async () => {
        await this.refresh();
        const project = this.project();
        const running = project ? this.applicationState(project)?.running : false;
        const config = project ? await readConfiguration(project.root).catch(() => undefined) : undefined;
        await runStatusMenu(
          statusMenuActions(!!running, config && project && statusMenuApp({ ...config, launch: effectiveRunMode(project.root, config.launch) }), project && this.applicationState(project)),
          (actions) => vscode.window.showQuickPick(
            actions.map((action) => ({ label: action.label, command: action.command })),
          ),
          (command) => vscode.commands.executeCommand(command),
        );
      }),
    ];
    this.timer = setInterval(() => {
      if (vscode.window.state.focused) void this.refresh();
    }, 5000);
    void this.refresh();
  }
  async refresh(): Promise<void> {
    if (this.disposed) return;
    if (this.updating) {
      this.pendingRefresh = true;
      return;
    }
    const project = this.project();
    if (!project || !vscode.workspace.isTrusted) {
      this.item.hide();
      await vscode.commands.executeCommand(
        "setContext",
        "wintestkit.appRunning",
        false,
      );
      return;
    }
    this.updating = true;
    let running = false;
    try {
      const configuration = await readConfigurationState(project.root);
      if (configuration.state === "invalid") {
        const message = configurationSetupProblem(configuration.problem).message;
        this.applications.set(project.root.toString(), { running: false, error: message });
        this.item.text = "$(beaker) WTK: invalid setting";
        this.item.tooltip = message;
        return;
      }
      this.item.tooltip = this.setupProblem?.message ?? "WinTestKit application and server status";
      const connection = await this.servers.get(project);
      const status =
        await connection.client.request<AppStatusResult>("app.status");
      running = status.running;
      const sessions = running
        ? await readSessionCounts(connection.client, connection.initialized?.capabilities, [
            ...status.pids,
            ...(status.companions ?? []).flatMap((entry) => entry.pids),
          ])
        : {};
      const previous = this.applications.get(project.root.toString());
      this.applications.set(project.root.toString(), {
        running,
        app: configuration.state === "valid" ? `${configuration.config["app.path"] ?? ""}|${configuration.config["app.process"] ?? ""}` : "",
        owned: status.owned,
        pids: status.pids,
        companions: status.companions,
        mainWindowTitle: status.mainWindowTitle,
        elevated: status.elevated,
        blocked: !!status.appElevated && !status.elevated,
        sessions,
        transition: previous?.transition,
        failure: running ? undefined : previous?.failure,
        attachFailure: running ? undefined : previous?.attachFailure,
      });
      this.item.text = `$(beaker) WTK: ${running ? "$(circle-filled) app running" : "$(circle-outline) app stopped"}`;
    } catch (error) {
      const problem = this.setupProblem ?? this.servers.problem(project);
      this.applications.set(project.root.toString(), {
        running: false,
        error: problem?.message ?? (
          this.servers.state(project) === "not-installed"
            ? "Python package not installed"
            : String(error)),
      });
      if (problem) this.item.tooltip = problem.message;
      this.item.text =
        this.servers.state(project) === "not-installed"
          ? "$(beaker) WTK: $(warning) not installed"
          : "$(beaker) WTK: $(error) server error";
    } finally {
      this.updating = false;
      if (!this.disposed) {
        this.changed.fire(project);
        if (this.project()?.root.toString() === project.root.toString()) {
          this.item.show();
          await vscode.commands.executeCommand(
            "setContext",
            "wintestkit.appRunning",
            running,
          );
        } else {
          this.pendingRefresh = true;
        }
        if (this.pendingRefresh) {
          this.pendingRefresh = false;
          void this.refresh();
        }
      }
    }
  }
  /** A test run in attach mode found the app stopped; the Test Target explains it until the next run. */
  recordAttachFailure(project: Project): void {
    const key = project.root.toString();
    const previous = this.applications.get(key) ?? { running: false };
    if (previous.running) return;
    this.applications.set(key, { ...previous, attachFailure: { at: Date.now() } });
    this.changed.fire(project);
  }
  clearAttachFailure(project: Project): void {
    const key = project.root.toString();
    const previous = this.applications.get(key);
    if (!previous?.attachFailure) return;
    this.applications.set(key, { ...previous, attachFailure: undefined });
    this.changed.fire(project);
  }
  applicationState(project: Project): ApplicationState | undefined {
    return this.applications.get(project.root.toString());
  }
  /** Marks an app action as in progress so views can show it (the server cannot answer yet). */
  beginTransition(
    project: Project,
    kind: "starting" | "stopping",
    timeoutMs?: number,
    action: "launch" | "restart" | "close" = kind === "stopping"
      ? "close"
      : "launch",
    stage?: StartStage,
  ): void {
    const key = project.root.toString();
    const previous = this.applications.get(key) ?? { running: false };
    // A restart closes, then launches: keep its start time across the two steps.
    const continued =
      previous.transition?.action === action ? previous.transition : undefined;
    this.applications.set(key, {
      ...previous,
      failure: undefined,
      transition: {
        action,
        kind,
        since: continued?.since ?? Date.now(),
        timeoutMs,
        ...(stage ? { stage } : {}),
      },
    });
    this.changed.fire(project);
  }
  setStage(project: Project, stage: StartStage): void {
    const key = project.root.toString();
    const previous = this.applications.get(key);
    if (!previous?.transition) return;
    this.applications.set(key, {
      ...previous,
      transition: { ...previous.transition, stage },
    });
    this.changed.fire(project);
  }
  /** Ends the in-progress action; a message records why it failed. */
  endTransition(
    project: Project,
    failure?: {
      action: "launch" | "restart" | "close";
      message: string;
      environment?: boolean;
    },
  ): void {
    const key = project.root.toString();
    const previous = this.applications.get(key) ?? { running: false };
    this.applications.set(key, {
      ...previous,
      transition: undefined,
      failure: failure ? { ...failure, at: Date.now() } : previous.failure,
    });
    this.changed.fire(project);
  }
  dispose(): void {
    this.disposed = true;
    clearInterval(this.timer);
    this.item.dispose();
    this.changed.dispose();
    this.subscriptions.forEach((subscription) => subscription.dispose());
  }
}
