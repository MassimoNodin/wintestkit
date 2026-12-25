import { existsSync, rmSync } from "node:fs";
import { readdir, readFile, rm, stat, writeFile } from "node:fs/promises";
import * as os from "node:os";
import * as path from "node:path";
import * as vscode from "vscode";
import { zip } from "./zip";

/** What the name of a folder with collected files starts with, in the user's temporary folder. */
export const FOLDER_PREFIX = "wintestkit-diagnostics-";
/** Shown on the review page while its folder is one of these (package.json, editor/title). */
const CONTEXT = "wintestkit.diagnosticsFolders";
const SAVE = "Save zip…", OPEN = "Open folder", DISCARD = "Discard";

async function diskFiles(dir: string, prefix = ""): Promise<{ name: string; data: Buffer }[]> {
  const result: { name: string; data: Buffer }[] = [];
  for (const entry of await readdir(path.join(dir, prefix), { withFileTypes: true })) {
    const name = path.posix.join(prefix, entry.name);
    if (entry.isDirectory()) result.push(...await diskFiles(dir, name));
    else if (entry.isFile()) result.push({ name, data: await readFile(path.join(dir, name)) });
  }
  return result;
}

const inside = (folder: string, uri: vscode.Uri): boolean =>
  uri.scheme === "file" && uri.fsPath.toLowerCase().startsWith(folder.toLowerCase() + path.sep);

/** The open editors of a folder's files. */
function editorsOf(folder: string): vscode.Tab[] {
  return vscode.window.tabGroups.all
    .flatMap((group) => group.tabs)
    .filter((tab) => tab.input instanceof vscode.TabInputText && inside(folder, tab.input.uri));
}

/**
 * The collected files that wait for their review. They are kept until they are saved as a zip or
 * discarded, and otherwise until the window closes; a page that is still open then comes back
 * with the window, so its files stay too.
 */
export class DiagnosticsReviews implements vscode.Disposable {
  private readonly folders = new Set<string>();

  constructor() {
    for (const tab of vscode.window.tabGroups.all.flatMap((group) => group.tabs)) {
      if (!(tab.input instanceof vscode.TabInputText)) continue;
      const file = tab.input.uri.fsPath;
      const folder = path.dirname(file);
      const collected = path.basename(folder).startsWith(FOLDER_PREFIX)
        && path.dirname(folder).toLowerCase() === path.resolve(os.tmpdir()).toLowerCase();
      if (collected && existsSync(file)) this.folders.add(folder);
    }
    if (this.folders.size) this.changed();
  }

  dispose(): void {
    for (const folder of this.folders)
      if (!editorsOf(folder).length) rmSync(folder, { recursive: true, force: true });
  }

  /** Opens the folder's README and offers to save, look at or discard the files. */
  async open(created: string): Promise<void> {
    const readme = vscode.Uri.file(path.join(created, "README.md"));
    const folder = path.dirname(readme.fsPath);
    this.folders.add(folder);
    this.changed();
    await vscode.window.showTextDocument(await vscode.workspace.openTextDocument(readme), { preview: false });
    for (;;) {
      const action = await vscode.window.showInformationMessage(
        "Review the diagnostics, then save them as a zip. If you close this message, Save Zip… is still at the top right of README.md.",
        SAVE, OPEN, DISCARD,
      );
      if (!action) return;
      if (!this.folders.has(folder)) {
        void vscode.window.showInformationMessage("These diagnostics were already saved or discarded.");
        return;
      }
      if (action === OPEN) await vscode.commands.executeCommand("revealFileInOS", vscode.Uri.file(folder));
      else if (action === DISCARD) return this.discard(folder);
      else if (await this.save(readme)) return;
    }
  }

  /** Saves the folder of a review page as a zip. False when the user chose no file for it. */
  async save(readme = vscode.window.activeTextEditor?.document.uri): Promise<boolean> {
    const folder = readme && path.dirname(readme.fsPath);
    if (!folder || !this.folders.has(folder)) return false;
    const now = new Date(), two = (value: number) => String(value).padStart(2, "0");
    const stamp = `${now.getFullYear()}${two(now.getMonth() + 1)}${two(now.getDate())}-${two(now.getHours())}${two(now.getMinutes())}${two(now.getSeconds())}`;
    const downloads = path.join(os.homedir(), "Downloads");
    const base = await stat(downloads).then((found) => found.isDirectory() ? downloads : os.homedir(), () => os.homedir());
    const destination = await vscode.window.showSaveDialog({
      defaultUri: vscode.Uri.file(path.join(base, `${FOLDER_PREFIX}${stamp}.zip`)),
      filters: { Zip: ["zip"] },
    });
    if (!destination) return false;
    await this.saveEdits(folder);
    await writeFile(destination.fsPath, zip(await diskFiles(folder)));
    await this.discard(folder);
    void this.saved(destination);
    return true;
  }

  private async saved(destination: vscode.Uri): Promise<void> {
    const next = await vscode.window.showInformationMessage("Diagnostics zip saved.", "Reveal in Explorer", "Copy path");
    if (next === "Reveal in Explorer") await vscode.commands.executeCommand("revealFileInOS", destination);
    if (next === "Copy path") await vscode.env.clipboard.writeText(destination.fsPath);
  }

  /** Closes the folder's pages and deletes it. */
  private async discard(folder: string): Promise<void> {
    // An unsaved page would ask whether to save it.
    await this.saveEdits(folder);
    const editors = editorsOf(folder);
    if (editors.length) await vscode.window.tabGroups.close(editors);
    await rm(folder, { recursive: true, force: true });
    this.folders.delete(folder);
    this.changed();
  }

  private async saveEdits(folder: string): Promise<void> {
    for (const document of vscode.workspace.textDocuments)
      if (document.isDirty && inside(folder, document.uri)) await document.save();
  }

  private changed(): void {
    void vscode.commands.executeCommand("setContext", CONTEXT, [...this.folders]);
  }
}
