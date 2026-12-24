import type { InitializeResult, InspectSessionsResult } from "./protocol/generated";

/** By process id: how many WinTestKit processes inspect it, and how many can at once. */
export type SessionCounts = Record<number, { count: number; limit: number }>;

/** The number shown beside a process id: what is connected to the inspector in that process. */
export interface InspectorUse {
  /** Connections in use and allowed, such as "3/4". */
  text: string;
  /** What a screen reader says for the number. */
  label: string;
  tooltip: string;
}

/** Reads the counts of `pids`. A process nothing inspects is left out, and so is everything when the package can't tell. */
export async function readSessionCounts(
  client: { request<T>(method: string, params?: unknown): Promise<T> },
  capabilities: InitializeResult["capabilities"],
  pids: readonly number[],
): Promise<SessionCounts> {
  const processIds = [...new Set(pids)].filter((pid) => Number.isSafeInteger(pid) && pid > 0).slice(0, 500);
  if (!processIds.length || capabilities?.inspectorSessions !== true) return {};
  // The number is a detail beside the process id: a failed read must not hide anything else.
  const result = await client
    .request<InspectSessionsResult>("inspect.sessions", { processIds })
    .catch(() => undefined);
  return Object.fromEntries(
    (result?.sessions ?? []).map(({ processId, count, limit }) => [processId, { count, limit }]),
  );
}

/** What to show for a program that runs as `pids`; nothing while none of them is inspected. */
export function inspectorUse(pids: readonly number[], counts: SessionCounts | undefined): InspectorUse | undefined {
  const used = pids.flatMap((pid) => (counts?.[pid] ? [{ pid, ...counts[pid] }] : []));
  const count = used.reduce((total, entry) => total + entry.count, 0);
  if (!count) return undefined;
  const limit = used.reduce((total, entry) => total + entry.limit, 0);
  const lines = used.map(
    (entry) =>
      (used.length > 1 ? `PID ${entry.pid}: ` : "") + `${entry.count} of ${entry.limit} inspector connections in use`,
  );
  return {
    text: `${count}/${limit}`,
    label: `${count} of ${limit} inspector connections in use`,
    tooltip: [
      ...lines,
      "Each VS Code window, test run and MCP server inspecting this process uses one.",
      "Change the limit in the project settings, under Debugging.",
    ].join("\n"),
  };
}
