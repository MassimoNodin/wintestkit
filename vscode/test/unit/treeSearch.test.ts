import { describe, expect, it } from "vitest";
import { NavigationSession, parseNavigationMessage, reduceNavigation, searchTree } from "../../src/views/navigationModel";
import { renderBody, navigationMarkup } from "../../src/views/navigationDocument";
import type { NavNode } from "../../src/views/navigationModel";

const leaf = (id: string): NavNode => ({ id, label: id, description: "", tooltip: "", icon: "file", context: {}, actions: [], children: [] });
const tree: NavNode[] = [{ ...leaf("parent"), children: [{ ...leaf("A.b"), children: [leaf("kept")] }, leaf("other"), leaf("(x"), leaf("[")] }];

describe("tree search", () => {
  it("keeps matching subtrees, filters siblings, and treats punctuation literally", () => {
    for (const query of [" a.B ", "(x", "["]) {
      const result = searchTree(tree, query);
      expect(result.nodes[0].children).toHaveLength(1);
      expect(result.revealed.has("parent")).toBe(true);
    }
    expect(searchTree(tree, "a.b").nodes[0].children[0].children[0].id).toBe("kept");
    expect(searchTree(tree, "axb").nodes).toEqual([]);
    expect(searchTree(tree, "parent").nodes).toEqual(tree);
  });
  it("reveals ancestors without saving them and remembers collapse until the query changes", () => {
    const session = new NavigationSession("pages");
    session.setSearch("a.b");
    let filtered = searchTree(tree, session.search.pages).nodes;
    expect(session.effectiveExpanded(filtered).has("parent")).toBe(true);
    expect(session.expanded.pages.size).toBe(0);
    session.toggle("parent", filtered);
    expect(session.effectiveExpanded(filtered).has("parent")).toBe(false);
    session.setSearch("[");
    filtered = searchTree(tree, session.search.pages).nodes;
    expect(session.effectiveExpanded(filtered).has("parent")).toBe(true);
    session.key("Home", filtered, 0);
    session.key("ArrowDown", filtered, 1);
    expect(session.focus.pages).toBe("[");
    session.setSearch("");
    expect(session.effectiveExpanded(tree).has("parent")).toBe(false);
    expect(reduceNavigation(session, tree, { type: "search", query: "  " }, 2)).toBeUndefined();
  });
  it("highlights original text safely and validates messages", () => {
    const node = leaf("İ<&abc>");
    const html = renderBody({ nodes: [node], expanded: new Set(), query: "<&A" });
    expect(html).toContain('İ<span class="match">&lt;&amp;a</span>bc&gt;');
    expect(parseNavigationMessage({ type: "search", query: 2 })).toBeUndefined();
    expect(parseNavigationMessage({ type: "search", query: "a".repeat(201) })).toBeUndefined();
    expect(navigationMarkup({ section: "flows", treeHtml: "", search: 'a"&' })).toContain('value="a&quot;&amp;"');
  });
});
