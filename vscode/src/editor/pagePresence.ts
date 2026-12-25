import * as vscode from "vscode";
import { plainFailure } from "../plainFailure";
import type { Projects } from "../projects";
import { registerWhenOn } from "../enablement";
import { normalizedPath } from "../projects";
import type { DiscoveryStore } from "../discovery/store";
import type { AppStatusResult, PagePresence, PagePresenceResult } from "../protocol/generated";
import { RpcError } from "../server/jsonrpc";
import type { Project, ServerManager } from "../server/serverManager";
import type { StatusBar } from "../statusBar";
import { recoverStoppedApp } from "./appRecovery";
import { pageCheckTimeoutMs } from "./checkTimeout";

/** Pages per request: small, so the answers fill in as it goes and Stop takes effect quickly. */
export const PRESENCE_BATCH = 5;

/** How a check of one project's pages ended. */
type CheckOutcome =
  | { kind: "done" | "cancelled" | "appStopped" | "outdated" }
  | { kind: "failed"; error: unknown };

export interface PresenceEntry {
  status: PagePresence["status"];
  anchor?: string;
  message?: string;
  checkedAt: number;
  /** The root of the project the page belongs to. */
  project?: string;
}

/** Where the check is: shown on the Check open pages button. */
export interface PresenceProgress {
  running: boolean;
  done: number;
  total: number;
}

export function presenceKey(file: string, page: string): string {
  return normalizedPath(file) + "::" + page;
}

const times = new WeakMap<PresenceEntry, string>();

/** The time of day a result was read, for tooltips. Every redraw asks for it, so it is formatted once. */
export function presenceTime(entry: PresenceEntry): string {
  let time = times.get(entry);
  if (time === undefined) times.set(entry, (time = new Date(entry.checkedAt).toLocaleTimeString()));
  return time;
}

/** One line about a page's last check, for its row tooltip. */
export function describePresence(entry: PresenceEntry): string {
  const at = " (checked " + presenceTime(entry) + ")";
  if (entry.status === "present")
    return "Open on screen" + (entry.anchor ? ": found " + entry.anchor : ": found its window") + at;
  if (entry.status === "absent") return "Not open" + at;
  return (entry.message ?? (entry.status === "not_responding" ? "The app wasn't responding." : "Couldn't check this page.")) + at;
}

/**
 * The on-demand "which pages are open?" check: asks the server to look for each discovered page's
 * window and anchor element once, and keeps the answers until the next check or Clear results.
 */
export class PagePresenceStore implements vscode.Disposable {
  private readonly entries = new Map<string, PresenceEntry>();
  private readonly changed = new vscode.EventEmitter<void>();
  readonly onDidChange = this.changed.event;
  private readonly subscriptions: vscode.Disposable[];
  /** The running check's Cancel and Stop. */
  private cancellation?: vscode.CancellationTokenSource;
  /** Stops waiting for an answer to "the app isn't running" when Check is pressed again. */
  private asking?: vscode.CancellationTokenSource;
  private progressState: PresenceProgress = { running: false, done: 0, total: 0 };
  constructor(
    private readonly projects: Projects,
    private readonly discovery: DiscoveryStore,
    private readonly servers: ServerManager,
    private readonly log?: vscode.LogOutputChannel,
    status?: Pick<StatusBar, "applicationState" | "onDidChangeApplication">,
  ) {
    const running = new Set<string>();
    this.subscriptions = [
      ...(status ? [status.onDidChangeApplication((project) => {
        const key = project.root.toString();
        const state = status.applicationState(project);
        if (state?.running) running.add(key);
        else if (state && !state.error && running.delete(key)) this.forget(key);
      })] : []),
      registerWhenOn(projects, "wintestkit.checkOpenPages", () => this.toggle()),
    ];
  }
  get progress(): PresenceProgress {
    return this.progressState;
  }
  /** Whether any page has an answer: the button then offers Recheck and the Show only open filter. */
  get hasResults(): boolean {
    return this.entries.size > 0;
  }
  get(file: string, page: string): PresenceEntry | undefined {
    return this.entries.get(presenceKey(file, page));
  }
  /** Starts a check, or stops the one that is running. */
  async toggle(): Promise<void> {
    if (this.progressState.running) {
      this.cancellation?.cancel();
      return;
    }
    await this.run();
  }
  clear(): void {
    if (!this.entries.size) return;
    this.entries.clear();
    this.changed.fire();
  }
  /** Nothing is open in an app that has closed, so its answers go with it. */
  private forget(project: string): void {
    let changed = false;
    for (const [key, entry] of this.entries)
      if (entry.project === project) changed = this.entries.delete(key) || changed;
    if (changed) this.changed.fire();
  }
  dispose(): void {
    this.cancellation?.cancel();
    this.asking?.cancel();
    this.subscriptions.forEach((subscription) => subscription.dispose());
    this.changed.dispose();
  }
  private async run(): Promise<void> {
    // Pressing Check again while it still asks to start the app replaces that question.
    this.asking?.cancel();
    const asking = new vscode.CancellationTokenSource();
    this.asking = asking;
    try {
      for (;;) {
        const work = this.projects.all
          .map((project) => ({
            project,
            pages: (this.discovery.get(project)?.pages ?? []).map((page) => ({ file: page.file, page: page.qualname })),
          }))
          .filter((item) => item.pages.length > 0);
        if (!work.length) {
          void vscode.window.showInformationMessage("There are no pages to check yet. Add a Page class first.");
          return;
        }
        // Nothing can be open in an app that isn't running, so ask to start it before showing progress.
        const ready = await this.readyToCheck(work, asking.token);
        if (asking.token.isCancellationRequested || !ready.length) return;
        // The app can still close during the check: then ask again, and check again once it runs.
        const stopped = await this.check(ready);
        if (!stopped || !(await this.startAgain(stopped, asking.token))) return;
      }
    } finally {
      if (this.asking === asking) this.asking = undefined;
      asking.dispose();
    }
  }
  /** The projects whose app is running, after offering to start any that isn't. */
  private async readyToCheck<Item extends { project: Project }>(
    work: Item[],
    token: vscode.CancellationToken,
  ): Promise<Item[]> {
    const ready: Item[] = [];
    for (const item of work) {
      if (token.isCancellationRequested) break;
      try {
        const connection = await this.servers.get(item.project);
        const status = await connection.client.request<AppStatusResult>("app.status", {});
        if (status.running || (await recoverStoppedApp(item.project, this.servers, token))) ready.push(item);
      } catch (error) {
        void plainFailure("Couldn't check which pages are open. Check the details and try again.", error, this.log);
      }
    }
    return ready;
  }
  /** Offers to start an app that closed during the check; true once it was started. */
  private async startAgain(project: Project, token: vscode.CancellationToken): Promise<boolean> {
    try {
      return await recoverStoppedApp(project, this.servers, token);
    } catch (error) {
      await plainFailure("Couldn't check which pages are open. Check the details and try again.", error, this.log);
      return false;
    }
  }
  /**
   * Checks the pages with a cancellable progress notification. Messages wait until it has closed,
   * so Cancel and Stop always end it at once. Returns the project whose app closed during the check.
   */
  private async check(
    work: Array<{ project: Project; pages: Array<{ file: string; page: string }> }>,
  ): Promise<Project | undefined> {
    const total = work.reduce((sum, item) => sum + item.pages.length, 0);
    const cancellation = new vscode.CancellationTokenSource();
    this.cancellation = cancellation;
    // A recheck replaces each answer as it arrives, so the rows and the Show only open filter hold steady.
    const startedAt = Date.now();
    let outcome: CheckOutcome = { kind: "done" };
    let last: Project | undefined;
    this.progressState = { running: true, done: 0, total };
    this.changed.fire();
    try {
      await vscode.window.withProgress(
        {
          location: vscode.ProgressLocation.Notification,
          title: "Checking which pages are open",
          cancellable: true,
        },
        async (progress, token) => {
          const subscription = token.onCancellationRequested(() => cancellation.cancel());
          try {
            for (const { project, pages } of work) {
              last = project;
              outcome = await this.checkProject(project, pages, cancellation.token, (count) => {
                this.progressState = { ...this.progressState, done: this.progressState.done + count };
                progress.report({
                  message: `${this.progressState.done} of ${total}`,
                  increment: (100 * count) / total,
                });
                this.changed.fire();
              });
              if (outcome.kind !== "done") break;
            }
          } finally {
            subscription.dispose();
          }
        },
      );
    } finally {
      cancellation.dispose();
      if (this.cancellation === cancellation) this.cancellation = undefined;
      this.progressState = { ...this.progressState, running: false };
      this.changed.fire();
    }
    const finished = outcome as CheckOutcome;
    if (finished.kind === "appStopped") return last;
    if (finished.kind === "outdated") {
      void vscode.window.showWarningMessage("Update WinTestKit to check which pages are open.");
      return undefined;
    }
    if (finished.kind === "failed") {
      await plainFailure("Couldn't check which pages are open. Check the details and try again.", finished.error, this.log);
      return undefined;
    }
    const open = work
      .flatMap((item) => item.pages)
      .map((page) => this.get(page.file, page.page))
      .filter((entry) => entry?.status === "present" && entry.checkedAt >= startedAt).length;
    const done = this.progressState.done;
    vscode.window.setStatusBarMessage(
      finished.kind === "cancelled" && !done
        ? "Stopped checking which pages are open"
        : `$(check) ${open} of ${done} pages open${finished.kind === "cancelled" ? " (stopped early)" : ""}`,
      5000,
    );
    return undefined;
  }
  /** Checks one project's pages in small batches; Cancel stops waiting for the batch at once. */
  private async checkProject(
    project: Project,
    pages: Array<{ file: string; page: string }>,
    token: vscode.CancellationToken,
    advanced: (count: number) => void,
  ): Promise<CheckOutcome> {
    try {
      const connection = await this.servers.get(project);
      for (let start = 0; start < pages.length; start += PRESENCE_BATCH) {
        if (token.isCancellationRequested) return { kind: "cancelled" };
        const batch = pages.slice(start, start + PRESENCE_BATCH);
        const result = await connection.client.request<PagePresenceResult>(
          "page.presence",
          { pages: batch },
          pageCheckTimeoutMs(batch.length),
          { cancellation: token },
        );
        const checkedAt = Date.now();
        batch.forEach((page, index) => {
          const found = result.results[index];
          this.entries.set(presenceKey(page.file, page.page), found
            ? { status: found.status, anchor: found.anchor, message: found.message, checkedAt, project: project.root.toString() }
            : { status: "error", message: "The server returned no result for this page.", checkedAt, project: project.root.toString() });
        });
        advanced(batch.length);
      }
      return { kind: "done" };
    } catch (error) {
      if (token.isCancellationRequested) return { kind: "cancelled" };
      if (error instanceof RpcError && error.code === -32002) return { kind: "appStopped" };
      if (error instanceof RpcError && error.code === -32601) return { kind: "outdated" };
      return { kind: "failed", error };
    }
  }
}
