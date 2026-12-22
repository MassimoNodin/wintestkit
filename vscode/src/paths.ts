import * as path from "node:path";

/** Paths normalised before. The same few thousand files are compared over and over. */
const known = new Map<string, string>();
const MAX_KNOWN = 20_000;

export function normalizedPath(
  file: string,
  insensitive = process.platform === "win32",
): string {
  const key = (insensitive ? "i" : "s") + file;
  let normalized = known.get(key);
  if (normalized === undefined) {
    normalized = normalize(file, insensitive);
    if (known.size >= MAX_KNOWN) known.clear();
    known.set(key, normalized);
  }
  return normalized;
}

function normalize(file: string, insensitive: boolean): string {
  const normalized = (
    /^[a-z]:[\\/]|^\\\\/i.test(file)
      ? path.win32.resolve(file)
      : path.resolve(file)
  )
    .replaceAll("\\", "/")
    .replace(/\/$/, "");
  return insensitive ? normalized.toLowerCase() : normalized;
}
