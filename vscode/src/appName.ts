/** Match the application name used by the inspector messages. */
export function friendlyApp(config: Record<string, unknown>): string {
  const process = config["app.process"];
  if (typeof process === "string" && process) return process.replace(/\.exe$/i, "");
  const executable = config["app.path"];
  if (typeof executable === "string" && executable)
    return (executable.split(/[\\/]/).pop() ?? "").replace(/\.exe$/i, "");
  return "the application";
}
