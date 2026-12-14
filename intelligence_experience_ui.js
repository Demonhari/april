/* Local draft completion, transparent request context, and reviewed memory history. */
(() => {
  "use strict";
  const root = el("div"); root.id = "intelligence-experience-root"; document.body.append(root);
  const scope = () => state.connected ? capabilities().account_scope || state.email || "" : "";
  const busy = () => !scope() || localBusy || state.busy;
  const button = (label, fn) => { const node = el("button", "", label); node.type = "button"; node.onclick = fn; return node; };
  const makeDialog = (id, title) => {
    const node = el("dialog", "workspace-dialog"); node.id = id;
    const head = el("div", "dialog-head"), body = el("div", "dialog-body"), heading = el("h2", "", title);
    heading.id = id + "-title"; node.setAttribute("aria-labelledby", heading.id);
    head.append(heading, button("Close", () => node.close())); node.append(head, body); root.append(node);
    return {node, body};
  };
  const input = $("input");
  const panel = el("section", "section-card"); panel.id = "intelligence-experience-options";
  const toggle = el("input"); toggle.id = "composer-predictions-enabled"; toggle.type = "checkbox";
  const label = el("label", "check-label"); label.append(toggle, document.createTextNode("Suggest completions and follow-up questions locally"));
  const preferenceStatus = el("p", "caption"); preferenceStatus.id = "composer-preference-status";
  panel.append(el("h3", "", "Composer and context"), label,
    el("p", "caption", "Completions can reuse wording from your messages here. After a reply in a saved chat, APRIL can suggest a next question based on the last exchange. Press Tab to edit the suggestion or Escape to dismiss it. Nothing is sent automatically."), preferenceStatus);
  $("turn-options-dialog").querySelector(".dialog-body").append(panel);

  const prediction = el("div", "caption"); prediction.id = "composer-prediction"; prediction.hidden = true;
  prediction.setAttribute("role", "status"); prediction.setAttribute("aria-live", "polite");
  input.closest(".composer").insertAdjacentElement("afterend", prediction);
  let identity = null, chat = null, enabled = false, preferenceRevision = 0, preferenceLoaded = false, preferenceSaving = false;
  let preferenceRequest = 0, predictionRequest = 0, timer = null, composing = false, offered = null;
  let contextRequest = 0, timelineRequest = 0, timelineCursor = null;
  const fingerprint = () => JSON.stringify([scope(), current, $("model").value, $("experience").value]);
  const next = el("div", "caption"); next.id = "composer-next-message"; next.hidden = true;
  next.setAttribute("aria-live", "polite");
  input.closest(".composer").insertAdjacentElement("beforebegin", next);
  let nextKey = null, dismissed = null, nextRequest = 0;
  const latest = () => state.messages?.[state.messages.length - 1];
  const eligibleReply = () => {
    const row = latest();
    if (!enabled || busy() || preferenceSaving || composing || input.value || !current ||
        state.private || state.private_chat || state.temporary || state.pending_files?.length || state.pending_workspace ||
        row?.role !== "assistant" || row.status !== "complete" || !Number.isSafeInteger(row.id)) return null;
    return JSON.stringify([fingerprint(), row.id, accountGeneration, version]);
  };
  const hideNext = () => {
    nextRequest++; nextKey = null; next.replaceChildren(); next.hidden = true;
  };
  const dismissNext = () => { dismissed = nextKey; hideNext(); };
  async function offerNext() {
    const key = eligibleReply();
    if (key === nextKey) return;
    hideNext();
    if (!key || key === dismissed) return;
    nextKey = key;
    const request = nextRequest, message = latest().id;
    try {
      const value = (await api().predict_next_message(current, message))?.value;
      if (request !== nextRequest || key !== eligibleReply() || value?.message_id !== message ||
          typeof value.text !== "string" || !value.text.trim() || value.text.length > 300) return;
      const apply = button(value.text + "  · Tab", () => {
        if (request !== nextRequest || key !== eligibleReply()) return;
        dismissNext();
        input.value = value.text;
        input.dispatchEvent(new Event("input", {bubbles: true}));
        input.focus();
      });
      apply.title = "Edit this suggested question";
      next.append(apply, button("Dismiss", dismissNext));
      next.hidden = false;
    } catch (_) { /* An unavailable suggestion must never interrupt the conversation. */ }
  }
  const clearPrediction = () => { predictionRequest++; clearTimeout(timer); timer = null; offered = null; prediction.replaceChildren(); prediction.hidden = true; };
  const eligible = () => enabled && !preferenceSaving && !busy() && !composing && document.activeElement === input &&
    input.selectionStart === input.value.length && input.selectionEnd === input.value.length && input.value.trim().length >= 3 && input.value.length <= 400 && !input.value.includes("\n");

  function accept(suggestion = offered?.suggestion) {
    if (!suggestion || !offered || !eligible() || offered.text !== input.value || offered.fingerprint !== fingerprint()) { clearPrediction(); return; }
    input.setRangeText(suggestion.suffix, input.value.length, input.value.length, "end");
    clearPrediction(); input.dispatchEvent(new Event("input", {bubbles: true})); input.focus();
  }

  function schedule() {
    clearPrediction();
    if (!eligible()) return;
    const request = predictionRequest, text = input.value, key = fingerprint(), selectedChat = current;
    timer = setTimeout(async () => {
      timer = null;
      try {
        const response = await api().predict_composer(selectedChat, text), value = response?.value;
        if (!value?.enabled || request !== predictionRequest || text !== input.value || key !== fingerprint() || !eligible()) return;
        const suggestions = (value.suggestions || []).filter(row => typeof row.suffix === "string" && row.suffix.length <= 500 && row.text === text + row.suffix).slice(0, 3);
        if (!suggestions.length) return;
        offered = {suggestion: suggestions[0], text, fingerprint: key};
        prediction.replaceChildren(el("span", "", "Completion: "));
        for (const row of suggestions) {
          const apply = button(row.suffix + (row === suggestions[0] ? "  · Tab" : ""), () => accept(row));
          apply.setAttribute("aria-label", "Accept completion: " + row.suffix); apply.title = row.method;
          apply.onpointerdown = event => event.preventDefault(); prediction.append(apply);
        }
        prediction.append(button("Dismiss", clearPrediction)); prediction.hidden = false;
      } catch (_) { if (request === predictionRequest) clearPrediction(); }
    }, 240);
  }
  input.addEventListener("input", () => { schedule(); offerNext(); contextRequest++; context.body.replaceChildren(); });
  input.addEventListener("focus", schedule);
  input.addEventListener("click", () => { if (!eligible()) clearPrediction(); });
  input.addEventListener("select", () => { if (!eligible()) clearPrediction(); });
  input.addEventListener("keyup", () => { if (!eligible()) clearPrediction(); });
  input.addEventListener("compositionstart", () => { composing = true; clearPrediction(); hideNext(); });
  input.addEventListener("compositionend", () => { composing = false; schedule(); offerNext(); });
  input.addEventListener("blur", () => { setTimeout(() => { if (document.activeElement !== input) clearPrediction(); }, 0); });
  input.addEventListener("keydown", event => {
    if (!next.hidden && nextKey && nextKey === eligibleReply()) {
      if (event.key === "Escape") { event.preventDefault(); dismissNext(); return; }
      if (event.key === "Tab" && !event.shiftKey && !event.ctrlKey && !event.metaKey && !event.altKey && !event.isComposing) {
        event.preventDefault(); next.firstElementChild.click(); return;
      }
    }
    if (event.key === "Escape") { if (offered) event.preventDefault(); clearPrediction(); }
    if (event.key === "Tab" && offered && !event.shiftKey && !event.ctrlKey && !event.metaKey && !event.altKey && !event.isComposing && eligible()) {
      event.preventDefault(); accept();
    }
  });
  for (const id of ["model", "experience"]) $(id).addEventListener("change", clearPrediction);

  toggle.onchange = async () => {
    const owner = identity, request = ++preferenceRequest, desired = toggle.checked;
    preferenceSaving = true; clearPrediction(); hideNext(); toggle.disabled = true;
    const value = await readAction(() => api().set_composer_predictions(desired, preferenceRevision));
    if (owner !== identity || request !== preferenceRequest) return;
    preferenceSaving = false;
    if (value && typeof value.composer_predictions === "boolean") {
      enabled = value.composer_predictions; preferenceRevision = value.revision;
    }
    toggle.checked = enabled; toggle.disabled = busy();
    preferenceStatus.textContent = enabled ? "Local predictions are enabled for this account." : "Local predictions are off.";
    offerNext();
  };

  const context = makeDialog("request-context-dialog", "Request and context");
  const contextOpen = button("Review request context", async () => {
    const request = ++contextRequest, key = fingerprint(), text = input.value;
    context.body.replaceChildren(el("p", "caption", "Inspecting the current request locally…"));
    context.node.showModal();
    const value = await readAction(() => api().inspect_request_context(current, text));
    if (!value || request !== contextRequest || key !== fingerprint() || text !== input.value || !context.node.open) return;
    context.body.replaceChildren(el("p", "note", value.note));
    const requirements = el("section", "section-card"); requirements.append(el("h3", "", "Your request"));
    for (const item of value.request?.items || []) requirements.append(el("p", "", item.kind + ": “" + item.quote + "”"));
    requirements.append(el("p", "caption", value.request?.truncated ? "Partial extract. Some request text is outside this checklist." : "Exact excerpts; categorization is a local hint, not a completion score."));
    const history = el("section", "section-card"); history.append(el("h3", "", "Conversation continuity"));
    history.append(el("p", "caption", value.followup?.used_history ? "Retained " + (value.history || []).length + " completed user turns from this chat." : "This request does not need earlier user wording for local relevance."));
    for (const row of value.history || []) history.append(el("p", "", "Message " + row.message_id + ": “" + row.excerpt + "”"));
    if (value.followup?.history_truncated || value.followup?.context_truncated) history.append(el("p", "caption", "Continuity is bounded. Older or lower priority follow-ups may be omitted; the full conversation remains unchanged."));
    const memory = el("section", "section-card"); memory.append(el("h3", "", "Relevant reviewed memories"));
    for (const row of value.memory?.records || []) memory.append(el("p", "", row.memory_key + ": " + row.content));
    if (!value.memory?.records?.length) memory.append(el("p", "caption", "No reviewed memories were selected for this request and project."));
    memory.append(el("p", "caption", value.memory?.confidence_note || "Memory approval does not independently verify a statement."));
    const queryCoverage = value.memory?.retrieval?.query_coverage;
    if (queryCoverage) memory.append(el("p", "caption", queryCoverage.usable_facets + " / " + queryCoverage.facets.length + " request excerpts have usable local embeddings, covering " + queryCoverage.covered_chars + " / " + queryCoverage.source_chars + " characters. " + (queryCoverage.latest_usable ? "Latest user wording is included." : "Latest user wording uses lexical recall.")));
    context.body.append(requirements, history, memory);
  }); contextOpen.id = "request-context-open"; panel.append(contextOpen);
  context.node.addEventListener("close", () => { contextRequest++; });

  const timeline = makeDialog("memory-timeline-dialog", "Memory timeline"), timelineList = el("div"); timelineList.id = "memory-timeline-events";
  const timelineMeta = el("p", "caption"), timelineMore = button("Load earlier revisions", () => loadTimeline(true));
  timelineMore.id = "memory-timeline-more"; timelineMore.hidden = true;
  timeline.body.append(timelineMeta, timelineList, timelineMore);
  const timelineOpen = button("Memory timeline", () => { timeline.node.showModal(); loadTimeline(false); });
  timelineOpen.id = "memory-timeline-open";
  const memoryPanel = $("memory-dialog").querySelector(".dialog-body"); memoryPanel.insertBefore(timelineOpen, memoryPanel.firstChild);
  async function loadTimeline(append) {
    const owner = identity, request = ++timelineRequest, before = append ? timelineCursor : null;
    if (!append) { timelineList.replaceChildren(); timelineCursor = null; timelineMeta.textContent = "Loading recorded revisions…"; }
    timelineMore.disabled = true;
    const value = await readAction(() => api().get_memory_timeline(null, before));
    if (!value || request !== timelineRequest || owner !== identity || !timeline.node.open) return;
    timelineMeta.textContent = value.history_note;
    for (const row of value.events || []) {
      const card = el("section", "section-card"); card.dataset.memoryEvent = String(row.id);
      card.append(el("h3", "", row.memory_key + " · revision " + row.revision),
        el("p", "caption", row.event.replaceAll("_", " ") + " · " + new Date(row.recorded * 1000).toLocaleString() + " · " + row.state),
        el("p", "", row.content), el("p", "caption", "Category: " + (row.category || "fact") + "; project: " + (row.scope_project || "All projects, when relevant") + "; " + (row.pinned ? "pinned" : "not pinned") + "; " + (row.expires_at ? "expires " + new Date(row.expires_at * 1000).toLocaleString() : "no expiration")));
      if (row.source_quote) card.append(el("p", "caption", "Original user wording: “" + row.source_quote + "”"));
      if (row.source_available && row.source_chat) card.append(button("Open source chat", () => { timeline.node.close(); $("memory-dialog").close(); select(row.source_chat); }));
      if (row.can_restore) {
        const restore = button("Restore this approved revision", async () => {
          const owner = identity; restore.disabled = true;
          const value = await action(() => api().restore_memory_revision(row.memory_id, row.id, row.current_revision));
          if (owner === identity && value && timeline.node.open) await loadTimeline(false);
          else if (owner === identity) restore.disabled = busy();
        }); restore.dataset.restoreMemory = "true"; restore.disabled = busy(); card.append(restore);
      }
      timelineList.append(card);
    }
    if (!timelineList.children.length) timelineList.append(el("p", "caption", "No memory revisions have been recorded yet."));
    timelineCursor = value.next_before; timelineMore.hidden = !timelineCursor; timelineMore.disabled = busy();
  }
  timeline.node.addEventListener("close", () => { timelineRequest++; });

  function paint() {
    const owner = scope();
    if (owner !== identity) {
      identity = owner; chat = current; preferenceRequest++; enabled = false; preferenceRevision = 0; preferenceLoaded = false; preferenceSaving = false;
      toggle.checked = false; preferenceStatus.textContent = ""; clearPrediction(); dismissed = null; hideNext(); contextRequest++; timelineRequest++;
      context.node.close(); timeline.node.close(); context.body.replaceChildren(); timelineList.replaceChildren(); timelineMeta.textContent = "";
      if (owner) {
        const request = preferenceRequest;
        readAction(() => api().get_intelligence_preferences()).then(value => {
          if (request !== preferenceRequest || owner !== identity) return;
          preferenceLoaded = true; enabled = value?.composer_predictions === true; preferenceRevision = Number.isInteger(value?.revision) ? value.revision : 0;
          toggle.checked = enabled; toggle.disabled = busy();
          preferenceStatus.textContent = enabled ? "Local predictions are enabled for this account." : "Local predictions are off.";
          schedule(); offerNext();
        });
      }
    }
    if (current !== chat) { chat = current; clearPrediction(); contextRequest++; context.node.close(); context.body.replaceChildren(); }
    if (busy()) clearPrediction();
    offerNext();
    toggle.disabled = busy() || !preferenceLoaded || preferenceSaving; contextOpen.disabled = busy(); timelineOpen.disabled = busy();
    for (const node of timelineList.querySelectorAll("button[data-restore-memory]")) node.disabled = busy();
  }
  document.addEventListener("april:state", paint); paint();
})();
