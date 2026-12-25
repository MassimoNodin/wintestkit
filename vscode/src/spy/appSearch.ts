import type { InspectSearchResult, ManagedProcessIdentity, NodeInfo, SearchMatch } from "../protocol/generated";

/** The server takes no longer text, and the page's box stops there too. */
export const MAX_SEARCH_TEXT = 100;
/** More than this is too much to look through; a longer text finds fewer. */
export const MAX_SEARCH_MATCHES = 100;

/** What the Spy shows of a search: `complete` is false when there may be more matches. */
export interface AppSearch {
  matches: SearchMatch[];
  complete: boolean;
}

export interface SearchedWindow {
  /** Asks the server for the matches in a window: in the inspector's objects, or without them through UI Automation. */
  request(nodeId: string, inspector: boolean): Promise<InspectSearchResult>;
  /** Connects the inspector to a window's process, as opening its row does. */
  attach(nodeId: string, process: ManagedProcessIdentity): Promise<boolean>;
}

/**
 * The windows to search: those of the process the user is looking at when it isn't the app under test,
 * else the app's own and its companions'. None when nothing says which app is meant.
 */
export function windowsToSearch(roots: readonly NodeInfo[], appPids: readonly number[], selectedPid?: number): NodeInfo[] {
  const of = (pids: readonly (number | undefined)[]) => roots.filter((root) => root.info.processId && pids.includes(root.info.processId));
  if (selectedPid !== undefined && !appPids.includes(selectedPid)) {
    const selected = of([selectedPid]);
    if (selected.length) return selected;
  }
  const own = of(appPids);
  if (own.length) return own;
  const pids = new Set(roots.map((root) => root.info.processId));
  return pids.size === 1 ? [...roots] : [];
}

/** The matches in one window. A window that the inspector can't show is searched as its rows are listed. */
export async function searchWindow(server: SearchedWindow, nodeId: string): Promise<AppSearch> {
  let result = await server.request(nodeId, true);
  if ("attachRequired" in result && await server.attach(nodeId, result.process)) result = await server.request(nodeId, true);
  if (!("matches" in result)) result = await server.request(nodeId, false);
  return "matches" in result ? result : { matches: [], complete: false };
}

/** Searches the windows one after the other, until `isCurrent` says that nobody waits for the answer any more. */
export async function searchWindows(
  windows: readonly NodeInfo[],
  search: (window: NodeInfo) => Promise<AppSearch>,
  isCurrent: () => boolean,
): Promise<AppSearch | undefined> {
  const matches: SearchMatch[] = [];
  let complete = true;
  for (const window of windows) {
    const found = await search(window);
    if (!isCurrent()) return undefined;
    matches.push(...found.matches);
    complete &&= found.complete;
    if (matches.length > MAX_SEARCH_MATCHES) return { matches: matches.slice(0, MAX_SEARCH_MATCHES), complete: false };
  }
  return { matches, complete };
}
