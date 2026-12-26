import type * as vscode from "vscode";
import { effectiveRunMode } from "../testing/runMode";

/** The application's name where a sentence starts with it. */
export const sentence = (name: string) => (name === "the application" ? "The application" : name);

/** Why nothing works on an app that runs as administrator while VS Code doesn't, and what to do. */
export function blockedText(name: string): string {
  return `${sentence(name)} runs as administrator and VS Code doesn't, so Windows blocks the Spy, checks and tests. Restart VS Code as administrator, or close ${name} and start it normally.`;
}

/** Asked before VS Code restarts itself; `reading` when only the Spy needs it, for an app that isn't the tested one. */
export function restartQuestion(name: string, reading = false): { message: string; detail: string; button: string } {
  return {
    message: "Restart VS Code as administrator?",
    detail: [
      reading
        ? `The Spy can only read ${name} when VS Code is administrator too.`
        : `WinTestKit can only start and test ${name} as administrator when VS Code is administrator too.`,
      "All VS Code windows close and open again, and running terminals stop.",
      "Windows then asks for your permission.",
    ].join("\n\n"),
    button: "Restart as administrator",
  };
}

// The checkbox beside Launch and Restart: remembered per project, on this PC only.
let state: vscode.Memento | undefined;
const listeners = new Set<() => unknown>();
export const onDidChangeAdministrator: vscode.Event<void> = (listener, thisArgs, disposables) => {
  const callback = () => listener.call(thisArgs, undefined);
  listeners.add(callback);
  const disposable = { dispose: () => { listeners.delete(callback); } };
  disposables?.push(disposable);
  return disposable;
};
export function initializeAdministrator(storage: vscode.Memento): void { state = storage; }
const key = (root: vscode.Uri) => `wintestkit.app.administrator:${root.toString()}`;
export const administratorChosen = (root: vscode.Uri): boolean => state?.get<boolean>(key(root)) === true;
export async function chooseAdministrator(root: vscode.Uri, chosen: boolean): Promise<void> {
  if (!state) throw new Error("The administrator choice is not initialized.");
  await state.update(key(root), chosen || undefined);
  listeners.forEach((listener) => listener());
}

/**
 * Whether Launch, Restart and the Testing tab's runs start the app as administrator. The checkbox counts only
 * where it is shown (a fresh copy for each test), and only an `elevated` VS Code can use what it starts then.
 */
export function startsAsAdministrator(root: vscode.Uri, configuredLaunch: unknown, elevated: boolean | undefined): boolean {
  return !!elevated && administratorChosen(root) && effectiveRunMode(root, configuredLaunch) !== "attach";
}
