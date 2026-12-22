import { friendlyApp } from "../appName";
import * as vscode from "vscode";
import type { Project, ServerManager } from "../server/serverManager";
import { readConfiguration } from "../settings/files";
import { effectiveRunMode } from "../testing/runMode";

const STOPPED_WAITING = Symbol("stopped waiting");

/** The answer to a notification, or STOPPED_WAITING once the token is cancelled first. */
function answerUnlessCancelled<T>(
  answer: Thenable<T>,
  token?: vscode.CancellationToken,
): Promise<T | typeof STOPPED_WAITING> {
  if (!token) return Promise.resolve(answer);
  if (token.isCancellationRequested) return Promise.resolve(STOPPED_WAITING);
  return new Promise((resolve, reject) => {
    const subscription = token.onCancellationRequested(() => {
      subscription.dispose();
      resolve(STOPPED_WAITING);
    });
    answer.then(
      (value) => {
        subscription.dispose();
        resolve(value);
      },
      (error: unknown) => {
        subscription.dispose();
        reject(error);
      },
    );
  });
}

/** A click on Start after the caller stopped waiting still starts the app, as the button says. */
function startLater(answer: Thenable<string | undefined>, start: string | undefined, project: Project): void {
  answer.then(
    (late) => {
      if (late && late === start)
        void vscode.commands.executeCommand("wintestkit.launchApp", { resourceUri: project.root });
    },
    () => undefined,
  );
}

/**
 * Ask for a safe, mode-aware recovery and return true only when retry is appropriate. Cancelling
 * the token stops waiting for an answer (VS Code can't close the notification): the result is then
 * false, and a later click on Start still starts the app, as the button says, without the retry.
 */
export async function recoverStoppedApp(
  project: Project,
  servers: ServerManager,
  token?: vscode.CancellationToken,
): Promise<boolean> {
  if (token?.isCancellationRequested) return false;
  const config = await readConfiguration(project.root);
  if (effectiveRunMode(project.root, config.launch) === "attach") {
    const name = friendlyApp(config);
    // Tests never start the app in this mode, but the user may: the sidebar offers the same button.
    const path = config["app.path"];
    const start = typeof path === "string" && path.trim() ? `Start ${name}` : undefined;
    const answer = vscode.window.showInformationMessage(
      start ? `${name} isn't running.` : `${name} isn't running. Start it yourself, then choose Refresh.`,
      ...(start ? [start] : []),
      "Refresh",
    );
    const choice = await answerUnlessCancelled(answer, token);
    if (choice === STOPPED_WAITING) {
      startLater(answer, start, project);
      return false;
    }
    if (choice && choice === start) {
      await vscode.commands.executeCommand("wintestkit.launchAppStrict", { resourceUri: project.root });
      return true;
    }
    if (choice !== "Refresh") return false;
    const connection = await servers.get(project);
    const status = await connection.client.request<{ running: boolean }>(
      "app.status",
    );
    if (!status.running) {
      void vscode.window.showInformationMessage(`${name} is still stopped.`);
      return false;
    }
    return true;
  }

  const name = friendlyApp(config);
  const start = `Start ${name}`;
  const answer = vscode.window.showInformationMessage(`${name} isn't running.`, start);
  const choice = await answerUnlessCancelled(answer, token);
  if (choice === STOPPED_WAITING) {
    startLater(answer, start, project);
    return false;
  }
  if (choice !== start) return false;
  await vscode.commands.executeCommand("wintestkit.launchAppStrict", {
    resourceUri: project.root,
  });
  return true;
}
