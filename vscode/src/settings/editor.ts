import * as path from "node:path";
import { randomBytes } from "node:crypto";
import * as vscode from "vscode";
import { PREFERENCE_DEFAULTS, validatePreference, type PreferenceKey, type Preferences, type PreferenceValues } from "../preferences";
import type { RestartStep } from "../server/serverManager";
import type { Projects } from "../projects";
import { companionList, userCompanionsSetting } from "./companions";
import {
  configurationLayers,
  configurationProblemMessage,
  ensureLocalIgnores,
  openConfigurationProblem,
  readConfigurationState,
  readOptional,
  usableConfiguration,
} from "./files";
import { configurationSetupProblem, correctedInFile } from "../setup/problem";
import {
  parseSettings,
  repositoryPath,
  SettingValidationError,
  settingFields,
  settingSections,
  updateSetting,
} from "./model";

export const settingsEditorId = "wintestkit.configuration";

/** The file Git tracks for everyone, and the one ignored by Git that holds your own values. */
const SHARED_FILE = "wintestkit.yaml";
const LOCAL_FILE = "wintestkit.local.yaml";
/** Where a value is kept: in Git for everyone, or for you on this machine. */
type Side = "git" | "user";
const fileOf = (side: Side) => (side === "git" ? SHARED_FILE : LOCAL_FILE);
const newFileText: Record<string, string> = {
  [SHARED_FILE]: "# Shared project configuration. Put machine paths in wintestkit.local.yaml.\n{}\n",
  [LOCAL_FILE]: "# Local machine overrides. This file is ignored by Git.\n{}\n",
};
/** A file was edited somewhere else since the page showed it, so the page's change isn't made. */
class ChangedElsewhere extends Error {}
/** What went wrong, for the user: a setting by its name on the page, not by its key in the file. */
function reason(error: unknown): string {
  if (!(error instanceof Error)) return String(error);
  const field = error instanceof SettingValidationError ? settingFields.find((item) => item.key === error.key) : undefined;
  return field ? error.message.replace(field.key, field.name ?? field.label.replace(/\s*\([^)]*\)\s*$/, "")) : error.message;
}
/** workspaceState key of your values set aside while a setting follows Git or the default. */
const PARKED_KEY = "wintestkit.settings.parked";

/**
 * Runs the page's save, then restarts the project's server when its settings changed. `progress`
 * hears each half of the restart; the result says whether there was one.
 */
export type SaveSettings = (
  root: vscode.Uri,
  save: () => Promise<void>,
  progress: (step: RestartStep) => void,
) => Promise<boolean>;

/**
 * The Project Settings page: one page per project for both files. Each setting shows a Git slot
 * (wintestkit.yaml, or pyproject.toml below it) and a person slot (wintestkit.local.yaml, or a VS
 * Code preference). The page edits whichever file the setting uses. Changes wait in the files
 * (and, for preferences, on the page) until Save, which also restarts the server to use them.
 */
export class ConfigurationEditor implements vscode.CustomTextEditorProvider {
  // The page open for each project folder. Either file opens the same page, so only one is kept.
  private readonly pages = new Set<{ folder: string; panel: vscode.WebviewPanel }>();
  // Your set-aside values when no workspaceState is available.
  private readonly parkedFallback = new Map<string, Record<string, unknown>>();

  constructor(
    private readonly projects: Projects,
    private readonly extensionUri: vscode.Uri,
    /** Lists the running programs to tick the companions of the app `config` describes. */
    private readonly chooseCompanions: ((
      root: vscode.Uri,
      config: Record<string, unknown>,
    ) => Promise<string[] | undefined>) | undefined,
    private readonly preferences: Preferences,
    /** Keeps your values while a setting follows Git, so they come back when you use yours again. */
    private readonly memento?: vscode.Memento,
    /** Saves and restarts the server; without it a save only writes. */
    private readonly saveSettings?: SaveSettings,
  ) {}

  // A setting to scroll to when the page for this folder appears.
  private pendingFocus?: { folder: string; key: string };

  private parkedFor(folder: string): Record<string, unknown> {
    const all = this.memento?.get<Record<string, Record<string, unknown>>>(PARKED_KEY);
    return { ...(this.memento ? all?.[folder] : this.parkedFallback.get(folder)) };
  }

  private async setParked(folder: string, key: string, value: unknown): Promise<void> {
    const mine = this.parkedFor(folder);
    if (value === undefined) delete mine[key];
    else mine[key] = value;
    await this.replaceParked(folder, mine);
  }

  private async replaceParked(folder: string, mine: Record<string, unknown>): Promise<void> {
    if (!this.memento) {
      this.parkedFallback.set(folder, mine);
      return;
    }
    const all = { ...this.memento.get<Record<string, Record<string, unknown>>>(PARKED_KEY) };
    if (Object.keys(mine).length) all[folder] = mine;
    else delete all[folder];
    await this.memento.update(PARKED_KEY, all);
  }

  async open(root?: vscode.Uri, local = true, focus?: string): Promise<void> {
    if (!vscode.workspace.isTrusted)
      throw new Error(
        "Trust the workspace before editing WinTestKit configuration.",
      );
    if (
      root &&
      /wintestkit(?:\.local)?\.yaml$/.test(path.basename(root.fsPath))
    )
      root = vscode.Uri.file(path.dirname(root.fsPath));
    if (!root) {
      const active = vscode.window.activeTextEditor?.document.uri;
      const project = this.projects.pinned ?? (active ? this.projects.projectFor(active) : undefined);
      const choices = this.projects.all;
      root = project?.root;
      if (!root && choices.length === 1) root = choices[0].root;
      if (!root && choices.length > 1)
        root = (
          await vscode.window.showQuickPick(
            choices.map((project) => ({
              label: project.name,
              description: project.root.fsPath,
              root: project.root,
            })),
            { placeHolder: "Choose a WinTestKit project" },
          )
        )?.root;
    }
    if (!root) return;
    const folder = root.fsPath.toLowerCase();
    const wanted = focus && settingFields.some((field) => field.key === focus) ? focus : undefined;
    // Both files show the same page: an open one is brought forward.
    const existing = [...this.pages].find((page) => page.folder === folder);
    if (existing) {
      this.pendingFocus = undefined;
      existing.panel.reveal();
      if (wanted) await existing.panel.webview.postMessage({ type: "focus", key: wanted });
      return;
    }
    this.pendingFocus = wanted ? { folder, key: wanted } : undefined;
    await ensureLocalIgnores(root);
    const name = local ? LOCAL_FILE : SHARED_FILE;
    const uri = vscode.Uri.joinPath(root, name);
    if ((await readOptional(uri)) === undefined)
      await vscode.workspace.fs.writeFile(uri, Buffer.from(newFileText[name]));
    await vscode.commands.executeCommand(
      "vscode.openWith",
      uri,
      settingsEditorId,
    );
  }

  async resolveCustomTextEditor(
    document: vscode.TextDocument,
    panel: vscode.WebviewPanel,
  ): Promise<void> {
    const root = vscode.Uri.file(path.dirname(document.uri.fsPath));
    const bound = path.basename(document.uri.fsPath);
    const page = { folder: root.fsPath.toLowerCase(), panel };
    let focus =
      this.pendingFocus?.folder === page.folder ? this.pendingFocus.key : undefined;
    if (focus) this.pendingFocus = undefined;
    for (const other of [...this.pages])
      if (other.folder === page.folder && other.panel !== panel) other.panel.dispose();
    this.pages.add(page);
    panel.onDidDispose(() => this.pages.delete(page));
    const nonce = randomBytes(16).toString("hex");
    // The page shows both files, so its tab isn't named after the one it was opened from.
    panel.title = "Project settings";
    panel.webview.options = {
      enableScripts: true,
      localResourceRoots: [
        vscode.Uri.joinPath(this.extensionUri, "media", "settings"),
      ],
    };
    const script = panel.webview.asWebviewUri(
      vscode.Uri.joinPath(this.extensionUri, "media", "settings", "editor.js"),
    );
    const style = panel.webview.asWebviewUri(
      vscode.Uri.joinPath(this.extensionUri, "media", "settings", "editor.css"),
    );
    panel.webview.html =
      '<!DOCTYPE html><html lang="en"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1"><meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src ' +
      panel.webview.cspSource +
      "; script-src 'nonce-" +
      nonce +
      '\';"><link rel="stylesheet" href="' +
      style +
      '"></head><body><header><p class="eyebrow">WINTESTKIT</p><h1>Project settings</h1><p id="project"><strong id="project-name"></strong><span class="files"> · Git: <button class="link" id="source-shared">wintestkit.yaml</button> · You: <button class="link" id="source-local">wintestkit.local.yaml</button> and VS Code</span></p></header><div class="search"><svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" aria-hidden="true"><path d="M17 10.5a6.5 6.5 0 1 1-13 0 6.5 6.5 0 1 1 13 0M20 20l-4.9-4.9"/></svg><input id="search" type="search" placeholder="Search settings" aria-label="Search settings" autocomplete="off" spellcheck="false"></div><div class="scope-row"><p id="legend" class="legend"></p></div><p id="status" role="status" aria-live="polite"></p><main id="fields"></main><dialog id="confirm" aria-labelledby="confirm-title" aria-describedby="confirm-text"><h2 id="confirm-title">Remove from Git?</h2><p id="confirm-text"></p><div class="dialog-actions"><button id="confirm-cancel">Cancel</button><button id="confirm-remove" class="danger">Remove</button></div></dialog><div id="unsaved" role="region" aria-label="Unsaved changes" hidden><span id="unsaved-count"></span><span id="unsaved-where"></span><span class="unsaved-actions"><button id="unsaved-discard">Discard</button><button id="unsaved-save">Save <kbd>Ctrl+S</kbd></button></span></div><div id="restart" role="alertdialog" aria-modal="true" aria-labelledby="restart-title" aria-describedby="restart-text" hidden><div class="restart-card"><div class="restart-bar"></div><h2><span class="restart-spinner" aria-hidden="true"></span><span id="restart-title">Restarting WinTestKit</span></h2><p id="restart-text"></p><ol><li id="restart-saved"><span class="step" aria-hidden="true"></span>Saved your settings</li><li id="restart-stopping"><span class="step" aria-hidden="true"></span>Stopping the server</li><li id="restart-starting"><span class="step" aria-hidden="true"></span>Starting the server with the new settings</li></ol><p id="restart-slow" hidden>Taking longer than usual…</p><div class="restart-actions" hidden><button id="restart-log">Show log</button><button id="restart-close">Close</button></div></div></div><script nonce="' +
      nonce +
      '" src="' +
      script +
      '"></script></body></html>';
    let disposed = false;
    let sequence = 0;
    let queue = Promise.resolve();
    // While Save or Discard writes the files, their save events are its own.
    let saving = false;
    let discarding = false;
    const post = (message: Record<string, unknown>) => {
      if (!disposed) void panel.webview.postMessage(message);
    };
    // Your VS Code preferences changed on the page wait here until Save, like the files' changes.
    const pendingPreferences = new Map<PreferenceKey, { value?: unknown; remove: boolean }>();
    const preferences = {
      get: (key: PreferenceKey): unknown => {
        const pending = pendingPreferences.get(key);
        if (!pending) return this.preferences.get(key);
        return pending.remove ? PREFERENCE_DEFAULTS[key] : pending.value;
      },
      scopeOf: (key: PreferenceKey) => {
        const pending = pendingPreferences.get(key);
        if (!pending) return this.preferences.scopeOf(key);
        return pending.remove ? undefined : (this.preferences.scopeOf(key) ?? "personal");
      },
      set: (key: PreferenceKey, value: unknown) => {
        if (this.preferences.scopeOf(key) && JSON.stringify(this.preferences.get(key)) === JSON.stringify(value))
          pendingPreferences.delete(key);
        else pendingPreferences.set(key, { value, remove: false });
      },
      reset: (key: PreferenceKey) => {
        if (this.preferences.scopeOf(key)) pendingPreferences.set(key, { remove: true });
        else pendingPreferences.delete(key);
      },
    };
    // Your set-aside values as they were at the last save, which Discard puts back.
    let parkedBefore: Record<string, unknown> | undefined;
    const sameFile = (uri: vscode.Uri, name: string) =>
      path.normalize(uri.fsPath).toLowerCase() === path.normalize(path.join(root.fsPath, name)).toLowerCase();
    // A settings file open in VS Code, whose buffer is newer than the disk.
    const openDocument = (name: string): vscode.TextDocument | undefined =>
      name === bound
        ? document
        : (vscode.workspace.textDocuments ?? []).find((item) => sameFile(item.uri, name));
    const textOf = async (name: string) =>
      openDocument(name)?.getText() ?? (await readOptional(vscode.Uri.joinPath(root, name)));
    const unsaved = () =>
      !!openDocument(SHARED_FILE)?.isDirty || !!openDocument(LOCAL_FILE)?.isDirty || pendingPreferences.size > 0;
    // How many settings `name` changes in `layers` against the file on disk.
    const differences = (
      disk: Record<string, Record<string, unknown>>,
      layers: Record<string, Record<string, unknown>>,
      name: string,
    ) => {
      const before = disk[name] ?? {};
      const after = layers[name] ?? {};
      return [...new Set([...Object.keys(before), ...Object.keys(after)])].filter(
        (key) => JSON.stringify(before[key]) !== JSON.stringify(after[key]),
      ).length;
    };
    // Files the page started editing while they matched the disk: putting a value back undoes them.
    const pageEdited = new Set<string>();
    const send = async () => {
      const request = ++sequence;
      const version = document.version;
      try {
        const sources: Record<string, string> = {};
        for (const name of [SHARED_FILE, LOCAL_FILE]) {
          const text = await textOf(name);
          if (text !== undefined) sources[name] = text;
        }
        const layers = await configurationLayers(root, sources);
        const diagnosis = await readConfigurationState(root, sources);
        const problem = diagnosis.state === "invalid" ? diagnosis.problem : undefined;
        const effective = await usableConfiguration(root, sources);
        // How many settings each side changes against the files on disk.
        const disk = await configurationLayers(root);
        const changes = (name: string) => differences(disk, layers, name);
        if (disposed || request !== sequence || version !== document.version)
          return;
        await panel.webview.postMessage({
          type: "state",
          name: path.basename(root.fsPath),
          dirty: unsaved(),
          saving,
          unsaved: { git: changes(SHARED_FILE), user: changes(LOCAL_FILE) + pendingPreferences.size },
          fields: settingFields,
          sections: settingSections("local"),
          versions: {
            [SHARED_FILE]: openDocument(SHARED_FILE)?.version ?? null,
            [LOCAL_FILE]: openDocument(LOCAL_FILE)?.version ?? null,
          },
          preferences: Object.fromEntries(settingFields.filter((field) => field.preference).map((field) => {
            const key = field.preference!;
            return [field.key, { value: preferences.get(key), default: PREFERENCE_DEFAULTS[key], scope: preferences.scopeOf(key) }];
          })),
          repository: layers[SHARED_FILE] ?? {},
          pyproject: layers["pyproject.toml"] ?? {},
          user: layers[LOCAL_FILE] ?? {},
          localToml: layers["wintestkit.local.toml"] ?? {},
          parked: this.parkedFor(page.folder),
          problems: (problem ? [problem, ...(problem.more ?? [])] : []).map((each) => ({
            ...each, more: undefined, inFile: correctedInFile(each), message: configurationProblemMessage(each),
            title: each.key && each.label ? each.label : configurationSetupProblem(each).title,
          })),
          effective,
          ...(focus ? { focus } : {}),
        });
        // Only a state that was shown scrolls the page; one superseded above leaves it for the next.
        focus = undefined;
      } catch (error) {
        if (!disposed && request === sequence)
          await panel.webview.postMessage({
            type: "error",
            message: reason(error) + " Open YAML to correct the file.",
          });
      }
    };
    // The document a change to `name` is written to: this page's own, or the other file, which is
    // created when it is missing.
    const documentFor = async (name: string): Promise<vscode.TextDocument> => {
      if (name === bound) return document;
      const uri = vscode.Uri.joinPath(root, name);
      const open = openDocument(name);
      if (!open && (await readOptional(uri)) === undefined)
        await vscode.workspace.fs.writeFile(uri, Buffer.from(newFileText[name]));
      return open ?? (await vscode.workspace.openTextDocument(uri));
    };
    // The file versions this page's own edits led to, by the version before each. A change made before
    // the page has shown the previous one is still based on what the page wrote.
    const ownVersions = new Map<string, Map<number | null, number | null>>();
    const versionOf = (name: string) => openDocument(name)?.version ?? null;
    const own = async <T>(name: string, edit: () => Promise<T>): Promise<T> => {
      const before = versionOf(name);
      const result = await edit();
      const after = versionOf(name);
      if (after !== before) ownVersions.set(name, (ownVersions.get(name) ?? new Map()).set(before, after));
      return result;
    };
    const save = async (name: string, target: vscode.TextDocument) => {
      parseSettings(target.getText(), false);
      if (name === LOCAL_FILE) await ensureLocalIgnores(root);
      if (!(await own(name, async () => target.save())))
        throw new Error("Configuration was not saved.");
    };
    // A change is made in the file's buffer and waits there for Save.
    const commit = async (name: string, key: string, value: unknown, remove: boolean) => {
      if (name === LOCAL_FILE) await ensureLocalIgnores(root);
      const target = await own(name, () => documentFor(name));
      if (!target.isDirty) pageEdited.add(name);
      const text = updateSetting(target.getText(), name === LOCAL_FILE ? "local" : "shared", key, value, remove);
      const edit = new vscode.WorkspaceEdit();
      edit.replace(
        target.uri,
        new vscode.Range(target.positionAt(0), target.positionAt(target.getText().length)),
        text,
      );
      if (!(await own(name, async () => vscode.workspace.applyEdit(edit))))
        throw new Error("Configuration changed. Try again.");
    };
    // Saves both files and your preferences, then restarts the server when its settings changed.
    const saveAll = async () => {
      saving = true;
      await send();
      try {
        const write = async () => {
          for (const name of [SHARED_FILE, LOCAL_FILE]) {
            const target = openDocument(name);
            if (target?.isDirty) await save(name, target);
          }
          for (const [key, change] of [...pendingPreferences]) {
            if (change.remove) await this.preferences.reset(key);
            else await this.preferences.set(key, change.value as PreferenceValues[typeof key]);
            pendingPreferences.delete(key);
          }
          parkedBefore = undefined;
        };
        if (!this.saveSettings) {
          await write();
          return;
        }
        let restarting = false;
        try {
          const restarted = await this.saveSettings(root, write, (step) => {
            restarting = true;
            post({ type: "restart", step });
          });
          if (restarted) post({ type: "restart", step: "done" });
        } catch (error) {
          if (!restarting) throw error;
          post({ type: "restart", step: "failed", message: reason(error) });
        }
      } finally {
        saving = false;
        await send();
      }
    };
    // Puts both files back as they are on disk and drops the preferences and set-aside values changed since.
    const revert = async (name: string) => {
      const target = openDocument(name);
      if (!target?.isDirty) return;
      const text = (await readOptional(vscode.Uri.joinPath(root, name))) ?? newFileText[name];
      const edit = new vscode.WorkspaceEdit();
      edit.replace(
        target.uri,
        new vscode.Range(target.positionAt(0), target.positionAt(target.getText().length)),
        text,
      );
      await own(name, async () => vscode.workspace.applyEdit(edit));
      // Writing what the disk holds already marks the buffer clean without changing the file.
      const was = discarding;
      discarding = true;
      try {
        await own(name, async () => target.save());
      } finally {
        discarding = was;
      }
      pageEdited.delete(name);
    };
    // A setting changed and then changed back leaves the file as it was: it is not an unsaved change.
    const settle = async () => {
      const { layers } = await current();
      const disk = await configurationLayers(root);
      let settled = false;
      for (const name of [...pageEdited]) {
        if (!openDocument(name)?.isDirty) pageEdited.delete(name);
        else if (differences(disk, layers, name) === 0) {
          await revert(name);
          settled = true;
        }
      }
      return settled;
    };
    const discard = async () => {
      discarding = true;
      try {
        for (const name of [SHARED_FILE, LOCAL_FILE]) await revert(name);
        pendingPreferences.clear();
        if (parkedBefore) await this.replaceParked(page.folder, parkedBefore);
        parkedBefore = undefined;
      } finally {
        discarding = false;
      }
    };
    // The values the files hold now, as the page saw them.
    const current = async () => {
      const sources: Record<string, string> = {};
      for (const name of [SHARED_FILE, LOCAL_FILE]) {
        const text = await textOf(name);
        if (text !== undefined) sources[name] = text;
      }
      const layers = await configurationLayers(root, sources);
      return { layers, effective: await usableConfiguration(root, sources) };
    };
    // Your value for a setting: a VS Code preference, or wintestkit.local.yaml.
    const setMine = async (key: string, value: unknown) => {
      const field = settingFields.find((item) => item.key === key);
      if (field?.preference) {
        const error = validatePreference(field.preference, value);
        if (error) throw new Error(error);
        preferences.set(field.preference, value);
      } else await commit(LOCAL_FILE, key, value, false);
      await this.setParked(page.folder, key, undefined);
    };
    const stale = (name: string, versions: unknown) => {
      let seen = (versions as Record<string, number | null> | undefined)?.[name];
      const now = versionOf(name);
      const steps = ownVersions.get(name);
      for (let i = steps?.size ?? 0; i > 0 && seen !== now && seen !== undefined && steps!.has(seen); i--) seen = steps!.get(seen);
      return versions !== undefined && seen !== undefined && seen !== now;
    };
    // The setting a change is for, so an error can say which control it belongs to.
    let pendingKey: string | undefined;
    const receive = panel.webview.onDidReceiveMessage((message: unknown) => {
      queue = queue
        .then(async () => {
          pendingKey = undefined;
          if (!message || typeof message !== "object") return;
          const data = message as Record<string, unknown>;
          if (data.type === "ready") {
            await send();
            return;
          }
          if (!vscode.workspace.isTrusted)
            throw new Error("Trust the workspace before editing settings.");
          if (data.type === "save") {
            await saveAll();
            return;
          }
          if (data.type === "discard") {
            await discard();
            await send();
            return;
          }
          if (data.type === "showLog") {
            await vscode.commands.executeCommand("wintestkit.showOutput");
            return;
          }
          // The set-aside values a Discard would go back to: those of the last save.
          const editing = ["browse", "chooseCompanions", "change", "use", "clear"].includes(String(data.type));
          if (editing && (parkedBefore === undefined || !unsaved()))
            parkedBefore = this.parkedFor(page.folder);
          try {
            await handle(data);
          } finally {
            if (editing && !disposed && (await settle())) await send();
          }
        })
        .catch((error) => {
          void panel.webview.postMessage({
            type: "error",
            message: reason(error),
            key: pendingKey,
            // What was typed is fine, but it wasn't saved: the page shows the file's value again.
            ...(error instanceof ChangedElsewhere ? { restore: true } : {}),
          });
        });
    });
    // A change from the page, made in the files' buffers or your pending preferences.
    const handle = async (data: Record<string, unknown>) => {
      const side: Side = data.side === "git" ? "git" : "user";
      if (data.type === "openProblem") {
        const sources: Record<string, string> = {};
        for (const name of [SHARED_FILE, LOCAL_FILE]) {
          const text = await textOf(name);
          if (text !== undefined) sources[name] = text;
        }
        const result = await readConfigurationState(root, sources);
        const all = result.state === "invalid" ? [result.problem, ...(result.problem.more ?? [])] : [];
        const problem = all.find((each) => each.file === data.file && each.key === data.key) ?? all[0];
        if (problem) await openConfigurationProblem(root, problem);
      } else if (data.type === "source") {
        const name = data.file === LOCAL_FILE ? LOCAL_FILE : SHARED_FILE;
        const uri = vscode.Uri.joinPath(root, name);
        if (name === LOCAL_FILE) await ensureLocalIgnores(root);
        if ((await readOptional(uri)) === undefined && !openDocument(name))
          await vscode.workspace.fs.writeFile(uri, Buffer.from(newFileText[name]));
        await vscode.commands.executeCommand("vscode.openWith", uri, "default");
      } else if (data.type === "browse") {
        const selection = await vscode.window.showOpenDialog({
          title: "Select application executable",
          filters: { Applications: ["exe"] },
          canSelectMany: false,
          defaultUri: root,
        });
        if (selection?.[0]) {
          pendingKey = "app.path";
          await commit(
            fileOf(side),
            "app.path",
            side === "user"
              ? selection[0].fsPath
              : repositoryPath(root.fsPath, selection[0].fsPath),
            false,
          );
          if (side === "user") await this.setParked(page.folder, "app.path", undefined);
          await panel.webview.postMessage({ type: "committed", key: "app.path" });
          await send();
        }
      } else if (data.type === "chooseCompanions" && this.chooseCompanions) {
        const { layers, effective } = await current();
        // Git starts from its own list, not from your override of it.
        const own = layers[SHARED_FILE]?.["app.companions"] ?? layers["pyproject.toml"]?.["app.companions"];
        const chosen = await this.chooseCompanions(root, {
          ...effective,
          "app.companions": side === "user" ? effective["app.companions"] : (own ?? []),
        });
        if (!chosen || disposed) return;
        pendingKey = "app.companions";
        if (side === "user") {
          const sources: Record<string, string> = { [LOCAL_FILE]: "{}\n" };
          const shared = await textOf(SHARED_FILE);
          if (shared !== undefined) sources[SHARED_FILE] = shared;
          const inherited = await usableConfiguration(root, sources);
          const value = userCompanionsSetting(chosen, companionList(inherited["app.companions"]));
          await commit(LOCAL_FILE, "app.companions", value ?? [], value === undefined);
          await this.setParked(page.folder, "app.companions", undefined);
        } else await commit(SHARED_FILE, "app.companions", chosen.length ? chosen : [], !chosen.length);
        await panel.webview.postMessage({ type: "committed", key: "app.companions" });
        await send();
      } else if (
        data.type === "change" &&
        typeof data.key === "string" &&
        typeof data.remove === "boolean"
      ) {
        pendingKey = data.key;
        const field = settingFields.find((item) => item.key === data.key && item.preference);
        if (field?.preference) {
          const key = field.preference;
          if (data.remove) preferences.reset(key);
          else {
            const error = validatePreference(key, data.value);
            if (error) {
              await panel.webview.postMessage({ type: "error", message: error, key: data.key });
              return;
            }
            preferences.set(key, data.value);
            await this.setParked(page.folder, data.key, undefined);
          }
          await panel.webview.postMessage({ type: "committed", key: data.key });
          await send();
          return;
        }
        if (stale(fileOf(side), data.versions)) {
          await send();
          throw new ChangedElsewhere(
            fileOf(side) + " was changed outside this page, so your change wasn't made. Check the value and enter it again.",
          );
        }
        await commit(fileOf(side), data.key, data.value, data.remove);
        if (side === "user" && !data.remove) await this.setParked(page.folder, data.key, undefined);
        await panel.webview.postMessage({ type: "committed", key: data.key });
        await send();
      } else if ((data.type === "use" || data.type === "clear") && typeof data.key === "string") {
        pendingKey = data.key;
        const field = settingFields.find((item) => item.key === data.key);
        if (!field) return;
        const key = field.key;
        const { layers, effective } = await current();
        const inFile = (name: string) => Object.hasOwn(layers[name] ?? {}, key);
        const mine = field.preference
          ? (preferences.scopeOf(field.preference) ? preferences.get(field.preference) : undefined)
          : layers[LOCAL_FILE]?.[key];
        // Sets your value aside, so it comes back when you use yours again.
        const putMineAside = async () => {
          if (mine === undefined) return;
          await this.setParked(page.folder, key, mine);
          if (field.preference) preferences.reset(field.preference);
          else await commit(LOCAL_FILE, key, undefined, true);
        };
        if (data.type === "use" && side === "git") {
          if (field.localOnly || field.preference) throw new Error("This setting is yours only: it can't be kept in Git.");
          // Git keeps what is in use now when it has no value of its own.
          if (!inFile(SHARED_FILE) && !inFile("pyproject.toml")) {
            const value = effective[key] ?? field.default;
            if (value === undefined) throw new Error("Enter a value first.");
            await commit(SHARED_FILE, key, value, false);
          }
          await putMineAside();
        } else if (data.type === "use") {
          if (field.repositoryOnly) throw new Error("This setting is decided for the whole repository, in Git.");
          const parked = this.parkedFor(page.folder)[key];
          const value = parked !== undefined
            ? parked
            : field.preference ? preferences.get(field.preference) : (effective[key] ?? field.default);
          if (value === undefined) throw new Error("Enter a value first.");
          await setMine(key, value);
        } else if (side === "git") {
          if (!inFile(SHARED_FILE))
            throw new Error("This value is set in pyproject.toml. Remove it from [tool.wintestkit] there.");
          await commit(SHARED_FILE, key, undefined, true);
        } else {
          if (mine === undefined && inFile("wintestkit.local.toml"))
            throw new Error("This value is set in wintestkit.local.toml. Remove it there.");
          await putMineAside();
        }
        await panel.webview.postMessage({ type: "committed", key });
        await send();
      }
    };
    const ours = (uri: vscode.Uri) => sameFile(uri, SHARED_FILE) || sameFile(uri, LOCAL_FILE);
    // Undo and redo change the buffer like any edit: the page shows it, and it waits for Save.
    const changed = vscode.workspace.onDidChangeTextDocument((event) => {
      if (event.document.uri.toString() === document.uri.toString() || ours(event.document.uri)) void send();
    });
    // Saving either file another way (Ctrl+S, or VS Code's own Auto Save) saves the rest with it.
    const saved = vscode.workspace.onDidSaveTextDocument((target) => {
      if (saving || discarding || !ours(target.uri)) {
        void send();
        return;
      }
      queue = queue
        .then(() => (vscode.workspace.isTrusted ? saveAll() : send()))
        .catch((error) => post({ type: "error", message: reason(error) }));
    });
    // The other files can change on disk: pyproject.toml, the TOML overrides, or a file edited elsewhere.
    const watcher = vscode.workspace.createFileSystemWatcher(
      new vscode.RelativePattern(root, "{pyproject.toml,wintestkit.yaml,wintestkit.local.yaml,wintestkit.local.toml}"),
    );
    const watched = [watcher.onDidChange, watcher.onDidCreate, watcher.onDidDelete].map((event) =>
      event(() => {
        void send();
      }),
    );
    const preferenceChanged = this.preferences.onDidChange(() => { void send(); });
    panel.onDidDispose(() => {
      preferenceChanged.dispose();
      disposed = true;
      sequence++;
      receive.dispose();
      changed.dispose();
      saved.dispose();
      for (const item of watched) item.dispose();
      watcher.dispose();
      // VS Code asks about this page's own file; the other file and your preferences are asked here.
      queue = queue
        .then(async () => {
          const other = bound === SHARED_FILE ? LOCAL_FILE : SHARED_FILE;
          if (!openDocument(other)?.isDirty && !pendingPreferences.size) return;
          const choice = await vscode.window.showWarningMessage(
            "Save your WinTestKit settings changes?",
            { modal: true, detail: "Project settings was closed with changes that aren't saved yet." },
            "Save",
            "Don't Save",
          );
          if (choice === "Save") await saveAll();
          else await discard();
        })
        .catch((error) => void vscode.window.showErrorMessage(reason(error)));
    });
  }
}
