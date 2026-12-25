import * as os from "node:os";

export type Counts = Record<string, number>;
export interface Identities { user: string; computer: string[]; domain: string; home: string }
export function identities(): Identities {
  let user = "";
  try { user = os.userInfo().username; } catch { /* unavailable */ }
  return { user, computer: [os.hostname(), process.env.COMPUTERNAME ?? ""], domain: process.env.USERDOMAIN ?? "", home: os.homedir() };
}
export function redact(text: string, ids: Identities, counts: Counts): string {
  const rules: [string, string[]][] = [
    ["home", [ids.home, ids.home.replace(/\\/g, "/"), ids.home.replace(/\\/g, "\\\\")]],
    ["email", []], ["user", [ids.user]], ["computer", ids.computer], ["domain", [ids.domain]],
  ];
  for (const [label, values] of rules) {
    const unique = [...new Set(values.filter(Boolean))].sort((a, b) => b.length - a.length);
    const alternatives = unique.map((value) => value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|");
    // Names match whole words only: a user named "test" must not rewrite "wintestkit test".
    const whole = label === "user" || label === "computer" || label === "domain";
    const pattern = label === "email" ? /[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}/gi : unique.length ? new RegExp(whole ? `(?<![A-Za-z0-9_])(?:${alternatives})(?![A-Za-z0-9_])` : alternatives, "gi") : undefined;
    if (pattern) text = text.replace(pattern, () => { counts[label] = (counts[label] ?? 0) + 1; return `<${label}>`; });
  }
  return text;
}
const HIDDEN = "<redacted>";
/** Words that name a secret. A .NET assembly name has a public key token, which is none. */
const SECRET = "(?:pass(?:word|wd|phrase)|pwd|(?<!publickey|metadata|cancellation)token|secret|credential|(?:api|access|account|private)[_-]?key|connection[_-]?string)";
const SECRET_SETTING = /pass(?:word|wd|phrase)|pwd|token|secret|key|credential|connection[_-]?string/i;
// Each pattern starts at a character that is rare in a log or has a bounded prefix, so that a line
// of a megabyte takes no longer than its length.
/** `"password": "x"` and `"--password", "x"`, also inside another quoted text. */
const QUOTED = new RegExp(String.raw`(\\{0,8}["'])((?:-{1,2}|\/)?[\w .-]{0,40}?${SECRET}[\w-]{0,40})\1(\s*[:=,]\s*)(\\{0,8}["'])((?:(?!\4)(?:\\.|[^\\\n]))*)\4`, "gi");
/** `--db-password x`, `/password:x` and `-token "x"`. */
const OPTION = new RegExp(String.raw`(?<![\w/-])((?:-{1,2}|\/)[\w.-]{0,40}?${SECRET}[\w-]{0,40})([ \t]*[=:][ \t]*|[ \t]+)("[^"\n]*"|'[^'\n]*'|(?!-)[^\s"']+)`, "gi");
/** `password=x`, `Pwd: x` and `...;Password=x;...`. */
const ASSIGNED = new RegExp(String.raw`(${SECRET}[\w-]{0,40})([ \t]*[=:][ \t]*)("[^"\n]*"|'[^'\n]*'|[^\s;&"']+)`, "gi");
const AUTHORIZATION = /\b(authorization["']?\s*[:=]\s*["']?(?:\w+\s+)?|bearer\s+)([\w+/=.~-]{8,})/gi;
const ADDRESS = /(\b[a-z][a-z0-9+.-]{1,20}:\/\/)([^\s:/@"']+:[^\s/@"']+)@/gi;

/** `text` without the passwords and tokens in its arguments, settings, connection strings and addresses. */
export function redactSecretText(text: string, counts?: Counts): string {
  const hide = (value: string): string => {
    if (value === HIDDEN || value === "") return value;
    if (counts) counts.secretValues = (counts.secretValues ?? 0) + 1;
    return HIDDEN;
  };
  const unquote = (value: string): [string, string] => /^["']/.test(value) ? [value[0], value.slice(1, -1)] : ["", value];
  const pair = (match: string, name: string, separator: string, value: string): string => {
    const [quote, inner] = unquote(value);
    return name + separator + quote + hide(inner) + quote;
  };
  return text
    .replace(ADDRESS, (_match, scheme: string, login: string) => scheme + hide(login) + "@")
    .replace(QUOTED, (match, quote: string, name: string, separator: string, open: string, value: string) =>
      // Two entries of a list belong together only when the first is an option.
      separator.trim() === "," && !/^[-/]/.test(name) ? match : quote + name + quote + separator + open + hide(value) + open)
    .replace(OPTION, pair)
    .replace(ASSIGNED, pair)
    .replace(AUTHORIZATION, (_match, prefix: string, value: string) => prefix + hide(value));
}

/** Settings without secrets: by the name of the setting, in lists of arguments, and every value of `app.env`. */
export function redactSecrets(value: unknown, counts?: Counts, name = ""): unknown {
  const count = (label: string): string => { if (counts) counts[label] = (counts[label] ?? 0) + 1; return HIDDEN; };
  if (typeof value === "string") return redactSecretText(value, counts);
  if (Array.isArray(value))
    return value.map((item, index) => {
      const before: unknown = value[index - 1];
      const follows = typeof before === "string" && /^[-/]/.test(before) && !/[=:\s]/.test(before) && new RegExp(SECRET, "i").test(before);
      return follows && !(typeof item === "string" && item.startsWith("-")) ? count("secretValues") : redactSecrets(item, counts);
    });
  if (value && typeof value === "object") {
    const environment = /(?:^|\.)env$/.test(name);
    return Object.fromEntries(Object.entries(value).map(([key, item]) => {
      if (environment) return [key, count("environmentValues")];
      if (SECRET_SETTING.test(key)) return [key, count("secretKeys")];
      return [key, redactSecrets(item, counts, key)];
    }));
  }
  return value;
}
export const LIMIT = 5 * 1024 * 1024;
export function truncate(text: string): string {
  const data = Buffer.from(text);
  if (data.length <= LIMIT) return text;
  const prefix = Buffer.from("[Truncated: earlier content omitted]\n");
  let start = data.length - (LIMIT - prefix.length);
  while (start < data.length && (data[start] & 0xc0) === 0x80) start++;
  return prefix.toString() + data.subarray(start).toString("utf8");
}
