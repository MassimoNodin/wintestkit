/**
 * What the Page Tree, Flows and the Spy's object tree share: the names of a row's parents light up
 * while the row is pointed at or selected, and the parents of the first row in view stay at the top
 * while the tree scrolls: up to three in the Page Tree and Flows, only the process in the Spy. It only reads the rows, so each tree keeps drawing them its own way.
 */
(function () {
  "use strict";
  const PARENT_HEIGHT = 24;
  // The Spy's list items hold a row and a list; an item of the Page Tree or Flows holds a line and a group.
  const spy = document.getElementById("tree-region");
  const tree = document.getElementById("tree");
  if (!tree) return;
  const scroller = spy || tree;
  const kind = spy
    ? { item: "li", row: ".node", group: "ul", selected: '.node[aria-selected="true"]', extras: ".metadata, .session-count", most: 1 }
    : { item: ".item", row: ".line", group: ".group", selected: '.item[aria-selected="true"] > .line', extras: ".actions, .presence, .checked", most: 3 };
  const rowOf = (item) => item.querySelector(":scope > " + kind.row);
  const parentOf = (item) => {
    const parent = item.parentElement?.closest(kind.item);
    return parent && tree.contains(parent) ? parent : undefined;
  };
  // A wrapper that shares the row of what it holds has no row of its own on screen.
  const shown = (row) => !!row && row.getClientRects().length > 0;

  let lit = [];
  const light = (row) => {
    for (const other of lit) other.classList.remove("on-path");
    lit = [];
    for (let item = row?.closest(kind.item); item && tree.contains(item); item = parentOf(item)) {
      const own = rowOf(item);
      if (own) lit.push(own);
    }
    for (const own of lit) own.classList.add("on-path");
  };
  let pointed;
  const lightCurrent = () => {
    if (!pointed?.isConnected) pointed = undefined;
    light(pointed || tree.querySelector(kind.selected));
  };
  tree.addEventListener("mouseover", (event) => {
    const row = event.target instanceof Element ? event.target.closest(kind.row) : null;
    if (!row || row === pointed || parents.contains(row)) return;
    pointed = row;
    lightCurrent();
  });
  tree.addEventListener("mouseleave", () => {
    pointed = undefined;
    lightCurrent();
  });

  // A copy for the eyes only: the rows themselves stay in the tree for the keyboard and screen readers.
  const parents = document.createElement("div");
  parents.className = "parent-rows";
  parents.setAttribute("aria-hidden", "true");
  let pinned = [];
  /** The first item with a row that ends below `edge`. */
  const itemAt = (edge) => {
    let list = tree;
    for (;;) {
      const item = [...list.children].find((child) => child.matches(kind.item) && child.getBoundingClientRect().bottom > edge);
      if (!item) return undefined;
      const row = rowOf(item);
      if (shown(row) && row.getBoundingClientRect().bottom > edge) return item;
      const group = item.querySelector(":scope > " + kind.group);
      if (!group) return undefined;
      list = group;
    }
  };
  // A short panel keeps most of its height for the rows themselves.
  const room = () => Math.min(kind.most, Math.floor((scroller.clientHeight * 0.4) / PARENT_HEIGHT));
  const parentsInView = () => {
    if (scroller.scrollTop <= 0) return [];
    const top = scroller.getBoundingClientRect().top;
    // Each parent kept covers more rows, so the first row in view changes with their number: keep the most that are
    // all parents of the row right below them. Where one page ends and the next begins, that can be fewer.
    for (let count = room(); count > 0; count--) {
      const edge = top + count * PARENT_HEIGHT;
      const covered = [];
      let item = itemAt(edge + 4);
      while (item && (item = parentOf(item))) {
        const row = rowOf(item);
        if (shown(row) && row.getBoundingClientRect().top < edge) covered.unshift(item);
      }
      // The Spy keeps the outermost one, the process; the others keep the nearest.
      if (covered.length >= count) return (spy ? covered : covered.slice(-kind.most)).slice(0, count);
    }
    return [];
  };
  const keepParents = () => {
    const list = parentsInView();
    if (!list.length) {
      pinned = [];
      parents.remove();
      return;
    }
    const left = scroller.getBoundingClientRect().left;
    const changed = list.length !== pinned.length || list.some((item, at) => item !== pinned[at]) || !parents.isConnected;
    if (changed) {
      parents.replaceChildren(...list.map((item) => {
        const copy = rowOf(item).cloneNode(true);
        for (const element of [copy, ...copy.querySelectorAll("*")])
          for (const name of ["id", "role", "tabindex", "aria-label", "aria-level", "aria-selected", "data-node-id"]) element.removeAttribute(name);
        for (const button of copy.querySelectorAll("button")) button.tabIndex = -1;
        copy.querySelectorAll(kind.extras).forEach((element) => element.remove());
        copy.classList.remove("selected", "on-path");
        copy.classList.add("parent-row");
        return copy;
      }));
      pinned = list;
      if (!parents.isConnected) scroller.prepend(parents);
    }
    // A sticky row stops at the padding; the parents cover it too, or rows would show beside them.
    const padding = getComputedStyle(scroller);
    // Margins and not a transform, which would leave room at the right and show a sideways scroll bar.
    const pixels = (value) => parseFloat(value) || 0;
    parents.style.top = -pixels(padding.paddingTop) + "px";
    parents.style.left = parents.style.marginLeft = -pixels(padding.paddingLeft) + "px";
    parents.style.marginRight = -pixels(padding.paddingRight) + "px";
    parents.style.width = scroller.clientWidth + "px";
    list.forEach((item, at) => { parents.children[at].style.paddingLeft = Math.max(0, rowOf(item).getBoundingClientRect().left - left) + "px"; });
  };
  // Choosing a parent goes back to it; it isn't selected, so nothing else changes.
  parents.addEventListener("click", (event) => {
    event.stopPropagation();
    const copy = event.target instanceof Element ? event.target.closest(".parent-row") : null;
    const at = [...parents.children].indexOf(copy);
    if (at < 0) return;
    scroller.scrollTop += rowOf(pinned[at]).getBoundingClientRect().top - scroller.getBoundingClientRect().top - at * PARENT_HEIGHT;
  });
  parents.addEventListener("dblclick", (event) => event.stopPropagation());

  const fit = () => {
    // Rows brought into view by the keyboard or a pick stop below the parents, not under them.
    scroller.style.scrollPaddingTop = room() * PARENT_HEIGHT + "px";
    keepParents();
  };
  scroller.addEventListener("scroll", keepParents, { passive: true });
  if (typeof ResizeObserver === "function") new ResizeObserver(fit).observe(scroller);
  new MutationObserver((records) => {
    if (records.every((record) => parents.contains(record.target) || [...record.addedNodes, ...record.removedNodes].includes(parents))) return;
    lightCurrent();
    pinned = [];
    keepParents();
  }).observe(tree, { childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ["aria-selected", "aria-expanded", "hidden"] });
  fit();
  lightCurrent();
})();
