import * as vscode from "vscode";
import { plainFailure } from "../plainFailure";
import type { Projects } from "../projects";
import { normalizedPath } from "../projects";
import type { DiscoveryStore } from "../discovery/store";
import type { PagePresence, PagePresenceResult } from "../protocol/generated";
import { RpcError } from "../server/jsonrpc";
import type { Project, ServerManager } from "../server/serverManager";
import { recoverStoppedApp } from "./appRecovery";
import { pageCheckTimeoutMs } from "./checkTimeout";

/** Pages per request: small, so the ticks fill in as it goes and Stop takes effect quickly. */
export const PRESENCE_BATCH = 5;

export interface PresenceEntry {
  status: PagePresence["status"];
  anchor?: string;
  message?: string;
  checkedAt: number;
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

/** The time of day a result was read, for tooltips. */
export function presenceTime(entry: PresenceEntry): string {
  return new Date(entry.checkedAt).toLocaleTimeString();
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
  private cancellation?: vscode.CancellationTokenSource;
  private progressState: PresenceProgress = { running: false, done: 0, total: 0 };
  constructor(
    private readonly projects: Projects,
    private readonly discovery: DiscoveryStore,
    private readonly servers: ServerManager,
    private readonly log?: vscode.LogOutputChannel,
  ) {
    this.subscriptions = [
      vscode.commands.registerCommand("wintestkit.checkOpenPages", () => this.toggle()),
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
  dispose(): void {
    this.cancellation?.cancel();
    this.subscriptions.forEach((subscription) => subscription.dispose());
    this.changed.dispose();
  }
  private async run(): Promise<void> {
    const work = this.projects.all
      .map((project) => ({
        project,
        pages: (this.discovery.get(project)?.pages ?? []).map((page) => ({ file: page.file, page: page.qualname })),
      }))
      .filter((item) => item.pages.length > 0);
    const total = work.reduce((sum, item) => sum + item.pages.length, 0);
    if (!total) {
      void vscode.window.showInformationMessage("There are no pages to check yet. Add a Page class first.");
      return;
    }
    const cancellation = new vscode.CancellationTokenSource();
    this.cancellation = cancellation;
    // A recheck replaces each answer as it arrives, so ticks and the Show only open filter hold steady.
    const startedAt = Date.now();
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
          token.onCancellationRequested(() => cancellation.cancel());
          for (const { project, pages } of work) {
            if (cancellation.token.isCancellationRequested) break;
            const finished = await this.checkProject(project, pages, cancellation.token, (count) => {
              this.progressState = { ...this.progressState, done: this.progressState.done + count };
              progress.report({
                message: `${this.progressState.done} of ${total}`,
                increment: (100 * count) / total,
              });
              this.changed.fire();
            });
            if (!finished) break;
          }
        },
      );
      const open = work
        .flatMap((item) => item.pages)
        .map((page) => this.get(page.file, page.page))
        .filter((entry) => entry?.status === "present" && entry.checkedAt >= startedAt).length;
      const stopped = cancellation.token.isCancellationRequested;
      vscode.window.setStatusBarMessage(
        `$(check) ${open} of ${this.progressState.done} pages open${stopped ? " (stopped early)" : ""}`,
        5000,
      );
    } finally {
      cancellation.dispose();
      if (this.cancellation === cancellation) this.cancellation = undefined;
      this.progressState = { ...this.progressState, running: false };
      this.changed.fire();
    }
  }
  /** False when the check should stop: the app isn't running, or the server can't do it. */
  private async checkProject(
    project: Project,
    pages: Array<{ file: string; page: string }>,
    token: vscode.CancellationToken,
    advanced: (count: number) => void,
  ): Promise<boolean> {
    try {
      const connection = await this.servers.get(project);
      for (let start = 0; start < pages.length; start += PRESENCE_BATCH) {
        if (token.isCancellationRequested) return false;
        const batch = pages.slice(start, start + PRESENCE_BATCH);
        let result: PagePresenceResult;
        try {
          result = await connection.client.request<PagePresenceResult>(
            "page.presence",
            { pages: batch },
            pageCheckTimeoutMs(batch.length),
          );
        } catch (error) {
          if (!(error instanceof RpcError) || error.code !== -32002) throw error;
          if (!(await recoverStoppedApp(project, this.servers))) return false;
          result = await connection.client.request<PagePresenceResult>(
            "page.presence",
            { pages: batch },
            pageCheckTimeoutMs(batch.length),
          );
        }
        const checkedAt = Date.now();
        batch.forEach((page, index) => {
          const found = result.results[index];
          this.entries.set(presenceKey(page.file, page.page), found
            ? { status: found.status, anchor: found.anchor, message: found.message, checkedAt }
            : { status: "error", message: "The server returned no result for this page.", checkedAt });
        });
        advanced(batch.length);
      }
      return true;
    } catch (error) {
      if (error instanceof RpcError && error.code === -32601) {
        void vscode.window.showWarningMessage("Update WinTestKit to check which pages are open.");
        return false;
      }
      await plainFailure("Couldn't check which pages are open. Check that the app is running, then try again.", error, this.log);
      return false;
    }
  }
}
