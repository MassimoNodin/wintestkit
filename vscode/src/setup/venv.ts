import { execFile } from "node:child_process";
import { existsSync } from "node:fs";
import { writeFile } from "node:fs/promises";
import * as path from "node:path";
import { PythonExtension } from "@vscode/python-extension";
import * as vscode from "vscode";

/** The folder of the environment WinTestKit makes for a project, the name the docs use too. */
export const VENV_NAME = ".venv";

/**
 * Creates `.venv` in the project's folder with `python` and returns its interpreter. An environment
 * that is already there is used as it is.
 */
export async function createVenv(
  folder: string,
  python: string,
  run: (python: string, args: string[]) => Promise<void> = runPython,
): Promise<string> {
  const target = path.join(folder, VENV_NAME);
  const executable = path.join(target, "Scripts", "python.exe");
  if (existsSync(executable)) return executable;
  if (existsSync(target))
    throw new Error(`This folder already has a ${VENV_NAME} without a Python in it. Rename or delete it, then try again.`);
  await run(python, ["-m", "venv", target]);
  if (!existsSync(executable)) throw new Error(`Python finished without creating ${VENV_NAME}.`);
  // Python 3.13 and later write this file themselves; without it the environment shows up in Git.
  const ignore = path.join(target, ".gitignore");
  if (!existsSync(ignore)) await writeFile(ignore, "*\n");
  return executable;
}

function runPython(python: string, args: string[]): Promise<void> {
  return new Promise((resolve, reject) => {
    execFile(python, args, { timeout: 5 * 60 * 1000, windowsHide: true }, (error, stdout, stderr) => {
      if (!error) return resolve();
      const lines = `${stdout}\n${stderr}`.split(/\r?\n/).map((line) => line.trim()).filter(Boolean);
      reject(new Error(lines.at(-1) ?? error.message));
    });
  });
}

/** Makes `python` the interpreter WinTestKit uses for the folder, where the current one was chosen. */
export async function useInterpreter(folder: vscode.Uri, python: string): Promise<void> {
  const configuration = vscode.workspace.getConfiguration("wintestkit", folder);
  if (configuration.get<string>("pythonPath")?.trim()) {
    // The setting wins over VS Code's selection. A personal value for every project stays as it is.
    const found = configuration.inspect<string>("pythonPath");
    await configuration.update(
      "pythonPath",
      python,
      found?.workspaceFolderValue !== undefined
        ? vscode.ConfigurationTarget.WorkspaceFolder
        : vscode.ConfigurationTarget.Workspace,
    );
    return;
  }
  const api = await PythonExtension.api();
  await api.environments.updateActiveEnvironmentPath(python, folder);
}
