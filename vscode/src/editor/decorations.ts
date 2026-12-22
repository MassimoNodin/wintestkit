import * as vscode from "vscode";
import type { DiscoveryStore, LocatedElement } from "../discovery/store";
import type { CheckResult } from "../protocol/generated";
import { normalizedPath } from "../projects";
import { pageKey, type ActionFeedback, type ActionStatus, type ElementAction } from "./lensModel";

/** VS Code clamps a column past the end of a line to the end of that line. */
const END_OF_LINE = Number.MAX_SAFE_INTEGER;

export interface CheckedElement extends LocatedElement {
  result: CheckResult;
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
  private readonly changed = new vscode.EventEmitter<void>();
  readonly onDidChange = this.changed.event;
  private readonly subscriptions: vscode.Disposable[];
  /**
   * Results outlive file closes, saves and edits. Only a window reload (this store lives in memory)
   * or `clear()` discards them; a rediscovery just moves each result to where its element now is.
   */
  constructor(private readonly discovery: DiscoveryStore) {
    this.subscriptions = [
      discovery.onDidChange((project) => this.relocate(project)),
    ];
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
  }
  setScopedResults(results: ReadonlyMap<string, CheckResult>, entries?: ReadonlyMap<string, CheckedElement>): void {
    if (entries) for (const [id, entry] of entries) this.scopedEntries.set(id, entry);
    for (const [id, result] of results) this.scopedResults.set(id, result);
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

export class CheckDecorations implements vscode.Disposable {
  private readonly diagnostics = vscode.languages.createDiagnosticCollection(
    "wintestkit-elements",
  );
  private readonly styles: Record<string, vscode.TextEditorDecorationType>;
  private readonly subscriptions: vscode.Disposable[];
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
      results.onDidChange(() => this.update()),
      vscode.window.onDidChangeVisibleTextEditors(() => this.update()),
    ];
  }
  private update(): void {
    this.diagnostics.clear();
    const diagnostics = new Map<string, vscode.Diagnostic[]>();
    const groupedMounts = new Set<string>();
    const allEntries = [...this.results.entries.values()].map((entry) => ({ entry, scoped: false }));
    allEntries.push(...[...(this.results.scopedEntries?.values() ?? [])].map((entry) => ({ entry, scoped: true })));
    for (const { entry, scoped } of allEntries) {
      if (entry.result.status === "found" || entry.result.status === "not_responding") continue;
      const move = entry.result.diagnostic?.move;
      const found = entry.result.diagnostic?.relocations?.find((item) => !item.sameWindow);
      const mount = move?.kind === "mount" && found;
      if (scoped && !mount) continue;
      const key = mount ? `${normalizedPath(move.file)}:${move.line}:${move.endLine}` : "";
      if (mount && groupedMounts.has(key)) continue;
      if (mount) groupedMounts.add(key);
      const range = entry.element.nameRange;
      const openDocument = mount ? vscode.workspace.textDocuments?.find((doc) => normalizedPath(doc.uri.fsPath) === normalizedPath(move.file)) ?? vscode.window.visibleTextEditors.find((editor) => normalizedPath(editor.document.uri.fsPath) === normalizedPath(move.file))?.document : undefined;
      const column = mount && openDocument && move.line <= openDocument.lineCount ? openDocument.lineAt(move.line - 1).text.indexOf(move.attribute) : -1;
      const problemRange = mount ? new vscode.Range(move.line - 1, Math.max(0, column), move.line - 1, column < 0 ? END_OF_LINE : column + move.attribute.length) : new vscode.Range(range.start.line, range.start.character, range.end.line, range.end.character);
      const problemMessage = found?.page && move
        ? mount ? `The ${move.attribute} box was found in ${found.page!.name}, not ${move.owner}. Move it there.` : `${move.attribute} was found in ${found.page!.name}, not ${move.owner}. Move it there.`
        : entry.result.message ?? entry.result.diagnostic?.message ?? "Element resolution failed";
      const diagnostic = new vscode.Diagnostic(
        problemRange,
        problemMessage,
        vscode.DiagnosticSeverity.Warning,
      );
      diagnostic.source = "WinTestKit";
      const file = mount ? move.file : entry.page.file;
      const list = diagnostics.get(file) ?? [];
      list.push(diagnostic);
      diagnostics.set(file, list);
    }
    for (const [file, list] of diagnostics)
      this.diagnostics.set(vscode.Uri.file(file), list);
    for (const editor of vscode.window.visibleTextEditors) {
      const mounted = new Set<string>();
      for (const [status, style] of Object.entries(this.styles)) {
        const options: vscode.DecorationOptions[] = [];
        for (const { entry, scoped } of allEntries) {
          if (entry.result.status !== status) continue;
          const move = entry.result.diagnostic?.move;
          const found = entry.result.diagnostic?.relocations?.find((item) => !item.sameWindow);
          const mount = scoped && move?.kind === "mount" && found;
          if (scoped && !mount) continue;
          const file = mount ? move.file : entry.page.file;
          if (normalizedPath(file) !== normalizedPath(editor.document.uri.fsPath)) continue;
          const key = mount ? `${normalizedPath(move.file)}:${move.line}:${move.endLine}` : "";
          if (mount && mounted.has(key)) continue;
          if (mount) mounted.add(key);
          const line = mount ? move.line - 1 : entry.element.range.start.line;
          const text = found ? `  \u2192 in ${found.page?.name ?? "another window"}` : status === "ambiguous"
            ? "  \u26a0 " + entry.result.diagnostic?.matchCount + " matches"
            : "  \u2717 not found";
          const position = !mount && editor.document.lineAt(line).text.length > 100 ? entry.element.nameRange.end : { line, character: END_OF_LINE };
          options.push({
            range: new vscode.Range(position.line, position.character, position.line, position.character),
            hoverMessage: relocationHover(entry, editor.document) ?? entry.result.message ?? entry.result.diagnostic?.message,
            renderOptions: { after: { contentText: text } },
          });
        }
        editor.setDecorations(style, options);
      }
    }
  }
  dispose(): void {
    this.subscriptions.forEach((subscription) => subscription.dispose());
    Object.values(this.styles).forEach((style) => style.dispose());
    this.diagnostics.dispose();
  }
}
