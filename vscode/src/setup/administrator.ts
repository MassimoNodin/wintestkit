/** The application's name where a sentence starts with it. */
export const sentence = (name: string) => (name === "the application" ? "The application" : name);

/** Why nothing works on an app that runs as administrator while VS Code doesn't, and what to do. */
export function blockedText(name: string): string {
  const { title, nextStep } = blocked(name);
  return `${title} ${nextStep}`;
}

/** The same, for a place that shows what is wrong and what to do apart. */
export function blocked(name: string): { title: string; nextStep: string } {
  return {
    title: `${sentence(name)} runs as administrator and VS Code doesn't, so Windows blocks the Spy, checks and tests.`,
    nextStep: `Start VS Code as administrator, or close ${name} and start it normally.`,
  };
}

/** Asked before an app starts as administrator from a VS Code that isn't. */
export function administratorQuestion(
  name: string,
  running: boolean,
  config: Record<string, unknown>,
): { message: string; detail: string; button: string } {
  const start = running ? "Restart" : "Start";
  const env = config["app.env"];
  // Windows passes neither to an app that starts through its permission prompt.
  const lost = [
    ...(env && typeof env === "object" && Object.keys(env).length ? ["environment variables"] : []),
    ...(config["app.webview_debug_port"] ? ["web page debugging port"] : []),
  ];
  return {
    message: `${start} ${name} as administrator?`,
    detail: [
      `VS Code doesn't run as administrator, so Windows won't let WinTestKit read the elements of ${name}: the Spy, checks and tests won't work on it. To use them, start VS Code as administrator instead.`,
      ...(running ? [`The windows of ${name} close first, and unsaved work is lost.`] : []),
      ...(lost.length ? [`${name} starts without the ${lost.join(" and the ")} from the settings.`] : []),
      "Windows then asks for your permission.",
    ].join("\n\n"),
    button: `${start} as administrator`,
  };
}
