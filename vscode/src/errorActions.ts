import * as vscode from "vscode";
import type { inspectorHelper } from "./setup/install";
import type { ManagedFailure } from "./spy/managedSession";

import { ACTIONS, type ErrorAction } from "./errorActionIds";
export { ACTIONS, type ErrorAction } from "./errorActionIds";
export interface ActionContext {
  failure: ManagedFailure;
  appUnderTest: boolean;
  python?: string;
  output: Pick<vscode.LogOutputChannel, "appendLine">;
  local?: (action: ErrorAction) => void | Promise<void>;
  isAppRunning?: () => Promise<boolean>;
  helper?: typeof inspectorHelper;
}
export function labelFor(action: ErrorAction, app?: string): string {
  const name = app || "the app";
  const labels: Record<ErrorAction, string> = { retry: "Try again", closeApp: `Close ${name}`, restartApp: `Restart ${name}`, startApp: `Start ${name}`, refresh: "Refresh", pickAgain: "Pick again", readAgain: "Read again", installInspector: "Install inspector", reinstallInspector: "Reinstall inspector", chooseInterpreter: "Choose Python interpreter", checkSetup: "Check setup", openSettings: "Open settings", saveDiagnostics: "Save diagnostics", details: "Details", loadMore: "Load more", attach: "Attach" };
  return labels[action];
}
export function availableActions(failure: ManagedFailure, context: Pick<ActionContext, "appUnderTest">): ErrorAction[] {
  return [...new Set(failure.actions)].filter((action): action is ErrorAction => ACTIONS.includes(action as ErrorAction) && !(action === "startApp" && !context.appUnderTest) && !(action === "closeApp" && (!failure.pid || (!context.appUnderTest && !failure.creationTimeUtc))) && !(action === "restartApp" && !context.appUnderTest && (!failure.pid || !failure.creationTimeUtc)));
}
export function isoToFiletime(iso: string): string {
  const match = /^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.(\d{1,7}))?(Z|[+-]\d\d:\d\d)$/.exec(iso);
  if (!match) throw new Error("Invalid process creation time");
  const fraction = (match[2] || "").padEnd(7, "0");
  const ms = Date.parse(`${match[1]}.${fraction.slice(0, 3)}${match[3]}`);
  if (!Number.isFinite(ms)) throw new Error("Invalid process creation time");
  return (BigInt(ms) * 10000n + 116444736000000000n + BigInt(fraction.slice(3))).toString();
}
async function closeOther(context: ActionContext): Promise<boolean> {
  const { failure } = context;
  if (!failure.pid || !failure.creationTimeUtc || !context.python) return false;
  const app = failure.app || "the app";
  const helper = context.helper || (await import("./setup/install")).inspectorHelper;
  const remaining = await helper(context.python, "close", [{ pid: failure.pid, name: app, started: isoToFiletime(failure.creationTimeUtc) }]);
  if (!remaining.length) return true;
  const answer = await vscode.window.showWarningMessage(`${app} didn't close. Force close it? Unsaved work in ${app} will be lost.`, { modal: true }, "Force close", "Cancel");
  if (answer !== "Force close") return false;
  return !(await helper(context.python, "force", remaining)).length;
}
export async function runAction(action: ErrorAction, context: ActionContext): Promise<void> {
  if (!availableActions(context.failure, context).includes(action)) return;
  const app = context.failure.app || "the app";
  if (action === "closeApp" || action === "restartApp") {
    if (context.appUnderTest) {
      await vscode.commands.executeCommand(action === "restartApp" ? "wintestkit.restartApp" : "wintestkit.closeApp");
      if (action === "closeApp" && context.isAppRunning && !await context.isAppRunning() && await vscode.window.showInformationMessage(`${app} is closed.`, `Start ${app}`) === `Start ${app}`) await vscode.commands.executeCommand("wintestkit.launchApp");
    } else if (await closeOther(context) && action === "restartApp") await vscode.window.showInformationMessage(`${app} is closed. Start it again to continue.`);
    return;
  }
  if (action === "details") {
    const f = context.failure;
    context.output.appendLine(`Code: ${f.code}\nMessage: ${f.message}\nTechnical text: ${f.details?.technical ?? f.message}\nPID: ${f.pid ?? "unknown"}\nApp: ${f.app ?? "unknown"}\nDetails: ${JSON.stringify(f.details ?? null, null, 2)}`);
    await vscode.commands.executeCommand("wintestkit.showOutput"); return;
  }
  const commands: Partial<Record<ErrorAction, string>> = { startApp: "wintestkit.launchApp", installInspector: "wintestkit.installCompatiblePackage", reinstallInspector: "wintestkit.installCompatiblePackage", chooseInterpreter: "wintestkit.selectInterpreter", checkSetup: "wintestkit.runDoctor", openSettings: "wintestkit.openSettings", saveDiagnostics: "wintestkit.saveDiagnostics" };
  if (commands[action]) await vscode.commands.executeCommand(commands[action]!);
  else await context.local?.(action);
}
export async function showFailure(failure: ManagedFailure, context: ActionContext): Promise<void> {
  const withDetails = { ...failure, actions: [...failure.actions, "details"] };
  const available = availableActions(withDetails, context);
  const actions: ErrorAction[] = available.filter(action => action !== "details").slice(0, 3);
  if (available.includes("details")) actions.push("details");
  const selected = await vscode.window.showErrorMessage(`${failure.title} ${failure.nextStep}`.trim(), ...actions.map(action => labelFor(action, failure.app)));
  const action = actions.find(item => labelFor(item, failure.app) === selected);
  if (action) await runAction(action, { ...context, failure: withDetails });
}
