import * as path from "node:path";

/**
 * Companion processes (`app.companions`): other programs that belong to the application under
 * test, such as a window it opens from a separate .exe. The Spy shows and picks their windows
 * with the application's, and closing the application closes them too.
 */

/** The exe names an `app.companions` value holds; anything else counts as none. */
export function companionList(value: unknown): string[] {
  return Array.isArray(value)
    ? value.filter((item): item is string => typeof item === "string" && !!item.trim())
    : [];
}

/** The exe the companions belong to: `app.process`, or the file name of `app.path`. */
export function mainProcess(config: Record<string, unknown>): string | undefined {
  for (const key of ["app.process", "app.path"]) {
    const value = config[key];
    if (typeof value === "string" && value.trim()) return path.win32.basename(value.trim());
  }
}

/** Whether two lists name the same programs in the same order (case and `.exe` aside). */
export function sameCompanions(left: string[], right: string[]): boolean {
  const key = (name: string) => {
    const lowered = name.trim().toLowerCase();
    return lowered.includes(".") ? lowered : lowered + ".exe";
  };
  return left.length === right.length && left.every((name, index) => key(name) === key(right[index]));
}

/**
 * What to write to User Settings for a chosen list: nothing (the key is removed, so Repository
 * Settings decide) when it is what they already give, otherwise the list, empty included.
 */
export function userCompanionsSetting(chosen: string[], inherited: string[]): string[] | undefined {
  return sameCompanions(chosen, inherited) ? undefined : chosen;
}
