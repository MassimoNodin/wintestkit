import * as vscode from "vscode";
import { plainFailure } from "../plainFailure";
import * as path from "node:path";
import { normalizedPath, type Projects } from "../projects";
import type { DiscoveryStore } from "../discovery/store";
import type { PageEntry, Suggestion } from "../protocol/generated";
import type { Project } from "../server/serverManager";
import { computeInsertion, validIdentifier } from "./insertionModel";

interface PageChoice extends vscode.QuickPickItem {
  project?: Project;
  page?: PageEntry;
}

/** The pages to add to, most likely first: those of the control's window, those in the open file, then the others. */
export function pageChoices(
  pages: readonly { project: Project; page: PageEntry }[],
  windowPages: ReadonlySet<string>,
  openFile?: string,
): PageChoice[] {
  const groups: [string, (page: PageEntry) => boolean][] = [
    ["Pages for this window", (page) => windowPages.has(page.id)],
    ["Open in the editor", (page) => openFile !== undefined && normalizedPath(page.file) === normalizedPath(openFile)],
    ["Other pages", () => true],
  ];
  const listed = groups.map(([label]) => ({ label, choices: [] as PageChoice[] }));
  for (const { project, page } of pages)
    listed[groups.findIndex(([, belongs]) => belongs(page))].choices.push({
      label: page.name,
      description: path.relative(project.root.fsPath, page.file),
      detail: project.name,
      project,
      page,
    });
  const shown = listed.filter(({ choices }) => choices.length);
  // One group alone needs no heading, unless it says something about the pages.
  const headed = shown.length > 1 || (shown.length === 1 && shown[0] !== listed[2]);
  return [
    ...shown.flatMap(({ label, choices }) => [
      ...(headed ? [{ label, kind: vscode.QuickPickItemKind.Separator }] : []),
      ...choices,
    ]),
    ...(headed ? [{ label: "", kind: vscode.QuickPickItemKind.Separator }] : []),
    { label: "$(add) New page…" },
  ];
}

export function registerInsertElement(
  projects: Projects,
  discovery: DiscoveryStore,
  log: vscode.LogOutputChannel,
): vscode.Disposable {
  return vscode.commands.registerCommand(
    "wintestkit.spy.addToPage",
    async (suggestion: Suggestion, windowPages?: Promise<ReadonlySet<string>>) => {
      let elementName = "the element";
      try {
        if (!vscode.workspace.isTrusted)
          throw new Error("Trust the workspace before adding page elements.");
        if (!suggestion || typeof suggestion.code !== "string") return;
        const openFile = vscode.window.activeTextEditor?.document.uri.fsPath;
        const pages = projects.all.flatMap((project) =>
          (discovery.get(project)?.pages ?? []).map((page) => ({ project, page })),
        );
        // The list opens at once and shows that it is loading until the pages of the window are known.
        const choices = Promise.resolve(windowPages).then((known) => pageChoices(pages, known ?? new Set(), openFile));
        const choice = await vscode.window.showQuickPick(choices, {
          placeHolder: "Add the picked element to a page",
        });
        if (!choice) return;
        let project = choice.project;
        let uri: vscode.Uri;
        let newPage: { className: string; window?: string } | undefined;
        if (choice.page) uri = vscode.Uri.file(choice.page.file);
        else {
          project =
            projects.all.length === 1
              ? projects.all[0]
              : (
                  await vscode.window.showQuickPick(
                    projects.all.map((candidate) => ({
                      label: candidate.name,
                      description: candidate.root.fsPath,
                      project: candidate,
                    })),
                    { placeHolder: "Choose a project" },
                  )
                )?.project;
          if (!project) return;
          const className = await vscode.window.showInputBox({
            prompt: "Page class name",
            value: "MainPage",
            validateInput: (value) =>
              /^[A-Z][A-Za-z0-9]*$/.test(value)
                ? undefined
                : "Use a PascalCase class name.",
          });
          if (!className) return;
          const files = await vscode.workspace.findFiles(
            new vscode.RelativePattern(project.root, "pages/*.py"),
          );
          const file = await vscode.window.showQuickPick(
            [
              ...files.map((uri) => ({
                label: path.basename(uri.fsPath),
                uri,
              })),
              { label: "$(add) New file…", uri: undefined },
            ],
            { placeHolder: "Choose a page file" },
          );
          if (!file) return;
          if (file.uri) uri = file.uri;
          else {
            const filename = await vscode.window.showInputBox({
              prompt: "New page filename",
              value: "main.py",
              validateInput: (value) =>
                /^[A-Za-z_][A-Za-z0-9_]*\.py$/.test(value)
                  ? undefined
                  : "Use a Python filename such as main.py.",
            });
            if (!filename) return;
            uri = vscode.Uri.joinPath(project.root, "pages", filename);
          }
          if (
            (discovery.get(project)?.pages ?? []).some(
              (page) =>
                page.file.replaceAll("\\", "/").toLowerCase() ===
                  uri.fsPath.replaceAll("\\", "/").toLowerCase() &&
                page.name === className,
            )
          )
            throw new Error("That page class already exists in this file.");
          newPage = { className, window: suggestion.window?.code };
        }
        const attributeName = await vscode.window.showInputBox({
          prompt: "Element attribute name",
          value: suggestion.attributeName,
          validateInput: (value) =>
            !validIdentifier(value)
              ? "Use a Python identifier that is not a keyword."
              : choice.page?.elements.some((element) => element.name === value)
                ? "That attribute is already defined."
                : undefined,
        });
        if (!attributeName || !project) return;
        elementName = `${choice.page?.name ?? newPage!.className}.${attributeName}`;
        const exists = await vscode.workspace.fs.stat(uri).then(
          () => true,
          () => false,
        );
        const document = exists
          ? await vscode.workspace.openTextDocument(uri)
          : undefined;
        const source = document?.getText() ?? "";
        const page = choice.page
          ? (discovery.pageById(choice.page.id, project) ?? choice.page)
          : null;
        const insertion = computeInsertion(
          source,
          page,
          newPage,
          suggestion,
          attributeName,
        );
        const edit = new vscode.WorkspaceEdit();
        if (!document) {
          await vscode.workspace.fs.createDirectory(
            vscode.Uri.joinPath(project.root, "pages"),
          );
          edit.createFile(uri, { overwrite: false });
        }
        for (const change of insertion.edits)
          edit.replace(
            uri,
            new vscode.Range(
              change.range.start.line,
              change.range.start.character,
              change.range.end.line,
              change.range.end.character,
            ),
            change.text,
          );
        if (!(await vscode.workspace.applyEdit(edit)))
          throw new Error("Could not insert the element.");
        const updated = await vscode.workspace.openTextDocument(uri);
        const lines = updated.getText().split(/\r?\n/);
        const classLine = lines.findIndex((text) =>
          new RegExp(
            "^\\s*class\\s+" + (page?.name ?? newPage!.className) + "\\b",
          ).test(text),
        );
        const relativeLine = lines
          .slice(classLine + 1)
          .findIndex((text) =>
            new RegExp("^\\s*" + attributeName + "\\s*=").test(text),
          );
        const line = classLine + 1 + relativeLine;
        const editor = await vscode.window.showTextDocument(updated, {
          selection: new vscode.Range(
            Math.max(0, line),
            0,
            Math.max(0, line),
            0,
          ),
        });
        editor.revealRange(
          editor.selection,
          vscode.TextEditorRevealType.InCenterIfOutsideViewport,
        );
        discovery.refresh(project);
      } catch (error) {
        await plainFailure(`Couldn't add ${elementName} to the file. Try again.`, error, log);
      }
    },
  );
}
