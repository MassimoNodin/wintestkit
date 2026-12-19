import * as vscode from "vscode";
import type { SetupAction, SetupProblem } from "./problem";

/** Where a pop-up came from: the setup checks, or a server that refused to start. */
export type NoticeOwner = "setup" | "server";

/** Runs the commands every setup problem button stands for. */
export async function runSetupAction(action: SetupAction, root: vscode.Uri): Promise<void> {
  switch (action.command) {
    case "installPackage":
      return void (await vscode.commands.executeCommand("wintestkit.installCompatiblePackage", root));
    case "updateExtension":
      return void (await vscode.commands.executeCommand("wintestkit.updateExtension"));
    case "interpreter":
      return void (await vscode.commands.executeCommand("wintestkit.selectInterpreter", root));
    default:
      return;
  }
}

/** Writes the technical lines of a problem to the log and shows the log. */
export function showProblemDetails(problem: SetupProblem, log: vscode.LogOutputChannel): void {
  log.info(`${problem.title}: ${problem.message}`);
  for (const line of problem.details) log.info(`  ${line}`);
  log.show();
}

/**
 * Shows each setup problem once per project until it is solved. The same problem found by the setup
 * checks and by a server that would not start is one pop-up; a different problem may pop up again.
 */
export class ProblemNotices {
  private readonly shown = new Map<string, string>();

  private key(root: vscode.Uri, owner: NoticeOwner): string {
    return `${root.toString()}|${owner}`;
  }

  /** The pop-up was or is already on screen for this problem. */
  has(root: vscode.Uri, problem: SetupProblem): boolean {
    return (["setup", "server"] as const).some((owner) => this.shown.get(this.key(root, owner)) === problem.signature);
  }

  /** Returns whether a pop-up opened. `act` runs a button: it handles the ones `runSetupAction` does not know. */
  show(
    root: vscode.Uri,
    problem: SetupProblem,
    owner: NoticeOwner,
    log: vscode.LogOutputChannel,
    act: (action: SetupAction, root: vscode.Uri) => Promise<void> = runSetupAction,
  ): boolean {
    if (this.has(root, problem)) {
      this.shown.set(this.key(root, owner), problem.signature);
      return false;
    }
    this.shown.set(this.key(root, owner), problem.signature);
    const buttons = [...problem.actions.map((action) => action.label), "Details"];
    const text = problem.notice ?? problem.message;
    const popup = problem.tone === "error"
      ? vscode.window.showErrorMessage(text, ...buttons)
      : vscode.window.showWarningMessage(text, ...buttons);
    void Promise.resolve(popup)
      .then(async (choice) => {
        if (choice === "Details") return showProblemDetails(problem, log);
        const action = problem.actions.find((candidate) => candidate.label === choice);
        if (action) await act(action, root);
      })
      .then(undefined, (error) => log.error(String(error)));
    return true;
  }

  /** Forgets everything shown: for a fresh start and for tests. */
  reset(): void {
    this.shown.clear();
  }

  /** The problem is gone: the next one, even of the same kind, may pop up. */
  clear(root: vscode.Uri, owner: NoticeOwner): void {
    this.shown.delete(this.key(root, owner));
  }
}

export const problemNotices = new ProblemNotices();
