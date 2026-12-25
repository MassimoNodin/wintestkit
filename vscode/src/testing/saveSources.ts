import * as path from "node:path";
import * as vscode from "vscode";
import type { Projects } from "../projects";
import type { Project } from "../server/serverManager";

/** Asks to save what a run would otherwise read from disk without the user's changes; false when nothing should run. */
export async function saveExecutionSources(
  projects: Projects,
  project: Project,
): Promise<boolean> {
  const dirtySources = () => vscode.workspace.textDocuments.filter((document) =>
    document.isDirty &&
    document.languageId === "python" &&
    document.uri.scheme === "file" &&
    projects.projectFor(document.uri)?.root.toString() === project.root.toString(),
  );
  const documents = dirtySources();
  if (!documents.length) return true;
  const choice = await vscode.window.showWarningMessage(
    documents.length === 1
      ? "1 Python file has unsaved changes. Save it and run?"
      : `${documents.length} Python files have unsaved changes. Save them and run?`,
    { modal: true },
    "Save and Run",
  );
  if (choice !== "Save and Run") return false;
  for (const document of documents) {
    if (await Promise.resolve(document.save()).catch(() => false)) continue;
    notSaved(document);
    return false;
  }
  const [left] = dirtySources();
  if (left) notSaved(left);
  return !left;
}

function notSaved(document: vscode.TextDocument): void {
  void vscode.window.showErrorMessage(`Nothing was run: ${path.basename(document.uri.fsPath)} couldn't be saved. Save it yourself, then run again.`);
}
