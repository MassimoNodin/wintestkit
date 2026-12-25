import * as vscode from "vscode";

const KEY = "wintestkit.enabled";
export const ENABLED_CONTEXT = "wintestkit.enabled";

/** What these do doesn't depend on a project, so they work before WinTestKit is enabled. */
export const WORKS_WHILE_OFF: ReadonlySet<string> = new Set([
  "wintestkit.enable",
  "wintestkit.disable",
  "wintestkit.showOutput",
  "wintestkit.saveDiagnostics",
  "wintestkit.updateExtension",
]);

/** The answer to a command that needs WinTestKit on, such as one run by a keyboard shortcut. */
export async function offerEnable(): Promise<void> {
  const choice = await vscode.window.showInformationMessage("WinTestKit is off in this workspace.", "Enable");
  if (choice === "Enable") await vscode.commands.executeCommand("wintestkit.enable");
}

/** Registers a command that needs WinTestKit on: while it is off, running it says so instead of doing nothing. */
export function registerWhenOn<Args extends unknown[]>(
  projects: { readonly off?: boolean },
  command: string,
  handler: (...args: Args) => unknown,
): vscode.Disposable {
  return vscode.commands.registerCommand(command, (...args: unknown[]) => projects.off ? offerEnable() : handler(...(args as Args)));
}

/**
 * Whether the user has turned WinTestKit on for this workspace. Until they do, the extension shows
 * one button with the projects it found in the open folders: it starts no server and runs no checks.
 */
export class Enablement implements vscode.Disposable {
  private readonly changed = new vscode.EventEmitter<boolean>();
  readonly onDidChange = this.changed.event;
  constructor(private readonly state: vscode.Memento) {
    void this.publish();
  }
  get enabled(): boolean {
    return this.state.get<boolean>(KEY, false);
  }
  async set(enabled: boolean): Promise<void> {
    if (enabled === this.enabled) return;
    await this.state.update(KEY, enabled);
    await this.publish();
    this.changed.fire(enabled);
  }
  private publish(): Thenable<unknown> {
    return vscode.commands.executeCommand("setContext", ENABLED_CONTEXT, this.enabled);
  }
  dispose(): void {
    this.changed.dispose();
  }
}
