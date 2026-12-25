import type { CheckResult } from "../protocol/generated";
import { movedElement, movedWords } from "../editor/movedElement";
import type { ElementNode } from "./elementsTreeModel";

export const SECTIONS = ["pages", "flows"] as const;
export type NavigationSection = (typeof SECTIONS)[number];
export const SECTION_LABEL: Record<NavigationSection, string> = {
  pages: "Page Tree",
  flows: "Flows",
};
export const navigationSectionKey = "wintestkit.navigation.section";
export const navigationExpandedKey = "wintestkit.navigation.expanded";

export type NavigationAction = "highlight" | "check" | "findInSpy" | "checkPage" | "run";

export const ACTION_PRESENTATION: Record<
  NavigationAction,
  /** `lead` is the start of the label that a narrow sidebar leaves out. */
  { label: string; title: string; lead?: string }
> = {
  highlight: { label: "Highlight", title: "Highlight Element" },
  check: { label: "Check", title: "Check exists" },
  findInSpy: { lead: "Find in ", label: "Spy", title: "Select this element in the Spy" },
  checkPage: { label: "Check all", title: "Check all elements in this class exist" },
  run: { label: "Run", title: "Run Flow" },
};

const ACTIONS = new Set<string>(Object.keys(ACTION_PRESENTATION));

export function isSection(value: unknown): value is NavigationSection {
  return value === "pages" || value === "flows";
}

export function readSection(value: unknown): NavigationSection {
  return isSection(value) ? value : "pages";
}

export function readExpanded(
  value: unknown,
): Partial<Record<NavigationSection, string[]>> {
  if (!value || typeof value !== "object" || Array.isArray(value)) return {};
  const record = value as Record<string, unknown>;
  const expanded: Partial<Record<NavigationSection, string[]>> = {};
  for (const section of SECTIONS) {
    const ids = record[section];
    if (!Array.isArray(ids)) continue;
    expanded[section] = ids
      .filter(
        (id): id is string =>
          typeof id === "string" && id.length > 0 && id.length <= 4096,
      )
      .slice(0, 400);
  }
  return expanded;
}

export function nodeContext(node: ElementNode): string {
  return node.kind;
}

/** The buttons of a row; one whose last check found the element also leads to it in the Spy. */
export function actionsFor(node: ElementNode, status?: CheckResult["status"]): NavigationAction[] {
  const context = nodeContext(node);
  const actions: NavigationAction[] = [];
  if (
    (context === "element" || context === "window") &&
    node.file &&
    node.qualname
  )
    actions.push("highlight", "check", ...(status === "found" ? ["findInSpy" as const] : []));
  if (context === "page" && node.file && node.page) actions.push("checkPage");
  if (context === "flow" && node.runnable && node.file) actions.push("run");
  return actions;
}

export function menuContext(
  node: ElementNode,
): Record<string, string | boolean> {
  const context: Record<string, string | boolean> = {
    webviewSection: nodeContext(node),
    preventDefaultContextMenuItems: true,
  };
  const section = context.webviewSection;
  if (
    (section === "element" || section === "window") &&
    node.file &&
    node.qualname
  ) {
    context.file = node.file;
    context.qualname = node.qualname;
  }
  if (section === "page" && node.file && node.page) {
    context.file = node.file;
    context.page = node.page;
  }
  if (section === "flow" && node.runnable && node.file) {
    context.file = node.file;
    context.flowName = node.label;
  }
  return context;
}

export function checkPresentation(status: CheckResult["status"] | undefined):
  | {
      icon: "pass" | "warning" | "error";
      color:
        | "testing.iconPassed"
        | "list.warningForeground"
        | "testing.iconFailed";
    }
  | undefined {
  if (!status) return undefined;
  if (status === "found") return { icon: "pass", color: "testing.iconPassed" };
  if (status === "not_responding") return { icon: "warning", color: "list.warningForeground" };
  if (status === "ambiguous")
    return { icon: "warning", color: "list.warningForeground" };
  return { icon: "error", color: "testing.iconFailed" };
}

export function iconColorClass(
  color: NonNullable<ReturnType<typeof checkPresentation>>["color"],
): string {
  return color.replaceAll(".", "-");
}

export interface TreeSource {
  id: string;
  label: string;
  /** Other words the search finds the row by: the values its element is looked up with. */
  search?: readonly string[];
  children: readonly TreeSource[];
}

/** Literal, Unicode-aware matching, shared by filtering and highlighting. */
export function searchMatcher(query: string): RegExp | undefined {
  const trimmed = query.trim();
  return trimmed ? new RegExp(trimmed.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"), "iu") : undefined;
}

export function searchTree<T extends TreeSource>(nodes: readonly T[], query: string): { nodes: T[]; revealed: Set<string> } {
  const matcher = searchMatcher(query);
  const revealed = new Set<string>();
  if (!matcher) return { nodes: [...nodes], revealed };
  const visit = (list: readonly T[]): T[] => list.flatMap((node) => {
    const children = visit(node.children as readonly T[]);
    if (children.length) revealed.add(node.id);
    if (matcher.test(node.label) || node.search?.some((value) => matcher.test(value))) return [node];
    return children.length ? [{ ...node, children }] : [];
  });
  return { nodes: visit(nodes), revealed };
}

export interface VisibleRow {
  id: string;
  parentId?: string;
  label: string;
  expandable: boolean;
  expanded: boolean;
}

export function visibleRows(
  nodes: readonly TreeSource[],
  expanded: ReadonlySet<string>,
  parentId?: string,
): VisibleRow[] {
  const rows: VisibleRow[] = [];
  for (const node of nodes) {
    const open = expanded.has(node.id) && node.children.length > 0;
    rows.push({
      id: node.id,
      parentId,
      label: node.label,
      expandable: node.children.length > 0,
      expanded: open,
    });
    if (open) rows.push(...visibleRows(node.children, expanded, node.id));
  }
  return rows;
}

export function findNode<T extends { id: string; children: readonly T[] }>(
  nodes: readonly T[],
  id: string,
): T | undefined {
  for (const node of nodes) {
    if (node.id === id) return node;
    const child = findNode(node.children, id);
    if (child) return child;
  }
  return undefined;
}

export interface KeyResult {
  focusId: string;
  expand?: boolean;
  collapse?: boolean;
  open?: boolean;
}

export function treeKeyAction(
  rows: readonly VisibleRow[],
  focusId: string | undefined,
  key: string,
): KeyResult | undefined {
  if (!rows.length) return undefined;
  const index = rows.findIndex((row) => row.id === focusId);
  const current = index >= 0 ? rows[index] : undefined;
  if (key === "Home") return { focusId: rows[0].id };
  if (key === "End") return { focusId: rows[rows.length - 1].id };
  if (key === "ArrowDown") {
    const next = index < 0 ? 0 : Math.min(rows.length - 1, index + 1);
    return { focusId: rows[next].id };
  }
  if (key === "ArrowUp") {
    if (!current) return { focusId: rows[rows.length - 1].id };
    return { focusId: rows[Math.max(0, index - 1)].id };
  }
  if (!current) return undefined;
  if (key === "ArrowRight") {
    if (current.expandable && !current.expanded)
      return { focusId: current.id, expand: true };
    const child = rows[index + 1];
    if (current.expanded && child?.parentId === current.id)
      return { focusId: child.id };
    return undefined;
  }
  if (key === "ArrowLeft") {
    if (current.expandable && current.expanded)
      return { focusId: current.id, collapse: true };
    if (current.parentId) return { focusId: current.parentId };
    return undefined;
  }
  if (key === "Enter") return { focusId: current.id, open: true };
  if (key === " ") {
    if (!current.expandable) return { focusId: current.id, open: true };
    return current.expanded
      ? { focusId: current.id, collapse: true }
      : { focusId: current.id, expand: true };
  }
  return undefined;
}

export function typeaheadIndex(
  rows: readonly { label: string }[],
  fromIndex: number,
  query: string,
): number {
  const needle = query.toLowerCase();
  if (!needle || !rows.length) return -1;
  const start =
    query.length > 1 && fromIndex >= 0
      ? fromIndex
      : fromIndex < 0
        ? 0
        : fromIndex + 1;
  for (let offset = 0; offset < rows.length; offset++) {
    const index = (start + offset) % rows.length;
    if (rows[index].label.toLowerCase().startsWith(needle)) return index;
  }
  return -1;
}

export function segmentKey(
  section: NavigationSection,
  key: string,
): NavigationSection | undefined {
  const index = SECTIONS.indexOf(section);
  if (key === "Home") return SECTIONS[0];
  if (key === "End") return SECTIONS[SECTIONS.length - 1];
  if (key === "ArrowRight") return SECTIONS[(index + 1) % SECTIONS.length];
  if (key === "ArrowLeft")
    return SECTIONS[(index - 1 + SECTIONS.length) % SECTIONS.length];
  return undefined;
}

export class NavigationSession {
  readonly expanded: Record<NavigationSection, Set<string>>;
  readonly focus: Partial<Record<NavigationSection, string>> = {};
  readonly search: Record<NavigationSection, string> = { pages: "", flows: "" };
  private readonly collapsed: Record<NavigationSection, Set<string>> = { pages: new Set(), flows: new Set() };
  private typed = "";
  private typedAt = 0;
  /** The ids in the tree `prune` was last given. */
  private known?: { nodes: readonly TreeSource[]; ids: ReadonlySet<string> };
  constructor(
    public section: NavigationSection,
    expanded?: Partial<Record<NavigationSection, string[]>>,
  ) {
    this.expanded = {
      pages: new Set(expanded?.pages ?? []),
      flows: new Set(expanded?.flows ?? []),
    };
  }
  select(section: NavigationSection): void {
    this.section = section;
    this.typed = "";
  }
  setSearch(query: string): boolean {
    const trimmed = query.trim();
    if (this.search[this.section] === trimmed) return false;
    this.search[this.section] = trimmed;
    this.collapsed[this.section].clear();
    return true;
  }
  effectiveExpanded(nodes: readonly TreeSource[]): Set<string> {
    const open = new Set(this.expanded[this.section]);
    for (const id of searchTree(nodes, this.search[this.section]).revealed)
      if (!this.collapsed[this.section].has(id)) open.add(id);
    return open;
  }
  private setOpen(id: string, open: boolean): void {
    if (open) {
      this.expanded[this.section].add(id);
      this.collapsed[this.section].delete(id);
    } else {
      this.expanded[this.section].delete(id);
      if (this.search[this.section]) this.collapsed[this.section].add(id);
    }
  }
  toggle(id: string, nodes: readonly TreeSource[]): boolean {
    const node = findNode(nodes, id);
    if (!node?.children.length) return false;
    this.setOpen(id, !this.effectiveExpanded(nodes).has(id));
    return true;
  }
  key(
    key: string,
    nodes: readonly TreeSource[],
    now: number,
  ): { open: boolean; changed: boolean } {
    const before = this.signature();
    const rows = visibleRows(nodes, this.effectiveExpanded(nodes));
    if (key.length === 1 && key !== " ") {
      if (now - this.typedAt > 700) this.typed = "";
      this.typedAt = now;
      this.typed += key.toLowerCase();
      const from = rows.findIndex((row) => row.id === this.focus[this.section]);
      const match = typeaheadIndex(rows, from, this.typed);
      if (match >= 0) this.focus[this.section] = rows[match].id;
      return { open: false, changed: this.signature() !== before };
    }
    this.typed = "";
    const result = treeKeyAction(rows, this.focus[this.section], key);
    if (!result) return { open: false, changed: false };
    this.focus[this.section] = result.focusId;
    if (result.expand) this.setOpen(result.focusId, true);
    if (result.collapse) this.setOpen(result.focusId, false);
    return {
      open: result.open === true,
      changed: this.signature() !== before || result.open === true,
    };
  }
  prune(nodes: readonly TreeSource[]): void {
    if (this.known?.nodes !== nodes) {
      const all = new Set<string>();
      const visit = (list: readonly TreeSource[]) => {
        for (const node of list) {
          all.add(node.id);
          visit(node.children);
        }
      };
      visit(nodes);
      this.known = { nodes, ids: all };
    }
    const { ids } = this.known;
    const open = this.expanded[this.section];
    for (const id of open) if (!ids.has(id)) open.delete(id);
    const focused = this.focus[this.section];
    if (focused && !ids.has(focused)) delete this.focus[this.section];
  }
  private signature(): string {
    return (
      (this.focus[this.section] ?? "") +
      "\n" +
      [...this.expanded[this.section]].join("\n") + "\n" + [...this.collapsed[this.section]].join("\n")
    );
  }
}

export type NavigationMessage =
  | { type: "search"; query: string }
  | { type: "ready" }
  | { type: "select"; section: NavigationSection }
  | { type: "segmentKey" | "key"; key: string }
  | { type: "toggle" | "open"; id: string }
  | { type: "action"; action: NavigationAction; id: string };

export function parseNavigationMessage(
  value: unknown,
): NavigationMessage | undefined {
  if (!value || typeof value !== "object" || Array.isArray(value))
    return undefined;
  const message = value as Record<string, unknown>;
  if ("command" in message || "commandId" in message) return undefined;
  if (message.type === "search" && typeof message.query === "string" && message.query.length <= 200)
    return { type: "search", query: message.query };
  if (message.type === "ready") return { type: "ready" };
  if (message.type === "select" && isSection(message.section))
    return { type: "select", section: message.section };
  if (
    (message.type === "segmentKey" || message.type === "key") &&
    typeof message.key === "string" &&
    message.key.length > 0 &&
    message.key.length <= 20
  )
    return { type: message.type, key: message.key };
  if (
    (message.type === "toggle" || message.type === "open") &&
    isNodeId(message.id)
  )
    return { type: message.type, id: message.id };
  if (
    message.type === "action" &&
    typeof message.action === "string" &&
    ACTIONS.has(message.action) &&
    isNodeId(message.id)
  )
    return {
      type: "action",
      action: message.action as NavigationAction,
      id: message.id,
    };
  return undefined;
}

function isNodeId(value: unknown): value is string {
  return typeof value === "string" && value.length > 0 && value.length <= 4096;
}

export type NavigationEffect =
  | { type: "render"; openId?: string; reveal?: boolean }
  | { type: "action"; action: NavigationAction; id: string };

export function reduceNavigation(
  session: NavigationSession,
  nodes: readonly TreeSource[],
  message: NavigationMessage,
  now: number,
): NavigationEffect | undefined {
  switch (message.type) {
    case "search":
      return session.setSearch(message.query) ? { type: "render" } : undefined;
    case "ready":
      return { type: "render" };
    case "select":
      session.select(message.section);
      return { type: "render" };
    case "segmentKey": {
      const next = segmentKey(session.section, message.key);
      if (!next || next === session.section) return undefined;
      session.select(next);
      return { type: "render" };
    }
    case "toggle":
      if (!session.toggle(message.id, nodes)) return undefined;
      session.focus[session.section] = message.id;
      return { type: "render" };
    case "key": {
      const outcome = session.key(message.key, nodes, now);
      if (!outcome.changed) return undefined;
      const focus = session.focus[session.section];
      return outcome.open && focus
        ? { type: "render", openId: focus, reveal: true }
        : { type: "render", reveal: true };
    }
    case "open":
      session.focus[session.section] = message.id;
      return { type: "render", openId: message.id };
    case "action":
      session.focus[session.section] = message.id;
      return { type: "action", action: message.action, id: message.id };
    default:
      return undefined;
  }
}

export function emptyMessage(
  section: NavigationSection,
  hasProject: boolean,
  count: number,
): string | undefined {
  if (count > 0) return undefined;
  if (!hasProject) return "Set up WinTestKit to see this project's pages and flows.";
  if (section === "pages") return "No page definitions found. Add a Page class.";
  if (section === "flows")
    return "Add reusable Python functions under flows/ to see them here.";
  return undefined;
}

export interface NavNode extends TreeSource {
  description: string;
  tooltip: string;
  icon: string;
  /** Whether the page was open at the last check, in words at the right; a flow says when its start page was. */
  presence?: { text: string; open: boolean };
  /** What the last check of every element on the page found, in words before `presence`. */
  checked?: RowCheck;
  color?: NonNullable<ReturnType<typeof checkPresentation>>["color"];
  context: Record<string, string | boolean>;
  actions: NavigationAction[];
  children: NavNode[];
  /** It has rows, but is closed, so `children` leaves them out. */
  closed?: boolean;
}

export function flowPresentation(
  state: "running" | "passed" | "failed",
): { icon: string; color?: "testing.iconPassed" | "testing.iconFailed" } {
  if (state === "running") return { icon: "loading" };
  return state === "passed"
    ? { icon: "pass", color: "testing.iconPassed" }
    : { icon: "error", color: "testing.iconFailed" };
}

/** What the last Check open pages said about a row: open, not open or (undefined) not known, and a line for its tooltip. */
export interface RowPresence {
  open?: boolean;
  note: string;
}

/** The result of checking a whole page: `failed` marks it as an error while the app it was read from still runs. */
export interface RowCheck {
  text: string;
  failed: boolean;
}

/** The words at the right of a row. A flow whose start page is closed says nothing: it can still be run. */
function presenceText(node: ElementNode, open: boolean | undefined): NavNode["presence"] {
  if (open === undefined) return undefined;
  if (node.kind === "flow") return open ? { text: "Ready", open } : undefined;
  return { text: open ? "Open now" : "Not open", open };
}

/**
 * The rows to draw. Only rows that can be seen are made: those inside a row that isn't in `expanded`
 * are left out, so a redraw costs what is on screen rather than every page of the project.
 */
export function toNavNodes(
  nodes: readonly ElementNode[],
  expanded: ReadonlySet<string>,
  resultFor: (node: ElementNode) => CheckResult | undefined,
  flowStateFor: (
    node: ElementNode,
  ) => "running" | "passed" | "failed" | undefined = () => undefined,
  presenceFor: (node: ElementNode) => RowPresence | undefined = () => undefined,
  checkFor: (node: ElementNode) => RowCheck | undefined = () => undefined,
  /** Whether the app has closed since the row's result was read: its icon then loses its colour. */
  isOld: (node: ElementNode) => boolean = () => false,
): NavNode[] {
  return nodes.map((node) => {
    const result = resultFor(node);
    const flowState = flowStateFor(node);
    const presentation = flowState
      ? flowPresentation(flowState)
      : checkPresentation(result?.status);
    const presence = presenceFor(node);
    const words = presenceText(node, presence?.open);
    const moved = flowState ? undefined : movedElement(result);
    const old = !flowState && !!result && isOld(node);
    const checked = checkFor(node) ?? (moved && { text: movedWords(moved), failed: !old });
    const found = result?.message ?? node.tooltip ?? node.description;
    const tooltip = old ? [found, "Checked before the app closed."].filter(Boolean).join("\n") : found;
    const closed = node.children.length > 0 && !expanded.has(node.id);
    // A folder counts its open rows, so a collapsed one still shows where they are.
    const opened = node.kind === "folder" ? node.children.filter((child) => presenceFor(child)?.open).length : 0;
    const word = node.children[0]?.kind === "flow" ? " ready" : " open";
    return {
      id: node.id,
      label: node.label,
      ...(node.search?.length ? { search: node.search } : {}),
      description: opened ? node.description + " · " + opened + word : node.description,
      tooltip: presence ? [tooltip, presence.note].filter(Boolean).join("\n") : tooltip,
      icon: presentation?.icon ?? node.icon,
      ...(words ? { presence: words } : {}),
      ...(checked ? { checked } : {}),
      color: old ? undefined : presentation?.color,
      context: menuContext(node),
      actions: actionsFor(node, result?.status),
      children: closed ? [] : toNavNodes(node.children, expanded, resultFor, flowStateFor, presenceFor, checkFor, isOld),
      ...(closed ? { closed } : {}),
    };
  });
}
