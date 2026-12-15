import * as os from "node:os";
import * as path from "node:path";
import * as vscode from "vscode";
import {
  Preferences,
  type PreferenceKey,
  type PreferenceScope,
  validatePreference,
} from "./preferences";
import { readOptional, ensureLocalIgnores } from "./settings/files";
import { parseSettings, updateSetting } from "./settings/model";

/** Reads legacy settings at each configuration scope. */
export interface LegacySettings {
  inspect(key: string): {
    globalValue?: unknown;
    workspaceValue?: unknown;
    folderValues: unknown[];
  };
}
/** Reads legacy values from VS Code configuration. */
export const legacySettings: LegacySettings = {
  inspect(key) {
    const entry = vscode.workspace.getConfiguration("wintestkit").inspect(key);
    return {
      globalValue: entry?.globalValue,
      workspaceValue: entry?.workspaceValue,
      folderValues: (vscode.workspace.workspaceFolders ?? []).map(
        (folder) =>
          vscode.workspace
            .getConfiguration("wintestkit", folder.uri)
            .inspect(key)?.workspaceFolderValue,
      ),
    };
  },
};
type Log = { info(message: string): unknown; error(message: string): unknown };
const personalMarker = "wintestkit.preferences.migrated.personal";
const workspaceMarker = "wintestkit.preferences.migrated.workspace";
const highlightMarker = "wintestkit.preferences.migrated.highlightActions";
/** Copy eligible legacy settings into the preference store. */
export async function migrateSettings(
  preferences: Preferences,
  legacy: LegacySettings,
  personal: vscode.Memento,
  workspace: vscode.Memento,
  log: Log,
): Promise<void> {
  const read = (key: string, scope: PreferenceScope): unknown => {
    const entry = legacy.inspect(key);
    if (scope === "personal") return entry.globalValue;
    if (entry.workspaceValue !== undefined) return entry.workspaceValue;
    const values = entry.folderValues.filter((value) => value !== undefined);
    if (
      values.length &&
      !values.every(
        (value) => JSON.stringify(value) === JSON.stringify(values[0]),
      )
    ) {
      log.info(`Skipped ${key}: folder settings disagree.`);
      return undefined;
    }
    return values[0];
  };
  const write = async (
    scope: PreferenceScope,
    key: PreferenceKey,
    value: unknown,
    legacyKey: string,
  ) => {
    if (value === undefined || preferences.has(key, scope)) return;
    const legacyArgs =
      key === "run.extraArgs" &&
      Array.isArray(value) &&
      value.every((item) => typeof item === "string");
    const error = validatePreference(key, value);
    if (error && !legacyArgs) {
      log.info(`Skipped ${legacyKey}: ${error}`);
      return;
    }
    if (legacyArgs && error)
      await (scope === "personal" ? personal : workspace).update(
        `wintestkit.preference.${key}`,
        value,
      );
    else await preferences.set(key, value as never, scope);
  };
  const mapping: [string, PreferenceKey][] = [
    ["spy.showTemplateParts", "spy.showTemplateParts"],
    ["spy.showRefreshCounts", "spy.showRefreshCounts"],
    ["spy.bringWindowToFront", "spy.bringWindowToFront"],
    ["spy.markDefinedObjects", "spy.markDefinedObjects"],
    ["keepRunReports", "reports.keep"],
    ["openReportOnFailure", "reports.openOnFailure"],
    ["highlight.durationMs", "highlight.durationMs"],
    ["run.extraArgs", "run.extraArgs"],
  ];
  for (const scope of ["personal", "workspace"] as const) {
    const state = scope === "personal" ? personal : workspace;
    const marker = scope === "personal" ? personalMarker : workspaceMarker;
    if (state.get(marker)) continue;
    const enabled = read("codeLens.enabled", scope),
      classes = read("codeLens.classOnly", scope);
    if (enabled !== undefined || classes !== undefined) {
      const lowerEnabled =
        scope === "workspace"
          ? read("codeLens.enabled", "personal")
          : undefined;
      const lowerClasses =
        scope === "workspace"
          ? read("codeLens.classOnly", "personal")
          : undefined;
      const e = enabled ?? lowerEnabled ?? true,
        c = classes ?? lowerClasses ?? false;
      if (typeof e === "boolean" && typeof c === "boolean")
        await write(
          scope,
          "codeLens.mode",
          e === false ? "off" : c ? "classes" : "all",
          "codeLens",
        );
      else log.info("Skipped codeLens: expected on or off.");
    }
    for (const [oldKey, key] of mapping)
      await write(scope, key, read(oldKey, scope), oldKey);
    const prompt = read("promptDisablePytestExplorer", scope);
    if (prompt === false)
      await write(
        scope,
        "pytestPrompt.dontAsk",
        true,
        "promptDisablePytestExplorer",
      );
    else if (prompt !== undefined && typeof prompt !== "boolean")
      log.info("Skipped promptDisablePytestExplorer: expected on or off.");
    if (scope === "personal") {
      await write(
        scope,
        "spy.basicProperties",
        read("spy.basicProperties", scope),
        "spy.basicProperties",
      );
      const getters = legacy.inspect("spy.suppressGetterWarning");
      if (
        getters.workspaceValue !== undefined ||
        getters.folderValues.some((v) => v !== undefined)
      )
        log.info("Ignored workspace getter consent.");
      if (getters.globalValue === true)
        await write(
          scope,
          "spy.readGettersWithoutAsking",
          true,
          "spy.suppressGetterWarning",
        );
      else if (
        getters.globalValue !== undefined &&
        typeof getters.globalValue !== "boolean"
      )
        log.info("Skipped spy.suppressGetterWarning: expected on or off.");
      const trace = read("spy.traceFile", scope);
      if (typeof trace === "string" && trace.length) {
        const home = os.homedir();
        const resolved =
          path.isAbsolute(trace) || path.win32.isAbsolute(trace)
            ? trace
            : home
              ? path.resolve(home, trace)
              : undefined;
        if (resolved) {
          await write(scope, "spy.traceFile", resolved, "spy.traceFile");
          await write(scope, "spy.lastTraceFile", resolved, "spy.traceFile");
        } else log.info("Skipped spy.traceFile: home folder is unavailable.");
      } else if (trace !== undefined && trace !== "")
        log.info("Skipped spy.traceFile: expected a path.");
    }
    await state.update(marker, true);
  }
}
/** Move legacy highlight actions into trusted local settings. */
export async function migrateHighlightActions(
  roots: vscode.Uri[],
  legacy: (root: vscode.Uri) => unknown,
  workspace: vscode.Memento,
  log: Log,
): Promise<void> {
  if (!vscode.workspace.isTrusted) return;
  const done = new Set(workspace.get<string[]>(highlightMarker) ?? []);
  for (const root of roots) {
    const id = root.toString();
    if (done.has(id)) continue;
    try {
      if (legacy(root) === true) {
        const uri = vscode.Uri.joinPath(root, "wintestkit.local.yaml");
        const source =
          (await readOptional(uri)) ??
          "# Local machine overrides. This file is ignored by Git.\n{}\n";
        const doc = parseSettings(source);
        if (!doc.has("highlight_actions")) {
          const updated = updateSetting(
            source,
            "local",
            "highlight_actions",
            true,
            false,
          );
          await vscode.workspace.fs.writeFile(
            uri,
            Buffer.from(updated, "utf8"),
          );
          await ensureLocalIgnores(root);
        }
      }
      done.add(id);
      await workspace.update(highlightMarker, [...done]);
    } catch (error) {
      log.error(
        `Could not migrate highlight actions for ${id}: ${String(error)}`,
      );
    }
  }
}
