import * as vscode from "vscode";
import type { DiscoveryStore, LocatedElement } from "../discovery/store";
import type { CheckResult } from "../protocol/generated";
import { Coalesced } from "../coalesce";
import { normalizedPath } from "../projects";
import type { StatusBar } from "../statusBar";
import { pageKey, type ActionFeedback, type ActionStatus, type ElementAction } from "./lensModel";

/** VS Code clamps a column past the end of a line to the end of that line. */
const END_OF_LINE = Number.MAX_SAFE_INTEGER;

export interface CheckedElement extends LocatedElement {
  result: CheckResult;
  /** How a page check named a mounted component's element: from the page, through its mounts. */
  checkedAs?: { file: string; qualname: string };
}
export class CheckResultsStore implements vscode.Disposable {
  readonly results = new Map<string, CheckResult>();
  readonly entries = new Map<string, CheckedElement>();
  readonly feedback = new Map<string, ActionFeedback>();
  /** When each shown highlight or check result was read. */
  private readonly readAt = new Map<string, Partial<Record<ElementAction, number>>>();
  /**
   * Whole-page check results of mounted components' elements, by Page Tree row id. A component's
   * rows repeat under every page that mounts it, so these belong to the one page that was checked.
   */
  readonly scopedResults = new Map<string, CheckResult>();
  readonly scopedEntries = new Map<string, CheckedElement>();
  private readonly feedbackLocations = new Map<string, LocatedElement>();
  private readonly runningPages = new Set<string>();
  /** When each stored result was read, by the id it is stored under. */
  private readonly storedAt = new Map<string, number>();
  /** When each project's app last closed. It stays after a new start: the results are still from the old one. */
  private readonly lastClosed = new Map<string, number>();
  /** The app each project was last seen with, and whether it was closed. */
  private readonly apps = new Map<string, { app?: string; closed: boolean }>();
  private readonly changed = new vscode.EventEmitter<void>();
  readonly onDidChange = this.changed.event;
  private readonly subscriptions: vscode.Disposable[];
  /**
   * Results outlive file closes, saves and edits. Only a window reload (this store lives in memory)
   * or `clear()` discards them; a rediscovery just moves each result to where its element now is.
   */
  constructor(
    private readonly discovery: DiscoveryStore,
    private readonly status?: Pick<StatusBar, "applicationState" | "onDidChangeApplication">,
  ) {
    this.subscriptions = [
      discovery.onDidChange((project) => this.relocate(project)),
      ...(status ? [status.onDidChangeApplication((project) => this.appChanged(project))] : []),
    ];
  }
  /** Marks results as old when their app closes, and drops them when the project tests another app. */
  private appChanged(project: LocatedElement["project"]): void {
    const state = this.status?.applicationState(project);
    if (!state || state.error) return;
    const key = project.root.toString();
    const before = this.apps.get(key);
    const closed = !state.running;
    this.apps.set(key, { app: state.app ?? before?.app, closed });
    if (before?.app !== undefined && state.app !== undefined && before.app !== state.app) this.clearProject(key);
    if (!closed || before?.closed) return;
    this.lastClosed.set(key, Date.now());
    if (this.results.size || this.scopedResults.size) this.changed.fire();
  }
  private clearProject(key: string): void {
    const own = (entry: LocatedElement) => entry.project.root.toString() === key;
    for (const [id, entry] of [...this.entries, ...this.feedbackLocations]) if (own(entry)) this.drop(id);
    for (const [id, entry] of [...this.scopedEntries]) {
      if (!own(entry)) continue;
      this.scopedEntries.delete(id);
      this.scopedResults.delete(id);
      this.storedAt.delete(id);
    }
    this.changed.fire();
  }
  /** Whether the app has closed since a stored result was read, so it says nothing about the screen any more. */
  isOld(id: string): boolean {
    const entry = this.scopedEntries.get(id) ?? this.entries.get(id);
    const at = this.storedAt.get(id);
    return !!entry && at !== undefined && at <= (this.lastClosed.get(entry.project.root.toString()) ?? -1);
  }
  private relocate(project: LocatedElement["project"]): void {
    const discovered = this.discovery.get(project);
    if (!discovered) return;
    const current = new Map<string, LocatedElement>();
    for (const page of discovered.pages)
      for (const element of page.elements)
        current.set(element.id, { project, page, element });
    const key = project.root.toString();
    let changed = false;
    for (const [id, entry] of this.entries) {
      if (entry.project.root.toString() !== key) continue;
      const moved = current.get(id);
      if (moved) this.entries.set(id, { ...entry, ...moved });
      else this.drop(id);
      changed = true;
    }
    for (const [id, entry] of this.feedbackLocations) {
      if (entry.project.root.toString() !== key) continue;
      const moved = current.get(id);
      if (moved) this.feedbackLocations.set(id, moved);
      else this.drop(id);
      changed = true;
    }
    if (changed) this.changed.fire();
  }
  private drop(id: string): void {
    this.feedback.delete(id);
    this.readAt.delete(id);
    this.feedbackLocations.delete(id);
    this.results.delete(id);
    this.entries.delete(id);
    this.storedAt.delete(id);
  }
  setScopedResults(results: ReadonlyMap<string, CheckResult>, entries?: ReadonlyMap<string, CheckedElement>): void {
    if (entries) for (const [id, entry] of entries) this.scopedEntries.set(id, entry);
    for (const [id, result] of results) {
      this.scopedResults.set(id, result);
      this.storedAt.set(id, Date.now());
    }
    this.changed.fire();
  }
  setPageRunning(file: string, qualname: string, running: boolean): void {
    const key = pageKey(file, qualname);
    if (running === this.runningPages.has(key)) return;
    if (running) this.runningPages.add(key);
    else this.runningPages.delete(key);
    this.changed.fire();
  }
  isPageRunning(file: string, qualname: string): boolean {
    return this.runningPages.has(pageKey(file, qualname));
  }
  get hasResults(): boolean {
    if (this.results.size || this.scopedResults.size) return true;
    for (const feedback of this.feedback.values()) {
      if (Object.values(feedback).some((action) => action.status !== "running")) return true;
    }
    return false;
  }
  /** Discards every stored result, as the Page Tree's clear button does. */
  clear(): void {
    this.results.clear();
    this.scopedResults.clear();
    this.scopedEntries.clear();
    this.entries.clear();
    this.feedback.clear();
    this.readAt.clear();
    this.storedAt.clear();
    this.feedbackLocations.clear();
    this.changed.fire();
  }
  setFeedback(
    entry: LocatedElement,
    action: ElementAction,
    status: ActionStatus,
    expected?: ActionStatus,
  ): boolean {
    if (expected && this.feedback.get(entry.element.id)?.[action] !== expected)
      return false;
    this.feedbackLocations.set(entry.element.id, entry);
    this.feedback.set(entry.element.id, {
      ...this.feedback.get(entry.element.id),
      [action]: status,
    });
    if (status.status !== "running")
      this.readAt.set(entry.element.id, { ...this.readAt.get(entry.element.id), [action]: Date.now() });
    this.changed.fire();
    return true;
  }
  /** When the shown result of an action was read; undefined without a finished result. */
  resultTime(elementId: string, action: ElementAction): number | undefined {
    const status = this.feedback.get(elementId)?.[action]?.status;
    return status && status !== "running" ? this.readAt.get(elementId)?.[action] : undefined;
  }
  /** Whether any result with a time is shown. */
  get hasTimes(): boolean {
    return this.readAt.size > 0;
  }
  /** Removes a pending status without recording a result, unless something newer replaced it. */
  clearFeedback(entry: LocatedElement, action: ElementAction, expected: ActionStatus): void {
    const current = this.feedback.get(entry.element.id);
    if (!current || current[action] !== expected) return;
    const rest = { ...current };
    delete rest[action];
    this.feedback.set(entry.element.id, rest);
    this.changed.fire();
  }
  set(entry: CheckedElement): void {
    this.entries.set(entry.element.id, entry);
    this.results.set(entry.element.id, entry.result);
    this.storedAt.set(entry.element.id, Date.now());
    this.changed.fire();
  }
  remove(id: string): void {
    this.drop(id);
    this.changed.fire();
  }
  dispose(): void {
    this.subscriptions.forEach((subscription) => subscription.dispose());
    this.changed.dispose();
  }
}

function relocationHover(entry: CheckedElement, document: vscode.TextDocument): vscode.MarkdownString | undefined {
  const diagnostic = entry.result.diagnostic;
  const found = diagnostic?.relocations?.find((item) => !item.sameWindow);
  if (!diagnostic || !found) return undefined;
  const move = diagnostic.move;
  const name = entry.element.name;
  const message = new vscode.MarkdownString();
  message.appendMarkdown(`${name} isn't in ${diagnostic.searchedIn}. It was found in ${found.window}${found.page ? `, which the ${found.page.name} page describes` : ""}.\n\n`);
  if (found.page && move) {
    const source = normalizedPath(move.file) === normalizedPath(document.uri.fsPath) ? document : vscode.workspace.textDocuments?.find((item) => normalizedPath(item.uri.fsPath) === normalizedPath(move.file));
    const hintedMount = move.kind === "mount" ? /^move (`[^`]+`) to /.exec(diagnostic.hint ?? "")?.[1] : undefined;
    const subject = move.kind === "mount" && source && move.line <= source.lineCount
      ? `\`${source.lineAt(move.line - 1).text.trim()}\`` : hintedMount ?? "it";
    message.appendMarkdown(`Move ${subject} to ${found.page.name} in ${vscode.workspace.asRelativePath(found.page.file)}, then check again.\n\n`);
  }
  const link = (title: string, command: string, args: unknown[]) => `[${title}](command:${command}?${encodeURIComponent(JSON.stringify(args))})`;
  const links: string[] = [];
  if (found.page && move) links.push(link(`Move to ${found.page.name}`, "wintestkit.moveRelocation", [{ move, page: found.page }]));
  links.push(link("Show in Spy", "wintestkit.spy.revealRelocation", [found.path]));
  links.push(link("Check again", "wintestkit.checkElement", [{ file: entry.page.file, qualname: entry.element.qualname }]));
  message.appendMarkdown(links.join(" \u00b7 ") + `\n\n*Details: Searched in ${diagnostic.searchedIn}; found at ${found.path}.*`);
  message.isTrusted = { enabledCommands: ["wintestkit.moveRelocation", "wintestkit.spy.revealRelocation", "wintestkit.checkElement"] };
  return message;
}

/** A stored result that isn't a success. */
interface Problem {
  entry: CheckedElement;
  /** Its app has closed since: it stays as a dimmed note on the line, and is no longer a problem. */
  old: boolean;
  /** Where the box was found instead. */
  found: Relocation | undefined;
  /** The mount to move, when the whole component belongs to another page. */
  mount: (Move & { key: string }) | undefined;
  /** The mount whose line gets the inline mark; without one it is the element's own line. */
  marked: (Move & { key: string }) | undefined;
}
type Move = NonNullable<NonNullable<CheckResult["diagnostic"]>["move"]>;
type Relocation = NonNullable<NonNullable<CheckResult["diagnostic"]>["relocations"]>[number];

function problemOf(entry: CheckedElement, scoped: boolean, old: boolean): Problem | undefined {
  const { status, diagnostic } = entry.result;
  if (status === "found" || status === "not_responding") return undefined;
  const move = diagnostic?.move;
  const found = diagnostic?.relocations?.find((item) => !item.sameWindow);
  const mount = move?.kind === "mount" && found
    ? { ...move, key: `${normalizedPath(move.file)}:${move.line}:${move.endLine}` } : undefined;
  // A component's own rows repeat under every page that mounts it, so only a wrong mount is marked.
  if (scoped && !mount) return undefined;
  return { entry, old, found, mount, marked: scoped ? mount : undefined };
}

export class CheckDecorations implements vscode.Disposable {
  private readonly diagnostics = vscode.languages.createDiagnosticCollection(
    "wintestkit-elements",
  );
  private readonly styles: Record<string, vscode.TextEditorDecorationType>;
  private readonly subscriptions: vscode.Disposable[];
  /** Checking a page stores one result after another; the marks are drawn once for all of them. */
  private readonly redraw = new Coalesced(() => this.update());
  constructor(private readonly results: CheckResultsStore) {
    // Only problems are marked, with inline text and no gutter icon. A passing element is left
    // unmarked; the "Found" CodeLens still reports it.
    this.styles = Object.fromEntries(
      ["not_found", "ambiguous"].map((status) => [
        status,
        vscode.window.createTextEditorDecorationType({
          after: { color: new vscode.ThemeColor("editorCodeLens.foreground") },
        }),
      ]),
    );
    this.subscriptions = [
      results.onDidChange(() => this.redraw.schedule()),
      vscode.window.onDidChangeVisibleTextEditors(() => this.redraw.schedule()),
    ];
  }
  private update(): void {
    this.diagnostics.clear();
    const diagnostics = new Map<string, vscode.Diagnostic[]>();
    const groupedMounts = new Set<string>();
    const problems: Problem[] = [];
    const inFile = new Map<string, Problem[]>();
    const add = (id: string, entry: CheckedElement, scoped: boolean) => {
      const problem = problemOf(entry, scoped, this.results.isOld(id));
      if (!problem) return;
      problems.push(problem);
      const file = normalizedPath(problem.marked?.file ?? entry.page.file);
      const list = inFile.get(file);
      if (list) list.push(problem);
      else inFile.set(file, [problem]);
    };
    for (const [id, entry] of this.results.entries) add(id, entry, false);
    for (const [id, entry] of this.results.scopedEntries) add(id, entry, true);
    for (const { entry, old, found, mount } of problems) {
      if (old) continue;
      const move = entry.result.diagnostic?.move;
      if (mount && groupedMounts.has(mount.key)) continue;
      if (mount) groupedMounts.add(mount.key);
      const range = entry.element.nameRange;
      const openDocument = mount ? vscode.workspace.textDocuments?.find((doc) => normalizedPath(doc.uri.fsPath) === normalizedPath(mount.file)) ?? vscode.window.visibleTextEditors.find((editor) => normalizedPath(editor.document.uri.fsPath) === normalizedPath(mount.file))?.document : undefined;
      const column = mount && openDocument && mount.line <= openDocument.lineCount ? openDocument.lineAt(mount.line - 1).text.indexOf(mount.attribute) : -1;
      const problemRange = mount ? new vscode.Range(mount.line - 1, Math.max(0, column), mount.line - 1, column < 0 ? END_OF_LINE : column + mount.attribute.length) : new vscode.Range(range.start.line, range.start.character, range.end.line, range.end.character);
      const problemMessage = found?.page && move
        ? mount ? `The ${move.attribute} box was found in ${found.page!.name}, not ${move.owner}. Move it there.` : `${move.attribute} was found in ${found.page!.name}, not ${move.owner}. Move it there.`
        : entry.result.message ?? entry.result.diagnostic?.message ?? "Element resolution failed";
      const diagnostic = new vscode.Diagnostic(
        problemRange,
        problemMessage,
        vscode.DiagnosticSeverity.Warning,
      );
      diagnostic.source = "WinTestKit";
      const file = mount?.file ?? entry.page.file;
      const list = diagnostics.get(file) ?? [];
      list.push(diagnostic);
      diagnostics.set(file, list);
    }
    for (const [file, list] of diagnostics)
      this.diagnostics.set(vscode.Uri.file(file), list);
    for (const editor of vscode.window.visibleTextEditors) {
      const shown = inFile.get(normalizedPath(editor.document.uri.fsPath)) ?? [];
      const mounted = new Set<string>();
      for (const [status, style] of Object.entries(this.styles)) {
        const options: vscode.DecorationOptions[] = [];
        for (const { entry, old, found, marked: mount } of shown) {
          if (entry.result.status !== status) continue;
          if (mount && mounted.has(mount.key)) continue;
          if (mount) mounted.add(mount.key);
          const line = mount ? mount.line - 1 : entry.element.range.start.line;
          const place = found?.page?.name ?? "another window";
          const matches = entry.result.diagnostic?.matchCount + " matches";
          const text = old
            ? `  ${found ? "was in " + place : status === "ambiguous" ? "had " + matches : "was not found"} before the app closed`
            : found ? `  \u2192 in ${place}` : status === "ambiguous" ? "  \u26a0 " + matches : "  \u2717 not found";
          const position = !mount && editor.document.lineAt(line).text.length > 100 ? entry.element.nameRange.end : { line, character: END_OF_LINE };
          options.push({
            range: new vscode.Range(position.line, position.character, position.line, position.character),
            hoverMessage: relocationHover(entry, editor.document) ?? entry.result.message ?? entry.result.diagnostic?.message,
            renderOptions: { after: { contentText: text, ...(old ? { color: new vscode.ThemeColor("disabledForeground") } : {}) } },
          });
        }
        editor.setDecorations(style, options);
      }
    }
  }
  dispose(): void {
    this.redraw.dispose();
    this.subscriptions.forEach((subscription) => subscription.dispose());
    Object.values(this.styles).forEach((style) => style.dispose());
    this.diagnostics.dispose();
  }
}
