(() => {
  const vscode = acquireVsCodeApi();
  const element = (id) => document.getElementById(id);
  const propertiesView = document.body.classList.contains("properties-view");
  // The side panel only mirrors the tree the host sends; it never drives it, so its messages stay on this list.
  const propertiesMessages = new Set(["copy", "basicProperty", "resetBasicProperties", "generateLocator", "addToPage", "openPreview", "retryPreview", "showProperties", "openSpy", "propertiesReady", "tour", "select", "highlight", "openDefinition", "upgradePackage", "errorAction", "disclosure", "openInspectorSettings", "liveActions", "liveAct", "pickDropTarget", "stopPick"]);
  const post = (type, values = {}) => {
    if (propertiesView && !type.startsWith("managed") && !propertiesMessages.has(type)) return;
    if (tutorialView && type !== "tour" && type !== "ready") return;
    if (typeof values.nodeId === "string" && values.nodeId.startsWith("process:") && type !== "select") return;
    vscode.postMessage({ type, ...values });
  };
  // Managed inspection is kept separate from the UI Automation property view.
  let managedSnapshot;
  let heldManaged;
  let testRecoveryPlace;
  let testRecoveryFull = false;
  let testRecoverySelected = false;
  let testRecoveryManagedReady = false;
  let testRecoveryTimer;
  /** Stop holding the old Properties rows, for when the re-read after a test run fails or never finishes. */
  function dropTestRecovery() { clearTimeout(testRecoveryTimer); testRecoveryTimer = undefined; if (!testRecoveryPlace) return; testRecoveryPlace = undefined; heldManaged = undefined; renderSidebar(); }
  let managedSequence = -1;
  const managedMessages = {
    "not enabled": "Inspection is off for this project.",
    "not attached": "Not attached to the app yet.",
    "not installed": "Install the inspector in the selected Python environment:",
    "unsupported target": "Select a supported WPF or WinForms target and try again.",
    "blocked by policy": "Windows policy, the workspace or the target's permissions blocked the inspector.",
    "restart required": "Restart the app to use this version of the inspector.",
    "attach failed": "Try connecting again.",
    "mapping unavailable": "Could not find this element. Pick it again.",
    "detached (idle)": "The inspector disconnected. Attach again to continue.",
    "ready": "Attached. Spy asks before it reads property values. It hides values whose names look secret, but it can miss some.",
    "not attached to this process": "This element belongs to another app. Attach to inspect it.",
  };
  // What the Properties view says, as a notice of its own, while .NET values can't be read for a reason the user can fix.
  const INSPECTOR_NOTICES = {
    off: { icon: "circle-slash", title: "Inspection is off for this project", text: "Turn it on in the settings to read this object's .NET properties, fields and methods." },
    notAttached: { icon: "debug-disconnect", title: "Not attached to the app yet", text: "Attach to read this object's .NET properties, fields and methods." },
  };
  const BUSY_READ_NOTE = "Some values timed out; they load automatically when the inspector can read them.";
  const attachHeader = (failure) => [failure.title, failure.nextStep].filter(Boolean).join(" ") || failure.hint || "Could not connect.";
  const managedNode = (tag, text) => { const node = document.createElement(tag); node.textContent = text; return node; };
  const managedButton = (label, action) => { const button = managedNode("button", label); button.className = "secondary"; button.addEventListener("click", action); return button; };
  const failureButtons = (failure) => { const labels = { refresh: "Refresh", pickAgain: "Pick again", readAgain: "Read again", closeApp: "Close app", retry: "Try again", details: "Details" }; const group = document.createElement("span"); group.className = "failure-actions"; (failure?.actions || []).forEach((action, index) => { const button = managedButton(failure.actionLabels?.[action] || labels[action] || action, () => post("errorAction", { action, failureId: failure.failureId })); if (index === 0) button.classList.remove("secondary"); group.append(button); }); return group; };
  function getterFailureText(value) { return `Getter threw ${String(value.message || "an exception").split(".").pop()}${value.errorMessage ? `: ${value.errorMessage}` : ""}`; }
  function managedReadable(member) { return !!member.pathSegment && ((member.readable && member.visibility === "public") || ((member.category === "clrField" || member.category === "staticField") && member.reason === "nonPublic" && member.pathSegment.kind === "field" && !!member.pathSegment.memberKey && !!member.pathSegment.declaringType)); }
  function renderManaged() {
    const data = managedSnapshot; if (!data) return;
    element("managed-panel").hidden = propertiesView || !data.visible || !selectedWpf;
    element("managed-state").textContent = data.state === "attach failed" ? "Couldn't connect" : data.state;
    element("managed-explanation").textContent = data.pausedForTests ? "Paused while tests run." : data.failure ? attachHeader(data.failure) : (managedMessages[data.state] || "") + (data.state === "not installed" ? " " + data.install : "");
    element("managed-failure-actions").replaceChildren(failureButtons(data.failure));
    element("managed-install-copy").hidden = data.state !== "not installed";
    const root = element("managed-groups"), wpfRoot = element("wpf-managed-groups"); root.replaceChildren(); wpfRoot.replaceChildren();
    if (!data.object) return;
    const query = element("managed-search").value.toLowerCase();
    const groups = [["Managed type", ["typeMetadata"]], ["CLR properties", ["clrProperty"]], ["CLR fields", ["clrField"]], ["Dependency/attached properties", ["dependencyProperty", "attachedProperty"]], ["Bindings", []]];
    const ancestors = new Map();
    root.tabIndex = -1; ancestors.set(data.object.objectId, root);
    const renderRow = (row, container, scope, names = []) => {
      const m = row.member, v = row.value;
      // The member's path from the selected object, written as the Properties tab shows it.
      const pathNames = [...names, m.name], path = pathNames.reduce((joined, name) => joined + (joined && !name.startsWith("[") ? "." : "") + name, "");
      if ((!row.item && !managedReadable(m)) || ["notReadable", "unsupported"].includes(v?.status) || (m.category === "typeMetadata" && !["Name", "FullName"].includes(m.name))) return;
      if (query && ![m.name, m.declaringType, m.declaredType].some((x) => String(x).toLowerCase().includes(query))) return;
      const box = managedNode("div", ""); box.className = "managed-row";
      const check = document.createElement("input"); check.type = "checkbox"; check.className = "managed-check"; check.dataset.key = m.memberKey; check.dataset.scope = scope || ""; check.disabled = !m.pathSegment || !m.readable || m.visibility !== "public"; box.append(check);
      if (v?.object) ancestors.set(v.object.objectId, box);
      box.append(managedNode("strong", m.name));
      box.append(managedNode("div", `Declared: ${m.declaredType}; runtime: ${v?.runtimeType || "—"}; declaring: ${m.declaringType}; category: ${m.category}; visibility: ${m.visibility}; ${m.readable ? "readable" : "unreadable"}${m.reason ? ` (${m.reason})` : ""}`));
      if (m.compatibilityAlias || m.memberKey === "type:FullName") box.append(managedNode("div", `${m.compatibilityAlias || "ClrFullClassName"} is a compatibility alias of type:FullName`));
      if (m.dependency) box.append(managedNode("div", `Owner: ${m.dependency.ownerType}; ${m.dependency.hasLocalValue ? "local value" : "effective value"}`));
      let label = row.autoStatus || (v?.kind === "null" && v?.status === "ok" ? "null" : v?.status === "exception" ? getterFailureText(v) : v?.status === "timeout" ? "timed out" : v?.status || "not read");
      if (v?.status === "redacted") label += " (hidden)";
      if (v?.scalar !== undefined && v.status !== "redacted") label += `: ${String(v.scalar)}`;
      if (v?.status === "truncated") label += ` (truncated at ${v.truncatedAt})`;
      if (v?.dependencySource) label += `; source: ${v.dependencySource.baseValueSource}; expression: ${v.dependencySource.isExpression}; animated: ${v.dependencySource.isAnimated}; coerced: ${v.dependencySource.isCoerced}; current: ${v.dependencySource.isCurrent}`;
      box.append(managedNode("div", label));
      if (v?.status === "cycle" && v.cycleTo) { const link = managedButton("Go to ancestor", () => { const target = ancestors.get(v.cycleTo.objectId); target?.scrollIntoView(); target?.focus(); }); box.append(link); }
      const address = { memberKey: m.memberKey, ...(scope ? { scope } : {}) };
      if (m.readable && m.visibility === "public" && m.pathSegment) { box.append(managedButton("Read", () => post("managedRead", address))); if (!v || v.kind === "object" || v.kind === "array") box.append(managedButton("Expand", () => post("managedExpand", address))); } else if (row.item && v?.object) box.append(managedButton("Expand", () => post("managedExpand", address)));
      if (managedReadable(m) && v?.status === "ok" && v.scalar !== undefined && !["object", "array", "unavailable"].includes(v.kind)) box.append(managedButton("Copy value", () => post("managedCopy", { kind: "value", ...address })));
      box.append(managedButton("Copy canonical path", () => post("copy", { text: path })));
      const locator = managedButton("Copy locator", () => {}); locator.disabled = true; locator.title = "This locator cannot be copied until its uniqueness can be checked."; box.append(locator);
      box.tabIndex = -1;
      container.append(box); if (row.children) { const children = managedNode("div", ""); children.className = "managed-children"; row.children.forEach((child) => renderRow(child, children, row.id, pathNames)); if (row.page && !row.page.complete) { children.append(managedNode("p", "Partial list")); if (row.page.nextToken) children.append(managedButton("Load more", () => post("managedLoadMore", { group: row.id }))); } container.append(children); }
    };
    for (const [title, categories] of groups) {
      const group = document.createElement("details"); group.open = selectedWpf || title === "Managed type"; group.append(managedNode("summary", title));
      if (title === "Managed type") { const type = data.object.type; group.append(managedNode("p", `Full name: ${type.fullName}; assembly: ${type.assemblyName}; base types: ${type.baseTypes.join(", ")}`)); }
      if (title === "Bindings") { const bindings = (data.bindings || []).filter((binding) => binding.kind !== "none"); for (const binding of bindings) group.append(managedNode("div", `${binding.memberKey}: ${binding.kind}; ${binding.status}; ${binding.path || ""}`)); if (!bindings.length) { const empty = managedNode("p", "No bindings"); empty.className = "muted"; group.append(empty); } }
      else data.rows.filter((row) => categories.includes(row.member.category)).forEach((row) => renderRow(row, group));
      if (data.page && !data.page.complete) { group.append(managedNode("p", "Partial list")); if (data.page.nextToken) group.append(managedButton("Load more", () => post("managedLoadMore", { group: title }))); }
      (title === "Dependency/attached properties" ? wpfRoot : root).append(group);
    }
  }
  element("managed-attach").addEventListener("click", () => post("managedAttach"));
  element("managed-detach").addEventListener("click", () => post("managedDetach"));
  element("managed-refresh").addEventListener("click", () => post("managedRefresh"));
  element("managed-export").addEventListener("click", () => post("managedCopy", { kind: "export" }));
  element("managed-install-copy").addEventListener("click", () => post("copy", { text: 'pip install "wintestkit[inspector]"' }));
  element("managed-search").addEventListener("input", renderManaged);
  element("managed-read-visible").addEventListener("click", () => { const checks = [...document.querySelectorAll("#managed-groups .managed-check:checked")].filter((check) => !check.disabled).slice(0, 32); if (checks.length) post("managedReadVisible", { memberKeys: checks.map((check) => check.dataset.key), scopes: checks.map((check) => check.dataset.scope) }); });
  window["addEventListener"]("message", (event) => {
    const data = event.data;
    if (data?.type === "managedReadComplete") { renderSidebar(true); pendingReadPlace = undefined; return; }
    if (data?.type !== "managedPanel" || data.sequence < managedSequence) return;
    managedSequence = data.sequence;
    if (data.pausedForTests && !testRecoveryPlace && selectedProperties) {
      testRecoveryPlace = { place: readerPlace(), rows: new Map([...element("sidebar-rows").querySelectorAll("tr.sidebar-row")].map(row => [row.dataset.key, row.cloneNode(true)])) };
      heldManaged = managedSnapshot;
      testRecoveryFull = false; testRecoverySelected = false; testRecoveryManagedReady = false; clearTimeout(testRecoveryTimer); testRecoveryTimer = undefined;
    }
    if (testRecoveryPlace && !data.pausedForTests && !testRecoveryTimer) testRecoveryTimer = setTimeout(dropTestRecovery, 10000);
    if (testRecoveryPlace && data.object && data.rows?.length) testRecoveryManagedReady = true;
    if (testRecoveryPlace && testRecoverySelected && !data.pausedForTests && data.selectionLoaded) {
      testRecoveryManagedReady = true;
      if (!data.object) heldManaged = undefined;
    }
    if (heldManaged && !data.failure) {
      const oldRows = new Map((heldManaged.rows || []).map(row => [row.member.memberKey, row]));
      const rows = (data.rows || []).map(row => { const old = oldRows.get(row.member.memberKey); oldRows.delete(row.member.memberKey); return old ? { ...row, value: row.value || old.value, children: row.children || old.children } : row; });
      managedSnapshot = { ...data, object: data.object || heldManaged.object, rows: [...rows, ...oldRows.values()], page: data.page || heldManaged.page, bindings: data.bindings?.length ? data.bindings : heldManaged.bindings, bindingObjects: data.bindingObjects?.length ? data.bindingObjects : heldManaged.bindingObjects, styling: data.styling || heldManaged.styling, stylingObjects: data.stylingObjects?.length ? data.stylingObjects : heldManaged.stylingObjects };
      if (!data.pausedForTests && testRecoveryManagedReady && !oldRows.size && (data.rows || []).every(row => row.value || row.autoStatus || !heldManaged.rows?.find(old => old.member.memberKey === row.member.memberKey && old.value))) heldManaged = undefined;
    } else managedSnapshot = data;
    renderManaged();
    const recovering = !!testRecoveryPlace;
    if (recovering) finishTestRecovery(data);
    if (!recovering || testRecoveryPlace) renderSidebar(true);
  });

  let tutorialView;
  let tutorialTarget;
  let tutorialSpotlights = [];
  let tutorialStep;
  const blockTutorialAction = (event) => {
    if (!tutorialView || event.target.closest?.("#extra-tutorial")) return;
    if (event.type === "keydown" && ["Tab", "PageUp", "PageDown"].includes(event.key)) return;
    event.preventDefault();
    event.stopImmediatePropagation();
  };
  for (const type of ["click", "dblclick", "auxclick", "pointerdown", "pointerup", "keydown", "beforeinput", "input", "change", "contextmenu", "dragstart", "drop"])
    document.addEventListener(type, blockTutorialAction, true);
  const tutorialNode = (tag, className, text) => {
    const node = document.createElement(tag);
    node.className = className;
    if (text) node.textContent = text;
    return node;
  };
  /** VS Code's own icon for the Testing view (codicon "beaker"), drawn as the SVG it ships. */
  const BEAKER_SVG = '<svg width="16" height="16" viewBox="0 0 16 16" xmlns="http://www.w3.org/2000/svg" fill="currentColor"><path d="M12 0.998993C12.276 0.998993 12.5 1.22299 12.5 1.49899C12.5 1.77499 12.276 1.99899 12 1.99899H11.004V6.68299C11.004 7.26299 11.148 7.83299 11.423 8.34299L13.819 12.789C14.358 13.788 13.634 15.001 12.499 15.001H3.50101C2.36501 15.001 1.64301 13.788 2.18101 12.789L4.57501 8.34499C4.85001 7.83499 4.99401 7.26399 4.99401 6.68499V1.99899H4.00001C3.72401 1.99899 3.50001 1.77499 3.50001 1.49899C3.50001 1.22299 3.72401 0.998993 4.00001 0.998993H12ZM5.99401 1.99899V6.68599C5.99401 7.43099 5.80901 8.16399 5.45601 8.81999L4.82101 9.99899H11.18L10.543 8.81699C10.19 8.16099 10.005 7.42799 10.005 6.68199V1.99899H5.99401ZM11.718 10.999H4.28201L3.06201 13.263C2.88201 13.597 3.12401 14 3.50201 14H12.499C12.877 14 13.119 13.596 12.939 13.263L11.718 10.999Z"/></svg>';
  /** Text in which `$(beaker)` stands for the Testing view's icon, as in VS Code's own labels. */
  const tutorialText = (text) => {
    const paragraph = tutorialNode("p", "tutorial-text");
    text.split(/\$\(beaker\)/).forEach((part, index) => {
      if (index > 0) {
        const icon = tutorialNode("span", "tutorial-icon");
        icon.innerHTML = BEAKER_SVG;
        icon.setAttribute("aria-hidden", "true");
        paragraph.append(icon);
      }
      if (part) paragraph.append(tutorialNode("span", "", part));
    });
    return paragraph;
  };
  const tutorialButton = (label, action, primary = false) => {
    const button = tutorialNode("button", primary ? "" : "secondary", label);
    button.addEventListener("click", () => post("tour", { action }));
    return button;
  };
  /** The part the step is about; its details stand in while nothing is selected to show them. */
  const tutorialSubject = (view) => {
    if (!view.spyTarget) return undefined;
    const preferred = element(view.spyTarget);
    // A part this view does not show (the property tables belong to the Properties view) stands aside for the pane.
    return preferred.hidden || preferred.getClientRects?.().length === 0
      ? element("details")
      : view.spyTarget === "definitions-group"
        ? element("definitions-pane")
        : preferred;
  };
  /**
   * Puts the card beside the subject, on the first side with room (below, right, left, above), and
   * points its arrow at it. A side with too little width gets a narrower card, down to a limit. With
   * no subject the card sits in the middle.
   */
  const placeTutorial = () => {
    const guide = element("extra-tutorial");
    const width = window.innerWidth;
    const height = window.innerHeight;
    if (guide.hidden || !width || !height) return;
    const margin = 8;
    const gap = 12;
    const narrowest = 240;
    const clamp = (value, low, high) => Math.min(Math.max(value, low), Math.max(low, high));
    const natural = () => {
      guide.style.width = "";
      return { w: guide.offsetWidth, h: guide.offsetHeight };
    };
    let size = natural();
    let side;
    if (tutorialTarget) {
      const t = tutorialTarget.getBoundingClientRect();
      // The card's size on that side of the subject, or nothing when it does not fit there.
      const fit = (name) => {
        const fresh = natural();
        if (name === "bottom" || name === "top") {
          const room = name === "bottom" ? height - margin - (t.bottom + gap) : t.top - gap - margin;
          return fresh.h <= room ? fresh : undefined;
        }
        const room = name === "right" ? width - margin - (t.right + gap) : t.left - gap - margin;
        if (room < narrowest) return undefined;
        if (room < fresh.w) {
          guide.style.width = room + "px";
          fresh.w = room;
          fresh.h = guide.offsetHeight;
        }
        return fresh.h <= height - 2 * margin ? fresh : undefined;
      };
      for (const name of ["bottom", "right", "left", "top"]) {
        const found = fit(name);
        if (found) {
          side = name;
          size = found;
          break;
        }
      }
      if (!side) size = natural();
    }
    const { w, h } = size;
    let left = (width - w) / 2;
    let top = (height - h) / 2;
    if (tutorialTarget) {
      const t = tutorialTarget.getBoundingClientRect();
      const centerX = (t.left + t.right) / 2;
      const centerY = (t.top + t.bottom) / 2;
      if (side === "bottom" || side === "top") {
        left = clamp(centerX - w / 2, margin, width - w - margin);
        top = side === "bottom" ? t.bottom + gap : t.top - gap - h;
        guide.style.setProperty("--arrow-x", clamp(centerX - left, 18, w - 18) + "px");
      } else if (side) {
        top = clamp(centerY - h / 2, margin, height - h - margin);
        left = side === "right" ? t.right + gap : t.left - gap - w;
        guide.style.setProperty("--arrow-y", clamp(centerY - top, 18, h - 18) + "px");
      } else {
        // No side has room, as in a very short panel: sit over the bottom edge, with no arrow.
        left = clamp((width - w) / 2, margin, width - w - margin);
        top = Math.max(margin, height - h - margin);
      }
    }
    if (side) guide.dataset.side = side;
    else delete guide.dataset.side;
    guide.style.left = Math.round(left) + "px";
    guide.style.top = Math.round(top) + "px";
  };
  /** Lights the subject, dulls the rest and positions the card; run again when the layout moves. */
  const refreshTutorial = () => {
    // The card is about what the section lists, so it can't stay folded.
    if (tutorialView?.spyTarget === "definitions-group") setDisclosure("definitions", true);
    const subject = tutorialView ? tutorialSubject(tutorialView) : undefined;
    const extraTargets = tutorialView?.spyTarget === "pick"
      ? ["refresh", "collapse"]
      : tutorialView?.spyTarget === "selection-summary" && subject === element("selection-summary")
        ? ["highlight"] : [];
    const spotlights = [subject, ...extraTargets.map(element)].filter(Boolean);
    if (tutorialView?.spyTarget === "definitions-group" && coverage.has(selected)) {
      const row = nodes.get(selected)?.row;
      if (row) spotlights.push(row);
    }
    for (const target of tutorialSpotlights)
      if (!spotlights.includes(target)) target.classList.remove("tutorial-spotlight");
    for (const target of spotlights) target.classList.add("tutorial-spotlight");
    tutorialSpotlights = spotlights;
    if (subject !== tutorialTarget) {
      tutorialTarget = subject;
      tutorialTarget?.scrollIntoView?.({ block: "nearest", inline: "nearest" });
    }
    element("tutorial-scrim").hidden = !tutorialView;
    placeTutorial();
  };
  const renderTutorial = (view) => {
    if (JSON.stringify(tutorialView) === JSON.stringify(view)) {
      refreshTutorial();
      return;
    }
    const guide = element("extra-tutorial");
    // The card itself does not scroll, so that its arrow can sit on its edge; its body does.
    const body = element("extra-tutorial-body");
    const scrollTop = body.scrollTop;
    body.replaceChildren();
    guide.hidden = !view;
    tutorialView = view;
    if (!view) {
      tutorialStep = undefined;
      refreshTutorial();
      return;
    }
    const head = tutorialNode("div", "tutorial-head");
    head.append(tutorialNode("span", "tutorial-label", "Tutorial"));
    if (view.progress) head.append(tutorialNode("span", "tutorial-progress",
      view.progress.index + " of " + view.progress.total));
    const close = tutorialButton("Close", "close");
    close.setAttribute("aria-label", "Close optional tutorial");
    head.append(close);
    body.append(head,
      tutorialNode("h2", "tutorial-title", view.title),
      tutorialText(view.text));
    const actions = tutorialNode("div", "tutorial-actions");
    const back = tutorialButton("Back", "back");
    back.disabled = !view.canBack;
    actions.append(back);
    for (const button of view.buttons) actions.append(tutorialButton(button.label, button.id, button.primary));
    body.append(actions);
    body.scrollTop = tutorialStep === view.step ? scrollTop : 0;
    tutorialStep = view.step;
    refreshTutorial();
  };
  // Selecting an object shows its parts, and resizing the panel moves everything: follow both.
  window.addEventListener("resize", refreshTutorial);
  if (typeof ResizeObserver === "function") {
    const watcher = new ResizeObserver(refreshTutorial);
    for (const id of ["workspace", "details", "selection-summary", "properties-pane", "property-groups"]) {
      const node = element(id);
      if (node) watcher.observe(node);
    }
  }
  const nodes = new Map();
  const tasks = new Map();
  let appState;
  // The full visual tree is shown (template parts and items panels included): its labels are not pasteable.
  let templateParts = false;
  let parentBoxes = false;
  let pageBoxes = false;
  // The open pages and how many of their elements have a box; undefined until the application has answered.
  let openPages;
  // The box in the application of each outlined object, by node id.
  let boxOf = new Map();
  // The row under the mouse, and the box that is drawn heavier because of it.
  let hoveredNode, emphasizedBox;
  // What the copy actions of the selected object put on the clipboard; empty when it cannot be pasted.
  let labelCopy = { chain: "", code: "" };
  // Every Spy session starts with all desktop windows; the button narrows it to the app.
  let showOtherApps = true;
  let rootsLoaded = false;
  let treeHasMatches = false;
  let hasDetails = false;
  let selecting = false;
  let treeError = "";
  let detailsError = "";
  let failureTarget;
  let detailsFailure;
  let treeFailure;
  let rootIcons = {};
  let shieldIcon;
  const drawShields = (images) => {
    if (/^data:image\/png;base64,[A-Za-z0-9+/]+={0,2}$/.test(shieldIcon || "")) for (const image of images) image.src = shieldIcon;
  };
  // nodeId -> { count, first }: objects that some element definition in the pages points at
  const coverage = new Map();
  const iconSource = (entry) => {
    if (!entry?.root) return;
    const source = rootIcons[entry.node.info.processId];
    if (source && /^data:image\/png;base64,[A-Za-z0-9+/]+={0,2}$/.test(source))
      return source;
  };
  // A root window shows its application's icon in the selected-object header; anything else, or an
  // app without an icon, keeps the control-type glyph.
  const selectionIcon = (nodeId) => {
    const source = iconSource(nodes.get(nodeId));
    const image = element("selection-app-icon");
    if (source && image.getAttribute("src") !== source) image.src = source;
    image.hidden = !source;
    element("selection-icon").hidden = !!source;
  };
  const rootIcon = (entry) => {
    const source = iconSource(entry);
    if (!source) return;
    const image = document.createElement("img");
    image.className = "app-icon";
    image.alt = "";
    image.hidden = true;
    image.addEventListener(
      "load",
      () => {
        for (const old of entry.label.querySelectorAll(".app-icon")) if (old !== image) old.remove();
        image.hidden = false;
        entry.icon.hidden = true;
      },
      { once: true },
    );
    entry.label.prepend(image);
    image.src = source;
  };
  // The two halves of the Python logo.
  const PYTHON_LOGO = [
    "M15.885,2.1c-7.1,0-6.651,3.07-6.651,3.07V8.36h6.752v1H6.545S2,8.8,2,16.005s4.013,6.912,4.013,6.912H8.33V19.556s-.13-4.013,3.9-4.013h6.762s3.772.06,3.772-3.652V5.8s.572-3.712-6.842-3.712h0ZM12.153,4.237a1.214,1.214,0,1,1-1.183,1.244v-.02a1.214,1.214,0,0,1,1.214-1.214h0Z",
    "M16.085,29.91c7.1,0,6.651-3.08,6.651-3.08V23.65H15.985v-1h9.47S30,23.158,30,15.995s-4.013-6.912-4.013-6.912H23.64V12.4s.13,4.013-3.9,4.013H12.975S9.2,16.356,9.2,20.068V26.2s-.572,3.712,6.842,3.712h.04Zm3.732-2.147A1.214,1.214,0,1,1,21,26.519v.03a1.214,1.214,0,0,1-1.214,1.214h.03Z",
  ];
  const markerText = (info) =>
    info.count === 1
      ? "Defined in your pages: " + info.first
      : "Defined " +
        info.count +
        " times in your pages, for example " +
        info.first;
  /** Writes a tree label with the part every row repeats dimmed, so that the name stands out: the first argument is the type or class unless it is the only one, or the only one that says something. */
  const renderLabel = (target, name) => {
    const match = /^(\w+\()("(?:[^"\\]|\\.)*")(?:(, )(.*))?\)$/s.exec(name);
    if (!match || match[1] === "Process(") { target.textContent = name; return; }
    const [, call, first, comma, rest] = match;
    const part = (className, text) => { const span = document.createElement("span"); span.className = className; span.textContent = text; return span; };
    if (rest === '""') { target.replaceChildren(part("label-common", call), part("label-name", first), part("label-common", ', "")')); return; }
    target.replaceChildren(part("label-common", comma ? call + first + comma : call), part("label-name", comma ? rest : first), part("label-common", ")"));
  };
  const rowLabel = (entry) => entry.name + (entry.unpasteable ? " (not pasteable: template parts are shown)" : "");
  const applyMarker = (entry) => {
    if (!entry) return;
    const info = coverage.get(entry.node.nodeId);
    const existing = entry.label.querySelector(".defined-marker");
    // Keep the object label visible while exposing definitions in the tooltip.
    renderLabel(entry.text, entry.name);
    entry.row.title = info
      ? "Defined as " +
        info.first +
        (info.count > 1 ? " (+" + (info.count - 1) + " more)" : "") +
        " · UI name: " +
        entry.baseTitle
      : entry.baseTitle;
    entry.row.setAttribute("aria-label", rowLabel(entry));
    if (!info) {
      existing?.remove();
      return;
    }
    const marker = existing || document.createElement("span");
    marker.className = "defined-marker";
    marker.setAttribute("role", "img");
    marker.title = markerText(info);
    marker.setAttribute("aria-label", marker.title);
    if (!existing) marker.innerHTML = pythonIcon();
    if (!existing) entry.label.append(marker);
  };
  /** Marks a row with the colour of its box in the application, while Show parent boxes is on. */
  const applyBoxColor = (entry) => {
    if (!entry) return;
    const box = boxOf.get(entry.node.nodeId);
    const existing = entry.label.querySelector(".box-marker");
    if (!box) {
      existing?.remove();
      return;
    }
    const marker = existing || document.createElement("span");
    marker.className = "box-marker";
    marker.style.backgroundColor = box.color;
    marker.setAttribute("role", "img");
    marker.title = "Box in the application: " + box.label;
    marker.setAttribute("aria-label", marker.title);
    if (!existing) entry.text.after(marker);
  };
  const showBoxColors = (boxes) => {
    boxOf = new Map(boxes.flatMap((box) => box.nodeIds.map((nodeId) => [nodeId, box])));
    // A refresh can give a marked row another id, so the old marks are found in the tree itself.
    for (const marker of element("tree").querySelectorAll(".label > .box-marker"))
      if (!boxOf.has(marker.closest(".node").dataset.nodeId)) marker.remove();
    for (const nodeId of boxOf.keys()) applyBoxColor(nodes.get(nodeId));
    joinWrappers();
    emphasizeHovered();
  };
  const emphasizeHovered = () => {
    const box = boxOf.get(hoveredNode);
    if (box === emphasizedBox) return;
    emphasizedBox = box;
    post("hoverParentBox", box ? { nodeId: hoveredNode } : {});
  };
  // "Bound as ... in ..." and the paths a match lists, for a definition's tooltip (empty without them).
  const boundDetails = (definition) => {
    let text = "";
    if (definition.locator)
      text += "\n  Bound as " + definition.locator + (definition.window ? " in " + definition.window : "");
    const pages = definition.pages || [];
    if (pages.length) {
      const more = (definition.pageCount || pages.length) - pages.length;
      text += "\n  Reached as " + pages.join(", ") + (more > 0 ? " and " + more + " more" : "");
    }
    return text;
  };
  const definitionsStatus = (text, title = "") => {
    element("definitions-status").textContent = text;
    element("definitions-status").title = title;
  };
  // File-type icons, drawn inline because a webview cannot read the user's file icon theme.
  let iconSerial = 0;
  const pythonIcon = () => {
    // Gradient ids must be unique per copy: one icon per row, several rows at once.
    const id = "py" + ++iconSerial;
    return (
      '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32" focusable="false">' +
      "<defs>" +
      '<linearGradient id="' +
      id +
      'a" x1="-133.268" y1="-202.91" x2="-133.198" y2="-202.84" gradientTransform="translate(25243.061 38519.17) scale(189.38 189.81)" gradientUnits="userSpaceOnUse"><stop offset="0" stop-color="#387eb8"/><stop offset="1" stop-color="#366994"/></linearGradient>' +
      '<linearGradient id="' +
      id +
      'b" x1="-133.575" y1="-203.203" x2="-133.495" y2="-203.133" gradientTransform="translate(25309.061 38583.42) scale(189.38 189.81)" gradientUnits="userSpaceOnUse"><stop offset="0" stop-color="#ffe052"/><stop offset="1" stop-color="#ffc331"/></linearGradient>' +
      "</defs>" +
      '<path d="' + PYTHON_LOGO[0] + '" fill="url(#' +
      id +
      'a)"/>' +
      '<path d="' + PYTHON_LOGO[1] + '" fill="url(#' +
      id +
      'b)"/>' +
      "</svg>"
    );
  };
  const fileIconMarkup = (fileName) =>
    fileName.toLowerCase().endsWith(".py") ? pythonIcon() : undefined;
  let firstDefinition;
  // The app the selected object belongs to, as prose names it: the process name without .exe.
  const objectApp = () => {
    let entry = nodes.get(selected);
    while (entry && !entry.root) entry = nodes.get(entry.parentId);
    const exe = entry?.node.info.processName || entry?.node.info.name || selectedProperties?.ancestors?.[0]?.info?.processName || appState?.appName || "";
    return String(exe).replace(/\.exe$/i, "") || "the app";
  };
  const configuredApp = () => appState?.appName || "the app";
  const renderDefinitions = (message) => {
    firstDefinition = message.state === "ready" ? message.definitions?.[0] : undefined;
    element("add-label").textContent = firstDefinition ? "Add to another page\u2026" : "Add to page\u2026";
    element("add").classList.toggle("secondary", !!firstDefinition);
    const list = element("definitions-list");
    list.replaceChildren();
    const note = element("definitions-note");
    note.title = "";
    if (message.state === "loading") {
      note.textContent = "Checking\u2026";
      definitionsStatus("Checking your pages\u2026");
      settleDisclosure("definitions", false);
      return;
    }
    if (message.state === "unavailable") {
      // The reason is technical: it stays in the tooltip.
      note.textContent = "";
      definitionsStatus("Couldn't check your pages.", message.reason || "");
      settleDisclosure("definitions", true);
      return;
    }
    if (message.state === "idle") {
      note.textContent = "";
      definitionsStatus("");
      return;
    }
    const errors = message.errors || [];
    // One row per file: definitions in the same file share it (the first, by line, is opened).
    // A match keeps its place in the message: two paths of one declaration may be bound differently.
    const files = new Map();
    (message.definitions || []).forEach((definition, index) => {
      const group = files.get(definition.file) || [];
      group.push({ definition, index });
      files.set(definition.file, group);
    });
    for (const [path, group] of files) {
      group.sort((a, b) => a.definition.line - b.definition.line || a.index - b.index);
      const segments = path.split(/[\\/]/);
      const name = segments.pop();
      const folder = segments.pop();
      const item = document.createElement("li");
      const button = document.createElement("button");
      button.className = "definition secondary";
      button.type = "button";
      button.title = ["Open definition", ...group.map(({ definition: d }) => d.qualname + " (" + name + ":" + d.line + ")" + boundDetails(d))].join("\n");
      button.setAttribute("aria-label", "Open definition: " + name + ", " + [...new Set(group.map(({ definition: d }) => d.qualname))].join(", "));
      const icon = document.createElement("span");
      icon.className = "file-icon";
      icon.setAttribute("aria-hidden", "true");
      const markup = fileIconMarkup(name);
      if (markup) icon.innerHTML = markup;
      else icon.classList.add("codicon", "codicon-file");
      const text = document.createElement("span");
      text.className = "definition-text";
      const title = document.createElement("span");
      title.className = "definition-file";
      title.textContent = name;
      if (folder) {
        const where = document.createElement("span");
        where.className = "definition-folder";
        where.textContent = folder + "/";
        title.append(where);
      }
      const caption = document.createElement("span");
      caption.className = "definition-caption";
      caption.textContent = [
        ...new Set(group.map(({ definition: d }) => d.qualname)),
      ].join(", ");
      text.append(title, caption);
      // What each match is bound to here: a component mounted twice has one declaration, two locators.
      for (const { definition: d } of group) {
        if (!d.locator) continue;
        const bound = document.createElement("span");
        bound.className = "definition-locator";
        bound.textContent = d.locator;
        bound.title = boundDetails(d).trim();
        text.append(bound);
      }
      const open = document.createElement("span");
      open.className = "definition-open codicon codicon-go-to-file";
      open.setAttribute("aria-hidden", "true");
      button.append(icon, text, open);
      button.addEventListener("click", () =>
        post("openDefinition", { id: group[0].definition.id, index: group[0].index }),
      );
      item.append(button);
      // A mount that replaces the root or window is edited at the mount, not at the shared member.
      for (const { definition: d, index } of group)
        for (const key of ["override", "windowOverride"]) {
          const written = d[key];
          if (!written || (written.file === d.file && written.line === d.line)) continue;
          const open = document.createElement("button");
          open.className = "definition-override secondary";
          open.type = "button";
          const place = written.file.split(/[\\/]/).pop() + ":" + written.line;
          open.textContent = "Open " + written.keyword + "= in " + place;
          open.title = "Open the " + written.keyword + "= that " + (d.pages[0] || d.qualname) + " is mounted with (" + place + ")";
          open.addEventListener("click", () =>
            post("openDefinition", { id: d.id, index, target: key }),
          );
          item.append(open);
        }
      list.append(item);
    }
    const parts = [];
    const none = !(message.definitions || []).length;
    const stopped = none && (message.appRunning ?? appState?.appRunning) === false;
    const noPages = none && !stopped && message.pageCount === 0 && !errors.length;
    const unchecked = !stopped && message.pending > 0;
    if (message.checking) parts.push("Checking your pages\u2026");
    else if (unchecked) parts.push("Some pages couldn't be checked in time.");
    else if (none)
      parts.push(stopped ? "Page definitions are only checked for " + configuredApp() + " and its companion processes. Start " + configuredApp() + " to check them." : noPages ? "This project has no pages." : "Not defined in any page.");
    if (errors.length) parts.push("Couldn't read " + errors.length + " page file" + (errors.length === 1 ? "" : "s") + ".");
    definitionsStatus(parts.join(" "), errors.map((error) => error.message).join("\n"));
    // Distinct files, not references; or what the group would say when opened.
    note.textContent = files.size ? String(files.size) : stopped ? "" : message.checking ? "Checking\u2026" : unchecked ? "Not checked" : noPages ? "No pages" : "Not defined";
    settleDisclosure("definitions", (files.size > 0 && wideSheet()) || errors.length > 0 || stopped || (unchecked && !message.checking));
  };
  const progress = (message) => {
    if (message.done) {
      tasks.delete(message.taskId);
      if (message.failed) {
        failureTarget = message.target;
        if (
          message.target === "details" &&
          (!selected || message.nodeId === selected)
        ) {
          selecting = false;
          detailsError = "Select the control again to retry inspection.";
        } else if (message.target === "tree") {
          treeError = "Refresh to try loading objects again.";
        }
        const entry = nodes.get(message.nodeId);
        if (entry && message.target === "tree") entry.loading = false;
      }
    } else {
      if (!tasks.has(message.taskId)) {
        hint("");
        if (message.target === "details") detailsError = "";
        else treeError = "";
      }
      tasks.set(message.taskId, message);
    }
    renderStatus();
  };
  const emptyState = (target, icon, title, description, loading = false) => {
    element(target + "-empty-icon").className = "codicon codicon-" + icon;
    element(target + "-empty-title").textContent = title;
    element(target + "-empty-description").textContent = description;
    element(target + "-empty").dataset.loading = String(loading);
    element(target + "-empty").dataset.tone = icon === "warning" ? "error" : "";
  };
  const renderTemplateParts = () => element("template-parts").setAttribute("aria-pressed", String(templateParts));
  const renderParentBoxes = () => element("parent-boxes").setAttribute("aria-pressed", String(parentBoxes));
  const openPagesText = () => {
    if (!openPages) return "Looking for the open page…";
    if (openPages.message) return openPages.message;
    const loading = openPages.progress;
    if (loading) {
      const count = loading.done + " of " + loading.total;
      const names = loading.pages;
      if (names) return (names.length === 1 ? names[0] : names.length + " open pages") + ": " + count + " elements checked";
      return "Looking for the open page\u2026 " + count + " checked";
    }
    if (!openPages.pages.length) return "None of your pages is open in the app.";
    return openPages.pages.map((page) => page.page + ": " + page.onScreen + " of " + page.elements + (page.elements === 1 ? " element" : " elements") + " on screen").join(", ");
  };
  const renderPageBoxes = () => {
    element("page-boxes").setAttribute("aria-pressed", String(pageBoxes));
    element("page-boxes-color").hidden = !pageBoxes;
    const status = element("open-pages");
    status.hidden = !pageBoxes || picking;
    const text = status.hidden ? "" : openPagesText();
    const loading = status.hidden ? undefined : openPages?.progress;
    // A screen reader hears the result, not every step of the count.
    status.setAttribute("aria-live", loading ? "off" : "polite");
    if (status.textContent !== text) status.textContent = text;
    const bar = element("page-boxes-progress");
    bar.hidden = !loading;
    if (loading) {
      bar.max = loading.total;
      bar.value = loading.done;
    }
  };
  const renderStatus = () => {
    renderTemplateParts();
    renderParentBoxes();
    renderPageBoxes();
    const otherApps = element("other-apps");
    otherApps.hidden = false;
    otherApps.disabled = false;
    otherApps.setAttribute("aria-pressed", String(showOtherApps));
    const active = [...tasks.values()];
    const detailScope = active.filter((task) => task.target === "details");
    element("tree-region").setAttribute("aria-busy", String(active.some((task) => (task.target || "tree") === "tree")));
    element("details").setAttribute("aria-busy", String(detailScope.length > 0));
    element("object-count").hidden = active.some((task) => (task.target || "tree") === "tree");
    // A fresh read shows one status with progress below what is already known; reads of more values leave the
    // current values in place and say so above the tabs instead.
    const reading = !hasDetails && !detailsError && (selecting || detailScope.length > 0);
    element("details-loading").hidden = !reading;
    if (reading) {
      const completed = detailScope.reduce((sum, task) => sum + task.completed, 0);
      const total = detailScope.reduce((sum, task) => sum + task.total, 0);
      element("details-loading").title = detailScope.map((task) => (task.phase || task.title) + " \u00b7 " + task.completed + "/" + task.total + " phases").join("\n");
      const bar = element("details-progress");
      bar.max = Math.max(1, total);
      if (completed) bar.value = completed;
      else bar.removeAttribute("value");
      bar.setAttribute("aria-valuetext", "Loading object details: " + completed + " of " + total + " phases complete");
    }
    for (const [id, entry] of nodes) {
      const busy = entry.loading || active.some((task) => task.nodeId === id);
      entry.row.setAttribute("aria-busy", String(busy));
    }
    const treeTasks = active.filter(
      (task) => (task.target || "tree") === "tree",
    );
    const query = element("search").value.trim();
    element("tree-empty").hidden = treeHasMatches || treeTasks.length > 0;
    // While the tree loads or reloads, blur it and say what is happening on top of it. Loading one row's
    // children (an expanded row, or ChildCount for a selected one) shows only on that row.
    const overlayTasks = treeTasks.filter((task) => !nodes.get(task.nodeId)?.loading);
    const reloading = overlayTasks.length > 0;
    element("tree-stage").dataset.busy = String(reloading);
    element("tree-overlay").hidden = !reloading;
    if (reloading) {
      // The newest one: a reload that reopens rows starts a task of its own inside the first.
      const { title, phase, completed, total } = overlayTasks.at(-1);
      element("tree-overlay-title").textContent = title && title !== "Loading objects"
        ? title + "…"
        : nodes.size
          ? "Reloading objects…"
          : "Loading objects…";
      element("tree-overlay-detail").textContent = [phase, total ? completed + "/" + total : ""].filter(Boolean).join(" · ") ||
        "Connecting to your application.";
    }
    element("clear-filter").hidden = !query;
    // Without this the windows of other apps read as if one of them were the app under test.
    const closed = !!appState?.appName && appState.hasProject && !appState.appRunning && rootsLoaded && showOtherApps && !tutorialView && !reloading;
    element("app-closed").hidden = !closed;
    if (closed) {
      element("app-closed-text").textContent = appState.appName + " isn't running." + (nodes.size ? " These are other apps." : "");
      element("start-app").hidden = !appState.appLaunchable;
      element("start-app").setAttribute("aria-label", "Start " + appState.appName);
    }
    renderFound(query);
    // Only the selected app is shown and it isn't running: the way forward is the other apps.
    element("empty-other-apps").hidden = !(appState && appState.hasProject && !appState.appRunning && rootsLoaded && !showOtherApps);
    if (!treeHasMatches) {
      if (!nodes.size && treeTasks.length)
        emptyState(
          "tree",
          "loading",
          "Loading objects…",
          treeTasks.at(-1).phase || "Connecting to your application.",
          true,
        );
      else if (appState && !appState.hasProject)
        emptyState(
          "tree",
          "folder-opened",
          "No WinTestKit project",
          "Open or initialize a WinTestKit project to inspect your application.",
        );
      else if (treeError)
        { emptyState("tree", "warning", treeFailure?.title || "Could not load the Spy tree.", treeFailure?.nextStep || "Try again or open Details."); if (treeFailure) element("tree-empty-description").append(" ", failureButtons(treeFailure)); else element("tree-empty-description").append(" ", managedButton("Try again", () => post("refresh"))); }
      else if (query)
        emptyState(
          "tree",
          "search",
          "No matching objects",
          "No loaded objects match “" + query + "”.",
        );
      else if (rootsLoaded && appState && !appState.appRunning)
        emptyState(
          "tree",
          "window",
          "Application not running",
          (appState.appName || appState.targetName || "The application") + " is not running. Launch it from the WinTestKit view, or use Show Other Apps.",
        );
      else
        emptyState(
          "tree",
          "list-tree",
          rootsLoaded ? "No windows found" : "No objects loaded",
          "Refresh the object browser or use Pick element to explore your application.",
        );
    }
    element("property-groups").hidden = !hasDetails;
    element("sidebar-inspector").hidden = !hasDetails;
    document.body.classList.toggle("has-inspector", hasDetails);
    renderSelectionShape();
    if (hasDetails || reading) {
      element("details-empty").hidden = true;
      return;
    }
    element("details-empty").hidden = false;
    if (detailsError) {
      // A lost object needs a fresh pick, never a retry: only the host's own recovery actions apply.
      const gone = detailsGone || (!!detailsFailure?.actions?.includes("pickAgain") && !detailsFailure.actions.includes("retry"));
      if (gone) emptyState("details", "warning", "This object is gone. Pick it again.", "");
      else emptyState("details", "warning", "Couldn't read this object.", "Make sure " + objectApp() + " is open, then try again.");
      const actions = detailsFailure ? failureButtons(detailsFailure) : gone ? undefined : managedButton("Try again", retrySelection);
      if (actions && !detailsFailure) { const group = document.createElement("span"); group.className = "failure-actions"; actions.classList.remove("secondary"); group.append(actions); element("details-empty-description").append(group); }
      else if (actions) element("details-empty-description").append(actions);
      const retry = !actions ? undefined : [...(actions.tagName === "BUTTON" ? [actions] : actions.querySelectorAll?.("button") || [])].find((button) => button.textContent === "Try again");
      if (retry && !gone) { const icon = document.createElement("span"); icon.className = "codicon codicon-refresh"; icon.setAttribute("aria-hidden", "true"); retry.prepend(icon); }
    } else if (propertiesView && !appState) {
      // Spy hasn't been opened since VS Code started.
      emptyState("details", "inspect", "Select an object in the Spy to see its properties", "");
      const actions = document.createElement("span");
      actions.className = "failure-actions";
      const open = managedButton("Open Spy", () => post("openSpy"));
      open.classList.remove("secondary");
      actions.append(open);
      element("details-empty-description").append(actions);
    } else if (appState && !appState.hasProject)
      emptyState("details", "inspect", "Nothing to inspect yet", "Open a WinTestKit project, then pick an element.");
    else emptyState("details", "inspect", "No object selected", rootsLoaded && appState && !appState.appRunning ? "" : "Select an object in Spy or use Pick element.");
  };
  // -- Search of the whole app: its results take the place of the tree until one is opened -----
  let found;
  let foundOpen = false;
  const canSearch = () => !tutorialView && !!appState?.hasProject && nodes.size > 0;
  /** The app that the selected row belongs to. */
  const selectedProcess = () => {
    let entry = nodes.get(selected);
    while (entry && !entry.root) entry = nodes.get(entry.parentId);
    return entry?.node.info.processId;
  };
  const searchApp = () => {
    const text = element("search").value.trim();
    if (!text || !canSearch()) return;
    const processId = selectedProcess();
    post("searchApp", { text, ...(processId ? { processId } : {}) });
  };
  const foundTitle = ({ text, matches, complete, reason }) =>
    reason ? "Nothing searched"
      : !matches.length ? "Nothing in the app matches “" + text + "”"
      : matches.length + (complete ? "" : "+") + (matches.length === 1 && complete ? " object matches “" : " objects match “") + text + "”";
  const foundRow = ({ node, path }) => {
    const type = (node.identity?.type || node.info.controlType || "Object").split(/[.+]/).pop();
    const names = [node.info.name, node.identity?.xName, node.identity?.automationId || node.info.automationId].filter(Boolean);
    const row = document.createElement("button");
    row.className = "found-row";
    const icon = document.createElement("span");
    setIcon(icon, node.info.controlType, type);
    const name = document.createElement("span");
    name.className = "found-name";
    const rest = document.createElement("span");
    rest.className = "muted";
    rest.textContent = [names.length ? type : "", ...new Set(names.slice(1))].filter((part) => part && part !== names[0]).join(" · ");
    name.append(names[0] || type, " ", rest);
    const place = document.createElement("span");
    place.className = "muted";
    place.textContent = path.length ? "in " + path.join(" › ") : "";
    row.append(icon, name, place);
    row.addEventListener("click", () => { foundOpen = false; element("search").value = ""; filter(); post("openFound", { nodeId: node.nodeId }); });
    const item = document.createElement("li");
    item.append(row);
    return item;
  };
  const showFound = (open) => {
    foundOpen = open;
    renderStatus();
  };
  const setFound = (result) => {
    found = result;
    foundOpen = !!result;
    element("found-list").replaceChildren(...(result?.matches || []).map(foundRow));
    if (result) {
      element("found-title").textContent = foundTitle(result);
      const note = result.reason || (!result.complete ? "There may be more. Search for a longer text to find fewer."
        : !result.matches.length ? "Only objects that the app has already created can be found. Open the screen that has it, then search again." : "");
      element("found-note").textContent = note;
      element("found-note").hidden = !note;
    }
    renderStatus();
  };
  /** The results, or the way to them: a search for what the box holds, or back to the last results. */
  const renderFound = (query) => {
    element("found").hidden = !foundOpen;
    element("tree-region").hidden = foundOpen;
    element("object-count").hidden ||= foundOpen;
    element("search-app").hidden = !query || !canSearch();
    const more = element("search-more");
    const back = !query && !!found?.matches.length;
    more.hidden = foundOpen || !canSearch() || !(back || (query && treeHasMatches));
    more.textContent = back ? "Back to the results for “" + found.text + "”" : "Search the whole app for “" + query + "”";
  };
  const narrow = window.matchMedia("(max-width: 620px)");
  // The panel VS Code opens at the bottom is this low: the filter and the count go up beside the buttons, and the
  // heading goes, so that the height is left to the objects.
  const low = window.matchMedia("(max-height: 340px)");
  const filterBox = element("search").closest(".search-box");
  const countPlace = element("object-count").parentElement;
  const filterPlace = filterBox.nextElementSibling;
  const fitHeight = () => {
    const active = document.activeElement;
    document.body.classList.toggle("low", low.matches);
    if (low.matches) document.querySelector(".toolbar").append(filterBox, element("object-count"));
    else {
      filterPlace.before(filterBox);
      countPlace.append(element("object-count"));
    }
    // Moving the box takes the focus from it.
    if (filterBox.contains(active)) active.focus();
  };
  low.addEventListener("change", fitHeight);
  fitHeight();
  const setIcon = (icon, type, clrType) => {
    icon.className = "control-icon codicon codicon-" + WtkTreeLabels.iconFor(type, clrType);
    icon.dataset.kind =
      type === "Window"
        ? "window"
        : ["Button", "MenuItem", "Hyperlink"].includes(type)
          ? "action"
          : ["Edit", "Text", "ComboBox", "CheckBox"].includes(type)
            ? "input"
            : "container";
    icon.setAttribute("aria-hidden", "true");
  };
  let revealNote = "";
  const hint = (text) => {
    text = revealNote || text;
    element("hint").dataset.tone = "";
    element("hint").textContent = text;
    element("hint").hidden = !text;
  };
  const filter = () => {
    const query = element("search").value.trim().toLowerCase();
    let matches = 0;
    const visit = (parent) => {
      let any = false;
      for (const item of parent.children) {
        const entry = nodes.get(item.firstElementChild?.dataset.nodeId);
        if (!entry) { item.hidden = !!query; continue; }
        const childMatch = visit(entry.children);
        const ownMatch = entry.row.title.toLowerCase().includes(query);
        if (ownMatch) matches++;
        item.hidden = !!query && !ownMatch && !childMatch;
        const open = entry.open || (!!query && childMatch);
        entry.children.hidden = !open;
        if (entry.node.hasChildren) {
          entry.row.setAttribute("aria-expanded", String(open));
          entry.toggle.classList.toggle("codicon-chevron-down", open);
          entry.toggle.classList.toggle("codicon-chevron-right", !open);
          entry.toggle.setAttribute(
            "aria-label",
            (open ? "Collapse " : "Expand ") + entry.name,
          );
        }
        any = any || !item.hidden;
      }
      return any;
    };
    treeHasMatches = visit(element("tree"));
    joinWrappers();
    element("object-count").textContent = query ? matches + " of " + nodes.size : nodes.size + " loaded";
    renderStatus();
  };
  /**
   * An open panel or border that only holds one thing gives its row to it: Grid \u203a Border \u203a DockPanel.
   * Its name stays in that row and selects it. A wrapper that was selected keeps a row of its own from
   * then on, so the rows don't move again under the pointer.
   */
  const joinWrappers = () => {
    const focused = document.activeElement?.closest?.("#tree .node")?.dataset.nodeId;
    const query = element("search").value.trim().toLowerCase();
    const visit = (parent, level, wrappers) => {
      for (const item of parent.children) {
        const entry = nodes.get(item.firstElementChild?.dataset.nodeId);
        if (!entry) continue;
        if (entry.node.nodeId === selected) entry.apart = true;
        const only = entry.children.children.length === 1 ? nodes.get(entry.children.firstElementChild.firstElementChild?.dataset.nodeId) : undefined;
        const joined = !!only && !entry.root && !entry.apart && !entry.children.hidden && !coverage.has(entry.node.nodeId) &&
          !(query && entry.row.title.toLowerCase().includes(query)) && WtkTreeLabels.isWrapper(entry.node);
        item.classList.toggle("joined", joined);
        entry.row.setAttribute("aria-level", String(level));
        showJoined(entry, joined ? [] : wrappers);
        if (joined) {
          // The keyboard goes on from the row that took its place.
          if (entry.row.tabIndex === 0) { entry.row.tabIndex = -1; only.row.tabIndex = 0; }
        }
        visit(entry.children, joined ? level : level + 1, joined ? [...wrappers, entry] : []);
      }
    };
    visit(element("tree"), 1, []);
    if (focused && nodes.get(focused)?.row.parentElement.classList.contains("joined")) shownRow(focused)?.focus();
  };
  /** The row that shows an object: its own, or the one it shares. */
  const shownRow = (nodeId) => {
    let entry = nodes.get(nodeId);
    while (entry?.row.parentElement.classList.contains("joined")) entry = nodes.get(entry.children.firstElementChild?.firstElementChild?.dataset.nodeId);
    return entry?.row;
  };
  const showJoined = (entry, wrappers) => {
    const existing = entry.row.querySelector(".joined-names");
    const spoken = wrappers.map((wrapper) => WtkTreeLabels.shortType(wrapper.node));
    const state = JSON.stringify(wrappers.map((wrapper, at) => [wrapper.node.nodeId, spoken[at], boxOf.get(wrapper.node.nodeId)]));
    if (!wrappers.length) existing?.remove();
    else if (existing?.dataset.state !== state) {
      const names = document.createElement("span");
      names.className = "joined-names";
      names.dataset.state = state;
      wrappers.forEach((wrapper, at) => {
        const name = document.createElement("span");
        name.dataset.joinedId = wrapper.node.nodeId;
        name.textContent = spoken[at];
        name.title = "Select " + wrapper.name;
        const marker = wrapper.label.querySelector(".box-marker");
        if (marker) name.append(marker.cloneNode(true));
        const separator = document.createElement("span");
        separator.className = "separator";
        separator.textContent = "\u203a";
        names.append(name, separator);
      });
      if (existing) existing.replaceWith(names);
      else entry.icon.after(names);
    }
    const label = [...spoken, rowLabel(entry)].join(" \u203a ");
    if (entry.row.getAttribute("aria-label") !== label) entry.row.setAttribute("aria-label", label);
  };
  let picking = false;
  let selected;
  let suggestion;
  let selectedWpf = false; const isManaged = (source) => source === "wpf" || source === "winforms"; const nameKey = (source) => source === "winforms" ? "ControlName" : "x:Name"; const textKey = (source) => source === "winforms" ? "WinFormsControlText" : "WPFControlText";
  // -- The selected object: one section, shown by one view at a time ----------------------------
  // Spy shows it beside the tree until the Properties view is visible and ready; then Spy keeps only the tree.
  let propertiesShown = false;
  const ownerElsewhere = () => !propertiesView && document.body.classList.contains("properties-visible");
  // What kind of row is selected: a process, a top-level window, or an element inside a window.
  const selectionKind = () => {
    if (!selected) return "none";
    if (selected.startsWith("process:") || selectedProperties?.process) return "process";
    const entry = nodes.get(selected);
    if (entry) return nodes.get(entry.parentId)?.root ? "window" : "element";
    const above = (selectedProperties?.ancestors || []).filter((node) => node?.info?.controlType !== "Process");
    return selectedProperties?.info?.controlType === "Window" && !above.length ? "window" : "element";
  };
  // Only an element inside a window gets a locator: the button and Show all properties ask the same question.
  const locatorEligible = () => selectionKind() === "element";
  const wideSheet = () => { const width = element("selection-sheet").clientWidth; return !width || width >= 360; };
  // The groups of the section fold from their headings. What the user chose holds for every object selected after.
  const disclosures = {
    definitions: { button: "definitions-toggle", body: "definitions-pane", open: true },
    locator: { button: "locator-toggle", body: "locator-body", open: true },
  };
  let disclosureChoice = {};
  const setDisclosure = (name, open) => {
    const item = disclosures[name];
    item.open = open;
    const button = element(item.button);
    button.setAttribute("aria-expanded", String(open));
    const chevron = button.firstElementChild;
    if (chevron) chevron.className = "codicon codicon-chevron-" + (open ? "down" : "right");
    element(item.body).hidden = !open;
  };
  /** Opens or folds a group the way its content suggests, unless the user already chose. */
  const settleDisclosure = (name, open) => setDisclosure(name, disclosureChoice[name] ?? open);
  /** Records the user's choice; Spy and Properties fold the same way. */
  const chooseDisclosure = (name, open) => {
    disclosureChoice[name] = open;
    setDisclosure(name, open);
    if (selected) post("disclosure", { nodeId: selected, name, open });
  };
  for (const name of Object.keys(disclosures))
    element(disclosures[name].button).addEventListener("click", () => chooseDisclosure(name, !disclosures[name].open));
  /** The process an object belongs to, without .exe; empty when it is not known. */
  const processNameOf = (nodeId, ancestors) => {
    let entry = nodes.get(nodeId);
    while (entry && !entry.root) entry = nodes.get(entry.parentId);
    const exe = entry?.node.info.processName || entry?.node.info.name || ancestors?.find((node) => node?.info?.processName)?.info.processName || "";
    return String(exe).replace(/\.exe$/i, "");
  };
  const ancestorLabel = (node) => node?.info?.name || node?.identity?.xName || (isManaged(node?.source) && node?.info?.className?.split(/[.+]/).pop()) || node?.info?.controlType || node?.info?.automationId || "";
  /** The objects between the top-level window and the selection, from the host's list or the loaded tree. */
  const routeOf = (nodeId, ancestors) => {
    const treeRoute = [];
    for (let entry = nodes.get(nodeId); entry && treeRoute.length < 64; entry = nodes.get(entry.parentId)) treeRoute.unshift(entry.node);
    let route = (ancestors?.length ? ancestors : treeRoute.slice(0, -1)).filter((node) => node?.info?.controlType !== "Process");
    const windowIndex = route.findIndex((node) => node.info.controlType === "Window" || node.windowNode);
    if (windowIndex >= 0) route = route.slice(windowIndex + 1);
    return route;
  };
  const crumbPart = (parts, className) => {
    const span = document.createElement("span");
    span.className = className;
    parts.forEach((part, index) => {
      if (index) {
        const icon = document.createElement("span");
        icon.className = "codicon codicon-chevron-right";
        icon.setAttribute("aria-hidden", "true");
        span.append(icon);
      }
      const text = document.createElement("span");
      text.textContent = part;
      if (index === parts.length - 1) text.className = "crumb-own";
      span.append(text);
    });
    return span;
  };
  /** process › … › last two ancestors › object; at 300px the first and last two segments. The full route is the tooltip. */
  const setPath = (segments) => {
    const path = element("selection-path");
    path.replaceChildren();
    path.title = segments.length > 1 ? segments.join(" \u203a ") : "";
    if (segments.length < 2) return;
    const ancestors = segments.slice(1, -1);
    const wide = ancestors.length > 2 ? [segments[0], "\u2026", ...ancestors.slice(-2), segments.at(-1)] : segments;
    const narrow = segments.length > 3 ? [segments[0], "\u2026", ...segments.slice(-2)] : segments;
    path.append(crumbPart(wide, "crumb-wide"), crumbPart(narrow, "crumb-narrow"));
  };
  /** Name, type and path of the selected object. A process or window row has no path. */
  const renderIdentity = (nodeId, name, type, ancestors) => {
    element("selection-name").textContent = name;
    element("selection-type").textContent = type;
    setPath(selectionKind() === "element" ? [processNameOf(nodeId, ancestors), ...routeOf(nodeId, ancestors).map(ancestorLabel), name].filter(Boolean) : []);
  };
  const windowCount = (entry) => {
    const count = entry?.children ? [...entry.children.children].filter((item) => item.firstElementChild?.dataset?.nodeId).length : 0;
    return count === 1 ? "1 window" : count + " windows";
  };
  /** What the tree already knows about a row, shown while its details are read. */
  const renderProvisional = (nodeId) => {
    const entry = nodes.get(nodeId);
    selectionIcon(nodeId);
    if (!entry) { renderIdentity(nodeId, "", "", undefined); return; }
    const info = entry.node.info;
    if (entry.root) {
      element("selection-icon").className = "control-icon codicon codicon-gear";
      renderIdentity(nodeId, processNameOf(nodeId) || info.name, "Process \u00b7 " + windowCount(entry), undefined);
      return;
    }
    setIcon(element("selection-icon"), info.controlType, entry.node.identity?.type?.split(/[.+]/).pop());
    renderIdentity(nodeId, info.name || info.automationId || entry.name || info.className || info.controlType, info.controlType, undefined);
  };
  /** Which parts of the section the current object has. */
  const renderSelectionShape = () => {
    const kind = selectionKind();
    const known = kind !== "none";
    element("details-heading").hidden = !known;
    element("selection-summary").hidden = !known || !element("selection-name").textContent;
    element("highlight").hidden = kind === "process";
    element("definitions-group").hidden = !hasDetails || kind === "process";
    element("locator-panel").hidden = !hasDetails || !locatorEligible();
    element("preview-mode").hidden = kind !== "element";
    element("preview-single").hidden = kind === "element";
    // A preview belongs to the details: none while they load or after they fail.
    if (!hasDetails) element("object-preview").hidden = true;
  };
  const retrySelection = () => {
    if (!selected) return;
    detailsError = "";
    detailsFailure = undefined;
    detailsGone = false;
    post("select", { nodeId: selected, path: selectionPathFor(selected) });
  };
  let detailsGone = false;
  // The preview shows either the object alone (the default) or its window with the object
  // outlined; the choice stays while the selection changes.
  let previewMode = "element";
  const previewToggle = element("preview-toggle");
  let previewOpen = vscode.getState?.()?.previewOpen === true;
  const setPreviewOpen = (open) => {
    previewOpen = open;
    previewToggle.setAttribute("aria-expanded", String(open));
    element("preview-chevron").className = "codicon codicon-chevron-" + (open ? "down" : "right");
    element("preview-content").hidden = !open;
  };
  setPreviewOpen(previewOpen);
  previewToggle.addEventListener("click", () => {
    setPreviewOpen(!previewOpen);
    vscode.setState?.({ ...(vscode.getState?.() || {}), previewOpen });
  });
  let previewImages;
  let previewReason = "";
  const webpUrl = (value) =>
    typeof value === "string" && /^data:image\/webp;base64,[A-Za-z0-9+/]+={0,2}$/.test(value);
  const showPreview = (reason) => {
    const image = element("object-preview-image");
    // A window and the window around it are the same picture: a window row has one mode.
    const context = previewMode === "context" && selectionKind() === "element";
    element("preview-element").setAttribute("aria-pressed", String(!context));
    element("preview-context").setAttribute("aria-pressed", String(context));
    element("object-preview").hidden = false;
    const source = previewImages && (context ? previewImages.windowDataUrl : previewImages.elementDataUrl);
    element("preview-capture-state").textContent = source ? "Live" : "";
    image.hidden = !source;
    element("preview-open").disabled = !source;
    const status = element("object-preview-status");
    if (!source) {
      image.src = "";
      previewReason = reason || "";
      // Why there is no picture and what to do; anything technical after "Details:" is for the tooltip.
      const [text, ...details] = (reason || "No preview available.").split("\nDetails: ");
      status.textContent = text;
      status.title = details.join("\n");
      return;
    }
    if (image.src !== source) image.src = source;
    image.alt = context ? "The selected object outlined inside its window" : "The selected object";
    // The outline is drawn in the Highlight color setting, the same as Spy and the highlight commands.
    status.textContent = context ? "The object is outlined in the highlight color." : "";
    status.title = "";
  };
  const renderObjectPreview = (preview, reason) => {
    previewImages = preview && webpUrl(preview.elementDataUrl) && webpUrl(preview.windowDataUrl)
      ? {
        elementDataUrl: preview.elementDataUrl,
        windowDataUrl: preview.windowDataUrl,
      }
      : undefined;
    showPreview(reason);
  };
  const loadingPreview = () => {
    previewImages = undefined;
    showPreview("Capturing preview…");
  };
  // The built-in image viewer does the zooming and panning.
  const openPreview = () => {
    const source = previewImages && (previewMode === "context" ? previewImages.windowDataUrl : previewImages.elementDataUrl);
    if (source) post("openPreview", { view: previewMode === "context" ? "window" : "element", dataUrl: source });
  };
  // The picture fills the frame; one shown larger than it was captured keeps sharp pixels instead of blurring.
  element("object-preview-image").addEventListener("load", () => {
    const image = element("object-preview-image");
    const ratio = window.devicePixelRatio || 1;
    image.classList.toggle("magnified", image.naturalWidth / ratio < image.clientWidth && image.naturalHeight / ratio < image.clientHeight);
  });
  element("preview-retry").addEventListener("click", () => {
    if (propertiesView && selected) { loadingPreview(); post("retryPreview"); }
  });
  element("preview-open").addEventListener("click", openPreview);
  element("object-preview-image").addEventListener("click", openPreview);
  for (const [id, mode] of [["preview-element", "element"], ["preview-context", "context"]])
    element(id).addEventListener("click", () => {
      previewMode = mode;
      showPreview(previewReason);
    });
  // -- All properties: one list, sorted by name, in which nested values fold open ------------
  let currentProperties;
  let selectedProperties;
  const expandedProperties = new Set();
  const expandedManaged = new Set();
  const requestedManaged = new Set();
  let propertiesNodeId;
  const propertyToggles = new Map();
  const MAX_PROPERTY_DEPTH = 8;
  const MAX_PROPERTY_ROWS = 4000;
  const compareNames = (left, right) =>
    String(left.name).localeCompare(String(right.name), undefined, { sensitivity: "base", numeric: true });
  const scalarText = (value) =>
    value === null || value === undefined || value === ""
      ? "—"
      : typeof value === "string"
        ? value.slice(0, 2000)
        : typeof value === "number" || typeof value === "boolean"
          ? String(value)
          : "—";
  // Nested entries of an array keep their order; the named parts of an element are sorted.
  const nestedEntries = (entry) => {
    if (!Array.isArray(entry.children)) return [];
    const valid = entry.children.filter((child) => child && typeof child === "object" && typeof child.name === "string");
    return entry.kind === "array" ? valid : [...valid].sort(compareNames);
  };
  const propertySummary = (entry) => {
    const children = nestedEntries(entry);
    if (entry.kind === "array" && children.length)
      return children.every((child) => child.kind === "scalar")
        ? children.map((child) => scalarText(child.value)).join(", ").slice(0, 200)
        : children.length + (children.length === 1 ? " item" : " items");
    if (entry.kind === "object" && children.length) {
      const parts = Object.fromEntries(children.map((child) => [child.name, child.value]));
      return (
        [parts.ControlType, parts.Name ? '"' + parts.Name + '"' : ""].filter(Boolean).join(" ") || "element"
      );
    }
    if (entry.kind === "scalar") return scalarText(entry.value);
    return typeof entry.status === "string" ? entry.status.slice(0, 500) : "—";
  };
  const failedProperty = (entry, summary) => entry.kind === "error" || (entry.kind === "unavailable" && typeof entry.status === "string" && !!entry.status.trim() && !/^(?:not available|unavailable|not supported|unsupported|unknown|n\/a)[.!]?$/i.test(entry.status.trim()) && !/^not read\b/i.test(entry.status.trim())) || /^\s*[✗✘]/.test(summary);
  // The described properties plus any flat value the server sent without a description.
  const propertyEntries = (properties, inspection) => {
    const byName = new Map();
    if (Array.isArray(inspection))
      for (const entry of inspection)
        if (entry && typeof entry === "object" && typeof entry.name === "string") byName.set(entry.name, entry);
    if (properties && typeof properties === "object")
      for (const [name, value] of Object.entries(properties))
        if (!byName.has(name)) byName.set(name, { name, kind: "scalar", value });
    return [...byName.values()].sort(compareNames);
  };
  const propertyRow = (entry, depth, path, visible, children) => {
    const row = document.createElement("tr");
    row.className = "property-row" + (depth ? " nested" : "");
    row.dataset.depth = String(depth);
    row.dataset.path = path;
    row.hidden = !visible;
    row.style.setProperty("--depth", String(depth));
    const open = expandedProperties.has(path);
    row.dataset.expanded = children.length ? String(open) : "";
    const heading = document.createElement("th");
    heading.scope = "row";
    heading.title = path.split("/").join(" › ");
    // One flex row, so the arrow, the name and the count stay together however narrow the column.
    const head = document.createElement("div");
    head.className = "property-head";
    heading.append(head);
    if (depth) {
      const marker = document.createElement("span");
      marker.className = "nested-marker";
      marker.textContent = "\u21b3";
      marker.setAttribute("aria-hidden", "true");
      head.append(marker);
    }
    if (children.length) {
      const toggle = document.createElement("button");
      toggle.className = "property-toggle codicon " + (open ? "codicon-chevron-down" : "codicon-chevron-right");
      const action = (open ? "Hide " : "Show ") + children.length + " nested " +
        (children.length === 1 ? "property" : "properties") + " of " + entry.name;
      toggle.setAttribute("aria-expanded", String(open));
      toggle.setAttribute("aria-label", action);
      toggle.title = action;
      toggle.addEventListener("click", () => {
        if (open) expandedProperties.delete(path);
        else expandedProperties.add(path);
        renderAllProperties(path);
      });
      propertyToggles.set(path, toggle);
      head.append(toggle);
    } else if (!depth) {
      const spacer = document.createElement("span");
      spacer.className = "property-toggle-spacer";
      head.append(spacer);
    }
    const label = document.createElement("span");
    label.className = "property-name";
    label.textContent = entry.name;
    head.append(label);
    if (children.length) {
      const count = document.createElement("span");
      count.className = "property-count";
      count.textContent = "\u00b7 " + children.length + " nested";
      head.append(count);
    }
    const value = document.createElement("td");
    const summary = propertySummary(entry);
    value.textContent = failedProperty(entry, summary) ? "✗ Couldn't read" : summary;
    if (failedProperty(entry, summary)) { value.title = summary; value.classList.add("read-failure"); }
    const actions = document.createElement("td");
    actions.className = "property-actions";
    row.append(heading, value, actions);
    return row;
  };
  const renderAllProperties = (focusPath) => {
    const body = element("all-properties");
    body.replaceChildren();
    propertyToggles.clear();
    const entries = currentProperties
      ? propertyEntries(currentProperties.properties, currentProperties.inspection)
      : [];
    let rows = 0;
    let truncated = false;
    const walk = (entry, depth, path, visible) => {
      if (rows++ >= MAX_PROPERTY_ROWS) {
        truncated = true;
        return;
      }
      const children = depth < MAX_PROPERTY_DEPTH ? nestedEntries(entry) : [];
      body.append(propertyRow(entry, depth, path, visible, children));
      const open = expandedProperties.has(path);
      for (const child of children) walk(child, depth + 1, path + "/" + child.name, visible && open);
    };
    for (const entry of entries) walk(entry, 0, entry.name, true);
    if (truncated) {
      const note = document.createElement("tr");
      note.className = "property-row property-limit";
      const cell = document.createElement("td");
      cell.colSpan = 3;
      cell.className = "muted";
      cell.textContent = "Display limit reached: only the first " + MAX_PROPERTY_ROWS + " rows are shown.";
      note.append(cell);
      body.append(note);
    }
    propertyToggles.get(focusPath)?.focus?.();
  };
  // The one status line is drawn with the rest of the sidebar, from the tree's notice and the host's snapshot together.
  const renderWpfDetails = () => renderSidebar();
  element("wpf-details-attach").addEventListener("click", () => { if (selected && (nodes.get(selected)?.wpfMissing || nodes.get(selected)?.wpfBlocked)) post("treeAttach", { nodeId: selected }); else post("managedAttach"); });
  const showProperties = (properties) => {
    currentProperties = properties;
    renderAllProperties();
  };
  // The same filter applies to all rows of the active category, including managed values.
  let sidebarTab = "properties";
  // -- the Basic view: the rows the user pinned, kept in a user setting by the host ------------
  // Keys are "<group>/<row name>". Until the host's first state arrives nothing is known, so nothing is shown.
  let basicProperties;
  let basicDefaults = [];
  const BASIC_KEY = /^(Standard|Extended|\.NET|Win32 Window|UI Automation)\/[^\u0000-\u001f]{1,200}$/;
  const BASIC_ORDER = ["Standard", "Extended", ".NET", "Win32 Window", "UI Automation"];
  const sameKeys = (left, right) => left.length === right.length && left.every((key) => right.includes(key));
  const applyBasicState = (message) => {
    const keys = (list) => [...new Set(list.filter((key) => typeof key === "string" && BASIC_KEY.test(key)))];
    const next = Array.isArray(message.basicProperties) ? keys(message.basicProperties) : basicProperties;
    const defaults = Array.isArray(message.basicDefaults) ? keys(message.basicDefaults) : basicDefaults;
    if (next !== undefined && basicProperties !== undefined && sameKeys(next, basicProperties) && sameKeys(defaults, basicDefaults)) return;
    basicProperties = next;
    basicDefaults = defaults;
    renderSidebar();
  };
  /** Adds a row to the Basic view or removes it, and tells the host, which keeps the list. */
  const setBasic = (key, pinned) => {
    const current = basicProperties || [];
    basicProperties = pinned ? (current.includes(key) ? current : [...current, key]) : current.filter((item) => item !== key);
    renderSidebar();
    const pin = [...element("sidebar-rows").querySelectorAll(".sidebar-pin")].find((button) => button.dataset.key === key);
    (pin || element("sidebar-mode")).focus({ preventScroll: true });
    post("basicProperty", { key, pinned });
  };
  // Row icons for the Properties side bar, drawn inline so they match the chosen design exactly.
  const ROW_ICON_STROKE = 'fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round"';
  const rowIcon = (paths) => `<svg viewBox="0 0 16 16" class="row-icon" aria-hidden="true" focusable="false">${paths}</svg>`;
  const ROW_ICONS = {
    pin: (filled) => rowIcon(`<path d="M10.2 1.8l4 4-1.6.4-2.3 2.3.3 2.6-1 1L4 6.5l1-1 2.6.3 2.3-2.3z" fill="${filled ? "currentColor" : "none"}" stroke="currentColor" stroke-width="1.2" stroke-linejoin="round"/><path d="M6.2 9.8L2.2 13.8" ${ROW_ICON_STROKE}/>`),
    pencil: rowIcon(`<path d="M11.3 2.2l2.5 2.5-7.6 7.6-3.2.7.7-3.2zM9.8 3.7l2.5 2.5" ${ROW_ICON_STROKE}/>`),
    chevronRight: rowIcon(`<path d="M6 3.5L10.5 8 6 12.5" ${ROW_ICON_STROKE}/>`),
    chevronDown: rowIcon(`<path d="M3.5 6L8 10.5 12.5 6" ${ROW_ICON_STROKE}/>`),
    play: rowIcon('<path d="M4.5 2.8v10.4L13 8z" fill="currentColor" stroke="currentColor" stroke-width="1.3" stroke-linejoin="round"/>'),
    ok: rowIcon(`<path d="M3 8.5L6.5 12 13 4.5" ${ROW_ICON_STROKE}/>`),
    failed: rowIcon(`<path d="M8 2.2a5.8 5.8 0 1 0 0 11.6A5.8 5.8 0 0 0 8 2.2M8 5v3.6M8 11v.1" ${ROW_ICON_STROKE}/>`),
    refresh: rowIcon(`<path d="M13 8a5 5 0 1 1-1.6-3.7" ${ROW_ICON_STROKE}/><path d="M11.8 1.8v2.8H9" ${ROW_ICON_STROKE}/>`),
  };
  const basicPin = (name, key, pinned) => {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "sidebar-pin";
    button.innerHTML = ROW_ICONS.pin(pinned);
    button.dataset.key = key;
    button.setAttribute("aria-pressed", String(pinned));
    const label = pinned ? "Remove " + name + " from Basic view" : "Show " + name + " in Basic view";
    button.setAttribute("aria-label", label);
    button.title = label;
    button.addEventListener("click", (event) => { event.stopPropagation(); setBasic(key, !pinned); });
    return button;
  };
  /** Whether a row can be pinned: it has a stable key, which every row of these groups has except the derived ones. */
  const pinnable = (groupName, item) => sidebarTab === "properties" && BASIC_ORDER.includes(groupName) && !item.action && !item.noMenu
    && (groupName === ".NET" ? item.depth === 1 : groupName === "UI Automation" ? item.pin === true : true);
  const rowItems = new Map();
  const displayValue = (item) => item.value === undefined || item.value === null ? "Unknown" : item.value === "" ? ((item.name === "WPFControlText" || item.name === "WinFormsControlText") ? "(empty)" : '""') : String(item.value);
  // The tooltip of a row's name: the name, then what the row's description adds to the visible name and value.
  const TOOLTIP_SKIP = new Set(["Name", "Value", "Group", "Category"]);
  const rowTooltip = (item) => {
    const lines = (item.description || [])
      .filter(([label, value]) => !TOOLTIP_SKIP.has(label) && value !== undefined && value !== null && value !== "")
      .slice(0, 8)
      .map(([label, value]) => {
        const text = String(value).replace(/\s+/g, " ").trim();
        const short = text.length > 160 ? text.slice(0, 157) + "…" : text;
        return label === "Meaning" ? short : `${label}: ${short}`;
      });
    return [item.name, ...(item.writable ? ["Settable: yes"] : []), ...lines].join("\n");
  };
  // What each Standard row means, in one line.
  const STANDARD_MEANING = {
    ChildCount: "How many direct children the object has in the tree.",
    Enabled: "Whether the control accepts input (UI Automation IsEnabled).",
    Exists: "True while the object is alive in the target application.",
    FullName: "The label chain from the process down to this object. Pass it to from_label to resolve this object in code.",
    Height: "Height of the bounding rectangle, in pixels.",
    Left: "Distance from the left edge of the containing window to this object's left edge, in pixels. A window reports its position on the screen.",
    Label: "The label of this object among its siblings: the arguments a WPFObject or Window step of the Python library needs to select it. Objects outside that grammar show their x:Name, Name or UI Automation name.",
    Parent: "The object this one belongs to in the tree.",
    ScreenLeft: "Distance from the left edge of the screen to the object's left edge, in pixels.",
    ScreenTop: "Distance from the top edge of the screen to the object's top edge, in pixels.",
    Top: "Distance from the top edge of the containing window to this object's top edge, in pixels. A window reports its position on the screen.",
    Visible: "Whether the object is shown (its Visibility is Visible).",
    VisibleOnScreen: "Whether the object is inside the visible part of the screen.",
    Width: "Width of the bounding rectangle, in pixels.",
    ClrFullClassName: "The full .NET type name of the object.", ClrClassName: "The .NET type name of the object, without its namespace.",
    WPFControlName: "The x:Name (FrameworkElement.Name). find(..., \"WPFControlName\", ...) matches this value.", WinFormsControlName: "The control's Name property.",
    WPFControlOrdinalNo: "The column display position for grid cells and column headers; otherwise the position among siblings of the same type.",
    WPFControlText: "The text the control shows.", WinFormsControlText: "The text the control shows.",
  };
  const standardDescription = (name, value) => [["Name", name], ["Value", value === undefined || value === null ? "Unknown" : value === "" ? '""' : String(value)], ["Group", "Standard"], ["Meaning", STANDARD_MEANING[name]]];
  // -- Win32 window: what the system reports for the HWND behind a node ----------------------
  const LOADING_ALL = "Reading more properties\u2026";
  const hexText = (value, width = 8) => "0x" + (Number(value) >>> 0).toString(16).toUpperCase().padStart(width, "0");
  const handleText = (value) => value ? hexText(value) + " (" + value + ")" : "None";
  const styleText = (styles, unknown) => { const parts = (styles || []).map((style) => style.name); if (unknown) parts.push(hexText(unknown)); return parts.length ? parts.join(" | ") : "(none)"; };
  const styleLines = (styles, unknown) => [...(styles || []).map((style) => [style.name, hexText(style.value)]), ...(unknown ? [["Unnamed bits", hexText(unknown)]] : [])];
  const rectText = (rect) => rect ? `${rect.left}, ${rect.top}, ${rect.width} \u00d7 ${rect.height}` : undefined;
  const WINDOW_MEANING = {
    "Window Class": "The registered window class of the HWND (GetClassName), such as Edit, Button or #32770 for a dialog.",
    "Control ID": "The dialog control ID (GetDlgCtrlID). Only child windows have one.",
    Text: "The window text: GetWindowText, falling back to WM_GETTEXT with a short timeout. Never read from password boxes.",
    Handle: "The window handle (HWND), in hexadecimal and decimal.",
    Styles: "The window styles (WS_*) followed by the styles of the window class (BS_*, ES_*, SS_*, CBS_*, LBS_*, DS_*...). Bits without a name are shown in hexadecimal.",
    "Raw Style": "The raw GWL_STYLE value.",
    "Extended Styles": "The extended window styles (WS_EX_*).",
    "Raw Extended Style": "The raw GWL_EXSTYLE value.",
    "Process ID": "The process that owns the window.",
    "Thread ID": "The thread that created the window.",
    "Owner Window": "The owner (GW_OWNER); None when the window is not owned.",
    "Parent Window": "The parent (GetAncestor with GA_PARENT); None for a top-level window.",
    "Window Rect": "GetWindowRect in screen pixels: left, top, width \u00d7 height.",
    "Client Rect": "GetClientRect: the client area, measured from its own origin.",
    "Window Visible": "IsWindowVisible: the window and all its parents have WS_VISIBLE.",
    "Window Enabled": "IsWindowEnabled: the window does not have WS_DISABLED.",
    Topmost: "Whether WS_EX_TOPMOST is set.",
    DPI: "The window's dots per inch (GetDpiForWindow); 96 is 100% scaling.",
  };
  const windowRows = (w, basic) => {
    const controlId = w.controlId === undefined ? undefined : `${w.controlId} (${hexText(w.controlId, 1)})`;
    const lines = { Styles: styleLines(w.styles, w.unknownStyle), "Extended Styles": styleLines(w.exStyles, w.unknownExStyle) };
    const table = {
      "Window Class": w.className, "Control ID": controlId, Text: w.text, Handle: handleText(w.handle), Styles: styleText(w.styles, w.unknownStyle),
      "Raw Style": hexText(w.rawStyle), "Extended Styles": styleText(w.exStyles, w.unknownExStyle), "Raw Extended Style": hexText(w.rawExStyle),
      Index: w.index, Unicode: w.unicode, "Process ID": w.processId, "Thread ID": w.threadId, "Owner Window": handleText(w.owner), "Parent Window": handleText(w.parent),
      "Window Rect": rectText(w.rect), "Client Rect": rectText(w.clientRect), "Window Visible": w.visible, "Window Enabled": w.enabled, Topmost: w.topmost, DPI: w.dpi,
    };
    const names = basic ? ["Window Class", "Control ID", "Text", "Handle", "Styles"] : Object.keys(table);
    return names.filter((name) => table[name] !== undefined).map((name) => ({
      name, value: table[name],
      description: [["Name", name], ["Value", table[name]], ["Group", "Win32 Window"], ["Meaning", WINDOW_MEANING[name]], ...(lines[name] || [])],
    }));
  };
  const redactedLabel = (name, value) => value.redactionRule === "identity" ? (name === "Password" || name === "SecurePassword" ? "Hidden: password." : "Hidden: WinTestKit can't check whether this value is secret.") : "Hidden by your redaction settings.";
  /** What a .NET row shows as its value: the value itself, or the real reason there is none. */
  function managedValueText(row) {
    const v = row.value;
    if (row.text !== undefined) return row.text;
    if (!v) return row.autoStatus === "timed out" ? "(timed out)" : row.autoStatus === "unavailable" ? "(unavailable)" : row.autoStatus === "declined" ? "Not read (automatic reading is off)" : row.autoStatus ? `(${row.autoStatus})` : "Not read";
    if (v.status === "ok") return v.kind === "null" ? "(Null Object)" : v.scalar !== undefined ? (v.scalar === "" ? '""' : String(v.scalar)) : ["object", "array"].includes(v.kind) ? "(Object)" : v.runtimeType || v.kind || "ok";
    if (v.status === "exception") return getterFailureText(v);
    if (v.status === "timeout") return "(timed out)";
    if (v.status === "redacted") return redactedLabel(row.member.name, v);
    if (v.status === "truncated") return `${v.scalar ?? ""} (truncated at ${v.truncatedAt})`;
    if (v.status === "cycle") return "(cycle)";
    if (v.status === "nullIntermediate") return "null";
    return `(${v.status})`;
  }
  const rowByKey = (key) => [...element("sidebar-rows").querySelectorAll("tr.sidebar-row")].find((row) => row.dataset.key === key);
  const sidebarBody = element("sidebar-rows");
  const rowOf = (event) => event.target.closest?.("tr.sidebar-row") || null;
  const copyToast = element("copy-toast"), copyAnnouncer = element("copy-announcer");
  let copyTimers = [];
  let copiedCell;
  /** A small label beside the pointer (or the cell, for a keyboard copy), kept inside the window; it fades after about a second. */
  function showCopied(text, cell, anchor) {
    const rect = cell.getBoundingClientRect();
    const at = anchor || { x: rect.left, y: rect.top };
    copyTimers.forEach(clearTimeout);
    copyToast.textContent = text;
    copyToast.hidden = false;
    copyToast.classList.remove("fading");
    const margin = 4;
    const left = Math.max(margin, Math.min(at.x + 12, window.innerWidth - copyToast.offsetWidth - margin));
    const top = Math.max(margin, Math.min(at.y + 14, window.innerHeight - copyToast.offsetHeight - margin));
    copyToast.style.left = Math.round(left) + "px";
    copyToast.style.top = Math.round(top) + "px";
    copyAnnouncer.textContent = text;
    copiedCell?.classList.remove("copied");
    copiedCell = cell;
    cell.classList.add("copied");
    copyTimers = [
      setTimeout(() => copyToast.classList.add("fading"), 700),
      setTimeout(() => { copyToast.hidden = true; copyToast.classList.remove("fading"); copyAnnouncer.textContent = ""; copiedCell?.classList.remove("copied"); copiedCell = undefined; }, 1000),
    ];
  }
  function copyCell(item, cell, name = false, anchor) {
    const menu = item.menu || {};
    if (name) post("copy", { text: menu.name ?? item.name });
    else {
      if (item.value === undefined || item.value === null || menu.copyValue === false) return;
      if (menu.address) post("managedCopy", { kind: "value", ...menu.address });
      else post("copy", { text: displayValue(item) });
    }
    showCopied(name ? "Name copied" : "Value copied", cell, anchor);
  }
  sidebarBody.addEventListener("click", (event) => {
    const row = rowOf(event), item = row && rowItems.get(row.dataset.key);
    if (!item) return;
    if (event.target.closest("button, a, input, select, textarea")) return;
    if (item.press) { item.press(); return; }
    const cell = event.target.closest("th, td"), anchor = { x: event.clientX, y: event.clientY };
    if (cell === row.cells[0]) copyCell(item, cell, true, anchor);
    else if (cell === row.cells[1]) copyCell(item, cell, false, anchor);
  });
  sidebarBody.addEventListener("keydown", (event) => {
    const row = rowOf(event);
    if (!row || event.target !== row) return;
    const item = rowItems.get(row.dataset.key);
    if (!item) return;
    if (item.live) {
      if (event.key === "Enter") { event.preventDefault(); item.press(); }
      else if (event.ctrlKey && event.key.toLowerCase() === "c") { event.preventDefault(); copyCell(item, row.cells[0], true); }
      return;
    }
    if (event.key === "Enter" || (event.ctrlKey && event.key.toLowerCase() === "c")) { event.preventDefault(); copyCell(item, row.cells[1]); }
  });
  const sidebarActions = element("sidebar-actions");
  for (const [id, field] of [["sidebar-copy-chain", "chain"], ["sidebar-copy-code", "code"]]) {
    element(id).addEventListener("click", () => { sidebarActions.open = false; sidebarActions.querySelector("summary").focus(); if (labelCopy[field]) post("copy", { text: labelCopy[field] }); });
  }
  for (const [id, type, payload] of [["sidebar-detach", "managedDetach"], ["sidebar-refresh", "managedRefresh"], ["sidebar-export", "managedCopy", { kind: "export" }]]) {
    element(id).addEventListener("click", () => { sidebarActions.open = false; sidebarActions.querySelector("summary").focus(); post(type, payload); });
  }
  document.addEventListener("click", (event) => { if (sidebarActions.open && !sidebarActions.contains(event.target)) sidebarActions.open = false; });
  const actionItems = () => [...sidebarActions.querySelectorAll('[role="menuitem"]')].filter((item) => !item.disabled);
  sidebarActions.addEventListener("toggle", () => {
    sidebarActions.querySelector("summary")?.setAttribute("aria-expanded", String(sidebarActions.open));
    if (sidebarActions.open) actionItems()[0]?.focus();
  });
  sidebarActions.querySelector("summary")?.addEventListener("click", (event) => {
    event.preventDefault(); sidebarActions.open = !sidebarActions.open;
    if (sidebarActions.open) actionItems()[0]?.focus();
    else sidebarActions.querySelector("summary").focus();
  });
  sidebarActions.addEventListener("keydown", (event) => {
    if (event.target === sidebarActions.querySelector("summary") && !sidebarActions.open && ["ArrowDown", "ArrowUp"].includes(event.key)) {
      event.preventDefault(); sidebarActions.open = true;
      const items = actionItems(); (event.key === "ArrowDown" ? items[0] : items.at(-1))?.focus(); return;
    }
    if (!sidebarActions.open || !["ArrowDown", "ArrowUp", "Home", "End"].includes(event.key)) return;
    const items = actionItems();
    if (!items.length) return;
    event.preventDefault();
    const at = items.indexOf(document.activeElement);
    items[event.key === "Home" ? 0 : event.key === "End" ? items.length - 1 : (at + (event.key === "ArrowDown" ? 1 : -1) + items.length) % items.length].focus();
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && sidebarActions.open) { sidebarActions.open = false; sidebarActions.querySelector("summary").focus(); }
  });
  let sidebarShowAll = vscode.getState?.()?.sidebarShowAll === true;
  let sidebarCollapsed = vscode.getState?.()?.sidebarCollapsed || {};
  const fieldGroups = [[false, "Instance fields"], [true, "Static fields"]];
  const sidebarSearch = element("sidebar-search");
  const sidebarTabs = ["properties", "fields", "methods"].map((name) => element("sidebar-tab-" + name));
  // What the Methods tab lists: what the user can do with the object, or the methods of its .NET type.
  let methodsList = vscode.getState?.()?.methodsList === "net" ? "net" : "actions";
  let inputSelection;
  const inputResults = new Map();
  // The options under a row by key: whether they show, and what was entered. They survive the redraws that follow every snapshot.
  const optionForms = new Map();
  // The options that were just opened: they fade in once.
  let openedOptions;
  // What the host listed for `nodeId`: `actions`, or the `reason` there are none. Neither while it is asked.
  let liveActions;
  // The action that is running in the app, and how the last one went.
  let liveRun, liveOutcome;
  let liveRunId = Date.now();
  // The options that wait for a drop target, and the .NET method that waits for its confirmation.
  let dropPick, invokedMethod;
  const resetOptions = () => { optionForms.clear(); inputResults.clear(); openedOptions = liveActions = liveRun = liveOutcome = dropPick = invokedMethod = undefined; };
  const optionForm = (key) => { let form = optionForms.get(key); if (!form) optionForms.set(key, form = { open: false, values: {} }); return form; };
  const optionPart = (key, part) => [...sidebarBody.querySelectorAll("tr.option-row [data-part]")].find((node) => node.dataset.part === part && node.closest("tr").dataset.for === key);
  function showOptions(key, open) {
    const form = optionForm(key);
    form.open = open; form.problem = undefined; openedOptions = open ? key : undefined;
    renderSidebar();
  }
  function closeOptions(key) {
    showOptions(key, false);
    [...sidebarBody.querySelectorAll("tr.sidebar-row")].find((row) => row.dataset.options === key)?.querySelector('[data-part="toggle"]')?.focus();
  }
  /** Runs a row with what its options say. A value that is still missing opens them, and pressing again marks it. */
  function runOptions({ key, fields }, read, run) {
    const form = optionForm(key), { problem, args } = read(fields, form.values, form.open);
    if (problem) {
      form.problem = problem.missing && !form.open ? undefined : problem;
      if (!form.open) { form.open = true; openedOptions = key; }
      renderSidebar();
      optionPart(key, problem.part)?.focus();
      return;
    }
    form.problem = undefined;
    run(args, form.values);
  }
  /** The chevron of a row with options. */
  const optionToggle = ({ key, fields }, name) => {
    if (!fields.length) return undefined;
    const open = !!optionForms.get(key)?.open;
    return { expanded: open, label: (open ? "Hide" : "Show") + " the options of " + name, run: () => showOptions(key, !open) };
  };
  /** The rows under a row: its options, lined up with its name, and how it went. */
  function optionRows({ key, fields, run, status }) {
    const form = optionForm(key), rows = [];
    const add = (className) => { const row = document.createElement("tr"); row.className = className; row.dataset.for = key; rows.push(row); return row; };
    if (form.open) for (const field of fields) {
      const row = add("option-row"), name = document.createElement("th"), value = document.createElement("td");
      name.scope = "row"; name.textContent = field.label; name.title = field.hint || field.label; value.colSpan = 2;
      value.append(WtkActions.control(field, form.values, { run, problem: form.problem, picking: dropPick === key, pick: () => post(dropPick === key ? "stopPick" : "pickDropTarget", dropPick === key ? {} : { nodeId: propertiesNodeId }) }));
      row.append(name, value);
    }
    const shown = form.problem ? { ok: false, text: form.problem.text } : status;
    if (shown) {
      const row = add("option-row option-result"), cell = document.createElement("td"), line = document.createElement("div"), text = managedNode("span", shown.text);
      cell.colSpan = 3; line.className = "option-status " + (shown.busy ? "busy" : shown.ok ? "ok" : "failed"); line.setAttribute("role", "status");
      line.innerHTML = shown.busy ? ROW_ICONS.refresh : shown.ok ? ROW_ICONS.ok : ROW_ICONS.failed; text.className = "option-status-text";
      if (shown.details) { const details = managedNode("small", shown.details); text.append(details); }
      line.append(text);
      if (shown.duration !== undefined) { const time = managedNode("span", shown.duration < 0.1 ? "< 0.1 s" : shown.duration.toFixed(1) + " s"); time.className = "option-status-time"; line.append(time); }
      cell.append(line); row.append(cell);
    }
    rows[0]?.classList.add("first"); rows.at(-1)?.classList.add("last");
    for (const row of rows) {
      if (openedOptions === key) row.classList.add("opened");
      row.addEventListener("keydown", (event) => { if (event.key === "Escape" && form.open) { event.preventDefault(); event.stopPropagation(); closeOptions(key); } });
    }
    return rows;
  }
  /** One action: what it does as its value, and a button that performs it in the app. */
  function actionItem({ type, range }, name) {
    const action = WtkActions.describe(type, name, range);
    if (!action) return undefined;
    const key = "act:" + name, options = { key, fields: action.fields, run: () => { if (!liveRun) runOptions(options, WtkActions.read, perform); },
      status: liveRun?.key === key ? { busy: true, text: "Running\u2026" } : liveOutcome?.key === key ? liveOutcome : undefined };
    const perform = (args, values) => {
      liveOutcome = undefined; liveRun = { id: ++liveRunId, key, sentence: action.done(args, values) };
      post("liveAct", { id: liveRun.id, nodeId: propertiesNodeId, action: name, arguments: args });
      renderSidebar();
    };
    return { name, display: action.label, value: action.what, tooltip: action.what, live: true, options, toggle: optionToggle(options, name),
      press: () => { if (action.fields.length) showOptions(key, !optionForm(key).open); },
      invoke: { enabled: true, busy: !!liveRun, title: "Run", label: "Run " + name } };
  }
  /** Asks what the user can do with the selected object, unless that was asked for this selection. */
  function requestActions() {
    if (tutorialView || !selectedProperties || selectedProperties.process || !propertiesNodeId) return;
    if (liveActions && liveActions.nodeId === propertiesNodeId && !liveActions.stale) return;
    // The list on screen stays until the new one is here.
    liveActions = { nodeId: propertiesNodeId, actions: liveActions?.nodeId === propertiesNodeId ? liveActions.actions : undefined };
    post("liveActions", { nodeId: propertiesNodeId });
  }
  function finishAction(message) {
    if (liveRun?.id !== message.id) return;
    const [reason, details] = String(message.message || "It didn't work.").split("\nDetails: "), ok = message.status === "passed";
    liveOutcome = { key: liveRun.key, ok, text: ok ? liveRun.sentence : reason, details: ok ? undefined : details, duration: message.duration };
    liveRun = undefined;
    copyAnnouncer.textContent = liveOutcome.text;
    // A slider has another value now.
    if (ok && liveActions?.actions?.range) liveActions.stale = true;
    renderSidebar();
  }
  function finishDropPick(message) {
    const key = "act:drag_to", form = optionForm(key);
    dropPick = message.picking ? key : undefined;
    if (message.nodeId !== propertiesNodeId) return;
    if (message.node) { form.values.target = { nodeId: message.node.nodeId, label: nodes.get(message.node.nodeId)?.name || WtkTreeLabels.labelsFor([message.node])[0] }; form.problem = undefined; }
    else if (message.reason) form.problem = { part: "target", text: message.reason };
    renderSidebar();
  }
  const netMethodsShown = () => sidebarTab === "methods" && methodsList === "net";
  /** Changes the tab or the list. The host reads the .NET methods only while they show. */
  function changeList(change) {
    const before = netMethodsShown();
    change();
    if (netMethodsShown() !== before) post("managedMethods", { action: before ? "deactivate" : "activate" });
    renderSidebar();
  }
  const INVOKE_CONFIRM = "Waiting for confirmation or the result\u2026";
  /** Type names without their namespaces, also inside generic arguments and arrays. */
  const shortTypes = (text) => String(text || "").replace(/[\w`]+(?:[.+][\w`]+)+/g, (name) => name.split(/[.+]/).pop()).replace(/`\d+/g, "");
  const methodLabel = (method) => method.name + "(" + (method.parameters || []).map((parameter) => (parameter.isOut ? "out " : "") + parameter.type + " " + parameter.name).join(", ") + ")";
  /** A property or helper that takes an index: its value shows once the index is entered. */
  function inputRow(method, label, helper, reason) {
    const key = (helper ? "helper:" + method.name : "index:" + method.memberKey), result = inputResults.get(key);
    const options = { key, fields: WtkActions.parameterFields(method.parameters), run: () => runOptions(options, WtkActions.readParameters, (args) => {
      inputResults.set(key, { reading: true });
      if (helper) post("helperRead", { name: method.name, arguments: args.map((arg) => Number(arg.text)) });
      else post("managedIndexRead", { memberKey: method.memberKey, arguments: args });
      renderSidebar();
    }) };
    return { name: label, value: result?.reading ? "reading\u2026" : result?.error || result?.value, error: !!result?.error, tooltip: reason, options,
      toggle: reason ? undefined : optionToggle(options, label), press: reason ? undefined : () => showOptions(key, !optionForm(key).open),
      invoke: { enabled: !reason, reason, title: "Read", label: "Read " + label } };
  }
  /** A property's own getter, whose value the Properties tab shows, or its setter. */
  const isGetter = (method) => /(?:^|\.)get_/.test(method.name), isSetter = (method) => /(?:^|\.)set_/.test(method.name);
  /** Why the Spy can never call a method, or nothing. */
  function uncallable(method) {
    const parameters = method.parameters || [];
    return method.unsupportedReason || (parameters.length > 16 ? "more than 16 parameters" : parameters.some((parameter) => parameter.isOut) ? "out parameters are not supported" : "");
  }
  /** Whether a method can be called now, or the reason it cannot. */
  function invokeAvailability(method, methods) {
    const reason = uncallable(method) || (methods.status !== "ready" ? "the method list is not loaded" : !methods.canInvoke ? "method calls are off; detach and attach again" : "");
    return reason ? { enabled: false, reason: `This method cannot be called: ${reason.replace(/[.]+$/, "")}.` } : { enabled: true };
  }
  /** One Methods row: the return type and flags as its value, everything else in the description and the row menu. */
  function methodItem(method, methods) {
    const label = methodLabel(method), availability = invokeAvailability(method, methods), invocation = methods.invocation && methods.invocation.key === method.key ? methods.invocation.text : "";
    const access = String(method.visibility || "").replace(/([a-z])([A-Z])/g, "$1 $2").toLowerCase();
    const flags = [access, method.isStatic ? "static" : "instance"].filter(Boolean).join(" ");
    const display = method.name + shortTypes(label.slice(method.name.length)), returned = invocation.startsWith("Result: ");
    const options = { key: "net:" + method.key, fields: availability.enabled ? WtkActions.parameterFields(method.parameters) : [],
      run: () => { if (!methods.invoking) runOptions(options, WtkActions.readParameters, (args) => { invokedMethod = method.key; post("managedInvoke", { memberKey: method.key, arguments: args }); }); },
      status: methods.invoking && invokedMethod === method.key ? { busy: true, text: INVOKE_CONFIRM } : invocation ? { ok: returned, text: returned && method.returnType === "System.Void" ? "Completed" : invocation } : undefined };
    return {
      name: label, method, display, options, toggle: optionToggle(options, display),
      value: shortTypes(method.returnType),
      countLabel: method.visibility === "public" ? "" : access,
      tooltip: [method.declaringType, method.unsupportedReason].filter(Boolean).join("\n"),
      description: [["Name", method.name], ["Signature", `${method.returnType} ${method.declaringType}.${label}`], ["Returns", method.returnType], ["Declaring type", method.declaringType], ["Access", flags], ["Why this method cannot be called", method.unsupportedReason], ["Invocation", availability.enabled ? "available" : availability.reason], returned ? ["Result", invocation.slice(8)] : ["Outcome", invocation]],
      invoke: { ...availability, busy: !!methods.invoking, title: "Invoke\u2026", label: "Invoke " + display },
    };
  }
  // -- Bindings: one row per bound property, expandable to the details of the binding ---------
  // Open bindings by key (member key plus the child indexes); empty values, absent values and default flags get no row.
  const expandedBindings = new Set();
  const BINDING_SCOPE = "bindings";
  const bindingSummary = (binding) => [binding.kind, binding.status, binding.path || ""].join("; ");
  const BINDING_FLAGS = [["notifyOnSourceUpdated", "NotifyOnSourceUpdated"], ["notifyOnTargetUpdated", "NotifyOnTargetUpdated"], ["notifyOnValidationError", "NotifyOnValidationError"], ["validatesOnDataErrors", "ValidatesOnDataErrors"], ["validatesOnExceptions", "ValidatesOnExceptions"]];
  /** The rows of one binding, and when it is open the detail rows below it, children of Multi- and PriorityBindings nested. */
  function bindingRows(info, member) {
    const rows = [], objects = managedSnapshot?.bindingObjects || [], group = { category: "binding", isStatic: false };
    // A binding's object rows are not members: they have no locator and cannot be pinned.
    const scrub = (row) => row;
    const walk = (binding, path, name) => {
      const key = info.memberKey + path.map((index) => "/" + index).join(""), open = expandedBindings.has(key), summary = bindingSummary(binding);
      rows.push({ category: "binding", name, value: summary, description: [["Name", name], ["Value", summary], ["Kind", binding.kind], ["Status", binding.status]], menu: { name, copyValue: true },
        toggle: { expanded: open, label: (open ? "Hide" : "Show") + " the details of " + name, run: () => { if (!expandedBindings.delete(key)) expandedBindings.add(key); renderSidebar(); } } });
      if (!open) return;
      const prefix = name + ".";
      const add = (label, value) => { if (value !== undefined && value !== null && value !== "") rows.push({ category: "binding", name: prefix + label, value: String(value), description: [["Name", label], ["Value", String(value)], ["Binding", name]], menu: { name: label, copyValue: true } }); };
      const addValue = (label, field) => {
        const value = binding[field]; if (!value) return;
        const object = objects.find((item) => item.binding?.memberKey === info.memberKey && item.binding.field === field && item.binding.path.join("/") === path.join("/"));
        if (!object) { add(label, managedValueText({ value, member: { name: label } })); return; }
        const flat = managedRows(false, { rows: [object], scope: BINDING_SCOPE, prefix, group }).map(scrub);
        rows.push(...flat);
      };
      const relative = binding.relativeSource;
      add("Mode", binding.mode); add("UpdateSourceTrigger", binding.updateSourceTrigger);
      add("Path", binding.path); add("XPath", binding.xPath); add("ElementName", binding.elementName);
      if (relative) add("RelativeSource", [relative.mode, relative.ancestorType, relative.ancestorLevel !== undefined ? "level " + relative.ancestorLevel : ""].filter(Boolean).join("; "));
      add("Source", binding.sourceType); add("Converter", binding.converterType);
      addValue("ConverterParameter", "converterParameter");
      if (binding.converterCulture !== undefined) add("ConverterCulture", binding.converterCulture === "" ? "(invariant)" : binding.converterCulture);
      add("StringFormat", binding.stringFormat);
      addValue("FallbackValue", "fallbackValue"); addValue("TargetNullValue", "targetNullValue");
      if (binding.delay) add("Delay", binding.delay + " ms");
      add("BindingGroupName", binding.bindingGroupName);
      if (binding.isAsync) add("IsAsync", "true");
      for (const [field, label] of BINDING_FLAGS) if (binding[field]) add(label, "true");
      if (binding.validatesOnNotifyDataErrors === false) add("ValidatesOnNotifyDataErrors", "false");
      if (binding.validationRules?.length) add("ValidationRules", binding.validationRules.join(", "));
      if (binding.hasUpdateSourceExceptionFilter) add("UpdateSourceExceptionFilter", "set");
      if (binding.activeChildIndex !== undefined) add("ActiveBinding", "child " + binding.activeChildIndex);
      addValue("DataItem", "dataItem"); addValue("ResolvedSource", "resolvedSource");
      add("ResolvedSourcePropertyName", binding.resolvedSourcePropertyName);
      if (binding.hasError) add("HasError", "true");
      if (binding.hasValidationError) add("HasValidationError", "true");
      add("Error", (binding.validationErrors || []).join("; "));
      (binding.children || []).forEach((child, index) => walk(child, [...path, index], `${prefix}Bindings[${index}]`));
    };
    walk(info, [], member.name);
    return rows;
  }
  // -- Style, templates and resources: the rows of ".NET > Style and template" and ".NET > Resources" ------------
  // The agent reads these without running application code. Triggers, templates and the like open to what they hold; an object value
  // (a setter value, a template part, a resource, the templated parent) expands through the member flow in the "styling" scope.
  const expandedStyling = new Set();
  const STYLING_SCOPE = "styling";
  const lastSegment = (name) => String(name ?? "").split(".").pop();
  const TRIGGER_LABELS = { trigger: "Trigger", dataTrigger: "DataTrigger", multiTrigger: "MultiTrigger", multiDataTrigger: "MultiDataTrigger", eventTrigger: "EventTrigger", other: "Trigger" };
  /** A target type and the key it is stored under: "Button (Fancy)"; an implicit style's key is its type, so it shows once. */
  const targetText = (type, key) => [lastSegment(type) || "(no target type)", key && key !== type ? `(${key})` : ""].filter(Boolean).join(" ");
  const MARKUP = { dynamicResource: "DynamicResource", binding: "Binding", multiBinding: "MultiBinding", priorityBinding: "PriorityBinding", templateBinding: "TemplateBinding" };
  /** The text of a setter whose value is markup the agent named instead of evaluating. */
  const setterMarkup = (setter) => MARKUP[setter.kind] ? `{${MARKUP[setter.kind]} ${setter.expression ?? ""}}`.replace(" }", "}") : setter.expression ?? "";
  function stylingRows(styling) {
    const rows = [], objects = managedSnapshot?.stylingObjects || [], style = { category: "style", isStatic: false }, resource = { category: "resource", isStatic: false };
    // An object row is not a member: it has no locator and cannot be pinned.
    const scrub = (row) => row;
    const plain = (group, name, value, description, extra) => rows.push({ category: group.category, name, value: String(value ?? ""), description: [["Name", name], ["Value", String(value ?? "")], ...(description || [])], menu: { name, copyValue: true }, ...extra });
    const opener = (key, label) => { const open = expandedStyling.has(key); return { open, toggle: { expanded: open, label: (open ? "Hide " : "Show ") + label, run: () => { if (!expandedStyling.delete(key)) expandedStyling.add(key); renderSidebar(); } } }; };
    // One row for a value: an object expands, anything else shows its text.
    const valueRow = (group, slot, name, value, description) => {
      const object = value?.status === "ok" && value.object ? objects.find((item) => item.styling?.slot === slot) : undefined;
      if (!object) { plain(group, name, managedValueText({ value, member: { name } }), description); return; }
      const flat = managedRows(false, { rows: [{ ...object, member: { ...object.member, name } }], scope: STYLING_SCOPE, prefix: "", group }).map(scrub);
      rows.push(...flat);
    };
    const more = (group, name, shown, total, what) => { if (total > shown) plain(group, name, `${total - shown} more ${what} not shown`); };
    const setterRows = (prefix, list, slot, total) => {
      list.forEach((setter, index) => {
        const name = `${prefix}Setter ${lastSegment(setter.owner)}.${setter.property}${setter.targetName ? ` (${setter.targetName})` : ""}`;
        const description = [["Property", `${setter.owner}.${setter.property}`], ["Kind", setter.kind], ["Target", setter.targetName], ["Expression", setter.expression]];
        if (setter.value) valueRow(style, `${slot}.${index}.value`, name, setter.value, description);
        else plain(style, name, setterMarkup(setter), description);
      });
      more(style, prefix + "Setters", list.length, total, "setters");
    };
    const conditionName = (condition) => condition.property ? `${condition.sourceName ? condition.sourceName + "." : ""}${lastSegment(condition.property)}` : `{Binding ${condition.binding ?? ""}}`.replace(" }", "}");
    const conditionValue = (condition) => managedValueText({ value: condition.value, member: { name: conditionName(condition) } });
    const conditionText = (condition) => `${conditionName(condition)} = ${conditionValue(condition)}`;
    const triggerRows = (prefix, list, slot, keyBase, total) => {
      list.forEach((trigger, index) => {
        const key = `${keyBase}/trigger/${index}`, name = `${prefix}Triggers[${index}]`, summary = trigger.conditions.map(conditionText).join(" and ") || trigger.routedEvent || "";
        const { open, toggle } = opener(key, "the conditions and setters of " + name);
        plain(style, name, `${TRIGGER_LABELS[trigger.kind] || "Trigger"} ${summary}; ${trigger.active}`.replace(/\s+;/, ";"), [["Kind", trigger.kind], ["Active", trigger.active], ["Event", trigger.routedEvent], ["Setters", trigger.setterCount]], { toggle });
        if (!open) return;
        const inner = name + ".";
        trigger.conditions.forEach((condition) => plain(style, `${inner}Condition ${conditionName(condition)}`, `= ${conditionValue(condition)} (${condition.active})`, [["Property", condition.property], ["Binding", condition.binding], ["Source", condition.sourceName], ["Active", condition.active]]));
        setterRows(inner, trigger.setters, `${slot}.${index}.setters`, trigger.setterCount);
        if (trigger.enterActions) plain(style, inner + "EnterActions", trigger.enterActions);
        if (trigger.exitActions) plain(style, inner + "ExitActions", trigger.exitActions);
      });
      more(style, prefix + "Triggers", list.length, total, "triggers");
    };
    const levelRows = (prefix, level, slot, keyBase) => { setterRows(prefix, level.setters, slot + ".setters", level.setterCount); triggerRows(prefix, level.triggers, slot + ".triggers", keyBase, level.triggerCount); };
    // A style's own setters and triggers, then the styles it is based on, each of them opening to its own.
    const styleRows = (prefix, info, slot, keyBase) => {
      levelRows(prefix, info, slot, keyBase);
      info.basedOn.forEach((level, index) => {
        const name = `${prefix}BasedOn[${index}]`, { open, toggle } = opener(`${keyBase}/basedOn/${index}`, "the setters and triggers of " + name);
        plain(style, name, targetText(level.targetType, level.key), [["Target type", level.targetType], ["Key", level.key]], { toggle });
        if (open) levelRows(name + ".", level, `${slot}.basedOn.${index}`, `${keyBase}/basedOn/${index}`);
      });
      if (info.basedOnTruncated) plain(style, prefix + "BasedOn", "More styles in the chain are not shown");
    };
    const templateRows = (name, template, slot, keyBase) => {
      const { open, toggle } = opener(keyBase, "the triggers and parts of " + name);
      const text = template.kind === "itemsPanelTemplate" ? lastSegment(template.rootType) || "(unknown panel)" : template.dataType ? `DataType ${lastSegment(template.dataType)}` : targetText(template.targetType, template.key);
      plain(style, name, text, [["Kind", template.kind], ["Target type", template.targetType], ["Data type", template.dataType], ["Root", template.rootType], ["Key", template.key], ["Triggers", template.triggerCount], ["Parts", template.parts.length]], template.triggers.length || template.parts.length ? { toggle } : undefined);
      if (!open) return;
      const inner = name + ".";
      triggerRows(inner, template.triggers, slot + ".triggers", keyBase, template.triggerCount);
      template.parts.forEach((part, index) => valueRow(style, `${slot}.parts.${index}.element`, `${inner}Part ${part.name}`, part.element, [["Type", part.type]]));
      if (template.partsTruncated) plain(style, inner + "Parts", "More parts are not shown");
    };
    // A resource's value is read when its row is expanded: reading a deferred resource creates it in the application, so the listing names keys only.
    const resourceRow = (name, slot, entry) => {
      const object = objects.find((item) => item.styling?.slot === slot), description = [["Key", entry.key], ["Key kind", entry.keyKind], ["Position", entry.index]];
      if (!object) { plain(resource, name, "(expand to read)", description); return; }
      const flat = managedRows(false, { rows: [{ ...object, resource: object.resource || true, member: { ...object.member, name } }], scope: STYLING_SCOPE, prefix: "", group: resource }).map(scrub);
      if (!flat.length) return;
      flat[0].description = [...flat[0].description, ...description, ["Value type", object.valueType]];
      if (!object.value && flat[0].toggle) flat[0].toggle.label = "Read the value of " + name;
      rows.push(...flat);
    };
    const resourceRows = (prefix, info, slot) => {
      info.entries.forEach((entry, index) => resourceRow(prefix + entry.key, `${slot}.entries.${index}`, entry));
      if (info.truncated) plain(resource, prefix + "Resources", `${info.entries.length} of ${info.count} shown`);
      info.mergedDictionaries.forEach((merged, index) => plain(resource, `${prefix}MergedDictionaries[${index}]`, merged.source ?? "(inline)", [["Resources", merged.count]]));
      if (info.mergedTruncated) plain(resource, prefix + "MergedDictionaries", "More dictionaries are not shown");
    };
    const current = styling.style, templates = styling.templates;
    if (current) {
      plain(style, "Style", current.source === "none" ? "(no style)" : targetText(current.targetType, current.key), [["Source", current.source], ["Target type", current.targetType], ["Key", current.key]]);
      if (current.source !== "none") styleRows("", current, "style", "style");
    }
    if (templates) {
      if (templates.controlTemplate) templateRows("ControlTemplate", templates.controlTemplate, "templates.controlTemplate", "template/control");
      if (templates.contentTemplate) templateRows("ContentTemplate", templates.contentTemplate, "templates.contentTemplate", "template/content");
      if (templates.itemTemplate) templateRows("ItemTemplate", templates.itemTemplate, "templates.itemTemplate", "template/item");
      if (templates.itemContainerStyle) {
        const container = templates.itemContainerStyle, { open, toggle } = opener("template/container", "the setters and triggers of ItemContainerStyle");
        plain(style, "ItemContainerStyle", targetText(container.targetType, container.key), [["Target type", container.targetType], ["Key", container.key]], { toggle });
        if (open) styleRows("ItemContainerStyle.", container, "templates.itemContainerStyle", "template/container");
      }
      if (templates.itemsPanel) templateRows("ItemsPanel", templates.itemsPanel, "templates.itemsPanel", "template/panel");
      if (templates.templatedParent) valueRow(style, "templates.templatedParent", "TemplatedParent", templates.templatedParent);
    }
    if (styling.resources) resourceRows("", styling.resources, "resources");
    if (styling.application) {
      const { open, toggle } = opener("resources/application", "the resources of the application");
      plain(resource, "Application resources", `${styling.application.count} ${styling.application.count === 1 ? "resource" : "resources"}`, [["Source", styling.application.source]], { toggle });
      if (open) resourceRows("Application.", styling.application, "application");
    }
    return rows;
  }
  // -- Events: one row per event, expandable to its handlers (routed) or subscribers (CLR) ------------------
  // The agent lists events somebody handles first; rows with no handlers stay listed after them, in the agent's order.
  const capitalized = (text) => text ? text[0].toUpperCase() + text.slice(1) : "";
  const countText = (count, noun) => `${count} ${noun}${count === 1 ? "" : "s"}`;
  /** The wire names an event's handler list by its kind; this reads either. */
  const eventHandlers = (event) => event.kind === "routed"
    ? { known: !!event.handlersKnown, count: event.handlerCount || 0, truncated: !!event.handlersTruncated, list: event.handlers || [], noun: "handler" }
    : { known: !!event.subscribersKnown, count: event.subscriberCount || 0, truncated: !!event.subscribersTruncated, list: event.subscribers || [], noun: "subscriber" };
  /** "routed (Bubble), 2 handlers", "CLR, 1 subscriber", or "handlers unknown" when the agent could not read them. */
  function eventSummary(event) {
    const handlers = eventHandlers(event);
    if (!handlers.known) return "handlers unknown";
    const kind = event.kind === "routed" ? `routed (${capitalized(event.strategy)})` : "CLR";
    return `${kind}, ${countText(handlers.count, handlers.noun)}${handlers.truncated ? ` (${handlers.list.length} shown)` : ""}`;
  }
  function eventRows() {
    const rows = [], row = (name, value, description, extra) => rows.push({ category: "event", name, value, description: [["Name", name], ["Value", value], ...description], menu: { name, copyValue: value !== "" }, ...extra });
    for (const event of managedSnapshot?.events || []) {
      const handlers = eventHandlers(event), key = `event/${event.kind}/${event.declaringType}/${event.name}`, open = handlers.list.length > 0 && expandedStyling.has(key);
      const toggle = handlers.list.length ? { expanded: open, label: (open ? "Hide the " : "Show the ") + handlers.noun + "s of " + event.name, run: () => { if (!expandedStyling.delete(key)) expandedStyling.add(key); renderSidebar(); } } : undefined;
      row(event.name, eventSummary(event), [["Kind", event.kind === "routed" ? "Routed event" : "CLR event"], ["Declaring type", event.declaringType], ["Handler type", event.handlerType], ["Routing", capitalized(event.strategy)], ["Static", event.kind === "clr" ? String(!!event.isStatic) : undefined]], toggle ? { toggle } : undefined);
      if (!open) continue;
      const seen = new Map();
      for (const handler of handlers.list) {
        const label = `${handler.declaringType}.${handler.method}`, times = (seen.get(label) || 0) + 1;
        seen.set(label, times);
        row(`${event.name}.${label}${times > 1 ? ` (${times})` : ""}`, handler.handledEventsToo ? "handledEventsToo" : handlers.noun, [["Declaring type", handler.declaringType], ["Method", handler.method], ["Handled events too", handler.handledEventsToo === undefined ? undefined : String(handler.handledEventsToo)], ["Event", event.name]]);
      }
      if (handlers.truncated) row(`${event.name}.${handlers.noun}s`, `${handlers.count - handlers.list.length} more not shown`, []);
    }
    return rows;
  }
  /** The name column is as wide as its longest name needs, up to half the table; longer names get an ellipsis and their full text as a tooltip. The width never shrinks for the same object and tab, so switching between Basic and All does not move the Value column. */
  let nameWidth = { key: "", widest: 0 };
  /** Whether the Methods tab is too narrow for two columns: what a row does, or returns, then goes under its name. */
  const isStacked = () => { const width = element("sidebar-table").clientWidth; return sidebarTab === "methods" && width > 0 && width < 400; };
  function fitNameColumn() {
    const table = element("sidebar-table"), head = table.querySelector("thead th");
    if (!head || !table.clientWidth) return;
    // Action names are short, and what they do is a sentence.
    const least = table.dataset.list === "actions" ? 42 : 48, most = 50;
    head.style.width = least + "%";
    const key = selected + "|" + sidebarTab;
    // Names are flex rows whose path prefix may shrink, so measure each row's head at its natural width.
    table.classList.add("measure-names");
    const measured = Math.max(0, ...[...table.querySelectorAll("tbody th[scope=row]")].map((cell) => { const head = cell.querySelector(".sidebar-row-head"); return head ? head.scrollWidth + 12 : cell.scrollWidth; }));
    table.classList.remove("measure-names");
    const widest = Math.max(measured, nameWidth.key === key ? nameWidth.widest : 0);
    nameWidth = { key, widest };
    if (widest) head.style.width = Math.max(least, Math.min(most, (widest + 2) / table.clientWidth * 100)).toFixed(1) + "%";
  }
  if (typeof ResizeObserver !== "undefined") {
    let framePending = false;
    new ResizeObserver(() => {
      if (framePending) return;
      framePending = true;
      requestAnimationFrame(() => { framePending = false; if (element("sidebar-table").dataset.stacked !== String(isStacked())) renderSidebar(); const place = readerPlace(); fitNameColumn(); keepReaderPlace(place); layoutStickyParents(); });
    }).observe(element("sidebar-table"));
  }
  /**
   * The reader's place in the Properties view: the first row in view (sticky parents excluded) and its height on
   * screen. Rebuilding the rows, or refitting the name column so long values wrap differently, would otherwise move
   * what the reader is looking at: a half-built page clamps the scroll, and rows above that grow or shrink push it.
   */
  function readerPlace() {
    const page = document.scrollingElement;
    if (!page || page.scrollTop <= 0) return undefined;
    let row;
    for (const candidate of element("sidebar-rows").querySelectorAll("tr.sidebar-row:not(.managed-open)")) {
      const top = candidate.getBoundingClientRect().top;
      if (top >= 0) { row = { key: candidate.dataset.key, top }; break; }
    }
    return { page, scrollTop: page.scrollTop, row };
  }
  /** Puts the row from readerPlace back at the same height, or the scroll position if that row is gone. */
  function keepReaderPlace(place) {
    if (!place) return;
    const same = place.row && rowByKey(place.row.key);
    if (same) { const shift = same.getBoundingClientRect().top - place.row.top; if (shift) place.page.scrollTop += shift; }
    else if (place.page.scrollTop !== place.scrollTop) place.page.scrollTop = place.scrollTop;
  }
  /**
   * Open parent rows stick below their group heading and any open ancestors, stacked by their real
   * heights. A table cell stays stuck until the end of the whole table, so each parent is pushed up
   * and out as the last row of its own children scrolls past, the way list section headers do.
   */
  function stickyScroller(from) {
    for (let node = from.parentElement; node && node !== document.body; node = node.parentElement) {
      const overflow = getComputedStyle(node).overflowY;
      if ((overflow === "auto" || overflow === "scroll") && node.scrollHeight > node.clientHeight) return node;
    }
    return undefined;
  }
  function layoutStickyParents() {
    const table = element("sidebar-table"); if (!table) return;
    const scroller = stickyScroller(table), viewTop = scroller ? scroller.getBoundingClientRect().top : 0;
    // Group headings stick below the tabs, which stick to the top of the page; open parents below both.
    const tabs = propertiesView ? table.parentElement?.querySelector?.(".tabs-holder")?.offsetHeight || 0 : 0;
    table.style.setProperty("--tabs-height", tabs + "px");
    let headingHeight = tabs, stack = [];
    const place = (entry, end) => {
      // A row without a layout box (hidden view) gives no position: keep the stacked place until it is laid out.
      const rect = end.getBoundingClientRect(), height = entry.row.offsetHeight;
      const pushed = rect.height || rect.bottom ? Math.min(entry.top, rect.bottom - viewTop - height) : entry.top;
      entry.row.style.setProperty("--sticky-top", `${pushed}px`);
    };
    const close = (depth, previous) => { while (stack.length && stack[stack.length - 1].depth >= depth) place(stack.pop(), previous); };
    let previous;
    for (const row of table.querySelectorAll("tbody > tr")) {
      if (row.classList.contains("sidebar-group")) { if (previous) close(0, previous); headingHeight = tabs + row.offsetHeight; previous = row; continue; }
      const depth = Number(row.dataset.depth || 0);
      if (depth && previous) close(depth, previous);
      if (row.classList.contains("managed-open")) stack.push({ row, depth, top: headingHeight + stack.reduce((sum, open) => sum + open.row.offsetHeight, 0) });
      previous = row;
    }
    if (previous) close(0, previous);
  }
  let stickyFrame = false;
  const scheduleSticky = () => { if (stickyFrame) return; stickyFrame = true; requestAnimationFrame(() => { stickyFrame = false; layoutStickyParents(); }); };
  document.addEventListener("scroll", scheduleSticky, { capture: true, passive: true });
  window.addEventListener("resize", scheduleSticky);
  let pendingReadPlace;
  function finishTestRecovery(data) {
    if (!testRecoveryPlace || !testRecoverySelected || !testRecoveryFull || data?.pausedForTests) return;
    if (selectedWpf && heldManaged?.object && !data?.failure && !testRecoveryManagedReady) return;
    const saved = testRecoveryPlace;
    testRecoveryPlace = undefined; clearTimeout(testRecoveryTimer); testRecoveryTimer = undefined;
    pendingReadPlace = saved.place;
    renderSidebar();
    for (const [key, old] of saved.rows) {
      const row = rowByKey(key);
      if (row && row.querySelector("td")?.textContent?.trim() === "Unknown") row.querySelector("td").replaceWith(old.querySelector("td"));
    }
    keepReaderPlace(saved.place); pendingReadPlace = undefined;
  }
  // A mouse button held down on a row. The rows stay until it is released: a click counts only when it ends on the
  // button it started on, and dragging a slider or marking text needs the same field all the way.
  let rowPress;
  function endRowPress() {
    const press = rowPress;
    rowPress = undefined;
    if (press?.waiting) setTimeout(() => renderSidebar(!press.full)); // after the click that follows the release
  }
  sidebarBody.addEventListener("pointerdown", () => { rowPress = { selected }; });
  for (const type of ["pointerup", "pointercancel", "blur"]) window.addEventListener(type, endRowPress);
  window.addEventListener("pointermove", (event) => { if (rowPress && !event.buttons) endRowPress(); });
  /** Draws the table again. `valuesOnly`: only values of the .NET object are new, which the list of actions doesn't show. */
  function renderSidebar(valuesOnly = false) {
    if (testRecoveryPlace) {
      element("sidebar-attach-status").textContent = managedSnapshot?.pausedForTests ? "Paused while tests run." : "";
      element("wpf-details-note").hidden = !managedSnapshot?.pausedForTests;
      delete element("wpf-details-note").dataset.notice;
      element("wpf-details-attach").hidden = true;
      sidebarActions.hidden = true;
      return;
    }
    if (rowPress && rowPress.selected === selected) { rowPress.waiting = true; rowPress.full ||= !valuesOnly; return; }
    const body = element("sidebar-rows"), empty = element("sidebar-empty");
    const place = pendingReadPlace || readerPlace();
    const focusedKey = document.activeElement?.closest?.("tr.sidebar-row")?.dataset?.key;
    const focusedPart = document.activeElement?.dataset?.part, optionField = document.activeElement?.closest?.("tr.option-row") ? document.activeElement : undefined;
    const optionFocus = optionField && { key: optionField.closest("tr").dataset.for, caret: typeof optionField.selectionStart === "number" ? [optionField.selectionStart, optionField.selectionEnd] : undefined };
    sidebarTabs.forEach((button) => button.setAttribute("aria-selected", String(button.dataset.sidebarTab === sidebarTab)));
    element("sidebar-mode-toggle").hidden = sidebarTab !== "properties"; element("sidebar-mode").checked = sidebarShowAll;
    element("sidebar-mode-row").hidden = sidebarTab !== "properties";
    element("sidebar-table").dataset.pins = String(sidebarTab === "properties");
    element("sidebar-table").dataset.list = sidebarTab === "methods" ? methodsList : "";
    element("sidebar-table").dataset.stacked = String(isStacked());
    const actionsShown = sidebarTab === "methods" && methodsList === "actions", methodsRow = element("sidebar-methods-row");
    methodsRow.hidden = sidebarTab !== "methods";
    if (!methodsRow.hidden && !methodsRow.firstChild) methodsRow.append(WtkActions.segmented("Methods shown", [["actions", "WinTestKit actions"], ["net", ".NET methods"]], methodsList, "list", (list) => changeList(() => { methodsList = list; vscode.setState?.({ ...(vscode.getState?.() || {}), methodsList }); })));
    element("sidebar-name-heading").textContent = actionsShown ? "Action" : "Name";
    element("sidebar-value-heading").textContent = isStacked() ? "" : actionsShown ? "What it does" : sidebarTab === "methods" ? "Returns" : "Value";
    element("sidebar-reset-basic").disabled = !basicProperties || sameKeys(basicProperties, basicDefaults);
    const entry = nodes.get(selected);
    const status = element("wpf-details-note");
    // Values that timed out one by one mean the UI thread is busy even when the request itself answered.
    const busyRead = selectedWpf && !!managedSnapshot?.busyRead && !entry?.wpfBlocked && !managedSnapshot?.failure;
    const sidebarFailure = entry?.wpfBlocked || managedSnapshot?.failure;
    // The actions work without the inspector, so what it has to say does not concern them.
    status.hidden = (actionsShown && !managedSnapshot?.pausedForTests) || !!managedSnapshot?.loading || !selectedWpf || (!sidebarFailure && !busyRead && !managedSnapshot?.pausedForTests && !(entry?.wpfMissing || (managedSnapshot?.visible && managedSnapshot.state !== "ready")));
    element("sidebar-attach-status").textContent = managedSnapshot?.pausedForTests ? "Paused while tests run." : busyRead ? BUSY_READ_NOTE : entry?.wpfBlocked ? attachHeader(entry.wpfBlocked) : managedSnapshot?.failure ? attachHeader(managedSnapshot.failure) : (managedMessages[managedSnapshot?.state] || "Details are not loaded. Select an element to try again.");
    if (sidebarFailure?.actions?.length) element("sidebar-attach-status").append(" ", failureButtons(sidebarFailure));
    // Inspection off, or on with nothing attached: a notice with its one way forward. Attaching can't work while
    // the project turns inspection off; the setting can.
    const plainState = !managedSnapshot?.pausedForTests && !busyRead && !sidebarFailure;
    const inspectionOff = plainState && managedSnapshot?.state === "not enabled";
    const notice = inspectionOff ? "off" : plainState && managedSnapshot?.state === "not attached" ? "notAttached" : "";
    if (notice) {
      const { icon, title, text } = INSPECTOR_NOTICES[notice];
      status.dataset.notice = notice;
      element("wpf-details-icon").className = "codicon codicon-" + icon;
      element("sidebar-attach-status").replaceChildren(managedNode("strong", title), managedNode("span", text));
      if (inspectionOff) {
        const open = managedButton("Open settings", () => post("openInspectorSettings"));
        open.classList.remove("secondary");
        element("sidebar-attach-status").append(open);
      }
    } else {
      delete status.dataset.notice;
      element("wpf-details-icon").className = "codicon";
    }
    element("wpf-details-attach").classList.toggle("secondary", notice !== "notAttached");
    element("wpf-details-attach").hidden = !!managedSnapshot?.pausedForTests || busyRead || !!sidebarFailure || inspectionOff;
    sidebarActions.hidden = !selectedWpf || !!managedSnapshot?.pausedForTests || managedSnapshot?.state !== "ready";
    if (sidebarActions.hidden) sidebarActions.open = false;
    if (valuesOnly && actionsShown) return;
    rowItems.clear();
    body.replaceChildren();
    labelCopy = { chain: "", code: "" };
    const query = sidebarSearch.value.trim().toLowerCase();
    let count = 0;
    const matches = (...parts) => !query || parts.some((part) => String(part ?? "").toLowerCase().includes(query));
    const basicSet = new Set(basicProperties || []);
    // The Basic view is the stored rows, in the order and groups of the full list.
    // A search looks through every row; clearing it brings the Basic view back.
    const everything = sidebarShowAll || !!query;
    const pinnedOnly = sidebarTab === "properties" && !everything;
    // A group that starts `folded` shows how many rows it holds; a search opens it.
    const group = (name, rows, folded = false) => {
      // A nested row is in the Basic view when its parent is shown there, or when it is pinned itself under its
      // own key (the one its pin uses). Its bare name alone would match an unrelated top-level pin (ClrClassName).
      const shownAt = [];
      const inBasic = (row) => {
        const depth = row.depth || 1, key = name + "/" + (depth > 1 ? row.rowKey || row.name : row.name);
        const shown = name === "Process" || (name === "Standard" && selectedProperties?.process) || !pinnedOnly || basicSet.has(key) || (depth > 1 && !!shownAt[depth - 1]);
        shownAt[depth] = shown;
        return shown;
      };
      const matched = rows.filter((row) => inBasic(row) && (row.searchContext || matches(row.name, row.value)));
      const emptyBindings = name === "Bindings" && !matched.length && !query && sidebarShowAll && managedSnapshot?.object;
      if (!matched.length && !emptyBindings) return;
      if (body.children.length) {
        const gap = document.createElement("tr"), cell = document.createElement("td");
        gap.className = "sidebar-gap"; gap.setAttribute("aria-hidden", "true"); cell.colSpan = 3; gap.append(cell); body.append(gap);
      }
      const heading = document.createElement("tr"), th = document.createElement("th");
      heading.className = "sidebar-group"; th.colSpan = 3;
      const collapsed = sidebarCollapsed[name] ?? (folded && !query);
      const button = managedButton(name + (folded ? ` (${matched.length})` : ""), () => { sidebarCollapsed[name] = !collapsed; vscode.setState?.({ ...(vscode.getState?.() || {}), sidebarCollapsed }); renderSidebar(); });
      button.setAttribute("aria-expanded", String(!collapsed)); th.append(button); heading.append(th); body.append(heading);
      if (collapsed) { count += matched.length; return; }
      if (emptyBindings) { const row = document.createElement("tr"), cell = document.createElement("td"); cell.colSpan = 3; cell.className = "muted"; cell.textContent = "No bindings"; row.append(cell); body.append(row); return; }
      for (const [index, item] of matched.entries()) {
        // The next visible row at this depth determines whether the branch continues.
        const continues = (depth) => {
          for (let next = index + 1; next < matched.length; next++) {
            const nextDepth = matched[next].depth || 1;
            if (nextDepth <= depth) return nextDepth === depth;
          }
          return false;
        };
        const key = name + "/" + (item.depth > 1 ? item.rowKey || item.name : item.name);
        item.group = name; rowItems.set(key, item);
        const row = document.createElement("tr"); row.className = "property-row sidebar-row"; row.dataset.name = item.name; row.dataset.key = key; row.dataset.depth = String(item.depth || 1); if (item.depth > 1) { row.classList.add("nested"); row.style.setProperty("--depth", item.depth - 1); } if (item.openParent) { row.classList.add("managed-open"); row.style.setProperty("--depth", item.depth - 1); }
        const th = document.createElement("th"); th.scope = "row"; th.title = rowTooltip(item);
        const head = document.createElement("div"); head.className = "sidebar-row-head";
        const depth = item.depth || 1;
        for (let level = 1; level < depth; level++) {
          if (level < depth - 1 && !continues(level + 1)) continue;
          const connector = document.createElement("span");
          connector.className = "tree-connector " + (level === depth - 1 ? (continues(depth) ? "tree-branch" : "tree-last") : "tree-continuation");
          connector.style.setProperty("--level", level - 1); th.append(connector);
        }
        const pinSlot = document.createElement("span"), toggleSlot = document.createElement("span"), label = document.createElement("span");
        pinSlot.className = "sidebar-pin-slot"; toggleSlot.className = "sidebar-toggle-slot"; label.className = "sidebar-name";
        if (item.link) { const link = managedButton(item.name, item.link); link.className = "sidebar-link"; label.append(link); }
        else {
          if (depth > 1 && item.path) {
            const prefix = document.createElement("span"); prefix.className = "sidebar-path-prefix";
            prefix.textContent = item.path.slice(0, item.path.length - item.path.split(/\.(?![^[]*\])|(?=\[)/).pop().length);
            label.append(prefix);
          }
          const own = document.createElement("span"); own.className = "sidebar-own-name"; own.textContent = item.display ?? item.name; label.append(own);
        }
        if (item.managedProperty && item.writable) { const marker = document.createElement("span"); marker.className = "settable-marker"; marker.innerHTML = ROW_ICONS.pencil; marker.title = "Settable"; marker.setAttribute("aria-label", "Settable"); label.append(marker); }
        // The pin stays at the left edge; each nesting level moves the chevron and name 24px right.
        if (depth > 1) toggleSlot.style.marginLeft = `${(depth - 1) * 24 + 2}px`;
        head.append(...(sidebarTab === "methods" ? [] : [pinSlot]), toggleSlot, label); th.append(head); // nothing on the Methods tab can be pinned
        const value = document.createElement("td");
        if (item.select) { const button = managedButton(String(item.value), () => nodes.has(item.select) ? choose(item.select) : post("select", { nodeId: item.select })); value.append(button); }
        else if (!item.link) value.textContent = displayValue(item);
        if (item.tooltip) value.title = item.tooltip;
        if (item.readFailure) value.classList.add("read-failure");
        if (item.error) value.classList.add("error");
        if (item.countLabel) { const badge = document.createElement("span"); badge.className = "property-count"; badge.textContent = "\u00b7 " + item.countLabel; value.append(badge); }
        if (item.context) { const tag = document.createElement("span"); tag.className = "managed-context"; tag.textContent = item.context; tag.title = item.context === "property" ? "Property: shown here because it is open" : "Field: shown here because it is open"; label.append(tag); }
        const actions = document.createElement("td"); actions.className = "property-actions";
        const toggle = item.toggle || (item.menu?.expand ? { expanded: false, label: "Expand " + item.name, run: () => post("managedExpand", item.menu.address) } : undefined);
        if (toggle) { const button = document.createElement("button"); button.type = "button"; button.className = "property-toggle"; if (item.options) button.dataset.part = "toggle"; button.innerHTML = toggle.expanded ? ROW_ICONS.chevronDown : ROW_ICONS.chevronRight; button.setAttribute("aria-expanded", String(toggle.expanded)); button.setAttribute("aria-label", toggle.label); button.title = toggle.label; button.addEventListener("click", (event) => { event.stopPropagation(); toggle.run(); }); toggleSlot.append(button); }
        if (pinnable(name, item)) { const pinned = basicSet.has(key); pinSlot.append(basicPin(item.name, key, pinned)); row.classList.toggle("in-basic", pinned); }
        if (item.action) actions.append(item.action());
        else if (item.invoke) {
          const button = document.createElement("button"), { enabled, busy, reason, title, label } = item.invoke;
          button.type = "button"; button.className = "row-action-button run-button"; button.dataset.part = "run"; button.innerHTML = ROW_ICONS.play;
          button.setAttribute("aria-label", label); button.title = enabled ? title : reason; button.disabled = !enabled;
          // Not disabled while something runs: the button would lose the focus.
          if (busy) button.setAttribute("aria-disabled", "true");
          button.addEventListener("click", (event) => { event.stopPropagation(); if (!busy) item.options.run(); });
          actions.append(button);
        } else if (item.menu?.read) {
          const button = document.createElement("button");
          button.type = "button"; button.className = "row-action-button read-again"; button.setAttribute("aria-label", "Read again"); button.title = "Read again"; button.innerHTML = ROW_ICONS.refresh;
          let pointerPlace;
          button.addEventListener("pointerdown", (event) => { pointerPlace = readerPlace(); event.preventDefault(); });
          button.addEventListener("click", (event) => { event.stopPropagation(); pendingReadPlace = pointerPlace || readerPlace(); keepReaderPlace(pendingReadPlace); pointerPlace = undefined; post("managedRead", item.menu.address); }); actions.append(button);
        }
        row.tabIndex = 0;
        if (isStacked()) {
          const under = document.createElement("span"); under.className = "sidebar-under"; under.append(...value.childNodes);
          th.colSpan = 2; th.append(under); row.append(th, actions);
        }
        else if (item.link) { th.colSpan = 2; row.append(th, value); } else row.append(th, value, actions); body.append(row); count++;
        if (item.options) {
          const extras = optionRows(item.options);
          row.dataset.options = item.options.key; row.classList.toggle("has-options", extras.length > 0); row.classList.toggle("options-open", !!optionForms.get(item.options.key)?.open);
          for (const extra of extras) { extra.style.setProperty("--option-depth", depth - 1); body.append(extra); }
        }
      }
    };
    if (actionsShown) {
      requestActions();
      const listed = liveActions?.actions;
      for (const { name, actions } of listed?.groups || []) group(name, actions.map((action) => actionItem(listed, action)).filter(Boolean));
      empty.textContent = tutorialView ? "Actions aren't available in the guided tour."
        : !selectedProperties ? "Select an element to see what you can do with it."
        : selectedProperties.process ? "Select an object in a window to see what you can do with it."
        : liveActions?.reason ? liveActions.reason
        : !listed ? "Loading actions\u2026"
        : query ? "No matching actions." : "Nothing can be done with this object.";
    }
    else if (sidebarTab === "methods") {
      const methods = managedSnapshot?.methods;
      const items = (methods?.items || []).filter((method) => !isGetter(method) && !(isSetter(method) && uncallable(method))).map((method) => methodItem(method, methods));
      const setters = items.filter((item) => isSetter(item.method)), callable = items.filter((item) => !uncallable(item.method) && !isSetter(item.method));
      for (const [isStatic, heading] of [[false, "Instance methods"], [true, "Static methods"]]) group(heading, callable.filter((item) => !!item.method.isStatic === isStatic));
      group("Set a property", setters, callable.length > 0);
      group("Can't be called from the Spy", items.filter((item) => uncallable(item.method)), callable.length + setters.length > 0);
      if (!managedSnapshot?.object) empty.textContent = "Select an element to see its methods.";
      else if (methods?.status === "loading") empty.textContent = "Loading methods\u2026";
      else if (methods?.status === "error") empty.textContent = "Couldn't load methods.";
      else if (methods?.status !== "ready") empty.textContent = "Methods not loaded.";
      else empty.textContent = query ? "No matching methods." : "No methods found.";
      if ((methods?.status === "loading" && items.length) || methods?.status === "error" || (methods?.page && !methods.page.complete)) {
        const row = document.createElement("tr"), cell = document.createElement("td"); cell.colSpan = 3;
        if (methods.page && !methods.page.complete) cell.append(document.createTextNode("Partial list. "));
        if (methods.status === "loading") cell.append(document.createTextNode("Loading methods…"));
        if (methods.status === "error") cell.append(managedButton("Try again", () => post("managedMethods", { action: "retry" })));
        else if (methods.page?.nextToken && methods.status !== "loading") cell.append(managedButton("Load more methods", () => post("managedMethods", { action: "more" })));
        row.append(cell); body.append(row);
      }
    }
    else if (sidebarTab === "fields") {
      const rows = [...managedRows(true), ...managedRows(true, { rows: managedSnapshot?.bindingObjects, scope: BINDING_SCOPE }), ...managedRows(true, { rows: managedSnapshot?.stylingObjects, scope: STYLING_SCOPE })];
      for (const [isStatic, heading] of fieldGroups) group(heading, rows.filter((row) => !!row.isStatic === isStatic)); empty.textContent = query ? "No matching fields." : managedSnapshot?.object ? "No fields loaded." : "Select an element to see its fields.";
    } else if (selectedProperties?.process) {
      const process = selectedProperties.process, entry = nodes.get(selected), exe = entry?.node.info.processName || entry?.node.info.name || process.ProcessName?.value || "";
      const name = WtkTreeLabels.legacyProcessLabel(exe);
      group("Standard", Object.entries({ Label: name, FullName: `Sys.${name}`, Parent: "Sys", Exists: true, ChildCount: entry?.loaded ? entry.children.querySelectorAll(":scope > li > .node").length : undefined, Index: process.Index?.value }).map(([name, value]) => ({ name, value: value ?? "Unknown" })));
      group("Process", Object.entries(process).filter(([name]) => name !== "Index").map(([name, field]) => ({ name, value: field.value ?? "Unknown", tooltip: field.reason })));
    } else if (selectedProperties) {
      const p = selectedProperties, info = p.info || {}, raw = p.properties || {}, entry = nodes.get(selected), parent = nodes.get(entry?.parentId);
      // The loaded tree is the first source; the ancestors the host sent with the selection are the fallback.
      const ancestry = [];
      for (let up = entry; up && ancestry.length < 64; up = nodes.get(up.parentId)) ancestry.unshift({ nodeId: up.node.nodeId, label: up.name, node: up.node });
      const fromHost = (p.ancestors || []).map((ancestor) => ({ nodeId: ancestor.nodeId, node: ancestor, label: WtkTreeLabels.labelsFor([ancestor])[0] }));
      const route = (entry && ancestry.length > 1 ? ancestry.slice(0, -1) : fromHost).filter((item) => item.node.info.controlType !== "Process");
      const actualParent = parent ? { nodeId: parent.node.nodeId, label: parent.name, node: parent.node } : route.at(-1);
      const ownNode = entry?.node ?? { nodeId: selected, source: p.source, info, identity: { type: raw.ClrFullClassName, xName: raw[nameKey(p.source)] } };
      const ownLabel = entry?.name || WtkTreeLabels.labelsFor([ownNode])[0];
      // The chain is read by finders.from_label when every level is a WPFObject or Window step, below the process.
      const processNode = ancestry.find((item) => item.node.info.controlType === "Process")?.node ?? nodes.get("process:" + info.processId)?.node;
      // The executable name: from the process row, else from the window the host listed with the selection.
      const exe = processNode ? processNode.info.processName || processNode.info.name : fromHost[0]?.node.info.processName;
      const labelChain = exe && WtkTreeLabels.pasteable(ownNode) && route.every((item) => WtkTreeLabels.pasteable(item.node)) ? [WtkTreeLabels.processLabel(exe), ...route.map((item) => item.label), ownLabel].join(".") : "";
      // Labels read in the full visual tree name objects the Python library cannot find by that label.
      if (labelChain && !templateParts) labelCopy = { chain: labelChain, code: WtkTreeLabels.copyAsCode(labelChain) };
      const locatorPath = labelChain || (suggestion?.unique && suggestion.window ? [suggestion.window.code, ...suggestion.helpers.map((helper) => helper.attributeName + " = " + helper.code), suggestion.code].join("\n") : [...route.map((item) => item.label), ownLabel].join("."));
      const legacyOwn = WtkTreeLabels.legacyLabel(ownNode);
      const legacyRoute = route.map((item) => WtkTreeLabels.legacyLabel(item.node));
      if (p.source === "winforms" && ownNode.adapterIndex) {
        const windowEnd = route.findIndex((item) => item.node.windowNode);
        const formsStart = route.findIndex((item) => item.node.source === "winforms");
        if (windowEnd >= 0) legacyRoute.splice(windowEnd + 1, legacyRoute.length, WtkTreeLabels.formatAdapter(ownNode.adapterIndex), ...(formsStart >= 0 ? route.slice(formsStart).map((item) => WtkTreeLabels.legacyLabel(item.node)) : []));
      }
      const legacyFullName = exe ? ["Sys", WtkTreeLabels.legacyProcessLabel(exe), ...legacyRoute, legacyOwn].join(".") : locatorPath;
      const legacyParent = p.source === "winforms" && ownNode.adapterIndex && actualParent?.node?.source !== "winforms" ? WtkTreeLabels.formatAdapter(ownNode.adapterIndex) : actualParent?.node?.info.controlType === "Process" ? WtkTreeLabels.legacyProcessLabel(exe) : actualParent?.node ? WtkTreeLabels.legacyLabel(actualParent.node) : exe ? WtkTreeLabels.legacyProcessLabel(exe) : undefined;
      // Left and Top are measured from the containing window; a window reports its place on the screen.
      const windowRect = route[0]?.node?.info?.rect;
      const offset = (own, origin) => typeof own !== "number" ? undefined : typeof origin === "number" ? own - origin : own;
      const nameAlias = p.source === "winforms" ? "WinFormsControlName" : "WPFControlName";
      const aliases = isManaged(p.source) ? ["ClrClassName", "ClrFullClassName", nameAlias, ...(p.source === "wpf" ? ["WPFControlAutomationId", "WPFControlOrdinalNo"] : []), textKey(p.source)] : [];
      const helperNames = Object.keys(raw).filter((name) => /^w[A-Z]/.test(name));
      aliases.push(...helperNames);
      // An object whose children were never listed (a picked leaf's sibling branches, a collapsed row) has them loaded
      // in the background, without opening its row, so ChildCount shows a number instead of Unknown.
      if (entry && entry.node.hasChildren && !entry.loaded && !entry.loading && !entry.wpfBlocked) { entry.loading = true; entry.row.setAttribute("aria-busy", "true"); post("expand", { nodeId: selected }); }
      const listed = entry?.loaded ? entry.children.querySelectorAll(":scope > li > .node").length : 0;
      const standard = {
        ChildCount: entry?.node.hasChildren === false ? 0 : entry?.loaded ? (entry.children.querySelector(":scope > .tree-message button") ? `${listed}+` : listed) : undefined,
        Enabled: info.isEnabled, Exists: true, FullName: isManaged(p.source) ? legacyFullName : locatorPath,
        Height: info.rect?.height, Left: offset(info.rect?.left, windowRect?.left),
        Label: isManaged(p.source) ? legacyOwn : (WtkTreeLabels.pasteable(ownNode) ? ownLabel : (isManaged(p.source) && raw[nameKey(p.source)]) || info.name), Parent: isManaged(p.source) ? legacyParent : actualParent?.label, ScreenLeft: info.rect?.left, ScreenTop: info.rect?.top,
        Top: offset(info.rect?.top, windowRect?.top), Visible: isManaged(p.source) ? raw.Visible : undefined, VisibleOnScreen: info.isOffscreen === undefined ? undefined : !info.isOffscreen, Width: info.rect?.width,
        ClrFullClassName: raw.ClrFullClassName, [textKey(p.source)]: raw[textKey(p.source)],
        ClrClassName: raw.ClrFullClassName ? String(raw.ClrFullClassName).split(/[.+]/).pop() : undefined, [nameAlias]: raw[nameKey(p.source)] || "", WPFControlAutomationId: raw.WPFControlAutomationId, WPFControlOrdinalNo: raw.WPFControlOrdinalNo,
      };
      Object.assign(standard, Object.fromEntries(helperNames.map((name) => [name, raw[name]])));
      const helperDescription = { wItemCount: "Number of items.", wItemList: "Item text separated by |.", wListSeparator: "Separator used between item texts.", wSelectedItem: "Selected item index.", wText: "Control text.", wIsDropDownOpened: "Whether the drop-down is open.", wSelectedItems: "Selected item texts.", wFocus: "Focused item index.", wTabCount: "Number of tabs.", wFocusedTab: "Selected tab index.", wRowCount: "Number of rows.", wColumnCount: "Number of columns.", wSelection: "Selected text.", wSelectionStart: "Selection start offset.", wSelectionEnd: "Selection end offset.", wLimit: "Maximum text length.", wExpanded: "Whether the control is expanded.", wState: "Toggle state: 0, 1, or 2 for indeterminate.", wChecked: "Whether the radio button is checked.", wMin: "Minimum value.", wMax: "Maximum value.", wPosition: "Current value." };
      const rowFor = (name) => ({ name, value: standard[name], description: [...(helperDescription[name] ? [["Meaning", helperDescription[name]]] : standardDescription(name, standard[name])), ...(templateParts && labelChain && (name === "Label" || name === "FullName") ? [["Not pasteable", "This label includes template parts, so it can't be used in code. Turn off Show template parts to copy a usable label."]] : [])], ...(name === "Parent" && actualParent ? { select: actualParent.nodeId } : {}) });
      const names = ["ChildCount", "Enabled", "Exists", "FullName", "Height", "Left", "Label", "Parent", "ScreenLeft", "ScreenTop", "Top", "Visible", "VisibleOnScreen", "Width"];
      const indexed = (p.indexedHelpers || []).map((helper) => {
        const label = helper.name + "(" + (helper.parameters || []).map((parameter) => parameter.name).join(", ") + ")";
        const row = inputRow(helper, label, true);
        row.tooltip = ({ wItem: "Text of the item at Index.", wSelected: "Whether the item at Index is selected.", wTabCaption: "Caption of the tab at Index.", wItemInformation: "Type and caption of the item at Index.", wColumn: "Header of the column at Index.", wValue: "Text of the cell at Row and Column." })[helper.name] + " Indexes start at 0.";
        return row;
      });
      const sections = [["Standard", [...names.map(rowFor), ...helperNames.map(rowFor), ...indexed]]];
      if (p.window) sections.push(["Win32 Window", windowRows(p.window, false)]);
      // The Win32 Window group already says these; each value appears once.
      const windowCovered = new Set(p.window ? ["ClassName", "NativeWindowHandle", "ProcessId"] : []);
      // Each value appears once: x:Name is Name, IsEnabled is Enabled, Bounds is the rectangle rows above.
      const represented = new Set([...helperNames, ...names, "Name", "MappedName", "x:Name", "ControlName", "IsEnabled", "Bounds", "ClrFullClassName", "WPFControlAutomationId", textKey(p.source)]);
      if (isManaged(p.source)) {
        // AutomationId is the UIA peer id, which can fall back to x:Name.
        const extended = Object.entries(raw).filter(([name]) => !represented.has(name)).map(([name, value]) => ({ name, value: name === "AutomationId" ? (value ?? info.automationId ?? "") : value }));
        if (!extended.some((row) => row.name === "AutomationId")) extended.unshift({ name: "AutomationId", value: info.automationId ?? "" });
        sections.push(["Extended", extended]);
      }
      const managed = managedRows(false).filter((row) => row.depth > 1 || row.category === "typeMetadata" || !["Name", "IsEnabled"].includes(row.name)).map((row) => row.depth === 1 && row.category !== "typeMetadata" && row.name !== textKey(p.source) && represented.has(row.name) ? { ...row, name: "CLR " + row.name } : row);
      if (isManaged(p.source) && !managed.some((row) => row.name === "ClrFullClassName")) managed.unshift({ ...rowFor("ClrFullClassName"), category: "typeMetadata", depth: 1 });
      for (const alias of aliases.filter((name) => !helperNames.includes(name))) if (!managed.some((row) => row.name === alias) ) managed.push({ ...rowFor(alias), category: "typeMetadata", depth: 1 });
      // Bindings, styles and events are not Basic rows: they are only read when everything is shown.
      if (everything) {
        for (const binding of (managedSnapshot?.bindings || []).filter((item) => item.kind !== "none")) { const member = (managedSnapshot?.rows || []).find((row) => row.member.memberKey === binding.memberKey)?.member; if (member) managed.push(...bindingRows(binding, member)); }
        if (managedSnapshot?.styling) managed.push(...stylingRows(managedSnapshot.styling));
        managed.push(...eventRows());
      }
      const memberKinds = new Set(["typeMetadata", "clrProperty", "dependencyProperty", "attachedProperty", "staticProperty"]);
      const blocks = [];
      for (const row of managed.filter((item) => memberKinds.has(item.category))) { if (row.depth === 1 || !blocks.length) blocks.push([row]); else blocks.at(-1).push(row); }
      const sortKey = (block) => block[0].name.toLowerCase();
      blocks.sort((a, b) => sortKey(a) < sortKey(b) ? -1 : sortKey(a) > sortKey(b) ? 1 : 0);
      sections.push([".NET", blocks.flat()]);
      for (const [category, heading] of [["binding", "Bindings"], ["style", "Style and template"], ["resource", "Resources"], ["event", "Events"]]) sections.push([heading, managed.filter((row) => row.category === category)]);
      const uia = isManaged(p.source) ? p.uia : p;
      if (uia && (!isManaged(p.source) || p.uiaMapped)) {
        const flatten = (item, prefix = "") => { const summary = propertySummary(item), failed = failedProperty(item, summary); return [{ name: prefix + item.name, value: failed ? "✗ Couldn't read" : summary, tooltip: failed ? summary : undefined, readFailure: failed, pin: !prefix }, ...nestedEntries(item).flatMap((child) => flatten(child, prefix + item.name + "."))]; };
        sections.push(["UI Automation", propertyEntries(uia.properties, uia.inspection).filter((item) => !represented.has(item.name) && !windowCovered.has(item.name) && (!isManaged(p.source) || (!Object.hasOwn(raw, item.name) && item.name !== "AutomationId"))).flatMap((item) => flatten(item))]);
      }
      const shown = everything ? sections : BASIC_ORDER.map((name) => sections.find(([heading]) => heading === name)).filter(Boolean);
      for (const [heading, rows] of shown) {
        group(heading, rows);
        if (heading === ".NET" && sidebarShowAll && !query && managedSnapshot?.readRemaining && !sidebarCollapsed[".NET"]) { const row = document.createElement("tr"), cell = document.createElement("td"); cell.colSpan = 3; cell.append(managedButton("Read remaining", () => post("managedReadRemaining"))); row.append(cell); body.append(row); }
      }
      empty.textContent = query ? "No matching properties." : !sidebarShowAll && basicProperties ? "No pinned properties apply. Show all properties or reset the Basic view." : "No properties loaded.";
    }
    empty.hidden = count > 0;
    for (const [id, field, title] of [["sidebar-copy-chain", "chain", "Copy the label chain from the process down to this object"], ["sidebar-copy-code", "code", "Copy a Python snippet that resolves this object with from_label"]]) {
      element(id).disabled = !labelCopy[field];
      element(id).title = labelCopy[field] ? title : templateParts ? "This label includes template parts, so it can't be used in code. Turn off Show template parts to copy a usable label." : "This object has no label the Python library can read";
    }
    fitNameColumn();
    layoutStickyParents();
    keepReaderPlace(place);
    layoutStickyParents();
    openedOptions = undefined;
    if (focusedKey !== undefined) { const row = rowByKey(focusedKey); ((focusedPart && row?.querySelector(`[data-part="${focusedPart}"]`)) || row)?.focus({ preventScroll: true }); }
    const refocused = optionFocus && optionPart(optionFocus.key, focusedPart);
    if (refocused) { refocused.focus({ preventScroll: true }); if (optionFocus.caret) try { refocused.setSelectionRange(...optionFocus.caret); } catch { /* not a text field */ } }
    if (sidebarTab !== "methods" && managedSnapshot?.page && !managedSnapshot.page.complete && managedSnapshot.page.nextToken) {
      const more = document.createElement("tr"), cell = document.createElement("td"); cell.colSpan = 3;
      cell.append(managedButton("Load more managed members", () => post("managedLoadMore", { group: sidebarTab === "fields" ? "CLR fields" : "CLR properties" }))); more.append(cell); body.append(more);
    }
  }
  /** The .NET rows, flat; `root` flattens another row list (the object a binding holds) instead of the snapshot rows. */
  function managedRows(fields, root) {
    const query = sidebarSearch.value.trim().toLowerCase();
    const isField = (row) => ["clrField", "staticField"].includes(row.member.category);
    const visible = (row) => (sidebarShowAll || row.member.category !== "attachedProperty" || row.value?.dependencySource?.baseValueSource !== "Default") && (row.item || row.member.parameters?.length || managedReadable(row.member)) && !["notReadable", "unsupported"].includes(row.value?.status) && (row.member.category !== "typeMetadata" || ["Name", "FullName"].includes(row.member.name));
    const displayName = (m) => m.category === "typeMetadata" && m.name === "Name" ? "ClrClassName" : m.category === "typeMetadata" && m.name === "FullName" ? "ClrFullClassName" : m.category === "attachedProperty" ? `${(m.declaringType || "").split(/[.+]/).pop()}.${m.name}` : m.compatibilityAlias || m.name;
    const sort = (rows) => [...rows.filter((r) => r.item), ...rows.filter((r) => !r.item).sort((a, b) => displayName(a.member).replace(/^</, "").localeCompare(displayName(b.member).replace(/^</, ""), undefined, { sensitivity: "base" }))];
    const mergeRows = (rows) => {
      const list = rows || [];
      const matches = (clr, dp) => clr.member.category === "clrProperty" && ["dependencyProperty", "attachedProperty"].includes(dp.member.category) && ((clr.member.wrapperKey && clr.member.wrapperKey === dp.member.memberKey) || (dp.member.wrapperKey && dp.member.wrapperKey === clr.member.memberKey) || (clr.member.name === dp.member.name && (dp.member.category === "dependencyProperty" && clr.member.declaringType === dp.member.declaringType)));
      return list.filter((row) => !(["dependencyProperty", "attachedProperty"].includes(row.member.category) && list.some((item) => matches(item, row))) && !(row.member.category === "clrProperty" && list.some((item) => item.member.category === "attachedProperty" && displayName(item.member) === row.member.name))).map((row) => {
        if (row.member.category !== "clrProperty") return row;
        const dp = list.find((item) => matches(row, item));
        if (!dp) return row;
        const value = row.value?.status === "ok" || dp.value?.status !== "ok" ? row.value || dp.value : dp.value;
        return { ...row, autoStatus: managedReadable(row.member) ? row.autoStatus : dp.autoStatus, member: managedReadable(row.member) ? row.member : { ...dp.member, name: row.member.name, category: "dependencyProperty" }, dependencyRow: dp, value: value && { ...value, dependencySource: dp.value?.dependencySource || value.dependencySource } };
      });
    };
    const flatten = (rows, scope, names = [], keys = [], inheritedField = false, validKey = true, ancestorStatic, showAll = false) => sort(mergeRows(rows)).flatMap((row) => {
      if (!(root && !names.length) && !visible(row)) return [];
      const m = row.member, v = row.value, ownField = row.item ? inheritedField : isField(row), pathNames = [...names, m.name], path = pathNames.reduce((joined, name) => joined + (joined && !name.startsWith("[") ? "." : "") + name, ""), pathKeys = [...keys, m.memberKey], openKey = JSON.stringify([root?.scope || "", ...pathKeys]), open = expandedManaged.has(openKey);
      const address = { memberKey: m.memberKey, ...(scope ? { scope } : {}) }, text = managedValueText(row), kids = row.children || [];
      if (row.children || row.expandError) requestedManaged.delete(row.id);
      if (open && v?.status === "ok" && ["object", "array"].includes(v.kind) && !row.children && !row.expandError && !requestedManaged.has(row.id)) { requestedManaged.add(row.id); post("managedExpand", address); }
      const match = !query || m.name.toLowerCase().includes(query) || text.toLowerCase().includes(query);
      const below = open ? flatten(kids, row.id, pathNames, pathKeys, ownField, validKey && !row.item && m.visibility === "public" && (m.pathSegment?.kind === "property" || (m.category === "dependencyProperty" && m.pathSegment?.kind === "dependency")), ancestorStatic ?? (!!m.isStatic || m.category === "staticField"), showAll || match) : [];
      const descendantsMatch = below.some((item) => item.searchContext || item.name.toLowerCase().includes(query) || String(item.value ?? "").toLowerCase().includes(query));
      const context = ownField !== fields && open && below.length > 0;
      if ((ownField !== fields && !context) || (query && !showAll && !match && !descendantsMatch)) return [];
      const binding = (managedSnapshot?.bindings || []).find((item) => item.memberKey === m.memberKey || item.memberKey === row.dependencyRow?.member.memberKey);
      const facts = Object.fromEntries((rows || []).filter((item) => item.member.category === "typeMetadata").map((item) => [item.member.name, item.value?.scalar]));
      const keyOk = validKey && !row.item && m.visibility === "public" && (m.pathSegment?.kind === "property" || (m.category === "dependencyProperty" && m.pathSegment?.kind === "dependency")) && pathNames.every((name) => /^[A-Za-z_][A-Za-z0-9_]*$/.test(name));
      const count = mergeRows(kids).filter((kid) => visible(kid) && (kid.item ? ownField : isField(kid)) === fields).length;
      const shown = below.filter((item) => item.depth === pathNames.length + 1 && !item.context).length;
      const result = { managed: true, managedProperty: !row.item && ["clrProperty", "staticProperty", "dependencyProperty", "attachedProperty"].includes(m.category), writable: m.writable === true, rowKey: openKey, depth: pathNames.length, kind: m.category, category: root?.group?.category || (context ? (fields ? "clrField" : "clrProperty") : m.category), isStatic: ancestorStatic ?? (context ? !!below[0]?.isStatic : !!m.isStatic || m.category === "staticField"), name: (root && !names.length ? root.prefix || "" : "") + displayName(m) + (isField(row) && (rows || []).filter((item) => isField(item) && item.member.name === m.name).length > 1 ? ` (${m.declaringType})` : ""), path, value: text, tooltip: v?.runtimeType, searchContext: !!query && (showAll || (!match && descendantsMatch)), context: context ? (ownField ? "field" : "property") : undefined, openParent: open, countLabel: open && row.children ? `${query && !showAll && !match && shown < count ? `${shown} of ` : ""}${count} ${fields ? "fields" : "members"}` : undefined,
        description: [["Name", m.name], ["Value", text], ...(names.length ? [["Path", path], ...(keyOk ? [["Test key", "clr:" + path]] : [])] : []), ["Declared type", m.declaredType], ["Runtime type", v?.runtimeType], ["Declaring type", m.declaringType], ["Kind", row.item ? (m.name === "Count" ? "Item count" : "Collection item") : ({ dependencyProperty: "Dependency property", attachedProperty: "Attached property", staticProperty: "Static property", staticField: "Static field", clrField: "CLR field", clrProperty: "CLR property", typeMetadata: "Type metadata" })[m.category]], ["Category", m.category], ...(row.dependencyRow ? [["Dependency property", "Yes"], ...Object.entries(row.dependencyRow.member.dependency || {}).map(([key, value]) => [key, String(value)])] : []), ["Value source", v?.dependencySource?.baseValueSource], ["Binding", binding && [binding.kind, binding.status, binding.path].filter(Boolean).join("; ")], ...(m.category === "typeMetadata" && m.name === "FullName" ? [["Assembly", facts.AssemblyName], ["Assembly-qualified name", facts.AssemblyQualifiedName], ["Base types", facts.BaseTypes]] : [])],
        toggle: (v?.status === "ok" && ["object", "array"].includes(v.kind)) || (row.resource && !v) ? { expanded: open, label: (open ? "Collapse " : "Expand ") + m.name, run: () => { if (!expandedManaged.delete(openKey)) { expandedManaged.add(openKey); if (!row.children && !requestedManaged.has(row.id)) { requestedManaged.add(row.id); post("managedExpand", address); } } renderSidebar(); } } : undefined,
        menu: { address, name: m.name, read: managedReadable(m), copyValue: managedReadable(m) && v?.status === "ok" && v.scalar !== undefined && !["object", "array", "unavailable"].includes(v.kind), expand: v?.status === "ok" && ["object", "array"].includes(v.kind) } };
      if (!row.item && m.parameters?.length) {
        const label = m.name + "[" + m.parameters.map((parameter) => parameter.type.split(".").pop() + " " + parameter.name).join(", ") + "]";
        Object.assign(result, inputRow(m, label, false, m.unsupportedReason));
        result.menu = undefined;
      }
      const more = open && row.page?.nextToken ? [{ category: result.category, isStatic: result.isStatic, depth: pathNames.length + 1, name: "Load more", value: "Partial list", noMenu: true, action: () => managedButton("Load more", () => post("managedLoadMore", { group: row.id })) }] : [];
      const itemMore = open && row.itemPage?.nextToken ? [{ category: result.category, isStatic: result.isStatic, depth: pathNames.length + 1, name: "Load more items", value: "Partial list", noMenu: true, action: () => managedButton("Load more", () => post("managedLoadMore", { group: "items:" + row.id })) }] : [];
      const otherCount = open ? mergeRows(kids).filter((kid) => visible(kid) && (kid.item ? ownField : isField(kid)) !== fields).length : 0;
      const other = otherCount ? [{ managed: true, rowKey: openKey + ":other", depth: pathNames.length + 1, category: result.category, isStatic: result.isStatic, name: `${otherCount} ${fields ? "properties" : "fields"}: show in the ${fields ? "Properties" : "Fields"} tab`, value: "", noMenu: true, link: () => { sidebarTab = fields ? "properties" : "fields"; renderSidebar(); const target = rowByKey((fields ? ".NET/" : (result.isStatic ? "Static fields/" : "Instance fields/")) + (pathNames.length > 1 ? openKey : result.name)); if (target) { target.style.scrollMarginTop = target.style.getPropertyValue("--sticky-top") || "24px"; target.scrollIntoView?.({ block: "start" }); } } }] : [];
      const error = open && row.expandError ? [{ managed: true, searchContext: true, depth: pathNames.length + 1, category: result.category, isStatic: result.isStatic, name: row.expandFailure ? attachHeader(row.expandFailure) : row.expandError, value: "", error: true, noMenu: true, action: () => row.expandFailure ? failureButtons(row.expandFailure) : managedButton("Retry", () => post("managedExpand", address)) }] : [];
      return [result, ...error, ...below, ...itemMore, ...more, ...other];
    });
    return flatten(root ? root.rows : managedSnapshot?.rows, root?.scope);
  }
  sidebarTabs.forEach((button) => button.addEventListener("click", () => { changeList(() => { sidebarTab = button.dataset.sidebarTab; }); requestStandardLocator(); }));
  sidebarSearch.addEventListener("input", () => renderSidebar());
  element("sidebar-reset-basic").addEventListener("click", () => {
    basicProperties = [...basicDefaults];
    renderSidebar();
    post("resetBasicProperties");
  });
  let standardLocatorRequested;
  const requestStandardLocator = () => {
    if (!propertiesView || sidebarTab !== "properties" || !sidebarShowAll || !selected || !selectedProperties || !locatorEligible() || suggestion || standardLocatorRequested === selected || tutorialView) return;
    standardLocatorRequested = selected;
    post("generateLocator", { nodeId: selected });
  };
  element("sidebar-mode").addEventListener("change", (event) => { sidebarShowAll = event.currentTarget.checked; vscode.setState?.({ ...(vscode.getState?.() || {}), sidebarShowAll }); renderSidebar(); requestStandardLocator(); });
  const clearProperties = () => {
    currentProperties = undefined;
    selectedProperties = undefined;
    inputSelection = undefined; resetOptions();
    standardLocatorRequested = undefined;
    propertiesNodeId = undefined;
    expandedProperties.clear(); expandedManaged.clear(); requestedManaged.clear(); expandedBindings.clear(); expandedStyling.clear();
    renderAllProperties();
  };
  // Whether the selected object has an on-screen rectangle to outline.
  let highlightable = true;
  // The route from a root window down to a row, by what each object is (not by node id, which
  // does not survive a reload), so the host can select the same object again afterwards.
  const selectionPathFor = (nodeId) => {
    const path = [];
    let id = nodeId;
    for (let depth = 0; id !== undefined && depth < 64; depth++) {
      const entry = nodes.get(id);
      if (!entry) return undefined;
      const info = entry.node.info;
      path.unshift({
        controlType: info.controlType || "",
        automationId: info.automationId || "",
        name: info.name || "",
        className: info.className || "",
        ...(entry.root || nodes.get(entry.parentId)?.node.info.controlType === "Process" || typeof entry.index !== "number" ? {} : { index: entry.index }),
      });
      id = entry.parentId;
    }
    return path.length ? path : undefined;
  };
  const choose = (nodeId) => {
    revealNote = "";
    hint("");
    if (propertiesView && !tutorialView) loadingPreview();
    clearProperties();
    focusSelected(nodeId);
    suggestion = undefined;
    hasDetails = false;
    selecting = true;
    detailsError = "";
    detailsFailure = undefined;
    detailsGone = false;
    const entry = nodes.get(nodeId);
    renderProvisional(nodeId);
    if (entry.root) {
      selecting = false;
      post("select", { nodeId });
      locatorState("idle");
      element("generate").disabled = true;
      highlightable = false;
      renderHighlight();
      renderDefinitions({ state: "idle" });
      renderStatus();
      return;
    }
    renderDefinitions({ state: "loading" });
    locatorState("idle");
    highlightable = true;
    renderHighlight();
    renderStatus();
    post("select", { nodeId, path: selectionPathFor(nodeId) });
  };
  const rememberExpanded = () => {
    if (propertiesView) return;
    const paths = [...nodes.values()].filter((entry) => entry.open).slice(0, 200)
      .map((entry) => selectionPathFor(entry.node.nodeId)).filter(Boolean);
    post("expandedPaths", { paths });
  };
  const treeScroller = element("tree-region");
  let treePointerDown = false;
  let lastTreeScrollInput = 0;
  treeScroller.addEventListener("pointerdown", () => { treePointerDown = true; });
  window.addEventListener("pointerup", () => { treePointerDown = false; });
  window.addEventListener("pointercancel", () => { treePointerDown = false; });
  treeScroller.addEventListener("wheel", () => { lastTreeScrollInput = Date.now(); }, { passive: true });
  const revealLabels = (rows) => {
    requestAnimationFrame(() => {
      if (treePointerDown || Date.now() - lastTreeScrollInput < 250) return;
      const box = treeScroller.getBoundingClientRect();
      const positions = rows.map((row) => {
        const rect = row.querySelector(".label")?.getBoundingClientRect();
        return rect && { offsetLeft: rect.left - box.left + treeScroller.scrollLeft, width: rect.width };
      }).filter(Boolean);
      const left = WtkTreeLabels.scrollForLabels(treeScroller.scrollLeft, treeScroller.clientWidth, positions);
      if (left !== treeScroller.scrollLeft) {
        const behavior = window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth";
        if (treeScroller.scrollTo) treeScroller.scrollTo({ left, behavior });
        else treeScroller.scrollLeft = left;
      }
    });
  };
  const expand = (nodeId, open = true) => {
    const entry = nodes.get(nodeId);
    if (!entry || !entry.node.hasChildren) return;
    if (open) {
      let ancestor = nodes.get(entry.parentId);
      while (ancestor) { ancestor.open = true; ancestor = nodes.get(ancestor.parentId); }
    }
    entry.open = open;
    rememberExpanded();
    if (open && !entry.loaded && !entry.loading) {
      entry.loading = true;
      entry.row.setAttribute("aria-busy", "true");
      post("expand", { nodeId });
    }
    filter();
    if (open && entry.loaded) revealLabels([...entry.children.querySelectorAll(":scope > li > .node")]);
  };
  // What is connected to the inspector in each process, by process id: the number left of its PID.
  let inspectorUse = {};
  const renderInspectorUse = (row, processId) => {
    const count = row.querySelector(".session-count");
    if (!count) return;
    const use = inspectorUse[processId];
    count.hidden = !use;
    count.lastElementChild.textContent = use?.text ?? "";
    count.title = use?.tooltip ?? "";
    // The row has a name of its own, which would hide the number from a screen reader.
    if (use) row.setAttribute("aria-description", use.label);
    else row.removeAttribute("aria-description");
  };
  // An app that runs as administrator while VS Code doesn't: Windows lets the Spy list it, not read it.
  const isTestedApp = (node) => !!appState?.appPids?.includes(node.info.processId);
  const blockedName = (node) => (isTestedApp(node) && appState.appName) || processName(node);
  const blockedText = (node) => blockedName(node) + " runs as administrator and VS Code doesn't, so Windows won't let the Spy read it.";
  const blockedMessage = (node) => {
    const item = document.createElement("li");
    item.className = "tree-message app-blocked";
    item.setAttribute("role", "none");
    const restart = document.createElement("button");
    restart.textContent = "Restart VS Code as administrator";
    restart.addEventListener("click", () => post("restartAsAdministrator", isTestedApp(node) ? {} : { name: blockedName(node) }));
    item.append(managedNode("div", blockedText(node)), restart);
    return item;
  };
  const renderNodes = (parent, values, append = false) => {
    if (!append) {
      for (const row of parent.querySelectorAll(".node")) nodes.delete(row.dataset.nodeId);
      parent.replaceChildren();
    } else {
      parent.querySelector(":scope > .tree-message:not(.app-blocked)")?.remove();
    }
    const offset = append ? parent.children.length : 0;
    values.forEach((node, pageIndex) => {
      const index = offset + pageIndex;
      const item = document.createElement("li");
      item.setAttribute("role", "none");
      const row = document.createElement("div");
      row.className = "node";
      row.setAttribute("role", "treeitem");
      row.dataset.nodeId = node.nodeId;
      // A window of the selected application. One without a title of its own (TeamViewer's) is
      // called by the application's name rather than by its control type.
      const selectedApp =
        parent.id === "tree" &&
        !!appState?.appPids?.includes(node.info.processId);
      // A window of one of its companion processes (app.companions), which belong to it.
      const companionApp =
        parent.id === "tree" &&
        !selectedApp &&
        !!appState?.companionPids?.includes(node.info.processId);
      const name = "";
      row.setAttribute("aria-posinset", String(index + 1));
      row.setAttribute("aria-setsize", String(offset + values.length));
      row.setAttribute("aria-selected", String(node.nodeId === selected));
      row.tabIndex = node.nodeId === selected || (!selected && !nodes.size) ? 0 : -1;
      const parentRow = parent.closest("li")?.querySelector(":scope > .node");
      row.setAttribute(
        "aria-level",
        String(parent === element("tree") ? 1 : Number(parentRow?.getAttribute("aria-level") || 1) + 1),
      );
      row.classList.toggle("selected", node.nodeId === selected);
      row.title = [
        name,
        node.info.controlType,
        node.identity?.type || node.info.className,
        node.info.automationId,
      ]
        .filter(Boolean)
        .join(" · ");
      if (node.hasChildren) row.setAttribute("aria-expanded", "false");
      const toggle = document.createElement("button");
      toggle.className = "toggle codicon codicon-chevron-right";
      toggle.setAttribute(
        "aria-label",
        "Expand " + node.info.controlType + " " + node.info.name,
      );
      toggle.disabled = !node.hasChildren;
      toggle.tabIndex = -1;
      toggle.addEventListener("click", () =>
        expand(row.dataset.nodeId, !nodes.get(row.dataset.nodeId).open),
      );
      const label = document.createElement("button");
      label.className = "label";
      label.tabIndex = -1;
      const icon = document.createElement("span");
      setIcon(icon, node.info.controlType, node.identity?.type?.split(/[.+]/).pop());
      const text = document.createElement("span");
      text.className = "tree-name";
      text.textContent = name;
      label.append(icon, text);
      if (node.info.controlType === "Process" && node.info.administrator) {
        const shield = document.createElement("img");
        shield.className = "administrator-marker";
        shield.title = node.info.administrator === "blocked" ? blockedText(node) : blockedName(node) + " runs as administrator.";
        shield.alt = shield.title;
        drawShields([shield]);
        label.append(shield);
      }
      const badge = document.createElement("span");
      badge.className = "technology-badge";
      badge.textContent = WtkTreeLabels.badgeFor(node, parent.id === "tree");
      badge.title = badge.textContent + " object";
      badge.setAttribute("aria-label", badge.title);
      // The label already names the technology of an object: WPFObject, WinFormsObject, UIAObject.
      const named = { WPFObject: "WPF", WindowNode: "WPF", WinFormsObject: "WinForms", UIAObject: "UIA" }[WtkTreeLabels.kind(node)];
      if (node.info.controlType !== "Process" && badge.textContent !== named) label.append(badge);
      if (selectedApp || companionApp) {
        const marker = document.createElement("span");
        marker.className = "app-marker codicon codicon-" + (selectedApp ? "pass" : "link");
        marker.setAttribute("role", "img");
        marker.title = (selectedApp ? "Selected application" : "Companion of the selected application") +
          (appState.appName ? ": " + appState.appName : "");
        marker.setAttribute("aria-label", marker.title);
        label.append(marker);
      }
      label.addEventListener("click", (event) => {
        // The names of the wrappers that share this row choose the wrapper, which then gets a row of its own.
        const wrapper = event.target.closest?.("[data-joined-id]")?.dataset.joinedId;
        choose(wrapper ?? row.dataset.nodeId);
        if (wrapper) nodes.get(wrapper)?.row.focus();
      });
      label.addEventListener("dblclick", () =>
        expand(row.dataset.nodeId, !nodes.get(row.dataset.nodeId).open),
      );
      const metadata = document.createElement("span");
      metadata.className = "metadata";
      metadata.textContent = node.info.controlType === "Process" ? "PID " + node.info.processId : node.info.controlType;
      row.append(toggle, label);
      if (node.info.controlType === "Process") {
        const count = document.createElement("span");
        count.className = "session-count";
        const plug = document.createElement("span");
        plug.className = "codicon codicon-plug";
        plug.setAttribute("aria-hidden", "true");
        count.append(plug, document.createElement("span"));
        row.append(count);
        renderInspectorUse(row, node.info.processId);
      }
      row.append(metadata);

      const children = document.createElement("ul");
      children.setAttribute("role", "group");
      children.hidden = true;
      item.append(row, children);
      parent.append(item);
      nodes.set(node.nodeId, {
        node,
        row,
        children,
        toggle,
        label,
        icon,
        text,
        baseTitle: row.title,
        root: parent.id === "tree",
        parentId: parentRow?.dataset?.nodeId,
        index,
        loaded: node.info.controlType === "Process",
        loading: false,
        open: false,
        name,
      });
      rootIcon(nodes.get(node.nodeId));
      applyMarker(nodes.get(node.nodeId));
      applyBoxColor(nodes.get(node.nodeId));
    });
    const entries = Array.from(parent.children).map((item) => nodes.get(item.firstElementChild?.dataset.nodeId)).filter(Boolean);
    const labels = WtkTreeLabels.labelsFor(entries.map((entry) => entry.node));
    entries.forEach((entry, index) => {
      entry.name = entry.root && entry.node.info.controlType === "Process" ? WtkTreeLabels.processLabel(entry.node.info.processName || entry.node.info.name) : labels[index];
      const unpasteable = templateParts && WtkTreeLabels.pasteable(entry.node);
      entry.row.classList.toggle("unpasteable", unpasteable);
      entry.unpasteable = unpasteable;
      entry.row.setAttribute("aria-label", entry.name + (unpasteable ? " (not pasteable: template parts are shown)" : ""));
      entry.row.setAttribute("aria-setsize", String(entries.length));
      entry.baseTitle = [entry.name, entry.node.info.controlType, entry.node.identity?.type || entry.node.info.className, entry.node.info.automationId, entry.node.info.name, entry.node.info.className, entry.root ? "PID " + entry.node.info.processId : "", unpasteable ? "Template parts are shown: this label cannot be pasted into code" : ""].filter(Boolean).join(" \u00b7 ");
      applyMarker(entry);
    });
    if (selected && entries.some((entry) => entry.node.nodeId === selected) && hasDetails) {
      const cell = element("properties").querySelector("tr:first-child td");
      if (cell) cell.textContent = nodes.get(selected).name;
    }
    filter();
  };
  // Every loaded level is labelled again, e.g. when the template-parts setting changes the marks.
  const relabelAll = () => {
    for (const list of new Set([element("tree"), ...[...nodes.values()].map((entry) => entry.children)])) renderNodes(list, [], true);
  };
  const processName = (node) => node.info.processId ? (node.info.processName || node.info.name || "Process(" + node.info.processId + ")").replace(/\.exe$/i, "") : "unknown";
  const addWindowRow = (process, node) => renderNodes(process.children, [node], true);
  const removeRow = (nodeId) => {
    const entry = nodes.get(nodeId);
    if (!entry) return;
    for (const row of entry.children.querySelectorAll(".node")) nodes.delete(row.dataset.nodeId);
    entry.row.parentElement.remove();
    nodes.delete(nodeId);
  };
  let refreshRun;
  let treeRevision = -1;
  let refreshCounts;
  const updateCounts = () => {
    if (!refreshCounts) return;
    element("tree").dataset.refreshCounts = JSON.stringify(refreshCounts);
    element("refresh-counts").textContent = `Refresh: +${refreshCounts.added} added, -${refreshCounts.removed} removed, ${refreshCounts.kept} kept, ${refreshCounts.redrawn} redrawn`;
    element("refresh-counts").hidden = !appState?.showRefreshCounts;
  };
  const finishRefresh = () => {
    if (!refreshRun || refreshRun.pending || refreshRun.queue.length) return;
    const current = new Set([...nodes.values()].map((entry) => entry.row));
    const before = refreshRun.before;
    refreshCounts = { added: [...current].filter((row) => !before.rows.has(row)).length, removed: [...before.rows].filter((row) => !current.has(row)).length, kept: [...current].filter((row) => before.rows.has(row)).length, redrawn: [...before.ids].filter(([id, row]) => nodes.has(id) && nodes.get(id).row !== row).length };
    updateCounts();
    post("refreshCounts", refreshCounts);
    refreshRun = undefined;
  };
  const pumpRefresh = () => {
    if (!refreshRun) return;
    while (refreshRun.pending < 4 && refreshRun.queue.length) {
      const id = refreshRun.queue.shift();
      const entry = nodes.get(id);
      if (!entry || !entry.open || !entry.loaded) continue;
      refreshRun.pending++;
      post("refreshChildren", { nodeId: id, revision: refreshRun.revision });
    }
    finishRefresh();
  };
  const clearRemovedSelection = () => {
    if (!selected || nodes.has(selected) || selecting) return;
    selected = undefined;
    hasDetails = false;
    selecting = false;
    clearProperties();
    post("selectionRemoved");
    rememberExpanded();
    renderIdentity(undefined, "", "", undefined);
    element("object-preview").hidden = true;
    renderStatus();
  };
  const diffChildren = (entry, values) => {
    const parent = entry.children;
    const key = (node) => JSON.stringify(node.identity || node.info);
    const oldEntries = [...parent.children].map((item) => nodes.get(item.firstElementChild?.dataset.nodeId)).filter(Boolean);
    for (const node of values) {
      if (nodes.has(node.nodeId)) continue;
      const matches = oldEntries.filter((old) => key(old.node) === key(node) && !values.some((value) => value.nodeId === old.node.nodeId));
      if (matches.length !== 1 || values.filter((value) => key(value) === key(node)).length !== 1) continue;
      const existing = matches[0], oldId = existing.node.nodeId;
      nodes.delete(oldId);
      nodes.set(node.nodeId, existing);
      if (refreshRun?.before.ids.has(oldId)) {
        refreshRun.before.ids.set(node.nodeId, refreshRun.before.ids.get(oldId));
        refreshRun.before.ids.delete(oldId);
      }
      existing.row.dataset.nodeId = node.nodeId;
      for (const child of nodes.values()) if (child.parentId === oldId) child.parentId = node.nodeId;
      if (selected === oldId) selected = node.nodeId;
    }
    const keep = new Set(values.map((node) => node.nodeId));
    let removed = false;
    for (const item of [...parent.children]) {
      const id = item.firstElementChild?.dataset.nodeId;
      if (id && !keep.has(id)) {
        const old = nodes.get(id);
        const oldCount = old && oldEntries.filter((candidate) => key(candidate.node) === key(old.node)).length;
        const newCount = old && values.filter((candidate) => key(candidate) === key(old.node)).length;
        if (oldCount > 1 && newCount) continue;
        removeRow(id); removed = true;
      }
    }
    for (const node of values) {
      const existing = nodes.get(node.nodeId);
      if (!existing) renderNodes(parent, [node], true);
      else {
        const changed = JSON.stringify(existing.node.info) !== JSON.stringify(node.info);
        existing.node = node;
        if (changed && selected === node.nodeId && !selecting && !propertiesView) post("select", { nodeId: node.nodeId, path: selectionPathFor(node.nodeId) });
        existing.toggle.disabled = !node.hasChildren;
        if (!node.hasChildren) { existing.open = false; existing.row.removeAttribute("aria-expanded"); }
        else existing.row.setAttribute("aria-expanded", String(existing.open));
      }
    }
    let position = 0;
    for (const node of values) {
      const item = nodes.get(node.nodeId).row.parentElement;
      if (parent.children[position] !== item) parent.insertBefore(item, parent.children[position] || null);
      position++;
    }
    renderNodes(parent, [], true);
    [...parent.children].forEach((item, index) => {
      const child = nodes.get(item.firstElementChild?.dataset.nodeId);
      if (child) { child.index = index; child.row.setAttribute("aria-posinset", String(index + 1)); }
    });
    clearRemovedSelection();
    if (removed) rememberExpanded();
  };
  const table = (id, values) => {
    const body = element(id);
    body.replaceChildren();
    for (const [name, value] of Object.entries(values)) {
      const row = document.createElement("tr");
      const heading = document.createElement("th");
      heading.scope = "row";
      heading.textContent = name;
      const cell = document.createElement("td");
      cell.textContent =
        value == null || value === ""
          ? "—"
          : typeof value === "object"
            ? JSON.stringify(value)
            : String(value);
      row.append(heading, cell);
      body.append(row);
    }
  };
  const renderHighlight = () => {
    const button = element("highlight");
    button.disabled = !hasDetails || !highlightable;
    button.title = !hasDetails
      ? (selected && !detailsError ? "Waiting for object details." : "")
      : !highlightable ? "This object isn't visible on screen." : "";
  };
  // The locator is generated only on request: it can take 20+ seconds in a large application.
  // States: idle (offer the button), generating (spinner), ready (the locator), or idle again with
  // the reason it could not be made.
  let locatorBusy = false;
  let locatorShown = "idle";
  // An Add to page is running, from either view: a second click must not start another.
  let addingToPage = false;
  const renderAdd = () => { element("add").disabled = locatorShown !== "ready" || addingToPage; };
  const locatorState = (state, reason) => {
    locatorBusy = state === "generating";
    locatorShown = state;
    const idle = state === "idle";
    // Once the locator is shown the button/progress row has nothing to hold, so it must not leave a gap.
    element("locator-slot").hidden = state === "ready";
    element("generate").hidden = !idle;
    element("locator-busy").hidden = state !== "generating";
    // The reason is technical: the tooltip keeps it, the group says what happened.
    element("locator-failure").hidden = !(idle && reason);
    element("locator-failure").title = idle && reason ? reason : "";
    element("locator-result").hidden = state !== "ready";
    element("locator-actions").hidden = state !== "ready";
    element("generate").disabled = !idle;
    element("generate-label").textContent = reason ? "Try again" : "Generate suggested locator";
    if (state !== "ready") {
      element("badge").hidden = true;
      element("code").textContent = "";
      element("locator-result").title = "";
    }
    element("copy").disabled = state !== "ready";
    renderAdd();
  };
  const renderSuggestion = (value) => {
    suggestion = value;
    renderHighlight();
    if (!value) {
      locatorState("idle");
      return;
    }
    locatorState("ready");
    element("badge").hidden = false;
    element("code").textContent = [
      ...value.helpers.map(
        (helper) => helper.attributeName + " = " + helper.code,
      ),
      value.attributeName + " = " + value.code,
    ].join("\n");
    element("locator-result").title = element("code").textContent;
    element("badge").dataset.quality =
      value.unique && value.strategy !== "index" ? "unique" : "warning";
    element("badge").textContent =
      selectedWpf && !value.unique
        ? "Uniqueness not verified"
        : value.strategy === "index"
        ? "Index-based · fragile"
        : value.unique
          ? "Unique locator"
          : "Ambiguous · " + value.matchCount + " matches";
    element("copy-label").textContent = selectedWpf && !value.unique ? "Copy locator (unverified)" : "Copy locator";
    element("badge").title = "Strategy: " + value.strategy;
  };
  const focusSelected = (nodeId) => {
    selected = nodeId;
    for (const [id, entry] of nodes) {
      entry.row.classList.toggle("selected", id === nodeId);
      entry.row.setAttribute("aria-selected", String(id === nodeId));
      entry.row.tabIndex = id === nodeId ? 0 : -1;
    }
    joinWrappers();
  };
  element("pick").addEventListener("click", () => {
    revealNote = "";
    hint("");
    post(picking ? "stopPick" : "pick");
  });
  element("refresh").addEventListener("click", () => post("refresh"));
  element("search").addEventListener("input", () => { foundOpen = false; filter(); });
  element("search").addEventListener("keydown", (event) => {
    if (event.key === "Enter") { event.preventDefault(); searchApp(); }
    else if (event.key === "Escape" && foundOpen) { event.preventDefault(); showFound(false); }
  });
  element("search-app").addEventListener("click", searchApp);
  element("search-more").addEventListener("click", () => { if (element("search").value.trim()) searchApp(); else showFound(true); });
  element("found-close").addEventListener("click", () => { showFound(false); element("search").focus(); });
  element("found").addEventListener("keydown", (event) => { if (event.key === "Escape") { event.preventDefault(); showFound(false); element("search").focus(); } });
  element("clear-filter").addEventListener("click", () => {
    element("search").value = "";
    filter();
    element("search").focus();
  });
  element("empty-other-apps").addEventListener("click", () => {
    if (showOtherApps) return;
    showOtherApps = true;
    vscode.setState({ ...(vscode.getState() || {}), showOtherApps });
    renderStatus();
    post("showOtherApps", { enabled: true });
  });
  element("start-app").addEventListener("click", () => {
    element("start-app").disabled = true;
    post("startApp");
  });
  element("collapse").addEventListener("click", () => {
    element("search").value = "";
    for (const entry of nodes.values()) entry.open = false;
    filter();
  });
  element("template-parts").addEventListener("click", () => {
    templateParts = !templateParts;
    renderTemplateParts();
    relabelAll();
    post("showTemplateParts", { enabled: templateParts });
  });
  element("tree").addEventListener("mouseover", (event) => {
    hoveredNode = event.target.closest("[data-joined-id]")?.dataset.joinedId ?? event.target.closest(".node")?.dataset.nodeId;
    emphasizeHovered();
  });
  element("tree").addEventListener("mouseleave", () => {
    hoveredNode = undefined;
    emphasizeHovered();
  });
  element("parent-boxes").addEventListener("click", () => {
    parentBoxes = !parentBoxes;
    renderParentBoxes();
    post("showParentBoxes", { enabled: parentBoxes });
  });
  element("page-boxes").addEventListener("click", () => {
    pageBoxes = !pageBoxes;
    renderPageBoxes();
    post("showPageBoxes", { enabled: pageBoxes });
  });
  element("page-boxes-color").addEventListener("change", (event) => post("pageBoxesColor", { color: event.target.value }));
  element("other-apps").addEventListener("click", () => {
    showOtherApps = !showOtherApps;
    vscode.setState({ ...(vscode.getState() || {}), showOtherApps });
    renderStatus();
    post("showOtherApps", { enabled: showOtherApps });
  });
  element("generate").addEventListener("click", () => {
    if (!selected || !locatorEligible()) return;
    // Asking for a locator shows it, even in a folded group.
    chooseDisclosure("locator", true);
    locatorState("generating");
    post("generateLocator", { nodeId: selected });
  });
  element("copy").addEventListener("click", () =>
    post("copy", { text: element("code").textContent }),
  );
  // The host adds only the locator it suggested for this object; a stale request is refused there.
  element("add").addEventListener("click", () => {
    if (addingToPage || tutorialView || !suggestion || !selected) return;
    addingToPage = true;
    renderAdd();
    post("addToPage", { nodeId: selected, code: suggestion.code });
  });
  element("highlight").addEventListener("click", () => {
    if (selected) post("highlight", { nodeId: selected });
  });
  element("tree").addEventListener("keydown", (event) => {
    const row = event.target.closest(".node");
    if (!row) return;
    const nodeId = row.dataset.nodeId;
    const visible = [...element("tree").querySelectorAll(".node")].filter(
      (entry) => entry.getClientRects().length,
    );
    const position = visible.indexOf(row);
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      const next = visible[position + (event.key === "ArrowDown" ? 1 : -1)];
      next?.focus();
    } else if (event.key === "Home" || event.key === "End") {
      event.preventDefault();
      (event.key === "Home" ? visible[0] : visible[visible.length - 1])?.focus();
    } else if (event.key === "ArrowRight" || event.key === "ArrowLeft") {
      event.preventDefault();
      const entry = nodes.get(nodeId);
      if (event.key === "ArrowRight") {
        if (entry.node.hasChildren && !entry.open) expand(nodeId, true);
        else shownRow(entry.children.querySelector(':scope > li:not([hidden]) > .node')?.dataset.nodeId)?.focus();
      } else if (entry.open) expand(nodeId, false);
      else {
        let parent = nodes.get(entry.parentId);
        while (parent?.row.parentElement.classList.contains("joined")) parent = nodes.get(parent.parentId);
        parent?.row.focus();
      }
    } else if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      choose(nodeId);
    }
  });
  element("tree").addEventListener("focusin", (event) => {
    const row = event.target.closest(".node[role='treeitem']");
    if (!row) return;
    for (const entry of element("tree").querySelectorAll(".node[role='treeitem']"))
      entry.tabIndex = entry === row ? 0 : -1;
  });
  // The stacked layout resizes the tree's height and keeps nothing; the side-by-side layout keeps the tree's width.
  const workspace = element("workspace");
  const resize = (size) => {
    const bounds = workspace.getBoundingClientRect();
    workspace.style.setProperty("--tree-height", Math.max(100, Math.min(bounds.height - 220, size)) + "px");
  };
  // The selected object's pane needs 260px, or more when its header or the locator button are wider (a larger
  // font): measured from the elements themselves, so the Objects pane gets everything else by default.
  let detailsMin = 260;
  const fitDetails = () => {
    // Nothing to measure while the Properties view shows the selection: the pane is not laid out.
    if (ownerElsewhere()) return;
    const edges = (node) => {
      const style = window.getComputedStyle(node);
      return ["paddingLeft", "paddingRight", "borderLeftWidth", "borderRightWidth"].reduce((sum, name) => sum + (parseFloat(style[name]) || 0), 0);
    };
    const pane = element("details"), heading = element("details-heading"), title = element("details-title"), highlight = element("highlight");
    const gap = parseFloat(window.getComputedStyle(heading).columnGap) || 0;
    const headingNeed = edges(heading) + title.offsetWidth + (highlight.offsetWidth ? gap + highlight.offsetWidth : 0);
    const panel = element("locator-panel");
    const locatorNeed = panel.offsetWidth ? edges(panel) + edges(element("locator-body")) + element("generate").offsetWidth : 0;
    detailsMin = Math.max(260, Math.ceil(Math.max(headingNeed, locatorNeed) + edges(pane)));
    workspace.style.setProperty("--details-min", detailsMin + "px");
  };
  // The width the user chose, in pixels. Without one the Objects pane takes all the room the selected object does not need.
  let treeWidth;
  let treeWidthTimer;
  let treeWidthDragging = false;
  /** Shows the chosen width, clamped to the window as it is now; the chosen width itself is kept as it was. */
  const applySplit = () => {
    // The tree has the whole panel while the Properties view shows the selection; the chosen width waits.
    if (ownerElsewhere()) return undefined;
    if (narrow.matches || treeWidth === undefined) {
      workspace.style.removeProperty("--tree-width");
      delete workspace.dataset.split;
      return undefined;
    }
    const bounds = workspace.getBoundingClientRect();
    const limit = bounds.width ? bounds.width - 25 - detailsMin : Infinity;
    const shown = Math.round(Math.max(200, Math.min(limit, treeWidth)));
    workspace.style.setProperty("--tree-width", shown + "px");
    workspace.dataset.split = "custom";
    return shown;
  };
  /** The user dragged or nudged the splitter: show it, then tell the host once the user has stopped. */
  const chooseTreeWidth = (size) => {
    treeWidth = size;
    const shown = applySplit();
    if (shown === undefined) return;
    treeWidth = shown;
    clearTimeout(treeWidthTimer);
    treeWidthTimer = setTimeout(() => { treeWidthTimer = undefined; post("treeWidth", { width: shown }); }, 300);
  };
  /** The width the host kept for this workspace; what the user is doing right now wins over it. */
  const restoreTreeWidth = (size) => {
    if (treeWidthDragging || treeWidthTimer !== undefined || !Number.isFinite(size) || size <= 0 || size === treeWidth) return;
    treeWidth = size;
    applySplit();
  };
  const resetSplit = () => {
    clearTimeout(treeWidthTimer);
    treeWidthTimer = undefined;
    if (narrow.matches) { workspace.style.removeProperty("--tree-height"); return; }
    const had = treeWidth !== undefined;
    treeWidth = undefined;
    applySplit();
    if (had) post("treeWidth", { width: null });
  };
  const orientation = () =>
    element("splitter").setAttribute(
      "aria-orientation",
      narrow.matches ? "horizontal" : "vertical",
    );
  orientation();
  window.addEventListener("resize", () => {
    fitDetails();
    if (narrow.matches) {
      const size = parseFloat(workspace.style.getPropertyValue("--tree-height"));
      if (Number.isFinite(size)) resize(size);
    } else applySplit();
  });
  if (typeof ResizeObserver === "function") {
    new ResizeObserver(() => applySplit()).observe(workspace);
    const watcher = new ResizeObserver(() => { fitDetails(); applySplit(); });
    for (const id of ["generate", "highlight", "locator-panel"]) watcher.observe(element(id));
  }
  fitDetails();
  narrow.addEventListener("change", () => {
    workspace.style.removeProperty("--tree-height");
    applySplit();
    orientation();
  });
  element("splitter").addEventListener("pointerdown", (event) => {
    event.preventDefault();
    const splitter = event.currentTarget;
    splitter.setPointerCapture(event.pointerId);
    treeWidthDragging = true;
    const move = (current) => {
      const bounds = element("tree-pane").getBoundingClientRect();
      if (narrow.matches) resize(current.clientY - bounds.top);
      else chooseTreeWidth(current.clientX - bounds.left);
    };
    const stop = () => {
      treeWidthDragging = false;
      splitter.removeEventListener("pointermove", move);
      splitter.removeEventListener("lostpointercapture", stop);
    };
    splitter.addEventListener("pointermove", move);
    splitter.addEventListener("lostpointercapture", stop);
  });
  element("splitter").addEventListener("dblclick", resetSplit);
  element("splitter").addEventListener("keydown", (event) => {
    const keys = narrow.matches
      ? ["ArrowUp", "ArrowDown"]
      : ["ArrowLeft", "ArrowRight"];
    if (keys.includes(event.key)) {
      event.preventDefault();
      const step = event.key === keys[1] ? 20 : -20;
      if (narrow.matches) resize(element("tree-pane").offsetHeight + step);
      else chooseTreeWidth(element("tree-pane").offsetWidth + step);
    } else if (event.key === "Home" || event.key === "Enter") {
      event.preventDefault();
      resetSplit();
    }
  });
  element("show-properties").addEventListener("click", () => {
    element("show-properties-error").hidden = true;
    post("showProperties");
  });
  /** Gives the selection to the Properties view while it is visible (and not during the tutorial), or takes it back. */
  const applyOwner = () => {
    if (propertiesView) return;
    const elsewhere = propertiesShown && !tutorialView;
    if (elsewhere === document.body.classList.contains("properties-visible")) return;
    // Focus inside the part about to be hidden returns to the selected row, or the filter.
    if (elsewhere && document.activeElement && element("details").contains?.(document.activeElement))
      (nodes.get(selected)?.row || element("search")).focus?.({ preventScroll: true });
    document.body.classList.toggle("properties-visible", elsewhere);
    if (elsewhere) element("show-properties-error").hidden = true;
    else { fitDetails(); applySplit(); }
  };
  /** The upgrade button's label, and whether an install is running: then it spins and can't be pressed again. */
  let upgradeLabel = "";
  let upgradeBusy = false;
  const renderUpgrade = () => {
    const button = element("upgrade-package");
    button.disabled = upgradeBusy;
    button.setAttribute("aria-busy", String(upgradeBusy));
    button.textContent = upgradeBusy ? "Installing\u2026" : upgradeLabel;
    if (upgradeBusy) {
      const spinner = document.createElement("span");
      spinner.className = "codicon codicon-loading codicon-modifier-spin";
      spinner.setAttribute("aria-hidden", "true");
      button.prepend(spinner, " ");
    }
  };
  element("upgrade-package").addEventListener("click", () => {
    if (!upgradeBusy) vscode.postMessage({ type: "upgradePackage" });
  });
  window.addEventListener("message", (event) => {
    const message = event.data;
    if (message.type === "compatibilityBlocked") {
      element("tree-empty").hidden = false;
      emptyState("tree", "warning", "Spy cannot start.", message.message);
      upgradeLabel = message.label;
      upgradeBusy = !!message.busy;
      renderUpgrade();
      element("upgrade-package").hidden = false;
      return;
    }
    if (message.type === "packageInstalling") {
      upgradeBusy = message.busy;
      renderUpgrade();
      return;
    }
    if (message.type === "searchResults") { setFound(message); return; }
    if (message.type === "roots") element("upgrade-package").hidden = true;
    if (message.type === "propertiesVisibility") { propertiesShown = message.visible; applyOwner(); return; }
    if (message.type === "propertiesOpenFailed") { if (!propertiesView && !ownerElsewhere()) element("show-properties-error").hidden = false; return; }
    if (message.type === "pickedObjectGone") {
      if (message.nodeId === selected) {
        detailsGone = true;
        if (!hasDetails) { detailsError = "gone"; selecting = false; }
        else if (propertiesView) { element("properties-view-status").dataset.tone = ""; element("properties-view-status").textContent = "This object is gone. Pick it again."; element("properties-view-status").hidden = false; }
        else { revealNote = "This object is gone. Pick it again."; hint(""); }
        renderStatus();
      }
      return;
    }
    if (message.type === "addingToPage") {
      addingToPage = message.busy;
      renderAdd();
      return;
    }
    if (message.type === "disclosure") {
      // A choice made in the other view; it holds for whatever is selected.
      if (Object.hasOwn(disclosures, message.name)) {
        disclosureChoice[message.name] = message.open;
        setDisclosure(message.name, message.open);
      }
      return;
    }
    if (message.type === "selectionCleared") {
      heldManaged = undefined; testRecoveryPlace = undefined;
      selected = undefined;
      hasDetails = false;
      selecting = false;
      clearProperties();
      renderIdentity(undefined, "", "", undefined);
      element("object-preview").hidden = true;
      renderStatus();
      return;
    }
    if (message.type === "selectionPending") { if (message.keep && selected && (message.previousNodeId || message.nodeId) === selected) { if (liveActions) Object.assign(liveActions, { nodeId: message.nodeId, stale: true }); propertiesNodeId = message.nodeId; inputSelection = message.nodeId; focusSelected(message.nodeId); return; } heldManaged = undefined; testRecoveryPlace = undefined; if (propertiesView && !tutorialView) loadingPreview(); else element("object-preview").hidden = true; element("properties-view-status").replaceChildren(); element("properties-view-status").hidden = true; clearProperties(); suggestion = undefined; detailsError = ""; detailsFailure = undefined; detailsGone = false; focusSelected(message.nodeId); hasDetails = false; selecting = true; renderProvisional(message.nodeId); locatorState("idle"); renderHighlight(); renderStatus(); return; }
    if (message.type === "liveActions") {
      if (message.nodeId === propertiesNodeId) { liveActions = message; renderSidebar(); }
      return;
    }
    if (message.type === "liveActResult") { finishAction(message); return; }
    if (message.type === "dropTarget") { finishDropPick(message); return; }
    if (message.type === "progress") {
      if (!message.done && message.completed === 0 && message.target === "tree")
        element("enumeration-status").hidden = true;
      if (!tutorialView) progress(message);
    } else if (message.type === "tour") {
      if (message.tutorial) element("object-preview").hidden = true;
      if (!!message.tutorial !== !!tutorialView) {
        tasks.clear();
        liveRun = undefined; // its result does not come through the tour
        selecting = false;
        treeError = "";
        detailsError = "";
        failureTarget = undefined;
        for (const entry of nodes.values()) entry.loading = false;
        renderStatus();
      }
      const dimmed = false;
      document.body.classList.toggle("tour-dim", dimmed);
      document.body.inert = dimmed;
      element("pick").classList.toggle("tour-lit", message.tutorial ? message.tutorial.spyTarget === "pick" : !!message.spyLit);
      renderTutorial(message.tutorial);
      applyOwner();
    } else if (message.type === "inspectorUse") {
      inspectorUse = message.processes;
      for (const entry of nodes.values()) if (entry.root) renderInspectorUse(entry.row, entry.node.info.processId);
    } else if (message.type === "rootIcons") {
      rootIcons = message.icons;
      shieldIcon = message.shield ?? shieldIcon;
      drawShields(document.querySelectorAll(".administrator-marker"));
      for (const entry of nodes.values()) rootIcon(entry);
      selectionIcon(selected);
    } else if (message.type === "openBlocked") {
      const id = "process:" + message.processId;
      expand(id);
      nodes.get(id)?.row.scrollIntoView?.({ block: "nearest" });
    } else if (message.type === "parentBoxes") {
      showBoxColors(message.boxes);
    } else if (message.type === "pageBoxes") {
      openPages = message.pageBoxes;
      renderPageBoxes();
    } else if (message.type === "state") {
      appState = message;
      element("start-app").disabled = false;
      updateCounts();
      applyBasicState(message);
      if (typeof message.treeWidth === "number") restoreTreeWidth(message.treeWidth);
      if (typeof message.showOtherApps === "boolean")
        showOtherApps = message.showOtherApps;
      if (typeof message.showTemplateParts === "boolean" && message.showTemplateParts !== templateParts) {
        templateParts = message.showTemplateParts;
        relabelAll();
      }
      if (typeof message.showParentBoxes === "boolean")
        parentBoxes = message.showParentBoxes;
      if (typeof message.showPageBoxes === "boolean")
        pageBoxes = message.showPageBoxes;
      if (message.pageBoxesColor) element("page-boxes-color").value = message.pageBoxesColor;
      openPages = message.pageBoxes;
      picking = message.picking;
      element("pick-label").textContent = picking
        ? "Stop picking"
        : "Pick element";
      element("pick").setAttribute("aria-pressed", String(picking));
      element("pick").disabled = !message.hasProject;
      element("refresh").disabled = !message.hasProject;
      hint(
        picking
          ? "Hover over " + (showOtherApps ? "any app" : "the selected app") + ". Ctrl+Click to pick, Esc to cancel."
          : "",
      );
      renderStatus();
    } else if (message.type === "roots" || message.type === "rootsDiff") {
      const inPlace = message.type === "rootsDiff";
      if (message.keep && selected) selecting = true;
      if (inPlace && message.revision < treeRevision) return;
      if (propertiesView && revealNote) element("properties-view-status").hidden = true;
      treeError = ""; treeFailure = undefined; revealNote = ""; hint("");
      if (inPlace && message.refresh) { detailsError = ""; detailsFailure = undefined; element("properties-view-status").replaceChildren(); element("properties-view-status").hidden = true; }
      if (inPlace) { treeRevision = message.revision; refreshRun = undefined; }
      const before = inPlace && message.refresh ? { rows: new Set([...nodes.values()].map((entry) => entry.row)), ids: new Map([...nodes].map(([id, entry]) => [id, entry.row])) } : undefined;
      // Another app, or the same one started again: what was found is gone.
      if (!inPlace && found) setFound(undefined);
      if (!inPlace && !message.keep) {
      testRecoveryPlace = undefined; heldManaged = undefined;
      refreshRun = undefined;
      element("properties-view-status").replaceChildren(); element("properties-view-status").hidden = true;
      element("object-preview").hidden = true;
      clearProperties();
      hint("");
      coverage.clear();
      selected = undefined;
      suggestion = undefined;
      rootsLoaded = true;
      hasDetails = false;
      selecting = false;
        treeError = "";
      detailsError = "";
      detailsFailure = undefined;
      }
      const groups = new Map();
      for (const node of message.nodes) {
        const pid = node.info.processId || 0;
        if (!groups.has(pid)) groups.set(pid, []);
        groups.get(pid).push(node);
      }
      const keep = new Set(message.nodes.map((node) => node.nodeId));
      const previousSize = nodes.size;
      for (const entry of [...nodes.values()]) {
        if (entry.root && !groups.has(entry.node.info.processId)) removeRow(entry.node.nodeId);
        else if (nodes.get(entry.parentId)?.root && !keep.has(entry.node.nodeId)) removeRow(entry.node.nodeId);
      }
      if (inPlace && nodes.size < previousSize) rememberExpanded();
      for (const [pid, windows] of groups) {
        const id = "process:" + pid;
        const administrator = windows[0].info.administrator;
        const blocked = administrator === "blocked";
        if (!nodes.has(id)) {
          const name = processName(windows[0]);
          renderNodes(element("tree"), [{ nodeId: id, hasChildren: true, info: { controlType: "Process", name, processName: pid ? windows[0].info.processName : undefined, processId: pid, automationId: "process:" + name.toLowerCase(), className: "", ...(administrator ? { administrator } : {}) } }], true);
          nodes.get(id).open = !blocked;
          if (blocked) nodes.get(id).children.append(blockedMessage(nodes.get(id).node));
        }
        const process = nodes.get(id);
        if (!blocked) for (const node of windows) {
          const existing = nodes.get(node.nodeId);
          if (existing && existing.parentId !== id) removeRow(node.nodeId);
          if (!nodes.has(node.nodeId)) addWindowRow(process, node);
        }
        if (!blocked) diffChildren(process, windows);
        if (!blocked) [...process.children.children].forEach((item, index) => { const row = item.firstElementChild; row.setAttribute("aria-posinset", String(index + 1)); row.setAttribute("aria-setsize", String(windows.length)); });
        const processIndex = [...groups.keys()].indexOf(pid);
        if (element("tree").children[processIndex] !== process.row.parentElement) element("tree").insertBefore(process.row.parentElement, element("tree").children[processIndex] || null);
      }
      [...element("tree").children].forEach((item, index, all) => { item.firstElementChild.setAttribute("aria-posinset", String(index + 1)); item.firstElementChild.setAttribute("aria-setsize", String(all.length)); });
      filter();
      clearRemovedSelection();
      if (before && !propertiesView) {
        refreshRun = { revision: message.revision, before, queue: [...nodes.values()].filter((entry) => !entry.root && entry.loaded && entry.open && nodes.get(entry.parentId)?.root).map((entry) => entry.node.nodeId), pending: 0 };
        pumpRefresh();
      }
      if (!inPlace && !message.keep) {
      for (const id of [
        "properties",
        "state-properties",
        "geometry-properties",
        "automation-properties",
        "all-properties",
      ])
        table(id, {});
      renderIdentity(undefined, "", "", undefined);
      setIcon(element("selection-icon"), "");
      selectionIcon(undefined);
      locatorState("idle");
      highlightable = true;
      renderHighlight();
      }
    } else if (message.type === "wpfDetails") {
      const entry = nodes.get(message.nodeId);
      if (entry) { entry.wpfMissing = message.missing; entry.wpfBlocked = message.blocked; }
      if (selected === message.nodeId) renderWpfDetails(message.nodeId);
    } else if (message.type === "childrenDiff") {
      if (message.revision !== treeRevision) return;
      const entry = nodes.get(message.nodeId);
      if (entry && !message.blocked && !message.nextPageToken && message.nodes.length) {
        diffChildren(entry, message.nodes);
        entry.loaded = true;
        entry.loading = false;
        entry.row.removeAttribute("aria-busy");
        if (!message.nodes.length && !message.nextPageToken) {
          entry.node.hasChildren = false;
          entry.open = false;
          entry.toggle.disabled = true;
          entry.row.removeAttribute("aria-expanded");
        }
        filter();
      } else if (entry && message.blocked && !propertiesView) {
        // An empty or partial refresh keeps the rows already shown, since UI Automation can briefly
        // report no children. Say so, and let a full reload of the node decide.
        entry.children.querySelector(":scope > .tree-message")?.remove();
        const item = document.createElement("li"); item.className = "tree-message"; item.setAttribute("role", "none");
        const text = managedNode("div", message.blocked.code === "childrenIncomplete" ? "Some items could not be loaded." : message.blocked.hint || message.blocked.title || "Some items could not be loaded."); text.className = "muted";
        const retry = managedButton("Try again", () => { retry.disabled = true; entry.loaded = false; entry.loading = false; expand(message.nodeId); });
        item.append(text, retry); entry.children.append(item);
        filter();
      }
      if (refreshRun && message.revision === refreshRun.revision) {
        refreshRun.pending--;
        if (entry && !message.blocked && !message.nextPageToken && message.nodes.length) for (const item of entry.children.children) {
          const child = nodes.get(item.firstElementChild?.dataset.nodeId);
          if (child?.loaded && child.open) refreshRun.queue.push(child.node.nodeId);
        }
        pumpRefresh();
      }
    } else if (message.type === "children") {
      const entry = nodes.get(message.nodeId);
      if (entry) {
        let ancestor = nodes.get(entry.parentId);
        while (ancestor) { ancestor.open = true; ancestor = nodes.get(ancestor.parentId); }
        renderNodes(entry.children, message.nodes, message.append);
        const previousMessage = entry.children.querySelector(":scope > .tree-message");
        previousMessage?.remove();
        if (message.nextPageToken) {
          const item = document.createElement("li"); item.className = "tree-message"; item.setAttribute("role", "none");
          const button = document.createElement("button"); button.textContent = "Load more";
          button.addEventListener("click", () => { button.disabled = true; post("treeMore", { nodeId: message.nodeId, pageToken: message.nextPageToken }); });
          item.append(button); entry.children.append(item);
        }
        if (message.blocked) {
          entry.wpfBlocked = message.blocked;
          const item = document.createElement("li");
          item.className = "tree-message";
          item.setAttribute("role", "none");
          item.append(managedNode("div", message.blocked.title || "Could not connect."));
          const next = managedNode("div", message.blocked.nextStep || message.blocked.hint || ""); next.className = "muted"; item.append(next, failureButtons(message.blocked));
          entry.children.append(item);
          if (selected === message.nodeId) renderWpfDetails(message.nodeId);
        }
        entry.loaded = !message.blocked;
        entry.loading = false;
        if (selected === message.nodeId && !message.blocked) renderSidebar();
        if (message.expanded) { entry.open = true; if (message.nodes.length || message.nextPageToken) { entry.node.hasChildren = true; entry.toggle.disabled = false; entry.row.setAttribute("aria-expanded", "true"); } }
        entry.row.removeAttribute("aria-busy");
        if (!message.append && !message.nodes.length && !message.nextPageToken && !message.blocked) {
          entry.node.hasChildren = false;
          entry.open = false;
          entry.toggle.disabled = true;
          entry.row.removeAttribute("aria-expanded");
        }
        if (entry.restore) {
          const remaining = [];
          for (const saved of entry.restore) {
            const matches = [...entry.children.children].map((item) => nodes.get(item.firstElementChild?.dataset.nodeId)).filter((item) => item && JSON.stringify(item.node.identity || item.node.info) === saved.key);
            const child = matches.length === 1 ? matches[0] : undefined;
            if (child) { child.restore = saved.children; expand(child.node.nodeId); } else remaining.push(saved);
          }
          entry.restore = message.nextPageToken ? remaining : undefined;
          if (remaining.length && message.nextPageToken) post("treeMore", { nodeId: message.nodeId, pageToken: message.nextPageToken });
        }
        filter();
        if (entry.open) revealLabels([...entry.children.querySelectorAll(":scope > li > .node")]);
      }
    } else if (message.type === "suggestion") {
      if (message.nodeId !== selected) return;
      renderSuggestion(message.suggestion);
      renderSidebar();
    } else if (message.type === "suggestionLoading") {
      if (message.nodeId === selected) locatorState("generating");
    } else if (message.type === "suggestionUnavailable") {
      if (message.nodeId !== selected) return;
      suggestion = undefined;
      locatorState("idle", message.reason);
      renderSidebar();
    } else if (message.type === "definitions") {
      if (message.nodeId !== selected) return;
      renderDefinitions(message);
    } else if (message.type === "coverage") {
      for (const id of message.nodeIds) {
        const info = message.covered[id];
        if (info) coverage.set(id, info);
        else coverage.delete(id);
        applyMarker(nodes.get(id));
      }
      joinWrappers();
      if (tutorialView) refreshTutorial();
    } else if (message.type === "helperReadResult" || message.type === "managedIndexReadResult") {
      if (message.type === "helperReadResult" && message.nodeId !== selected) return;
      const key = message.type === "helperReadResult" ? "helper:" + message.name : "index:" + message.memberKey;
      if (!inputResults.has(key)) return;
      const value = message.type === "managedIndexReadResult" && message.value ? managedValueText({ value: message.value, member: { name: "" } }) : message.value;
      const error = message.error || (message.value?.status && message.value.status !== "ok" ? managedValueText({ value: message.value, member: { name: "" } }) : undefined);
      inputResults.set(key, { value, error }); renderSidebar();
    } else if (message.type === "propertiesLoading") {
      if (message.nodeId !== selected) return;
      // The list below is already usable; this only says the rest is still being read.
      const status = element("properties-view-status");
      // The actions don't wait for this, and a line that comes and goes would move their buttons under the pointer.
      if (message.loading) { if (sidebarTab === "methods" && methodsList === "actions") return; status.dataset.tone = ""; status.textContent = LOADING_ALL; status.hidden = false; }
      else if (status.textContent === LOADING_ALL) { status.textContent = ""; status.hidden = true; }
      renderStatus();
    } else if (message.type === "allProperties") {
      if (message.nodeId !== selected) return;
      selectedProperties = message.properties; testRecoveryFull = true;
      const recovering = !!testRecoveryPlace;
      if (recovering) finishTestRecovery(managedSnapshot);
      if (!recovering || testRecoveryPlace) renderSidebar();
      showProperties(isManaged(message.properties.source) && message.properties.uia ? message.properties.uia : message.properties);
      if (isManaged(message.properties.source) && message.properties.uiaMapped) table("wpf-uia-properties", { "Control type": message.properties.info.controlType, "Class name": message.properties.uia?.properties?.ClassName, Patterns: message.properties.info.patterns?.join(", ") || "None", ...message.properties.uia?.properties });
      const info = message.properties.info;
      table("automation-properties", {
        "Control type": info.controlType,
        "Class name": info.className,
        Framework: info.frameworkId,
        "Process ID": info.processId,
        Patterns: info.patterns?.join(", ") || "None",
      });
      renderStatus();
    } else if (message.type === "selected") {
      if (testRecoveryPlace) testRecoverySelected = true;
      detailsFailure = undefined; treeFailure = undefined; treeError = "";
      element("properties-view-status").replaceChildren();
      element("properties-view-status").hidden = true;
      // The tutorial has no live app to capture; otherwise the host sends the preview next.
      if (!propertiesView || tutorialView) element("object-preview").hidden = true;
      else loadingPreview();
      // What was open belongs to the object it was opened on; picking another starts closed.
      if (message.nodeId !== propertiesNodeId) { expandedProperties.clear(); expandedManaged.clear(); requestedManaged.clear(); expandedBindings.clear(); expandedStyling.clear(); }
      if (inputSelection !== message.nodeId) { inputSelection = message.nodeId; resetOptions(); }
      // Read afresh: the tree may have been reloaded, or the package upgraded.
      if (liveActions) liveActions.stale = true;
      if (message.nodeId !== propertiesNodeId) renderDefinitions({ state: "loading" });
      propertiesNodeId = message.nodeId;
      revealNote = message.revealNote || "";
      hint("");
      if (message.revealNote && propertiesView) { element("properties-view-status").textContent = message.revealNote; element("properties-view-status").hidden = false; }
      focusSelected(message.treeNodeId || message.nodeId);
      selected = message.nodeId;
      hasDetails = true;
      selecting = false;
      detailsError = "";
      detailsGone = false;
      selectedProperties = message.properties;
      const info = message.properties.info;
      const isWpf = isManaged(message.properties.source);
      selectedWpf = isWpf;
      const groups = element("property-groups"), managed = element("managed-panel");
      if (isWpf) groups.insertBefore(managed, element("wpf-uia-group"));
      else groups.parentElement.insertBefore(managed, groups.nextSibling);
      renderManaged();
      renderWpfDetails(message.nodeId);
      element("wpf-section").hidden = !isWpf; const sectionTitle = element("wpf-section").querySelector("h3"); if (isWpf && sectionTitle) sectionTitle.textContent = message.properties.source === "winforms" ? "WinForms" : "WPF";
      table("wpf-properties", isWpf ? { ClrFullClassName: message.properties.properties.ClrFullClassName, [message.properties.source === "winforms" ? "Name" : "x:Name"]: message.properties.properties[nameKey(message.properties.source)] } : {});
      for (const id of ["uia-state-group", "uia-geometry-group"]) element(id).hidden = true;
      element("uia-automation-group").hidden = isWpf;
      element("uia-all-group").hidden = isWpf && !message.properties.uiaMapped;
      element("wpf-uia-group").hidden = !isWpf || !message.properties.uiaMapped;
      element("wpf-uia-group").open = false;
      table("wpf-uia-properties", message.properties.uiaMapped ? { "Control type": info.controlType, "Class name": message.properties.uia?.properties?.ClassName, Patterns: info.patterns?.join(", ") || "Not loaded", ...message.properties.uia?.properties } : {});
      if (selectionKind() === "process" && nodes.has(message.nodeId)) renderProvisional(message.nodeId);
      else {
        setIcon(element("selection-icon"), info.controlType, String(message.properties.properties?.ClrFullClassName || "").split(/[.+]/).pop());
        selectionIcon(message.nodeId);
        renderIdentity(message.nodeId,
          info.name || info.automationId || nodes.get(message.nodeId)?.name || info.className || info.controlType,
          [info.controlType, info.frameworkId].filter(Boolean).join(" \u00b7 "),
          message.properties.ancestors);
      }
      highlightable = !!info.rect;
      renderHighlight();
      table("properties", { Name: nodes.get(message.nodeId)?.name || info.name,
        Type: isWpf ? (message.properties.properties.ClrFullClassName || "").split(".").pop().split("+").pop() : info.controlType,
        "Automation ID": info.automationId, Left: info.rect?.left, Top: info.rect?.top, Width: info.rect?.width, Height: info.rect?.height,
        Enabled: info.isEnabled, Visible: isWpf ? message.properties.properties.Visible : (info.isOffscreen === undefined ? undefined : !info.isOffscreen) });
      table("state-properties", {
        Enabled: info.isEnabled,
        Offscreen: info.isOffscreen,
      });
      table("geometry-properties", {
        Left: info.rect?.left,
        Top: info.rect?.top,
        Width: info.rect?.width,
        Height: info.rect?.height,
      });
      table("automation-properties", {
        "Control type": info.controlType,
        "Class name": info.className,
        Framework: info.frameworkId,
        "Process ID": info.processId,
        Patterns: info.patterns
          ? info.patterns.join(", ") || "None"
          : "Not loaded",
      });
      showProperties(isWpf && message.properties.uia ? message.properties.uia : message.properties);
      renderSidebar();
      // A locator the user already asked for keeps its spinner while the details arrive.
      if (message.suggestion || !locatorBusy) renderSuggestion(message.suggestion);
      renderSidebar();
      requestStandardLocator();
      renderStatus();
    } else if (message.type === "selectionRestored") {
      const restored = nodes.get(message.nodeId);
      if (restored) {
        let parent = nodes.get(restored.parentId);
        while (parent) { parent.open = true; parent = nodes.get(parent.parentId); }
        filter();
        restored.row.scrollIntoView?.({ block: "nearest" });
        revealLabels([restored.row]);
      }
    } else if (message.type === "objectPreview") {
      if (propertiesView && !tutorialView && message.nodeId === selected && !detailsFailure) renderObjectPreview(message.preview, message.reason);
    } else if (message.type === "enumerationIncomplete") {
      element("enumeration-status").dataset.tone = message.failure ? "error" : "";
      element("enumeration-status").textContent = message.failure ? attachHeader(message.failure) : message.message;
      if (message.failure) element("enumeration-status").append(" ", failureButtons(message.failure));
      element("enumeration-status").hidden = false;
      hint(message.failure ? message.failure.title + " " + message.failure.nextStep : message.message);
      if (message.failure) { element("hint").dataset.tone = "error"; element("hint").append(" ", failureButtons(message.failure)); }
      renderStatus();
    } else if (message.type === "hover") {
      hint(
        message.node.info.controlType +
          ' "' +
          message.node.info.name +
          '" · Ctrl+Click to pick, Esc to cancel.',
      );
    } else if (message.type === "picked") {
      element("search").value = "";
      foundOpen = false;
      const entry = nodes.get(message.node.nodeId);
      let ancestor = entry?.row.parentElement.parentElement.closest("li");
      while (ancestor) {
        const parent = nodes.get(ancestor.firstElementChild.dataset.nodeId);
        parent.open = true;
        ancestor = ancestor.parentElement.closest("li");
      }
      filter();
      focusSelected(message.node.nodeId);
      nodes.get(message.node.nodeId)?.label.focus();
      nodes.get(message.node.nodeId)?.row.scrollIntoView({ block: "nearest" });
      if (entry) revealLabels([entry.row]);
    } else if (message.type === "error") {
      revealNote = "";
      if (failureTarget === "details") { detailsFailure = message.failure; hasDetails = false; selecting = false; dropTestRecovery(); } else treeFailure = message.failure;
      if (propertiesView && failureTarget === "details") renderObjectPreview(undefined, undefined);
      // A failed read is said once, by the view that shows the selected object; a tree failure stays in Spy.
      const details = failureTarget === "details";
      if (details) detailsError = message.message || message.failure?.title || "Couldn't read this object.";
      else treeError = message.message || message.failure?.title || "Could not load the Spy tree.";
      failureTarget = undefined;
      // An empty tree shows the failure itself, in its place.
      if (!details && !propertiesView && !(message.failure && !nodes.size)) {
        hint(message.failure ? message.failure.title + " " + message.failure.nextStep : message.message);
        if (message.failure) { element("hint").dataset.tone = "error"; element("hint").append(" ", failureButtons(message.failure)); }
      } else hint("");
      renderStatus();
    }
  });
  renderStatus();
  post(propertiesView ? "propertiesReady" : "ready", { showOtherApps });
})();
