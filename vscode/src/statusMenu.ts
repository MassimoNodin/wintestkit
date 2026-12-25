import type { ApplicationState } from "./statusBar";
import { appActionItems, appTarget } from "./settings/testAppModel";

export interface StatusAction {
  label: string;
  command: string;
}

/** What the menu needs to know about the application under test, so it names it like the sidebar does. */
export interface StatusMenuApp {
  /** The process name or exe base name. */
  name: string;
  /** Tests use the running app and never start or close it. */
  attach: boolean;
  /** An executable is configured, so the app can be started. */
  launchable: boolean;
  companions: boolean;
}

const APP_COMMANDS = {
  refresh: "wintestkit.refreshApp",
  close: "wintestkit.closeApp",
  launch: "wintestkit.launchApp",
  restart: "wintestkit.restartApp",
  launchElevated: "wintestkit.launchAppAsAdministrator",
  app: "wintestkit.chooseApp",
  companions: "wintestkit.chooseCompanions",
} as const;

export function statusMenuActions(running: boolean, app?: StatusMenuApp, state?: Pick<ApplicationState, "elevated" | "blocked">): StatusAction[] {
  const appActions: StatusAction[] = app?.attach
    ? appActionItems(app.name, running, app.launchable, app.companions, state).map((item) => ({
        label: item.label,
        command: APP_COMMANDS[item.id],
      }))
    : running
      ? [
          { label: app ? `Restart ${app.name}` : "Restart App", command: "wintestkit.restartApp" },
          { label: app ? `Close ${app.name}` : "Close App", command: "wintestkit.closeApp" },
        ]
      : [{ label: app ? `Launch ${app.name}` : "Launch App", command: "wintestkit.launchApp" }];
  return [
    ...appActions,
    { label: "Run all tests", command: "testing.runAll" },
    { label: "Open Testing view", command: "wintestkit.openTesting" },
    { label: "Restart Server", command: "wintestkit.restartServer" },
    { label: "Open Last Report", command: "wintestkit.openReport" },
    { label: "Check Environment", command: "wintestkit.runDoctor" },
    { label: "Show Output", command: "wintestkit.showOutput" },
  ];
}

/** The application's name and mode as the status menu words them; none while no application is chosen. */
export function statusMenuApp(config: Record<string, unknown>): StatusMenuApp | undefined {
  const app = appTarget(config);
  return app.chosen
    ? { name: app.name, attach: app.modeId === "attach", launchable: app.launchable, companions: app.companions.length > 0 }
    : undefined;
}

export async function runStatusMenu(
  actions: StatusAction[],
  choose: (actions: StatusAction[]) => PromiseLike<StatusAction | undefined>,
  execute: (command: string) => PromiseLike<unknown>,
): Promise<void> {
  const choice = await choose(actions);
  if (choice) await execute(choice.command);
}
