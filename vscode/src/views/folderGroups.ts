import * as path from "node:path";
import type { ElementNode } from "./elementsTreeModel";

/** A folder relative to the project root, with forward slashes ("." for the root itself). */
export function relativeFolder(root: string, file: string): string {
  const folder = path.dirname(path.relative(root, file));
  return folder.split(path.sep).join("/");
}

/**
 * Puts top-level rows under one row per folder they are defined in (pages/dialogs,
 * pages/components, ...), ordered by folder; rows keep their order within a folder and show only
 * their file name, since the folder row says where it is. Rows that all share one folder stay as
 * they are: a single group would only add a level.
 */
export function groupByFolder(
  nodes: ElementNode[],
  root: string,
  idPrefix: string,
  noun: { one: string; many: string },
): ElementNode[] {
  const folders = new Map<string, ElementNode[]>();
  for (const node of nodes) {
    const folder = node.file ? relativeFolder(root, node.file) : ".";
    const rows = folders.get(folder) ?? [];
    rows.push(node);
    folders.set(folder, rows);
  }
  if (folders.size <= 1) return nodes;
  return [...folders.entries()]
    .sort(([first], [second]) => first.localeCompare(second))
    .map(([folder, rows]) => ({
      id: idPrefix + "|folder|" + folder,
      label: folder === "." ? path.basename(root) : folder,
      description: `${rows.length} ${rows.length === 1 ? noun.one : noun.many}`,
      kind: "folder" as const,
      icon: "folder",
      tooltip: folder === "." ? "Defined at the project root" : folder,
      children: rows.map((row) => ({
        ...row,
        description: row.file ? path.basename(row.file) : row.description,
      })),
    }));
}
