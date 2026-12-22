import * as vscode from "vscode";
import { parse as parseToml } from "smol-toml";
import { parseDocument } from "yaml";
import {
  flattenSettings,
  parseSettings,
  SettingValidationError,
  settingFields,
  updateSetting,
  validateSettings,
} from "./model";

export const configurationNames = [
  "pyproject.toml",
  "wintestkit.yaml",
  "wintestkit.local.toml",
  "wintestkit.local.yaml",
];
export const localIgnorePatterns = [
  "wintestkit.local.toml",
  "wintestkit.local.yaml",
  ".venv/",
  "__pycache__/",
  ".pytest_cache/",
  ".ruff_cache/",
  "wtk-report/",
  "wtk-results/",
];

export async function readOptional(
  uri: vscode.Uri,
): Promise<string | undefined> {
  try {
    return Buffer.from(await vscode.workspace.fs.readFile(uri)).toString(
      "utf8",
    );
  } catch (error) {
    if (
      error instanceof vscode.FileSystemError &&
      error.code === "FileNotFound"
    )
      return undefined;
    throw error;
  }
}

export async function ensureLocalIgnores(root: vscode.Uri): Promise<void> {
  const uri = vscode.Uri.joinPath(root, ".gitignore");
  const original = (await readOptional(uri)) ?? "";
  const existing = new Set(original.split(/\r?\n/));
  const missing = localIgnorePatterns.filter(
    (pattern) => !existing.has(pattern),
  );
  if (!missing.length) return;
  let document: vscode.TextDocument;
  try {
    document = await vscode.workspace.openTextDocument(uri);
  } catch (error) {
    if ((await readOptional(uri)) !== undefined) throw error;
    await vscode.workspace.fs.writeFile(uri, Buffer.from(""));
    document = await vscode.workspace.openTextDocument(uri);
  }
  if (document.isDirty)
    throw new Error("Save .gitignore before creating local configuration.");
  const edit = new vscode.WorkspaceEdit();
  edit.insert(
    uri,
    document.positionAt(document.getText().length),
    (original && !original.endsWith("\n") ? "\n" : "") +
      missing.join("\n") +
      "\n",
  );
  if (!(await vscode.workspace.applyEdit(edit)) || !(await document.save()))
    throw new Error("Cannot update .gitignore.");
}

export async function readConfiguration(
  root: vscode.Uri,
  overrides: Record<string, string> = {},
  includeDefaults = true,
): Promise<Record<string, unknown>> {
  const merged: Record<string, unknown> = includeDefaults
    ? Object.fromEntries(
        settingFields
          .filter((field) => field.default !== undefined)
          .map((field) => [field.key, field.default]),
      )
    : {};
  for (const name of configurationNames) {
    const source =
      overrides[name] ?? (await readOptional(vscode.Uri.joinPath(root, name)));
    if (source === undefined) continue;
    Object.assign(merged, fileSettings(name, source));
  }
  return merged;
}

/** The settings one configuration file sets, flattened to dotted keys. */
function fileSettings(name: string, source: string): Record<string, unknown> {
  if (name.endsWith(".yaml"))
    return flattenSettings(parseSettings(source).toJS({ maxAliasCount: 50 }) ?? {});
  const parsed = parseToml(source) as { tool?: { wintestkit?: Record<string, unknown> } };
  return flattenSettings(parsed.tool?.wintestkit ?? {});
}

/**
 * The settings each configuration file sets, by file name, without defaults. A file that is missing,
 * unreadable or invalid sets nothing here: its problem is reported by readConfigurationState.
 */
export async function configurationLayers(
  root: vscode.Uri,
  overrides: Record<string, string> = {},
): Promise<Record<string, Record<string, unknown>>> {
  const layers: Record<string, Record<string, unknown>> = {};
  for (const name of configurationNames) {
    let settings: Record<string, unknown> = {};
    try {
      const source = overrides[name] ?? (await readOptional(vscode.Uri.joinPath(root, name)));
      if (source !== undefined) {
        settings = name.endsWith(".yaml")
          ? flattenSettings(parseSettings(source, false).toJS({ maxAliasCount: 50 }) ?? {})
          : flattenSettings((parseToml(source) as { tool?: { wintestkit?: Record<string, unknown> } }).tool?.wintestkit ?? {});
      }
    } catch {
      settings = {};
    }
    layers[name] = settings;
  }
  return layers;
}

/** The configuration file that sets `key`, if any does. A later file overrides an earlier one. */
export async function settingFile(root: vscode.Uri, key: string): Promise<string | undefined> {
  let found: string | undefined;
  for (const name of configurationNames) {
    const source = await readOptional(vscode.Uri.joinPath(root, name));
    if (source !== undefined && fileSettings(name, source)[key] != null) found = name;
  }
  return found;
}

/**
 * Writes settings to the project's local, Git-ignored configuration (`wintestkit.local.yaml`),
 * creating it when needed. A value of `undefined` removes the setting.
 */
export async function writeLocalSettings(
  root: vscode.Uri,
  changes: Record<string, unknown>,
): Promise<void> {
  await ensureLocalIgnores(root);
  const uri = vscode.Uri.joinPath(root, "wintestkit.local.yaml");
  let source =
    (await readOptional(uri)) ??
    "# Local machine overrides. This file is ignored by Git.\n{}\n";
  for (const [key, value] of Object.entries(changes))
    source = updateSetting(source, "local", key, value, value === undefined);
  await vscode.workspace.fs.writeFile(uri, Buffer.from(source, "utf8"));
}

export interface ConfigurationProblem {
  key: string;
  label: string;
  file: string;
  kind: "notANumber" | "outOfRange" | "notAllowed" | "wrongType" | "parseError";
  rule?: { minimum?: number; maximum?: number; default?: unknown; choices?: string[] };
  line?: number;
  column?: number;
  detail: string;
}

export type ConfigurationRead =
  | { state: "valid"; config: Record<string, unknown> }
  | { state: "missing" }
  | { state: "invalid"; problem: ConfigurationProblem };

/** Uses the same parser and validation as the settings editor, retaining the source file. */
export async function readConfigurationState(root: vscode.Uri, overrides: Record<string, string> = {}): Promise<ConfigurationRead> {
  const sources: Record<string, string> = {};
  let found = false;
  for (const file of configurationNames) {
    const source = overrides[file] ?? await readOptional(vscode.Uri.joinPath(root, file));
    if (source === undefined) continue;
    found = true;
    sources[file] = source;
    try {
      if (file.endsWith(".yaml")) parseSettings(source);
      else {
        const parsed = parseToml(source) as { tool?: { wintestkit?: Record<string, unknown> } };
        // Reuse the editor's validator for TOML settings as well.
        validateSettings(parsed.tool?.wintestkit ?? {});
      }
    } catch (error) {
      const detail = error instanceof Error ? error.message : String(error);
      const yaml = file.endsWith(".yaml") ? parseDocument(source, { version: "1.1", uniqueKeys: true }) : undefined;
      if (yaml?.errors.length) {
        const offset = yaml.errors[0].pos[0];
        const before = source.slice(0, offset).split(/\r?\n/);
        return { state: "invalid", problem: { key: "", label: "Settings", file, kind: "parseError", line: before.length, column: before[before.length - 1].length + 1, detail } };
      }
      const key = error instanceof SettingValidationError ? error.key : "";
      const field = settingFields.find((candidate) => candidate.key === key);
      let value: unknown;
      try {
        const data = yaml ? yaml.toJS({ maxAliasCount: 50 }) : (parseToml(source) as { tool?: { wintestkit?: Record<string, unknown> } }).tool?.wintestkit;
        value = data && typeof data === "object" ? flattenSettings(data as Record<string, unknown>)[key] : undefined;
      } catch { /* The validation message remains available in the log. */ }
      const kind = field?.kind === "number" ? (typeof value !== "number" || !Number.isFinite(value) ? "notANumber" : "outOfRange") : field?.kind === "select" && typeof value === "string" ? "notAllowed" : "wrongType";
      return { state: "invalid", problem: { key, label: field?.name ?? field?.label.replace(/\s*\([^)]*\)\s*$/, "") ?? (key || "Settings"), file, kind, rule: field && { minimum: field.minimum, maximum: field.maximum, default: field.default, choices: field.choices }, detail } };
    }
  }
  if (!found) return { state: "missing" };
  return { state: "valid", config: await readConfiguration(root, sources) };
}

export { configurationProblemMessage } from "../setup/problem";

export async function openConfigurationProblem(root: vscode.Uri, problem: ConfigurationProblem): Promise<void> {
  const uri = vscode.Uri.joinPath(root, problem.file);
  if (problem.kind === "parseError") {
    const document = await vscode.workspace.openTextDocument(uri);
    const position = new vscode.Position((problem.line ?? 1) - 1, (problem.column ?? 1) - 1);
    await vscode.window.showTextDocument(document, { selection: new vscode.Range(position, position) });
  } else {
    // The editor command accepts the field key so the page can focus it.
    await vscode.commands.executeCommand("wintestkit.openSettings", root, problem.file === "wintestkit.local.yaml", problem.key);
  }
}
