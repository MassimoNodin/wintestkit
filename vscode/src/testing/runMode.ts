import type * as vscode from "vscode";

export type RunMode = "attach" | "per-test";
const listeners = new Set<(root: vscode.Uri) => unknown>();
export const onDidChangeRunMode: vscode.Event<vscode.Uri> = (listener, thisArgs, disposables) => {
  const callback = (root: vscode.Uri) => listener.call(thisArgs, root);
  listeners.add(callback);
  const disposable = { dispose: () => { listeners.delete(callback); } };
  disposables?.push(disposable);
  return disposable;
};
let state: vscode.Memento | undefined;
export function initializeRunMode(storage: vscode.Memento): void { state = storage; }
const key = (root: vscode.Uri) => `wintestkit.testing.launch:${root.toString()}`;
export function pickedRunMode(root: vscode.Uri): RunMode | undefined {
  const value = state?.get<string>(key(root));
  return value === "attach" || value === "per-test" ? value : undefined;
}
export function effectiveRunMode(root: vscode.Uri, configured: unknown): RunMode {
  return pickedRunMode(root) ?? (configured === "attach" ? "attach" : "per-test");
}
export async function setRunMode(root: vscode.Uri, mode: RunMode): Promise<void> {
  if (!state) throw new Error("Testing run mode is not initialized.");
  await state.update(key(root), mode);
  listeners.forEach((listener) => listener(root));
}
export function launchArguments(mode: RunMode | undefined, extraArgs: readonly string[]): string[] {
  return mode && !extraArgs.some((arg) => /^--(wtk-)?launch(=|$)/.test(arg)) ? ["--launch", mode] : [];
}
