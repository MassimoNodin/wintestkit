import * as vscode from "vscode";
import type { Move, PageLocation } from "../protocol/generated";
import type { CheckResultsStore } from "./decorations";
import { normalizedPath } from "../projects";

export const MOVE_RELOCATION_COMMAND = "wintestkit.moveRelocation";

type MoveRequest = { move: Move; page: PageLocation };


type ImportedName = { module?: string; item: string; binding: string };

function imports(document: vscode.TextDocument): ImportedName[] {
  const result: ImportedName[] = [];
  for (let i = 0; i < document.lineCount; i++) {
    let line = document.lineAt(i).text;
    if (/^from\s+[.\w]+\s+import\s*\(/.test(line)) {
      while (!line.includes(")") && i + 1 < document.lineCount) {
        line += " " + document.lineAt(++i).text.replace(/#.*$/, "");
      }
      line = line.replace("(", "").replace(")", "");
    }
    const from = /^from\s+([.\w]+)\s+import\s+([^#(]+?)(?:\s*#.*)?$/.exec(line);
    const plain = /^import\s+([^#(]+?)(?:\s*#.*)?$/.exec(line);
    if (!from && !plain) continue;
    for (const raw of (from ? from[2] : plain![1]).split(",")) {
      const item = raw.trim();
      const match = /^(\w+(?:\.\w+)*)(?:\s+as\s+(\w+))?$/.exec(item);
      if (match) result.push({ module: from?.[1], item, binding: match[2] ?? (from ? match[1] : match[1].split(".")[0]) });
    }
  }
  return result;
}

function addImports(edit: vscode.WorkspaceEdit, source: vscode.TextDocument, destination: vscode.TextDocument, movedText: string, metadata: { label: string; needsConfirmation: boolean }, eol: string): void {
  if (normalizedPath(source.uri.fsPath) === normalizedPath(destination.uri.fsPath)) return;
  const identifiers = new Set(movedText.match(/[A-Za-z_]\w*/g) ?? []);
  const existing = imports(destination);
  const defined = new Set(existing.map((item) => item.binding));
  for (let i = 0; i < destination.lineCount; i++) {
    const line = destination.lineAt(i).text;
    const definition = /^(?:(?:async\s+)?def|class)\s+(\w+)|^(\w+)\s*(?::[^=]+)?=/.exec(line);
    if (definition) defined.add(definition[1] ?? definition[2]);
  }
  const needed = imports(source).filter((item) => identifiers.has(item.binding) && !defined.has(item.binding));
  const additions = new Map<string, string[]>();
  const newLines: string[] = [];
  for (const item of needed) {
    if (defined.has(item.binding)) continue;
    defined.add(item.binding);
    let mergeLine = -1;
    if (item.module) {
      for (let i = 0; i < destination.lineCount; i++) {
        const line = destination.lineAt(i).text;
        const match = /^from\s+([.\w]+)\s+import\s+([^#()]+?)(?:\s*#.*)?$/.exec(line);
        if (match?.[1] === item.module && !line.trimEnd().endsWith("\\")) { mergeLine = i; break; }
      }
    }
    if (mergeLine >= 0) {
      const key = String(mergeLine);
      additions.set(key, [...(additions.get(key) ?? []), item.item]);
    } else {
      newLines.push(item.module ? `from ${item.module} import ${item.item}` : `import ${item.item}`);
    }
  }
  for (const [key, items] of additions) {
    const line = Number(key);
    const text = destination.lineAt(line).text;
    const comment = text.indexOf("#");
    const column = (comment < 0 ? text : text.slice(0, comment)).trimEnd().length;
    edit.insert(destination.uri, new vscode.Position(line, column), `, ${items.join(", ")}`, metadata);
  }
  if (!newLines.length) return;
  let after = 0;
  for (let i = 0; i < destination.lineCount; i++) {
    const line = destination.lineAt(i).text;
    if (/^(?:from\s+[.\w]+\s+import\b|import\s+)/.test(line)) {
      if (line.includes("(") && !line.includes(")")) {
        while (i + 1 < destination.lineCount && !destination.lineAt(i).text.includes(")")) i++;
      }
      after = i + 1;
    }
  }
  if (!after) {
    let i = 0;
    while (i < destination.lineCount && (!destination.lineAt(i).text.trim() || /^\s*#/.test(destination.lineAt(i).text))) i++;
    const opening = /^(?:[rRuUbBfF]{0,2})("""|''')/.exec(i < destination.lineCount ? destination.lineAt(i).text : "");
    if (opening) {
      const quote = opening[1];
      const first = destination.lineAt(i).text;
      if (first.indexOf(quote, opening[0].length) < 0) {
        i++;
        while (i < destination.lineCount && !destination.lineAt(i).text.includes(quote)) i++;
      }
      after = Math.min(i + 1, destination.lineCount);
    }
  }
  const position = after < destination.lineCount ? new vscode.Position(after, 0) : destination.lineAt(destination.lineCount - 1).range.end;
  edit.insert(destination.uri, position, (after === destination.lineCount ? eol : "") + newLines.join(eol) + eol, metadata);
}

async function prepareMove({ move, page }: MoveRequest): Promise<{ edit: vscode.WorkspaceEdit; source: vscode.TextDocument } | undefined> {
  let source: vscode.TextDocument;
  let destination: vscode.TextDocument;
  try {
    source = await vscode.workspace.openTextDocument(vscode.Uri.file(move.file));
    destination = await vscode.workspace.openTextDocument(vscode.Uri.file(page.file));
  } catch { return; }
  const classLine = page.line - 1;
  const start = move.line - 1;
  const end = move.endLine - 1;
  if (classLine < 0 || classLine >= destination.lineCount || start < 0 || end >= source.lineCount || end < start) return;
  const header = destination.lineAt(classLine).text;
  const match = /^(\s*)class\s+([A-Za-z_]\w*)\b.*:\s*(?:#.*)?$/.exec(header);
  if (!match || match[2] !== page.name || !new RegExp(`^\\s*${move.attribute}\\s*(?::[^=]+)?=`).test(source.lineAt(start).text)) return;
  const classIndent = match[1].length;
  let insert = classLine + 1;
  let bodyIndent: string | undefined;
  let lastBodyLine = classLine;
  for (; insert < destination.lineCount; insert++) {
    const text = destination.lineAt(insert).text;
    if (!text.trim() || text.trimStart().startsWith("#")) continue;
    const indent = /^\s*/.exec(text)![0];
    if (indent.length <= classIndent) break;
    bodyIndent ??= indent;
    lastBodyLine = insert;
  }
  if (!bodyIndent) return;
  insert = lastBodyLine + 1;
  const originalIndent = /^\s*/.exec(source.lineAt(start).text)![0];
  const lines = Array.from({ length: end - start + 1 }, (_, i) => source.lineAt(start + i).text);
  const text = lines.map((line) => line.trim() ? bodyIndent + (line.startsWith(originalIndent) ? line.slice(originalIndent.length) : line.trimStart()) : "").join(destination.eol === vscode.EndOfLine.CRLF ? "\r\n" : "\n");
  const eol = destination.eol === vscode.EndOfLine.CRLF ? "\r\n" : "\n";
  const edit = new vscode.WorkspaceEdit();
  const metadata = { label: `Move ${move.attribute} to ${page.name}`, needsConfirmation: true };
  const deleteEnd = end + 1 < source.lineCount ? new vscode.Position(end + 1, 0) : source.lineAt(end).range.end;
  edit.delete(source.uri, new vscode.Range(new vscode.Position(start, 0), deleteEnd), metadata);
  const position = insert < destination.lineCount ? new vscode.Position(insert, 0) : destination.lineAt(destination.lineCount - 1).range.end;
  const prefix = insert === destination.lineCount ? eol : "";
  edit.insert(destination.uri, position, prefix + text + eol, metadata);
  addImports(edit, source, destination, lines.join("\n"), metadata, eol);
  return { edit, source };
}

export class RelocationActions implements vscode.Disposable {
  private readonly registration: vscode.Disposable;
  private readonly command: vscode.Disposable;
  constructor(private readonly checks: CheckResultsStore) {
    this.registration = vscode.languages.registerCodeActionsProvider({ language: "python", scheme: "file" }, this, { providedCodeActionKinds: [vscode.CodeActionKind.QuickFix] });
    this.command = vscode.commands.registerCommand(MOVE_RELOCATION_COMMAND, (request: MoveRequest) => this.move(request));
  }
  async move(request: MoveRequest): Promise<void> {
    const prepared = await prepareMove(request);
    if (!prepared) return;
    const { move, page } = request;
    const originalPosition = new vscode.Position(move.line - 1, prepared.source.lineAt(move.line - 1).text.indexOf(move.attribute));
    if (!await vscode.workspace.applyEdit(prepared.edit)) return;
    const references = await vscode.commands.executeCommand<vscode.Location[]>("vscode.executeReferenceProvider", prepared.source.uri, originalPosition) ?? [];
    const remaining = references.filter((location) => ![move.file, page.file].some((file) => normalizedPath(file) === normalizedPath(location.uri.fsPath)));
    if (!remaining.length) return;
    const choice = await vscode.window.showInformationMessage(`${remaining.length} ${remaining.length === 1 ? "place still uses" : "places still use"} ${move.owner}.${move.attribute}.`, "Show uses");
    if (choice === "Show uses") {
      const selected = await vscode.window.showQuickPick(remaining.map((location) => ({ label: vscode.workspace.asRelativePath(location.uri), description: `Line ${location.range.start.line + 1}`, location })));
      if (selected) { const editor = await vscode.window.showTextDocument(selected.location.uri); editor.selection = new vscode.Selection(selected.location.range.start, selected.location.range.end); editor.revealRange(selected.location.range); }
    }
  }
  async provideCodeActions(document: vscode.TextDocument, range: vscode.Range): Promise<vscode.CodeAction[]> {
    const moves: vscode.CodeAction[] = [];
    const spies: vscode.CodeAction[] = [];
    const checks: vscode.CodeAction[] = [];
    const seenMoves = new Set<string>();
    const seenPaths = new Set<string>();
    const seenChecks = new Set<string>();
    const entries = [...this.checks.entries.values()].map((entry) => ({ entry, scoped: false }));
    entries.push(...[...(this.checks.scopedEntries?.values() ?? [])].map((entry) => ({ entry, scoped: true })));
    for (const { entry, scoped } of entries) {
      const diagnostic = entry.result.diagnostic;
      const move = diagnostic?.move;
      const elementRange = new vscode.Range(entry.element.range.start.line, entry.element.range.start.character, entry.element.range.end.line, entry.element.range.end.character);
      const onElement = !scoped && normalizedPath(entry.page.file) === normalizedPath(document.uri.fsPath) && !!elementRange.intersection(range);
      const onMount = move?.kind === "mount" && normalizedPath(move.file) === normalizedPath(document.uri.fsPath) && !!new vscode.Range(move.line - 1, 0, move.endLine - 1, Number.MAX_SAFE_INTEGER).intersection(range);
      if (!onElement && !onMount) continue;
      for (const relocation of diagnostic?.relocations ?? []) {
        if (!relocation.sameWindow && relocation.page && move) {
          const key = `${normalizedPath(relocation.page.file)}:${relocation.page.line}:${relocation.page.name}`;
          if (!seenMoves.has(key)) {
            seenMoves.add(key);
            const request = { move, page: relocation.page };
            if (await prepareMove(request)) {
              const action = new vscode.CodeAction(`Move ${move.attribute} to ${relocation.page.name} (${vscode.workspace.asRelativePath(relocation.page.file)})`, vscode.CodeActionKind.QuickFix);
              action.command = { command: MOVE_RELOCATION_COMMAND, title: action.title, arguments: [request] };
              moves.push(action);
            }
          }
        }
        if (!seenPaths.has(relocation.path)) {
          seenPaths.add(relocation.path);
          const action = new vscode.CodeAction("Show where it was found in the Spy", vscode.CodeActionKind.QuickFix);
          action.command = { command: "wintestkit.spy.revealRelocation", title: action.title, arguments: [relocation.path] };
          spies.push(action);
        }
        const key = `${normalizedPath(entry.page.file)}:${entry.element.qualname}`;
        if (!seenChecks.has(key)) {
          seenChecks.add(key);
          const check = new vscode.CodeAction(`Check ${entry.element.name} again`, vscode.CodeActionKind.QuickFix);
          check.command = { command: "wintestkit.checkElement", title: check.title, arguments: [{ file: entry.page.file, qualname: entry.element.qualname }] };
          checks.push(check);
        }
      }
    }
    return [...moves, ...spies, ...checks];
  }
  dispose(): void { this.registration.dispose(); this.command.dispose(); }
}
