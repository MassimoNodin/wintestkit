import * as vscode from "vscode";
import { plainFailure } from "../plainFailure";
import { Coalesced } from "../coalesce";
import { currentProject, type Projects } from "../projects";
import type { Project } from "../server/serverManager";
import type { DiscoveryStore } from "../discovery/store";
import type { CheckResultsStore } from "../editor/decorations";
import { flowKey, type FlowRuns } from "../editor/flowRuns";
import type { CheckResult, DiscoveryResult } from "../protocol/generated";
import { buildTree, type ElementNode } from "./elementsTreeModel";
import { renderBody } from "./navigationDocument";
import {
  actionsFor,
  checkPresentation,
  emptyMessage,
  findNode,
  navigationExpandedKey,
  navigationSectionKey,
  nodeContext,
  parseNavigationMessage,
  readExpanded,
  readSection,
  reduceNavigation,
  searchTree,
  toNavNodes,
  NavigationSession,
  type NavigationAction,
  type NavigationSection,
} from "./navigationModel";
import { buildProjectTree } from "./projectTreeModel";
import type { Reports } from "../report";
import type { UnusedDefinitions } from "./unusedDefinitions";
import { annotateUnused, type UnusedLookup } from "./unusedAnnotation";
import type { PresenceToolsState, UnusedToolsState } from "./navigationDocument";
import type { SetupMonitor } from "../setup/monitor";
import type { ElementPreviews } from "../editor/elementPreviews";
import { describePresence, presenceTime, type PagePresenceStore, type PresenceEntry } from "../editor/pagePresence";
import type { RowCheck, RowPresence } from "./navigationModel";
import { pageCheckWords } from "../editor/checkStatus";
import type { StatusBar } from "../statusBar";

interface NavigationHost {
  globalState: vscode.Memento;
  workspaceState: vscode.Memento;
  extensionUri: vscode.Uri;
}

interface BuiltTree {
  from: DiscoveryResult[];
  nodes: ElementNode[];
  /** The page rows by id, without the pages mounted inside another. */
  pages: ReadonlyMap<string, ElementNode>;
}

function pagesById(nodes: readonly ElementNode[], found = new Map<string, ElementNode>()): Map<string, ElementNode> {
  for (const node of nodes) {
    if (node.kind === "page") found.set(node.id, node);
    else pagesById(node.children, found);
  }
  return found;
}

/** Open, not open, or undefined when the check could not tell. */
const openState = (entry: PresenceEntry): boolean | undefined =>
  entry.status === "present" ? true : entry.status === "absent" ? false : undefined;

/** The Pages & Flows part of the sidebar view (see `SidebarView`). */
export class ElementsTree implements vscode.Disposable {
  private readonly session: NavigationSession;
  private readonly subscriptions: vscode.Disposable[];
  private view?: vscode.WebviewView;
  private viewSubscriptions: vscode.Disposable[] = [];
  private disposed = false;
  /** Checks report one row or a few pages at a time; the tree is drawn once for each burst of them. */
  private readonly redraw = new Coalesced(() => this.publish());
  /** The trees last built, kept until the pages they were built from change. */
  private readonly built = new Map<NavigationSection, BuiltTree>();
  private marked?: { from: ElementNode[]; filtering: boolean; nodes: ElementNode[] };
  constructor(
    private readonly projects: Projects,
    private readonly discovery: DiscoveryStore,
    private readonly checks: CheckResultsStore,
    private readonly flows: FlowRuns,
    private readonly host?: NavigationHost,
    private readonly reports?: Reports,
    private readonly unused?: UnusedDefinitions,
    private readonly setup?: SetupMonitor,
    private readonly previews?: Pick<ElementPreviews, "treeCapture">,
    private readonly presence?: Pick<
      PagePresenceStore,
      "get" | "progress" | "hasResults" | "clear" | "toggle" | "onDidChange"
    >,
    private readonly status?: Pick<StatusBar, "applicationState" | "onDidChangeApplication">,
  ) {
    this.session = new NavigationSession(
      readSection(host?.globalState.get(navigationSectionKey)),
      readExpanded(host?.workspaceState.get(navigationExpandedKey)),
    );
    const refresh = () => this.redraw.schedule();
    this.subscriptions = [
      projects.onDidChange(refresh),
      discovery.onDidChange(refresh),
      checks.onDidChange(refresh),
      flows.onDidChange(refresh),
      ...(reports ? [reports.onDidChange(refresh)] : []),
      ...(unused
        ? [unused.onDidChange(() => {
            this.marked = undefined;
            refresh();
          })]
        : []),
      ...(presence ? [presence.onDidChange(refresh)] : []),
      // Check results outlive the app they were read from; their rows then say it has closed.
      ...(status ? [status.onDidChangeApplication(() => { if (checks.hasResults) refresh(); })] : []),
      ...(setup ? [setup.onDidChange(() => this.postFocus())] : []),
      vscode.commands.registerCommand(
        "wintestkit.elements.goTo",
        (node: ElementNode) => this.openNode(node),
      ),
      vscode.window.onDidChangeActiveTextEditor(refresh),
    ];
  }
  /** Starts publishing to the sidebar's webview, whose page the sidebar view builds. */
  attach(view: vscode.WebviewView): void {
    if (this.disposed) return;
    this.view = view;
    this.viewSubscriptions.forEach((subscription) => subscription.dispose());
    this.viewSubscriptions = [
      view.onDidDispose(() => {
        if (this.view === view) this.view = undefined;
      }),
    ];
  }
  /** What the sidebar page shows for this part before the first update arrives. */
  initial(): { section: NavigationSection; treeHtml: string; search: string } {
    const { section, html, search } = this.payload();
    return { section, treeHtml: html, search };
  }
  /** Takes a message from the sidebar page; the ones that are not this part's are ignored. */
  handleMessage(value: unknown): void {
    if (!this.disposed) this.onMessage(value);
  }
  getChildren(node?: ElementNode, section?: NavigationSection): ElementNode[] {
    if (node) return node.children;
    return this.tree(section ?? "pages", this.discoveries());
  }
  getTreeItem(node: ElementNode): vscode.TreeItem {
    const item = new vscode.TreeItem(
      node.label,
      node.children.length
        ? vscode.TreeItemCollapsibleState.Collapsed
        : vscode.TreeItemCollapsibleState.None,
    );
    item.id = node.id;
    item.description = node.description;
    item.tooltip = this.resultOf(node)?.message ?? node.tooltip ?? node.description;
    item.contextValue = nodeContext(node);
    const presentation = checkPresentation(this.statusOf(node));
    item.iconPath = new vscode.ThemeIcon(
      presentation?.icon ?? node.icon,
      presentation ? new vscode.ThemeColor(presentation.color) : undefined,
    );
    if (node.file)
      item.command = {
        command: "wintestkit.elements.goTo",
        title: "Go to Definition",
        arguments: [node],
      };
    return item;
  }
  dispose(): void {
    this.disposed = true;
    this.redraw.dispose();
    this.view = undefined;
    this.viewSubscriptions.forEach((subscription) => subscription.dispose());
    this.subscriptions.forEach((subscription) => subscription.dispose());
  }
  /**
   * A component's elements appear once per page that mounts it. A whole-page check marks only the
   * rows under the page it ran on; any other row shows the result of a check of the element itself.
   */
  private statusOf(node: ElementNode): CheckResult["status"] | undefined {
    return this.resultOf(node)?.status;
  }
  private resultOf(node: ElementNode): CheckResult | undefined {
    return this.checks.scopedResults.get(node.id) ??
      (node.elementId ? this.checks.results.get(node.elementId) : undefined);
  }
  private discoveries(): DiscoveryResult[] {
    return this.projects.all
      .map((project) => this.discovery.get(project))
      .filter((result): result is DiscoveryResult => result !== undefined);
  }
  private sectionNodes(discoveries = this.discoveries()): ElementNode[] {
    return this.tree(this.session.section, discoveries);
  }
  private tree(section: NavigationSection, discoveries: DiscoveryResult[]): ElementNode[] {
    const built = this.built.get(section);
    if (built && built.from.length === discoveries.length && built.from.every((from, index) => from === discoveries[index]))
      return built.nodes;
    const nodes = section === "pages" ? buildTree(discoveries) : buildProjectTree(discoveries);
    this.built.set(section, { from: discoveries, nodes, pages: pagesById(nodes) });
    return nodes;
  }
  /** The tree with its unused definitions marked, which only a scan can find. */
  private withUnused(nodes: ElementNode[], filtering: boolean): ElementNode[] {
    if (this.marked?.from !== nodes || this.marked.filtering !== filtering)
      this.marked = { from: nodes, filtering, nodes: annotateUnused(nodes, this.unusedLookup(), filtering) };
    return this.marked.nodes;
  }
  private onMessage(value: unknown): void {
    if (value && typeof value === "object") {
      const data = value as Record<string, unknown>;
      if (data.type === "capturePreview" || data.type === "openCapture") {
        if (typeof data.id !== "string" || !this.previews) return;
        const node = findNode(this.sectionNodes(), data.id);
        if (!node?.file || !node.qualname || !["element", "elements", "window"].includes(node.kind)) return;
        if (data.type === "capturePreview") {
          if (!Number.isSafeInteger(data.requestId)) return;
          const view = this.view;
          void this.previews.treeCapture(node.file, node.qualname).then((capture) => {
            if (view && this.view === view && !this.disposed)
              void view.webview.postMessage({ type: "capturePreview", id: data.id, requestId: data.requestId, capture });
          }).catch(() => {
            if (view && this.view === view && !this.disposed)
              void view.webview.postMessage({ type: "capturePreview", id: data.id, requestId: data.requestId });
          });
        } else if (data.view === "element" || data.view === "window") {
          this.showFailure(Promise.resolve(vscode.commands.executeCommand<void>("wintestkit.openElementCapture", {
            file: node.file, qualname: node.qualname, view: data.view,
          })));
        }
        return;
      }
    }
    if (value && typeof value === "object" && (value as { type?: unknown }).type === "unusedScan") {
      if (!this.unused || this.unused.scanning) return;
      void this.unused.scan().then((summary) => {
        this.publish();
        if (summary.cancelled) void vscode.window.showInformationMessage("Unused-definition scan cancelled. Completed project results remain available.");
        else if (summary.unavailable > 0) void vscode.window.showWarningMessage(`${summary.unavailable} definition(s) could not be checked because the Python reference provider was unavailable or failed. They remain unmarked.`);
      }).catch((error: unknown) => plainFailure("Couldn't check for unused definitions. Try again.", error));
      return;
    }
    if (value && typeof value === "object" && (value as { type?: unknown }).type === "unusedToggle") {
      if (!this.unused?.hasResults) return;
      this.showUnused = !this.showUnused;
      this.publish();
      return;
    }
    if (value && typeof value === "object" && (value as { type?: unknown }).type === "clearResults") {
      if (this.presence?.progress.running) return;
      this.checks.clear();
      this.showOpenOnly = false;
      this.presence?.clear();
      this.publish();
      return;
    }
    if (value && typeof value === "object" && (value as { type?: unknown }).type === "presenceCheck") {
      if (this.presence) this.showFailure(this.presence.toggle());
      return;
    }
    if (value && typeof value === "object" && (value as { type?: unknown }).type === "presenceFilter") {
      if (!this.presence?.hasResults) return;
      this.showOpenOnly = !this.showOpenOnly;
      this.publish();
      return;
    }
    const message = parseNavigationMessage(value);
    if (!message) return;
    const nodes = this.visibleTree().source;
    const effect = reduceNavigation(this.session, nodes, message, Date.now());
    if (!effect) return;
    if (
      message.type === "select" ||
      message.type === "segmentKey" ||
      message.type === "toggle" ||
      message.type === "key"
    )
      this.persist();
    if (effect.type === "action") {
      this.showFailure(this.perform(effect.action, effect.id));
      this.publish();
      return;
    }
    if (effect.openId) {
      const node = findNode(this.sectionNodes(), effect.openId);
      if (node?.file) this.showFailure(this.openNode(node));
    }
    this.publish(effect.reveal === true);
  }
  private showUnused = false;
  /** Show only open pages, and flows that start on one (after Check open pages). */
  private showOpenOnly = false;
  private showFailure(work: Promise<void>): void {
    void work.catch((error: unknown) => {
      void plainFailure("Couldn't complete that page action. Try again.", error);
    });
  }
  private async perform(action: NavigationAction, id: string): Promise<void> {
    const node = findNode(this.sectionNodes(), id);
    if (!node || !actionsFor(node, this.statusOf(node)).includes(action)) return;
    if (action === "findInSpy") {
      if (!node.file || !node.qualname) return;
      // A component's row under a page that was checked stands for the one that page mounts.
      const target = this.checks.scopedEntries.get(node.id)?.checkedAs ?? { file: node.file, qualname: node.qualname };
      await vscode.commands.executeCommand("wintestkit.spy.revealDefinition", target);
      return;
    }
    if (action === "highlight" || action === "check") {
      if (!node.file || !node.qualname) return;
      await vscode.commands.executeCommand(
        action === "highlight"
          ? "wintestkit.highlightElement"
          : "wintestkit.checkElement",
        { file: node.file, qualname: node.qualname },
      );
      return;
    }
    if (action === "run") {
      if (!node.file) return;
      await vscode.commands.executeCommand("wintestkit.runFlow", {
        file: node.file,
        name: node.label,
      });
      return;
    }
    if (action === "checkPage") {
      if (!node.file || !node.page) return;
      await vscode.commands.executeCommand("wintestkit.checkPage", {
        file: node.file,
        page: node.page,
      });
      return;
    }
  }
  private async openNode(node?: ElementNode): Promise<void> {
    if (!node?.file) return;
    const location = node.range ?? {
      start: { line: 0, character: 0 },
      end: { line: 0, character: 0 },
    };
    const range = new vscode.Range(
      location.start.line,
      location.start.character,
      location.end.line,
      location.end.character,
    );
    const editor = await vscode.window.showTextDocument(vscode.Uri.file(node.file), {
      selection: range,
    });
    editor.revealRange(range, vscode.TextEditorRevealType.InCenterIfOutsideViewport);
  }
  private persist(): void {
    if (!this.host) return;
    void this.host.globalState.update(navigationSectionKey, this.session.section);
    void this.host.workspaceState.update(navigationExpandedKey, {
      pages: [...this.session.expanded.pages],
      flows: [...this.session.expanded.flows],
    });
  }
  private publish(reveal = false): void {
    if (!this.view || this.disposed) return;
    const payload = this.payload(reveal);
    void this.view.webview.postMessage(payload);
    this.postFocus();
  }
  /** While the guided setup shows in Test Target this panel is dulled. */
  private postFocus(): void {
    if (!this.view || this.disposed || !this.setup) return;
    void this.view.webview.postMessage({ type: "tour", dim: this.setup.focus.dim });
  }
  private visibleTree(discoveries = this.discoveries()): {
    source: ElementNode[]; beforeSearch: ElementNode[]; unusedState?: UnusedToolsState; presenceState?: PresenceToolsState;
  } {
    const full = this.sectionNodes(discoveries);
    this.session.prune(full);
    const unusedState = this.unusedState();
    let source = unusedState?.scanned ? this.withUnused(full, unusedState.filtering) : full;
    const presenceState = this.presenceState(discoveries);
    if (presenceState?.filtering) source = this.onlyOpen(source);
    const beforeSearch = source;
    source = searchTree(source, this.session.search[this.session.section]).nodes;
    return { source, beforeSearch, unusedState, presenceState };
  }
  private payload(reveal = false): {
    type: "render";
    section: NavigationSection;
    search: string;
    html: string;
    reveal?: boolean;
    unused?: UnusedToolsState;
    presence?: PresenceToolsState;
    canClear: boolean;
    captureSelection?: { id: string; qualname: string };
  } {
    const discoveries = this.discoveries();
    const { source, beforeSearch, unusedState, presenceState } = this.visibleTree(discoveries);
    const query = this.session.search[this.session.section];
    const filteredEmpty = (unusedState?.filtering || presenceState?.filtering) && beforeSearch.length === 0;
    const searchEmpty = !!query && beforeSearch.length > 0 && source.length === 0;
    const suffix = presenceState?.filtering && unusedState?.filtering ? " Turn off Open or Unused to see more."
      : presenceState?.filtering ? " Turn off Open to see more."
      : unusedState?.filtering ? " Turn off Unused to see more." : "";
    const searchNotice = searchEmpty
      ? (this.session.section === "pages" ? `No pages or elements match “${query}”.` : `No flows match “${query}”.`) + suffix
      : undefined;
    const expanded = this.session.effectiveExpanded(source);
    const checked = this.session.section === "pages" && this.checks.hasResults;
    const nodes = toNavNodes(
      source,
      expanded,
      (node) => this.resultOf(node),
      (node) => {
        if (
          node.kind === "page" &&
          node.file &&
          node.page &&
          this.checks.isPageRunning(node.file, node.page)
        )
          return "running";
        if (node.kind !== "flow" || !node.runnable || !node.file) return;
        const status = this.flows.states.get(
          flowKey({ file: node.file, name: node.label }),
        )?.status;
        return status;
      },
      (node) => this.presenceOf(node),
      checked ? (node) => this.pageCheck(node) : undefined,
      (node) => this.checks.scopedResults.has(node.id)
        ? this.checks.isOld(node.id)
        : !!node.elementId && this.checks.isOld(node.elementId),
    );
    const selectedId = this.session.focus[this.session.section];
    const selected = selectedId ? findNode(source, selectedId) : undefined;
    const hasProject = this.projects.all.length > 0;
    const message = {
      type: "render" as const,
      section: this.session.section,
      search: query,
      canClear: !presenceState?.running && (presenceState?.checked || this.checks.hasResults),
      captureSelection: selected?.qualname && ["element", "elements", "window"].includes(selected.kind)
        ? { id: selected.id, qualname: selected.qualname }
        : undefined,
      html: renderBody({
        nodes,
        expanded,
        query,
        focusId: this.session.focus[this.session.section],
        welcome: filteredEmpty
          ? undefined
          : emptyMessage(this.session.section, hasProject, nodes.length),
        notice: !filteredEmpty
          ? searchNotice
          : presenceState?.filtering && unusedState?.filtering
            ? "No open pages have matching unused definitions. Turn off Open or Unused to see more."
            : presenceState?.filtering
              ? this.session.section === "pages"
                ? "No open pages found. Open a page in the app, then choose Recheck."
                : "No flow starts on an open page. A flow shows here only when its start page can be read from its code."
              : "No unused definitions found. Every scanned definition has at least one reference.",
      }),
      ...(unusedState ? { unused: unusedState } : {}),
      ...(presenceState ? { presence: presenceState } : {}),
    };
    return reveal ? { ...message, reveal: true } : message;
  }
  private presenceState(discoveries: DiscoveryResult[]): PresenceToolsState | undefined {
    if (!this.presence) return undefined;
    const checked = this.presence.hasResults;
    let count = 0;
    if (checked) {
      for (const { pages } of discoveries) {
        for (const page of pages) {
          if (this.presence.get(page.file, page.qualname)?.status === "present") count++;
        }
      }
    }
    return { ...this.presence.progress, checked, count, filtering: this.showOpenOnly && checked };
  }
  /**
   * What was found on a page whose elements have all been checked. The page is read as it was built,
   * so filters don't change the count. Asked only for rows being drawn, and answered from the
   * current results and app state every time.
   */
  private pageCheck({ id }: ElementNode): RowCheck | undefined {
    const page = this.built.get("pages")?.pages.get(id);
    if (!page) return undefined;
    const read: CheckResult["status"][] = [];
    const allChecked = (nodes: readonly ElementNode[]): boolean => nodes.every((node) => {
      if (node.kind !== "page") {
        const status = this.statusOf(node);
        if (!status) return false;
        read.push(status);
      }
      return allChecked(node.children);
    });
    if (!allChecked(page.children) || !read.length) return undefined;
    const words = pageCheckWords(read);
    return this.appClosed(page) ? { text: words.text + ", app closed", failed: false } : words;
  }
  /** Whether the app of the row's project is known not to run. */
  private appClosed(node: ElementNode): boolean {
    const project = node.file && this.status ? this.projects.projectFor(vscode.Uri.file(node.file)) : undefined;
    const state = project && this.status?.applicationState(project);
    return !!state && !state.running && !state.error;
  }
  /** Keeps open pages and flows whose start page is open, with the folders and projects above them. */
  private onlyOpen(nodes: readonly ElementNode[]): ElementNode[] {
    return nodes.flatMap((node) => {
      if (node.kind === "page" || node.kind === "flow") return this.presenceOf(node)?.open ? [node] : [];
      if (node.kind !== "folder" && node.kind !== "project") return [node];
      const children = this.onlyOpen(node.children);
      return children.length ? [{ ...node, children }] : [];
    });
  }
  /** The state and tooltip line Check open pages gives a page's own row, or a flow with a known start page. */
  private presenceOf(node: ElementNode): RowPresence | undefined {
    if (!this.presence) return undefined;
    if (node.kind === "page" && !node.mounted && node.file && node.page) {
      const entry = this.presence.get(node.file, node.page);
      return entry && { open: openState(entry), note: describePresence(entry) };
    }
    if (node.kind === "flow" && node.startPage) {
      const start = node.startPage;
      const entry = this.presence.get(start.file, start.page);
      if (!entry) return { note: "Starts on " + start.name };
      const state = entry.status === "present" ? "open" : entry.status === "absent" ? "not open" : "not checked";
      return {
        open: openState(entry),
        note: `Starts on ${start.name}: ${state} (checked ${presenceTime(entry)})`,
      };
    }
    return undefined;
  }
  private unusedState(): UnusedToolsState | undefined {
    if (this.session.section !== "pages" || !this.unused) return undefined;
    const scanned = this.unused.hasResults;
    return {
      scanning: this.unused.scanning,
      scanned,
      count: this.unused.count,
      filtering: this.showUnused && scanned,
    };
  }
  private unusedLookup(): UnusedLookup {
    const unused = this.unused!;
    const owners = this.projects.all.flatMap((project) => {
      const root = this.discovery.get(project)?.root;
      return root === undefined ? [] : [{ project, root, prefix: root + "|" }];
    });
    const byKey = new Map(owners.map(({ project }) => [project.root.toString(), project]));
    return {
      ownerOf: (node) =>
        owners
          .find(({ root, prefix }) => node.id === root || node.id.startsWith(prefix))
          ?.project.root.toString(),
      hasResult: (key) => {
        const project = byKey.get(key);
        return project !== undefined && unused.hasResult(project);
      },
      isUnused: (key, elementId) => {
        const project = byKey.get(key);
        return project !== undefined && unused.has(project, elementId);
      },
    };
  }
  private currentProject(): Project | undefined {
    return currentProject(this.projects);
  }
}
