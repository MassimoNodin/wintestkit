export const ACTIONS = ["retry", "closeApp", "restartApp", "startApp", "refresh", "pickAgain", "readAgain", "installInspector", "reinstallInspector", "chooseInterpreter", "checkSetup", "openSettings", "saveDiagnostics", "details", "loadMore", "attach"] as const;
export type ErrorAction = typeof ACTIONS[number];
