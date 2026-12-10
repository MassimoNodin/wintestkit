import {
  ACTION_PRESENTATION,
  SECTION_LABEL,
  SECTIONS,
  iconColorClass,
  type NavNode,
  type NavigationSection,
} from "./navigationModel";
import { CAPTURE_PREVIEW_MARKUP, CAPTURE_PREVIEW_SCRIPT, CAPTURE_PREVIEW_STYLE } from "./capturePreviewDocument";

export function escapeText(value: string): string {
  return value
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;");
}

export function escapeAttribute(value: string): string {
  return escapeText(value).replaceAll('"', "&quot;").replaceAll("'", "&#39;");
}

/** What the Page Tree toolbar shows for the on-demand unused-definition scan (it also holds the clear-results button). */
export interface UnusedToolsState {
  scanning: boolean;
  scanned: boolean;
  count: number;
  filtering: boolean;
}

/**
 * What the Check open pages tools show: progress while it runs, and once it has results Recheck
 * plus the Show only open filter.
 */
export interface PresenceToolsState {
  running: boolean;
  done: number;
  total: number;
  checked: boolean;
  filtering: boolean;
}

export function renderBody(input: {
  nodes: readonly NavNode[];
  expanded: ReadonlySet<string>;
  focusId?: string;
  welcome?: string;
  notice?: string;
}): string {
  if (!input.nodes.length && input.notice)
    return `<div class="empty"><p>${escapeText(input.notice)}</p></div>`;
  if (!input.nodes.length)
    return input.welcome ? `<div class="empty"><p>${escapeText(input.welcome)}</p></div>` : "";
  return input.nodes
    .map((node) => renderItem(node, input.expanded, input.focusId, false))
    .join("");
}

/**
 * Pages and flows that are not inside another page are entries: tall rows with a divider between
 * them, at the top, in a project or in a folder.
 */
function rowClass(section: unknown, insidePage: boolean): string {
  const kind =
    section === "page"
      ? " page-item"
      : section === "flow"
        ? " flow-item"
        : section === "project"
          ? " project-item"
          : section === "folder"
            ? " folder-item"
            : "";
  return kind + (!insidePage && (section === "page" || section === "flow") ? " entry" : "");
}

function renderItem(
  node: NavNode,
  expanded: ReadonlySet<string>,
  focusId: string | undefined,
  insidePage: boolean,
): string {
  const open = expanded.has(node.id) && node.children.length > 0;
  const selected = node.id === focusId;
  const accessible = [node.label, node.badge, node.description].filter(Boolean).join(", ");
  const tooltip = [...new Set([node.label, node.description, node.tooltip].filter(Boolean))].join("\n");
  const twist = node.children.length
    ? `<button type="button" class="twist" tabindex="-1" data-twist="true" aria-label="${escapeAttribute(
        (open ? "Collapse " : "Expand ") + node.label,
      )}"><span class="codicon codicon-chevron-${open ? "down" : "right"}" aria-hidden="true"></span></button>`
    : '<span class="twist spacer" aria-hidden="true"></span>';
  const color = node.color ? " " + iconColorClass(node.color) : "";
  const actions = node.actions
    .map((action) => {
      const presentation = ACTION_PRESENTATION[action];
      return (
        `<button type="button" class="action" tabindex="-1" data-action="${action}" ` +
        `aria-label="${escapeAttribute(presentation.title)}" title="${escapeAttribute(presentation.title)}">` +
        `<span class="codicon codicon-${presentation.icon}" aria-hidden="true"></span></button>`
      );
    })
    .join("");
  const children = open
    ? `<div role="group" class="group">${node.children
        .map((child) => renderItem(child, expanded, focusId, insidePage || node.context.webviewSection === "page"))
        .join("")}</div>`
    : "";
  const icon = node.icon === "folder" && open ? "folder-opened" : node.icon;
  return (
    `<div role="treeitem" class="item${rowClass(node.context.webviewSection, insidePage)}${node.children.length ? "" : " leaf"}" data-id="${escapeAttribute(node.id)}" ` +
    `aria-label="${escapeAttribute(accessible)}" ` +
    `title="${escapeAttribute(tooltip)}" ` +
    (node.children.length
      ? `aria-expanded="${open ? "true" : "false"}" `
      : "") +
    `aria-selected="${selected ? "true" : "false"}" tabindex="${selected ? "0" : "-1"}" ` +
    `data-vscode-context="${escapeAttribute(JSON.stringify(node.context))}">` +
    `<div class="line" title="${escapeAttribute(tooltip)}">${twist}` +
    `<span class="codicon codicon-${escapeAttribute(icon)}${icon === "loading" ? " codicon-modifier-spin" : ""} icon${color}" aria-hidden="true"></span>` +
    (node.badge
      ? `<span class="codicon codicon-check presence" title="${escapeAttribute(node.badge)}" aria-hidden="true"></span>`
      : "") +
    `<span class="label">${escapeText(node.label)}</span>` +
    (node.description
      ? `<span class="desc" title="${escapeAttribute(node.description)}">${escapeText(node.description)}</span>`
      : "") +
    (actions ? `<span class="actions">${actions}</span>` : "") +
    `</div>${children}</div>`
  );
}

/** The styles of the Pages & Flows part; the sidebar document around it owns the page layout. */
export const NAVIGATION_STYLE = `
${CAPTURE_PREVIEW_STYLE}
#navigation { display: flex; flex-direction: column; flex: 1 1 auto; min-height: 0; overflow: auto; }
#segments {
  display: flex;
  flex: 0 0 auto;
  gap: 0;
  margin: 6px 10px;
  border: 1px solid var(--vscode-panel-border, #d7dce3);
  border-radius: 4px;
}
#tree-tools { display: flex; flex: 0 0 auto; flex-wrap: wrap; gap: 6px; margin: 0 10px 6px; }
#tree-tools[hidden], #tree-tools [hidden] { display: none; }
#tree-tools .tool {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  min-height: 26px;
  padding: 3px 10px;
  border: 1px solid var(--vscode-button-border, transparent);
  border-radius: 2px;
  background: var(--vscode-button-secondaryBackground);
  color: var(--vscode-button-secondaryForeground, var(--vscode-foreground));
  font: inherit;
  font-size: 12px;
  cursor: pointer;
}
#tree-tools .tool:hover:not(:disabled) { background: var(--vscode-button-secondaryHoverBackground); }
#tree-tools .tool:focus-visible { outline: 1px solid var(--vscode-focusBorder); outline-offset: 2px; }
#tree-tools .tool:disabled { opacity: 0.5; cursor: default; }
#tree-tools .tool[aria-pressed="true"] {
  background: var(--vscode-button-background);
  color: var(--vscode-button-foreground);
}
#tree-tools .tool[aria-pressed="true"]:hover { background: var(--vscode-button-hoverBackground); }
#tree-tools .tool .codicon { font-size: 14px; }
#tree-tools .badge {
  min-width: 16px;
  padding: 0 5px;
  border-radius: 8px;
  background: var(--vscode-badge-background);
  color: var(--vscode-badge-foreground);
  font-size: 11px;
  line-height: 16px;
  text-align: center;
}
#segments button {
  display: flex;
  align-items: center;
  gap: 6px;
  flex: 1 1 0;
  min-width: 0;
  min-height: 30px;
  border: 1px solid transparent;
  border-radius: 3px;
  background: transparent;
  color: var(--vscode-foreground);
  font: inherit;
  font-size: inherit;
  text-align: left;
  padding: 4px 8px;
  cursor: pointer;
}
#segments .tab-icon {
  display: inline-flex;
  flex-shrink: 0;
  align-items: center;
  justify-content: center;
  width: 16px;
  height: 16px;
  font-size: 16px;
  color: var(--vscode-charts-orange, #d18616);
}
#segments button[data-section="flows"] .tab-icon { color: var(--vscode-symbolIcon-methodForeground, #b180d7); }
#segments .tab-label {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
#segments button:hover {
  background: var(--vscode-list-hoverBackground, #edf2f8);
}
#segments button[aria-selected="true"] {
  border-color: var(--vscode-focusBorder, #0078d4);
  background: var(--vscode-list-inactiveSelectionBackground);
  color: var(--vscode-list-inactiveSelectionForeground, var(--vscode-foreground));
}
#segments button:focus-visible, .item:focus > .line {
  outline: 1px solid var(--vscode-focusBorder);
  outline-offset: -1px;
}
#pages.tour-dim::after {
  content: "";
  position: absolute;
  inset: 0;
  z-index: 50;
  background: color-mix(in srgb, var(--vscode-sideBar-background) 62%, transparent);
}
#tree { flex: 1 1 auto; min-height: 0; overflow: auto; padding: 2px 10px 8px 14px; }
.group { margin-left: 12px; }
.entry > .line { height: 40px; }
.entry + .entry {
  border-top: 1px solid var(--vscode-panel-border, var(--vscode-widget-border, transparent));
}
/* A folder groups the pages or flows defined in it (pages/dialogs, pages/components, ...). */
.folder-item > .line { height: 28px; font-weight: 600; }
.folder-item > .line .desc { font-weight: normal; }
.folder-item + .folder-item { border-top: 1px solid var(--vscode-panel-border, var(--vscode-widget-border, transparent)); }
.icon.codicon-folder, .icon.codicon-folder-opened { color: var(--vscode-icon-foreground, var(--vscode-foreground)); }
/* The tick of Check open pages: the page is open, or the flow's start page is. */
.presence { flex: 0 0 auto; margin: 0 4px 0 -2px; font-size: 12px; color: var(--vscode-testing-iconPassed); }
.page-item > .group { padding-bottom: 6px; }
/* Dotted trail from a page to its children, as in the Spy's object tree. Only elements below a
   page get it: pages and flows are separate, divided rows. */
.page-item .group > .item { position: relative; }
.page-item .group > .item::before {
  content: "";
  position: absolute;
  left: -4px;
  top: 11px;
  width: 7px;
  border-top: 1px dotted var(--vscode-tree-indentGuidesStroke, #aab6c6);
}
.page-item .group > .item::after {
  content: "";
  position: absolute;
  left: -4px;
  top: 0;
  bottom: 0;
  border-left: 1px dotted var(--vscode-tree-indentGuidesStroke, #aab6c6);
}
.page-item .group > .item:last-child::after { bottom: auto; height: 11px; }
/* A nested row with no chevron (a leaf) has no use for a chevron-wide gap: its tick runs from the
   vertical line towards the icon. The indent is padding on the row's line, not on the row, so the
   highlight still starts at the row's left edge like every other row's. */
.page-item .group > .item.leaf > .line > .spacer { width: 0; }
.page-item .group > .item.leaf > .line { padding-left: 16px; }
.page-item .group > .item.leaf::before { width: 15px; }
.page-item.entry > .group > .item:first-child::after { top: -12px; }
.line {
  display: flex;
  align-items: center;
  height: 22px;
  min-width: 120px;
  cursor: pointer;
}
.item:hover > .line { background: var(--vscode-list-hoverBackground); }
.item[aria-selected="true"] > .line {
  background: var(--vscode-list-activeSelectionBackground);
  color: var(--vscode-list-activeSelectionForeground);
}
.twist, .action {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 16px;
  height: 22px;
  padding: 0;
  border: 0;
  background: transparent;
  color: inherit;
  flex: 0 0 auto;
  cursor: pointer;
}
.action { width: 22px; border-radius: 3px; }
.twist:hover, .action:hover {
  background: var(--vscode-toolbar-hoverBackground, var(--vscode-list-hoverBackground));
}
.action:focus-visible, .twist:focus-visible {
  outline: 1px solid var(--vscode-focusBorder);
  outline-offset: -1px;
}
.spacer { display: inline-block; }
.icon { margin-right: 4px; flex: 0 0 auto; }
.icon.codicon-symbol-class { color: var(--vscode-symbolIcon-classForeground, #ee9d28); }
.icon.codicon-symbol-field { color: var(--vscode-symbolIcon-fieldForeground, #75beff); }
.icon.codicon-run-all { color: var(--vscode-symbolIcon-methodForeground, #b180d7); }
.icon.codicon-symbol-method { color: var(--vscode-symbolIcon-methodForeground, #b180d7); }
.icon.testing-iconPassed { color: var(--vscode-testing-iconPassed); }
.icon.list-warningForeground { color: var(--vscode-list-warningForeground); }
.icon.testing-iconFailed { color: var(--vscode-testing-iconFailed); }
.label, .desc { overflow: hidden; white-space: nowrap; }
.label { flex: 0 1 auto; min-width: 0; text-overflow: ellipsis; }
.desc { flex: 1 1 0; min-width: 0; margin-left: 6px; color: var(--vscode-descriptionForeground); font-size: 12px; }
.item[aria-selected="true"] > .line .desc { color: inherit; }
.actions { display: none; margin-left: auto; flex: 0 0 auto; }
.item:hover > .line .actions, .item:focus-within > .line .actions,
.item[aria-selected="true"] > .line .actions { display: flex; }
.empty { padding: 8px 12px; color: var(--vscode-descriptionForeground); }
.empty p { margin: 0 0 6px; }
.link {
  border: 0;
  padding: 0;
  background: transparent;
  color: var(--vscode-textLink-foreground);
  font: inherit;
  cursor: pointer;
}
`;

/**
 * The script of the Pages & Flows part. It runs before the Test Target script in the same page
 * and shares its `acquireVsCodeApi()` handle, which a page may only obtain once.
 */
export const NAVIGATION_SCRIPT = `
const vscodeApi = (window.vscodeApi ??= acquireVsCodeApi());
const sections = ["pages", "flows"];
const labels = { pages: "Page Tree", flows: "Flows" };
const actions = ["highlight", "check", "checkPage", "run"];
const named = new Set(["ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight", "Home", "End", "Enter", " "]);
const segments = document.getElementById("segments");
const tree = document.getElementById("tree");
function middleEllipsis(text, width, measure) {
  if (measure(text) <= width) return text;
  const chars = Array.from(text);
  if (measure("\u2026") > width) return "";
  let low = 0, high = chars.length;
  while (low < high) {
    const count = Math.ceil((low + high) / 2);
    const start = Math.ceil(count / 2), end = Math.floor(count / 2);
    const candidate = chars.slice(0, start).join("") + "\u2026" + (end ? chars.slice(-end).join("") : "");
    if (measure(candidate) <= width) low = count;
    else high = count - 1;
  }
  const start = Math.ceil(low / 2), end = Math.floor(low / 2);
  return chars.slice(0, start).join("") + "\u2026" + (end ? chars.slice(-end).join("") : "");
}
const descriptionObserver = typeof ResizeObserver === "function" ? new ResizeObserver((entries) => {
  const canvas = document.createElement("canvas");
  const context = canvas.getContext("2d");
  if (!context) return;
  for (const entry of entries) {
    const desc = entry.target;
    const style = getComputedStyle(desc);
    context.font = style.font || [style.fontStyle, style.fontWeight, style.fontSize, style.fontFamily].join(" ");
    desc.textContent = middleEllipsis(desc.title, entry.contentRect.width, (value) => context.measureText(value).width);
  }
}) : null;
function observeDescriptions() {
  if (!descriptionObserver) return;
  descriptionObserver.disconnect();
  tree.querySelectorAll(".desc").forEach((desc) => descriptionObserver.observe(desc));
}
observeDescriptions();
${CAPTURE_PREVIEW_SCRIPT}
const unusedScan = document.getElementById("unused-scan");
const unusedToggle = document.getElementById("unused-toggle");
const presenceCheck = document.getElementById("presence-check");
const presenceFilter = document.getElementById("presence-filter");
const resultsClear = document.getElementById("results-clear");
unusedScan?.addEventListener("click", () => vscodeApi.postMessage({ type: "unusedScan" }));
unusedToggle?.addEventListener("click", () => vscodeApi.postMessage({ type: "unusedToggle" }));
presenceCheck?.addEventListener("click", () => vscodeApi.postMessage({ type: "presenceCheck" }));
presenceFilter?.addEventListener("click", () => vscodeApi.postMessage({ type: "presenceFilter" }));
resultsClear?.addEventListener("click", () => vscodeApi.postMessage({ type: "clearResults" }));
function paintPresence(state) {
  if (!presenceCheck) return;
  const running = !!(state && state.running);
  const checked = !!(state && state.checked);
  presenceCheck.querySelector(".codicon").className = "codicon " + (running ? "codicon-debug-stop" : checked ? "codicon-refresh" : "codicon-pass");
  presenceCheck.querySelector(".tool-label").textContent = running
    ? "Stop checking (" + state.done + "/" + state.total + ")"
    : checked ? "Recheck" : "Check open pages";
  presenceCheck.setAttribute("aria-pressed", running ? "true" : "false");
  presenceCheck.title = running
    ? "Stop looking for open pages. Pages already checked keep their ticks."
    : (checked ? "Check again. " : "") + "Look once in the running app for each page's window and first element. Ticks the pages that are open and the flows that start on one.";
  if (!presenceFilter) return;
  presenceFilter.hidden = !checked;
  const filtering = !!(state && state.filtering);
  presenceFilter.setAttribute("aria-pressed", filtering ? "true" : "false");
  presenceFilter.querySelector(".codicon").className = "codicon " + (filtering ? "codicon-filter-filled" : "codicon-filter");
  presenceFilter.title = filtering
    ? "Show every page and flow again."
    : "Show only the open pages, and the flows that start on an open page.";
}
function paintUnused(state) {
  if (!unusedScan || !unusedToggle) return;
  unusedScan.hidden = !state;
  unusedToggle.hidden = !state;
  if (!state) return;
  const scanIcon = unusedScan.querySelector(".codicon");
  scanIcon.className = "codicon " + (state.scanning ? "codicon-loading codicon-modifier-spin" : state.scanned ? "codicon-refresh" : "codicon-search");
  unusedScan.querySelector(".tool-label").textContent = state.scanning ? "Scanning\u2026" : state.scanned ? "Rescan" : "Find unused definitions";
  unusedScan.disabled = state.scanning;
  unusedScan.title = state.scanned
    ? "Scan the project again. Results are a static estimate from the Python language server."
    : "Ask the Python language server which definitions have no references. This is a static estimate.";
  unusedToggle.disabled = !state.scanned;
  unusedToggle.setAttribute("aria-pressed", state.filtering ? "true" : "false");
  unusedToggle.querySelector(".codicon").className = "codicon " + (state.filtering ? "codicon-eye-closed" : "codicon-eye");
  unusedToggle.title = !state.scanned
    ? "Run Find unused definitions first."
    : state.filtering ? "Show every definition again." : "Show only definitions with no references.";
  const badge = document.getElementById("unused-count");
  badge.hidden = !state.scanned;
  badge.textContent = String(state.count);
}
function revealRow(row) {
  const line = row.firstElementChild instanceof HTMLElement ? row.firstElementChild : row;
  const item = line.getBoundingClientRect();
  const view = tree.getBoundingClientRect();
  if (item.bottom <= item.top || view.bottom <= view.top) return;
  if (item.top < view.top) tree.scrollTop -= view.top - item.top;
  else if (item.bottom > view.bottom) tree.scrollTop += item.bottom - view.bottom;
}
function paint(message) {
  if (message && message.type === "tour") {
    const pages = document.getElementById("pages");
    if (pages) {
      pages.classList.toggle("tour-dim", !!message.dim);
      pages.inert = !!message.dim;
    }
    return;
  }
  if (!message || message.type !== "render" || !sections.includes(message.section)) return;
  if (typeof message.html !== "string") return;
  const webviewFocused = document.hasFocus();
  const active = document.activeElement;
  const segmentFocused = webviewFocused && segments.contains(active);
  const treeFocused = webviewFocused && tree.contains(active);
  const scroll = tree.scrollTop;
  const scrollLeft = tree.scrollLeft;
  const reveal = message.reveal === true;
  for (const tab of segments.querySelectorAll("[data-section]")) {
    const selected = tab.getAttribute("data-section") === message.section;
    tab.setAttribute("aria-selected", selected ? "true" : "false");
    tab.tabIndex = selected ? 0 : -1;
  }
  if (segmentFocused) {
    const selectedTab = segments.querySelector("[aria-selected='true']");
    if (selectedTab instanceof HTMLElement) selectedTab.focus({ preventScroll: true });
  }
  tree.setAttribute("aria-label", labels[message.section]);
  paintUnused(message.section === "pages" ? message.unused : undefined);
  paintPresence(message.presence);
  tree.innerHTML = message.html;
  observeDescriptions();
  const focusable = tree.querySelector("[role='treeitem'][tabindex='0']");
  tree.tabIndex = focusable ? -1 : 0;
  if (treeFocused) {
    if (focusable instanceof HTMLElement) focusable.focus({ preventScroll: true });
    else tree.focus({ preventScroll: true });
  }
  tree.scrollTop = scroll;
  tree.scrollLeft = scrollLeft;
  if (reveal && treeFocused && focusable instanceof HTMLElement) revealRow(focusable);
}
window.addEventListener("message", (event) => paint(event.data));
segments.addEventListener("click", (event) => {
  const tab = event.target instanceof Element ? event.target.closest("[data-section]") : null;
  const section = tab && tab.getAttribute("data-section");
  if (sections.includes(section)) vscodeApi.postMessage({ type: "select", section });
});
segments.addEventListener("keydown", (event) => {
  if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
  event.preventDefault();
  vscodeApi.postMessage({ type: "segmentKey", key: event.key });
});
tree.addEventListener("click", (event) => {
  const target = event.target;
  if (!(target instanceof Element)) return;
  const row = target.closest("[role='treeitem']");
  const id = row && row.getAttribute("data-id");
  if (!id) return;
  const action = target.closest("[data-action]");
  if (action) {
    const name = action.getAttribute("data-action");
    if (actions.includes(name)) vscodeApi.postMessage({ type: "action", action: name, id });
    return;
  }
  if (target.closest("[data-twist]")) {
    vscodeApi.postMessage({ type: "toggle", id });
    return;
  }
  vscodeApi.postMessage({ type: "open", id });
});
tree.addEventListener("keydown", (event) => {
  if (event.altKey || event.ctrlKey || event.metaKey) return;
  const target = event.target;
  if (event.key === "F2" && target instanceof Element) {
    const row = target.closest("[role='treeitem']");
    const actions = row ? Array.from(row.querySelectorAll("[data-action]")) : [];
    if (actions?.length) {
      event.preventDefault();
      for (const action of actions) action.tabIndex = 0;
      actions[0].focus();
    }
    return;
  }
  if (event.key === "Escape" && target instanceof Element && target.closest("[data-action]")) {
    event.preventDefault();
    target.closest("[role='treeitem']")?.focus();
    return;
  }
  if (target instanceof Element && target.closest("[data-action]") && (event.key === "Enter" || event.key === " ")) return;
  if (!named.has(event.key) && event.key.length !== 1) return;
  event.preventDefault();
  vscodeApi.postMessage({ type: "key", key: event.key });
});
vscodeApi.postMessage({ type: "ready" });
`;

/** The Pages & Flows part of the sidebar: its tabs, the unused-definition tools and the tree. */
export function navigationMarkup(options: {
  section: NavigationSection;
  treeHtml: string;
}): string {
  const tabs = SECTIONS.map((section) => {
    const selected = section === options.section;
    return (
      `<button type="button" role="tab" data-section="${section}" ` +
      `aria-selected="${selected ? "true" : "false"}" aria-controls="tree" ` +
      `tabindex="${selected ? "0" : "-1"}">` +
      `<span class="codicon codicon-${section === "pages" ? "list-tree" : "run-all"} tab-icon" aria-hidden="true"></span>` +
      `<span class="tab-label">${SECTION_LABEL[section]}</span></button>`
    );
  }).join("");
  return (
    `<div id="navigation"><div id="segments" role="tablist" aria-label="Page Tree and Flows">${tabs}</div>\n` +
    `<div id="tree-tools" role="toolbar" aria-label="Page Tree and Flows tools"><button id="presence-check" type="button" class="tool" aria-pressed="false"><span class="codicon codicon-pass" aria-hidden="true"></span><span class="tool-label">Check open pages</span></button><button id="presence-filter" type="button" class="tool" aria-pressed="false" hidden><span class="codicon codicon-filter" aria-hidden="true"></span><span class="tool-label">Show only open</span></button><button id="unused-scan" type="button" class="tool" hidden><span class="codicon codicon-search" aria-hidden="true"></span><span class="tool-label">Find unused definitions</span></button><button id="unused-toggle" type="button" class="tool" aria-pressed="false" disabled hidden><span class="codicon codicon-eye" aria-hidden="true"></span><span class="tool-label">Show unused</span><span id="unused-count" class="badge" hidden></span></button><button id="results-clear" type="button" class="tool" title="Forget the saved Check exists, Highlight and Check open pages results shown in the editor and tree. They are otherwise kept until the window reloads."><span class="codicon codicon-clear-all" aria-hidden="true"></span><span class="tool-label">Clear results</span></button></div>\n` +
    `<div id="tree" role="tree" aria-label="${SECTION_LABEL[options.section]}" tabindex="0">${options.treeHtml}</div></div>` +
    CAPTURE_PREVIEW_MARKUP
  );
}
