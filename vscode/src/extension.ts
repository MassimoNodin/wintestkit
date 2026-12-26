import { Preferences } from "./preferences";
import { legacySettings, migrateSettings, migrateHighlightActions } from "./preferencesMigration";
import { friendlyApp } from "./appName";
import { blockedText, chooseAdministrator, initializeAdministrator, restartQuestion, startsAsAdministrator } from "./setup/administrator";
import { restartAsAdministrator } from "./setup/restartEditor";
import * as vscode from "vscode";
import { plainFailure, setFailureOutput } from "./plainFailure";
import { createLog } from "./log";
import { saveDiagnostics } from "./diagnostics/command";
import { DiagnosticsReviews } from "./diagnostics/review";
import { onDidChangeInterpreter, runTerminal } from "./python";
import { effectiveRunMode, initializeRunMode } from "./testing/runMode";
import { ServerManager, type Project } from "./server/serverManager";
import { StatusBar } from "./statusBar";
import { currentProject as projectInUse, Projects } from "./projects";
import { ConfigChanges } from "./configChanges";
import { ConfigReload } from "./configReload";
import { DiscoveryStore } from "./discovery/store";
import { CodeLenses } from "./editor/codeLens";
import { ElementPreviews } from "./editor/elementPreviews";
import { CheckDecorations, CheckResultsStore } from "./editor/decorations";
import { HighlightCommands } from "./editor/highlightCommands";
import { PagePresenceStore } from "./editor/pagePresence";
import { FlowRuns } from "./editor/flowRuns";
import { FlowFailureMarks } from "./editor/flowMarks";
import { CheckAfterFlow } from "./editor/checkAfterFlow";
import { ProjectSweep } from "./editor/projectSweep";
import { TestController } from "./testing/controller";
import { registerClearResults } from "./testing/clearResults";
import { Enablement, offerEnable, WORKS_WHILE_OFF } from "./enablement";
import { PackageInstaller } from "./setup/install";
import { SetupMonitor } from "./setup/monitor";
import { registerNoticeActions } from "./setup/problemNotice";
import { registerDevReset } from "./setup/devReset";
import { PytestConflict } from "./pytestConflict";
import { ElementsTree } from "./views/elementsTree";
import { SidebarView } from "./views/sidebarView";
import { UnusedDefinitions } from "./views/unusedDefinitions";
import { Reports } from "./report";
import { adoptRunHistory, runNameFrom, testItemFrom } from "./runHistory";
import { SpyView } from "./spy/spyView";
import { registerInsertElement } from "./spy/insertElement";
import { RelocationActions } from "./editor/relocationActions";
import { computeInsertion } from "./spy/insertionModel";
import { ConfigurationEditor, settingsEditorId } from "./settings/editor";
import { TestAppView } from "./settings/testApp";
import { showMcpPrompt } from "./mcpPrompt";
import { checkForUpdates } from "./updates";
import { chooseCompanions } from "./settings/runningApps";
import type { AppStatusResult } from "./protocol/generated";
import { readConfiguration } from "./settings/files";
import { errorType, RpcError } from "./server/jsonrpc";

interface CommandContribution {
  command: string;
}

const RPC_TIMEOUT_OVERHEAD_SECONDS = 5;
const MAX_APP_RPC_TIMEOUT_SECONDS = 24 * 60 * 60;
declare const __WTK_DEV__: boolean;

function appRpcTimeoutMs(
  configured: unknown,
  fallbackSeconds: number,
  setting: string,
): number {
  const value = configured === undefined ? fallbackSeconds : Number(configured);
  if (!Number.isFinite(value) || value <= 0)
    throw new Error(`${setting} must be a finite positive number.`);
  if (value + RPC_TIMEOUT_OVERHEAD_SECONDS > MAX_APP_RPC_TIMEOUT_SECONDS)
    throw new Error(`${setting} is too large; the maximum is ${MAX_APP_RPC_TIMEOUT_SECONDS - RPC_TIMEOUT_OVERHEAD_SECONDS} seconds.`);
  return Math.ceil((value + RPC_TIMEOUT_OVERHEAD_SECONDS) * 1000);
}

interface ExtensionManifest {
  version: string;
  contributes: { commands: CommandContribution[] };
}

function errorText(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

export interface ExtensionApi {
  projects: Projects;
  discovery: DiscoveryStore;
  tests: TestController;
  checks: CheckResultsStore;
  elements: ElementsTree;
  spy: SpyView;
  setup: TestAppView;
  unused: UnusedDefinitions;
  reports: Reports;
  computeInsertion: typeof computeInsertion;
}

export function activate(context: vscode.ExtensionContext): ExtensionApi {
  initializeRunMode(context.workspaceState);
  initializeAdministrator(context.workspaceState);
  const log = createLog();
  const preferences = new Preferences(context.globalState, context.workspaceState);
  context.subscriptions.push(log, preferences, registerNoticeActions());
  void migrateSettings(preferences, legacySettings, context.globalState, context.workspaceState, log).catch((error) => log.error(String(error)));
  log.info("WinTestKit activated");
  const enablement = new Enablement(context.workspaceState);
  context.subscriptions.push(enablement);
  const projects = new Projects(log, enablement, context.workspaceState);
  const servers = new ServerManager(log, (project) =>
    projects.all.some((candidate) => candidate.root.toString() === project.root.toString()));
  activeServers = servers;
  let highlightMigration = Promise.resolve();
  const migrateHighlights = () => {
    highlightMigration = highlightMigration.then(() => migrateHighlightActions(
      projects.all.map((project) => project.root),
      (root) => vscode.workspace.getConfiguration("wintestkit", root).get("run.highlightActions"),
      context.workspaceState,
      log,
    )).catch((error) => log.error(String(error)));
  };
  migrateHighlights();
  context.subscriptions.push(projects.onDidChange(migrateHighlights), vscode.workspace.onDidGrantWorkspaceTrust(migrateHighlights));
  const currentProject = (): Project | undefined => projectInUse(projects);
  setFailureOutput(log);
  const status = new StatusBar(servers, currentProject);
  // Projects whose settings page is saving: the file watcher leaves their restart to the save.
  const savingSettings = new Set<string>();
  const configuration = new ConfigurationEditor(projects, context.extensionUri, async (root, config) => {
    const project = projects.projectFor(root) ?? projects.all.find((item) => item.root.toString() === root.toString());
    if (!project) throw new Error("Open a WinTestKit project to choose companion processes.");
    return chooseCompanions(servers, project, config);
  }, preferences, context.workspaceState, async (root, save, progress) => {
    const project = projects.projectFor(root) ?? projects.all.find((item) => item.root.toString() === root.toString());
    const key = (project?.root ?? root).toString();
    savingSettings.add(key);
    try {
      await save();
      if (!project) return false;
      // Both files are looked at, so neither change is left for the watcher to restart for again.
      let changed = false;
      for (const name of ["wintestkit.yaml", "wintestkit.local.yaml"])
        if (await configChanges.changed(vscode.Uri.joinPath(project.root, name).fsPath)) changed = true;
      if (!changed) return false;
      setup.refresh();
      if (!vscode.workspace.isTrusted || !enablement.enabled) return false;
      return (await servers.restartIfStarted(project, progress)) !== undefined;
    } finally {
      savingSettings.delete(key);
    }
  });
  adoptRunHistory(
    context.globalState,
    context.workspaceState,
    (vscode.workspace.workspaceFolders ?? []).map((folder) => folder.uri.fsPath),
  );
  const reports = new Reports(
    servers,
    log,
    context.globalState,
    context.asAbsolutePath("media/report/template.html"),
    undefined,
    context.workspaceState,
    preferences,
  );
  const installer = new PackageInstaller(log, context.workspaceState);
  context.subscriptions.push(installer);
  const setupMonitor = new SetupMonitor(
    projects,
    status,
    context.workspaceState,
    log,
    enablement,
    installer,
    (context.extension.packageJSON as { version?: string }).version,
  );
  const setup = new TestAppView(
    projects,
    status,
    servers,
    context.extensionUri,
    reports,
    setupMonitor,
    enablement,
    log,
  );
  if (typeof __WTK_DEV__ !== "undefined" && __WTK_DEV__)
    registerDevReset(context, async () => {
      await enablement.set(false);
      await setupMonitor.check();
      await servers.stopAll();
    }, () => installer.busy || setup.initializingProject);
  context.subscriptions.push(
    setup,
    setupMonitor,
    vscode.window.registerCustomEditorProvider(
      settingsEditorId,
      configuration,
      {
        webviewOptions: { retainContextWhenHidden: true },
        supportsMultipleEditorsPerDocument: false,
      },
    ),
    vscode.commands.registerCommand(
      "wintestkit.openSettings",
      (target?: vscode.Uri | vscode.TreeItem, local?: boolean, focus?: string) =>
        configuration
          .open(target instanceof vscode.Uri ? target : target?.resourceUri, local, focus)
          .catch((error) => plainFailure("Couldn't open WinTestKit settings. Try again.", error, log)),
    ),
  );
  const configWatcher = vscode.workspace.createFileSystemWatcher(
    "**/{pyproject.toml,wintestkit.yaml,wintestkit.local.yaml,wintestkit.local.toml}",
  );
  // A watcher event is not an edit: indexers, scanners and sync clients touch files without
  // changing them, which must not restart the server. Only different content does.
  const configChanges = new ConfigChanges();
  const configReload = new ConfigReload({
    projects,
    servers,
    changes: configChanges,
    // The settings page restarts the server itself once its save is done.
    saving: (key) => savingSettings.has(key),
    enabled: () => vscode.workspace.isTrusted && enablement.enabled,
    onChanged: () => setup.refresh(),
    onError: (error) => log.error("Configuration reload failed: " + String(error)),
  });
  configReload.projectsChanged();
  const reloadConfig = (uri: vscode.Uri) => configReload.fileChanged(uri);
  context.subscriptions.push(
    projects.onDidChange(() => configReload.projectsChanged()),
    configWatcher,
    configWatcher.onDidCreate(reloadConfig),
    configWatcher.onDidChange(reloadConfig),
    configWatcher.onDidDelete(reloadConfig),
    configReload,
  );
  const discovery = new DiscoveryStore(projects, servers, log);
  const checks = new CheckResultsStore(discovery, status);
  // Neither command is in package.json: nothing lets the user choose the flow that opens a page yet.
  const checkAfterFlow = new CheckAfterFlow(projects, discovery, context.workspaceState);
  const projectSweep = new ProjectSweep(projects, discovery, servers, context.workspaceState);
  const flows = new FlowRuns(projects, discovery, servers, log, (file, name) => checkAfterFlow.afterFlow(file, name));
  const lenses = new CodeLenses(projects, discovery, checks, flows, preferences, status);
  const unused = new UnusedDefinitions(projects, discovery);
  const elementPreviews = new ElementPreviews(discovery, log, () => enablement.enabled, checks);
  const presence = new PagePresenceStore(projects, discovery, servers, log, status);
  const elements = new ElementsTree(
    projects,
    discovery,
    checks,
    flows,
    context,
    reports,
    unused,
    setupMonitor,
    elementPreviews,
    presence,
    status,
  );
  context.subscriptions.push(
    presence,
    elements,
    new SidebarView(context.extensionUri, setup, elements),
    flows,
    checkAfterFlow,
    projectSweep,
    unused,
  );
  const spy = new SpyView(projects, servers, context.extensionUri, log, setupMonitor, context.workspaceState, preferences);
  context.subscriptions.push(spy);
  if (enablement.enabled) void spy.restoreProperties();
  // Test Target shows the same numbers: read them again when the Spy sees one change.
  spy.onSessionsChanged = () => void status.refresh();
  context.subscriptions.push(
    registerInsertElement(projects, discovery, log),
  );
  const tests = new TestController(projects, discovery, log, reports, {
    cleared: (project) => status.clearAttachFailure(project),
    notRunning: (project) => status.recordAttachFailure(project),
    environment: async (project): Promise<Record<string, string>> => {
      const elevated = status.applicationState(project)?.elevated
        ?? await servers.get(project).then(({ client }) => client.request<AppStatusResult>("app.status"))
          .then((app) => app.elevated, (error) => { log.warn(String(error)); return undefined; });
      // An administrator VS Code gives a run its rights, and so the app, unless the run is told not to.
      return elevated
        ? { WTK_APP_ELEVATED: startsAsAdministrator(project.root, (await readConfiguration(project.root)).launch, true) ? "1" : "0" }
        : {};
    },
  }, servers, spy, preferences);
  context.subscriptions.push(
    new PytestConflict(projects, context.workspaceState, log, preferences),
  );
  context.subscriptions.push(tests);
  context.subscriptions.push(registerClearResults(() => tests.prepareClearResults()));
  context.subscriptions.push(
    lenses,
    checks,
    new CheckDecorations(checks),
    new FlowFailureMarks(flows),
    new HighlightCommands(projects, discovery, servers, checks, log, preferences),
    elementPreviews,
    new RelocationActions(checks),
  );
  context.subscriptions.push(servers, status, projects, discovery);
  let previousProjects: readonly Project[] = [];
  context.subscriptions.push(
    projects.onDidChange((current) => {
      for (const project of previousProjects) {
        if (
          !current.some(
            (candidate) =>
              candidate.root.toString() === project.root.toString(),
          )
        )
          void servers
            .release(project)
            .catch((error) => log.error(String(error)));
      }
      previousProjects = current;
      void status.refresh();
    }),
  );
  /**
   * The folder setup steps work on. Installing the package and checking the machine come before there
   * is a project, so this falls back to the workspace folder (asking when there are several).
   */
  const setupFolder = async (target?: vscode.TreeItem): Promise<vscode.Uri | undefined> => {
    const project = target?.resourceUri
      ? projects.projectFor(target.resourceUri)
      : currentProject();
    if (project) return project.root;
    const folders = vscode.workspace.workspaceFolders ?? [];
    if (folders.length <= 1) {
      if (!folders.length)
        await vscode.window.showInformationMessage("Open a workspace folder first.");
      return folders[0]?.uri;
    }
    const active = vscode.window.activeTextEditor?.document.uri;
    const own = active && vscode.workspace.getWorkspaceFolder(active);
    if (own) return own.uri;
    const picked = await vscode.window.showQuickPick(
      folders.map((folder) => ({ label: folder.name, description: folder.uri.fsPath, folder })),
      { placeHolder: "Choose the folder to set up" },
    );
    return picked?.folder.uri;
  };
  const withProject = async (
    action: (project: Project) => Promise<unknown>,
    target?: vscode.TreeItem,
    propagateErrors = false,
    failureMessage = () => "Couldn't complete that action. Try again.",
  ): Promise<void> => {
    const project = target?.resourceUri
      ? projects.projectFor(target.resourceUri)
      : currentProject();
    if (!project) {
      if (propagateErrors) throw new Error("Open a WinTestKit project first.");
      await vscode.window.showInformationMessage(
        "Open a WinTestKit project first.",
      );
      return;
    }
    try {
      await action(project);
    } catch (error) {
      if (propagateErrors) throw error;
      log.error(String(error));
      const data = (error as { data?: { code?: unknown; title?: unknown; actions?: unknown } })?.data;
      if (typeof data?.code === "string" && typeof data.title === "string" && Array.isArray(data.actions)) {
        const { managedFailure } = await import("./spy/managedSession");
        const { showFailure } = await import("./errorActions");
        const failure = managedFailure(error);
        const connection = await servers.get(project).catch(() => undefined);
        const appStatus = await connection?.client.request<AppStatusResult>("app.status", {}).catch(() => undefined);
        await showFailure(failure, { failure, appUnderTest: !!failure.pid && !!appStatus?.pids.includes(failure.pid), python: connection?.python, output: log, isAppRunning: async () => (await connection?.client.request<AppStatusResult>("app.status", {}))?.running !== false, local: async actionId => { if (actionId === "retry") await action(project); } });
      } else await plainFailure(failureMessage(), error, log);
    } finally {
      await status.refresh();
    }
  };
  /**
   * Asks, then restarts VS Code as administrator. `choose` ticks the administrator checkbox for when it is back;
   * `reading` when only the Spy needs the rights, for an app that isn't the tested one.
   */
  const offerRestart = async (project: Project, name: string, { choose = false, reading = false } = {}): Promise<void> => {
    const { message, detail, button } = restartQuestion(name, reading);
    if (await vscode.window.showWarningMessage(message, { modal: true, detail }, button) !== button) return;
    try {
      const { python } = await servers.get(project);
      if (choose) await chooseAdministrator(project.root, true);
      await restartAsAdministrator(python, context);
    } catch (error) {
      await plainFailure("Couldn't restart VS Code as administrator. Close it, right-click its icon and choose Run as administrator.", error, log);
    }
  };
  const changeApp = (
    methods: string[],
    target?: vscode.TreeItem,
    propagateErrors = false,
    administrator = false,
  ) => {
    let name = "the application";
    let action: "launch" | "restart" | "close" =
      methods.length > 1 ? "restart" : methods[0] === "app.close" ? "close" : "launch";
    return withProject(async (project) => {
      const config = await readConfiguration(project.root);
      name = friendlyApp(config);
      if (methods.length > 1 || administrator) {
        if (
          typeof config["app.path"] !== "string" ||
          !config["app.path"].trim()
        )
          throw new Error(
            `Choose the .exe of the app before ${administrator ? "starting it as administrator" : "restarting it"}.`,
          );
      }
      const connection = await servers.get(project);
      const before = await connection.client.request<AppStatusResult>("app.status");
      if (administrator && !before.elevated)
        return offerRestart(project, name, { choose: effectiveRunMode(project.root, config.launch) !== "attach" });
      if (administrator && before.running) {
        methods = ["app.close", "app.launch"];
        action = "restart";
      }
      const closing = methods.includes("app.close");
      if (closing && before.appElevated && !before.elevated) {
        void vscode.window.showWarningMessage(`WinTestKit can't close ${name}. ${blockedText(name)}`, "Restart as administrator")
          .then((choice) => choice && offerRestart(project, name));
        return;
      }
      // An administrator VS Code gives every app its rights, unless it is told not to.
      const rights = before.elevated ? { elevated: administrator || startsAsAdministrator(project.root, config.launch, true) } : {};
      if (closing) {
        const [question, button] = action === "restart"
          ? [`Restart ${name}? Its windows close and unsaved work is lost.`, "Restart"]
          : [`Closing ${name} will close all its windows and lose unsaved work. Close ${name}?`, `Close ${name}`];
        if (await vscode.window.showWarningMessage(question, { modal: true }, button) !== button) return;
      }
      const startupTimeout = appRpcTimeoutMs(
        config["app.startup_timeout"],
        30,
        "app.startup_timeout",
      );
      const closeTimeout = appRpcTimeoutMs(
        config["app.close_timeout"],
        10,
        "app.close_timeout",
      );
      const starting = connection.client.onNotification(
        "app.starting",
        (value) => {
          const stage = (value as { stage?: string } | undefined)?.stage;
          if (stage === "process" || stage === "window")
            status.setStage(project, stage);
        },
      );
      try {
        for (const method of methods) {
          const closing = method === "app.close";
          status.beginTransition(
            project,
            closing ? "stopping" : "starting",
            closing ? undefined : startupTimeout - RPC_TIMEOUT_OVERHEAD_SECONDS * 1000,
            action,
          );
          await connection.client.request(method, closing ? {} : rights, closing ? closeTimeout : startupTimeout);
        }
        status.endTransition(project);
      } catch (error) {
        status.endTransition(project, {
          action,
          message: errorText(error),
          ...(error instanceof RpcError && error.code === -32005
            ? { environment: true }
            : {}),
        });
        // The app always runs as administrator, so nothing can start it from here.
        if (!propagateErrors && errorType(error) === "ElevationError" && !before.elevated) return offerRestart(project, name);
        throw error;
      } finally {
        starting.dispose();
      }
      await spy.refreshForProject(project);
    }, target, propagateErrors, () => `Couldn't ${action} ${name}. Check the details and try again.`);
  };
  const manifest = context.extension.packageJSON as ExtensionManifest;
  const reviews = new DiagnosticsReviews();
  context.subscriptions.push(reviews);
  const implemented: Record<string, (target?: vscode.TreeItem, ...args: unknown[]) => unknown> = {
    "wintestkit.chooseApp": () => setup.chooseApp(),
    "wintestkit.chooseCompanions": () => setup.pickCompanions(),
    "wintestkit.openSetup": () => setupMonitor.show(),
    "wintestkit.startSpyTour": async () => {
      setupMonitor.startSpyTour();
      await vscode.commands.executeCommand("wintestkit.spy.focus");
    },
    "wintestkit.setup.recheck": () => setupMonitor.recheck(),
    "wintestkit.createVenv": (target: unknown) => setup.createVenv(target instanceof vscode.Uri ? target : undefined),
    "wintestkit.installCompatiblePackage": (target: unknown) => setup.installPackage(target instanceof vscode.Uri ? target : undefined, true),
    "wintestkit.selectInterpreter": (target: unknown) => setup.pickInterpreter(target instanceof vscode.Uri ? target : undefined),
    "wintestkit.updateExtension": () => checkForUpdates(manifest.version, log),
    "wintestkit.mcpPrompt": async () => {
      const folder = await setupFolder();
      if (folder)
        await showMcpPrompt(folder).catch((error) => plainFailure("Couldn't prepare the MCP prompt. Try again.", error, log));
    },
    "wintestkit.enable": async () => {
      await enablement.set(true);
      await setupMonitor.reveal();
    },
    "wintestkit.disable": () => enablement.set(false),
    "wintestkit.openTesting": () =>
      vscode.commands.executeCommand("workbench.view.testing.focus"),
    "wintestkit.elements.refresh": () => projects.refresh(),
    "wintestkit.showOutput": () => log.show(),
    "wintestkit.saveDiagnostics": () => saveDiagnostics(context, currentProject()?.root, () => ({ server: currentProject() ? servers.diagnostics(currentProject()!) : "no project", spy: spy.diagnostics() }), preferences, reviews).catch((error) => plainFailure("Couldn't save diagnostics. Try again.", error, log)),
    "wintestkit.saveDiagnosticsZip": (page?: unknown) => reviews.save(page as vscode.Uri | undefined).catch((error) => plainFailure("Couldn't save the diagnostics zip. Try again.", error, log)),
    "wintestkit.openReport": () => reports.open(currentProject()),
    "wintestkit.exportReport": () => reports.exportHtml(currentProject()),
    "wintestkit.openPreviousReport": () => reports.openPrevious(),
    "wintestkit.openRunReport": (...args: unknown[]) => {
      const item = testItemFrom(args) as vscode.TestItem | undefined;
      const name = runNameFrom(args);
      const target = item && tests.reportTarget(item);
      // Without a run name nothing identifies the row's run, so let the user choose rather than guess.
      return name
        ? reports.openRun(name, target?.project.root.toString(), target?.nodeid)
        : reports.openPrevious();
    },
    "wintestkit.openTestReport": (...args: unknown[]) => {
      const item = testItemFrom(args) as vscode.TestItem | undefined;
      const target = item && tests.reportTarget(item);
      return reports.openTest(target?.project, target?.nodeid);
    },
    "wintestkit.launchApp": (target) => changeApp(["app.launch"], target),
    "wintestkit.launchAppStrict": (target) =>
      changeApp(["app.launch"], target, true),
    "wintestkit.launchAppAsAdministrator": (target) => changeApp(["app.launch"], target, false, true),
    "wintestkit.toggleAdministrator": (target) => withProject(async (project) => {
      const config = await readConfiguration(project.root);
      if (!status.applicationState(project)?.elevated) return offerRestart(project, friendlyApp(config), { choose: true });
      await chooseAdministrator(project.root, !startsAsAdministrator(project.root, config.launch, true));
    }, target),
    "wintestkit.restartAsAdministrator": (target, name) => withProject(async (project) => {
      const app = friendlyApp(await readConfiguration(project.root));
      await offerRestart(project, typeof name === "string" ? name : app, { reading: typeof name === "string" && name !== app });
    }, target),
    "wintestkit.closeApp": (target) => changeApp(["app.close"], target),
    "wintestkit.restartApp": (target) =>
      changeApp(["app.close", "app.launch"], target),
    "wintestkit.refreshApp": (target) =>
      withProject((project) => spy.refreshForProject(project), target, false, () => "Couldn't refresh the Spy. Try again."),
    "wintestkit.restartServer": () =>
      withProject(async (project) => {
        await servers.restart(project);
        vscode.window.setStatusBarMessage("$(check) WinTestKit server restarted", 6000);
      }, undefined, false, () => "Couldn't restart WinTestKit. Try again."),
    "wintestkit.runDoctor": async (target) => {
      const folder = await setupFolder(target);
      if (folder)
        await runTerminal(folder, ["-m", "wintestkit", "--root", folder.fsPath, "doctor"], "Check Environment").catch(
          (error) => plainFailure("Couldn't check the setup. Try again.", error, log),
        );
    },
  };
  context.subscriptions.push(
    vscode.commands.registerCommand(
      "wintestkit.launchAppStrict",
      (target?: vscode.TreeItem) => implemented["wintestkit.launchAppStrict"](target),
    ),
    vscode.commands.registerCommand(
      "wintestkit.toggleAdministrator",
      (target?: vscode.TreeItem) => implemented["wintestkit.toggleAdministrator"](target),
    ),
    vscode.commands.registerCommand(
      "wintestkit.restartAsAdministrator",
      (target?: vscode.TreeItem, name?: string) => implemented["wintestkit.restartAsAdministrator"](target, name),
    ),
  );
  void onDidChangeInterpreter((folder) => {
    for (const project of projects.all) {
      if (
        !folder ||
        vscode.workspace.getWorkspaceFolder(project.root)?.uri.toString() ===
          folder.toString()
      )
        void servers
          .restartIfInterpreterChanged(project)
          .catch((error) => log.error(String(error)));
    }
  })
    .then((subscription) => {
      if (activeServers === servers) context.subscriptions.push(subscription);
      else subscription.dispose();
    })
    .catch((error) => log.error(String(error)));
  context.subscriptions.push(
    vscode.workspace.onDidChangeConfiguration((event) => {
      // Only servers already running need the new setting; the others read it when they start.
      for (const project of projects.all)
        if (
          event.affectsConfiguration("wintestkit.pythonPath", project.root) ||
          event.affectsConfiguration("wintestkit.server.logLevel", project.root)
        )
          void servers
            .restartIfStarted(project)
            .catch((error) => log.error(String(error)));
    }),
  );

  // Only the commands handled here: the views and editors register their own, and a second registration stops activation.
  for (const contribution of manifest.contributes.commands) {
    const handler = implemented[contribution.command];
    if (!handler) continue;
    context.subscriptions.push(vscode.commands.registerCommand(contribution.command, (target?: vscode.TreeItem, ...args: unknown[]) =>
      enablement.enabled || WORKS_WHILE_OFF.has(contribution.command) ? handler(target, ...args) : offerEnable()));
  }

  void vscode.commands.executeCommand(
    "setContext",
    "wintestkit.hasProject",
    false,
  );
  void vscode.commands.executeCommand(
    "setContext",
    "wintestkit.appRunning",
    false,
  );
  void vscode.commands.executeCommand(
    "setContext",
    "wintestkit.picking",
    false,
  );
  void projects.refresh();
  return { projects, discovery, tests, checks, elements, spy, setup, unused, reports, computeInsertion };
}

let activeServers: ServerManager | undefined;
export async function deactivate(): Promise<void> {
  const servers = activeServers;
  activeServers = undefined;
  await servers?.shutdown();
}
