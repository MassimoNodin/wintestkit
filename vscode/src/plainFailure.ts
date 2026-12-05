import * as vscode from "vscode";
import { managedFailure } from "./spy/managedSession";
import { showFailure } from "./errorActions";

let defaultOutput: Pick<vscode.LogOutputChannel, "error" | "appendLine" | "show"> | undefined;
export function setFailureOutput(output: Pick<vscode.LogOutputChannel, "error" | "appendLine" | "show">): void { defaultOutput = output; }

/** Show a short explanation and keep the original failure in the output. */
export async function plainFailure(message: string, error: unknown, output?: Pick<vscode.LogOutputChannel, "error" | "appendLine" | "show">): Promise<void> {
  output ??= defaultOutput;
  output?.error(String(error));
  const data = (error as { data?: { title?: unknown; nextStep?: unknown; actions?: unknown } })?.data;
  if (output && typeof data?.title === "string" && typeof data.nextStep === "string" && Array.isArray(data.actions)) {
    const failure = managedFailure(error);
    await showFailure(failure, { failure, appUnderTest: false, output });
    return;
  }
  const choice = await vscode.window.showErrorMessage(message, "Details", "Save diagnostics");
  if (choice === "Details") {
    if (output) output.show();
    else await vscode.commands.executeCommand("wintestkit.showOutput");
  }
  if (choice === "Save diagnostics") await vscode.commands.executeCommand("wintestkit.saveDiagnostics");
}
