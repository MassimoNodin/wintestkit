import type { YAMLError } from "yaml";

/** Where a settings file stops making sense, and why, in the words the Python loader uses. */
export interface Unreadable {
  line: number;
  column: number;
  reason: string;
}

/** The 1-based line and column of `offset` in `source`. */
export function positionAt(source: string, offset: number): { line: number; column: number } {
  const before = source.slice(0, offset).split("\n");
  return { line: before.length, column: before[before.length - 1].length + 1 };
}

/** What to say about a backslash in double quotes, where it starts an escape such as `\n`. */
function quotedPathAdvice(source: string, line: number, column: number): string | undefined {
  const text = (source.split(/\r?\n/)[line - 1] ?? "").trimEnd();
  const start = text.lastIndexOf("\\", column);
  const quoted = start < 0 ? undefined : [...text.matchAll(/"[^"]*"?/g)].find((match) => match.index < start && start < match.index + match[0].length);
  if (!quoted) return undefined;
  const fixed = `'${quoted[0].replace(/^"|"$/g, "").replace(/'/g, "''")}'`;
  const example = (text.slice(0, quoted.index) + fixed + text.slice(quoted.index + quoted[0].length)).trim();
  return `"${text.slice(start, start + 2)}" isn't allowed in double quotes. Use single quotes for Windows paths: ${example}`;
}

function yamlReason(source: string, error: YAMLError): string {
  switch (error.code as string) {
    case "BLOCK_AS_IMPLICIT_KEY":
      return 'a ":" isn\'t allowed here. Check the indentation, or put the value in quotes.';
    case "TAB_AS_INDENT":
      return "a tab isn't allowed here. Use spaces.";
    case "MULTILINE_IMPLICIT_KEY":
      return 'a ":" is missing. Write each setting as name: value.';
    case "BAD_INDENT": {
      const bracket = /end with a ([\]}])/.exec(error.message);
      if (bracket) return `a closing "${bracket[1]}" is missing.`;
      return "the indentation doesn't match the lines above. Align the settings of one group.";
    }
    case "DUPLICATE_KEY":
      return `${source.slice(error.pos[0]).split(/[:\r\n]/)[0].trim()} is there twice. Remove one of them.`;
    default:
      if (/missing closing ['"]quote/i.test(error.message)) return "a closing quote is missing.";
      return `this can't be read (${error.message.split(/ at line \d|\n/)[0]}). Check the quotes, colons and indentation.`;
  }
}

/** Why a YAML settings file can't be read. */
export function unreadableYaml(source: string, error: YAMLError): Unreadable {
  const missingQuote = /missing closing ['"]quote/i.test(error.message);
  // An open quote is noticed at the end of the file; the line to fix is where it starts.
  const opened = missingQuote ? Math.max(source.lastIndexOf('"', error.pos[0] - 1), source.lastIndexOf("'", error.pos[0] - 1)) : -1;
  const place = positionAt(source, opened >= 0 ? opened : error.pos[0]);
  return { ...place, reason: quotedPathAdvice(source, place.line, place.column) ?? yamlReason(source, error) };
}

/** Why a TOML settings file can't be read; `error` is what the TOML parser threw. */
export function unreadableToml(source: string, error: unknown): Unreadable {
  const { line = 1, column = 1, message = String(error) } = (error ?? {}) as { line?: number; column?: number; message?: string };
  const why = message.split("\n")[0].replace(/^Invalid TOML document: /, "");
  return { line, column, reason: quotedPathAdvice(source, line, column) ?? `this can't be read (${why}). Check the quotes, brackets and equals signs.` };
}

/** The line that gives `key` in a TOML file (a full name such as `tool.wintestkit.launch`), if one does. */
export function tomlLine(source: string, key: string): number | undefined {
  let table = "";
  const lines = source.split(/\r?\n/);
  for (let index = 0; index < lines.length; index++) {
    const header = /^\s*\[([^[\]]+)\]/.exec(lines[index]);
    const name = /^\s*([\w."'-]+)\s*=/.exec(lines[index]);
    if (header) table = header[1].replace(/[\s"']/g, "");
    if ((header ? table : name && `${table}.${name[1].replace(/["']/g, "")}`) === key) return index + 1;
  }
  return undefined;
}
