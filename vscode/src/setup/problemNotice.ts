import * as vscode from "vscode";
import type { SetupAction, SetupProblem } from "./problem";

/** Where a pop-up came from: the setup checks, or a server that refused to start. */
export type NoticeOwner = "setup" | "server";

/** Runs the commands every setup problem button stands for. */
export async function runSetupAction(action: SetupAction, root: vscode.Uri): Promise<void> {
  switch (action.command) {
    case "installPackage":
      return void (await vscode.commands.executeCommand("wintestkit.installCompatiblePackage", root));
    case "createVenv":
      return void (await vscode.commands.executeCommand("wintestkit.createVenv", root));
    case "updateExtension":
      return void (await vscode.commands.executeCommand("wintestkit.updateExtension"));
    case "interpreter":
      return void (await vscode.commands.executeCommand("wintestkit.selectInterpreter", root));
    default:
      return;
  }
}

/** A pop-up that can still be changed or closed after it opened. */
export interface Notice {
  update(text: string): void;
  close(): void;
}

const noticeCommand = "wintestkit.noticeAction";
const openNotices = new Map<number, { choose(button: string): void }>();
let lastNotice = 0;

/** Lets the links in the pop-ups run their action. */
export function registerNoticeActions(): vscode.Disposable {
  return vscode.commands.registerCommand(noticeCommand, (id: number, button: string) => openNotices.get(id)?.choose(button));
}

/**
 * Opens a pop-up that the extension can close when what it says is no longer true. VS Code can't close
 * the usual messages, only a progress notification, so this is one: its actions are links and it has no
 * running bar. It stays until `close`, a link or its Dismiss button.
 */
export function openNotice(text: string, buttons: string[], act: (button: string) => void): Notice {
  const id = ++lastNotice;
  const links = buttons.map((button) => `[${button}](command:${noticeCommand}?${encodeURIComponent(JSON.stringify([id, button]))})`).join(" \u00b7 ");
  // VS Code cuts a long message, and the links are at its end.
  const message = (words: string) => `${words.length > 500 ? words.slice(0, 499) + "\u2026" : words} ${links}`;
  let report: (words: string) => void = () => undefined;
  let close: () => void = () => undefined;
  const closed = new Promise<void>((resolve) => (close = resolve));
  openNotices.set(id, {
    choose(button) {
      close();
      act(button);
    },
  });
  void vscode.window.withProgress(
    // VS Code shows a text here as the button's label; its type only knows "Cancel".
    { location: vscode.ProgressLocation.Notification, cancellable: "Dismiss" as unknown as boolean },
    (progress, token) => {
      // Without an increment VS Code would run its bar as if something were loading.
      report = (words) => progress.report({ message: message(words), increment: 0 });
      report(text);
      token.onCancellationRequested(close);
      return closed;
    },
  );
  void closed.then(() => openNotices.delete(id));
  return { update: (words) => report(words), close };
}

/** Writes the technical lines of a problem to the log and shows the log. */
export function showProblemDetails(problem: SetupProblem, log: vscode.LogOutputChannel): void {
  log.info(`${problem.title}: ${problem.message}`);
  for (const line of problem.details) log.info(`  ${line}`);
  log.show();
}

interface Shown {
  signature: string;
  text: string;
  notice?: Notice;
}

/**
 * Shows each setup problem once per project until it is solved, and closes its pop-up then. The same
 * problem found by the setup checks and by a server that would not start is one pop-up; a different
 * problem takes the place of the one before.
 */
export class ProblemNotices {
  private readonly shown = new Map<string, Shown>();

  private key(root: vscode.Uri, owner: NoticeOwner): string {
    return `${root.toString()}|${owner}`;
  }

  /** What was shown for this problem, by either owner. */
  private find(root: vscode.Uri, signature: string | undefined): Shown | undefined {
    return (["setup", "server"] as const).map((owner) => this.shown.get(this.key(root, owner))).find((shown) => shown && shown.signature === signature);
  }

  /** The pop-up was or is already on screen for this problem. */
  has(root: vscode.Uri, problem: SetupProblem): boolean {
    return !!this.find(root, problem.signature);
  }

  /** Returns whether a pop-up opened. `act` runs a button: it handles the ones `runSetupAction` does not know. */
  show(
    root: vscode.Uri,
    problem: SetupProblem,
    owner: NoticeOwner,
    log: vscode.LogOutputChannel,
    act: (action: SetupAction, root: vscode.Uri) => Promise<void> = runSetupAction,
  ): boolean {
    const key = this.key(root, owner);
    const text = problem.notice ?? problem.message;
    const known = this.find(root, problem.signature);
    if (known) {
      if (this.shown.get(key) !== known) this.forget(root, owner);
      this.shown.set(key, known);
      if (known.text !== text) known.notice?.update((known.text = text));
      return false;
    }
    this.forget(root, owner);
    const shown: Shown = { signature: problem.signature, text };
    this.shown.set(key, shown);
    shown.notice = openNotice(text, [...problem.actions.map((action) => action.label), "Details"], (choice) => {
      const action = problem.actions.find((candidate) => candidate.label === choice);
      if (!action) return showProblemDetails(problem, log);
      act(action, root).catch((error) => log.error(String(error)));
    });
    return true;
  }

  /** Takes a problem off the screen, unless the other owner still has it. */
  private forget(root: vscode.Uri, owner: NoticeOwner): void {
    const key = this.key(root, owner);
    const shown = this.shown.get(key);
    this.shown.delete(key);
    if (shown && !this.find(root, shown.signature)) shown.notice?.close();
  }

  /** Forgets everything shown: for a fresh start and for tests. */
  reset(): void {
    for (const shown of this.shown.values()) shown.notice?.close();
    this.shown.clear();
  }

  /** The problem is gone, whoever found it: its pop-up closes, and the next one, even of the same kind, may open. */
  clear(root: vscode.Uri, owner: NoticeOwner): void {
    const signature = this.shown.get(this.key(root, owner))?.signature;
    this.forget(root, owner);
    for (const other of ["setup", "server"] as const)
      if (signature !== undefined && this.shown.get(this.key(root, other))?.signature === signature) this.forget(root, other);
  }
}

export const problemNotices = new ProblemNotices();
