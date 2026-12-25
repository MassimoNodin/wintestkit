import * as path from "node:path";
import type { DiscoveryResult, LocatorData, Range } from "../protocol/generated";
import { describeLocator, describeWindow } from "../editor/lensModel";
import { groupByFolder } from "./folderGroups";

export interface ElementNode {
  id: string;
  label: string;
  description: string;
  kind:
    | "project"
    | "page"
    | "window"
    | "element"
    | "elements"
    | "file"
    | "flow"
    | "folder";
  icon: string;
  children: ElementNode[];
  file?: string;
  range?: Range;
  qualname?: string;
  page?: string;
  elementId?: string;
  tooltip?: string;
  /** The values in its locator, such as its AutomationId, which the search also finds it by. */
  search?: string[];
  runnable?: boolean;
  /** A component row under the page that mounts it, rather than the component's own row. */
  mounted?: boolean;
  /** The page a flow starts on, when discovery could read it from the flow's code. */
  startPage?: { file: string; page: string; name: string };
}

/** The texts a locator looks for, without the names of the properties. */
function locatorValues(locator: LocatorData): string[] {
  const { automationId, name, className, where, window, within, has, anyOf } = locator;
  const values = [automationId, name, className, ...Object.values(where ?? {})].flatMap((value) =>
    typeof value === "string" ? [value]
      : typeof value !== "object" ? []
        : ["asText" in value ? value.asText : value.regex]);
  if (window)
    values.push(...locatorValues({ automationId: window.automationId, name: window.title, className: window.className, where: window.where }));
  return [...values, ...[within, has, ...(anyOf ?? [])].flatMap((inner) => (inner ? locatorValues(inner) : []))];
}

export function buildTree(discoveries: DiscoveryResult[]): ElementNode[] {
  return discoveries.flatMap<ElementNode>((discovery) => {
    const pages = [...discovery.pages]
      .sort((first, second) => first.name.localeCompare(second.name))
      .map((page) => {
        const ordered = [...page.elements].sort(
          (first, second) =>
            Number(second.kind === "window") -
              Number(first.kind === "window") ||
            first.range.start.line - second.range.start.line,
        );
        const elements = new Map(
          ordered.map((element) => {
            // Typed elements (ComboBox, a custom DatePicker, ...) show their type; the generic
            // Element and Elements need no label.
            const typed =
              element.kind !== "window" &&
              element.elementType !== undefined &&
              element.elementType !== "Element" &&
              element.elementType !== "Elements"
                ? element.elementType
                : undefined;
            const locatorText =
              element.kind === "window"
                ? describeWindow(element.locator.window ?? {})
                : describeLocator({
                    ...element.locator,
                    within: undefined,
                    window: undefined,
                  });
            const description = typed
              ? `${typed} · ${locatorText}`.trimEnd()
              : locatorText;
            const node: ElementNode = {
              id: discovery.root + "|" + element.id,
              elementId: element.id,
              label: element.name,
              description,
              kind: element.kind,
              icon:
                element.kind === "window"
                  ? "window"
                  : element.kind === "elements"
                    ? "list-flat"
                    : "symbol-field",
              children: [],
              file: page.file,
              qualname: element.qualname,
              page: page.qualname,
              range: element.nameRange,
              // A parent with a row of its own, and the page's window, are found by their own row.
              search: locatorValues({
                ...element.locator,
                ...(element.withinName ? { within: undefined } : {}),
                ...(element.kind === "window" ? {} : { window: undefined }),
              }),
              tooltip:
                (typed ? typed + ": " : "") +
                (element.kind === "window"
                  ? description
                  : describeLocator(element.locator, element.elementType)) +
                "\n" +
                page.file +
                ":" +
                (element.nameRange.start.line + 1),
            };
            return [element.name, node] as const;
          }),
        );
        const named = new Map([...ordered].reverse().map((element) => [element.name, element]));
        const children: ElementNode[] = [];
        for (const element of ordered) {
          const node = elements.get(element.name)!;
          let ancestor = element;
          const seen = new Set([element.name]);
          let cyclic = false;
          while (ancestor.withinName) {
            if (seen.has(ancestor.withinName)) {
              cyclic = true;
              break;
            }
            seen.add(ancestor.withinName);
            const parent = named.get(ancestor.withinName);
            if (!parent) break;
            ancestor = parent;
          }
          const parent =
            element.kind !== "window" && !cyclic && element.withinName
              ? elements.get(element.withinName)
              : undefined;
          if (parent) parent.children.push(node);
          else children.push(node);
        }
        return {
          id: discovery.root + "|" + page.id,
          label: page.name,
          description: path.relative(discovery.root, page.file),
          kind: "page" as const,
          icon: "symbol-class",
          children,
          file: page.file,
          range: page.nameRange,
          page: page.qualname,
        };
      });
    const entries = new Map(discovery.pages.map((page) => [page.id, page]));
    const templates = new Map(pages.map((page) => [page.id, page]));
    const childIds = new Set(
      discovery.pages.flatMap((page) =>
        (page.children ?? []).map((child) => child.pageId),
      ),
    );
    const represented = new Set<string>();
    const copyElements = (nodes: ElementNode[], instanceId: string): ElementNode[] =>
      nodes.map((node) => ({
        ...node,
        id: instanceId + "|" + node.id,
        children: copyElements(node.children, instanceId),
      }));
    const expandPage = (
      pageId: string,
      instanceId: string,
      ancestors: ReadonlySet<string>,
      memberName?: string,
    ): ElementNode => {
      const entry = entries.get(pageId)!;
      const template = templates.get(discovery.root + "|" + pageId)!;
      represented.add(pageId);
      const lineage = new Set([...ancestors, pageId]);
      const children = instanceId === template.id
        ? [...template.children]
        : copyElements(template.children, instanceId);
      for (const child of entry.children ?? []) {
        if (!entries.has(child.pageId) || lineage.has(child.pageId)) continue;
        children.push(expandPage(
          child.pageId,
          instanceId + "|" + JSON.stringify([child.name, child.pageId]),
          lineage,
          child.name,
        ));
      }
      return {
        ...template,
        id: instanceId,
        label: memberName ? memberName + ": " + entry.name : template.label,
        children,
        ...(memberName ? { mounted: true } : {}),
      };
    };
    const roots = pages
      .filter((page) => !childIds.has(page.id.slice(discovery.root.length + 1)))
      .map((page) => expandPage(
        page.id.slice(discovery.root.length + 1), page.id, new Set(),
      ));
    for (const page of pages) {
      const pageId = page.id.slice(discovery.root.length + 1);
      if (!represented.has(pageId))
        roots.push(expandPage(pageId, page.id, new Set()));
    }
    const grouped = groupByFolder(roots, discovery.root, discovery.root, { one: "page", many: "pages" });
    return discoveries.length > 1
      ? [
          {
            id: discovery.root,
            label: path.basename(discovery.root),
            description: discovery.root,
            kind: "project" as const,
            icon: "root-folder",
            children: grouped,
          },
        ]
      : grouped;
  });
}
