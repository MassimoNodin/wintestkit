(() => {
  // The page's Pages & Flows script runs first and has already taken the one handle a page may have.
  const vscode = window.vscodeApi ?? acquireVsCodeApi();
  const root = document.getElementById("card");
  const target = document.getElementById("test-target");
  const pages = document.getElementById("pages");
  const guide = document.getElementById("setup-guide");
  const notices = document.getElementById("target-notices");
  let model;
  let shownModel;
  let shownStep;
  /** The Details folds the user opened, by key, so that drawing the view again keeps them open. */
  const openFolds = new Set();

  const el = (tag, className, text) => {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  };
  const codicon = (name) => {
    const icon = el("span", "codicon codicon-" + name);
    icon.setAttribute("aria-hidden", "true");
    return icon;
  };
  const press = (id) => vscode.postMessage({ type: "tile", id });
  const tour = (action) => vscode.postMessage({ type: "tour", action });

  const tile = (spec) => {
    const node = el("button", "tile");
    node.dataset.area = spec.id;
    if (spec.disabled) node.disabled = true;
    if (spec.busy) {
      node.classList.add("busy");
      node.setAttribute("aria-busy", "true");
    }
    if (spec.tooltip) node.title = spec.tooltip;
    if (spec.alert) node.classList.add("alert");
    if (spec.locked) {
      // aria-disabled instead of disabled so the tooltip still shows on hover.
      node.classList.add("locked");
      node.setAttribute("aria-disabled", "true");
    }
    node.setAttribute(
      "aria-label",
      (spec.overline ? spec.overline + ", " : "") + spec.title + (spec.subtitle ? ", " + spec.subtitle : ""),
    );

    const icon = el("span", "tile-icon");
    if (spec.tone) icon.dataset.tone = spec.tone;
    if (
      spec.icon &&
      /^data:image\/(?:png|svg\+xml);base64,[A-Za-z0-9+/]+={0,2}$/.test(spec.icon)
    ) {
      const image = el("img");
      image.alt = "";
      image.src = spec.icon;
      icon.classList.add("has-image");
      icon.append(image);
    } else {
      icon.append(
        codicon(
          spec.codicon +
            (spec.codicon === "loading" ? " codicon-modifier-spin" : ""),
        ),
      );
    }
    const text = el("span", "tile-text");
    if (spec.overline) text.append(el("span", "tile-overline", spec.overline));
    text.append(el("span", "tile-title", spec.title));
    if (spec.subtitle) {
      const subtitle = el("span", "tile-subtitle", spec.subtitle);
      if (spec.subtitleTone) subtitle.dataset.tone = spec.subtitleTone;
      text.append(subtitle);
    }
    node.append(icon, text);
    // A tile with a menu shows the menu button at its edge instead of the decorative icon.
    if (spec.chevron && !spec.menu) node.append(codicon((spec.trailing ?? "chevron-down") + " tile-chevron"));
    node.addEventListener("click", () => {
      if (spec.locked || node.disabled) return;
      if (spec.id === "initProject") {
        node.disabled = true;
        node.setAttribute("aria-busy", "true");
        const title = node.querySelector(".tile-title");
        if (title) title.textContent = "Initializing project…";
        icon.replaceChildren();
        icon.append(codicon("loading codicon-modifier-spin"));
      }
      press(spec.id);
    });
    return node;
  };

  /** A problem's button: the first is the repair, the rest are alternatives. A checklist step's button (`tour`) runs as the checklist's does. */
  const problemButton = (action, primary) => {
    const button = el("button", primary ? "primary" : "secondary", action.label);
    button.disabled = !!action.disabled;
    if (action.busy) {
      button.setAttribute("aria-busy", "true");
      button.append(codicon("loading codicon-modifier-spin"));
    }
    button.addEventListener("click", () => {
      if (button.disabled) return;
      if (action.tour) tour(action.id);
      else press(action.id);
    });
    return button;
  };
  /** A Details fold that stays open when the sidebar is drawn again: `key` names it across redraws. */
  const fold = (className, key) => {
    const details = el("details", className);
    details.dataset.fold = key;
    details.open = openFolds.has(key);
    details.addEventListener("toggle", () => {
      if (details.open) openFolds.add(key);
      else openFolds.delete(key);
    });
    return details;
  };

  const messageHint = (message) => {
    const hint = el("div", "hint");
    hint.dataset.tone = message.tone;
    hint.setAttribute("role", "status");
    if (message.icon) {
      const icon = codicon(message.icon);
      icon.classList.add("hint-icon");
      hint.append(icon);
    }
    hint.append(el("span", "hint-text", message.text));
    if (message.action) {
      const link = el("button", "", message.action.label);
      link.addEventListener("click", () => press(message.action.id));
      hint.append(link);
    }
    if (message.actions?.length || message.details?.length) hint.classList.add("hint-problem");
    if (message.actions?.length) {
      const buttons = el("div", "hint-actions");
      message.actions.forEach((action, index) => buttons.append(problemButton(action, index === 0)));
      hint.append(buttons);
    }
    if (message.details?.length) {
      const details = fold("hint-details", "hint:" + message.text);
      details.append(el("summary", "", "Details"));
      for (const line of message.details) details.append(el("div", "hint-detail", line));
      hint.append(details);
    }
    if (message.dismiss) {
      const close = el("button", "hint-dismiss");
      close.title = "Dismiss";
      close.setAttribute("aria-label", "Dismiss");
      close.append(codicon("close"));
      close.addEventListener("click", () => press(message.dismiss));
      hint.append(close);
    }
    return hint;
  };

  const STRIP_ICONS = {
    ok: "pass-filled",
    missing: "error",
    outdated: "warning",
    busy: "loading codicon-modifier-spin",
    error: "error",
  };
  /** Under the interpreter tile: whether wintestkit is installed there, with the button that fixes it. */
  const strip = (spec) => {
    const node = el("div", "strip");
    node.dataset.area = "package";
    node.dataset.state = spec.state;
    // A problem needs its whole title and a button under it; the other strips stay on one line.
    if (spec.state === "missing" || spec.state === "error") node.classList.add("stacked");
    if (spec.tooltip) node.title = spec.tooltip;
    const icon = codicon(STRIP_ICONS[spec.state] ?? "info");
    icon.classList.add("strip-icon");
    node.append(icon, el("span", "strip-text", spec.text));
    if (spec.action) {
      const button = el("button", "strip-action", spec.action.label);
      button.addEventListener("click", () => press(spec.action.id));
      node.append(button);
    }
    return node;
  };
  const IMAGE_ICON = /^data:image\/(?:png|svg\+xml);base64,[A-Za-z0-9+/]+={0,2}$/;
  /** Under the application tile: the programs that belong to it, each with its processes. */
  const companions = (rows) => {
    const list = el("div", "companions");
    list.dataset.area = "companions";
    list.setAttribute("role", "list");
    list.setAttribute("aria-label", "Companion processes");
    for (const row of rows) {
      const item = el("button", "companion");
      item.setAttribute("role", "listitem");
      item.dataset.running = String(row.running);
      item.title = row.tooltip;
      item.setAttribute("aria-label", row.title + (row.status ? ", " + row.status : ""));
      const icon = el("span", "companion-icon");
      if (row.icon && IMAGE_ICON.test(row.icon)) {
        const image = el("img");
        image.alt = "";
        image.src = row.icon;
        icon.append(image);
      } else icon.append(codicon("window"));
      item.append(codicon("indent companion-branch"), icon, el("span", "companion-title", row.title));
      if (row.status) item.append(el("span", "companion-status", row.status));
      item.addEventListener("click", () => press("companions"));
      list.append(item);
    }
    return list;
  };
  const tileGroup = (spec) => {
    const group = el("div", "tile-group");
    if (spec.alert) group.dataset.state = "error";
    else if (["missing", "error", "outdated"].includes(spec.strip?.state)) group.dataset.state = spec.strip.state;
    const row = el("div", "tile-row");
    row.append(tile(spec));
    group.append(row);
    if (spec.menu) {
      // The menu is a button of its own, in the trailing icon's place: the tile still does what pressing it did.
      row.classList.add("has-menu");
      const menu = el("button", "tile-menu");
      menu.dataset.menu = spec.menu.open;
      menu.title = spec.menu.tooltip;
      menu.setAttribute("aria-label", spec.menu.tooltip);
      menu.setAttribute("aria-haspopup", "menu");
      menu.append(codicon("menu"));
      menu.addEventListener("click", () => press(spec.menu.open));
      row.append(menu);
    }
    if (spec.strip) group.append(strip(spec.strip));
    if (spec.companions?.length) group.append(companions(spec.companions));
    return group;
  };

  /** The Spy tour has moved to the bottom panel; the sidebar only points the way. */
  const handoff = () => {
    const box = el("section", "callout tutorial-handoff");
    box.setAttribute("aria-label", "Tutorial continues in WinTestKit Spy");
    const head = el("div", "callout-head");
    head.append(el("span", "callout-step", "Optional Extra Feature Tutorial"));
    box.append(head,
      el("span", "tutorial-handoff-arrow", "\u2198"),
      el("h2", "callout-title", "Continue in WinTestKit Spy below"),
      el("p", "callout-text", "The tutorial has moved to the bottom panel, beside the controls it introduces. Follow the matching arrow there."));
    const reveal = el("button", "secondary", "Show tutorial in bottom panel");
    reveal.addEventListener("click", () => tour("openSpy"));
    box.append(reveal);
    return box;
  };

  const MARKS = { done: "check", open: "circle-large-filled", waiting: "circle-large-outline", attention: "warning" };
  /** A button of the open step: what it says, and which action it sends. */
  const stepButton = (spec) => {
    const button = el("button", spec.primary ? "primary" : "secondary", spec.label);
    button.disabled = !!spec.disabled;
    if (spec.busy) {
      button.setAttribute("aria-busy", "true");
      button.append(codicon("loading codicon-modifier-spin"));
    }
    button.addEventListener("click", () => {
      if (button.disabled) return;
      if (spec.id === "initProject") {
        button.disabled = true;
        button.textContent = "Initializing project\u2026";
        button.setAttribute("aria-busy", "true");
        button.append(codicon("loading codicon-modifier-spin"));
      }
      tour(spec.id);
    });
    return button;
  };
  /** One line of the checklist. Only the first step not done carries its explanation and buttons. */
  const checkRow = (row) => {
    const item = el("li", "check-row");
    item.dataset.step = row.step;
    const state = row.attention ? "attention" : row.state;
    item.dataset.state = state;
    if (row.state === "open") item.setAttribute("aria-current", "step");
    const mark = codicon(MARKS[state] ?? MARKS.waiting);
    mark.classList.add("check-mark");
    const main = el("div", "check-main");
    const line = el("div", "check-line");
    line.append(el("span", "check-label", row.label));
    if (row.value) line.append(el("span", "check-value", row.value));
    main.append(line);
    const lines = row.problem?.details ?? row.details ?? [];
    if (row.text || row.buttons.length || row.problem || lines.length) {
      const body = el("div", "check-body");
      if (row.title) body.append(el("p", "check-title", row.title));
      if (row.text) body.append(el("p", "check-text", row.text));
      if (row.note) body.append(el("p", "check-note", row.note));
      if (row.problem || row.buttons.length) {
        const actions = el("div", "check-actions");
        row.problem?.actions.forEach((action, index) => actions.append(problemButton(action, index === 0)));
        for (const spec of row.buttons) actions.append(stepButton(spec));
        body.append(actions);
      }
      if (lines.length) {
        const details = fold("check-details", "row:" + row.step);
        details.append(el("summary", "", "Details"));
        for (const text of lines) details.append(el("div", "check-detail-line", text));
        body.append(details);
      }
      main.append(body);
    }
    item.append(mark, main);
    return item;
  };
  /** The setup checklist: passed steps are a tick and their value, the first one not done explains itself. */
  const checklist = (view) => {
    const list = view.checklist;
    const box = el("section", "checklist");
    box.dataset.kind = view.kind;
    box.setAttribute("aria-label", list.title);
    const head = el("div", "checklist-head");
    head.append(el("h2", "checklist-title", list.title), el("span", "checklist-count", list.done + " of " + list.total));
    const rows = el("ol", "checklist-rows");
    for (const row of list.rows) rows.append(checkRow(row));
    box.append(head, rows);
    if (view.step !== "complete") {
      const skip = el("button", "checklist-skip", "Skip setup");
      skip.addEventListener("click", () => tour("skip"));
      const foot = el("div", "checklist-foot");
      foot.append(skip, el("span", "checklist-note", "Nothing runs until you launch."));
      box.append(foot);
    }
    return box;
  };

  const render = () => {
    const scrollTop = target.scrollTop;
    const guideScroll = guide.children[0]?.scrollTop ?? 0;
    root.replaceChildren();
    guide.replaceChildren();
    notices.replaceChildren();
    if (!model) return;
    const step = model.tour
      ? [model.tour.phase, model.tour.step, model.tour.kind].join(":")
      : undefined;
    const solo = model.kind === "disabled" || model.kind === "blocked";
    document.body.classList.toggle("solo", solo);
    pages.hidden = solo;
    let grid;
    if (model.tiles.length) {
      grid = el("div");
      grid.id = "tiles";
      if (solo) grid.classList.add("solo");
      for (const spec of model.tiles) grid.append(tileGroup(spec));
      root.append(grid);
    }
    if (model.tour) {
      const box = model.tour.phase === "extras" ? handoff() : checklist(model.tour);
      guide.append(box);
      if (step === shownStep) box.scrollTop = guideScroll;
    }
    if (model.message) notices.append(messageHint(model.message));
    if (model.lastRun) notices.append(lastRunNotice(model.lastRun));
    target.scrollTop = scrollTop;
    shownStep = step;
  };

  /** "Today at 1:09 PM", "Yesterday at 4:30 PM", or the date for anything older. */
  const when = (at) => {
    const date = new Date(at);
    const time = date.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
    const day = (value) => new Date(value.getFullYear(), value.getMonth(), value.getDate()).getTime();
    const apart = Math.round((day(new Date()) - day(date)) / 86400000);
    const label = apart === 0 ? "Today" : apart === 1 ? "Yesterday" : date.toLocaleDateString();
    return label + " at " + time;
  };

  /** An informational notice: blue, closable, with the totals and a link to the report. */
  const lastRunNotice = (run) => {
    const hint = el("div", "hint last-run");
    hint.dataset.tone = "info";
    hint.setAttribute("role", "status");
    const icon = codicon("info");
    icon.classList.add("hint-icon");
    const count = (name, value, noun) => {
      const label = value + " " + (value === 1 ? "test" : "tests") + " " + noun;
      const item = el("span", "run-count " + name);
      item.append(codicon(name === "passed" ? "pass" : "error"), el("span", "", label));
      return item;
    };
    const text = el("span", "hint-text");
    text.append(
      el("span", "run-label", "Last run was " + when(run.at)),
      count("passed", run.passed, "passed"),
      count("failed", run.failed, "failed"),
    );
    if (run.report) {
      const open = el("span", "run-report");
      const link = el("button", "hint-action");
      link.title = "Open the report";
      link.append(codicon("go-to-file"), el("span", "", "View the Report"));
      link.addEventListener("click", () => press(run.open));
      open.append(link, el("span", "", "to diagnose issues"));
      text.append(open);
    }
    hint.append(icon, text);
    const close = el("button", "hint-dismiss");
    close.title = "Dismiss";
    close.setAttribute("aria-label", "Dismiss");
    close.append(codicon("close"));
    close.addEventListener("click", () => press(run.dismiss));
    hint.append(close);
    return hint;
  };

  window.addEventListener("message", (event) => {
    if (event.data?.type !== "model") return;
    model = event.data.model;
    // Most refreshes change nothing; drawing the same view again would only reset what the user opened.
    const text = JSON.stringify(model);
    if (text === shownModel) return;
    shownModel = text;
    render();
  });
  vscode.postMessage({ type: "ready" });
})();
