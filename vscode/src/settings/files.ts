import * as vscode from "vscode";
import { parse as parseToml } from "smol-toml";
import { isMap, isScalar, LineCounter, parseDocument } from "yaml";
import {
  flattenSettings,
  parseSettings,
  settingFields,
  settingProblems,
  updateSetting,
} from "./model";
import { configurationProblemMessage, correctedInFile } from "../setup/problem";
import { positionAt, tomlLine, unreadableToml, unreadableYaml } from "./unreadable";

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

/** The settings in use, or an error that says what is wrong in the files. */
export async function readConfiguration(
  root: vscode.Uri,
  overrides: Record<string, string> = {},
  includeDefaults = true,
): Promise<Record<string, unknown>> {
  const { config, problem } = readFiles(await configurationSources(root, overrides));
  if (problem) throw new Error(configurationProblemMessage(problem));
  return includeDefaults ? { ...settingDefaults(), ...config } : config;
}

/** The settings that can be used: what is wrong in the files is left out, and its default applies. */
export async function usableConfiguration(root: vscode.Uri, overrides: Record<string, string> = {}): Promise<Record<string, unknown>> {
  const { config, problem } = readFiles(await configurationSources(root, overrides));
  for (const { key } of problem ? [problem, ...(problem.more ?? [])] : []) delete config[key];
  return { ...settingDefaults(), ...config };
}

const settingDefaults = (): Record<string, unknown> =>
  Object.fromEntries(settingFields.filter((field) => field.default !== undefined).map((field) => [field.key, field.default]));

/** The text of every configuration file there is, in the order they apply. */
async function configurationSources(root: vscode.Uri, overrides: Record<string, string>): Promise<Record<string, string>> {
  const sources: Record<string, string> = {};
  for (const name of configurationNames) {
    const source = overrides[name] ?? (await readOptional(vscode.Uri.joinPath(root, name)));
    if (source !== undefined) sources[name] = source;
  }
  return sources;
}

/** The settings one configuration file sets, flattened to dotted keys. */
function fileSettings(name: string, source: string): Record<string, unknown> {
  return flattenSettings(fileTable(name, source));
}

function fileTable(name: string, source: string): Record<string, unknown> {
  if (name.endsWith(".yaml")) return parseSettings(source, false).toJS({ maxAliasCount: 50 }) ?? {};
  return (parseToml(source) as { tool?: { wintestkit?: Record<string, unknown> } }).tool?.wintestkit ?? {};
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
      if (source !== undefined) settings = fileSettings(name, source);
    } catch {
      settings = {};
    }
    layers[name] = settings;
  }
  return layers;
}

/** The line (from 1) on which a configuration file sets `key`, a dotted key; undefined when it cannot be told. */
export function settingLine(name: string, source: string, key: string): number | undefined {
  const parts = key.split(".");
  if (!name.endsWith(".yaml")) {
    const index = source.split(/\r?\n/).findIndex((line) => new RegExp("^\\s*(?:app\\.)?" + parts.at(-1) + "\\s*=").test(line));
    return index < 0 ? undefined : index + 1;
  }
  const lines = new LineCounter();
  let node: unknown = parseDocument(source, { version: "1.1", lineCounter: lines }).contents;
  let line: number | undefined;
  for (const part of parts) {
    const pair = isMap(node) ? node.items.find((item) => isScalar(item.key) && item.key.value === part) : undefined;
    if (!pair || !isScalar(pair.key) || !pair.key.range) return undefined;
    line = lines.linePos(pair.key.range[0]).line;
    node = pair.value;
  }
  return line;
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
  /** What the settings page calls the setting; empty when it has no control there. */
  label: string;
  file: string;
  kind: "notANumber" | "outOfRange" | "notAllowed" | "wrongType" | "unknown" | "parseError";
  rule?: { minimum?: number; maximum?: number; default?: unknown; choices?: string[] };
  line?: number;
  column?: number;
  /** What is wrong and what to write instead, in the words the Python loader uses. */
  detail: string;
  /** Everything else that is wrong in the project's settings. */
  more?: ConfigurationProblem[];
}

export type ConfigurationRead =
  | { state: "valid"; config: Record<string, unknown> }
  | { state: "missing" }
  | { state: "invalid"; problem: ConfigurationProblem };

/** Settings that add up over the files instead of replacing each other. */
const mergedSettings = ["property_aliases", "inspector.redact_names"];

/** Reads the configuration files as the Python loader does: the settings in use and what is wrong in them. */
function readFiles(sources: Record<string, string>): { config: Record<string, unknown>; problem?: ConfigurationProblem } {
  const config: Record<string, unknown> = {};
  const origin: Record<string, string> = {};
  const found: ConfigurationProblem[] = [];
  for (const file of configurationNames) {
    const source = sources[file];
    if (source === undefined) continue;
    const unreadable = parseProblem(file, source);
    if (unreadable) {
      found.push(unreadable);
      continue;
    }
    const table = fileTable(file, source);
    const settings = flattenSettings(table);
    Object.assign(config, settings);
    for (const key of Object.keys(settings)) origin[key] = file;
    for (const { key, message, unknown } of settingProblems(table)) {
      const field = settingFields.find((candidate) => candidate.key === key && !candidate.preference);
      const value = settings[key];
      const kind = unknown ? "unknown" : field?.kind === "number" ? (typeof value !== "number" || !Number.isFinite(value) ? "notANumber" : "outOfRange") : field?.kind === "select" && typeof value === "string" ? "notAllowed" : "wrongType";
      found.push({
        key, label: field?.label ?? "", file, kind,
        rule: field && { minimum: field.minimum, maximum: field.maximum, default: field.default, choices: field.choices },
        ...settingPlace(file, source, key), detail: message,
      });
    }
  }
  // A wrong value that a later file replaces is never used.
  const problems = found.filter(({ key, kind, file }) => kind === "parseError" || kind === "unknown" || mergedSettings.includes(key) || origin[key] === file);
  const [first, ...more] = problems;
  return { config, problem: first && (more.length ? { ...first, more } : first) };
}

function parseProblem(file: string, source: string): ConfigurationProblem | undefined {
  const problem = ({ line, column, reason }: { line: number; column: number; reason: string }): ConfigurationProblem =>
    ({ key: "", label: "Settings", file, kind: "parseError", line, column, detail: reason });
  if (!file.endsWith(".yaml")) {
    try {
      parseToml(source);
      return undefined;
    } catch (error) {
      return problem(unreadableToml(source, error));
    }
  }
  const [error] = parseDocument(source, { version: "1.1", uniqueKeys: true }).errors;
  if (error) return problem(unreadableYaml(source, error));
  try {
    parseSettings(source, false);
    return undefined;
  } catch (failure) {
    return problem({ line: 1, column: 1, reason: failure instanceof Error ? failure.message : String(failure) });
  }
}

/** Where `file` gives `key`, or the closest group around it. */
function settingPlace(file: string, source: string, key: string): { line?: number; column?: number } {
  if (!file.endsWith(".yaml")) {
    const line = tomlLine(source, `tool.wintestkit.${key}`);
    return line ? { line, column: 1 } : {};
  }
  let node: unknown = parseDocument(source, { version: "1.1", uniqueKeys: true }).contents;
  let place = {};
  for (const part of key.split(".")) {
    const pair = isMap(node) ? node.items.find((item) => isScalar(item.key) && item.key.value === part) : undefined;
    if (!pair || !isScalar(pair.key) || !pair.key.range) break;
    place = positionAt(source, pair.key.range[0]);
    node = pair.value;
  }
  return place;
}

/** Uses the same parser and checks as the settings page, and says which file each problem is in. */
export async function readConfigurationState(root: vscode.Uri, overrides: Record<string, string> = {}): Promise<ConfigurationRead> {
  const sources = await configurationSources(root, overrides);
  if (!Object.keys(sources).length) return { state: "missing" };
  const { config, problem } = readFiles(sources);
  return problem ? { state: "invalid", problem } : { state: "valid", config: { ...settingDefaults(), ...config } };
}

export { configurationProblemMessage };

/** Goes to what has to be changed: the control on the settings page, or the line in the file when there is none. */
export async function openConfigurationProblem(root: vscode.Uri, problem: ConfigurationProblem): Promise<void> {
  const uri = vscode.Uri.joinPath(root, problem.file);
  if (correctedInFile(problem)) {
    const document = await vscode.workspace.openTextDocument(uri);
    const position = new vscode.Position((problem.line ?? 1) - 1, (problem.column ?? 1) - 1);
    await vscode.window.showTextDocument(document, { selection: new vscode.Range(position, position) });
  } else {
    // The editor command accepts the field key so the page can focus it.
    await vscode.commands.executeCommand("wintestkit.openSettings", root, problem.file === "wintestkit.local.yaml", problem.key);
  }
}
