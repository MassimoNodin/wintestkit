import { randomBytes } from "node:crypto";
import * as vscode from "vscode";
import type { Candidate, CheckResult, ElementInfo } from "../protocol/generated";
import { MOVE_RELOCATION_COMMAND } from "./relocationActions";

interface ResultItem extends vscode.QuickPickItem { result?: CheckResult; action?: "compare" | "move" }
const nameOf = (name: string) => name.split(".").pop() ?? name;
const firstLine = (value: string | undefined) => (value ?? "").split(/Details:|\r?\n/)[0].trim();
function shorten(value: string, max = 90): string {
  if (value.length <= max) return value;
  const part = value.slice(0, max - 1);
  const space = part.lastIndexOf(" ");
  return (space > 0 ? part.slice(0, space) : part) + "\u2026";
}
export function resultItems(results: readonly CheckResult[]): ResultItem[] {
  const items: ResultItem[] = [];
  const groups = [["not_found", "Not found"], ["ambiguous", "Matches several"], ["not_responding", "Not responding"], ["error", "Couldn't be checked"]] as const;
  for (const [status, label] of groups) {
    const matching = results.filter((item) => item.status === status);
    if (!matching.length) continue;
    items.push({ label: `${label} \u00b7 ${matching.length}`, kind: vscode.QuickPickItemKind.Separator });
    for (const result of matching) {
      const relocation = result.diagnostic?.relocations?.[0];
      let description: string;
      let detail: string | undefined;
      let action: ResultItem["action"];
      let tooltip: string | undefined;
      if (status === "not_found" && relocation) {
        description = relocation.page ? `Found in ${relocation.page.name} instead` : "Found in another window";
        detail = relocation.page ? `Move it to ${relocation.page.name}.` : relocation.window;
        if (relocation.page && result.diagnostic?.move) { action = "move"; tooltip = `Move to ${relocation.page.name}`; }
      } else if (status === "not_found") {
        description = "Not found on the current screen";
        detail = shorten(firstLine(result.diagnostic?.message ?? result.message)) || undefined;
      } else if (status === "ambiguous") {
        description = `${result.matchCount ?? result.diagnostic?.matchCount ?? 0} matches`;
        detail = "Compare the matches to narrow the locator.";
        action = "compare"; tooltip = "Compare matches";
      } else if (status === "not_responding") description = "The app didn't respond";
      else { description = "Couldn't be checked"; detail = firstLine(result.message ?? result.diagnostic?.message) || undefined; }
      items.push({ label: nameOf(result.qualname), description, detail, result, action,
        buttons: action ? [{ iconPath: new vscode.ThemeIcon(action === "compare" ? "split-horizontal" : "move"), tooltip }] : undefined });
    }
  }
  const found = results.filter((item) => item.status === "found");
  if (found.length) items.push({ label: `Found \u00b7 ${found.length}`, description: found.map((item) => nameOf(item.qualname)).join(", ") });
  return items;
}

const fields: [string, (info: ElementInfo) => string][] = [
  ["Name", (i) => JSON.stringify(i.name)], ["AutomationId", (i) => JSON.stringify(i.automationId)],
  ["ControlType", (i) => JSON.stringify(i.controlType)], ["ClassName", (i) => JSON.stringify(i.className)],
  ["IsEnabled", (i) => String(i.isEnabled)], ["IsOffscreen", (i) => String(i.isOffscreen)],
  ["Rectangle", (i) => i.rect ? `${i.rect.left}, ${i.rect.top}, ${i.rect.width} \u00d7 ${i.rect.height}` : ""],
];
const escape = (value: string) => value.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;").replace(/'/g, "&#39;");
/** What a match sits in: its path without its own name, the two nearest levels. */
function parentOf(path: string | undefined): string {
  return (path ?? "").split(" \u203a ").slice(0, -1).slice(-2).join(" \u203a ");
}
/** How many matches one comparison can list; the server takes no higher number. */
export const MOST_MATCHES = 100;
/** `more`: what the button for the matches left out does; without it they are only counted. */
export function compareHtml(attribute: string, candidates: readonly Candidate[], count: number, nonce: string, more?: "ready" | "loading" | "failed"): string {
  const differing = fields.filter(([, value]) => new Set(candidates.map((candidate) => value(candidate.info))).size > 1);
  const heading = differing.length === 1 ? `Only the ${differing[0][0]} differs.`
    : differing.length ? "These values differ."
      : candidates.length > 1 ? "These controls have the same values. Use a parent or an index to tell them apart." : "";
  const left = count > candidates.length;
  const showAll = !left || !more || candidates.length >= MOST_MATCHES ? ""
    : ` <button id="all"${more === "loading" ? " disabled" : ""}>${more === "loading" ? "Loading\u2026" : count > MOST_MATCHES ? `Show the first ${MOST_MATCHES}` : "Show all"}</button>`;
  const shown = left ? `<p>Showing the first ${candidates.length} of ${count}.${showAll}${more === "failed" ? ' <span role="alert">The other matches couldn\u2019t be read. Check the element again.</span>' : ""}</p>` : "";
  const advice = differing.length ? "<p>Add a Name or index= to pick one. Values shown as WinTestKit formats them.</p>" : "";
  const headers = differing.map(([label]) => `<th>${escape(label)}</th>`).join("");
  const rows = candidates.map((candidate, index) => {
    const cells = differing.map(([, value]) => `<td>${escape(value(candidate.info))}</td>`).join("");
    const path = typeof candidate.path === "string" ? candidate.path : "";
    return `<tr><td>${index + 1}</td>${cells}<td>${escape(parentOf(path))}</td><td>${path ? `<button data-index="${index}">Show in Spy</button>` : ""}</td></tr>`;
  }).join("");
  // Paths are sent from an in-memory array, never interpolated into script or attributes.
  return `<!DOCTYPE html><html><head><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'nonce-${nonce}'; script-src 'nonce-${nonce}'"><style nonce="${nonce}">body{color:var(--vscode-foreground);font-family:var(--vscode-font-family);padding:16px}table{border-collapse:collapse;width:100%}td,th{padding:8px;text-align:left;border-bottom:1px solid var(--vscode-panel-border)}button{color:var(--vscode-button-foreground);background:var(--vscode-button-background);border:0;padding:5px 10px;cursor:pointer}button:disabled{opacity:.6;cursor:default}</style></head><body><h1>${escape(attribute)} matches ${count} elements</h1>${shown}${heading ? `<p>${escape(heading)}</p>` : ""}<table><thead><tr><th>#</th>${headers}<th>Parent</th><th></th></tr></thead><tbody>${rows}</tbody></table>${advice}<script nonce="${nonce}">const vscode = acquireVsCodeApi(); document.addEventListener('click', e => { if (e.target.closest('#all')) vscode.postMessage({ type: 'showAll' }); const button = e.target.closest('button[data-index]'); if (button) vscode.postMessage({ type: 'showInSpy', index: Number(button.dataset.index) }); });</script></body></html>`;
}
/** Checks the element once more, listing up to `MOST_MATCHES` of its matches. */
export type CheckAgain = (result: CheckResult) => Promise<Pick<CheckResult, "status" | "matchCount" | "diagnostic">>;
export function showComparison(result: CheckResult, checkAgain?: CheckAgain): void {
  let candidates: readonly Candidate[] = result.diagnostic?.candidates ?? [];
  let count = result.matchCount ?? result.diagnostic?.matchCount ?? candidates.length;
  const attribute = nameOf(result.qualname);
  const panel = vscode.window.createWebviewPanel("wintestkit.compareMatches", `${attribute} matches ${count} elements`, vscode.ViewColumn.Active, { enableScripts: true });
  let closed = false;
  panel.onDidDispose(() => { closed = true; });
  const draw = (more?: "ready" | "loading" | "failed") => {
    if (!closed) panel.webview.html = compareHtml(attribute, candidates, count, randomBytes(16).toString("hex"), checkAgain && more);
  };
  draw("ready");
  const showAll = async (again: CheckAgain): Promise<void> => {
    draw("loading");
    const checked = await again(result).catch(() => undefined);
    // Another outcome means the app has changed since the check; what is shown stays.
    if (checked?.status !== "ambiguous" || !checked.diagnostic) return draw("failed");
    candidates = checked.diagnostic.candidates;
    count = checked.matchCount ?? checked.diagnostic.matchCount;
    if (!closed) panel.title = `${attribute} matches ${count} elements`;
    draw();
  };
  panel.webview.onDidReceiveMessage((message: unknown) => {
    const msg = message as { type?: unknown; index?: unknown } | null;
    if (msg?.type === "showAll" && checkAgain) return void showAll(checkAgain);
    if (msg?.type !== "showInSpy" || typeof msg.index !== "number" || !Number.isInteger(msg.index)) return;
    const path = candidates[msg.index]?.path;
    if (path) void vscode.commands.executeCommand("wintestkit.spy.revealRelocation", path);
  });
}
export function showCheckResults(results: readonly CheckResult[], page: string, openDefinition: (result: CheckResult) => void | Promise<void>, checkAgain?: CheckAgain): void {
  const picker = vscode.window.createQuickPick<ResultItem>();
  picker.title = `Check results \u00b7 ${nameOf(page)}`;
  picker.placeholder = "Select an element to open its definition";
  picker.items = resultItems(results);
  picker.onDidAccept(() => { const result = picker.selectedItems[0]?.result; picker.hide(); if (result) void openDefinition(result); });
  picker.onDidTriggerItemButton(({ item }) => {
    const result = item.result;
    if (!result) return;
    if (item.action === "compare") { picker.hide(); showComparison(result, checkAgain); }
    if (item.action === "move") {
      const page = result.diagnostic?.relocations?.[0]?.page;
      const move = result.diagnostic?.move;
      if (page && move) { picker.hide(); void vscode.commands.executeCommand(MOVE_RELOCATION_COMMAND, { move, page }); }
    }
  });
  picker.onDidHide(() => picker.dispose());
  picker.show();
}
