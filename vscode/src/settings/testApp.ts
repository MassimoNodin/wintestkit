import { friendlyApp } from "../appName";
import { effectiveRunMode, onDidChangeRunMode, setRunMode } from "../testing/runMode";
import { administratorChosen, onDidChangeAdministrator } from "../setup/administrator";
import { readFile } from "node:fs/promises";
import * as path from "node:path";
import * as vscode from "vscode";
import { plainFailure } from "../plainFailure";
import { currentProject, type Projects } from "../projects";
import type { Enablement } from "../enablement";
import type { Reports } from "../report";
import { describeInterpreter, onDidChangeInterpreter } from "../python";
import { useInterpreter } from "../setup/venv";
import { chooseWorkspaceFolder, initializeProject } from "../init";
import { setupProblem } from "../setup/problem";
import type { SetupMonitor } from "../setup/monitor";
import { TOUR_ACTIONS, type TourAction } from "../setup/tour";
import type { AppProcessesResult } from "../protocol/generated";
import type { Project, ServerManager } from "../server/serverManager";
import type { ApplicationState, StatusBar } from "../statusBar";
import { ADMINISTRATOR_SHIELD, executableIcon } from "./appIcon";
import { openConfigurationProblem, readConfiguration, writeLocalSettings } from "./files";
import { companionList, userCompanionsSetting } from "./companions";
import { chooseCompanions, pickRunningApplication } from "./runningApps";
import { readWorkspace, type FoundWorkspace } from "./welcome";
import {
  buildTestAppModel,
  type InterpreterView,
  launchModeId,
  modeChoices,
  type TestAppModel,
  type TileId,
  type TileStrip,
} from "./testAppModel";

declare const __WTK_DEV__: boolean;

type WebviewMessage =
  | { type: "ready" }
  | { type: "tile"; id: TileId }
  | { type: "tour"; action: TourAction };

const TILES = new Set<string>([
  "app",
  "mode",
  "interpreter",
  "launch",
  "launchElevated",
  "administrator",
  "restart",
  "close",
  "refresh",
  "output",
  "doctor",
  "dismiss",
  "openReport",
  "dismissRun",
  "enable",
  "saveDiagnostics",
  "installPackage",
  "createVenv",
  "updateExtension",
  "initProject",
  "recheck",
  "companions",
  "appMenu",
  "pythonMenu",
  "packageSource",
  "project",
]);
const TOUR = new Set<string>(TOUR_ACTIONS);

/** Non-breaking spaces, which a quick pick keeps, so its icons are not jammed against the label. */
const ICON_GAP = "  ";

export function parseTestAppMessage(
  value: unknown,
): WebviewMessage | undefined {
  if (!value || typeof value !== "object") return;
  const message = value as Record<string, unknown>;
  if (message.type === "ready") return { type: "ready" };
  if (message.type === "tile" && TILES.has(String(message.id)))
    return { type: "tile", id: message.id as TileId };
  if (message.type === "tour" && TOUR.has(String(message.action)))
    return { type: "tour", action: message.action as TourAction };
}

/** The Test Target part of the sidebar view (see `SidebarView`): the application under test, how it starts, and its project. */
export class TestAppView implements vscode.Disposable {
  private view?: vscode.WebviewView;
  private disposed = false;
  private readonly subscriptions: vscode.Disposable[];
  private viewSubscriptions: vscode.Disposable[] = [];
  private readonly icons = new Map<string, string | undefined>();
  private readonly pendingIcons = new Set<string>();
  private rendering = false;
  private renderAgain = false;
  private initializing = false;
  get initializingProject(): boolean {
    return this.initializing;
  }
  private interpreterWatch?: vscode.Disposable;
  constructor(
    private readonly projects: Projects,
    private readonly status: StatusBar,
    private readonly servers: ServerManager,
    private readonly extensionUri: vscode.Uri,
    private readonly reports?: Reports,
    private readonly setup?: SetupMonitor,
    private readonly enablement?: Enablement,
    private readonly log?: vscode.LogOutputChannel,
  ) {
    this.subscriptions = [
      ...(enablement ? [enablement.onDidChange(() => this.refresh())] : []),
      ...(setup ? [setup.onDidChange(() => this.refresh())] : []),
      { dispose: () => this.interpreterWatch?.dispose() },
      ...(reports ? [reports.onDidChange(() => this.refresh())] : []),
      projects.onDidChange(() => {
        this.foundStale = true;
        this.refresh();
      }),
      onDidChangeRunMode(() => this.refresh()),
      onDidChangeAdministrator(() => this.refresh()),
      status.onDidChangeApplication(() => this.refresh()),
      vscode.window.onDidChangeActiveTextEditor(() => this.refresh()),
    ];
    // The tile shows the interpreter, so it follows a change made from anywhere (the status bar too).
    void onDidChangeInterpreter(() => this.refresh())
      .then((watch) => {
        if (this.disposed) watch.dispose();
        else this.interpreterWatch = watch;
      })
      .catch(() => undefined);
  }
  /** Starts publishing to the sidebar's webview, whose page the sidebar view builds. */
  attach(view: vscode.WebviewView): void {
    if (this.disposed) return;
    this.view = view;
    // A badge from before a restart or reload describes a run this session knows nothing about.
    view.badge = undefined;
    this.viewSubscriptions.forEach((subscription) => subscription.dispose());
    this.viewSubscriptions = [
      view.onDidChangeVisibility(() => {
        if (!view.visible) return;
        this.foundStale = true;
        this.refresh();
      }),
      view.onDidDispose(() => {
        if (this.view === view) this.view = undefined;
      }),
    ];
  }
  /** Takes a message from the sidebar page; the ones that are not this part's are ignored. */
  handleMessage(value: unknown): void {
    const message = parseTestAppMessage(value);
    if (message?.type === "ready") this.refresh();
    else if (message?.type === "tile") void this.run(message.id);
    else if (message?.type === "tour") void this.runTour(message.action);
  }
  refresh(): void {
    if (this.disposed || !this.view) return;
    if (this.rendering) {
      this.renderAgain = true;
      return;
    }
    this.rendering = true;
    void this.render().finally(() => {
      this.rendering = false;
      if (this.renderAgain) {
        this.renderAgain = false;
        this.refresh();
      }
    });
  }
  async chooseApp(): Promise<void> {
    await this.run("app");
  }
  private currentProject() {
    return currentProject(this.projects);
  }
  async model(): Promise<TestAppModel> {
    const model = await this.projectModel();
    // One project needs no name: everything in the sidebar is about it.
    const project = this.projects.all.length > 1 ? this.currentProject() : undefined;
    return project
      ? { ...model, project: { name: project.name, path: project.root.fsPath, pinned: !!this.projects.pinned } }
      : model;
  }
  /** With several projects in the workspace: stay on one of them, or follow the open file. */
  private async pickProject(): Promise<void> {
    const pinned = this.projects.pinned?.root.toString();
    const follow: vscode.QuickPickItem & { project?: Project } = {
      label: "$(file-code)" + ICON_GAP + "Follow the open file",
      description: pinned ? undefined : "current",
      detail: "Shows the project of the file in the editor",
    };
    const choice = await vscode.window.showQuickPick(
      [
        follow,
        { label: "Always show", kind: vscode.QuickPickItemKind.Separator },
        ...this.projects.all.map((project) => ({
          label: "$(folder)" + ICON_GAP + project.name,
          description:
            vscode.workspace.asRelativePath(project.root, false) + (project.root.toString() === pinned ? " (current)" : ""),
          project,
        })),
      ],
      { title: "Project", placeHolder: "Which project should WinTestKit show?" },
    );
    if (!choice) return;
    await this.projects.pin(choice.project);
    await this.status.refresh();
  }
  private async projectModel(): Promise<TestAppModel> {
    if (this.enablement && !this.enablement.enabled) return this.welcomeModel();
    const project = this.currentProject();
    if (this.setup?.configurationProblem) return buildTestAppModel({ trusted: true, configurationProblem: this.setup.configurationProblem });
    const interpreter = await this.interpreter();
    const pythonIcon = await this.pythonIcon();
    const currentTour = this.setup?.tour;
    const tour = currentTour;
    const guide = {
      initializing: this.initializing,
      interpreter,
      pythonIcon,
      tour,
      issue: this.setup?.issue,
      blocker: this.setup?.blocker,
      setupProblem: this.setup?.problem ?? (project ? this.servers.problem(project) : undefined),
    };
    // While WinTestKit cannot work and the checklist is not shown, the view is the interpreter and the setup box.
    if (guide.blocker && !tour) return buildTestAppModel({ ...guide, trusted: true });
    const trusted = vscode.workspace.isTrusted;
    if (!project || !trusted) return buildTestAppModel({ ...guide, project, trusted });
    try {
      const config = await readConfiguration(project.root);
      const file =
        typeof config["app.path"] === "string" ? config["app.path"] : undefined;
      const processName =
        typeof config["app.process"] === "string"
          ? config["app.process"]
          : undefined;
      const source = file?.trim()
        ? path.isAbsolute(file)
          ? file
          : path.resolve(project.root.fsPath, file)
        : processName;
      const state = this.status.applicationState(project);
      return buildTestAppModel({
        ...guide,
        project,
        trusted,
        config: { ...config, launch: effectiveRunMode(project.root, config.launch) },
        state,
        administrator: administratorChosen(project.root),
        shieldIcon: this.icon(ADMINISTRATOR_SHIELD),
        icon: source ? this.icon(source) : undefined,
        companionIcons: this.companionIcons(config, state),
        lastRun: this.shownLastRun(project),
      });
    } catch (error) {
      return buildTestAppModel({ ...guide, project, trusted, configError: String(error) });
    }
  }
  /** What the open folders hold, for the page while WinTestKit is off. It stays on screen while they are read again. */
  private found?: FoundWorkspace;
  private foundStale = true;
  private foundRevision = 0;
  private welcomeModel(): TestAppModel {
    if (this.foundStale) {
      this.foundStale = false;
      const revision = ++this.foundRevision;
      void readWorkspace()
        .catch((error): FoundWorkspace => {
          this.log?.error(`Reading the open folders failed: ${String(error)}`);
          return { folders: (vscode.workspace.workspaceFolders ?? []).map((folder) => folder.name), projects: [] };
        })
        .then((found) => {
          if (revision !== this.foundRevision) return;
          this.found = found;
          this.refresh();
        });
    }
    const sources = vscode.workspace.isTrusted ? (this.found?.projects ?? []).flatMap(({ appSource }) => appSource ?? []) : [];
    return buildTestAppModel({
      enabled: false,
      trusted: true,
      found: this.found,
      projectIcons: Object.fromEntries(sources.map((source) => [source, this.icon(source)])),
    });
  }
  /** The Python logo from the extension's media, as a data URI the webview may show. */
  private pythonIconUri?: Promise<string | undefined>;
  private pythonIcon(): Promise<string | undefined> {
    this.pythonIconUri ??= readFile(
      vscode.Uri.joinPath(this.extensionUri, "media", "setup", "python.svg").fsPath,
    ).then(
      (svg) => "data:image/svg+xml;base64," + svg.toString("base64"),
      () => undefined,
    );
    return this.pythonIconUri;
  }
  /** The folder whose interpreter is shown: the project's, or the workspace's before there is one. */
  private interpreterFolder(): vscode.Uri | undefined {
    return this.currentProject()?.root ?? vscode.workspace.workspaceFolders?.[0]?.uri;
  }
  private async interpreter(): Promise<InterpreterView | undefined> {
    const folder = this.interpreterFolder();
    if (!folder) return undefined;
    try {
      const info = await describeInterpreter(folder);
      return info && { ...info, strip: this.packageStrip(), devPackages: this.devPackages(folder) };
    } catch {
      return undefined;
    }
  }
  /** Whether wintestkit is installed in the interpreter, and the button that fixes it. */
  private packageStrip(): TileStrip | undefined {
    return this.packageStatus();
  }
  /** Development builds only: where the package comes from, shown in the Python tile's menu. */
  private devPackages(folder: vscode.Uri): InterpreterView["devPackages"] {
    if (!(typeof __WTK_DEV__ !== "undefined" && __WTK_DEV__) || !this.setup?.installer.development) return undefined;
    const selection = this.setup.installer.development.view(folder);
    return { source: selection.source, wheel: selection.wheel };
  }
  /** Opens a tile's menu as a pick list titled like the menu; the choice runs what the tile of that name runs. */
  private async pickMenu(tile: "app" | "interpreter"): Promise<void> {
    const menu = (await this.model()).tiles.find((entry) => entry.id === tile)?.menu;
    if (!menu?.items.length) return;
    const choice = await vscode.window.showQuickPick(
      menu.items.map((item) => ({ label: item.label, description: item.detail, id: item.id })),
      { title: menu.title, placeHolder: menu.title },
    );
    if (choice) await this.run(choice.id);
  }
  /** Development builds only: choose where the package is installed from. */
  private async pickPackageSource(): Promise<void> {
    if (!(typeof __WTK_DEV__ !== "undefined" && __WTK_DEV__)) return;
    const folder = this.interpreterFolder();
    const current = folder && this.setup?.installer.development?.view(folder).source;
    const choice = await vscode.window.showQuickPick(
      [
        { label: "Remote (PyPI)", description: current === "remote" ? "current" : undefined, source: "remote" as const },
        { label: current === "local" ? "Choose another wheel\u2026" : "Local wheel\u2026", description: current === "local" ? "current" : undefined, source: "local" as const },
      ],
      { title: "Dev packages", placeHolder: "Where should wintestkit be installed from?" },
    );
    if (choice) await this.selectPackageSource(choice.source);
  }
  private async selectPackageSource(source: "remote" | "local"): Promise<void> {
    if (!(typeof __WTK_DEV__ !== "undefined" && __WTK_DEV__)) return;
    const folder = this.interpreterFolder();
    const installer = this.setup?.installer;
    if (!folder || !installer?.development || installer.busy || !vscode.workspace.isTrusted) return;
    try {
      await installer.selectSource(folder, source);
    } catch (error) {
      void plainFailure("Couldn't change the package source. Try again.", error, this.log);
    } finally {
      this.refresh();
    }
  }
  private packageStatus(): TileStrip | undefined {
    const health = this.setup?.health;
    const installer = this.setup?.installer;
    if (!health || health.interpreter.state !== "ok") return undefined;
    if (installer?.busy) return { state: "busy", text: installer.creatingVenv ? "Creating .venv…" : "Installing wintestkit…" };
    if (installer?.checking) return { state: "busy", text: "Checking the installation…" };
    const problem = setupProblem(health, this.setup?.interpreterName);
    // A failed install says so only while the package is still not usable: another Python may be fine.
    if (problem && installer?.error)
      return installer.creatingVenv
        ? { state: "error", text: ".venv couldn't be created", tooltip: installer.error, action: { id: "createVenv", label: "Try again" } }
        : { state: "error", text: "Install failed", tooltip: installer.error, action: { id: "installPackage", label: "Try again" } };
    // A version only the server can tell apart is still the package's problem, fixed here like the others.
    const project = this.currentProject();
    const shown = problem ?? (project ? this.servers.problem(project) : undefined);
    if (shown) return {
      state: shown.kind === "notInstalled" ? "missing" : "error",
      text: shown.title,
      tooltip: shown.message,
      action: { id: shown.actions[0].command, label: shown.actions[0].label },
      // The tile itself chooses another Python; any other second way needs a button here.
      ...(shown.actions[1] && shown.actions[1].command !== "interpreter"
        ? { other: { id: shown.actions[1].command, label: shown.actions[1].label } }
        : {}),
    };
    return { state: "ok", text: "wintestkit " + (health.package.version ?? "installed") };
  }
  private shownLastRun(project: Project) {
    const summary = this.reports?.lastRun(project);
    return summary && !summary.dismissed ? summary : undefined;
  }
  /** Icons of the companion processes that run: a stopped one cannot be looked up by name. */
  private companionIcons(
    config: Record<string, unknown>,
    state: ApplicationState | undefined,
  ): Record<string, string | undefined> {
    const running = new Set(
      (state?.running ? (state.companions ?? []) : [])
        .filter((entry) => entry.pids.length || entry.earlierPids?.length)
        .map((entry) => entry.process.toLowerCase()),
    );
    return Object.fromEntries(
      companionList(config["app.companions"])
        .filter((name) => running.has(name.toLowerCase()))
        .map((name) => [name, this.icon(name)]),
    );
  }
  private icon(source: string): string | undefined {
    if (!this.icons.has(source) && !this.pendingIcons.has(source)) {
      this.pendingIcons.add(source);
      void executableIcon(source).then((icon) => {
        this.pendingIcons.delete(source);
        this.icons.set(source, icon?.toString(true));
        this.refresh();
      });
    }
    return this.icons.get(source);
  }
  private async render(): Promise<void> {
    const model = await this.model();
    if (this.disposed || !this.view) return;
    // The badge on the activity bar icon is how a failed attach run is noticed from elsewhere.
    this.view.badge = model.badge ? { value: 1, tooltip: model.badge } : undefined;
    void this.view.webview.postMessage({ type: "model", model });
  }
  private async run(id: TileId): Promise<void> {
    const project = this.currentProject();
    const target = project ? { resourceUri: project.root } : undefined;
    try {
      switch (id) {
        case "app":
          return await this.pickApp();
        case "project":
          return await this.pickProject();
        case "companions":
          return await this.pickCompanions();
        case "mode":
          return await this.pickMode();
        case "appMenu":
          return await this.pickMenu("app");
        case "pythonMenu":
          return await this.pickMenu("interpreter");
        case "packageSource":
          return await this.pickPackageSource();
        case "initProject":
          return await this.runTour("initProject");
        case "recheck":
          return await this.setup?.check();
        case "interpreter":
          return await this.pickInterpreter();
        case "launch":
          return void (await vscode.commands.executeCommand(
            "wintestkit.launchApp",
            target,
          ));
        case "launchElevated":
          return void (await vscode.commands.executeCommand(
            "wintestkit.launchAppAsAdministrator",
            target,
          ));
        case "administrator":
          return void (await vscode.commands.executeCommand("wintestkit.toggleAdministrator", target));
        case "restart":
          return void (await vscode.commands.executeCommand(
            "wintestkit.restartApp",
            target,
          ));
        case "close":
          return void (await vscode.commands.executeCommand(
            "wintestkit.closeApp",
            target,
          ));
        case "dismiss":
          return project ? this.status.clearAttachFailure(project) : undefined;
        case "openReport":
          return await this.reports?.open(project);
        case "enable":
          return void (await vscode.commands.executeCommand("wintestkit.enable"));
        case "saveDiagnostics":
          return void (await vscode.commands.executeCommand("wintestkit.saveDiagnostics"));
        case "fixConfiguration":
          if (project && this.setup?.configurationProblem) await openConfigurationProblem(project.root, this.setup.configurationProblem);
          return;
        case "installPackage":
          return await this.installPackage();
        case "createVenv":
          return await this.createVenv();
        case "updateExtension":
          return void (await vscode.commands.executeCommand("wintestkit.updateExtension"));
        case "dismissRun":
          return this.reports?.dismissLastRun(project);
        case "refresh":
          return void (await this.status.refresh());
        case "output":
          return void (await vscode.commands.executeCommand(
            "wintestkit.showOutput",
          ));
        case "doctor":
          return void (await vscode.commands.executeCommand(
            "wintestkit.runDoctor",
            target,
          ));
      }
    } catch (error) {
      const verb = id === "launch" ? "launch" : id === "restart" ? "restart" : id === "close" ? "close" : id === "refresh" ? "attach to" : undefined;
      const config = verb && project ? await readConfiguration(project.root).catch(() => ({} as Record<string, unknown>)) : {};
      const name = friendlyApp(config);
      await plainFailure(verb ? `Couldn't ${verb} ${name}. Check the details and try again.` : "Couldn't complete that setup action. Try again.", error, this.log);
    }
  }
  /** Gives the project a `.venv` of its own, selects it and installs wintestkit into it. */
  async createVenv(target?: vscode.Uri): Promise<void> {
    const setup = this.setup;
    const folder = target ?? this.interpreterFolder();
    if (!setup || !folder) return;
    const python = await describeInterpreter(folder);
    if (!python) return;
    const created = await setup.installer.createVenv(folder, python.path);
    if (created) {
      await useInterpreter(folder, created);
      await this.installPackage(folder, true, created);
    } else if (setup.installer.error)
      void vscode.window
        .showErrorMessage("The .venv couldn't be created: " + setup.installer.error, "Try again", "Show Output")
        .then((choice) => choice === "Try again" ? this.createVenv(folder) : choice === "Show Output" ? vscode.commands.executeCommand("wintestkit.showOutput") : undefined);
  }
  /** Installs or updates wintestkit in the selected interpreter (or in `python`), then looks again. */
  async installPackage(target?: vscode.Uri, upgrade = false, python?: string): Promise<void> {
    const setup = this.setup;
    const folder = target ?? this.interpreterFolder();
    if (!setup || !folder) return;
    const executable = python ?? (await describeInterpreter(folder))?.path;
    if (!executable) return;
    const done = await setup.installer.install(folder, executable, upgrade || setup.health?.package.issue?.kind === "older");
    if (done) {
      try {
        await this.servers.restartUsingInterpreter(executable);
      } finally {
        await setup.checkAgainNow();
        setup.installer.checked();
      }
    }
    else if (setup.installer.error)
      void vscode.window
        .showErrorMessage("Installing wintestkit failed: " + setup.installer.error, "Try again", "Show Output", "Save diagnostics")
        .then((choice) => choice === "Try again" ? this.installPackage(folder, upgrade) : choice === "Show Output" ? vscode.commands.executeCommand("wintestkit.showOutput") : choice === "Save diagnostics" ? vscode.commands.executeCommand("wintestkit.saveDiagnostics") : undefined);
  }
  /** What the buttons of the setup checklist do. */
  private async runTour(action: TourAction): Promise<void> {
    const setup = this.setup;
    if (!setup) return;
    const project = this.currentProject();
    try {
      switch (action) {
        case "back":
          return setup.back();
        case "next":
          return setup.next();
        case "close":
          return setup.close();
        case "disable":
          return void (await vscode.commands.executeCommand("wintestkit.disable"));
        case "skip":
          return await setup.skip();
        case "pickInterpreter":
          return await this.pickInterpreter();
        case "installPackage":
          return await this.installPackage();
        case "createVenv":
          return await this.createVenv();
        case "recheck":
          return await setup.check();
        case "showDetails":
          return void (await vscode.commands.executeCommand("wintestkit.runDoctor"));
        case "initProject": {
          if (this.initializing) return;
          this.initializing = true;
          this.refresh();
          try {
            const folder = await chooseWorkspaceFolder();
            if (!folder || !this.log) return;
            await initializeProject(folder, this.projects, this.log);
            return await setup.check();
          } finally {
            this.initializing = false;
            this.refresh();
          }
        }
        case "browseApp":
        case "pickRunningApp":
          await this.applyApp(action === "browseApp" ? "browse" : "running");
          return await setup.check();
        case "confirmMode":
          return await setup.confirmMode();
        case "modePerTest":
        case "modeAttach":
          if (project) await setRunMode(project.root, action === "modeAttach" ? "attach" : "per-test");
          await setup.confirmMode();
          return await setup.check();
        case "launch":
          return void (await vscode.commands.executeCommand(
            "wintestkit.launchApp",
            project ? { resourceUri: project.root } : undefined,
          ));
        case "finish":
          return await setup.finish();
        case "inspectApp":
          await setup.finish();
          return void (await vscode.commands.executeCommand("wintestkit.spy.focus"));
        case "openTests":
          await setup.finish();
          return await this.openTests(project);
        case "openSpy":
          return void (await vscode.commands.executeCommand("wintestkit.spy.focus"));
      }
    } catch (error) {
      await plainFailure("Couldn't complete that setup step. Try again.", error, this.log);
    }
  }
  /** Opens the first test file, or shows the project folder when there is none yet. */
  private async openTests(project: Project | undefined): Promise<void> {
    if (!project) return;
    const found = await vscode.workspace.findFiles(
      new vscode.RelativePattern(project.root, "**/{test_*.py,*_test.py}"),
      "**/{.venv,venv,node_modules,site-packages,.git}/**",
      50,
    );
    const depth = (uri: vscode.Uri) => uri.path.split("/").length;
    const [first] = found.sort((a, b) => depth(a) - depth(b) || a.path.localeCompare(b.path));
    if (first) await vscode.window.showTextDocument(first);
    else await vscode.commands.executeCommand("revealInExplorer", project.root);
  }
  private async save(changes: Record<string, unknown>): Promise<void> {
    const project = this.currentProject();
    if (!project) return;
    await writeLocalSettings(project.root, changes);
    this.refresh();
  }
  private async pickMode(): Promise<void> {
    const project = this.currentProject();
    if (!project) return;
    const config = await readConfiguration(project.root);
    const current = launchModeId(effectiveRunMode(project.root, config.launch));
    const choice = await vscode.window.showQuickPick(
      modeChoices.map((mode) => ({
        label: "$(" + mode.codicon + ")" + ICON_GAP + mode.title,
        description: mode.id === current ? "current" : undefined,
        // A quick pick shows one line: the terminal/CI note is already the placeholder.
        detail: mode.description.split("\n")[0],
        id: mode.id,
      })),
      { title: "When you run tests from the Testing tab", placeHolder: "Terminal and CI runs keep using launch from wintestkit.yaml." },
    );
    if (choice) await setRunMode(project.root, choice.id as "attach" | "per-test");
    if (choice) await this.setup?.confirmMode();
  }
  /** Lets the user choose another interpreter; the monitor then checks it and the guide follows. */
  async pickInterpreter(target?: vscode.Uri): Promise<void> {
    const folder = target ?? this.interpreterFolder();
    if (!folder) return;
    const configuration = vscode.workspace.getConfiguration("wintestkit", folder);
    const configured = configuration.get<string>("pythonPath")?.trim();
    if (configured) {
      const choice = await vscode.window.showWarningMessage(
        `The wintestkit.pythonPath setting uses ${configured} and overrides the interpreter selected in VS Code.`,
        "Stop overriding",
        "Open setting",
      );
      if (choice === "Open setting")
        return void (await vscode.commands.executeCommand(
          "workbench.action.openSettings",
          "wintestkit.pythonPath",
        ));
      if (choice !== "Stop overriding") return;
      const found = configuration.inspect<string>("pythonPath");
      await configuration.update(
        "pythonPath",
        undefined,
        found?.workspaceFolderValue !== undefined
          ? vscode.ConfigurationTarget.WorkspaceFolder
          : found?.workspaceValue !== undefined
            ? vscode.ConfigurationTarget.Workspace
            : vscode.ConfigurationTarget.Global,
      );
    }
    await vscode.commands.executeCommand("python.setInterpreter", folder);
  }
  private async pickApp(): Promise<void> {
    const project = this.currentProject();
    if (!project) return;
    const choice = await vscode.window.showQuickPick(
      [
        {
          label: "$(folder-opened)" + ICON_GAP + "Browse for an executable…",
          detail: "Launch it for tests (stored only on this machine)",
          action: "browse",
        },
        {
          label: "$(pulse)" + ICON_GAP + "Select a running app…",
          detail: "Attach to an application that already has a window",
          action: "running",
        },
        {
          label: "$(link)" + ICON_GAP + "Companion processes…",
          detail: "Other programs that belong to the app, such as a window it opens from a separate .exe",
          action: "companions",
        },
        {
          label: "$(gear)" + ICON_GAP + "Open settings…",
          detail: "All application settings",
          action: "settings",
        },
      ],
      { placeHolder: "Choose the application to test" },
    );
    if (!choice) return;
    if (choice.action === "companions") await this.pickCompanions();
    else if (choice.action === "settings")
      await vscode.commands.executeCommand(
        "wintestkit.openSettings",
        project.root,
      );
    else await this.applyApp(choice.action as "browse" | "running");
  }
  /**
   * Lets the user tick the programs that belong to the app. The choice is kept in User Settings,
   * like the app itself; when it is what Repository Settings already give, the key is removed.
   */
  async pickCompanions(): Promise<void> {
    const project = this.currentProject();
    if (!project) return;
    const config = await readConfiguration(project.root);
    const chosen = await chooseCompanions(this.servers, project, config);
    if (!chosen) return;
    const shared = await readConfiguration(project.root, { "wintestkit.local.yaml": "{}\n" });
    await this.save({
      "app.companions": userCompanionsSetting(chosen, companionList(shared["app.companions"])),
    });
  }
  private async applyApp(action: "browse" | "running"): Promise<void> {
    const project = this.currentProject();
    if (!project) return;
    if (action === "browse") {
      const [picked] =
        (await vscode.window.showOpenDialog({
          canSelectMany: false,
          filters: { Applications: ["exe"] },
          openLabel: "Use this application",
          title: "Application to test",
        })) ?? [];
      if (picked)
        await this.useApp(project, {
          "app.path": picked.fsPath,
          "app.process": undefined,
          launch: "per-test",
        });
    } else {
      const connection = await this.servers.get(project);
      const { processes } =
        await connection.client.request<AppProcessesResult>("app.processes", {
          background: true,
        });
      const config = await readConfiguration(project.root);
      // Both settings can name the current application: a process, or an exe that is launched.
      const current = [config["app.process"], config["app.path"]].flatMap(
        (value) =>
          typeof value === "string" && value.trim()
            ? [path.win32.basename(value.trim())]
            : [],
      );
      const running = await pickRunningApplication(processes, current);
      if (running)
        await this.useApp(project, {
          "app.process": running.process,
          "app.path": running.path,
          launch: "attach",
        });
    }
  }
  /**
   * Saves the chosen app. A mode picked for the Testing tab earlier wins over `launch`, so it changes
   * with the app: a running app is used as it is, a program is started for each test.
   */
  private async useApp(
    project: Project,
    changes: Record<string, unknown> & { launch: "attach" | "per-test" },
  ): Promise<void> {
    await this.save(changes);
    await setRunMode(project.root, changes.launch);
  }
  dispose(): void {
    this.disposed = true;
    if (this.view) this.view.badge = undefined;
    this.viewSubscriptions.forEach((subscription) => subscription.dispose());
    this.subscriptions.forEach((subscription) => subscription.dispose());
  }
}
