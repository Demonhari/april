/* Presentation only. All commands still go through the original controls. */
(() => {
  "use strict";
  const paths = {
    close: "M6 6l12 12M18 6 6 18",
    activity: "M2 12h5l3-8 4 16 3-8h5",
    lock: "M5 10h14v11H5zM8 10V7a4 4 0 1 1 8 0v3",
    clock: "M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M12 7v5l4 2",
    tasks: "m3 6 2 2 4-5M12 6h9M3 16l2 2 4-5M12 16h9",
    code: "m7 7-5 5 5 5m10-10 5 5-5 5M14 4l-4 16",
    person: "M16 7a4 4 0 1 1-8 0 4 4 0 1 1 8 0ZM4 21v-2c0-6 16-6 16 0v2",
    exit: "M10 4H5q-2 0-2 2v12q0 2 2 2h5M9 12h12m-5-5 5 5-5 5",
    usage: "M21 12a9 9 0 1 1-9-9v9ZM16 3a10 10 0 0 1 5 5h-5Z",
    right: "m9 6 6 6-6 6",
    april: "M3 19 10 4a2.2 2.2 0 0 1 4 0l7 15M6 13h9l-3 6H3",
    panel: "M5 3.5h14q2 0 2 2v13q0 2-2 2H5q-2 0-2-2v-13q0-2 2-2ZM9 4v16",
    newChat: "M11 4H6a3 3 0 0 0-3 3v11a3 3 0 0 0 3 3h11a3 3 0 0 0 3-3v-6M9 15l.8-3.9 8-8a2.1 2.1 0 0 1 3 3l-8 8Z",
    search: "M17.5 10.5a7.25 7.25 0 1 1-14.5 0 7.25 7.25 0 1 1 14.5 0ZM16 16l5 5",
    library: "M4 4v16M8 4v16M12 6v14M15.5 4 21 19",
    file: "M6 2.5h8l5 5V20q0 1.5-2 1.5H6q-2 0-2-2v-15q0-2 2-2ZM13 3v6h6M8 13h7M8 17h5",
    branch: "M6 3v13M6 21a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5ZM18 8a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5Zm0 0c0 8-8 3-11 8",
    folder: "M3 7a2 2 0 0 1 2-2h5l2 2h7a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2ZM3 10h18",
    folderPlus: "M3 7a2 2 0 0 1 2-2h5l2 2h7a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2ZM9 14h6m-3-3v6",
    more: "M5 12h.1M12 12h.1M19 12h.1",
    grid: "M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z",
    add: "M12 4v16M4 12h16",
    down: "m6 9 6 6 6-6",
    check: "m5 12 5 5L20 7",
    mic: "M9 5a3 3 0 0 1 6 0v7a3 3 0 0 1-6 0ZM5 11v1a7 7 0 0 0 14 0v-1M12 19v3",
    voice: "M3 10v4M7.5 6v12M12 3v18M16.5 7v10M21 10v4",
    send: "M12 20V4M5 11l7-7 7 7",
    stop: "M7 7h10v10H7Z",
    share: "M12 15V3m-5 5 5-5 5 5M4 12v6a3 3 0 0 0 3 3h10a3 3 0 0 0 3-3v-6",
    temporary: "M13.5 2.5a9.5 9.5 0 0 1 3.5 17.6M13.5 21.5a10 10 0 0 1-5-.6L3 22l1.3-5M2.6 13.5a10 10 0 0 1 0-3.2M4 6.7a9 9 0 0 1 2.8-2.8M10 2.6h.1",
    attach: "m19 11-8.5 8.5a5.3 5.3 0 0 1-7.5-7.5l9-9a3.8 3.8 0 0 1 5.4 5.4L9 16.8a2 2 0 0 1-2.8-2.8l7.6-7.6",
    screen: "M3 8V5q0-2 2-2h3m8 0h3q2 0 2 2v3m0 8v3q0 2-2 2h-3m-8 0H5q-2 0-2-2v-3m13-4a4 4 0 1 1-8 0 4 4 0 1 1 8 0Z",
    options: "M3 7h3m6 0h9M3 17h9m6 0h3M12 7a3 3 0 1 1-6 0 3 3 0 0 1 6 0Zm6 10a3 3 0 1 1-6 0 3 3 0 0 1 6 0Z",
    retry: "M20 10a8.2 8.2 0 0 0-14-4L3 9M3 4v5h5M4 14a8.2 8.2 0 0 0 14 4l3-3m0 5v-5h-5",
    copy: "M10 8h9q2 0 2 2v9q0 2-2 2h-9q-2 0-2-2v-9q0-2 2-2ZM4 16q-1 0-1-2V5q0-2 2-2h9q2 0 2 2",
    speaker: "M3 9h4l5-5v16l-5-5H3ZM16 8a6 6 0 0 1 0 8M19 5a10 10 0 0 1 0 14",
    save: "M12 3v12m-5-5 5 5 5-5M4 16v3a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-3",
    bookmark: "M6 5q0-2 2-2h8q2 0 2 2v16l-6-4-6 4Z",
    pin: "m10 3 11 11m-9-9-6 5-4 1 11 11 1-5 5-5M8 16l-5 5",
    archive: "M3 4h18v5H3zM5 9v11h14V9M10 13h4",
    trash: "M3 6h18M9 6V3h6v3M5 6l1 15h12l1-15M10 10v7m4-7v7",
  };
  function icon(name) {
    const ns = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(ns, "svg");
    const path = document.createElementNS(ns, "path");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("aria-hidden", "true");
    svg.setAttribute("class", "glyph glyph-" + name);
    path.setAttribute("d", paths[name]);
    svg.append(path);
    return svg;
  }
  function button(label, name) {
    const node = el("button", "icon-button");
    node.type = "button";
    node.title = label;
    node.setAttribute("aria-label", label);
    if (name) node.append(icon(name));
    return node;
  }
  const side = $("side"), header = $("main").querySelector("header");
  const composer = document.querySelector(".composer"), input = $("input");
  const compact = () => document.body.dataset.shellExpanded !== "true";
  const brand = side.querySelector(".brand");
  brand.replaceChild(icon("april"), brand.firstChild);
  brand.title = "APRIL";
  for (const [id, name] of Object.entries({
    "shell-sidebar-toggle":"panel", "shell-side-close":"panel", "shell-header-more":"more",
    "shell-tools-toggle":"add", "voice-open":"voice", send:"send", stop:"stop", "project-new":"add"
  })) $(id).replaceChildren(icon(name));
  $("temporary").title = "Temporary chat";
  $("temporary").setAttribute("aria-label", "Temporary chat");
  $("temporary").replaceChildren(icon("temporary"));
  $("share-chat").prepend(icon("share"));
  document.getElementById("shell-expanded").replaceChildren(icon("grid"), el("span", "", "Use compact shortcuts"));
  document.getElementById("shell-nav-toggle").textContent = "More";
  $("library").textContent = "Library";
  side.querySelector(".shell-nav-primary").prepend($("library"));
  const workspace = side.querySelector(".workspace-nav");
  workspace.prepend($("work-board"));
  for (const [id, name] of Object.entries({
    new:"newChat", library:"library", documents:"file", "studio-open":"branch",
    "shell-nav-toggle":"more", attach:"attach", "workspace-folder":"folder", "capture-screen":"screen",
    "composer-recording":"mic", "turn-options":"options", "intelligence-suggest":"bookmark"
  })) $(id).prepend(icon(name));
  const search = el("label", "chat-search");
  $("search").before(search);
  search.append(icon("search"), $("search"));

  window.aprilDecorateActions = (node, actionNames) => {
    for (const action of node.querySelectorAll(".tools > button")) {
      const label = action.textContent;
      if (!actionNames.has(label)) continue;
      action.title = label;
      action.prepend(icon(actionNames.get(label)));
    }
  };
  window.aprilDecorateHistory = (summary, actions) => {
    summary.replaceChildren(icon("more"));
    const names = ["pin", "newChat", "archive", "folder", "trash"];
    Array.from(actions.children).forEach((item, i) => {
      item.replaceChildren(icon(names[i]), el("span", "", item.title));
    });
  };

  // Keep the same controls, values and authorisation handlers across layouts.
  const moves = [];
  function shortcut(node, section) {
    const location = document.createComment("shortcut");
    node.before(location);
    moves.push(() => {
      if (compact()) location.after(node);
      else section.append(node);
    });
  }
  const account = $("account"), profile = document.getElementById("shell-account-toggle");
  const user = el("span", "profile-name"), profileText = el("span", "profile-text");
  profileText.append(user, el("span", "caption", "ChatGPT plan"));
  profile.lastChild.remove();
  profile.append(profileText);
  const sidebarFooter = el("div", "sidebar-footer");
  account.before(sidebarFooter);
  sidebarFooter.append(account, document.getElementById("shell-expanded"));
  const login = button("Sign in");
  login.textContent = "Sign in";
  login.className = "sign-in-shortcut primary";
  login.onclick = () => {
    if (document.body.dataset.shellSidebar === "closed") document.getElementById("shell-sidebar-toggle").click();
    (state.signing_in ? $("signin-cancel") : $("connect")).focus();
  };
  header.querySelector(".header-spacer").after(login);
  header.insertBefore($("temporary"), $("share-chat"));
  $("shell-tools-menu").append(document.getElementById("intelligence-suggest"));
  for (const tool of $("shell-tools-menu").children) {
    if (!tool.title) tool.title = tool.textContent.trim();
    if (!tool.hasAttribute("aria-label")) tool.setAttribute("aria-label", tool.textContent.trim());
  }
  $("refresh").replaceChildren(icon("retry"));

  const accountActions = $("account-actions");
  accountActions.prepend($("identity"));
  for (const [id, name] of Object.entries({
    preferences:"options", capabilities:"grid", usage:"usage", disconnect:"exit", reconnect:"retry"
  })) $(id).prepend(icon(name));

  // The existing settings form owns Save and Cancel. Linked native dialogs keep their own review steps.
  const settings = $("settings-dialog");
  const categories = settings.querySelectorAll("[data-section]");
  const links = settings.querySelectorAll("[data-control]");
  function openSection(name) {
    for (const tab of categories) {
      const selected = tab.dataset.section === name;
      tab.setAttribute("aria-pressed", String(selected));
      document.getElementById("settings-" + tab.dataset.section).hidden = !selected;
    }
    settings.querySelector(".settings-body").scrollTop = 0;
  }
  const symbols = {general:"options", personalization:"newChat", memory:"bookmark", apps:"grid", account:"person"};
  for (const tab of categories) {
    tab.prepend(icon(symbols[tab.dataset.section]));
    tab.onclick = () => openSection(tab.dataset.section);
  }
  for (const link of links) {
    const target = document.getElementById(link.dataset.control);
    link.append(icon("right"));
    link.onclick = () => {
      if (settings.open && !target.disabled && !target.hidden) target.click();
    };
  }
  function settingsState() {
    if (!settings.open) return;
    settings.querySelector(".settings-email").textContent = state.email || "";
    for (const link of links) {
      const target = document.getElementById(link.dataset.control);
      link.disabled = target.disabled;
      link.hidden = target.hidden;
    }
  }
  $("preferences").addEventListener("click", () => { openSection("general"); settingsState(); });
  settings.addEventListener("close", () => {
    settings.querySelector(".settings-email").textContent = "";
    openSection("general");
  });

  const caption = side.querySelector(":scope > .caption");
  const filter = el("div", "history-options popover"), historyLabel = el("span");
  const sort = button("Chat history options", "options");
  caption.classList.add("history-heading");
  caption.replaceChildren(historyLabel, sort);
  caption.after(filter);
  filter.append($("sort-chats").parentNode, $("archived").parentNode);
  window.aprilHistoryLabel = archived => {
    historyLabel.textContent = archived ? "Archived chats" : "Chats";
  };
  window.aprilHistoryLabel(showArchived);
  const privacy = $("private-chats");
  const projectRow = $("project-filter").parentNode;
  const projects = el("div", "projects");
  const projectHeading = el("div", "project-heading");
  const projectToggle = button("Projects", "down");
  projectToggle.className = "project-toggle";
  projectToggle.prepend(el("span", "", "Projects"));
  caption.before(projects);
  projectHeading.append(projectToggle);
  projects.append(projectHeading, projectRow);
  projectHeading.append($("project-new"));
  const projectFiles = $("project-knowledge");
  projectFiles.textContent = "Project files";
  workspace.prepend(projectFiles);
  const projectList = el("div", "project-list");
  projects.append(projectList);
  // Expanded shortcuts get an independently scrolling list. On narrower windows
  // the same panel fits between search and history, leaving the composer usable.
  const tray = el("aside", "shortcut-tray");
  tray.id = "shortcut-tray";
  tray.setAttribute("aria-label", "Shortcuts");
  const trayHead = el("div", "shortcut-head"), trayClose = button("Close shortcuts", "close");
  const shortcutToggle = document.getElementById("shell-expanded");
  trayHead.append(el("strong", "", "Shortcuts"), trayClose);
  trayClose.onclick = () => {
    shortcutToggle.click();
    (shortcutToggle.offsetWidth ? shortcutToggle : document.getElementById("shell-sidebar-toggle")).focus();
  };
  shortcutToggle.setAttribute("aria-controls", tray.id);
  const trayBody = el("div", "shortcut-scroll");
  trayBody.tabIndex = 0;
  trayBody.setAttribute("aria-label", "Conversation and workspace shortcuts");
  tray.append(trayHead, trayBody);
  const group = title => {
    const section = el("section");
    if (title) section.append(el("h3", "", title));
    trayBody.append(section);
    return section;
  };
  shortcut($("shell-header-actions"), group("Conversation"));
  shortcut(workspace, group("Workspace"));
  const chatGroup = group("Chats and projects");
  shortcut(projectRow, chatGroup);
  shortcut(filter, chatGroup);
  shortcut(accountActions, group(""));
  const symbolsById = {
    "activity-open":"activity", "context-summary-open":"file", "command-open":"search",
    "move-conversation":"lock", "project-evidence-open":"bookmark", "project-knowledge":"folder",
    "work-board":"tasks", "running-tasks-open":"activity", schedules:"clock", "coding-open":"code",
    "remote-work-open":"screen", "research-audit-open":"search", "response-eval-open":"check",
    "dataset-open":"grid", "video-review-open":"screen", "analytics-open":"usage",
    "assistants-open":"person", "study-open":"bookmark", "directory-open":"library",
    "inbox-open":"archive", "space-open":"folder", "responsibilities-open":"tasks", "briefing-open":"file",
    "code-projects-open":"branch", "demonstration-open":"clock"
  };
  for (const [id, name] of Object.entries(symbolsById)) {
    const node = document.getElementById(id);
    if (node) node.prepend(icon(name));
  }
  const primary = side.querySelector(".shell-nav-primary");
  const inlineTray = matchMedia("(max-width:1039px)");
  function placeTray() {
    tray.hidden = compact();
    const inline = !compact() && (inlineTray.matches || !$("studio").hidden ||
      !!document.querySelector(".shell-dock[open]"));
    document.getElementById("shell-nav-toggle").hidden = inline;
    side.classList.toggle("inline-shortcuts", inline);
    if (inline) {
      projects.before(tray);
      workspace.before(primary);
      projectRow.append($("project-new"));
    } else {
      $("main").after(tray);
      document.getElementById("shell-nav-toggle").before(primary);
      projectHeading.append($("project-new"));
    }
  }
  inlineTray.addEventListener("change", placeTray);
  // A repository preview shares the right edge with shortcuts. Keep both usable
  // without closing the studio or losing any draft when the available width changes.
  new MutationObserver(() => { if (!compact()) placeTray(); })
    .observe($("studio"), {attributeFilter:["hidden"]});
  document.addEventListener("close", event => {
    if (!compact() && event.target.classList?.contains("shell-dock")) placeTray();
  }, true);
  let projectOpen = true, projectKey = "";
  function renderProjects() {
    const field = $("project-filter");
    const key = JSON.stringify([field.dataset.key, field.value, projectOpen, compact(), field.disabled, $("project-new").disabled]);
    if (key === projectKey) return;
    projectKey = key;
    projectToggle.setAttribute("aria-expanded", String(projectOpen));
    projectToggle.firstChild.textContent = !projectOpen && field.value ? field.value : "Projects";
    projectRow.hidden = compact() && (!projectOpen || !field.value && field.options.length <= 4);
    projectList.hidden = !projectOpen;
    projectList.replaceChildren();
    for (const option of Array.from(field.options).slice(1, 4)) {
      const item = el("button", "project-link");
      item.append(icon("folder"), el("span", "", option.label));
      item.setAttribute("aria-pressed", String(option.selected));
      item.disabled = field.disabled;
      item.onclick = () => {
        field.value = option.selected ? "" : option.value;
        field.dispatchEvent(new Event("change", {bubbles:true}));
      };
      projectList.append(item);
    }
    if (field.options.length <= 1) {
      const create = el("button", "project-link");
      create.append(icon("folderPlus"), el("span", "", "New project"));
      create.onclick = () => $("project-new").click();
      create.disabled = $("project-new").disabled;
      projectList.append(create);
    }
  }
  projectToggle.onclick = () => { projectOpen = !projectOpen; renderProjects(); };
  $("project-filter").addEventListener("change", renderProjects);

  // Position relative to the viewport, including when history is independently scrolled.
  function position(panel, anchor, above = false, right = false) {
    const box = anchor.getBoundingClientRect(), gap = 8;
    const below = innerHeight - box.bottom - 2*gap, top = box.top - 2*gap;
    const up = above ? top >= Math.min(panel.scrollHeight, 280) || top > below :
      below < panel.scrollHeight && top > below;
    panel.style.maxHeight = Math.max(80, up ? top : below) + "px";
    const left = right ? box.right - panel.offsetWidth : box.left;
    panel.style.left = Math.max(gap, Math.min(left, innerWidth - panel.offsetWidth - gap)) + "px";
    panel.style.top = Math.max(gap, up ? box.top - panel.offsetHeight - gap : box.bottom + gap) + "px";
  }
  let active = null;
  function close(restoreFocus = false) {
    if (!active) return;
    const {anchor, panel} = active;
    panel.hidden = true;
    anchor.setAttribute("aria-expanded", "false");
    active = null;
    if (restoreFocus) anchor.focus();
  }
  function popover(anchor, panel, above, right) {
    panel.hidden = true;
    anchor.setAttribute("aria-expanded", "false");
    anchor.onclick = () => {
      if (active?.anchor === anchor) return close(true);
      close();
      active = {anchor, panel, above, right};
      panel.hidden = false;
      anchor.setAttribute("aria-expanded", "true");
      position(panel, anchor, above, right);
      const first = panel.querySelector("button[aria-pressed=true]:enabled") || panel.querySelector("select:enabled,button:enabled");
      first?.focus({preventScroll:true});
    };
    panel.addEventListener("click", event => {
      if (event.target.closest("button:enabled") && active?.panel === panel) close(true);
    });
  }
  popover(sort, filter, false, true);
  document.addEventListener("pointerdown", event => {
    if (active && !active.panel.contains(event.target) && !active.anchor.contains(event.target)) close();
  });
  document.addEventListener("keydown", event => {
    if (!active || document.querySelector("dialog:modal")) return;
    if (event.key === "Escape") close(true);
    else if (["ArrowDown", "ArrowUp"].includes(event.key) && event.target.tagName !== "SELECT") {
      const rows = [...active.panel.querySelectorAll("button:enabled")];
      if (!rows.length) return;
      event.preventDefault();
      const offset = event.key === "ArrowUp" ? -1 : 1;
      rows[(rows.indexOf(document.activeElement) + rows.length + offset) % rows.length].focus();
    }
  });
  document.addEventListener("focusin", event => {
    if (active && !active.anchor.contains(event.target) && !active.panel.contains(event.target)) close();
  });
  const history = $("history");
  history.addEventListener("toggle", event => {
    const menu = event.target;
    if (!compact() || !menu.open || !menu.matches("details.chat-menu")) return;
    for (const other of history.querySelectorAll("details[open]")) if (other !== menu) other.open = false;
    position(menu.querySelector(".chat-menu-actions"), menu.querySelector("summary"), false, true);
  }, true);
  function hideChatMenu() {
    if (compact()) for (const menu of history.querySelectorAll("details[open]")) menu.open = false;
  }
  history.addEventListener("scroll", hideChatMenu);
  history.addEventListener("click", event => { if (event.target.closest(".chat-menu-actions")) hideChatMenu(); });

  const experience = $("experience"), modelField = $("model"), effort = $("effort");
  const modeButton = button("Choose experience"), modeText = el("span");
  modeButton.id = "experience-picker";
  modeButton.append(modeText, icon("down"));
  const modeMenu = el("div", "popover choice-menu");
  header.querySelector(".header-spacer").before(modeButton, modeMenu);
  popover(modeButton, modeMenu);
  const modelButton = button("Choose model and thinking effort"), modelText = el("span");
  modelButton.id = "model-picker";
  modelButton.append(modelText, icon("down"));
  const modelMenu = el("div", "popover choice-menu model-menu");
  const models = el("div", "model-choices"), levels = el("div", "effort-choices");
  const refresh = button("Refresh available models", "retry");
  refresh.classList.add("refresh-models");
  refresh.onclick = () => $("refresh").click();
  modelMenu.append(refresh, models, levels);
  const mic = button("Dictate", "mic");
  mic.id = "composer-mic";
  mic.onclick = () => {
    if (!state.private_chat && !state.private && !$("voice-open").disabled) $("voice-dictate").click();
  };
  $("voice-open").before(modelButton, modelMenu, mic);
  popover(modelButton, modelMenu, true, true);

  function choices(field, container, label) {
    const rows = Array.from(field.options, option => [option.value, option.label, option.disabled]);
    const key = JSON.stringify([field.value, field.disabled, rows]);
    if (container.dataset.key === key) return;
    container.dataset.key = key;
    container.replaceChildren(el("div", "menu-caption", label));
    if (field === modelField && !rows.some(([value]) => value)) {
      container.append(el("div", "menu-caption", field.selectedOptions[0]?.label || "No available models"));
    }
    for (const [value, text, disabled] of rows) {
      if (!value) continue;
      const item = el("button");
      item.type = "button";
      item.disabled = disabled || field.disabled;
      item.setAttribute("aria-pressed", String(field.value === value));
      item.append(el("span", "", text));
      if (field.value === value) item.append(icon("check"));
      item.onclick = () => {
        const option = Array.from(field.options).find(row => row.value === value);
        if (!option || option.disabled || field.disabled) return;
        field.value = value;
        field.dispatchEvent(new Event("change", {bubbles:true}));
      };
      container.append(item);
    }
  }
  let previousWidth = 0, previousLength = -1;
  function renderChoices() {
    const mode = experience.selectedOptions[0];
    modeText.textContent = "APRIL" + (mode && mode.value !== "auto" ? " · " + mode.label : "");
    modeButton.disabled = experience.disabled;
    modeButton.setAttribute("aria-label", "Experience, " + (mode?.label || "Auto"));
    choices(experience, modeMenu, "Experience");
    const label = modelField.selectedOptions[0]?.label || "Choose a model";
    const level = effort.value === "auto" ? "" : effort.selectedOptions[0]?.label;
    const title = label + (level ? " · " + level : "");
    if (title !== modelButton.title) previousLength = -1;
    modelText.textContent = title.replace(/^(GPT-[0-9.]+)-/i, "$1 ");
    modelButton.title = title;
    modelButton.setAttribute("aria-label", "Choose model and thinking effort, " + title);
    modelButton.hidden = !state.connected;
    modelButton.disabled = modelField.disabled && $("refresh").disabled;
    refresh.disabled = $("refresh").disabled;
    choices(modelField, models, "Model");
    choices(effort, levels, "Thinking effort");
    levels.hidden = effort.options.length < 2 || !modelField.value;
  }
  for (const field of [modelField, experience, effort]) {
    field.addEventListener("change", () => { renderChoices(); sizeDraft(); });
  }

  // Measure using the same one-line width on each edit, even after expanding the draft.
  function sizeDraft(force = false) {
    if (!compact() || !composer.clientWidth) return;
    if (!force && previousWidth === composer.clientWidth && previousLength === input.value.length) return;
    previousWidth = composer.clientWidth;
    previousLength = input.value.length;
    composer.classList.remove("multiline");
    input.style.height = "auto";
    if (composer.clientWidth < 455 || input.scrollHeight > 38 || input.value.includes("\n")) {
      composer.classList.add("multiline");
      input.style.height = Math.min(input.scrollHeight, 160) + "px";
    }
  }
  const observer = new ResizeObserver(() => sizeDraft());
  observer.observe(composer);
  input.addEventListener("input", () => sizeDraft(true));
  const tools = $("shell-tools-menu"), toolsToggle = document.getElementById("shell-tools-toggle");
  const navToggle = document.getElementById("shell-nav-toggle");
  function layoutMenus() {
    sizeDraft(true);
    if (!compact()) return;
    if (active) position(active.panel, active.anchor, active.above, active.right);
    if (!tools.hidden) position(tools, toolsToggle, true);
    if (!workspace.hidden) position(workspace, navToggle);
  }
  for (const node of [toolsToggle, navToggle]) node.addEventListener("click", layoutMenus);
  window.addEventListener("resize", () => { hideChatMenu(); layoutMenus(); });

  let scope = "";
  function paint() {
    const next = JSON.stringify([accountGeneration, current, state.connected, !!state.private_chat, !!state.privacy?.unlocked]);
    if (next !== scope) { close(); scope = next; }
    const address = state.connected ? String(state.email || "") : "";
    user.textContent = address.split("@")[0] || "Account";
    profile.title = address || "Account and settings";
    login.textContent = state.signing_in ? "Sign-in options" : "Sign in";
    login.setAttribute("aria-label", login.textContent);
    login.hidden = !!state.connected;
    $("hint").hidden = !!(state.connected && state.models.length && !state.signing_in);
    const target = state.privacy?.unlocked ? side : filter;
    if (privacy.parentNode !== target) target.insertBefore(privacy, target === side ? history : null);
    mic.disabled = !!(state.private_chat || state.private || $("voice-open").disabled || $("voice-dictate").disabled);
    composer.classList.toggle("has-draft", !!(input.value.trim() || state.pending_files?.length));
    composer.classList.toggle("responding", !$("stop").hidden);
    // These controls replace their text when the task count or chat scope changes.
    for (const id of ["running-tasks-open", "move-conversation", "inbox-open",
                      "responsibilities-open", "demonstration-open"]) {
      const control = document.getElementById(id);
      if (control && !control.querySelector(".glyph")) control.prepend(icon(symbolsById[id]));
    }
    settingsState();
    renderChoices();
    renderProjects();
    sizeDraft();
  }
  function switchLayout() {
    close();
    for (const move of moves) move();
    placeTray();
    trayBody.scrollTop = 0;
    experience.title = "Workflow";
    experience.querySelector('option[value="auto"]').textContent = compact() ? "Auto" : "Auto mode";
    const more = document.getElementById("shell-nav-toggle");
    more.replaceChildren(icon(compact() ? "more" : "grid"), compact() ? "More" : "Shortcuts");
    more.title = compact() ? "Show more workspace tools" : "Close shortcuts";
    more.setAttribute("aria-label", more.title);
    document.getElementById("shell-expanded").setAttribute("aria-expanded", String(!compact()));
    for (const node of document.querySelectorAll(".chat-menu-actions")) {
      for (const prop of ["top","left","max-height"]) node.style.removeProperty(prop);
    }
    for (const field of [modelField, experience]) {
      field.tabIndex = compact() ? -1 : 0;
      if (compact()) field.setAttribute("aria-hidden", "true");
      else field.removeAttribute("aria-hidden");
    }
    for (const panel of [tools, workspace, filter]) {
      for (const property of ["top","left","max-height"]) panel.style.removeProperty(property);
    }
    filter.hidden = compact();
    previousLength = -1;
    if (!compact()) {
      composer.classList.remove("multiline");
      input.style.height = "auto";
      input.style.height = Math.min(input.scrollHeight, 160) + "px";
    }
    paint();
  }
  document.getElementById("shell-expanded").addEventListener("click", switchLayout);
  document.addEventListener("april:state", paint);
  switchLayout();
})();
