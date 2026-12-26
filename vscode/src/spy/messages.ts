import { ACTIONS, type ErrorAction } from "../errorActionIds";
import type {
  DefinitionError,
  DefinitionMatch,
  InspectActionsResult,
  InspectPageBoxesNotification,
  InspectPropertiesResult,
  NodeCoverage,
  NodeInfo,
  ParentBox,
  SearchMatch,
  Suggestion,
} from "../protocol/generated";
import type { InspectorUse } from "../inspectorUse";
import type { TourView } from "../setup/tour";
import { MAX_SEARCH_TEXT } from "./appSearch";
import { isBasicKey } from "./basicProperties";
import { MAX_PREVIEW_DATA_URL, type PreviewImages } from "./objectPreviews";
import { parseSelectionPath, type PathSegment } from "./selectionPath";

/** The tree pane's width is kept between this many pixels, inclusive; the panel clamps it to the window. */
export const MIN_TREE_WIDTH = 100;
export const MAX_TREE_WIDTH = 10000;

export const SPY_TOUR_ACTIONS = ["back", "next", "close", "disable", "skip", "finish"] as const;

export type ManagedRequest =
  | { type: "managedInvoke" | "managedIndexRead"; memberKey: string; arguments: { kind: string; text: string }[] }
  | { type: "managedAttach" | "managedDetach" | "managedRefresh" | "managedReadRemaining" }
  | { type: "managedRead" | "managedExpand"; memberKey: string; scope?: string }
  | { type: "managedLoadMore"; group: string }
  | { type: "managedMethods"; action: "activate" | "deactivate" | "retry" | "more" }
  | { type: "managedReadVisible"; memberKeys: string[]; scopes?: string[] }
  | { type: "managedCopy"; kind: "value" | "locator" | "export"; memberKey?: string; scope?: string };

/** The groups of the selected object that fold from their headings. */
export const DISCLOSURES = ["definitions", "locator"] as const;
export type Disclosure = (typeof DISCLOSURES)[number];

export type LiveActArguments = Record<string, string | number | boolean>;

export type SpyRequest =
  | { type: "errorAction"; action: ErrorAction; failureId: string }
  /** The user opened or folded a group of the selected object `nodeId`. */
  | { type: "disclosure"; nodeId: string; name: Disclosure; open: boolean }
  | ManagedRequest
  | { type: "helperRead"; name: string; arguments: number[] }
  /** The Methods tab wants to list what the user can do with the selected object `nodeId`. */
  | { type: "liveActions"; nodeId: string }
  /** Performs an action on the selected object `nodeId`; the answer carries the same `id`. */
  | { type: "liveAct"; id: number; nodeId: string; action: string; arguments: LiveActArguments }
  /** Picks the object that the selected object `nodeId` is dragged onto; the selection stays. */
  | { type: "pickDropTarget"; nodeId: string }
  | { type: "showProperties" | "openSpy" | "propertiesReady" | "upgradePackage" | "selectionRemoved" | "retryPreview" | "resetBasicProperties" | "openInspectorSettings" }
  | { type: "expandedPaths"; paths: PathSegment[][] }
  | { type: "refreshChildren"; nodeId: string; revision: number }
  | { type: "refreshCounts"; added: number; removed: number; kept: number; redrawn: number }
  | { type: "treeAttach"; nodeId: string }
  | { type: "treeMore"; nodeId: string; pageToken: string }
  | { type: "tour"; action: (typeof SPY_TOUR_ACTIONS)[number] }
  /** From an app that runs as administrator; `name` when it isn't the tested one. */
  | { type: "restartAsAdministrator"; name?: string }
  | {
      type: "pick" | "stopPick" | "refresh" | "chooseApp" | "startApp";
    }
  /** Adds the suggested locator to a page; `nodeId` and `code` name the selection and suggestion the user saw, so a stale request is refused. */
  | { type: "addToPage"; nodeId: string; code: string }
  | {
      type: "ready";
      showOtherApps?: boolean;
    }
  | {
      type: "showOtherApps" | "showTemplateParts" | "showParentBoxes" | "showPageBoxes";
      enabled: boolean;
    }
  /** `color` is #rrggbb. */
  | { type: "pageBoxesColor"; color: string }
  | {
      type: "expand" | "highlight";
      nodeId: string;
    }
  /** The mouse is over the row of an outlined object, or left it (without `nodeId`). */
  | { type: "hoverParentBox"; nodeId?: string }
  /** `path` is the route from a root window, so the selection can be found again after a reload. */
  | { type: "select"; nodeId: string; path?: PathSegment[] }
  | { type: "copy"; text: string }
  /** Searches the app for objects, also those the tree hasn't loaded; `processId` is the app that the selected row belongs to. */
  | { type: "searchApp"; text: string; processId?: number }
  /** Shows an object that the last search found in the tree. */
  | { type: "openFound"; nodeId: string }
  | { type: "generateLocator"; nodeId: string }
  /** Adds a row to the Basic view or removes it; `key` is "<group>/<row name>". */
  | { type: "basicProperty"; key: string; pinned: boolean }
  /** The width the user gave the Objects pane; null forgets it and returns to the default split. */
  | { type: "treeWidth"; width: number | null }
  | { type: "openPreview"; view: "element" | "window"; dataUrl: string }
  /** `index` is the match's place in the last `definitions` message (ids repeat across mounts); `target` opens the mount keyword instead of the shared member. */
  | { type: "openDefinition"; id: string; index?: number; target?: "override" | "windowOverride" };
export type SpyResponse =
  | { type: "managedReadComplete" }
  /** An Add to page is running; Add stays off in both views until it ends. */
  | { type: "addingToPage"; busy: boolean }
  /** A group the user opened or folded in the other view, for the selected object `nodeId`. */
  | { type: "disclosure"; nodeId: string; name: Disclosure; open: boolean }
  | { type: "helperReadResult"; nodeId: string; name: string; value?: string | boolean | null; error?: string }
  /** What the user can do with the selected object, or the reason nothing is listed. */
  | { type: "liveActions"; nodeId: string; actions?: InspectActionsResult; reason?: string }
  /** How the action asked for with `id` went; `duration` is in seconds. */
  | { type: "liveActResult"; id: number; status: "passed" | "failed"; duration?: number; message?: string }
  /** The pick of an object to drop `nodeId` on started or ended: with the object, or the reason it can't be used. */
  | { type: "dropTarget"; nodeId: string; picking: boolean; node?: NodeInfo; reason?: string }
  /** WinTestKit is too old for Spy: why, and the button that upgrades it (busy while an install runs). */
  | { type: "compatibilityBlocked"; message: string; label: string; busy: boolean }
  /** An install of WinTestKit started or ended, so the upgrade button shows "Installing…" only while one runs. */
  | { type: "packageInstalling"; busy: boolean }
  /** Whether the Properties view is visible and ready, so it shows the selected object instead of Spy. */
  | { type: "propertiesVisibility"; visible: boolean }
  /** Open Properties could not reveal the view; Spy keeps showing the selected object. */
  | { type: "propertiesOpenFailed" }
  | { type: "pickedObjectGone"; nodeId: string }
  | { type: "selectionCleared" }
  | { type: "selectionPending"; nodeId: string; keep?: boolean; previousNodeId?: string }
  | { type: "wpfDetails"; nodeId: string; missing: boolean; blocked?: { code: string; hint: string; actions?: string[]; actionLabels?: Record<string, string>; failureId?: string } }
  | { type: "objectPreview"; nodeId: string; preview?: PreviewImages; reason?: string }
  | { type: "selectionRestored"; nodeId: string }
  | { type: "enumerationIncomplete"; message: string; nodeId?: string }
  | { type: "rootIcons"; icons: Record<string, string>; shield?: string }
  | { type: "openBlocked"; processId: number }
  /** The guided tour is showing: dull the panel, and light Pick element when it is the subject. */
  | { type: "tour"; dim: boolean; spyLit: boolean; tutorial?: TourView }
  | {
      type: "progress";
      taskId: number;
      title: string;
      phase: string;
      completed: number;
      total: number;
      done: boolean;
      target: "tree" | "details";
      failed: boolean;
      nodeId?: string;
    }
  | {
      type: "state";
      picking: boolean;
      appRunning: boolean;
      targetName: string;
      /** The selected application's name and processes: its root windows are marked in the tree. */
      appName?: string;
      appPids?: number[];
      /** Processes of the app's companions (app.companions): their windows belong to the selected app. */
      companionPids?: number[];
      /** The project says how to start the app, so the tree can offer it while the app is closed. */
      appLaunchable?: boolean;
      hasProject: boolean;
      showOtherApps: boolean;
      /** The full visual tree is shown, template parts included; labels read in it cannot be pasted into code. */
      showTemplateParts?: boolean;
      /** The selected object and its parents are outlined in the application while this is on. */
      showParentBoxes?: boolean;
      /** The elements that the open page defines are outlined in the application while this is on. */
      showPageBoxes?: boolean;
      pageBoxesColor?: string;
      /** What `pageBoxes` said last. */
      pageBoxes?: InspectPageBoxesNotification;
      /** The rows of the Basic view, as group-qualified keys (a user setting), and the list Reset restores. */
      basicProperties?: string[];
      basicDefaults?: string[];
      /** The Objects pane width stored for this workspace, in pixels. */
      treeWidth?: number;
      showRefreshCounts?: boolean;
    }
  /** By process id: how many WinTestKit windows, test runs and MCP servers are inspecting it. Processes without any are left out. */
  | { type: "inspectorUse"; processes: Record<string, InspectorUse> }
  | { type: "roots"; nodes: NodeInfo[]; keep?: boolean }
  | { type: "rootsDiff"; nodes: NodeInfo[]; revision: number; refresh?: boolean }
  | { type: "childrenDiff"; nodeId: string; nodes: NodeInfo[]; revision: number; nextPageToken?: string; blocked?: { code: string; hint: string; actions?: string[]; actionLabels?: Record<string, string>; failureId?: string } }
  | { type: "children"; nodeId: string; nodes: NodeInfo[]; expanded?: boolean; append?: boolean; nextPageToken?: string; blocked?: { code: string; hint: string; actions?: string[]; actionLabels?: Record<string, string>; failureId?: string } }
  | {
      type: "selected";
      nodeId: string;
      properties: InspectPropertiesResult;
      suggestion?: Suggestion;
      treeNodeId?: string;
      revealNote?: string;
    }
  /** What a search of the app found for `text`, or the reason that nothing was searched. */
  | { type: "searchResults"; text: string; matches: SearchMatch[]; complete: boolean; reason?: string }
  | { type: "suggestionLoading"; nodeId: string }
  | { type: "suggestion"; nodeId: string; suggestion: Suggestion }
  | { type: "suggestionUnavailable"; nodeId: string; reason: string }
  | {
      type: "definitions";
      nodeId: string;
      state: "loading" | "ready" | "unavailable";
      definitions?: DefinitionMatch[];
      errors?: DefinitionError[];
      pageCount?: number;
      appRunning?: boolean;
      /** Definitions the server hasn't checked yet. */
      pending?: number;
      /** The rest are still being checked; another message follows. */
      checking?: boolean;
      reason?: string;
    }
  | {
      // Nodes in ``nodeIds`` are settled: those missing from ``covered`` are not defined anywhere.
      type: "coverage";
      nodeIds: string[];
      covered: Record<string, NodeCoverage>;
    }
  | {
      type: "allProperties";
      nodeId: string;
      properties: InspectPropertiesResult;
    }
  | { type: "propertiesLoading"; nodeId: string; loading: boolean }
  /** The boxes on screen while Show parent boxes is on: the tree marks their objects. Empty when there are none. */
  | { type: "parentBoxes"; boxes: ParentBox[] }
  /** The open pages that Show page boxes outlines. Absent while it is off, hidden or still looking. */
  | { type: "pageBoxes"; pageBoxes?: InspectPageBoxesNotification }
  | { type: "hover"; node: NodeInfo }
  | {
      type: "picked";
      node: NodeInfo;
      suggestion?: Suggestion;
      ancestors: NodeInfo[];
    }
  | { type: "error"; message: string; failure?: { title: string; nextStep: string; actions: string[]; actionLabels: Record<string, string>; failureId: string } };

export function parseSpyRequest(value: unknown): SpyRequest | undefined {
  if (!value || typeof value !== "object") return;
  const message = value as Record<string, unknown>;
  if (message.type === "errorAction" && Object.keys(message).length === 3 && typeof message.action === "string" && ACTIONS.includes(message.action as ErrorAction) && typeof message.failureId === "string" && message.failureId.length > 0 && message.failureId.length <= 512) return { type: "errorAction", action: message.action as ErrorAction, failureId: message.failureId };
  if (message.type === "refreshChildren" && typeof message.nodeId === "string" && message.nodeId.length > 0 && message.nodeId.length <= 512 && Number.isSafeInteger(message.revision)) return { type: "refreshChildren", nodeId: message.nodeId, revision: message.revision as number };
  if (message.type === "refreshCounts" && [message.added, message.removed, message.kept, message.redrawn].every((n) => Number.isSafeInteger(n) && (n as number) >= 0)) return { type: "refreshCounts", added: message.added as number, removed: message.removed as number, kept: message.kept as number, redrawn: message.redrawn as number };
  if (message.type === "expandedPaths" && Array.isArray(message.paths) && message.paths.length <= 200) {
    const paths = message.paths.map(parseSelectionPath);
    if (paths.every((path): path is PathSegment[] => !!path)) return { type: "expandedPaths", paths };
    return;
  }
  if ((message.type === "treeAttach" || message.type === "treeMore") && typeof message.nodeId === "string" && message.nodeId.length > 0 && message.nodeId.length <= 512) {
    if (message.type === "treeAttach") return { type: "treeAttach", nodeId: message.nodeId };
    if (typeof message.pageToken === "string" && message.pageToken.length > 0 && message.pageToken.length <= 128) return { type: "treeMore", nodeId: message.nodeId, pageToken: message.pageToken };
  }
  if (message.type === "helperRead" && Object.keys(message).length === 3 && typeof message.name === "string" && /^[A-Za-z][A-Za-z0-9]*$/.test(message.name) && message.name.length <= 128 && Array.isArray(message.arguments) && message.arguments.length <= 16 && message.arguments.every((n) => Number.isSafeInteger(n) && n >= -2147483648 && n <= 2147483647)) return { type: "helperRead", name: message.name, arguments: message.arguments as number[] };
  if (message.type === "liveActions" || message.type === "liveAct" || message.type === "pickDropTarget") return parseLiveRequest(message);
  if (typeof message.type === "string" && message.type.startsWith("managed")) return parseManagedRequest(message);
  if (message.type === "tour")
    return SPY_TOUR_ACTIONS.includes(message.action as (typeof SPY_TOUR_ACTIONS)[number])
      ? { type: "tour", action: message.action as (typeof SPY_TOUR_ACTIONS)[number] }
      : undefined;
  if (message.type === "showProperties" || message.type === "openSpy" || message.type === "propertiesReady" || message.type === "upgradePackage" || message.type === "selectionRemoved" || message.type === "retryPreview" || message.type === "resetBasicProperties" || message.type === "openInspectorSettings") return { type: message.type };
  if (message.type === "ready")
    return typeof message.showOtherApps === "boolean"
      ? { type: "ready", showOtherApps: message.showOtherApps }
      : { type: "ready" };
  if (message.type === "hoverParentBox")
    return typeof message.nodeId === "string" ? { type: "hoverParentBox", nodeId: message.nodeId } : { type: "hoverParentBox" };
  if (message.type === "showOtherApps" || message.type === "showTemplateParts" || message.type === "showParentBoxes" || message.type === "showPageBoxes")
    return typeof message.enabled === "boolean"
      ? { type: message.type, enabled: message.enabled }
      : undefined;
  if (message.type === "pageBoxesColor")
    return typeof message.color === "string" && /^#[0-9a-f]{6}$/i.test(message.color)
      ? { type: "pageBoxesColor", color: message.color }
      : undefined;
  if (
    ["pick", "stopPick", "refresh", "chooseApp", "startApp"].includes(String(message.type))
  )
    return {
      type: message.type as "pick" | "stopPick" | "refresh" | "chooseApp" | "startApp",
    };
  if (message.type === "restartAsAdministrator")
    return message.name === undefined ? { type: "restartAsAdministrator" }
      : typeof message.name === "string" && message.name && message.name.length <= 260 ? { type: "restartAsAdministrator", name: message.name } : undefined;
  if (message.type === "disclosure")
    return typeof message.nodeId === "string" && message.nodeId.length > 0 && message.nodeId.length <= 512 &&
      DISCLOSURES.includes(message.name as Disclosure) && typeof message.open === "boolean"
      ? { type: "disclosure", nodeId: message.nodeId, name: message.name as Disclosure, open: message.open }
      : undefined;
  if (message.type === "addToPage")
    return typeof message.nodeId === "string" && message.nodeId.length > 0 && message.nodeId.length <= 512 &&
      typeof message.code === "string" && message.code.length > 0 && message.code.length <= 100000
      ? { type: "addToPage", nodeId: message.nodeId, code: message.code }
      : undefined;
  if (message.type === "select" && typeof message.nodeId === "string" && message.nodeId.length <= 512) {
    const path = parseSelectionPath(message.path);
    return path
      ? { type: "select", nodeId: message.nodeId, path }
      : { type: "select", nodeId: message.nodeId };
  }
  if (message.type === "searchApp") {
    const text = typeof message.text === "string" ? message.text.trim() : "";
    if (!text || text.length > MAX_SEARCH_TEXT) return;
    return Number.isSafeInteger(message.processId) ? { type: "searchApp", text, processId: message.processId as number } : { type: "searchApp", text };
  }
  if (
    ["expand", "highlight", "generateLocator", "openFound"].includes(
      String(message.type),
    ) &&
    typeof message.nodeId === "string" &&
    message.nodeId.length <= 512
  )
    return {
      type: message.type as "expand" | "highlight" | "generateLocator" | "openFound",
      nodeId: message.nodeId,
    };
  if (
    message.type === "copy" &&
    typeof message.text === "string" &&
    message.text.length <= 100000
  )
    return { type: "copy", text: message.text };
  if (message.type === "basicProperty" && isBasicKey(message.key) && typeof message.pinned === "boolean")
    return { type: "basicProperty", key: message.key, pinned: message.pinned };
  if (
    message.type === "treeWidth" &&
    (message.width === null ||
      (typeof message.width === "number" && Number.isFinite(message.width) && message.width >= MIN_TREE_WIDTH && message.width <= MAX_TREE_WIDTH))
  )
    return { type: "treeWidth", width: message.width === null ? null : Math.round(message.width as number) };
  if (
    message.type === "openPreview" &&
    (message.view === "element" || message.view === "window") &&
    typeof message.dataUrl === "string" &&
    message.dataUrl.startsWith("data:image/webp;base64,") &&
    message.dataUrl.length <= MAX_PREVIEW_DATA_URL
  )
    return { type: "openPreview", view: message.view, dataUrl: message.dataUrl };
  if (
    message.type === "openDefinition" &&
    typeof message.id === "string" &&
    message.id.length <= 2048 &&
    (message.index === undefined || (Number.isInteger(message.index) && (message.index as number) >= 0 && (message.index as number) < 100_000)) &&
    (message.target === undefined || message.target === "override" || message.target === "windowOverride")
  )
    return {
      type: "openDefinition",
      id: message.id,
      ...(message.index === undefined ? {} : { index: message.index as number }),
      ...(message.target === undefined ? {} : { target: message.target }),
    };
}

function parseLiveRequest(message: Record<string, unknown>): SpyRequest | undefined {
  const { nodeId, id, action } = message, keys = Object.keys(message).length;
  if (typeof nodeId !== "string" || !nodeId || nodeId.length > 512) return;
  if (message.type !== "liveAct") return keys === 2 ? { type: message.type as "liveActions" | "pickDropTarget", nodeId } : undefined;
  if (keys !== 5 || !Number.isSafeInteger(id) || typeof action !== "string" || !/^[a-z_]{1,64}$/.test(action)) return;
  if (!message.arguments || typeof message.arguments !== "object" || Array.isArray(message.arguments)) return;
  const entries = Object.entries(message.arguments);
  const valid = (value: unknown) => typeof value === "boolean" || (typeof value === "number" && Number.isFinite(value)) || (typeof value === "string" && value.length <= 4096);
  if (entries.length > 16 || !entries.every(([name, value]) => /^[A-Za-z]{1,64}$/.test(name) && valid(value))) return;
  return { type: "liveAct", id: id as number, nodeId, action, arguments: Object.fromEntries(entries) as LiveActArguments };
}

/** Managed messages have a closed shape; identities always come from the host. */
export function parseManagedRequest(message: Record<string, unknown>): ManagedRequest | undefined {
  const keys = Object.keys(message);
  const exact = (...allowed: string[]) => keys.length === allowed.length && keys.every((key) => allowed.includes(key));
  const key = (value: unknown): value is string => typeof value === "string" && value.length > 0 && value.length <= 1024;
  if ((message.type === "managedInvoke" || message.type === "managedIndexRead") && exact("type", "memberKey", "arguments") && typeof message.memberKey === "string" && message.memberKey.length > 0 && message.memberKey.length <= 8192 && Array.isArray(message.arguments) && message.arguments.length <= 16 && message.arguments.every((arg) => arg && typeof arg === "object" && !Array.isArray(arg) && Object.keys(arg).length === 2 && typeof arg.kind === "string" && typeof arg.text === "string" && arg.text.length <= 4096)) return { type: message.type, memberKey: message.memberKey, arguments: message.arguments as { kind: string; text: string }[] };
  if ((message.type === "managedAttach" || message.type === "managedDetach" || message.type === "managedRefresh" || message.type === "managedReadRemaining") && exact("type")) return { type: message.type };
  if ((message.type === "managedRead" || message.type === "managedExpand") && (exact("type", "memberKey") || (exact("type", "memberKey", "scope") && key(message.scope))) && key(message.memberKey)) return { type: message.type, memberKey: message.memberKey, ...(typeof message.scope === "string" ? { scope: message.scope } : {}) };
  if (message.type === "managedLoadMore" && exact("type", "group") && key(message.group)) return { type: message.type, group: message.group };
  if (message.type === "managedMethods" && exact("type", "action") && (message.action === "activate" || message.action === "deactivate" || message.action === "retry" || message.action === "more")) return { type: message.type, action: message.action };
  if (message.type === "managedReadVisible" && (exact("type", "memberKeys") || (exact("type", "memberKeys", "scopes") && Array.isArray(message.scopes) && message.scopes.every((scope) => scope === "" || key(scope)))) && Array.isArray(message.memberKeys) && message.memberKeys.length > 0 && message.memberKeys.length <= 32 && message.memberKeys.every(key) && (!Array.isArray(message.scopes) || message.scopes.length === message.memberKeys.length)) return { type: message.type, memberKeys: message.memberKeys, ...(Array.isArray(message.scopes) ? { scopes: message.scopes as string[] } : {}) };
  if (message.type === "managedCopy" && (exact("type", "kind") || (exact("type", "kind", "memberKey") && key(message.memberKey)) || (exact("type", "kind", "memberKey", "scope") && key(message.memberKey) && key(message.scope))) && (message.kind === "value" || message.kind === "locator" || message.kind === "export")) return { type: message.type, kind: message.kind, ...(typeof message.memberKey === "string" ? { memberKey: message.memberKey } : {}), ...(typeof message.scope === "string" ? { scope: message.scope } : {}) };
}
