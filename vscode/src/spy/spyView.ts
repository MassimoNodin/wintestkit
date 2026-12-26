import { availableActions, labelFor, runAction, type ErrorAction } from "../errorActions";
import { settingFile } from "../settings/files";
import { CompatibilityError } from "../compatibility";
import { ManagedPanel } from "./managedPanel";
import type { Preferences, PreferenceKey } from "../preferences";
import * as os from "node:os";
import { SpyTrace } from "./trace";
import { plainFailure } from "../plainFailure";
import { recoverStoppedApp } from "../editor/appRecovery";
import { inspectorUse, readSessionCounts } from "../inspectorUse";
import { isManagedNodeId, isManagedSource, ManagedInspector, managedFailure } from "./managedSession";
import { randomBytes } from "node:crypto";
import { readFile } from "node:fs/promises";
import * as vscode from "vscode";
import { currentProject, type Projects } from "../projects";
import { registerWhenOn } from "../enablement";
import { ServerManager, type Project } from "../server/serverManager";
import { JsonRpcClient, RpcError } from "../server/jsonrpc";
import type {
  AppStatusResult,
  DefinitionMatch,
  ElementLocateResult,
  InitializeResult,
  InspectChildrenResult,
  ManagedProcessIdentity,
  InspectCoverageResult,
  InspectDefinitionsResult,
  InspectActionsResult,
  InspectActResult,
  InspectPageBoxesNotification,
  InspectPageBoxOpenedNotification,
  InspectParentBoxesNotification,
  InspectPropertiesResult,
  InspectRefreshResult,
  InspectSearchResult,
  InspectShowParentsResult,
  NodeInfo,
  SearchMatch,
  SpyHoverNotification,
  SpyBlockedNotification,
  SpyOutOfScopeNotification,
  SpyPickedNotification,
  Suggestion,
} from "../protocol/generated";
import { searchWindow, searchWindows, windowsToSearch } from "./appSearch";
import {
  DEFAULT_BASIC_PROPERTIES,
  MAX_BASIC_PROPERTIES,
  basicUiaNames,
} from "./basicProperties";
import {
  MAX_TREE_WIDTH,
  MIN_TREE_WIDTH,
  parseSpyRequest,
  type SpyRequest,
  type SpyResponse,
} from "./messages";
import type { SetupMonitor } from "../setup/monitor";
import { ADMINISTRATOR_SHIELD, executableIcon } from "../settings/appIcon";
import { readApplicationIcons } from "./appIcons";
import { livePreviewImages } from "./objectPreviews";
import { PreviewViewer } from "./previewViewer";
import { bestMatch, matchManagedIdentity, describeSegment, parseSelectionPath, processSegment, segmentOf, type PathSegment } from "./selectionPath";
import * as path from "node:path";
class RevealSuperseded extends Error {}
/** Runs one named step of a loading task: the view shows its name while it runs. */
type LoadingPhase = <Value>(label: string, work: () => Promise<Value>) => Promise<Value>;

/** An element definition: its file, and its name from the page through any components. */
interface DefinitionTarget { file: string; qualname: string }

/** A node to select in the tree; one that was clicked in the app also has its point. */
type RevealTarget = Omit<SpyPickedNotification, "suggestion" | "point"> & Partial<Pick<SpyPickedNotification, "suggestion" | "point">> & {
  /** Said under the tree about why this object is selected. */
  note?: string;
};

const SPY_OPEN_WAIT_MS = 15_000;

/** Whether the Spy webview has asked for its tree: a selection made before that is lost. */
class TreeAsked {
  private asked = false;
  private readonly waiting = new Set<() => void>();
  /** A new webview starts empty. Who already waits, waits for that one: focusing the Spy can return before its view exists. */
  restart(): void { this.asked = false; }
  done(): void {
    this.asked = true;
    for (const resolve of this.waiting) resolve();
    this.waiting.clear();
  }
  wait(): Promise<void> {
    if (this.asked) return Promise.resolve();
    return new Promise((resolve, reject) => {
      const settle = () => { clearTimeout(timer); resolve(); };
      const timer = setTimeout(() => { this.waiting.delete(settle); reject(new Error("The Spy view did not open in time.")); }, SPY_OPEN_WAIT_MS);
      this.waiting.add(settle);
    });
  }
}

/** Retry only contention with earlier inspector work; the budget includes time spent in later RPCs. */
export const PICK_BUSY_WAIT_MS = 10_000;
export async function retryRevealBusy<T>(work: () => Promise<T>, live: () => boolean, phase: <V>(label: string, work: () => Promise<V>) => Promise<V>, budget = PICK_BUSY_WAIT_MS, window: { deadline?: number } = {}): Promise<T> {
  let deadline = 0, attempts = 0, last: unknown;
  while (true) {
    if (!live()) throw new RevealSuperseded();
    try {
      if (!deadline) return await work();
      const remaining = deadline - Date.now();
      if (remaining <= 0) throw last;
      let timer: ReturnType<typeof setTimeout> | undefined;
      try { return await Promise.race([work(), new Promise<never>((_, reject) => { timer = setTimeout(() => reject(last), remaining); })]); }
      finally { if (timer) clearTimeout(timer); }
    } catch (error) {
      if (!live()) throw new RevealSuperseded();
      const failure = managedFailure(error);
      if (!((failure.code === "busy") || (["dispatcherUnavailable", "timeout"].includes(failure.code) && ["earlierWorkRunning", "queueWait", "busy"].includes(failure.reason ?? "")))) throw error;
      if (!deadline) deadline = window.deadline ??= Date.now() + budget;
      last = error;
      const remaining = deadline - Date.now();
      if (remaining <= 0) throw error;
      const delay = Math.min([150, 300, 500][Math.min(attempts++, 2)], remaining);
      await phase(failure.hint || "Waiting for an earlier inspector request to finish…", () => new Promise<void>((resolve) => setTimeout(resolve, delay)));
    }
  }
}


/** The only requests the Properties side panel may send; it mirrors the tree and must never drive it. */
/** Add to page lists every page in the usual order when the pages of the window take longer than this. */
const WINDOW_PAGES_WAIT_MS = 3000;
const PROPERTIES_REQUESTS: ReadonlySet<string> = new Set(["copy", "basicProperty", "resetBasicProperties", "generateLocator", "addToPage", "openPreview", "retryPreview", "showProperties", "openSpy", "tour", "select", "highlight", "openDefinition", "upgradePackage", "openInspectorSettings", "liveActions", "liveAct", "pickDropTarget", "stopPick"]);
/** How long Open Properties waits for the view to be visible and ready before saying it could not open it. */
const PROPERTIES_OPEN_TIMEOUT_MS = 5000;
const PROPERTIES_HISTORY_LIMIT = 2000;
const ELEMENT_GONE = "No preview: this element is gone. Refresh Spy or pick it again.";
/** An action types and clicks for as long as its arguments say, so it may take longer than any other request. */
const ACTION_TIMEOUT_MS = 120_000;
const TESTS_RUNNING = "Tests are running. Try again when they finish.";
/** Why an action, or the list of them, did not come through, for the Methods tab. */
const actionFailure = (error: unknown): string => error instanceof RpcError && error.code === -32005
  ? "This element is gone (its window may have closed). Refresh Spy or pick it again."
  : error instanceof Error ? error.message : String(error);
/** What follows in a preview's reason is technical: the view keeps it for the tooltip. The server writes reasons the same way. */
const PREVIEW_DETAILS = "\nDetails: ";
// 2 s, 4 s, 8 s, then every 10 s: about two minutes in all.
const DETAILS_RETRY_LIMIT = 13;
/** The action that turns on Other apps: the tree and the picker then cover every app. */
export const SHOW_OTHER_APPS = "Show Other Apps";
/** Refused Ctrl+Clicks this soon after the last explained one are not explained again. */
const OUT_OF_SCOPE_QUIET_MS = 1500;

type SpyConnection = { client?: JsonRpcClient; revision: number };

export class SpyView implements vscode.WebviewViewProvider, vscode.Disposable {
  private readonly trace = new SpyTrace((file) => {
    if (this.preferences.get("spy.traceFile") !== file) return;
    void this.preferences.set("spy.traceFile", "").then(() => vscode.window.showWarningMessage("Couldn't write the Spy trace. Start it again and choose another file."));
  });
  private view?: vscode.WebviewView;
  private propertiesView?: vscode.WebviewView;
  private propertiesSubscriptions: vscode.Disposable[] = [];
  private propertiesReady = false;
  // Auto-reveal bookkeeping for the right sidebar. VS Code only creates that webview once it is shown, and a
  // collapsed secondary sidebar never resolves it, so Spy reveals it once itself, without keeping the focus.
  private propertiesRevealed = false;
  private propertiesRevealing?: Promise<void>;
  private propertiesWasVisible = false;
  private propertiesShowRequested = false;
  /** The user hid or closed the sidebar after seeing it, so Spy must leave it alone until they show it again. */
  private propertiesDismissed = false;
  private propertiesHistory: SpyResponse[] = [];
  private addingToPage = false;
  /** Open Properties requests waiting for the view to be visible and ready. */
  private propertiesWaiters: (() => void)[] = [];
  private currentPreview?: Extract<SpyResponse, { type: "objectPreview" }>;
  private currentTour?: Extract<SpyResponse, { type: "tour" }>;
  private previewRevision = 0;
  private readonly treeLoadErrors = new WeakSet<object>();
  private managedSnapshot?: unknown;
  private extrasActive = false;
  private tutorialEpoch = 0;
  private tutorialPrepared = false;
  private tutorialSnapshot: SpyResponse[] = [];
  private tutorialError?: string;
  private tutorialPreparation?: Promise<void>;
  /** What the tour's objects belong to, said on its first card. */
  private tutorialNote?: string;
  private client?: JsonRpcClient;
  private project?: Project;
  /** The shield Windows shows for administrator rights, read once. */
  private shield?: Promise<string | undefined>;
  private picking = false;
  private pausedPickSelection?: string;
  private appRunning = false;
  private targetName?: string;
  private appName?: string;
  /** The selected object's route from its root window, kept so a reload can select it again. */
  private selectionPath?: PathSegment[];
  private selectionProject?: string;
  /** Set for the one refresh that follows a change of scope: that is not a reload of the same view. */
  private skipRestore = false;
  /** Set when toggling Other apps with an object selected: it is selected again if its process is still listed. */
  private restoreIfListed = false;
  /** The object the webview shows details for, which a requested locator must belong to. */
  private selectedNodeId?: string;
  private pickedPoint?: { x: number; y: number; nodeId: string };
  private readonly previewViewer = new PreviewViewer();
  /** Whether the tree on screen was read from the current project and is still usable. */
  private loaded = false;
  private appPids: number[] = [];
  /** Processes of the app's companions (app.companions): the selected app includes their windows. */
  private companionPids: number[] = [];
  /** The companions' program names, without .exe. */
  private companionNames: string[] = [];
  private appLaunchable = false;
  private showOtherApps = true;
  /** The server picks only from the tree's scope (spy.start includeOtherApps) and reports refused clicks. */
  private spyScope = false;
  /** The server can outline an object's parents (inspect.showParents). */
  private parentBoxes = false;
  /** The object whose parent boxes were last requested and not hidden since. */
  private boxedNodeId?: string;
  /** The last request for parent boxes failed; tried again once a busy application answers. */
  private boxesFailed = false;
  private boxesRequest = 0;
  /** The server can outline what the open page defines (inspect.showPageBoxes). */
  private pageBoxes = false;
  /** The tree and the processes that the page boxes were asked for; undefined while they are hidden. */
  private pageBoxesFor?: string;
  /** The server can list and perform the actions of an object (inspect.actions, inspect.act). */
  private liveActions = false;
  /** An action is running in the app. */
  private acting = false;
  /** The object that the running pick finds a drop target for; undefined while a pick selects what is clicked. */
  private dropPickFor?: string;
  /** The open pages as the server last reported them. */
  private openPages?: InspectPageBoxesNotification;
  /** Counts the Ctrl+Clicks on page boxes: only the last one is revealed. */
  private boxClick = 0;
  /** When a refused Ctrl+Click was last explained: a double-click does not stack two notifications. */
  private outOfScopeShownAt = 0;
  /** The tree kind the loaded tree was read in; a different setting reloads it. */
  private treeInUse: "objects" | "visual" = "objects";
  private treeProcesses = new Map<string, ManagedProcessIdentity>();
  private disconnectedProcess?: { project: string; process: ManagedProcessIdentity };
  private treeTokens = new Map<string, string>();
  private revision = 0;
  private scopeRevision = 0;
  private selection = 0;
  private managedInspector?: ManagedInspector;
  diagnostics(): unknown { return { visible: this.view?.visible ?? false, managedState: this.managedInspector?.state ?? "not active", lastFailure: this.managedInspector?.failure }; }
  private managedPanel?: ManagedPanel;
  private pickRevision = 0;
  private pickSession?: string;
  private refreshing?: Promise<void>;
  private refreshKey?: string;
  private coveragePending = new Set<string>();
  private coverageWorker?: { generation: number; promise: Promise<void> };
  private taskId = 0;
  /** Counts the searches of the app: only the newest one is shown. */
  private search = 0;
  /** What the newest search found, by node id. */
  private readonly found = new Map<string, NodeInfo>();
  private connecting?: {
    root: string;
    scopeRevision: number;
    promise: Promise<SpyConnection>;
  };
  private disposed = false;
  private suggestion?: Suggestion;
  private generatingLocatorFor?: number;
  // The definitions last shown for the selected object, in the order sent, so the panel can ask to open one.
  // Several matches may share an id: one declaration mounted twice is bound twice, so the position tells them apart.
  private definitionTargets: DefinitionMatch[] = [];
  // Tree nodes the panel currently shows, so markers can be refreshed after a page file is saved.
  private loadedNodeIds = new Set<string>();
  private coverageRun = 0;
  /** Picks being revealed: coverage waits, because it shares the server's inspection worker with the reveal's tree pages. */
  private revealing = 0;
  private coverageTimer?: NodeJS.Timeout;
  private keepaliveTimer?: NodeJS.Timeout;
  private processTimer?: NodeJS.Timeout;
  private capabilities: InitializeResult["capabilities"];
  private countingSessions = false;
  /** The counts the tree shows, as sent; unset when it has to be told again. */
  private shownSessions?: string;
  private attachedSession?: string;
  /** Called when the number of inspector connections shown in the tree changes, so other views can follow. */
  onSessionsChanged?: () => void;
  private rootNodes: NodeInfo[] = [];
  private retryTimer?: NodeJS.Timeout;
  private retryRunning = false;
  private retryWanted = false;
  private managedRetryNeeded = false;
  private treeRetryNeeded = false;
  private detailsBusy = false;
  private retryGeneration = 0;
  private retryAttempt = 0;
  private recovering = false;
  private expandedPaths: PathSegment[][] = [];
  private readonly treeAsked = new TreeAsked();
  private recoveryAttempts = new Map<string, number>();
  private recoveryFailures = new Set<string>();
  private recoveryProcess?: ManagedProcessIdentity;
  private notifications: vscode.Disposable[] = [];
  private viewSubscriptions: vscode.Disposable[] = [];
  private readonly subscriptions: vscode.Disposable[];
  constructor(
    private readonly projects: Projects,
    private readonly servers: ServerManager,
    private readonly extensionUri: vscode.Uri,
    private readonly log: vscode.LogOutputChannel,
    private readonly setup: SetupMonitor | undefined,
    private readonly memory: vscode.Memento | undefined,
    private readonly preferences: Preferences,
  ) {
    this.subscriptions = [
      ...(setup ? [setup.onDidChange(() => this.syncTour()), setup.installer.onDidChange(() => this.post({ type: "packageInstalling", busy: setup.installer.busy }))] : []),
      // Keep the tree when the panel tab is hidden: a recreated webview would reload everything.
      vscode.window.registerWebviewViewProvider("wintestkit.spy", this, {
        webviewOptions: { retainContextWhenHidden: true },
      }),
      vscode.window.registerWebviewViewProvider("wintestkit.properties", { resolveWebviewView: (view) => this.resolvePropertiesView(view) }, { webviewOptions: { retainContextWhenHidden: true } }),
      registerWhenOn(projects, "wintestkit.spy.startPick", async () => {
        await vscode.commands.executeCommand("wintestkit.spy.focus");
        await this.safe(() => this.startPick());
      }),
      registerWhenOn(projects, "wintestkit.spy.refresh", () =>
        this.safe(() => this.refresh()),
      ),
      registerWhenOn(projects, "wintestkit.spy.resetBasicProperties", () =>
        this.safe(() => this.resetBasicProperties()),
      ),
      vscode.commands.registerCommand(
        "wintestkit.spy.revealRelocation",
        (path: string) => this.safe(() => this.revealRelocation(path)),
      ),
      vscode.commands.registerCommand("wintestkit.spy.revealDefinition", (target: DefinitionTarget) => this.findInSpy(target)),
      registerWhenOn(projects, "wintestkit.spy.startTrace", () => this.startTrace()),
      registerWhenOn(projects, "wintestkit.spy.stopTrace", () => this.stopTrace()),
      registerWhenOn(projects, "wintestkit.spy.resetGetterConsent", () => this.resetGetterConsent()),
      registerWhenOn(projects, "wintestkit.spy.viewOptions", () => this.viewOptions()),
      projects.onDidChange(() => {
        if (this.view?.visible) void this.safe(() => this.refreshIfStale());
      }),
      preferences.onDidChange((key) => {
        if (key === "spy.traceFile") { this.configureTrace(); this.syncContexts(); }
        if (key === "spy.readGettersWithoutAsking") {
          this.managedPanel?.consentPreferenceChanged(preferences.get(key));
          this.syncContexts();
        }
        if (["spy.showTemplateParts", "spy.showParentBoxes", "spy.showPageBoxes", "spy.pageBoxesColor", "spy.basicProperties", "spy.showRefreshCounts"].includes(key)) this.state();
        if (key === "spy.pageBoxesColor" && this.pageBoxesFor !== undefined)
          void this.client?.request("inspect.colorPageBoxes", { color: preferences.get(key) }).catch((error: unknown) => this.log.warn("The page boxes could not be recolored: " + String(error)));
        if (key === "spy.showParentBoxes" && this.client && !this.parentBoxes && preferences.get(key))
          void vscode.window.showWarningMessage("Show parent boxes needs a newer wintestkit package in the project's Python environment.");
        if (key === "spy.showPageBoxes" && this.client && !this.pageBoxes && preferences.get(key))
          void vscode.window.showWarningMessage("Show page boxes needs a newer wintestkit package in the project's Python environment.");
        if (key === "spy.showTemplateParts" && this.loaded && this.treeKind() !== this.treeInUse) void this.safe(() => this.reloadTree());
        if (key === "spy.markDefinedObjects") {
          this.coverageRun++; this.coveragePending.clear(); clearTimeout(this.coverageTimer);
          if (this.markersEnabled()) this.scheduleCoverage();
          else this.post({ type: "coverage", nodeIds: [...this.loadedNodeIds], covered: {} });
        }
      }),
      vscode.workspace.onDidSaveTextDocument((document) => {
        if (document.languageId !== "python") return;
        this.scheduleCoverage();
        this.syncPageBoxes(true); // it may define other elements now
      }),
      // The example is this window, and it could not be read while another one was in front.
      vscode.window.onDidChangeWindowState((state) => {
        if (state.focused && this.tutorialError && this.tutorialActive()) void this.safe(() => this.retryTutorial());
      }),
      vscode.window.onDidChangeActiveTextEditor(() => {
        if (
          this.view?.visible &&
          this.currentProject()?.root.toString() !==
            this.project?.root.toString()
        )
          void this.safe(() => this.refresh());
      }),
      servers.onDidChange((project) => {
        if (project.root.toString() !== this.currentProject()?.root.toString())
          return;
        if (this.client) this.unbind();
        if (this.view?.visible && servers.state(project) === "ready") {
          void this.safe(async () => {
            const pending = this.refreshing ?? this.connecting?.promise;
            await pending?.catch(() => undefined);
            if (!this.disposed && this.view?.visible) await this.refresh();
          });
        }
      }),
    ];
    this.configureTrace();
    this.syncContexts();
  }
  private syncContexts(): void {
    void vscode.commands.executeCommand("setContext", "wintestkit.spyTracing", !!this.preferences.get("spy.traceFile"));
    void vscode.commands.executeCommand("setContext", "wintestkit.spyGettersAllowed", this.preferences.get("spy.readGettersWithoutAsking"));
  }
  private configureTrace(): void { this.trace.configure(this.preferences.get("spy.traceFile")); }
  private async startTrace(): Promise<void> {
    const file = await vscode.window.showSaveDialog({ title: "Save Spy trace as", defaultUri: vscode.Uri.file(this.preferences.get("spy.lastTraceFile") || path.join(os.homedir(), "wintestkit-spy-trace.jsonl")), filters: { "JSON lines": ["jsonl"], "All files": ["*"] } });
    if (!file) return;
    await this.preferences.set("spy.lastTraceFile", file.fsPath);
    await this.preferences.set("spy.traceFile", file.fsPath);
    const action = await vscode.window.showInformationMessage("Spy trace started. It can contain values read from your application.", "Stop Spy Trace");
    if (action === "Stop Spy Trace") await this.stopTrace();
  }
  private async stopTrace(): Promise<void> {
    await this.preferences.set("spy.traceFile", "");
    const action = await vscode.window.showInformationMessage("Spy trace stopped.", "Open Trace");
    const file = this.preferences.get("spy.lastTraceFile");
    if (action === "Open Trace" && file) await vscode.window.showTextDocument(await vscode.workspace.openTextDocument(vscode.Uri.file(file)));
  }
  private async resetGetterConsent(): Promise<void> {
    await this.preferences.set("spy.readGettersWithoutAsking", false);
    this.managedPanel?.revokeConsent();
    await vscode.window.showInformationMessage("Spy will ask before it reads property values.");
  }
  private async viewOptions(): Promise<void> {
    const toggles: Array<{ key: PreferenceKey; label: string }> = [
      { key: "spy.bringWindowToFront", label: "Bring window to front when highlighting" },
      { key: "spy.showTemplateParts", label: "Show template parts" },
      { key: "spy.showParentBoxes", label: "Show parent boxes" },
      { key: "spy.showPageBoxes", label: "Show page boxes" },
      { key: "spy.markDefinedObjects", label: "Mark objects defined in pages" },
      { key: "spy.showRefreshCounts", label: "Show refresh counts" },
      { key: "spy.readGettersWithoutAsking", label: "Read property values without asking" },
    ];
    for (;;) {
      const item = (entry: typeof toggles[number]) => ({ label: `${this.preferences.get(entry.key) ? "$(check)" : "$(circle-large-outline)"} ${entry.label}`, description: this.preferences.scopeOf(entry.key) === "workspace" ? "This workspace" : undefined, key: entry.key });
      const tracing = !!this.preferences.get("spy.traceFile");
      const selection = await vscode.window.showQuickPick([
        ...toggles.slice(0, -1).map(item), { label: "", kind: vscode.QuickPickItemKind.Separator }, item(toggles[toggles.length - 1]),
        { label: "Reset Basic view", action: "reset" }, { label: "", kind: vscode.QuickPickItemKind.Separator },
        { label: tracing ? "Stop Spy Trace" : "Start Spy Trace…", detail: this.preferences.get("spy.traceFile") || this.preferences.get("spy.lastTraceFile"), action: tracing ? "stop" : "start" },
      ], { title: "Spy View Options" });
      if (!selection) return;
      if ("key" in selection && selection.key) {
        const key = selection.key as typeof toggles[number]["key"];
        const enabled = !this.preferences.get(key);
        if (key === "spy.readGettersWithoutAsking" && enabled) {
          const answer = await vscode.window.showWarningMessage(
            "Let Spy always read property values?",
            { modal: true, detail: "Reading a value runs a little of the app's own code. In rare cases that can change something or freeze the app. You can turn this off in Spy View Options." },
            "Always read values",
          );
          if (answer !== "Always read values") continue;
        }
        await this.preferences.set(key as "spy.showTemplateParts", enabled);
      } else if ("action" in selection) {
        if (selection.action === "reset") await this.resetBasicProperties();
        else if (selection.action === "start") await this.startTrace();
        else if (selection.action === "stop") await this.stopTrace();
      }
    }
  }
  async resolveWebviewView(view: vscode.WebviewView): Promise<void> {
    this.viewSubscriptions.forEach((subscription) => subscription.dispose());
    this.view = view;
    this.loaded = false; // a new webview starts empty
    this.treeAsked.restart();
    if (this.tutorialActive()) this.extrasActive = true;
    const assets = vscode.Uri.joinPath(this.extensionUri, "media", "spy");
    const icons = vscode.Uri.joinPath(this.extensionUri, "media", "codicons");
    const shared = vscode.Uri.joinPath(this.extensionUri, "media", "tree");
    view.webview.options = {
      enableScripts: true,
      localResourceRoots: [assets, icons, shared],
    };
    const nonce = randomBytes(24).toString("hex");
    let html = await readFile(
      vscode.Uri.joinPath(assets, "spy.html").fsPath,
      "utf8",
    );
    for (const [name, value] of Object.entries({
      viewClass: "spy-view",
      cspSource: view.webview.cspSource,
      nonce,
      css: view.webview
        .asWebviewUri(vscode.Uri.joinPath(assets, "spy.css"))
        .toString(),
      treeLabelsJs: view.webview.asWebviewUri(vscode.Uri.joinPath(assets, "treeLabels.js")).toString(),
      treeCss: view.webview.asWebviewUri(vscode.Uri.joinPath(shared, "tree.css")).toString(),
      treeJs: view.webview.asWebviewUri(vscode.Uri.joinPath(shared, "tree.js")).toString(),
      actionsJs: view.webview.asWebviewUri(vscode.Uri.joinPath(assets, "actions.js")).toString(),
      js: view.webview
        .asWebviewUri(vscode.Uri.joinPath(assets, "spy.js"))
        .toString(),
      icons: view.webview
        .asWebviewUri(vscode.Uri.joinPath(icons, "codicon.css"))
        .toString(),
    }))
      html = html.replaceAll("{{" + name + "}}", value);
    if (this.disposed || this.view !== view) return;
    view.webview.html = html;
    this.updateKeepalive();
    if (view.visible) void this.revealProperties();
    this.viewSubscriptions = [
      view.webview.onDidReceiveMessage((value) => {
        const message = parseSpyRequest(value);
        if (message?.type === "disclosure") this.relayDisclosure(message, "spy");
        else if (message) {
          if (message.type !== "managedInvoke" && message.type !== "liveAct") this.trace.message("toHost", message);
          void this.safe(() => this.handle(message));
        }
      }),
      view.onDidChangeVisibility(() => {
        this.updateKeepalive();
        if (view.visible) {
          void this.revealProperties();
          void this.safe(() =>
            this.tutorialActive() ? this.restoreTutorial() : this.refreshIfStale(),
          );
        } else if (this.picking || this.pickSession) {
          // Only a running pick stops: otherwise hiding the view (say, behind Test Results)
          // would clear the selected element's .NET members.
          void this.safe(() => this.stopPick());
        }
      }),
      view.onDidDispose(() => {
        if (this.view !== view) return;
        this.view = undefined;
        this.treeAsked.restart();
        this.updateKeepalive();
        void this.safe(() => this.stopPick());
      }),
    ];
  }
  private async resolvePropertiesView(view: vscode.WebviewView): Promise<void> {
    this.propertiesSubscriptions.forEach((subscription) => subscription.dispose());
    this.propertiesView = view;
    this.propertiesReady = false;
    this.propertiesShowRequested = false;
    this.propertiesDismissed = false;
    this.propertiesWasVisible = view.visible;
    this.rememberProperties(view.visible);
    this.postPropertiesVisibility();
    const assets = vscode.Uri.joinPath(this.extensionUri, "media", "spy");
    const icons = vscode.Uri.joinPath(this.extensionUri, "media", "codicons");
    const shared = vscode.Uri.joinPath(this.extensionUri, "media", "tree");
    view.webview.options = { enableScripts: true, localResourceRoots: [assets, icons, shared] };
    const nonce = randomBytes(24).toString("hex");
    let html = await readFile(vscode.Uri.joinPath(assets, "spy.html").fsPath, "utf8");
    for (const [name, value] of Object.entries({
      viewClass: "properties-view", cspSource: view.webview.cspSource, nonce,
      css: view.webview.asWebviewUri(vscode.Uri.joinPath(assets, "spy.css")).toString(),
      treeLabelsJs: view.webview.asWebviewUri(vscode.Uri.joinPath(assets, "treeLabels.js")).toString(),
      treeCss: view.webview.asWebviewUri(vscode.Uri.joinPath(shared, "tree.css")).toString(),
      treeJs: view.webview.asWebviewUri(vscode.Uri.joinPath(shared, "tree.js")).toString(),
      actionsJs: view.webview.asWebviewUri(vscode.Uri.joinPath(assets, "actions.js")).toString(),
      js: view.webview.asWebviewUri(vscode.Uri.joinPath(assets, "spy.js")).toString(),
      icons: view.webview.asWebviewUri(vscode.Uri.joinPath(icons, "codicon.css")).toString(),
    })) html = html.replaceAll("{{" + name + "}}", value);
    if (this.disposed || this.propertiesView !== view) return;
    this.propertiesSubscriptions = [
      view.webview.onDidReceiveMessage((value) => {
        const message = parseSpyRequest(value);
        // A view that was closed meanwhile can still report ready; it no longer shows anything.
        if (!message || this.propertiesView !== view || this.disposed) return;
        if (message.type === "propertiesReady") {
          this.propertiesReady = true;
          if (this.currentTour) void view.webview.postMessage(this.currentTour);
          for (const item of this.propertiesHistory) void view.webview.postMessage(item);
          if (this.currentPreview) void view.webview.postMessage(this.currentPreview);
          if (this.managedSnapshot) void view.webview.postMessage(this.managedSnapshot);
          // Only now can Spy give the selected object to it.
          this.postPropertiesVisibility();
        } else if (message.type === "disclosure") this.relayDisclosure(message, "properties");
        else if (message.type === "errorAction" || message.type.startsWith("managed") || PROPERTIES_REQUESTS.has(message.type)) void this.safe(() => this.handle(message));
      }),
      view.onDidChangeVisibility(() => {
        this.rememberProperties(view.visible);
        this.propertiesShowRequested = false;
        if (view.visible) { this.propertiesWasVisible = true; this.propertiesDismissed = false; }
        else if (this.propertiesWasVisible && !this.propertiesRevealing) this.propertiesDismissed = true;
        this.postPropertiesVisibility(); this.updateKeepalive();
      }),
      view.onDidDispose(() => {
        if (this.propertiesView !== view) return;
        this.propertiesDismissed = true;
        this.propertiesView = undefined;
        this.updateKeepalive();
        this.propertiesReady = false;
        this.postPropertiesVisibility();
      }),
    ];
    view.webview.html = html;
    this.updateKeepalive();
  }
  private static readonly propertiesShownKey = "wintestkit.spy.propertiesShown";
  private rememberProperties(shown: boolean): void {
    void this.memory?.update(SpyView.propertiesShownKey, shown || undefined);
  }
  /**
   * Opens the Properties view again if it was showing when the window closed. VS Code brings back its side bars before
   * WinTestKit is switched on, finds no view there and leaves the side bar empty.
   */
  async restoreProperties(): Promise<void> {
    if (this.propertiesView || !this.memory?.get(SpyView.propertiesShownKey)) return;
    try {
      await vscode.commands.executeCommand("wintestkit.properties.focus", { preserveFocus: true });
    } catch (error) {
      this.log.error(`Could not show the Properties view: ${String(error)}`);
    }
  }
  /**
   * Makes the Properties view exist and be visible without taking the focus from Spy. A view VS Code never
   * resolved is created once through its focus command, followed by focusing Spy again; a resolved but hidden
   * one is shown with the focus preserved, once per hidden period. Nothing happens after the user hid it.
   */
  private async revealProperties(): Promise<void> {
    if (this.disposed || this.tutorialActive() || this.propertiesDismissed || this.propertiesRevealing) return;
    const existing = this.propertiesView;
    if (existing) {
      if (existing.visible || this.propertiesShowRequested) return;
      this.propertiesShowRequested = true;
      existing.show?.(true);
      return;
    }
    if (this.propertiesRevealed) return;
    this.propertiesRevealed = true;
    let timer: NodeJS.Timeout | undefined;
    const reveal = (async () => {
      try {
        await Promise.race([
          Promise.resolve(vscode.commands.executeCommand("wintestkit.properties.focus")),
          new Promise<void>((resolve) => { timer = setTimeout(resolve, 3000); }),
        ]);
        if (!this.disposed) await vscode.commands.executeCommand("wintestkit.spy.focus");
      } catch (error) {
        this.log.error(`Could not show the Properties view: ${String(error)}`);
      } finally {
        clearTimeout(timer);
        this.propertiesRevealing = undefined;
      }
    })();
    this.propertiesRevealing = reveal;
    await reveal;
  }
  private updateKeepalive(): void {
    this.syncBoxes();
    clearInterval(this.keepaliveTimer);
    clearInterval(this.processTimer);
    this.keepaliveTimer = undefined;
    this.processTimer = undefined;
    if (!this.view?.visible && !this.propertiesView?.visible) this.cancelDetailsRetry(true);
    else if (this.detailsBusy || this.managedRetryNeeded || this.treeRetryNeeded) this.scheduleDetailsRetry();
    if (!this.disposed && (this.view?.visible || this.propertiesView?.visible)) this.processTimer = setInterval(() => { this.checkRootProcesses(); void this.countSessions(); }, 3000);
    if (!this.disposed && (this.view?.visible || this.propertiesView?.visible)) {
      this.keepaliveTimer = setInterval(() => void this.managedInspector?.keepalive(), 60_000);
    }
  }
  /** Whether the Properties view is visible and has its content: only then does it show the selected object instead of Spy. */
  private propertiesShown(): boolean {
    return !!this.propertiesView?.visible && this.propertiesReady;
  }
  private postPropertiesVisibility(): void {
    const visible = this.propertiesShown();
    if (visible) for (const resolve of this.propertiesWaiters.splice(0)) resolve();
    this.post({ type: "propertiesVisibility", visible });
  }
  /**
   * Open Properties: reveals and focuses the view wherever it is docked, through its own focus command (never a
   * layout toggle, and Spy is not focused again). Spy keeps the selected object until the view is visible and ready;
   * when that does not happen, Spy says so and stays usable.
   */
  private async showProperties(): Promise<void> {
    this.propertiesDismissed = false;
    let opened = true;
    try {
      await vscode.commands.executeCommand("wintestkit.properties.focus");
    } catch (error) {
      opened = false;
      this.log.error(`Could not show the Properties view: ${String(error)}`);
    }
    if (opened && !this.propertiesShown()) {
      let timer: NodeJS.Timeout | undefined;
      await new Promise<void>((resolve) => {
        this.propertiesWaiters.push(resolve);
        timer = setTimeout(resolve, PROPERTIES_OPEN_TIMEOUT_MS);
      });
      clearTimeout(timer);
    }
    if (!this.disposed && !this.propertiesShown()) this.post({ type: "propertiesOpenFailed" });
  }
  private currentProject(): Project | undefined {
    return currentProject(this.projects);
  }
  private postTour(): void {
    const focus = this.setup?.focus ?? { dim: false, spyLit: false };
    const tour = this.setup?.tour;
    const tutorial = tour?.phase === "extras" ? tour : undefined;
    this.post({
      type: "tour",
      dim: focus.dim,
      spyLit: focus.spyLit,
      tutorial:
        tutorial?.step === "spyPick" && !this.tutorialPrepared
          ? {
              ...tutorial,
              text:
                this.tutorialError ??
                tutorial.text +
                  " Preparing the objects preview before the next step…",
              // Next takes the missing example again: see the "tour" message.
              buttons: this.tutorialError ? [{ id: "next", label: "Try again", primary: true }] : [],
            }
          : tutorial?.step === "spy" && this.tutorialNote
            ? { ...tutorial, text: tutorial.text + "\n\n" + this.tutorialNote }
            : tutorial,
    });
  }
  private tutorialActive(): boolean {
    return this.setup?.tour?.phase === "extras";
  }
  private syncTour(): void {
    const extras = this.setup?.tour?.phase === "extras";
    const opening = extras && !this.extrasActive;
    const closing = !extras && this.extrasActive;
    this.extrasActive = extras;
    if (opening || closing) {
      this.tutorialEpoch++;
      this.tutorialPrepared = false;
      this.tutorialSnapshot = [];
      this.tutorialError = undefined;
      this.tutorialNote = undefined;
      this.tutorialPreparation = undefined;
      this.invalidateScope();
      this.pickRevision++;
      this.coverageRun++;
      clearTimeout(this.coverageTimer);
      this.syncBoxes();
    }
    this.postTour();
    if (opening)
      void this.safe(async () => {
        await vscode.commands.executeCommand(
          "workbench.action.positionPanelBottom",
        );
        if (this.disposed || this.setup?.tour?.phase !== "extras") return;
        await vscode.commands.executeCommand("wintestkit.spy.focus");
        this.postTour();
        await this.ensureTutorial();
      });
    if (closing && this.view?.visible) void this.safe(() => this.refresh());
  }
  private failureActions = new Map<string, { failure: import("./managedSession").ManagedFailure; local: (action: ErrorAction) => Promise<void>; scope: string }>();
  private failureSequence = 0;
  private failurePython?: string;
  private registerFailure(failure: import("./managedSession").ManagedFailure, local: (action: ErrorAction) => Promise<void>, scope: string): string {
    for (const [id, entry] of this.failureActions) if (entry.scope === scope) this.failureActions.delete(id);
    const id = String(++this.failureSequence);
    this.failureActions.set(id, { failure, local, scope });
    if (this.failureActions.size > 1024) this.failureActions.delete(this.failureActions.keys().next().value as string);
    return id;
  }
  /** Tells both views whether an Add to page is running, so neither starts a second one. */
  private postAddingToPage(busy: boolean): void {
    if (this.disposed) return;
    const message: SpyResponse = { type: "addingToPage", busy };
    if (this.view) void this.view.webview.postMessage(message);
    if (this.propertiesReady) void this.propertiesView?.webview.postMessage(message);
  }
  /** Opens the project's settings at inspector.enabled, in the file that sets it. */
  private async openInspectorSettings(): Promise<void> {
    const project = this.currentProject();
    // Which file sets it only picks the tab; a file that can't be read must not stop the settings opening.
    const local = project ? await settingFile(project.root, "inspector.enabled").then((file) => file === "wintestkit.local.yaml", () => false) : false;
    await vscode.commands.executeCommand("wintestkit.openSettings", project?.root, local, "inspector.enabled");
  }
  /** Spy and Properties show the same selected object, so a group opened or folded in one opens or folds in the other. */
  private relayDisclosure(message: Extract<SpyRequest, { type: "disclosure" }>, from: "spy" | "properties"): void {
    if (this.disposed || this.tutorialActive() || message.nodeId !== this.selectedNodeId) return;
    this.trace.message("toHost", message);
    // Properties replays its history when it opens, so it starts with the choices made in Spy.
    this.propertiesHistory = this.propertiesHistory.filter((item) => item.type !== "disclosure" || item.name !== message.name);
    this.propertiesHistory.push(message);
    if (from === "spy") { if (this.propertiesReady) void this.propertiesView?.webview.postMessage(message); }
    else if (this.view) void this.view.webview.postMessage(message);
  }
  private post(message: SpyResponse, tutorial = false, deferManagedSelection = false): void {
    if ((message.type === "children" || message.type === "childrenDiff" || message.type === "wpfDetails") && message.blocked) {
      const nodeId = message.nodeId;
      const failure = managedFailure({ message: (message.blocked as { message?: string }).message || message.blocked.hint, data: message.blocked });
      const process = this.treeProcesses.get(nodeId);
      if (process && (failure.pid === undefined || failure.pid === process.pid)) { failure.pid ??= process.pid; failure.creationTimeUtc ??= process.creationTimeUtc; }
      const failureId = this.registerFailure(failure, async action => {
        if (action === "pickAgain") await this.startPick();
        else if (action === "refresh") await this.refresh();
        else if (action === "attach") await this.handle({ type: "treeAttach", nodeId });
        else if (action === "retry" || action === "loadMore" || action === "readAgain") { if (this.client) await this.showChildren(this.client, nodeId); }
      }, `tree:${message.type}:${nodeId}`);
      message = { ...message, blocked: { ...failure, actions: availableActions(failure, { appUnderTest: !!failure.pid && this.appPids.includes(failure.pid) }), actionLabels: Object.fromEntries(availableActions(failure, { appUnderTest: !!failure.pid && this.appPids.includes(failure.pid) }).map(action => [action, labelFor(action, failure.app)])), failureId } };
    }
    if (this.tutorialActive() && !tutorial && message.type !== "tour" && message.type !== "parentBoxes" && message.type !== "pageBoxes") return;
    if (this.disposed) return;
    if (message.type === "roots" || message.type === "rootsDiff") {
      this.rootNodes = message.nodes;
      if (message.type === "roots") this.shownSessions = undefined;
      queueMicrotask(() => void this.countSessions());
    }
    if (message.type === "roots" || message.type === "selectionCleared" || message.type === "selectionPending") this.cancelDetailsRetry();
    // The boxes belong to the object selected until now; loadSelectionDetails shows the next one's.
    if ((message.type === "roots" && !message.keep) || message.type === "selectionCleared" || message.type === "selectionPending") this.hideParentBoxes();
    if (message.type === "wpfDetails" && message.nodeId === this.selectedNodeId) {
      this.treeRetryNeeded = this.isBusy(message.blocked?.code);
      if (this.treeRetryNeeded) this.scheduleDetailsRetry();
    }
    if (message.type === "tour") {
      if (message.tutorial) { this.previewRevision++; this.currentPreview = undefined; }
      this.currentTour = message;
      if (this.propertiesReady) void this.propertiesView?.webview.postMessage(message);
    }
    if (message.type === "objectPreview") {
      if (message.nodeId !== this.selectedNodeId || tutorial) return;
      this.currentPreview = message;
      if (this.propertiesReady) void this.propertiesView?.webview.postMessage(message);
      return;
    }
    if (message.type === "liveActions" || message.type === "liveActResult" || message.type === "dropTarget") {
      // Only the Properties view lists actions. Not traced: a result can quote what was typed.
      if (this.propertiesReady) void this.propertiesView?.webview.postMessage(message);
      return;
    }
    if (this.view) {
      this.trace.message("toWebview", message);
      void this.view.webview.postMessage(message);
    }
    if (message.type === "propertiesVisibility") return;
    if ((message.type === "roots" && !message.keep) || message.type === "selectionCleared") {
      this.selectedNodeId = undefined;
      this.previewRevision++;
      this.currentPreview = undefined;
      this.managedSnapshot = undefined;
      if (!this.revealing && !this.pickSession) this.managedPanel?.select(undefined);
      this.propertiesHistory = this.propertiesHistory.filter((item) => item.type === "state");
    }
    const locatorTypes = ["suggestion", "suggestionLoading", "suggestionUnavailable"];
    if (message.type === "selectionPending" || message.type === "selected") {
      if (message.type !== "selectionPending" || !message.keep) this.propertiesHistory = this.propertiesHistory.filter((item) => !["selected", "selectionPending", "pickedObjectGone", "allProperties", "propertiesLoading", "progress", "error", "definitions", ...locatorTypes].includes(item.type));
      if (message.type === "selectionPending") {
        void this.revealProperties();
        if (!deferManagedSelection) this.managedPanel?.select(message.nodeId);
        this.previewRevision++;
        this.currentPreview = undefined;
        this.managedSnapshot = undefined;
      }
    }
    if (message.type === "definitions" || message.type === "suggestion" || message.type === "suggestionLoading" || message.type === "suggestionUnavailable") {
      if (message.nodeId !== this.selectedNodeId && !tutorial) return; // the tour's example isn't a selection
      const replace = message.type === "definitions" ? ["definitions"] : locatorTypes;
      this.propertiesHistory = this.propertiesHistory.filter((item) => !replace.includes(item.type));
      this.propertiesHistory.push(message);
      if (this.propertiesReady) void this.propertiesView?.webview.postMessage(message);
      return;
    }
    // The Properties view keeps its own copy of the tree (labels, parents, paths), so every message that
    // changes the tree shape must reach it too; a diff it never saw leaves selected objects without a parent.
    if (["roots", "rootsDiff", "children", "childrenDiff", "wpfDetails", "state", "selected", "selectionCleared", "selectionPending", "pickedObjectGone", "allProperties", "propertiesLoading", "progress", "error"].includes(message.type)) {
      if (message.type === "state") this.propertiesHistory = this.propertiesHistory.filter((item) => item.type !== "state");
      if (message.type === "progress") this.propertiesHistory = this.propertiesHistory.filter((item) => item.type !== "progress" || item.taskId !== message.taskId);
      // Each of these carries the full state of its node, so a newer one supersedes the older ones.
      if (message.type === "children" && !message.append) this.propertiesHistory = this.propertiesHistory.filter((item) => (item.type !== "children" && item.type !== "childrenDiff") || item.nodeId !== message.nodeId);
      else if (message.type === "childrenDiff" || message.type === "wpfDetails") this.propertiesHistory = this.propertiesHistory.filter((item) => item.type !== message.type || item.nodeId !== message.nodeId);
      else if (message.type === "rootsDiff") this.propertiesHistory = this.propertiesHistory.filter((item) => item.type !== "rootsDiff");
      if (message.type !== "progress" || !message.done) this.propertiesHistory.push(message);
      if (this.propertiesHistory.length > PROPERTIES_HISTORY_LIMIT) {
        const drop = this.propertiesHistory.length - PROPERTIES_HISTORY_LIMIT;
        const tree = new Set(["children", "childrenDiff", "wpfDetails", "rootsDiff"]);
        let removed = 0;
        this.propertiesHistory = this.propertiesHistory.filter((item) => !(removed < drop && tree.has(item.type) && ++removed));
      }
      if (this.propertiesReady) void this.propertiesView?.webview.postMessage(message);
    }
  }
  private async restoreTutorial(): Promise<void> {
    this.postTour();
    if (this.tutorialPrepared) {
      for (const message of this.tutorialSnapshot) this.post(message, true);
      this.postTour();
    } else await this.ensureTutorial();
  }
  private ensureTutorial(): Promise<void> {
    if (
      !this.tutorialActive() ||
      this.tutorialPrepared ||
      this.tutorialError ||
      !this.view
    )
      return Promise.resolve();
    if (this.tutorialPreparation) return this.tutorialPreparation;
    const epoch = this.tutorialEpoch;
    this.postTour();
    const preparation = this.prepareTutorial(epoch)
      .catch((error: unknown) => {
        if (!this.tutorialCurrent(epoch)) return;
        this.log.error("The Spy tour's example could not be prepared: " + String(error));
        const code = error instanceof RpcError ? error.code : undefined;
        this.tutorialError =
          code === -32601 || code === -32602
            ? "The tour needs a newer WinTestKit in this project's Python. Update it in the sidebar, then press Try again."
            : !this.currentProject()
              ? "The tour needs a WinTestKit project. Initialize one in the sidebar, then press Try again."
              : "The tour shows this VS Code window as its example, so the window has to be in front. Click in this window, then press Try again.";
        this.postTour();
      })
      .finally(() => {
        if (this.tutorialPreparation === preparation)
          this.tutorialPreparation = undefined;
      });
    this.tutorialPreparation = preparation;
    return preparation;
  }
  /** Prepares the example again after it failed. */
  private retryTutorial(): Promise<void> {
    this.tutorialError = undefined;
    return this.ensureTutorial();
  }
  private tutorialCurrent(epoch: number): boolean {
    return (
      !this.disposed && this.tutorialActive() && epoch === this.tutorialEpoch
    );
  }
  private async prepareTutorial(epoch: number): Promise<void> {
    await this.connecting?.promise.catch(() => undefined);
    if (!this.tutorialCurrent(epoch)) return;
    await this.stopPick();
    if (!this.tutorialCurrent(epoch)) return;
    const attempt = await this.connect();
    if (!this.tutorialCurrent(epoch)) return;
    const client = attempt.client;
    if (!client) throw new Error("Initialize a WinTestKit project first.");
    if (await this.prepareAppTutorial(epoch, client)) return;
    if (!this.tutorialCurrent(epoch)) return;
    const hostRoots = await this.enumerate(client, "inspect.roots", {
      foregroundForProcessId: process.pid,
    });
    if (!this.tutorialCurrent(epoch)) return;
    const root = hostRoots.length === 1 ? hostRoots[0] : undefined;
    if (!root || root.info.controlType !== "Window")
      throw new Error("The hosting VS Code window was not found.");
    const children = await this.enumerate(client, "inspect.children", {
      nodeId: root.nodeId,
    });
    if (!this.tutorialCurrent(epoch)) return;
    const target = children[1];
    if (
      !target ||
      target.info.controlType !== "Pane" ||
      target.info.name !== root.info.name
    )
      throw new Error(
        "The hosting VS Code window does not expose its named content pane as its second child.",
      );
    const [desktopRoots, properties, suggestion, definitions] =
      await Promise.all([
        this.enumerate(client, "inspect.roots", { includeOtherApps: true }),
        client.request<InspectPropertiesResult>("inspect.properties", {
          nodeId: target.nodeId,
        }),
        client.request<Suggestion>("suggest.locator", {
          nodeId: target.nodeId,
        }),
        client.request<InspectDefinitionsResult>("inspect.definitions", {
          nodeId: target.nodeId,
        }),
      ]);
    if (!this.tutorialCurrent(epoch)) return;
    const roots = desktopRoots.some((node) => node.nodeId === root.nodeId)
      ? desktopRoots
      : [root, ...desktopRoots];
    if (this.client !== client)
      throw new Error("The automation server restarted during preparation.");
    const currentRoots = await this.enumerate(client, "inspect.roots", {
      foregroundForProcessId: process.pid,
    });
    if (!this.tutorialCurrent(epoch)) return;
    if (this.client !== client)
      throw new Error("The automation server restarted during preparation.");
    if (currentRoots.length !== 1 || currentRoots[0].nodeId !== root.nodeId)
      throw new Error(
        "The active VS Code window changed while preparing the example.",
      );
    this.suggestion = suggestion;
    this.tutorialNote = "The example is this VS Code window. Launch your app before the tour to see its own controls, with those your pages define.";
    this.showTutorial(epoch, client, roots, definitions, [
      {
        type: "state",
        picking: false,
        appRunning: true,
        targetName: root.info.name,
        hasProject: true,
        showOtherApps: true,
      },
      { type: "roots", nodes: roots },
      {
        type: "children",
        nodeId: root.nodeId,
        nodes: children,
        expanded: true,
      },
      { type: "selected", nodeId: target.nodeId, properties, suggestion },
      {
        type: "definitions",
        nodeId: target.nodeId,
        state: "ready",
        ...definitions,
      },
    ], target.nodeId);
  }
  /** The tour with the running app as its example. False without one, or when its objects can't be read. */
  private async prepareAppTutorial(epoch: number, client: JsonRpcClient): Promise<boolean> {
    try {
      const roots = await this.enumerate(client, "inspect.roots");
      if (!roots.length || !this.tutorialCurrent(epoch)) return false;
      const example = await this.tutorialControl(epoch, client, roots);
      if (!example || !this.tutorialCurrent(epoch)) return false;
      const { nodeId } = example.node;
      const [properties, definitions] = await Promise.all([
        client.request<InspectPropertiesResult>("inspect.properties", { nodeId }),
        client.request<InspectDefinitionsResult>("inspect.definitions", { nodeId }),
      ]);
      if (!this.tutorialCurrent(epoch) || this.client !== client) return false;
      this.tutorialNote = "The example is your running app.";
      this.showTutorial(epoch, client, roots, definitions, [
        { type: "state", picking: false, appRunning: true, targetName: roots[0].info.name, hasProject: true, showOtherApps: false },
        { type: "roots", nodes: roots },
        ...example.path.map((opened): SpyResponse => ({ type: "children", ...opened, expanded: true })),
        { type: "selected", nodeId, properties },
        { type: "definitions", nodeId, state: "ready", ...definitions },
        { type: "suggestionLoading", nodeId },
      ], nodeId);
      // In a large app this takes a while; the tour gets to it a few cards later.
      void client.request<Suggestion>("suggest.locator", { nodeId }).then((suggestion) => {
        if (this.client !== client || !this.tutorialCurrent(epoch)) return;
        this.suggestion = suggestion;
        this.addToTutorial(epoch, { type: "suggestion", nodeId, suggestion });
      }).catch((error: unknown) => this.log.error(String(error)));
      return true;
    } catch (error) {
      this.log.warn("The Spy tour can't show the app, so it shows VS Code: " + String(error));
      return false;
    }
  }
  /** The way to the first control that a page defines, looking level by level; else to one with an AutomationId. */
  private async tutorialControl(
    epoch: number, client: JsonRpcClient, roots: NodeInfo[],
  ): Promise<{ node: NodeInfo; path: { nodeId: string; nodes: NodeInfo[] }[] } | undefined> {
    const until = Date.now() + 8000;
    let named: Awaited<ReturnType<SpyView["tutorialControl"]>>;
    let level: NonNullable<typeof named>[] = roots.map((node) => ({ node, path: [] }));
    while (level.length && Date.now() < until && this.tutorialCurrent(epoch)) {
      const next: typeof level = [];
      for (const { node, path } of level.filter(({ node }) => node.hasChildren).slice(0, 8)) {
        const nodes = await this.enumerate(client, "inspect.children", { nodeId: node.nodeId });
        next.push(...nodes.map((child) => ({ node: child, path: [...path, { nodeId: node.nodeId, nodes }] })));
      }
      const nodeIds = next.slice(0, 500).map(({ node }) => node.nodeId);
      const covered = nodeIds.length
        ? (await client.request<InspectCoverageResult>("inspect.coverage", { nodeIds })).covered : {};
      const defined = next.find(({ node }) => covered[node.nodeId]);
      if (defined) return defined;
      named ??= next.find(({ node }) => node.info.automationId && node.info.controlType !== "Window");
      level = next;
    }
    return named;
  }
  private addToTutorial(epoch: number, message: SpyResponse): void {
    if (!this.tutorialCurrent(epoch)) return;
    this.tutorialSnapshot.push(message);
    this.post(message, true);
    this.postTour();
  }
  private showTutorial(
    epoch: number, client: JsonRpcClient, roots: NodeInfo[], definitions: InspectDefinitionsResult, snapshot: SpyResponse[], nodeId: string,
  ): void {
    this.definitionTargets = definitions.definitions;
    if (this.markersEnabled()) {
      const first = definitions.definitions[0];
      snapshot.push(
        {
          type: "coverage",
          nodeIds: [nodeId],
          covered: first
            ? {
                [nodeId]: {
                  count: new Set(definitions.definitions.map((definition) => definition.id)).size,
                  bindingCount: definitions.definitions.reduce((total, definition) => total + definition.pageCount, 0),
                  first: first.qualname,
                },
              }
            : {},
        },
      );
    }
    this.tutorialSnapshot = snapshot;
    for (const message of snapshot) this.post(message, true);
    this.tutorialPrepared = true;
    this.postTour();
    void this.readIcons(roots).then((message) => {
      if (client === this.client) this.addToTutorial(epoch, message);
    }).catch((error: unknown) => this.log.error(String(error)));
  }
  private state(): void {
    const project = this.currentProject();
    const treeWidth = this.treeWidth();
    this.post({
      type: "state",
      picking: this.picking,
      appRunning: this.appRunning,
      targetName: this.targetName ?? project?.name ?? "Test Target",
      appName: this.appName,
      appPids: this.appPids,
      companionPids: this.companionPids,
      appLaunchable: this.appLaunchable,
      hasProject: !!this.currentProject(),
      showOtherApps: this.showOtherApps,
      showTemplateParts: this.showTemplateParts(),
      showParentBoxes: this.preferences.get("spy.showParentBoxes"),
      showPageBoxes: this.preferences.get("spy.showPageBoxes"),
      pageBoxesColor: this.preferences.get("spy.pageBoxesColor"),
      ...(this.openPages ? { pageBoxes: this.openPages } : {}),
      basicProperties: this.basicProperties(),
      basicDefaults: [...DEFAULT_BASIC_PROPERTIES],
      ...(treeWidth === undefined ? {} : { treeWidth }),
      showRefreshCounts: this.preferences.get("spy.showRefreshCounts"),
    });
    this.syncBoxes();
    void vscode.commands.executeCommand(
      "setContext",
      "wintestkit.picking",
      this.picking,
    );
  }
  private async loading<T>(
    title: string,
    total: number,
    action: (phase: LoadingPhase) => Promise<T>,
    nodeId?: string,
    target: "tree" | "details" = "tree",
    delay = 0,
  ): Promise<T> {
    const taskId = ++this.taskId;
    let completed = 0;
    let finished = false;
    let failed = false;
    const active = new Set<string>();
    let visible = delay === 0;
    const timer = delay ? setTimeout(() => { visible = true; update(); }, delay) : undefined;
    const update = (done = false) => {
      if ((!visible && !(done && failed)) || (finished && !done)) return;
      this.post({
        type: "progress",
        taskId,
        title,
        phase: [...active].join(" · "),
        completed,
        total,
        done,
        nodeId,
        target,
        failed,
      });
    };
    update();
    try {
      return await action(async (label, work) => {
        active.add(label);
        update();
        try {
          const result = await work();
          completed++;
          return result;
        } finally {
          active.delete(label);
          update();
        }
      });
    } catch (error) {
      failed = true;
      if (target === "tree" && error && typeof error === "object") this.treeLoadErrors.add(error);
      if (target === "details" && nodeId && nodeId === this.selectedNodeId) {
        this.post({ type: "objectPreview", nodeId, reason: error instanceof RpcError && error.code === -32005 ? ELEMENT_GONE : "No preview: the element could not be read. Try again." });
      }
      if (isManagedNodeId(nodeId) && this.isStale(error) && !this.recovering && !this.pickedPoint) {
        await this.recoverStale();
        return undefined as T;
      }
      throw error;
    } finally {
      finished = true;
      if (timer) clearTimeout(timer);
      update(true);
    }
  }
  private async safe(action: () => Promise<void>): Promise<void> {
    try {
      await action();
    } catch (error) {
      this.log.error(String(error));
      if (error instanceof CompatibilityError && error.issue.kind === "older" && error.problem) {
        this.post({ type: "compatibilityBlocked", message: error.problem.message, label: error.problem.actions[0].label, busy: !!this.setup?.installer.busy });
      } else if (error instanceof RpcError && error.code === -32005) {
        const failure = managedFailure(error);
        failure.title = "This element is gone (its window may have closed).";
        failure.nextStep = "Refresh the Spy tree or pick the element again.";
        failure.actions = ["refresh", "pickAgain"];
        const failureId = this.registerFailure(failure, async action => {
          if (action === "refresh") await this.refresh();
          else if (action === "pickAgain") await this.startPick();
        }, "uia:gone");
        this.post({ type: "error", message: failure.title, failure: { ...failure, failureId, actionLabels: Object.fromEntries(failure.actions.map(action => [action, labelFor(action as ErrorAction)])) } });
      } else if (error && typeof error === "object" && this.treeLoadErrors.has(error)) {
        const failure = managedFailure(error);
        Object.assign(failure, { title: "Could not load the Spy tree.", nextStep: "Try again or open Details." });
        failure.actions = ["retry", "details"];
        const failureId = this.registerFailure(failure, async action => {
          if (action === "retry") await this.refresh();
        }, "spy:load");
        this.post({ type: "error", message: failure.title, failure: { ...failure, failureId, actionLabels: Object.fromEntries(failure.actions.map(action => [action, labelFor(action as ErrorAction)])) } });
      } else this.post({ type: "error", message: error instanceof Error ? error.message : String(error) });
    }
  }
  private unbind(invalidatePick = true): void {
    this.cancelDetailsRetry();
    this.hideParentBoxes();
    this.hidePageBoxes();
    this.failureActions.clear();
    this.failurePython = undefined;
    this.rootNodes = [];
    const client = this.client;
    const process = this.managedInspector?.sessionInfo?.process;
    if (process && this.project) this.disconnectedProcess = { project: this.project.root.toString(), process };
    if (client) { this.post({ type: "roots", nodes: [] }); this.selectedNodeId = undefined; this.managedSnapshot = undefined; }
    this.managedPanel?.dispose();
    this.managedPanel = undefined;
    this.managedInspector?.invalidate();
    this.managedInspector = undefined;
    this.notifications.forEach((subscription) => subscription.dispose());
    this.notifications = [];
    this.client = undefined;
    this.picking = false;
    this.suggestion = undefined;
    this.revision++;
    this.selection++;
    if (invalidatePick) this.pickRevision++;
    this.pickSession = undefined;
    this.loaded = false;
    if (client) void client.request("spy.stop").catch(() => {});
    this.state();
  }
  private async connect(): Promise<SpyConnection> {
    const project = this.currentProject();
    if (!project) {
      this.unbind();
      this.project = undefined;
      this.state();
      return { revision: this.revision };
    }
    if (
      this.client &&
      this.project?.root.toString() === project.root.toString()
    )
      return { client: this.client, revision: this.revision };
    const root = project.root.toString();
    if (
      this.connecting?.root === root &&
      this.connecting.scopeRevision === this.scopeRevision
    )
      return this.connecting.promise;
    const connecting = {
      root,
      scopeRevision: this.scopeRevision,
      promise: this.openConnection(project),
    };
    this.connecting = connecting;
    try {
      return await connecting.promise;
    } finally {
      if (this.connecting === connecting) this.connecting = undefined;
    }
  }
  private async openConnection(project: Project): Promise<SpyConnection> {
    this.unbind(false);
    this.project = project;
    const revision = this.revision;
    const connection = await this.servers.get(project);
    const client = connection.client;
    if (this.disposed || revision !== this.revision) return { revision };
    const appProcess = connection.initialized.config.app?.process;
    this.appName = appProcess
      ? path.win32.basename(appProcess).replace(/\.exe$/i, "")
      : undefined;
    this.appLaunchable = !!connection.initialized.config.app?.path;
    this.companionNames = (connection.initialized.config.app?.companions ?? []).map((name) =>
      path.win32.basename(name).replace(/.exe$/i, ""),
    );
    this.client = client;
    this.spyScope = connection.initialized.capabilities?.spyScope === true;
    this.parentBoxes = connection.initialized.capabilities?.parentBoxes === true;
    this.pageBoxes = connection.initialized.capabilities?.pageBoxes === true;
    this.liveActions = connection.initialized.capabilities?.liveActions === true;
    this.capabilities = connection.initialized.capabilities;
    this.failurePython = connection.python;
    this.managedInspector = new ManagedInspector(client, connection.initialized, (process) => void this.safe(() => this.recoverStale(process)), (line) => this.log.error(line), connection.hostCapability, (process) => void this.safe(() => this.recoverStale(process, true)), async (nodeId, call) => (await this.pickedCall(client, nodeId, call)).value, (line) => this.log.info(line));
    this.managedPanel = new ManagedPanel(this.managedInspector, (message) => {
      if (this.managedInspector?.visible && !this.tutorialActive()) {
        for (const [id, entry] of this.failureActions) if (entry.scope.startsWith("panel:")) this.failureActions.delete(id);
        const panel = message as { failure?: import("./managedSession").ManagedFailure; rows?: unknown[]; bindingObjects?: unknown[]; stylingObjects?: unknown[]; busyRead?: boolean };
        const local = async (action: ErrorAction) => {
          if (action === "pickAgain") await this.startPick();
          else if (action === "refresh") await this.refresh();
          else if (action === "attach" || action === "retry") await this.managedPanel?.handle({ type: "managedAttach" });
          else if (action === "readAgain") await this.managedPanel?.handle({ type: "managedRefresh" });
          else if (action === "loadMore") await this.managedPanel?.handle({ type: "managedLoadMore", group: "" });
        };
        if (panel.failure) panel.failure = { ...panel.failure, actions: availableActions(panel.failure, { appUnderTest: !!panel.failure.pid && this.appPids.includes(panel.failure.pid) }), actionLabels: Object.fromEntries(availableActions(panel.failure, { appUnderTest: !!panel.failure.pid && this.appPids.includes(panel.failure.pid) }).map(action => [action, labelFor(action, panel.failure!.app)])), failureId: this.registerFailure(panel.failure, local, "panel:main") } as typeof panel.failure;
        const registerRows = (rows?: unknown[]) => rows?.forEach(item => {
          const row = item as { id: string; expandFailure?: import("./managedSession").ManagedFailure; children?: unknown[] };
          if (row.expandFailure) row.expandFailure = { ...row.expandFailure, actions: availableActions(row.expandFailure, { appUnderTest: !!row.expandFailure.pid && this.appPids.includes(row.expandFailure.pid) }), actionLabels: Object.fromEntries(availableActions(row.expandFailure, { appUnderTest: !!row.expandFailure.pid && this.appPids.includes(row.expandFailure.pid) }).map(action => [action, labelFor(action, row.expandFailure!.app)])), failureId: this.registerFailure(row.expandFailure, async action => {
            if (action === "retry" || action === "readAgain" || action === "loadMore") await this.managedPanel?.retryRow(row.id, action === "loadMore");
            else await local(action);
          }, `panel:row:${row.id}`) } as typeof row.expandFailure;
          registerRows(row.children);
        });
        registerRows(panel.rows); registerRows(panel.bindingObjects); registerRows(panel.stylingObjects);
        this.managedSnapshot = message;
        const session = this.managedInspector?.sessionInfo?.sessionId;
        if (session !== this.attachedSession) { this.attachedSession = session; void this.countSessions(); }
        const snapshot = panel;
        this.managedRetryNeeded = this.isBusy(snapshot.failure?.code) || !!snapshot.busyRead;
        if (this.managedRetryNeeded) this.scheduleDetailsRetry();
        if (this.propertiesReady) void this.propertiesView?.webview.postMessage(message);
      }
    }, this.preferences);
    this.managedPanel.select(this.selectedNodeId);
    this.notifications = [
      client.onNotification("spy.hover", (value) => {
        if (!this.currentPick(client, value)) return;
        this.post({ type: "hover", ...(value as SpyHoverNotification) });
      }),
      client.onNotification("spy.cancelled", (value) => {
        if (!this.currentPick(client, value)) return;
        this.pickSession = undefined;
        this.pickRevision++;
        this.picking = false;
        this.state();
        this.restorePickSelection();
        this.endDropPick();
      }),
      client.onNotification("spy.picked", (value) => {
        void this.safe(async () => {
          if (!this.currentPick(client, value)) return;
          if (this.dropPickFor !== undefined) await this.pickedDropTarget(value as SpyPickedNotification);
          else await this.revealPicked(client, value as SpyPickedNotification, true);
        });
      }),
      client.onNotification("inspect.parentBoxes", (value) => {
        const { nodeId, boxes } = value as InspectParentBoxesNotification;
        if (client === this.client && nodeId === this.boxedNodeId) this.post({ type: "parentBoxes", boxes });
      }),
      client.onNotification("inspect.pageBoxes", (value) => {
        if (client === this.client && this.pageBoxesFor !== undefined) this.showOpenPages(value as InspectPageBoxesNotification);
      }),
      client.onNotification("inspect.pageBoxOpened", (value) => {
        void this.safe(() => this.revealPageBox(client, value as InspectPageBoxOpenedNotification));
      }),
      client.onNotification("spy.outOfScope", (value) => {
        if (!this.currentPick(client, value)) return;
        void this.safe(() => this.explainOutOfScope(value as SpyOutOfScopeNotification));
      }),
      client.onNotification("spy.blocked", (value) => {
        if (!this.currentPick(client, value)) return;
        void this.safe(() => this.explainBlocked((value as SpyBlockedNotification).processId));
      }),
    ];
    return { client, revision };
  }
  private testRecovery?: Promise<void>;
  private testPause?: { project: string; inspector: ManagedInspector; panel: ManagedPanel; client: JsonRpcClient; process?: ManagedProcessIdentity; count: number; ready: Promise<void> };
  /** Keep the inspector released until every overlapping run finishes. */
  async pauseForTests(project: Project): Promise<() => Promise<void>> {
    const key = project.root.toString();
    let pause = this.testPause;
    if (pause && pause.project === key && pause.inspector === this.managedInspector && pause.panel === this.managedPanel) {
      if (pause.count++ === 0) {
        const active = pause;
        pause.ready = pause.panel.pauseForTests().then(process => { active.process = process ?? active.process; });
      }
    } else {
      const inspector = this.managedInspector, panel = this.managedPanel, client = this.client;
      const process = inspector?.sessionInfo?.process;
      if (!inspector || !panel || !client || this.project?.root.toString() !== key) return async () => {};
      pause = { project: key, inspector, panel, client, process, count: 1, ready: Promise.resolve() };
      this.testPause = pause;
      const active = pause;
      pause.ready = panel.pauseForTests().then(target => { active.process = target ?? active.process; });
    }
    const currentPause = pause;
    this.syncBoxes(); // the boxes would end up in the tests' screenshots
    try { await currentPause.ready; } catch (error) { if (this.testPause === currentPause) this.testPause = undefined; throw error; }
    let resumed = false;
    return async () => {
      if (resumed) return;
      resumed = true;
      if (--currentPause.count || this.testPause !== currentPause) return;
      if (this.managedInspector !== currentPause.inspector || this.disposed) { this.testPause = undefined; return; }
      const { client, process, inspector, panel } = currentPause;
      const status = await client.request<AppStatusResult>("app.status", {}).catch(() => undefined);
      if (currentPause.count || this.testPause !== currentPause) return;
      if (this.testRecovery) await this.testRecovery;
      if (currentPause.count || this.testPause !== currentPause) return;
      // Let the inspector attach again, but keep "Paused while tests run." until the Spy has reconnected.
      inspector.resumeAfterTests();
      try {
        if (this.managedInspector !== inspector) return;
        if (!process || !status?.running || !status.pids.includes(process.pid)) {
          await this.refresh();
          if (!currentPause.count && this.testPause === currentPause) this.testPause = undefined;
          return;
        }
        // Attach before restoring the tree: otherwise restoring a stale path can attach
        // during recovery and leave the selected panel bound to its old handle.
        const root = this.rootNodes.find((node) => node.info.processId === process.pid);
        if (root) await inspector.attachTree(root.nodeId, process, true);
        if (currentPause.count || this.managedInspector !== inspector) return;
        const recovery = this.recoverStale(process, !!inspector.sessionInfo);
        this.testRecovery = recovery;
        try { await recovery; } finally { if (this.testRecovery === recovery) this.testRecovery = undefined; }
        if (!currentPause.count && this.testPause === currentPause) this.testPause = undefined;
      } finally {
        if (!currentPause.count) { panel.resumeAfterTests(); this.syncBoxes(); }
      }
    };
  }
  async refresh(): Promise<void> {
    if (this.tutorialActive()) return this.ensureTutorial();
    const nodeId = this.selectedNodeId;
    const selection = this.selection;
    // A refresh can invalidate server-side object handles even when the tree is
    // updated in place. Stop any pending invocation before starting the RPC.
    this.managedPanel?.select(undefined);
    const previewRevision = ++this.previewRevision;
    this.currentPreview = undefined;
    if (nodeId) this.post({ type: "objectPreview", nodeId, reason: "Refreshing preview\u2026" });
    const key = this.scopeRevision + ":" + this.currentProject()?.root.toString();
    // Each explicit refresh starts a new revision; late responses are ignored.
    this.refreshKey = key;
    const pending = this.refreshTree();
    this.refreshing = pending;
    try {
      await pending;
      if (this.refreshing === pending && this.loaded) this.syncPageBoxes(true);
      if (this.refreshing === pending && nodeId && nodeId === this.selectedNodeId && selection === this.selection && this.client && this.loaded) this.managedPanel?.select(nodeId);
      if (nodeId && nodeId === this.selectedNodeId && selection === this.selection &&
          previewRevision === this.previewRevision && this.client) {
        this.syncParentBoxes(true);
        void this.loadPreview(this.client, nodeId, selection);
      }
    } finally {
      if (this.refreshing === pending) this.refreshing = undefined;
    }
  }
  /**
   * Reloads only when nothing usable is on screen: nothing loaded yet, or the tree belongs to
   * another project. Events such as showing the panel or editing a config file must not reload a
   * tree the user is reading; reloading is the reload button's and the picker's job.
   */
  private refreshIfStale(): Promise<void> {
    const stale =
      !this.loaded ||
      this.currentProject()?.root.toString() !== this.project?.root.toString();
    return stale ? this.refresh() : Promise.resolve();
  }
  private async refreshTree(): Promise<void> {
    this.treeInUse = this.treeKind();
    const scopeRevision = this.scopeRevision;
    const showOtherApps = this.showOtherApps;
    const restore = !this.skipRestore;
    const onlyIfListed = this.restoreIfListed;
    this.skipRestore = false;
    this.restoreIfListed = false;
    await this.loading("Loading objects", 2, async (phase) => {
      const attempt = await phase("Connecting to automation server", () =>
        this.connect(),
      );
      if (this.disposed || scopeRevision !== this.scopeRevision) return;
      if (!attempt.client) {
        if (attempt.revision !== this.revision) return;
        this.post({ type: "roots", nodes: [] });
        return;
      }
      const client = attempt.client;
      const disconnected = this.disconnectedProcess;
      const previousProcess = this.recoveryProcess ?? this.managedInspector?.sessionInfo?.process ??
        (disconnected && disconnected.project === this.project?.root.toString() ? disconnected.process : undefined);
      const revision = ++this.revision;
      let inPlace = this.loaded && !this.recovering;
      if (!inPlace) { this.selection++; this.suggestion = undefined; }
      const result = await phase("Refreshing root windows", () =>
        this.enumerateRefresh(client, showOtherApps),
      );
      if (this.disposed || !this.sameScope(scopeRevision, revision)) return;
      const { nodes, status } = result;
      this.appRunning = status.running;
      this.appPids = status.running ? status.pids : [];
      this.companionPids = status.running ? (status.companions ?? []).flatMap((entry) => entry.pids) : [];
      this.targetName = status.running ? status.mainWindowTitle : undefined;
      this.state();
      if (previousProcess) {
        const window = nodes.find((node) => node.info.processId === previousProcess.pid);
        let sameProcess = false;
        if (window) {
          try {
            const facts = await client.request<{ process: ManagedProcessIdentity }>("inspect.managed.identify", { nodeId: window.nodeId });
            sameProcess = facts.process.pid === previousProcess.pid && facts.process.creationTimeUtc === previousProcess.creationTimeUtc;
          } catch { sameProcess = status.pids.includes(previousProcess.pid); }
        }
        if (this.disposed || !this.sameScope(scopeRevision, revision)) return;
        if (!sameProcess) {
          this.managedInspector?.invalidate();
          this.selectedNodeId = undefined;
          inPlace = false;
          this.rememberSelection(undefined);
          this.expandedPaths = [];
        }
        this.disconnectedProcess = undefined;
      }
      if (inPlace) this.post({ type: "rootsDiff", nodes, revision, refresh: true });
      else this.post({ type: "roots", nodes, ...(this.testPause && this.recovering && this.selectedNodeId && this.recallSelection()?.length ? { keep: true } : {}) });
      if (!inPlace) this.treeProcesses.clear();
      this.loaded = true;
      this.trackNodes(client, nodes, !inPlace);
      this.deferIcons(client, nodes, revision);
      if (restore && !inPlace && onlyIfListed && !this.selectionProcessListed(nodes)) {
        this.rememberSelection(undefined);
      } else if (restore && !inPlace) {
        if (this.recovering) {
          const loaded = new Map<string, NodeInfo[]>();
          await this.restoreExpanded(client, nodes, revision, loaded);
          await this.restoreSelection(client, nodes, revision, loaded);
        }
        else void this.restoreSelection(client, nodes, revision);
      }
    }, undefined, "tree", this.loaded ? 300 : 0);
  }
  // -- keeping the selection through a reload ------------------------------------------------
  private static readonly selectionKey = "wintestkit.spy.selection";
  private rememberSelection(path: PathSegment[] | undefined): void {
    const root = (this.project ?? this.currentProject())?.root.toString();
    this.selectionPath = path;
    this.selectionProject = path ? root : undefined;
    if (!this.memory || !root) return;
    const saved = { ...(this.memory.get<Record<string, unknown>>(SpyView.selectionKey) ?? {}) };
    if (path) saved[root] = path;
    else delete saved[root];
    void this.memory.update(SpyView.selectionKey, saved);
  }
  private recallSelection(): PathSegment[] | undefined {
    const root = (this.project ?? this.currentProject())?.root.toString();
    if (!root) return;
    if (this.selectionProject === root) return this.selectionPath;
    const saved = parseSelectionPath(this.memory?.get<Record<string, unknown>>(SpyView.selectionKey)?.[root]);
    this.selectionPath = saved;
    this.selectionProject = saved ? root : undefined;
    return saved;
  }
  /**
   * Selects the object that was selected before the reload or restart, by walking its route
   * through the fresh tree and opening each level on the way. If it is not there any more, says
   * so once in a VS Code notification and forgets it.
   */
  private async revealPicked(client: JsonRpcClient, picked: RevealTarget, announce: boolean): Promise<void> {
          if (picked.blocked || picked.attachRequired) {
            await this.stopPick();
            const roots = await this.requestRoots(client);
            if (client !== this.client || this.disposed) return;
            const revision = ++this.revision;
            const wasLoaded = this.loaded;
            if (wasLoaded) this.post({ type: "rootsDiff", nodes: roots, revision });
            else { this.post({ type: "roots", nodes: roots }); this.loaded = true; }
            this.trackNodes(client, roots);
            this.deferIcons(client, roots, revision);
            const windowNode = roots.find((root) => root.nodeId === picked.node.nodeId || root.info.processId === picked.node.info.processId);
            if (windowNode && picked.blocked) {
              if (picked.process) this.treeProcesses.set(windowNode.nodeId, picked.process);
              const blocked = await this.managedInspector?.reportTreeFailure(windowNode.nodeId, picked.blocked) ?? picked.blocked;
              this.post({ type: "wpfDetails", nodeId: windowNode.nodeId, missing: false, blocked });
              if (!wasLoaded) this.post({ type: "children", nodeId: windowNode.nodeId, nodes: [], expanded: true, blocked });
            } else if (windowNode && picked.process) {
              this.treeProcesses.set(windowNode.nodeId, picked.process);
              if (await this.managedInspector?.attachTree(windowNode.nodeId, picked.process)) {
                if (client === this.client && revision === this.revision) {
                  this.post({ type: "error", message: "The inspector is ready. Pick the element again." });
                  await this.startPick();
                }
              } else if (client === this.client && revision === this.revision) {
                await this.showChildren(client, windowNode.nodeId, undefined, false);
              }
            }
            return;
          }
          this.pickedPoint = picked.point && { ...picked.point, nodeId: picked.node.nodeId };
          this.selectedNodeId = picked.node.nodeId;
          this.revealing++;
          try { await this.revealPickedPath(client, picked, announce); }
          catch (error) { if (!(error instanceof RevealSuperseded)) throw error; }
          finally { this.revealing--; if (!this.revealing) this.resumeCoverage(client); }
  }
  private async revealPickedPath(client: JsonRpcClient, picked: RevealTarget, announce: boolean): Promise<void> {
          const selection = ++this.selection;
          this.managedPanel?.beginPick();
          this.post({ type: "selectionPending", nodeId: picked.node.nodeId }, false, true);
          let treeRevision = this.revision;
          const busyWindow: { deadline?: number } = {};
          const pickedScope = this.showOtherApps;
          let panelSelected = false;
          let superseded = false;
          let managedSource: boolean | undefined;
          try {
          const properties = await this.loading(
            "Inspecting picked object",
            2,
            async (phase) => {
              await phase("Stopping element picker", () => this.stopPick(false));
              this.trace.rpc("inspect.properties", picked.node.nodeId);
              return phase("Reading picked control properties", async () => {
                const read = (id: string) => client.request<InspectPropertiesResult>("inspect.properties", {
                  nodeId: id, includeAncestors: true, ...this.includeShown(),
                });
                return retryRevealBusy(() => announce ? this.pickedCall(client, picked.node.nodeId, read).then((result) => result.value) : read(picked.node.nodeId), () => this.sameReveal(client, treeRevision, selection), phase, PICK_BUSY_WAIT_MS, busyWindow);
              });
            },
            picked.node.nodeId,
            "details",
          );
          managedSource = isManagedSource(properties.source);
          if (!this.sameReveal(client, treeRevision, selection)) return;
          let pickedPath: PathSegment[] | undefined;
          let treePicked = picked.node;
          let reachedPicked = false;
          let revealNote = picked.note;
          let titleBarOf: NodeInfo | undefined;
          this.log.info(`Pick reveal: ${picked.node.info.controlType} '${picked.node.info.name}' (${picked.node.nodeId}), ${properties.ancestors.length} ancestors`);
          const revealed = await this.loading(
            "Revealing picked object",
            properties.ancestors.length + 2,
            async (phase) => {
              const roots = await phase("Reading root windows", () =>
                retryRevealBusy(() => this.requestRoots(client, pickedScope), () => this.sameReveal(client, treeRevision, selection), phase, PICK_BUSY_WAIT_MS, busyWindow),
              );
              if (!this.sameReveal(client, treeRevision, selection))
                return false;
              treeRevision = ++this.revision;
              const inPlace = this.loaded;
              if (inPlace) this.post({ type: "rootsDiff", nodes: roots, revision: treeRevision });
              else { this.post({ type: "roots", nodes: roots }); this.loaded = true; }
              this.trackNodes(client, roots, !inPlace);
              this.deferIcons(client, roots, treeRevision);
              // Start from the deepest ancestor the tree shows as a root. UI Automation puts an
              // owned window (a file dialog) under its owner, but the tree lists it as a root of
              // its own, and a WPF owner's object tree never contains it.
              let rootIndex = -1;
              for (let index = properties.ancestors.length - 1; index >= 0 && rootIndex < 0; index--)
                if (roots.some((root) => root.nodeId === properties.ancestors[index].nodeId)) rootIndex = index;
              this.log.info(`Pick reveal: rootIndex ${rootIndex}`);
              const ancestors =
                rootIndex < 0 ? [] : properties.ancestors.slice(rootIndex);
              const processRoot = roots.find((root) => root.nodeId === (ancestors[0]?.nodeId ?? picked.node.nodeId));
              pickedPath = ancestors.length
                ? [...(processRoot ? [processSegment(processRoot.info)] : []), ...ancestors.map((ancestor) => segmentOf(ancestor.info)), segmentOf(picked.node.info)]
                : processRoot ? [processSegment(processRoot.info), segmentOf(picked.node.info)] : undefined;
              let current = processRoot;
              let reached = current ? 1 : 0;
              const total = ancestors.length + 1;
              if (!current) {
                revealNote = "Picked node was not found among the root windows.";
                this.log.error(`Pick reveal failed: ${revealNote}`);
              }
              const mixedWpfPath = isManagedSource(properties.source) || ancestors.some((ancestor) => isManagedSource(ancestor.source));
              for (const [index] of ancestors.entries()) {
                if (!current || !this.sameReveal(client, treeRevision, selection)) break;
                const wanted = ancestors[index + 1] ?? picked.node;
                let complete = true;
                const nodes = await phase("Loading " + (current.info.name || current.info.controlType), async () => {
                  if (!mixedWpfPath) return retryRevealBusy(() => this.enumerate(client, "inspect.children", { nodeId: current!.nodeId }), () => this.sameReveal(client, treeRevision, selection), phase, PICK_BUSY_WAIT_MS, busyWindow);
                  const children: NodeInfo[] = [];
                  let token: string | undefined;
                  for (let page = 0; page < 20; page++) {
                    const result = await retryRevealBusy(() => this.childrenPage(client, current!.nodeId, token), () => this.sameReveal(client, treeRevision, selection), phase, PICK_BUSY_WAIT_MS, busyWindow);
                    if (Array.isArray(result)) { children.push(...result); token = undefined; break; }
                    if (!("nodes" in result)) { complete = false; break; }
                    children.push(...result.nodes);
                    token = result.nextPageToken;
                    if (!token) break;
                  }
                  if (token) complete = false;
                  return children;
                });
                if (!this.sameReveal(client, treeRevision, selection)) return false;
                if (inPlace) this.post({ type: "childrenDiff", nodeId: current.nodeId, nodes, revision: treeRevision });
                else this.post({ type: "children", nodeId: current.nodeId, nodes });
                this.trackNodes(client, nodes);
                const byId = nodes.find((node) => node.nodeId === wanted.nodeId);
                const identityMatch = !byId && isManagedSource(wanted.source) ? matchManagedIdentity(wanted, nodes) : undefined;
                const match = byId ?? (isManagedSource(wanted.source) ? identityMatch?.node : bestMatch(segmentOf(wanted.info), nodes));
                this.log.info(`Pick reveal level ${index + 1}: wanted ${wanted.info.controlType} '${wanted.info.name}' (${wanted.nodeId}), page had ${nodes.length} children [${nodes.map((node) => node.info.controlType).join(", ")}], found ${match ? "yes" : "no"}, matched by ${byId ? "id" : match ? `identity: ${identityMatch?.attributes.join("+") ?? "type"}` : "none"}`);
                // The WPF tree holds what a window contains, not the title bar and other parts Windows draws.
                const shown = nodes.find((node) => isManagedSource(node.source))?.source;
                if (!match && complete && shown && !isManagedSource(wanted.source)) {
                  const titleBar = [picked.node, ...properties.ancestors].some((node) => node.info.controlType === "TitleBar");
                  if (titleBar) titleBarOf = current;
                  revealNote = `${titleBar ? "The title bar" : "This " + picked.node.info.controlType} isn't part of the ${shown === "wpf" ? "WPF" : "WinForms"} tree, so ${titleBar ? "its window is selected" : "the tree shows its window"}.`;
                  break;
                }
                if (!match || !complete) {
                  revealNote = `Revealed ${reached} of ${total} levels; the rest of the tree changed while loading.`;
                  this.log.error(`Pick reveal failed: ${revealNote} ${complete ? "Target missing." : "Tree page incomplete."}`);
                  break;
                }
                current = match;
                reached++;
                const pathIndex = (processRoot ? 1 : 0) + index + 1;
                if (pickedPath) pickedPath[pathIndex] = segmentOf(match.info, nodes.indexOf(match));
              }
              if (current) treePicked = current;
              reachedPicked = !!current && reached === total;
              if (!ancestors.length && processRoot?.nodeId !== picked.node.nodeId) {
                revealNote = `Revealed ${reached} of ${total} levels; the rest of the tree changed while loading.`;
                this.log.error(`Pick reveal failed: ${revealNote} No ancestor path.`);
              }
              return true;
            },
            picked.node.nodeId,
          );
          if (!revealed || !this.sameReveal(client, treeRevision, selection))
            return;
          if (titleBarOf) {
            this.pickedPoint = undefined; // picking there again would find the title bar
            this.selectedNodeId = titleBarOf.nodeId;
            return await this.revealPickedPath(client, { node: titleBarOf, note: revealNote }, announce);
          }
          this.suggestion = picked.suggestion;
          this.selectedNodeId = picked.node.nodeId;
          this.managedPanel?.select(reachedPicked ? treePicked.nodeId : picked.node.nodeId, managedSource);
          panelSelected = true;
          if (pickedPath) this.rememberSelection(pickedPath);
          this.post({
            type: "picked",
            node: treePicked,
            suggestion: picked.suggestion,
            ancestors: properties.ancestors,
          });
          this.post({
            type: "selected",
            nodeId: picked.node.nodeId,
            properties,
            suggestion: picked.suggestion,
            treeNodeId: treePicked.nodeId,
            revealNote: [revealNote, picked.innerElement && `Picked ${picked.innerElement.type}${picked.innerElement.text ? ` '${picked.innerElement.text}'` : ""} inside this ${picked.node.info.controlType}.`].filter(Boolean).join(" ") || undefined,
          });
          if (!announce) return;
          this.loadSelectionDetails(client, picked.node.nodeId, selection);
          const choice = await vscode.window.showInformationMessage(
            "Picked " + picked.node.info.controlType + (picked.node.info.name ? ` "${picked.node.info.name}"` : ""),
            ...(this.view?.visible ? [] : ["Open Spy"]),
          );
          if (choice)
            await vscode.commands.executeCommand("wintestkit.spy.focus");
          } catch (error) {
            superseded = error instanceof RevealSuperseded;
            throw error;
          } finally {
            if (!panelSelected && !superseded && this.client === client && this.selection === selection)
              this.managedPanel?.select(picked.node.nodeId, managedSource);
          }
  }
  private async pickedCall<T>(client: JsonRpcClient, nodeId: string, call: (id: string) => Promise<T>): Promise<{ value: T; nodeId: string }> {
    try { return { value: await call(nodeId), nodeId }; }
    catch (error) {
      const code = (error as { code?: number; data?: { code?: string } })?.data?.code;
      const point = this.pickedPoint;
      if (!point || point.nodeId !== nodeId || client !== this.client ||
        !((error as { code?: number })?.code === -32005 || code === "objectStale" || code === "mappingFailed")) throw error;
      let replacementId: string | undefined;
      try {
        const picked = await client.request<SpyPickedNotification>("spy.repick", { x: point.x, y: point.y, tree: this.treeKind() });
        if (this.pickedPoint !== point || client !== this.client) throw new Error("Selection changed during re-pick.");
        if (picked.blocked || picked.attachRequired || !picked.node) throw new Error("Could not re-resolve the picked object.");
        replacementId = picked.node.nodeId;
        await this.revealPicked(client, picked, false);
        if (this.selectedNodeId !== picked.node.nodeId || this.pickedPoint?.nodeId !== picked.node.nodeId) throw new Error("Could not reveal the picked object.");
        const value = await call(picked.node.nodeId);
        this.loadSelectionDetails(client, picked.node.nodeId, this.selection);
        this.log.info(`Picked object was replaced by the app; re-resolved at (${point.x}, ${point.y}).`);
        return { value, nodeId: picked.node.nodeId };
      } catch (failure) {
        this.log.error("Re-pick failed: " + String(failure));
        if (this.pickedPoint && (this.pickedPoint === point || (replacementId && this.pickedPoint.nodeId === replacementId && this.selectedNodeId === replacementId))) this.post({ type: "pickedObjectGone", nodeId: this.selectedNodeId ?? nodeId });
        throw failure;
      }
    }
  }
  private selectionProcessListed(roots: NodeInfo[]): boolean {
    const first = this.recallSelection()?.[0];
    if (!first) return false;
    if (first.controlType !== "Process") return true;
    return roots.some((root) => processSegment(root.info).automationId === first.automationId);
  }
  private async restoreSelection(client: JsonRpcClient, roots: NodeInfo[], revision: number, loaded?: Map<string, NodeInfo[]>): Promise<void> {
    const path = this.recallSelection();
    if (!path?.length) return;
    const selection = this.selection;
    const stale = () =>
      this.disposed || this.client !== client || revision !== this.revision ||
      selection !== this.selection || this.tutorialActive();
    const start = path[0].controlType === "Process" ? 1 : 0;
    const candidates = start ? roots.filter((root) => processSegment(root.info).automationId === path[0].automationId) : roots;
    const levels = path.length - start - 1;
    const walk = (phase: LoadingPhase) => this.walkSelection(client, candidates, path, start, loaded, stale, phase);
    try {
      let found: Awaited<ReturnType<typeof walk>>;
      if (levels > 0 && bestMatch(path[start], candidates)) {
        // Rows open one after another here: the tree is covered and says so until the object is reached.
        let failure: { error: unknown } | undefined;
        await this.loading("Reopening your last selection", levels, async (phase) => {
          try { found = await walk(phase); }
          catch (error) { failure = { error }; } // the tree itself is fine, so this is not a failed tree load
        }, undefined, "tree", this.recovering ? 300 : 0);
        if (failure) throw failure.error;
      } else found = await walk((_label, work) => work());
      if (!found) return;
      if (!found.node) {
        const { depth, above } = found;
        if (this.recovering && above) {
          this.rememberSelection(path.slice(0, depth));
          await this.handle({ type: "select", nodeId: above.nodeId });
          this.post({ type: "selectionRestored", nodeId: above.nodeId });
          void vscode.window.showWarningMessage("The selected object no longer exists. Spy selected its closest surviving ancestor.");
        } else { if (this.testPause && this.recovering) this.post({ type: "selectionCleared" }); this.selectionNotFound(path); }
        return;
      }
      const { nodeId } = found.node;
      const previousPick = this.pickedPoint;
      if (previousPick) this.pickedPoint = { ...previousPick, nodeId };
      const selecting = this.handle({ type: "select", nodeId }, !!previousPick, !!this.testPause && this.recovering && !!this.selectedNodeId);
      // The row is scrolled to as the cover lifts, not when its details have been read.
      this.post({ type: "selectionRestored", nodeId });
      await selecting;
    } catch (error) {
      if (!stale()) {
        this.log.error("Could not restore the selection: " + String(error));
        if (this.recovering) this.post({ type: "error", message: "Could not restore the selection. Refresh the Spy tree or try again." });
      }
    }
  }
  /**
   * Follows a remembered route from its top-level window, opening each level on the way. Answers the object, or how
   * far the route still leads (`depth`, below `above`); nothing when another selection or reload took over.
   */
  private async walkSelection(
    client: JsonRpcClient, candidates: NodeInfo[], path: PathSegment[], start: number,
    loaded: Map<string, NodeInfo[]> | undefined, stale: () => boolean, phase: LoadingPhase,
  ): Promise<{ node: NodeInfo } | { node?: undefined; depth: number; above?: NodeInfo } | undefined> {
    let current: NodeInfo | undefined;
    for (let depth = start; depth < path.length; depth++) {
      if (current) {
        const { nodeId } = current;
        const cached = loaded?.get(nodeId);
        if (this.recovering && this.recoveryFailures.has(nodeId)) return;
        candidates = await phase("Opening " + describeSegment(path[depth - 1]), async () =>
          cached ?? this.enumerate(client, "inspect.children", { nodeId }));
        if (stale()) return;
        if (!cached) {
          this.post({ type: "children", nodeId, nodes: candidates, expanded: true });
          this.trackNodes(client, candidates);
        }
      }
      const segment = path[depth];
      const indexed = segment.index === undefined ? undefined : candidates[segment.index];
      const match = this.recovering && depth > start
        ? (indexed?.info.controlType === segment.controlType ? indexed : undefined)
        : bestMatch(segment, candidates);
      if (this.recovering && depth === start && match && segment.processId !== undefined && match.info.processId !== segment.processId) {
        this.rememberSelection(undefined);
        return;
      }
      if (!match) return { depth, above: current };
      current = match;
    }
    return current && !stale() ? { node: current } : undefined;
  }
  private async restoreExpanded(client: JsonRpcClient, roots: NodeInfo[], revision: number, loaded: Map<string, NodeInfo[]>): Promise<void> {
    const paths = this.expandedPaths.slice(0, 200).sort((a, b) => a.length - b.length);
    if (!paths.length) return;
    let count = 0;
    /** Opens the rows on one route; false once there is no point in opening the rest. */
    const open = async (path: PathSegment[]): Promise<boolean> => {
      let candidates = roots;
      let start = 0;
      if (path[0].controlType === "Process") {
        candidates = roots.filter((root) => processSegment(root.info).automationId === path[0].automationId);
        start = 1;
      }
      for (let depth = start; depth < path.length && depth < 64; depth++) {
        if (this.disposed || client !== this.client || revision !== this.revision || count >= 200) return false;
        const segment = path[depth];
        const current = depth === start ? bestMatch(segment, candidates) :
          (segment.index === undefined ? undefined : candidates[segment.index]);
        if (!current || (depth === start && segment.processId !== undefined && current.info.processId !== segment.processId) ||
          (depth > start && current.info.controlType !== segment.controlType) || !current.hasChildren) break;
        let children = loaded.get(current.nodeId);
        if (!children) {
          try { children = await this.enumerate(client, "inspect.children", { nodeId: current.nodeId }); }
          catch { this.recoveryFailures.add(current.nodeId); break; }
          if (this.disposed || client !== this.client || revision !== this.revision) return false;
          loaded.set(current.nodeId, children); count++;
          this.post({ type: "children", nodeId: current.nodeId, nodes: children, expanded: true });
          this.trackNodes(client, children);
        }
        candidates = children;
      }
      return true;
    };
    await this.loading("Reopening the rows you had open", paths.length, async (phase) => {
      for (const path of paths)
        if (!(await phase("Opening " + describeSegment(path[path.length - 1]), () => open(path)))) return;
    }, undefined, "tree", 300);
  }
  private selectionNotFound(path: PathSegment[]): void {
    const target = path[path.length - 1];
    this.rememberSelection(undefined);
    void vscode.window.showWarningMessage(
      "Spy could not find " + describeSegment(target) + " again after reloading, so nothing is " +
        "selected. It may have changed or closed.",
    );
  }
  /** Resolve a diagnostic path against a fresh, bounded UIA snapshot before revealing it. */
  private async revealRelocation(path: string): Promise<void> {
    if (this.tutorialActive()) return;
    const parts = path
      .split(" › ")
      .map((part) => part.trim())
      .filter(Boolean);
    if (!parts.length || parts.length > 12)
      throw new Error("Invalid relocation path.");
    const connection = await this.connect();
    if (!connection.client) throw new Error("No active WinTestKit project.");
    const client = connection.client;
    const status = await client.request<AppStatusResult>("app.status");
    if (!status.running)
      throw new Error(
        "Start the target app before revealing a relocated element.",
      );
    const roots = await this.requestRoots(client, false);
    const matches: { node: NodeInfo; ancestors: NodeInfo[] }[] = [];
    let visited = 0;
    let exhausted = false;
    const deadline = Date.now() + 2500;
    const short = (node: NodeInfo) => {
      const info = node.info;
      const labels = [info.controlType];
      if (info.automationId) labels.push("#" + info.automationId);
      if (info.name) labels.push('"' + info.name + '"');
      if (!info.automationId && !info.name && info.className)
        labels.push("[" + info.className + "]");
      return labels.join(" ");
    };
    const walk = async (
      node: NodeInfo,
      ancestors: NodeInfo[],
      depth: number,
    ) => {
      if (matches.length > 1) return;
      if (Date.now() > deadline || ++visited > 1000) {
        exhausted = true;
        return;
      }
      if (depth > 12) return;
      const chain = [...ancestors, node];
      const pathStart = chain.length - parts.length;
      const includesWindow = parts[0].startsWith("Window ");
      const pathMatches = includesWindow
        ? chain.length === parts.length &&
          chain.every((item, index) => short(item) === parts[index])
        : pathStart >= 0 &&
          chain
            .slice(pathStart)
            .every((item, index) => short(item) === parts[index]);
      if (pathMatches) matches.push({ node, ancestors });
      if (depth >= parts.length || !node.hasChildren) return;
      const children = await this.enumerate(client, "inspect.children", {
        nodeId: node.nodeId,
      });
      for (const child of children) await walk(child, chain, depth + 1);
    };
    for (const root of roots) await walk(root, [], 1);
    if (exhausted)
      throw new Error(
        "Relocation search exceeded its safety limit; narrow the desktop scope and try again.",
      );
    if (matches.length !== 1)
      throw new Error(
        matches.length
          ? "Relocation path is ambiguous in the current UI."
          : "Relocation path is no longer present; refresh Spy.",
      );
    const target = matches[0];
    const revision = ++this.revision;
    this.selection++;
    this.post({ type: "roots", nodes: roots });
    this.trackNodes(client, roots, true);
    for (const ancestor of target.ancestors) {
      const children = await this.enumerate(client, "inspect.children", {
        nodeId: ancestor.nodeId,
      });
      if (revision !== this.revision || client !== this.client) return;
      this.post({ type: "children", nodeId: ancestor.nodeId, nodes: children });
      this.trackNodes(client, children);
    }
    await this.handle({ type: "select", nodeId: target.node.nodeId });
    await vscode.commands.executeCommand("wintestkit.spy.focus");
  }
  /** Opens the Spy on the element a definition finds in the running app now, and says so when it can't. */
  private async findInSpy(target: DefinitionTarget, retry = true): Promise<void> {
    const project = this.projects.projectFor(vscode.Uri.file(target.file));
    if (!project) return;
    try {
      await this.revealDefinition(target, project);
    } catch (error) {
      if (error instanceof RpcError && error.code === -32002) {
        if (retry && await recoverStoppedApp(project, this.servers)) await this.findInSpy(target, false);
        return;
      }
      await plainFailure(
        error instanceof RpcError && error.code === -32601
          ? "Couldn't find the element in the Spy. Update WinTestKit in this project's Python environment and try again."
          : `Couldn't find ${target.qualname} in the Spy. Try again.`,
        error, this.log,
      );
    }
  }
  private async revealDefinition(target: DefinitionTarget, project: Project): Promise<void> {
    if (this.tutorialActive()) {
      void vscode.window.showInformationMessage("Finish or skip the Spy tour first, then choose Find in Spy again.");
      return;
    }
    // The Spy follows the file in the editor, so an element of another project brings its file along.
    if (this.currentProject()?.root.toString() !== project.root.toString())
      await vscode.window.showTextDocument(vscode.Uri.file(target.file), { preview: true });
    await vscode.commands.executeCommand("wintestkit.spy.focus");
    await this.treeAsked.wait();
    await this.refreshing?.catch(() => undefined);
    await this.refreshIfStale();
    const { client } = await this.connect();
    if (!client) throw new Error("The Spy has no connection to the project.");
    // Takes over from the selection that a reloaded tree is still restoring.
    const selection = ++this.selection;
    const found = await this.loading("Finding " + target.qualname, 1, (phase) =>
      phase("Looking in the app", () => client.request<ElementLocateResult>("element.locate", { ...target, tree: this.treeKind() })),
    );
    // Another object was selected, or the project changed, while the app was searched.
    if (this.disposed || client !== this.client || selection !== this.selection) return;
    if (found.status !== "found" || !found.node) {
      this.log.info("Find in Spy: " + target.qualname + ": " + (found.message ?? found.status));
      void vscode.window.showWarningMessage(
        found.status === "not_found" ? `${target.qualname} isn't on screen now.`
          : found.status === "ambiguous" ? `Found more than one match for ${target.qualname}.`
          : found.status === "not_responding" ? "The app isn't responding. Try again when it does."
          : `Couldn't find ${target.qualname} in the app. Check it again.`,
      );
      return;
    }
    await this.revealPicked(client, { node: found.node }, false);
    if (client === this.client && this.selectedNodeId === found.node.nodeId)
      this.loadSelectionDetails(client, found.node.nodeId, this.selection);
  }
  /** Lists the objects of the app that match `text`, also those whose rows the tree hasn't loaded. */
  private async searchApp({ text, processId }: Extract<SpyRequest, { type: "searchApp" }>): Promise<void> {
    const search = ++this.search;
    this.found.clear();
    const { client } = await this.connect();
    if (!client) return;
    const isCurrent = () => !this.disposed && client === this.client && search === this.search;
    const answer = (result: { matches: SearchMatch[]; complete: boolean; reason?: string }) => {
      for (const { node } of result.matches) this.found.set(node.nodeId, node);
      this.post({ type: "searchResults", text, ...result });
    };
    try {
      const result = await this.loading("Searching the app", 1, async (phase) => {
        const windows = windowsToSearch(await this.requestRoots(client), [...this.appPids, ...this.companionPids], processId);
        if (!windows.length) return null;
        return searchWindows(windows, (window) => phase(window.info.name || "Window", () => searchWindow({
          request: (nodeId, inspector) => {
            this.trace.rpc("inspect.search", nodeId);
            return client.request<InspectSearchResult>("inspect.search", { nodeId, text, ...(inspector ? { tree: this.treeKind() } : {}) });
          },
          attach: async (nodeId, process) => await this.managedInspector?.attachTree(nodeId, process) ?? false,
        }, window.nodeId)), isCurrent);
      });
      if (!isCurrent() || result === undefined) return;
      answer(result ?? { matches: [], complete: false, reason: "Select the app to search in the tree first." });
    } catch (error) {
      if (!isCurrent()) return;
      this.log.error("Search in the app: " + String(error));
      answer({ matches: [], complete: false, reason: error instanceof RpcError && error.code === -32601
        ? "Couldn't search the app. Update WinTestKit in this project's Python environment and try again."
        : "Couldn't search the app. Make sure it is open, then try again." });
    }
  }
  private async openFound(nodeId: string): Promise<void> {
    const client = this.client, node = this.found.get(nodeId);
    if (!client || !node) return;
    await this.revealPicked(client, { node }, false);
    if (client === this.client && this.selectedNodeId === nodeId) this.loadSelectionDetails(client, nodeId, this.selection);
  }
  private sameScope(scopeRevision: number, revision: number): boolean {
    return scopeRevision === this.scopeRevision && revision === this.revision;
  }
  private sameReveal(
    client: JsonRpcClient,
    treeRevision: number,
    selection: number,
  ): boolean {
    return (
      this.client === client &&
      treeRevision === this.revision &&
      selection === this.selection
    );
  }
  private invalidateScope(): void {
    this.loaded = false;
    this.scopeRevision++;
    this.revision++;
    this.selection++;
    this.suggestion = undefined;
  }
  private requestRoots(
    client: JsonRpcClient,
    showOtherApps = this.showOtherApps,
  ): Promise<NodeInfo[]> {
    this.trace.rpc("inspect.roots");
    return this.enumerate(client, "inspect.roots", showOtherApps ? { includeOtherApps: true } : undefined);
  }
  async refreshForProject(project: Project): Promise<void> {
    if (
      this.view?.visible &&
      this.currentProject()?.root.toString() === project.root.toString()
    )
      await this.safe(() => this.refresh());
  }
  /** `dropFor`: pick the object that this one is dragged onto, instead of a new selection. */
  private async startPick(dropFor?: string): Promise<void> {
    if (this.tutorialActive()) return;
    this.endDropPick();
    this.dropPickFor = dropFor;
    if (dropFor !== undefined) this.post({ type: "dropTarget", nodeId: dropFor, picking: true });
    this.pickedPoint = undefined;
    this.pausedPickSelection ??= this.selectedNodeId;
    this.managedPanel?.beginPick();
    const token = ++this.pickRevision;
    const view = this.view;
    try { await this.loading("Starting picker", 2, async (phase) => {
      const attempt = await phase("Connecting to automation server", () =>
        this.connect(),
      );
      if (!attempt.client || token !== this.pickRevision || this.disposed || this.view !== view || !view?.visible || this.tutorialActive() || this.client !== attempt.client) return;
      const client = attempt.client;
      const sessionId = randomBytes(16).toString("hex");
      this.pickSession = sessionId;
      this.trace.rpc("spy.start");
      await phase("Starting element picker", () => client.request("spy.start", {
        sessionId,
        tree: this.treeKind(),
        foregroundForProcessId: process.pid,
        // The picker picks from what the tree shows: the selected app, or any app.
        ...(this.spyScope ? { includeOtherApps: this.showOtherApps } : {}),
      }));
      if (
        token !== this.pickRevision ||
        this.client !== client ||
        this.disposed || !this.view?.visible || this.tutorialActive() || this.pickSession !== sessionId
      )
        return;
      this.picking = true;
      this.state();
    }); } finally {
      if (token === this.pickRevision && !this.picking) { this.restorePickSelection(); this.endDropPick(); }
    }
  }
  /** Starts the running picker again, so that it picks from the tree's current scope. */
  private async restartPick(): Promise<void> {
    const dropFor = this.dropPickFor;
    await this.stopPick(false);
    await this.startPick(dropFor);
  }
  private endDropPick(result: { node?: NodeInfo; reason?: string } = {}): void {
    const nodeId = this.dropPickFor;
    if (nodeId === undefined) return;
    this.dropPickFor = undefined;
    this.post({ type: "dropTarget", nodeId, picking: false, ...result });
  }
  private async pickDropTarget(nodeId: string): Promise<void> {
    if (nodeId !== this.selectedNodeId || !this.client) return;
    if (this.testPause?.count) { this.post({ type: "dropTarget", nodeId, picking: false, reason: TESTS_RUNNING }); return; }
    if (this.picking || this.pickSession) await this.stopPick();
    // The picker runs only while the Spy shows, and Properties can be open without it.
    if (!this.view?.visible) await vscode.commands.executeCommand("wintestkit.spy.focus");
    if (nodeId === this.selectedNodeId) await this.startPick(nodeId);
  }
  private async pickedDropTarget(picked: SpyPickedNotification): Promise<void> {
    this.endDropPick(picked.blocked ? { reason: picked.blocked.hint }
      : picked.attachRequired ? { reason: "Spy hasn't read that app yet. Open its window in the Objects tree, then pick again." }
      : { node: picked.node });
    await this.stopPick();
  }
  /**
   * A Ctrl+Click in an app the tree does not show: the picker swallowed it and keeps running.
   * Says why, and offers to show (and pick from) every app.
   */
  private async explainOutOfScope(refused: SpyOutOfScopeNotification): Promise<void> {
    const now = Date.now();
    if (now - this.outOfScopeShownAt < OUT_OF_SCOPE_QUIET_MS) return;
    this.outOfScopeShownAt = now;
    const clicked = refused.app || "that app";
    // The selected app is the application with its companion processes.
    const app = this.appName ?? "the selected app";
    const names = [app, ...this.companionNames];
    const selected = names.length > 1 ? names.slice(0, -1).join(", ") + " and " + names.at(-1) : app;
    const stopped = names.length > 1 ? `, and ${app} is not running` : ", which is not running";
    const message =
      `Can't pick from ${clicked}: the Spy shows only ${selected}` +
      (refused.appRunning ? "" : stopped) +
      `. Turn on Other apps to pick from any app.`;
    const choice = await vscode.window.showWarningMessage(message, SHOW_OTHER_APPS);
    if (choice === SHOW_OTHER_APPS && !this.disposed) await this.setShowOtherApps(true);
  }
  /** A click in an app that runs as administrator while VS Code doesn't: its row in the tree says why nothing was picked. */
  private async explainBlocked(processId: number): Promise<void> {
    await this.stopPick();
    // It may have started after the tree was read.
    if (!this.rootNodes.some((node) => node.info.processId === processId)) await this.refresh();
    this.post({ type: "openBlocked", processId });
  }
  /** Changes the tree's scope, and the running picker's with it, then reloads the tree. */
  private async setShowOtherApps(enabled: boolean): Promise<void> {
    if (this.showOtherApps === enabled) return;
    this.showOtherApps = enabled;
    const keep = !!this.selectedNodeId && !!this.recallSelection()?.length;
    this.skipRestore = !keep;
    this.restoreIfListed = keep;
    this.invalidateScope();
    this.state(); // the toolbar button follows a change made outside the view
    if (this.picking && this.spyScope) await this.restartPick();
    return this.refresh();
  }
  private restorePickSelection(): void {
    const node = this.pausedPickSelection;
    this.pausedPickSelection = undefined;
    this.managedPanel?.select(node && node === this.selectedNodeId ? node : undefined);
  }
  private async stopPick(restore = true): Promise<void> {
    this.pickRevision++;
    this.pickSession = undefined;
    this.picking = false;
    this.state();
    this.endDropPick();
    if (restore) this.restorePickSelection();
    else this.pausedPickSelection = undefined;
    if (this.client) {
      this.trace.rpc("spy.stop");
      await this.client.request("spy.stop");
    }
  }
  private currentPick(client: JsonRpcClient, value: unknown): boolean {
    return !this.disposed && !this.tutorialActive() &&
      !!this.view?.visible && this.client === client && !!this.pickSession &&
      !!value && typeof value === "object" &&
      (value as { sessionId?: unknown }).sessionId === this.pickSession;
  }
  // Icons belong to the tree, not to what is selected in it: choosing a row (or restoring the
  // previous selection) while they load must not discard them, so only the tree revision counts.
  private deferIcons(client: JsonRpcClient, nodes: NodeInfo[], revision: number): void {
    void this.readIcons(nodes).then((message) => {
      if (!this.disposed && this.client === client && revision === this.revision) this.post(message);
    }).catch((error: unknown) => this.log.error(String(error)));
  }
  private async readIcons(nodes: NodeInfo[]): Promise<SpyResponse> {
    if (nodes.some((node) => node.info.administrator))
      this.shield ??= executableIcon(ADMINISTRATOR_SHIELD).then((icon) => icon?.toString(true));
    const [icons, shield] = await Promise.all([readApplicationIcons(nodes.map((node) => node.info.processId)), this.shield]);
    return { type: "rootIcons", icons, ...(shield ? { shield } : {}) };
  }
  private partialNodes(error: unknown, nodeId?: string, current = true): NodeInfo[] | undefined {
    if (!(error instanceof RpcError) || error.code !== -32005 || !error.data || typeof error.data !== "object") return;
    const data = error.data as { nodes?: NodeInfo[]; complete?: unknown; errors?: { index: number; message: string }[] };
    if (data.complete !== false || !Array.isArray(data.nodes) || !Array.isArray(data.errors) ||
      !data.nodes.every((node) => node && typeof node.nodeId === "string" && !!node.info)) return;
    if (current) this.post({ type: "enumerationIncomplete", nodeId, message: "Some items could not be loaded. Refresh the Spy tree to try again." });
    return data.nodes;
  }
  /** `keepSession`: the inspector has just attached again, so only the tree and its selected handle are replaced. */
  private async recoverStale(process?: ManagedProcessIdentity, keepSession = false): Promise<void> {
    if (this.testPause?.count || this.recovering || this.disposed || !this.client || this.pickSession || this.revealing) return;
    this.recovering = true;
    this.recoveryFailures.clear();
    this.recoveryProcess = process ?? this.managedInspector?.sessionInfo?.process;
    if (!keepSession) this.managedInspector?.invalidate();
    const selected = this.selectedNodeId;
    try { await this.refresh(); }
    catch (error) {
      const reason = "Inspector recovery failed. Refresh Spy or use Retry: " + (error instanceof Error ? error.message : String(error));
      if (selected) this.post({ type: "objectPreview", nodeId: selected, reason: "No preview: the connection to the app ended. Refresh Spy." + PREVIEW_DETAILS + reason });
      this.post({ type: "roots", nodes: [] });
      this.post({ type: "error", message: reason });
    } finally { this.recovering = false; this.recoveryProcess = undefined; }
  }
  private isStale(error: unknown): boolean {
    const code = (error as { data?: { code?: string } })?.data?.code;
    return code === "sessionStale" || code === "processExited" || code === "processReused" ||
      (error instanceof RpcError && error.code === -32005);
  }
  private async childrenPage(client: JsonRpcClient, nodeId: string, pageToken?: string, autoAttach = true, allowFallback = true): Promise<InspectChildrenResult> {
    const result = await this.pickedCall(client, nodeId, (id) => this.childrenPageRaw(client, id, id === nodeId ? pageToken : undefined, autoAttach, allowFallback));
    return result.value;
  }
  private async childrenPageRaw(client: JsonRpcClient, nodeId: string, pageToken?: string, autoAttach = true, allowFallback = true): Promise<InspectChildrenResult> {
    const params = { nodeId, tree: this.treeKind(), ...(pageToken ? { pageToken } : {}) };
    this.trace.rpc("inspect.children", nodeId);
    let result = await client.request<InspectChildrenResult>("inspect.children", params);
    if (!Array.isArray(result) && "attachRequired" in result) {
      this.treeProcesses.set(nodeId, result.process);
      if (this.recovering && this.recoveryProcess?.pid === result.process.pid &&
        this.recoveryProcess.creationTimeUtc !== result.process.creationTimeUtc) {
        this.rememberSelection(undefined);
        this.recoveryFailures.add(nodeId);
        return [];
      }
      if (autoAttach && this.managedInspector) {
        const key = `${result.process.pid}:${result.process.creationTimeUtc}`;
        const last = this.recoveryAttempts.get(key);
        if (this.recovering && last !== undefined && Date.now() - last < 30_000) {
          return { blocked: { code: "reattachLimited", hint: "Could not reconnect yet. Try again." } };
        }
        if (this.recovering) this.recoveryAttempts.set(key, Date.now());
        const attached = await this.managedInspector.attachTree(nodeId, result.process);
        if (!attached && this.managedInspector.treeFailure) {
          this.post({ type: "wpfDetails", nodeId, missing: false, blocked: this.managedInspector.treeFailure });
          return { blocked: this.managedInspector.treeFailure };
        }
        this.trace.rpc("inspect.children", nodeId);
        result = await client.request<InspectChildrenResult>("inspect.children", params);
        if (!Array.isArray(result) && "attachRequired" in result && this.managedInspector.treeFailure) {
          result = { blocked: this.managedInspector.treeFailure };
        }
      }
      if (!Array.isArray(result) && "attachRequired" in result) {
        if (!allowFallback) return result;
        this.trace.rpc("inspect.children", nodeId);
        const fallback = await client.request<InspectChildrenResult>("inspect.children", { nodeId });
        this.post({ type: "wpfDetails", nodeId, missing: true });
        return fallback;
      }
    }
    if (!Array.isArray(result) && "blocked" in result) {
      const failure = await this.managedInspector?.reportTreeFailure(nodeId, result.blocked);
      if (failure) result = { blocked: failure };
    }
    this.post({ type: "wpfDetails", nodeId, missing: false, ...(!Array.isArray(result) && "blocked" in result ? { blocked: result.blocked } : {}) });
    return result;
  }
  private async showChildren(client: JsonRpcClient, nodeId: string, pageToken?: string, autoAttach = true, expanded = false, diff = false): Promise<void> {
    let revision = this.revision;
    let result: InspectChildrenResult;
    try {
      const picked = this.pickedPoint?.nodeId === nodeId;
      result = await this.childrenPage(client, nodeId, pageToken, autoAttach, !diff);
      if (picked && this.pickedPoint && this.pickedPoint.nodeId !== nodeId) {
        nodeId = this.pickedPoint.nodeId;
        revision = this.revision;
      }
      if (diff && !Array.isArray(result) && "nodes" in result) {
        const collected = [...result.nodes];
        let token = result.nextPageToken;
        const seen = new Set<string>();
        while (token && !seen.has(token) && seen.size < 200) {
          seen.add(token);
          const page = await this.childrenPage(client, nodeId, token, autoAttach, !diff);
          if (client !== this.client || revision !== this.revision) return;
          if (Array.isArray(page)) { collected.push(...page); token = undefined; }
          else if ("nodes" in page) { collected.push(...page.nodes); token = page.nextPageToken; }
          else { result = page; break; }
        }
        if (Array.isArray(result) || "nodes" in result) result = { nodes: collected, nextPageToken: token };
      }
    } catch (error) {
      if (client !== this.client || revision !== this.revision) return;
      const code = (error as { data?: { code?: string } })?.data?.code;
      if (code === "objectStale" && isManagedNodeId(nodeId) && !this.recovering) {
        await this.recoverStale(undefined, true); return;
      }
      if (this.isStale(error) && isManagedNodeId(nodeId) && !this.recovering) { await this.recoverStale(); return; }
      const hint = error instanceof RpcError && error.code === -32005
        ? "This element is gone (its window may have closed). Refresh the Spy tree or pick the element again."
        : error instanceof Error ? error.message : String(error);
      if (error instanceof RpcError && error.code === -32005) this.post({ type: "error", message: hint });
      result = { blocked: { code: "childrenUnavailable", hint } };
      this.post({ type: "wpfDetails", nodeId, missing: false, blocked: result.blocked });
    }
    if (client !== this.client || revision !== this.revision) return;
    const nodes = Array.isArray(result) ? result : "nodes" in result ? result.nodes : [];
    const nextPageToken = !Array.isArray(result) && "nodes" in result ? result.nextPageToken : undefined;
    if (nextPageToken) this.treeTokens.set(nodeId, nextPageToken); else this.treeTokens.delete(nodeId);
    const blocked = !Array.isArray(result) && "blocked" in result ? result.blocked :
      diff && (!nodes.length || nextPageToken || (!Array.isArray(result) && "attachRequired" in result))
        ? { code: "childrenIncomplete", hint: "Some items could not be loaded. Try again." } : undefined;
    if (diff) this.post({ type: "childrenDiff", nodeId, nodes, revision, nextPageToken, blocked });
    else this.post({ type: "children", nodeId, nodes, append: !!pageToken, nextPageToken, ...(expanded ? { expanded: true } : {}), blocked });
    this.trackNodes(client, nodes);
  }
  private async enumerate(client: JsonRpcClient, method: string, params?: { nodeId?: string; includeOtherApps?: boolean; foregroundForProcessId?: number }): Promise<NodeInfo[]> {
    const revision = this.revision;
    try {
      if (method !== "inspect.children" || !params?.nodeId) return await (params ? client.request<NodeInfo[]>(method, params) : client.request<NodeInfo[]>(method));
      const nodes: NodeInfo[] = [];
      let token: string | undefined;
      const seen = new Set<string>();
      do {
        if (token) {
          if (seen.has(token) || seen.size >= 200) throw new Error("Child enumeration limit reached.");
          seen.add(token);
        }
        const result = await this.childrenPage(client, params.nodeId, token);
        if (Array.isArray(result)) return [...nodes, ...result];
        if (!("nodes" in result)) {
          this.post({ type: "children", nodeId: params.nodeId, nodes: [], expanded: true, blocked: "blocked" in result ? result.blocked : undefined });
          throw new Error("WPF tree is not available");
        }
        nodes.push(...result.nodes);
        token = result.nextPageToken;
      } while (token);
      return nodes;
    } catch (error) {
      const nodes = this.partialNodes(error, params?.nodeId, !this.disposed && client === this.client && revision === this.revision);
      if (nodes) return nodes;
      throw error;
    }
  }
  private async enumerateRefresh(client: JsonRpcClient, showOtherApps: boolean): Promise<InspectRefreshResult> {
    const revision = this.revision;
    try {
      return await (showOtherApps
        ? client.request<InspectRefreshResult>("inspect.refresh", { includeOtherApps: true })
        : client.request<InspectRefreshResult>("inspect.refresh"));
    } catch (error) {
      const nodes = this.partialNodes(error, undefined, !this.disposed && client === this.client && revision === this.revision);
      if (!nodes) throw error;
      const status = await client.request<AppStatusResult>("app.status").catch((): AppStatusResult => ({
        running: this.appRunning, owned: false, pids: [], mainWindowTitle: this.targetName,
      }));
      return { nodes, status };
    }
  }
  /**
   * Generates the suggested locator for the selected object. It searches the whole window once per
   * candidate, which can take 20 seconds or more in a large application and keeps the automation
   * server busy meanwhile, so it only runs when the user asks.
   */
  private async generateLocator(nodeId: string): Promise<void> {
    const client = this.client;
    if (!client || nodeId !== this.selectedNodeId || this.tutorialActive()) return;
    const selection = this.selection;
    if (this.suggestion?.unique) {
      this.post({ type: "suggestion", nodeId, suggestion: this.suggestion });
      return;
    }
    if (this.generatingLocatorFor === selection) return;
    this.generatingLocatorFor = selection;
    const current = () =>
      !this.disposed && !this.tutorialActive() &&
      client === this.client && selection === this.selection && nodeId === this.selectedNodeId;
    this.post({ type: "suggestionLoading", nodeId });
    try {
      const retried = await this.pickedCall(client, nodeId, (id) => client.request<Suggestion>("suggest.locator", { nodeId: id }));
      nodeId = retried.nodeId;
      const suggestion = retried.value;
      if (client !== this.client || nodeId !== this.selectedNodeId) return;
      this.suggestion = suggestion;
      this.post({ type: "suggestion", nodeId, suggestion });
    } catch (error) {
      if (!current()) return;
      if (!(error instanceof RpcError && error.code === -32006)) this.log.error(String(error));
      this.post({ type: "suggestionUnavailable", nodeId, reason: error instanceof Error ? error.message : String(error) });
    } finally {
      if (this.generatingLocatorFor === selection) this.generatingLocatorFor = undefined;
    }
  }
  /** Tells the Methods tab what the user can do with the selected object. */
  private async listActions(nodeId: string): Promise<void> {
    const client = this.client;
    if (!client || nodeId !== this.selectedNodeId || this.tutorialActive()) return;
    const answer = (result: { actions?: InspectActionsResult; reason?: string }) => {
      if (client === this.client && nodeId === this.selectedNodeId) this.post({ type: "liveActions", nodeId, ...result });
    };
    if (!this.liveActions) {
      answer({ reason: "These actions need a newer wintestkit package. Upgrade it in the WinTestKit side bar." });
      return;
    }
    try {
      answer({ actions: await client.request<InspectActionsResult>("inspect.actions", { nodeId }) });
    } catch (error) {
      this.log.error("Listing the actions failed: " + String(error));
      answer({ reason: actionFailure(error) });
    }
  }
  /** Performs an action on the selected object in the app, then reads the object again. */
  private async performAction({ id, nodeId, action, arguments: args }: Extract<SpyRequest, { type: "liveAct" }>): Promise<void> {
    const client = this.client;
    const refused = this.testPause?.count ? TESTS_RUNNING
      : this.acting ? "Another action is still running."
      : !client || nodeId !== this.selectedNodeId || this.tutorialActive() ? "This object isn't selected any more, so nothing was sent."
      : undefined;
    if (refused || !client) { this.post({ type: "liveActResult", id, status: "failed", message: refused }); return; }
    this.acting = true;
    try {
      // The picker would take the clicks of the action for its own.
      if (this.picking || this.pickSession) await this.stopPick();
      const result = await client.request<InspectActResult>("inspect.act", { nodeId, action, arguments: args }, ACTION_TIMEOUT_MS);
      this.post({ type: "liveActResult", id, ...result });
    } catch (error) {
      this.log.error(`The action ${action} failed: ` + String(error));
      this.post({ type: "liveActResult", id, status: "failed", message: actionFailure(error) });
    } finally { this.acting = false; }
    if (this.disposed || client !== this.client || nodeId !== this.selectedNodeId) return;
    // The app can look different now, so another object may be where this one was picked.
    this.pickedPoint = undefined;
    this.syncParentBoxes(true);
    void this.loadAllProperties(client, nodeId, this.selection, true);
    void this.loadPreview(client, nodeId, this.selection);
    // The action may have closed the object's window; the reads above say so.
    if (isManagedNodeId(nodeId)) await this.managedPanel?.handle({ type: "managedRefresh" }).catch((error: unknown) => this.log.error(String(error)));
  }
  private async handle(message: SpyRequest, restoringPick = false, keepSelection = false): Promise<void> {
    if (message.type === "errorAction") {
      const entry = this.failureActions.get(message.failureId);
      if (!entry) return;
      if (message.action === "openSettings" && entry.failure.code === "inspectorDisabled") { await this.openInspectorSettings(); return; }
      await runAction(message.action, { failure: entry.failure, appUnderTest: !!entry.failure.pid && this.appPids.includes(entry.failure.pid), python: this.failurePython, output: this.log, local: entry.local, isAppRunning: async () => { const result = await this.client?.request<AppStatusResult>("app.status", {}); return result?.running !== false; } });
      return;
    }
    if (message.type === "helperRead") {
      const client = this.client, nodeId = this.selectedNodeId, selection = this.selection;
      if (!client || !nodeId) return;
      try {
        const result = await client.request<{ value?: string | boolean | null; error?: string }>("inspect.helper", { nodeId, name: message.name, arguments: message.arguments });
        if (client === this.client && selection === this.selection && nodeId === this.selectedNodeId) this.post({ type: "helperReadResult", nodeId, name: message.name, ...result });
      } catch (error) {
        if (client === this.client && selection === this.selection && nodeId === this.selectedNodeId) this.post({ type: "helperReadResult", nodeId, name: message.name, error: error instanceof Error ? error.message : String(error) });
      }
      return;
    }
    if (message.type === "liveActions") return this.listActions(message.nodeId);
    if (message.type === "liveAct") return this.performAction(message);
    if (message.type === "upgradePackage") {
      const project = this.currentProject();
      if (project) {
        await vscode.commands.executeCommand("wintestkit.installCompatiblePackage", project.root);
        await vscode.commands.executeCommand("wintestkit.spy.focus");
        await this.refresh();
      }
      return;
    }
    if (message.type === "expandedPaths") { this.expandedPaths = message.paths; return; }
    if (message.type === "showProperties") {
      // Waiting for the view to appear must not hold up the messages behind this one.
      void this.showProperties();
      return;
    }
    if (message.type === "openSpy") { await vscode.commands.executeCommand("wintestkit.spy.focus"); return; }
    if (message.type === "propertiesReady") return;
    if (message.type.startsWith("managed")) {
      try { await this.managedPanel?.handle(message as import("./messages").ManagedRequest); }
      finally { if (message.type === "managedRead") this.post({ type: "managedReadComplete" }); }
      return;
    }
    if (message.type === "tour") {
      const setup = this.setup;
      if (setup?.tour?.phase !== "extras") return;
      switch (message.action) {
        case "back":
          setup.back();
          if (setup.tour?.phase !== "extras")
            await vscode.commands.executeCommand("wintestkit.sidebar.focus");
          return;
        case "next":
          return setup.tour.step !== "spyPick" || this.tutorialPrepared
            ? setup.next()
            : this.tutorialError ? await this.retryTutorial() : undefined;
        case "close":
          return setup.close();
        case "skip":
          return setup.skip();
        case "finish":
          return setup.finish();
        case "disable":
          return void (await vscode.commands.executeCommand(
            "wintestkit.disable",
          ));
      }
    }
    if (this.tutorialActive()) {
      if (message.type === "ready") await this.restoreTutorial();
      return;
    }
    if (message.type === "chooseApp") {
      await vscode.commands.executeCommand("wintestkit.chooseApp");
      return;
    }
    if (message.type === "ready") {
      this.postPropertiesVisibility();
      this.postTour();
      if (typeof message.showOtherApps === "boolean")
        this.showOtherApps = message.showOtherApps;
      this.invalidateScope();
      const refreshed = this.refresh();
      this.treeAsked.done();
      return refreshed;
    }
    if (message.type === "selectionRemoved") {
      this.cancelDetailsRetry();
      this.pickedPoint = undefined;
      this.selectedNodeId = undefined;
      this.selection++;
      this.rememberSelection(undefined);
      this.post({ type: "selectionCleared" });
      return;
    }
    if (message.type === "refreshCounts") {
      this.log.debug("Spy refresh: " + JSON.stringify(message));
      return;
    }
    if (message.type === "refreshChildren") {
      const client = this.client;
      if (!client || message.revision !== this.revision) return;
      await this.showChildren(client, message.nodeId, undefined, true, false, true);
      return;
    }
    if (message.type === "treeAttach" || message.type === "treeMore") {
      const client = this.client;
      if (!client) return;
      if (message.type === "treeAttach") {
        const process = this.treeProcesses.get(message.nodeId);
        if (process) {
          const attached = await this.managedInspector?.attachTree(message.nodeId, process);
          const failure = this.managedInspector?.treeFailure;
          if (!attached && failure) {
            this.post({ type: "wpfDetails", nodeId: message.nodeId, missing: false, blocked: failure });
            this.post({ type: "children", nodeId: message.nodeId, nodes: [], expanded: true, blocked: failure });
          } else {
            await this.showChildren(client, message.nodeId, undefined, false, true);
          }
        }
      } else if (this.treeTokens.get(message.nodeId) === message.pageToken) {
        await this.showChildren(client, message.nodeId, message.pageToken);
      }
      return;
    }
    if (message.type === "searchApp") {
      // A long search must not hold up the messages behind this one, such as a newer search.
      void this.searchApp(message);
      return;
    }
    if (message.type === "openFound") return this.openFound(message.nodeId);
    if (message.type === "showTemplateParts") { await this.preferences.set("spy.showTemplateParts", message.enabled); return; }
    if (message.type === "showParentBoxes") { await this.preferences.set("spy.showParentBoxes", message.enabled); return; }
    if (message.type === "showPageBoxes") { await this.preferences.set("spy.showPageBoxes", message.enabled); return; }
    if (message.type === "pageBoxesColor") { await this.preferences.set("spy.pageBoxesColor", message.color); return; }
    if (message.type === "hoverParentBox") {
      // Only a hint: without boxes on screen there is nothing to emphasize.
      if (this.boxedNodeId !== undefined) await this.client?.request("inspect.emphasizeParent", message.nodeId ? { nodeId: message.nodeId } : {}).catch(() => {});
      return;
    }
    if (message.type === "showOtherApps") return this.setShowOtherApps(message.enabled);
    if (message.type === "refresh") return this.refresh();
    if (message.type === "pick") return this.startPick();
    if (message.type === "startApp") {
      const project = this.currentProject();
      if (project) await vscode.commands.executeCommand("wintestkit.launchApp", { resourceUri: project.root });
      return this.state();
    }
    if (message.type === "stopPick") { await this.stopPick(); return; }
    if (message.type === "restartAsAdministrator") {
      const project = this.currentProject();
      await vscode.commands.executeCommand("wintestkit.restartAsAdministrator", project && { resourceUri: project.root }, message.name);
      return;
    }
    if (message.type === "pickDropTarget") return this.pickDropTarget(message.nodeId);
    if (message.type === "basicProperty") {
      await this.setBasicProperty(message.key, message.pinned);
      return;
    }
    if (message.type === "resetBasicProperties") {
      await this.resetBasicProperties();
      return;
    }
    if (message.type === "treeWidth") {
      this.rememberTreeWidth(message.width);
      return;
    }
    if (message.type === "generateLocator") {
      await this.generateLocator(message.nodeId);
      return;
    }
    if (message.type === "retryPreview") {
      if (this.client && this.selectedNodeId) {
        const nodeId = this.selectedNodeId;
        this.post({ type: "objectPreview", nodeId, reason: "Capturing preview\u2026" });
        void this.loadPreview(this.client, nodeId, this.selection);
      }
      return;
    }
    if (message.type === "openPreview") {
      await this.previewViewer.show(message.view, message.dataUrl);
      return;
    }
    if (message.type === "copy") {
      await vscode.env.clipboard.writeText(message.text);
      return;
    }
    if (message.type === "openDefinition") {
      const definition = this.findDefinition(message.id, message.index);
      if (definition) await this.openDefinition(definition, message.target);
      return;
    }
    if (message.type === "addToPage") {
      // One add at a time, whichever view asked: a second would hide the first one's pickers.
      if (this.addingToPage) return;
      // Only the suggestion for the object selected now: a request from before another pick or a newer suggestion is stale.
      const suggestion = this.suggestion;
      if (!suggestion || message.nodeId !== this.selectedNodeId || message.code !== suggestion.code) { this.postAddingToPage(false); return; }
      this.addingToPage = true;
      this.postAddingToPage(true);
      try { await vscode.commands.executeCommand("wintestkit.spy.addToPage", suggestion, this.pagesOfWindow(message.nodeId)); }
      finally { this.addingToPage = false; this.postAddingToPage(false); }
      return;
    }
    if (message.type === "openInspectorSettings") { await this.openInspectorSettings(); return; }
    const nodeId = "nodeId" in message ? message.nodeId : undefined;
    if (message.type === "select") {
      if (!restoringPick) this.pickedPoint = undefined;
      this.suggestion = undefined;
      const previousNodeId = this.selectedNodeId;
      this.selectedNodeId = message.nodeId;
      this.post({ type: "selectionPending", nodeId: message.nodeId, ...(keepSelection ? { keep: true, ...(previousNodeId !== message.nodeId ? { previousNodeId } : {}) } : {}) });
      this.managedPanel?.select(message.nodeId);
      if (message.path) this.rememberSelection(message.path);
    }
    const title =
      message.type === "expand"
        ? "Loading children"
        : message.type === "select"
          ? "Inspecting object"
          : "Highlighting object";
    await this.loading(
      title,
      2,
      async (phase) => {
        const connection = phase("Connecting to automation server", () =>
          this.connect(),
        );
        const selection =
          message.type === "select" ? ++this.selection : this.selection;
        if (message.type === "select" && nodeId && !nodeId.startsWith("process:")) void this.managedInspector?.select(nodeId);
        const attempt = await connection;
        if (!attempt.client) return;
        const client = attempt.client;
        if (!nodeId) return;
        if (message.type === "select") void this.managedInspector?.select(nodeId);
        if (message.type === "select" && selection !== this.selection) return;
        if (message.type === "select" && nodeId.startsWith("process:")) {
          const properties = await client.request<InspectPropertiesResult>("inspect.properties", { nodeId });
          if (!this.disposed && selection === this.selection && client === this.client) {
            this.post({ type: "selected", nodeId, properties });
            void this.loadPreview(client, nodeId, selection);
          }
        } else if (message.type === "expand") {
          await phase("Reading child controls", () => this.showChildren(client, nodeId));
        } else if (message.type === "highlight") {
          const highlight = await phase("Highlighting control", () =>
            this.pickedCall(client, nodeId, (id) => client.request<{ outlinedAncestor?: string; outlinedTarget?: string }>("inspect.highlight", {
              nodeId: id,
              bringToFront: this.bringToFront(),
            })).then((result) => result.value),
          );
          if (highlight.outlinedAncestor)
            void vscode.window.showInformationMessage(`${highlight.outlinedTarget ?? "Selected element"} has no on-screen rectangle; outlined ${highlight.outlinedAncestor} instead`);
        } else if (message.type === "select") {
          if (selection !== this.selection) return;
          const properties = await phase("Reading basic properties", () =>
            this.pickedCall(client, nodeId, (id) => client.request<InspectPropertiesResult>("inspect.properties", {
              nodeId: id,
              ...this.includeShown(),
            })).then((result) => result.value),
          );
          if (
            this.disposed ||
            selection !== this.selection ||
            client !== this.client
          )
            return;
          if (isManagedSource(properties.source)) this.managedPanel?.select(nodeId, true);
          this.post({ type: "selected", nodeId, properties });
          this.loadSelectionDetails(client, nodeId, selection);
        }
      },
      nodeId,
      message.type === "select" || message.type === "highlight"
        ? "details"
        : "tree",
    );
  }
  private isBusy(code?: string): boolean { return ["timeout", "dispatcherUnavailable", "busy"].includes(code ?? ""); }
  private cancelDetailsRetry(preserveBusy = false): void {
    clearTimeout(this.retryTimer); this.retryTimer = undefined;
    this.retryGeneration++; this.retryAttempt = 0; this.retryWanted = false;
    if (!preserveBusy) { this.managedRetryNeeded = false; this.treeRetryNeeded = false; this.detailsBusy = false; }
  }
  private scheduleDetailsRetry(): void {
    if (!this.selectedNodeId || !this.client || this.disposed || !(this.view?.visible || this.propertiesView?.visible)) return;
    if (this.retryRunning) { this.retryWanted = true; return; }
    if (this.retryTimer) return;
    const generation = this.retryGeneration;
    // About two minutes of retries; a getter that always times out must not be polled forever.
    if (this.retryAttempt >= DETAILS_RETRY_LIMIT) return;
    const delay = [2000, 4000, 8000][this.retryAttempt++] ?? 10000;
    this.retryTimer = setTimeout(() => {
      this.retryTimer = undefined;
      void this.retryDetails(generation);
    }, delay);
  }
  private async retryDetails(generation: number): Promise<void> {
    const client = this.client, node = this.selectedNodeId, selection = this.selection;
    if (!client || !node || this.retryRunning || generation !== this.retryGeneration) return;
    this.retryRunning = true;
    let busy = false;
    // A busy UI thread that failed the properties read also timed out the .NET values read beside it.
    const managed = this.managedRetryNeeded || this.detailsBusy;
    try {
      const result = await this.pickedCall(client, node, (id) => client.request<InspectPropertiesResult>("inspect.properties", { nodeId: id, full: true }));
      if (generation !== this.retryGeneration) return;
      this.detailsBusy = false;
      if (this.boxesFailed) this.syncParentBoxes(true);
      this.post({ type: "allProperties", nodeId: result.nodeId, properties: result.value });
      if (this.treeRetryNeeded) {
        const tree = await this.childrenPage(client, node, undefined, true, false);
        if (generation !== this.retryGeneration) return;
        busy = !Array.isArray(tree) && "blocked" in tree && this.isBusy(tree.blocked.code);
      }
      if (managed && this.managedPanel) busy = !await this.managedPanel.retryBusy() || busy;
    } catch (error) { busy = this.isBusy((error as { data?: { code?: string } })?.data?.code); this.detailsBusy = busy; }
    finally {
      this.retryRunning = false;
      const wanted = this.retryWanted; this.retryWanted = false;
      if (generation === this.retryGeneration && selection === this.selection && client === this.client) {
        if (busy) this.scheduleDetailsRetry(); else this.retryAttempt = 0;
      } else if (wanted) this.scheduleDetailsRetry();
    }
  }
  /** Shows beside each process how many WinTestKit processes are inspecting it. */
  private async countSessions(): Promise<void> {
    const client = this.client;
    if (!client || this.capabilities?.inspectorSessions !== true || this.countingSessions || this.disposed || !this.view?.visible || this.tutorialActive()) return;
    const pids = [...new Set(this.rootNodes.map((node) => node.info.processId ?? 0))];
    this.countingSessions = true;
    try {
      const counts = await readSessionCounts(client, this.capabilities, pids);
      if (this.disposed || client !== this.client || this.tutorialActive()) return;
      const processes = Object.fromEntries(pids.flatMap((pid) => { const use = inspectorUse([pid], counts); return use ? [[String(pid), use]] : []; }));
      const shown = JSON.stringify(processes);
      if (shown === this.shownSessions) return;
      this.shownSessions = shown;
      this.post({ type: "inspectorUse", processes });
      this.onSessionsChanged?.();
    } finally {
      this.countingSessions = false;
    }
  }
  private checkRootProcesses(): void {
    if (!this.loaded || !(this.view?.visible || this.propertiesView?.visible) || !this.rootNodes.length) return;
    const dead = new Set<number>();
    for (const pid of new Set(this.rootNodes.map((node) => node.info.processId).filter((pid): pid is number => !!pid))) {
      try { process.kill(pid, 0); } catch (error) { if ((error as NodeJS.ErrnoException).code === "ESRCH") dead.add(pid); }
    }
    if (!dead.size) return;
    if (this.appPids.length && this.appPids.every((pid) => dead.has(pid))) {
      this.cancelDetailsRetry(); this.appPids = []; this.companionPids = []; this.appRunning = false; this.targetName = undefined; this.state();
    }
    const nodes = this.rootNodes.filter((node) => !dead.has(node.info.processId ?? 0));
    this.post({ type: "rootsDiff", nodes, revision: this.revision });
  }
  // -- selected object details ---------------------------------------------------------------
  private loadSelectionDetails(client: JsonRpcClient, nodeId: string, selection: number): void {
    this.syncParentBoxes(true);
    // The server answers these one after another and definitions is the slowest, so the properties come first.
    void this.loadAllProperties(client, nodeId, selection);
    void this.loadPreview(client, nodeId, selection);
    void this.loadDefinitions(client, nodeId, selection);
  }
  private syncBoxes(): void { this.syncParentBoxes(); this.syncPageBoxes(); }
  /** Whether boxes may be on screen: the Spy is in use and nothing else needs the application's picture. */
  private boxesAllowed(): boolean {
    return !!(this.view?.visible || this.propertiesView?.visible) &&
      // A pick has its own outline, and the labels would be in the way.
      !this.disposed && !this.picking && !this.tutorialActive() && !this.testPause?.count;
  }
  /**
   * Outlines the selected object and its parents in the application while Show parent boxes is on and the
   * Spy is in use, and takes the outlines away otherwise. With `again`, reads the bounds once more.
   * The tree marks each outlined object with the colour of its box.
   */
  private syncParentBoxes(again = false): void {
    const client = this.client, nodeId = this.selectedNodeId;
    const wanted = this.parentBoxes && this.preferences.get("spy.showParentBoxes") && this.boxesAllowed();
    if (!wanted || !client || !nodeId || nodeId.startsWith("process:")) { this.hideParentBoxes(); return; }
    if (nodeId === this.boxedNodeId && !again) return;
    this.boxedNodeId = nodeId;
    this.boxesFailed = false;
    const request = ++this.boxesRequest;
    const current = () => client === this.client && nodeId === this.boxedNodeId && request === this.boxesRequest;
    client.request<InspectShowParentsResult>("inspect.showParents", { nodeId }).then(({ boxes }) => {
      if (current()) this.post({ type: "parentBoxes", boxes });
    }).catch((error: unknown) => {
      if (!current()) return;
      // The server shows nothing after a failure. The rest of the Spy works without the boxes.
      this.boxesFailed = true;
      this.post({ type: "parentBoxes", boxes: [] });
      this.log.warn("The parent boxes could not be shown: " + String(error));
    });
  }
  private hideParentBoxes(): void {
    if (this.boxedNodeId === undefined) return;
    this.boxedNodeId = undefined;
    this.boxesFailed = false;
    this.post({ type: "parentBoxes", boxes: [] });
    void this.client?.request("inspect.hideParents").catch(() => {});
  }
  /**
   * Outlines the elements of whichever page is open in the application while Show page boxes is on and the
   * Spy is in use. The server follows the application by itself; `again` is for changed files or processes.
   */
  private syncPageBoxes(again = false): void {
    const client = this.client;
    const wanted = this.pageBoxes && this.preferences.get("spy.showPageBoxes") && this.boxesAllowed();
    if (!wanted || !client) { this.hidePageBoxes(); return; }
    // Only processes the Spy has listed: an app that a test run is starting belongs to that run.
    if (!this.appPids.length) {
      this.hidePageBoxes(this.loaded ? { pages: [], message: "The app isn't running." } : undefined);
      return;
    }
    const tree = this.treeKind(), shown = [tree, ...this.appPids].join();
    if (shown === this.pageBoxesFor && !again) return;
    this.pageBoxesFor = shown;
    client.request("inspect.showPageBoxes", { foregroundForProcessId: process.pid, tree, color: this.preferences.get("spy.pageBoxesColor") }).catch((error: unknown) => {
      if (client !== this.client || shown !== this.pageBoxesFor) return;
      this.log.warn("The page boxes could not be shown: " + String(error));
      this.showOpenPages({ pages: [], message: error instanceof Error ? error.message : String(error) });
    });
  }
  private hidePageBoxes(reason?: InspectPageBoxesNotification): void {
    this.showOpenPages(reason);
    if (this.pageBoxesFor === undefined) return;
    this.pageBoxesFor = undefined;
    void this.client?.request("inspect.hidePageBoxes").catch(() => {});
  }
  /** Selects in the tree the element whose box was Ctrl+Clicked in the application. */
  private async revealPageBox(client: JsonRpcClient, { name, node }: InspectPageBoxOpenedNotification): Promise<void> {
    if (client !== this.client || this.pageBoxesFor === undefined) return;
    if (!node) {
      void vscode.window.showWarningMessage(`${name} isn't on screen any more.`);
      return;
    }
    const click = ++this.boxClick;
    await vscode.commands.executeCommand("wintestkit.spy.focus");
    await this.treeAsked.wait(); // only Properties may have been open
    await this.refreshing?.catch(() => undefined);
    if (this.disposed || client !== this.client || click !== this.boxClick) return;
    await this.revealPicked(client, { node }, false);
    if (client === this.client && this.selectedNodeId === node.nodeId) this.loadSelectionDetails(client, node.nodeId, this.selection);
  }
  private showOpenPages(pages: InspectPageBoxesNotification | undefined): void {
    if (JSON.stringify(pages) === JSON.stringify(this.openPages)) return;
    this.openPages = pages;
    this.post({ type: "pageBoxes", ...(pages ? { pageBoxes: pages } : {}) });
  }
  /**
   * Every UI Automation property and supported pattern of the selected object. The selection was
   * already posted with the cheap read (including the native window facts), so this only completes
   * the list; a result for a selection that has since changed is dropped. `again`: the list is complete
   * and only read once more, so nothing says that it loads. That line would move the rows below it.
   */
  private async loadAllProperties(client: JsonRpcClient, nodeId: string, selection: number, again = false): Promise<void> {
    const current = () =>
      !this.disposed && !this.tutorialActive() && nodeId === this.selectedNodeId &&
      selection === this.selection && client === this.client;
    if (!again) this.post({ type: "propertiesLoading", nodeId, loading: true });
    try {
      const result = await this.pickedCall(client, nodeId, (id) => client.request<InspectPropertiesResult>("inspect.properties", { nodeId: id, full: true }));
      nodeId = result.nodeId;
      const properties = result.value;
      if (nodeId === this.selectedNodeId && client === this.client) this.post({ type: "allProperties", nodeId, properties });
    } catch (error) {
      // The basic properties are already shown; a failure here only leaves the list short.
      if (current()) {
        const code = (error as { data?: { code?: string } })?.data?.code;
        if (this.isBusy(code)) {
          this.detailsBusy = true;
          this.scheduleDetailsRetry();
          this.log.error(`Spy .NET properties request to ${this.managedInspector?.targetLabel ?? "target"} failed (${code}). Spy retries automatically. ${String(error)}`);
        } else this.log.error("Reading all properties failed: " + String(error));
      }
    } finally {
      if (!again && current()) this.post({ type: "propertiesLoading", nodeId, loading: false });
    }
  }
  /** A live capture of the selected object and its window; nothing is saved. */
  private async loadPreview(client: JsonRpcClient, nodeId: string, selection: number): Promise<void> {
    const previewRevision = ++this.previewRevision;
    const current = () =>
      !this.disposed && !this.tutorialActive() && nodeId === this.selectedNodeId &&
      previewRevision === this.previewRevision && selection === this.selection && client === this.client;
    try {
      const response = await this.pickedCall(client, nodeId, (id) => client.request("inspect.preview", { nodeId: id }));
      if (response.nodeId !== nodeId || !current()) return;
      const result = livePreviewImages(response.value);
      if (typeof result === "string") this.post({ type: "objectPreview", nodeId, reason: result });
      else this.post({ type: "objectPreview", nodeId, preview: result });
    } catch (error) {
      if (!current()) return;
      if (isManagedNodeId(nodeId) && this.isStale(error)) {
        this.post({ type: "objectPreview", nodeId, reason: "No preview: the connection to the app ended. Spy is reconnecting." });
        await this.recoverStale(); return;
      }
      this.log.error(String(error));
      this.post({
        type: "objectPreview",
        nodeId,
        reason: error instanceof RpcError && error.code === -32005
          ? ELEMENT_GONE
          : error instanceof RpcError && error.code === -32601
          ? "No preview: it needs a newer wintestkit package. Upgrade it in the WinTestKit side bar."
          : "No preview: the window couldn't be captured. Check that it's visible and try again." + PREVIEW_DETAILS + (error instanceof Error ? error.message : String(error)),
      });
    }
  }
  /** The ids of the pages that describe the window the object is in; none when that can't be told in time. */
  private async pagesOfWindow(nodeId: string): Promise<ReadonlySet<string>> {
    const pages = new Set<string>();
    const client = this.client;
    if (!client) return pages;
    try {
      const { info, ancestors } = await client.request<InspectPropertiesResult>("inspect.properties", { nodeId, includeAncestors: true }, WINDOW_PAGES_WAIT_MS);
      // The nearest window first: a dialog inside the main window has pages of its own.
      const windows = [...(ancestors ?? []), { nodeId, info }].filter((node) => node.info.controlType === "Window").reverse();
      for (const window of windows) {
        const { definitions } = await client.request<InspectDefinitionsResult>("inspect.definitions", { nodeId: window.nodeId }, WINDOW_PAGES_WAIT_MS);
        for (const definition of definitions)
          if (definition.kind === "window") for (const binding of definition.bindings) pages.add(binding.pageId);
        if (pages.size) break;
      }
    } catch (error) {
      this.log.debug("The pages of this window aren't known: " + String(error));
    }
    return pages;
  }
  // -- element definitions -----------------------------------------------------------------
  private async loadDefinitions(
    client: JsonRpcClient,
    nodeId: string,
    selection: number,
  ): Promise<void> {
    const current = () =>
      !this.disposed &&
      !this.tutorialActive() &&
      selection === this.selection &&
      client === this.client;
    this.definitionTargets = [];
    this.post({ type: "definitions", nodeId, state: "loading" });
    try {
      // The server answers within a few seconds however many pages there are, and says how many
      // definitions it hasn't checked yet. Ask again for those until none are left or it gets no further.
      for (let left = Infinity, shown = 0; ;) {
        const response = await this.pickedCall(client, nodeId, (id) => client.request<InspectDefinitionsResult>("inspect.definitions", { nodeId: id }));
        nodeId = response.nodeId;
        const result = response.value;
        if (nodeId !== this.selectedNodeId || client !== this.client) return;
        if (!result) {
          this.post({
            type: "definitions",
            nodeId,
            state: "unavailable",
            reason: "The automation server returned no definitions.",
          });
          return;
        }
        const checking = result.pending > 0 && result.pending < left;
        // What was found so far shows at once, and is drawn again only when more was found.
        if (!checking || result.definitions.length !== shown) {
          this.definitionTargets = result.definitions;
          this.post({
            type: "definitions",
            nodeId,
            state: "ready",
            definitions: result.definitions,
            errors: result.errors,
            pageCount: result.pageCount,
            appRunning: result.appRunning,
            pending: result.pending,
            checking,
          });
        }
        // A newer selection of the same object has its own load, which goes on from here.
        if (!checking || !current()) return;
        left = result.pending;
        shown = result.definitions.length;
      }
    } catch (error) {
      if (!current()) return;
      this.log.error(String(error));
      this.post({
        type: "definitions",
        nodeId,
        state: "unavailable",
        reason: error instanceof Error ? error.message : String(error),
      });
    }
  }
  /** The listed match the panel means: by position when it says so (ids repeat across mounts), else the first with the id. */
  private findDefinition(id: string, index?: number): DefinitionMatch | undefined {
    if (index === undefined) return this.definitionTargets.find((definition) => definition.id === id);
    const definition = this.definitionTargets[index];
    return definition?.id === id ? definition : undefined;
  }
  /** Opens the shared member of a match, or the mount keyword that replaces its root or window. */
  private async openDefinition(
    definition: DefinitionMatch,
    target?: "override" | "windowOverride",
  ): Promise<void> {
    const location = target ? definition[target] : definition;
    if (!location) return;
    const document = await vscode.workspace.openTextDocument(
      vscode.Uri.file(location.file),
    );
    const start = location.range
      ? new vscode.Position(
          location.range.start.line,
          location.range.start.character,
        )
      : new vscode.Position(Math.max(location.line - 1, 0), 0);
    const end = location.range
      ? new vscode.Position(
          location.range.end.line,
          location.range.end.character,
        )
      : start;
    await vscode.window.showTextDocument(document, {
      selection: new vscode.Range(start, end),
      preview: false,
    });
  }
  // Whether highlighting an object also raises its application window. Off by
  // default: the outline is drawn above every window anyway.
  /** The rows of the Basic view: a user setting, never project state. A setting that is not a list reads as empty. */
  private basicProperties(): string[] {
    return this.preferences.get("spy.basicProperties");
  }
  /** Asks the server to read the pinned UI Automation properties along with the basic ones. */
  private includeShown(): { include?: string[] } {
    const names = basicUiaNames(this.basicProperties());
    return names.length ? { include: names } : {};
  }
  private basicQueue: Promise<void> = Promise.resolve();
  /** Changes to the Basic list run one after another, so each starts from what the one before wrote. */
  private updateBasic(change: () => Promise<void>): Promise<void> {
    const next = this.basicQueue.then(change);
    this.basicQueue = next.catch(() => undefined);
    return next;
  }
  private setBasicProperty(key: string, pinned: boolean): Promise<void> {
    return this.updateBasic(async () => {
      const current = this.basicProperties();
      if (pinned && !current.includes(key) && current.length >= MAX_BASIC_PROPERTIES) {
        // The panel has already drawn it pinned: say why it is not, and put it back.
        this.post({
          type: "error",
          message: "At most " + MAX_BASIC_PROPERTIES + " rows can be pinned to the Basic view. Unpin one first.",
        });
        this.state();
        return;
      }
      const next = pinned ? [...current, ...(current.includes(key) ? [] : [key])] : current.filter((item) => item !== key);
      if (next.length === current.length && next.every((item, index) => item === current[index])) return;
      await this.preferences.set("spy.basicProperties", next);
    });
  }
  /** Drops the user's list, so the setting's default applies again. */
  private resetBasicProperties(): Promise<void> {
    return this.updateBasic(async () => {
      await this.preferences.reset("spy.basicProperties");
    });
  }
  // -- the split between the Objects tree and the selected object, kept for each workspace ------
  private static readonly treeWidthKey = "wintestkit.spy.treeWidth";
  private treeWidth(): number | undefined {
    const stored = this.memory?.get<unknown>(SpyView.treeWidthKey);
    return typeof stored === "number" && Number.isFinite(stored) && stored >= MIN_TREE_WIDTH && stored <= MAX_TREE_WIDTH
      ? Math.round(stored)
      : undefined;
  }
  private rememberTreeWidth(width: number | null): void {
    void this.memory?.update(SpyView.treeWidthKey, width ?? undefined);
  }
  /**
   * The tree the Spy shows: the object tree of migrated suites (template parts and items panels
   * hidden, so a label can be pasted into code) or, with Show template parts, the full visual tree.
   */
  private treeKind(): "objects" | "visual" {
    return this.showTemplateParts() ? "visual" : "objects";
  }
  private showTemplateParts(): boolean {
    return this.preferences.get("spy.showTemplateParts");
  }
  /** Loads the whole tree again in the other tree kind, keeping the selection when it can be found. */
  private reloadTree(): Promise<void> {
    const keep = !!this.selectedNodeId && !!this.recallSelection()?.length;
    this.skipRestore = !keep;
    this.restoreIfListed = keep;
    this.invalidateScope();
    return this.refresh();
  }
  private bringToFront(): boolean {
    return this.preferences.get("spy.bringWindowToFront");
  }
  private markersEnabled(): boolean {
    return this.preferences.get("spy.markDefinedObjects");
  }
  private trackNodes(
    client: JsonRpcClient,
    nodes: NodeInfo[],
    reset = false,
  ): void {
    if (reset) {
      this.loadedNodeIds.clear();
      this.coverageRun++;
      this.coveragePending.clear();
    }
    for (const node of nodes) this.loadedNodeIds.add(node.nodeId);
    void this.loadCoverage(
      client,
      nodes.map((node) => node.nodeId),
    );
  }
  private scheduleCoverage(): void {
    if (this.tutorialActive()) return;
    clearTimeout(this.coverageTimer);
    this.coverageTimer = setTimeout(() => {
      const client = this.client;
      if (client && this.view?.visible && this.loadedNodeIds.size)
        void this.loadCoverage(client, [...this.loadedNodeIds]);
    }, 600);
  }
  // Marks the nodes that some definition already points at. The server answers within a small time
  // budget and names the nodes it did not finish, which are asked for again until settled.
  private async loadCoverage(
    client: JsonRpcClient,
    nodeIds: string[],
  ): Promise<void> {
    if (!nodeIds.length || this.tutorialActive() || !this.appRunning || !this.markersEnabled()) return;
    const run = this.coverageRun;
    for (const nodeId of nodeIds) this.coveragePending.add(nodeId);
    // Each coverage request spends up to 250 ms on the server's single inspection worker; during a reveal that
    // delayed every tree level behind it, so a deep pick took 13 s instead of 4 s. The reveal resumes it.
    if (this.revealing) return;
    if (this.coverageWorker?.generation === run) return this.coverageWorker.promise;
    const promise = this.drainCoverage(client, run);
    const worker = { generation: run, promise };
    this.coverageWorker = worker;
    try {
      await promise;
    } finally {
      if (this.coverageWorker === worker) this.coverageWorker = undefined;
    }
  }
  /** Marks what a reveal loaded once it has finished; the nodes waited in the pending set. */
  private resumeCoverage(client: JsonRpcClient): void {
    if (this.disposed || client !== this.client || !this.coveragePending.size) return;
    void this.loadCoverage(client, [...this.coveragePending]);
  }
  private async drainCoverage(client: JsonRpcClient, run: number): Promise<void> {
    const revision = this.revision;
    const stale = () =>
      this.disposed ||
      this.client !== client ||
      run !== this.coverageRun ||
      revision !== this.revision;
    try {
      for (let round = 0; round < 60 && this.coveragePending.size; round++) {
        if (stale() || this.revealing) return;
        const batch = [...this.coveragePending].slice(0, 500);
        for (const nodeId of batch) this.coveragePending.delete(nodeId);
        const result = await client.request<InspectCoverageResult>(
          "inspect.coverage",
          { nodeIds: batch },
        );
        if (stale() || !result) return;
        const pending = new Set(result.pending.filter((nodeId) => batch.includes(nodeId)));
        this.post({
          type: "coverage",
          nodeIds: batch.filter((id) => !pending.has(id)),
          covered: result.covered,
        });
        for (const nodeId of pending) this.coveragePending.add(nodeId);
      }
    } catch (error) {
      this.log.error(String(error)); // markers are optional: the tree still works without them
    }
  }
  dispose(): void {
    this.trace.dispose();
    this.previewViewer.dispose();
    clearTimeout(this.coverageTimer);
    clearInterval(this.keepaliveTimer);
    clearInterval(this.processTimer);
    this.unbind();
    this.disposed = true;
    for (const resolve of this.propertiesWaiters.splice(0)) resolve();
    [...this.subscriptions, ...this.viewSubscriptions, ...this.propertiesSubscriptions].forEach((subscription) =>
      subscription.dispose(),
    );
    this.view = undefined;
  }
}
