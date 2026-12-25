import { createHash } from "node:crypto";
import { mkdir, readFile, writeFile } from "node:fs/promises";
import * as path from "node:path";
import { identities, redact, redactSecretText, truncate, type Counts, type Identities } from "./redact";

/** How the README names each count. */
const COUNT_LABELS: Record<string, string> = {
  home: "Paths of your user folder",
  user: "Your user name",
  computer: "The computer's name",
  domain: "The domain",
  email: "Email addresses",
  secretKeys: "Settings whose name says they are secret",
  environmentValues: "Values of the app's environment variables (app.env)",
  secretValues: "Passwords and tokens in arguments, log lines, connection strings and web addresses",
};

export function injectorLogPart(appData: string | undefined, summary: Record<string, unknown>): Part {
  return { name: "Inspector injector log", run: async (): Promise<Record<string, string>> => {
    try {
      if (!appData) { summary.inspectorInjectorLog = "not present"; return {}; }
      return { "logs/snoop-injector.log": await readFile(path.join(appData, "Snoop", "SnoopLog.txt"), "utf8") };
    } catch (error) {
      if ((error as NodeJS.ErrnoException).code === "ENOENT") { summary.inspectorInjectorLog = "not present"; return {}; }
      throw error;
    }
  } };
}

export interface Part { name: string; run: () => Promise<Record<string, string>> }
export async function collect(folder: string, summary: Record<string, unknown>, description: string, parts: Part[], ids: Identities = identities(), now = new Date(), counts: Counts = {}): Promise<void> {
  Object.assign(counts, Object.fromEntries(Object.keys(COUNT_LABELS).map((name) => [name, 0])));
  const files: { path: string; size: number; sha256: string }[] = [];
  const failures: Record<string, string> = {};
  const clean = (value: string) => truncate(redact(redactSecretText(value, counts), ids, counts));
  for (const part of parts) {
    try {
      const entries = await part.run();
      for (const [name, content] of Object.entries(entries)) {
        const data = Buffer.from(clean(content));
        await mkdir(path.join(folder, path.dirname(name)), { recursive: true });
        await writeFile(path.join(folder, name), data);
        files.push({ path: name, size: data.length, sha256: createHash("sha256").update(data).digest("hex") });
      }
    } catch (error) { failures[part.name] = clean(String(error)); }
  }
  const safeSummary = JSON.parse(clean(JSON.stringify(summary))) as Record<string, unknown>;
  const safeDescription = clean(description);
  const createdLocal = now.toString(), createdUtc = now.toISOString();
  const table = Object.entries(safeSummary).map(([key, value]) => `| ${key} | ${JSON.stringify(value).replace(/\|/g, "\\|").replace(/\n/g, " ")} |`).join("\n");
  const readme = `# WinTestKit diagnostics\n\nCreated locally: ${createdLocal}\n\nCreated UTC: ${createdUtc}\n\n## What went wrong\n\n${safeDescription || "No description supplied."}\n\n## Summary\n\n| Item | Value |\n| --- | --- |\n${table}\n\n## Files\n\n${files.map((file) => `- ${file.path} (${file.size} bytes)`).join("\n")}\n- manifest.json\n- README.md\n\n## Collection failures\n\n${Object.entries(failures).map(([name, error]) => `- ${name}: ${error}`).join("\n") || "None."}\n\n## Redactions\n\nHidden, and how many times:\n\n${Object.entries(counts).map(([name, count]) => `- ${COUNT_LABELS[name] ?? name}: ${count}`).join("\n")}\n\nKept as they are: the paths of programs and projects, other arguments, the names of environment variables, window titles, and names and texts of controls. A password that nothing marks as one can't be recognized, so review all files before sharing them.\n\n## For the agent\n\nStart with the last failure above, errors in logs/wintestkit.log, and the checks in doctor.json. The manifest lists collected files and collection failures.\n`;
  await writeFile(path.join(folder, "README.md"), truncate(readme));
  await writeFile(path.join(folder, "manifest.json"), truncate(JSON.stringify({ schemaVersion: 1, createdLocal, createdUtc, summary: safeSummary, description: safeDescription, files, failures, redactions: counts }, null, 2)));
}
