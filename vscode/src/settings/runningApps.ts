import * as vscode from "vscode";
import type { AppProcessesResult } from "../protocol/generated";
import type { Project, ServerManager } from "../server/serverManager";
import { readApplicationIcons, readApplicationPaths } from "../spy/appIcons";
import { companionList, mainProcess } from "./companions";

type RunningProcess = AppProcessesResult["processes"][number];

/** A row of the picker; `process` is the name saved as `app.process`, absent on separators. */
export type RunningAppItem = vscode.QuickPickItem & { process?: string };

const processIds = (entry: RunningProcess): string =>
  entry.pids.length > 1 ? entry.pids.length + " processes" : "PID " + entry.pids[0];

function row(
  entry: RunningProcess,
  icons: Record<string, string>,
  current = false,
): RunningAppItem {
  const id = processIds(entry);
  const icon = entry.pids.map((pid) => icons[String(pid)]).find(Boolean);
  return {
    // The window title is what people recognise; the process name is what is saved.
    label: entry.windowTitle || entry.name,
    description:
      (entry.windowTitle ? entry.name + "  ·  " + id : id) +
      (current ? "  ·  currently selected" : ""),
    iconPath: icon ? vscode.Uri.parse(icon) : new vscode.ThemeIcon("window"),
    process: entry.name,
  };
}

/** Programs with a window that are part of Windows, or that people work in while they write tests. */
const WORKPLACE = new Set(
  [
    "explorer", "TextInputHost", "ShellExperienceHost", "ShellHost", "StartMenuExperienceHost",
    "SearchHost", "SystemSettings", "LockApp", "Taskmgr",
    "Code", "Code - Insiders", "VSCodium", "Cursor", "Windsurf", "devenv", "pycharm64", "rider64",
    "WindowsTerminal", "OpenConsole", "conhost", "cmd", "powershell", "powershell_ise", "pwsh", "mintty",
  ].map((name) => name.toLowerCase() + ".exe"),
);

const heading = (label: string, rows: RunningAppItem[]): RunningAppItem[] =>
  rows.length ? [{ label, kind: vscode.QuickPickItemKind.Separator }, ...rows] : [];

/**
 * The programs under headings, the ones a test is most likely for first: WPF and WinForms apps,
 * other apps, then Windows' own windows with editors and terminals, then processes without a
 * window. A backend that doesn't tell the toolkit leaves the first heading out.
 */
function groups(processes: RunningProcess[], icons: Record<string, string>): RunningAppItem[] {
  const rows = (keep: (entry: RunningProcess) => boolean) =>
    processes.filter(keep).map((entry) => row(entry, icons));
  const workplace = (entry: RunningProcess) => WORKPLACE.has(entry.name.toLowerCase());
  const app = (entry: RunningProcess) => Boolean(entry.windowTitle) && !workplace(entry);
  const desktop = rows((entry) => app(entry) && Boolean(entry.framework));
  return [
    ...heading("WPF and WinForms apps", desktop),
    ...heading(
      desktop.length ? "Other apps" : "Apps",
      rows((entry) => app(entry) && !entry.framework),
    ),
    ...heading(
      "Windows, editors and terminals",
      rows((entry) => Boolean(entry.windowTitle) && workplace(entry)),
    ),
    ...heading(
      "Background processes",
      rows((entry) => !entry.windowTitle),
    ),
  ];
}

/**
 * The application the settings already point at, if it is running, then the other programs (see
 * `groups`). `current` holds the process names the settings refer to (case-insensitive).
 */
export function runningAppItems(
  processes: RunningProcess[],
  icons: Record<string, string> = {},
  current: string[] = [],
): RunningAppItem[] {
  const selected = new Set(current.map((name) => name.toLowerCase()));
  const isCurrent = (entry: RunningProcess) =>
    selected.has(entry.name.toLowerCase());
  return [
    ...heading(
      "Current application",
      processes.filter(isCurrent).map((entry) => row(entry, icons, true)),
    ),
    ...groups(
      processes.filter((entry) => !isCurrent(entry)),
      icons,
    ),
  ];
}

const sameName = (left: string, right: string): boolean => {
  const full = (name: string) => {
    const lowered = name.trim().toLowerCase();
    return lowered.includes(".") ? lowered : lowered + ".exe";
  };
  return full(left) === full(right);
};

/**
 * The rows of the companion picker: the companions already chosen (running or not) first and
 * picked, then the other programs (see `groups`). The application under test itself (`main`) is
 * left out: it cannot be its own companion.
 */
export function companionItems(
  processes: RunningProcess[],
  current: string[],
  main: string | undefined,
  icons: Record<string, string> = {},
): RunningAppItem[] {
  const chosen = (name: string) => current.some((item) => sameName(item, name));
  const others = processes.filter(
    (entry) => !chosen(entry.name) && !(main && sameName(entry.name, main)),
  );
  const chosenRows = current.map((name): RunningAppItem => {
    const entry = processes.find((candidate) => sameName(candidate.name, name));
    if (entry && !entry.windowTitle)
      // Running without a window, as a helper started hidden is.
      return {
        ...row(entry, icons),
        label: entry.name.replace(/\.exe$/i, ""),
        description: `${entry.name}  ·  ${processIds(entry)}  ·  no window`,
        picked: true,
      };
    return entry
      ? { ...row(entry, icons), picked: true }
      : {
          label: name.replace(/\.exe$/i, ""),
          description: name + "  ·  not running",
          iconPath: new vscode.ThemeIcon("window"),
          process: name,
          picked: true,
        };
  });
  return [...heading("Companions", chosenRows), ...groups(others, icons)];
}

/**
 * Lets the user tick the programs that belong to the application under test. Resolves to the
 * chosen exe names, the ones already chosen first in their order, or `undefined` when cancelled.
 */
export function pickCompanionProcesses(
  processes: RunningProcess[],
  current: string[],
  main: string | undefined,
): Promise<string[] | undefined> {
  const appName = main ? main.replace(/\.exe$/i, "") : "the app";
  const pick = vscode.window.createQuickPick<RunningAppItem>();
  pick.canSelectMany = true;
  pick.title = "Companion processes of " + appName;
  pick.placeholder = `Tick the programs that belong to ${appName}, such as a window it opens from a separate .exe`;
  pick.matchOnDescription = true;
  const show = (icons: Record<string, string>) => {
    const ticked = new Set(pick.selectedItems.map((item) => item.process));
    const first = !pick.items.length;
    pick.items = companionItems(processes, current, main, icons);
    pick.selectedItems = pick.items.filter((item) =>
      item.process && (first ? item.picked : ticked.has(item.process)),
    );
  };
  show({});
  pick.busy = true;
  return new Promise((resolve) => {
    let finished = false;
    const finish = (names: string[] | undefined) => {
      if (finished) return;
      finished = true;
      pick.dispose();
      resolve(names);
    };
    pick.onDidAccept(() => {
      const ticked = pick.selectedItems.flatMap((item) => (item.process ? [item.process] : []));
      // Kept companions stay in their order; new ones follow in the order they are listed.
      finish([
        ...current.filter((name) => ticked.some((item) => sameName(item, name))),
        ...ticked.filter((name) => !current.some((item) => sameName(item, name))),
      ]);
    });
    pick.onDidHide(() => finish(undefined));
    pick.show();
    void readApplicationIcons(processes.flatMap((entry) => entry.pids))
      .then((icons) => {
        if (!finished) show(icons);
      })
      .catch(() => undefined)
      .finally(() => {
        if (!finished) pick.busy = false;
      });
  });
}

/**
 * Lists the running programs and lets the user tick the companions of the application that
 * `config` (flat settings) describes; `undefined` when cancelled.
 */
export async function chooseCompanions(
  servers: ServerManager,
  project: Project,
  config: Record<string, unknown>,
): Promise<string[] | undefined> {
  const connection = await servers.get(project);
  // Companions often run without a window, so processes without one are listed too.
  const { processes } = await connection.client.request<AppProcessesResult>("app.processes", {
    background: true,
  });
  return pickCompanionProcesses(processes, companionList(config["app.companions"]), mainProcess(config));
}

/** The application the user chose: the process name, and its executable when it can be read. */
export interface RunningChoice {
  process: string;
  path?: string;
}

/**
 * Lets the user pick one of the running applications. The list appears at once with a generic
 * icon; the real icons are read in one batch and swapped in when they arrive.
 */
export function pickRunningApplication(
  processes: RunningProcess[],
  current: string[] = [],
): Promise<RunningChoice | undefined> {
  const pick = vscode.window.createQuickPick<RunningAppItem>();
  pick.placeholder = "Select a running app";
  pick.matchOnDescription = true;
  pick.matchOnDetail = true;
  pick.items = runningAppItems(processes, {}, current);
  pick.busy = true;
  return new Promise((resolve) => {
    let finished = false;
    const finish = (name: string | undefined) => {
      if (finished) return;
      finished = true;
      pick.dispose();
      if (name === undefined) return resolve(undefined);
      // An elevated process cannot be read; the choice is then the process name alone.
      const pids = processes.find((entry) => entry.name === name)?.pids ?? [];
      readApplicationPaths(pids)
        .then((paths) =>
          resolve({
            process: name,
            path: pids.map((pid) => paths[String(pid)]).find(Boolean),
          }),
        )
        .catch(() => resolve({ process: name }));
    };
    pick.onDidAccept(() => finish(pick.selectedItems[0]?.process));
    pick.onDidHide(() => finish(undefined));
    pick.show();
    void readApplicationIcons(processes.flatMap((entry) => entry.pids))
      .then((icons) => {
        if (finished) return;
        const active = pick.activeItems[0]?.process;
        pick.items = runningAppItems(processes, icons, current);
        const same = pick.items.find((item) => item.process === active);
        if (same) pick.activeItems = [same];
      })
      .catch(() => undefined)
      .finally(() => {
        if (!finished) pick.busy = false;
      });
  });
}
