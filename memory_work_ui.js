/* Reviewed memory, dependency-aware work and evidence-change monitors. */
(() => {
  "use strict";
  if (document.getElementById("memory-work-root")) return;
  const root = el("div"); root.id = "memory-work-root"; document.body.append(root);
  const isBusy = () => localBusy || state.busy || !state.connected;
  const accountScope = () => state.connected ? (capabilities().account_scope || state.email || "") : "";
  let identity = accountScope();
  const button = (label, fn, cls = "") => { const node = el("button", cls, label); node.type = "button"; node.onclick = fn; return node; };
  const field = (label, node) => { const wrap = el("label", "stack-field", label); wrap.append(node); return wrap; };
  const input = (id, tag = "input", max = 2000) => { const node = el(tag); node.id = id; node.maxLength = max; return node; };
  const options = (node, values) => { for (const [value, label] of values) { const option = el("option", "", label); option.value = value; node.append(option); } };
  const makeDialog = (id, title) => {
    const node = el("dialog", "workspace-dialog"); node.id = id;
    const heading = el("h2", "", title); heading.id = id + "-title"; node.setAttribute("aria-labelledby", heading.id);
    const head = el("div", "dialog-head"), body = el("div", "dialog-body"), error = el("div", "inline-error");
    error.setAttribute("role", "status"); error.dataset.memoryError = "true";
    const close = button("Close", () => node.close()); close.dataset.close = id;
    head.append(heading, close); body.append(error); node.append(head, body); root.append(node);
    return {node, body, error};
  };

  let memoryData = {records: [], auto: false}, editing = null, dependencyTask = null, monitoredSchedule = null, summaryChat = null, recoveryPlan = null;
  const memory = makeDialog("memory-dialog", "Memory");
  const memoryOpen = button("Memory", async () => { memory.node.showModal(); await loadMemories(); });
  memoryOpen.id = "memory-open"; $("account-actions").append(memoryOpen);
  memory.body.append(el("p", "note", "APRIL selects relevant approved memories for the current request and project. Expired memories stay saved but are not used. Suggestions remain inactive until you approve them."));
  const responsePanel = el("section", "section-card"); responsePanel.append(el("h3", "", "Response preferences"));
  const responseDetail = el("select"), responseLanguage = el("select"), responseTone = el("select");
  responseDetail.id = "response-detail"; responseLanguage.id = "response-language"; responseTone.id = "response-tone";
  options(responseDetail, [["adaptive", "Adapt to the request"], ["concise", "Concise"], ["detailed", "Detailed"]]);
  options(responseLanguage, [["auto", "Match my current message"], ["english", "English"], ["malayalam", "Malayalam"], ["tamil", "Tamil"], ["hindi", "Hindi"]]);
  options(responseTone, [["natural", "Natural"], ["professional", "Professional"]]);
  const responseSave = button("Save response preferences", async () => {
    const scope = accountScope();
    const value = {detail: responseDetail.value, language: responseLanguage.value, tone: responseTone.value};
    if (await action(() => api().save_response_preferences(value)) && scope === accountScope()) await loadMemories();
  }); responseSave.id = "response-preferences-save";
  responsePanel.append(field("Detail", responseDetail), field("Default reply language", responseLanguage), field("Tone", responseTone),
    el("p", "caption", "An explicit language, length or format request in your message takes precedence. Matching the current message also prevents an old language memory from switching English or Malayalam into another language."), responseSave);
  memory.body.append(responsePanel);
  const combined=input("memory-combined");combined.type="checkbox";
  const scopeLabel=el("label","check-label");
  scopeLabel.append(combined,document.createTextNode(" Refresh context from relevant chats, linked project files and previously read app data"));
  memory.body.append(scopeLabel,el("p","caption","Requires conversation recall. Choose the same connected app again to include matching reads from the last 30 days."));
  combined.onchange=async()=>{clearSources();await action(()=>api().set_context_sources(combined.checked));await loadMemories();};
  const depth=input("memory-expanded");depth.type="checkbox";depth.disabled=true;
  const depthLabel=el("label","check-label");
  depthLabel.append(depth,document.createTextNode(" Expand recall and refresh project recaps"));
  memory.body.append(depthLabel,el("p","caption","Search further back for up to 16 passages. Ask for a recap to include recent decisions, deadlines and progress. Rank matching sources below. Turning this off clears your rankings."));
  depth.onchange=async()=>{
    const owner=accountScope();
    clearSources();
    await action(()=>api().set_context_depth(depth.checked));
    if(owner===accountScope())await loadMemories();
  };
  const historyContext = input("memory-history-context");
  historyContext.type = "checkbox"; historyContext.disabled = true;
  const historyLabel = el("label", "check-label");
  historyLabel.append(historyContext, document.createTextNode(" Include older messages and completed APRIL replies"));
  memory.body.append(historyLabel, el("p", "caption",
    "Search up to 10,000 messages within this project. Replies may include sensitive or inaccurate information. Check the excerpts before sending. Turning off expanded recall switches this off too."));
  historyContext.onchange = async () => {
    const owner = accountScope();
    clearSources();
    const saved = await action(() => api().set_context_history(historyContext.checked));
    if (owner !== accountScope()) return;
    if (saved) await loadMemories();
    else historyContext.checked = !!memoryData.history_context;
  };
  const sourceResult = el("div");
  sourceResult.id = "memory-source-result";
  sourceResult.setAttribute("aria-live","polite");
  let sourceGeneration = 0, sourceChat = null;
  function clearSources(){
    sourceGeneration++;
    sourceChat = null;
    sourceResult.replaceChildren();
  }
  const sourceButton = button("Preview sources for my draft", async () => {
    clearSources();
    const generation = sourceGeneration, scope = accountScope(), chat = current;
    const text = $("input").value, connector = $("connector").value;
    if(!text.trim()){
      sourceResult.append(el("p","caption","Write a message in the composer first."));
      return;
    }
    sourceChat = chat;
    const result = await action(() => api().preview_context_sources(chat,text,connector));
    if(!result || generation !== sourceGeneration || scope !== accountScope() || !memory.node.open ||
       chat !== current || text !== $("input").value || connector !== $("connector").value) return;
    sourceResult.append(el("p","caption", result.reason ||
      "Combined context only. APRIL checks access and matches again when you send."));
    for(const row of result.sources || []){
      const card = el("section","section-card");
      card.append(el("strong","",row.source),el("p","caption",row.id),el("p","note",row.excerpt));
      if(row.digest){
        const priority=el("select");
        priority.setAttribute("aria-label","Rank "+row.id+" in combined context");
        options(priority,[["1","Prefer when relevant"],["0","Default ranking"],["-1","Lower priority"]]);
        priority.value=String(row.weight||0);
        priority.onchange=async()=>{
          if(generation!==sourceGeneration||scope!==accountScope()||chat!==current||!memory.node.open)return;
          priority.disabled=true;
          const ok=await action(()=>api().rank_context_source(chat,text,connector,row.digest,Number(priority.value)));
          if(generation!==sourceGeneration||scope!==accountScope()||chat!==current||!memory.node.open)return;
          priority.disabled=false;
          if(ok)sourceButton.click();else priority.value=String(row.weight||0);
        };
        card.append(priority);
      }
      sourceResult.append(card);
    }
  });
  sourceButton.id = "memory-source-preview";
  memory.body.append(sourceButton,el("p","caption",
    "Check your unsent message against local sources and the apps selected in the composer. No request goes to an app or model."),sourceResult);
  memory.node.addEventListener("close",clearSources);
  $("input").addEventListener("input",clearSources);
  $("connector").addEventListener("change",clearSources);
  const auto = input("memory-auto"); auto.type = "checkbox";
  const autoLabel = el("label", "check-label"); autoLabel.append(auto, document.createTextNode(" Suggest memories from my preferences and project goals, deadlines and tools"));
  const autoSave = input("memory-autosave"); autoSave.type = "checkbox";
  const autoSaveLabel = el("label", "check-label"); autoSaveLabel.append(autoSave, document.createTextNode(" Automatically save explicit language, formatting, code example, style, units and timezone preferences"));
  memory.body.append(autoSaveLabel, el("p", "caption", "Enable after native review. New exact preferences can be used immediately; conflicting statements and other facts stay in Needs review. Automatic saves show their source and can be edited or deleted. Private and temporary chats are excluded."));
  const filter = el("select"); filter.id = "memory-filter"; filter.setAttribute("aria-label", "Filter memories");
  options(filter, [["current", "Active and suggested"], ["active", "Approved"], ["suggested", "Needs review"], ["expired", "Expired"], ["all", "All memories"]]);
  const reload = button("Reload", loadMemories), memoryControls = el("div", "section-row"); memoryControls.append(filter, reload);
  const memoryCount = el("div", "caption"), records = el("div"); records.id = "memory-records";
  const memoryOverview = el("details", "section-card"), overviewBody = el("div"); memoryOverview.id = "memory-overview";
  memoryOverview.append(el("summary", "", "Approved memory overview"), overviewBody);
  memory.body.append(memoryOverview);
  memory.body.append(autoLabel, el("p", "caption", "English, Malayalam, Tamil, Hindi and supported transliterated self-statements can become suggestions. The model may categorize exact quotes from your messages; it cannot add invented facts. Suggestions preserve the original wording and source. Credentials, sensitive topics, quoted examples and code are excluded. Review each suggestion before it is used."), memoryCount, memoryControls, records);
  const editor = el("section", "section-card"), editorTitle = el("h3", "", "Add memory");
  const key = input("memory-key", "input", 120), content = input("memory-content", "textarea", 2000), category = el("select"); category.id = "memory-category";
  options(category, [["fact", "Fact"], ["preference", "Preference"], ["project", "Project"]]);
  const memoryProject = el("select"), expires = input("memory-expires"), pin = input("memory-pinned"); memoryProject.id = "memory-project"; expires.type = "datetime-local"; pin.type = "checkbox";
  options(memoryProject, [["", "All projects, when relevant"]]);
  const pinLabel = el("label", "check-label"); pinLabel.append(pin, document.createTextNode(" Pin this memory in its selected scope"));
  const policy = () => ({scope_project: memoryProject.value, expires_at: expires.value ? new Date(expires.value).getTime() / 1000 : null, pinned: pin.checked});
  function showPolicy(row = {}) {
    memoryProject.replaceChildren(); options(memoryProject, [["", "All projects, when relevant"]]);
    const projects = memoryData.projects || state.projects || [];
    for (const project of projects) options(memoryProject, [[project.name, project.name]]);
    if (row.scope_project && !projects.some(project => project.name === row.scope_project)) options(memoryProject, [[row.scope_project, row.scope_project + " (project unavailable)"]]);
    memoryProject.value = row.scope_project || ""; pin.checked = !!row.pinned;
    const date = row.expires_at ? new Date(row.expires_at * 1000) : null;
    expires.value = date ? [date.getFullYear(), String(date.getMonth() + 1).padStart(2, "0"), String(date.getDate()).padStart(2, "0")].join("-") + "T" + String(date.getHours()).padStart(2, "0") + ":" + String(date.getMinutes()).padStart(2, "0") : "";
  }
  const replace = input("memory-replace"); replace.type = "checkbox";
  const replaceLabel = el("label", "check-label"); replaceLabel.append(replace, document.createTextNode(" Replace other active memories with this key"));
  const cancelEdit = button("New memory", resetEditor);
  const save = button("Save approved memory", async () => {
    const value = await action(() => api().save_memory(key.value, content.value, category.value, editing?.id || null, editing?.revision ?? null, replace.checked, policy()));
    if (value) { resetEditor(); await loadMemories(); }
  }, "primary"); save.id = "memory-save";
  const savePolicy = button("Save scope only", async () => {
    if (!editing) return;
    const row = editing;
    if (await action(() => api().configure_memory(row.id, row.revision, policy()))) { resetEditor(); await loadMemories(); }
  }); savePolicy.id = "memory-policy-save"; savePolicy.hidden = true;
  const editorActions = el("div", "section-row"); editorActions.append(cancelEdit, savePolicy, save);
  editor.append(editorTitle, field("Memory key", key), field("What APRIL should remember", content), field("Category", category),
    field("Use in project", memoryProject), field("Stop using after (optional)", expires), pinLabel,
    el("p", "caption", "Pinning prioritizes this statement within its scope. Approval and relevance do not independently verify a fact. Save scope only preserves a suggestion's review state."), replaceLabel, editorActions); memory.body.append(editor);
  const duplicatesPanel = el("section", "section-card"), duplicates = el("div"); duplicates.id = "memory-duplicates";
  duplicatesPanel.append(el("h3", "", "Duplicate review"), el("p", "caption", "Combine only matching text with the same memory key, project and expiration. The chosen record stays active; other records and original source snapshots are retained."), duplicates); memory.body.append(duplicatesPanel);
  const selectedMemories = new Map(), reviewPanel = el("section", "section-card"), reviewGroups = el("div"), reviewSelection = el("div");
  reviewPanel.id = "memory-reconciliation"; reviewGroups.id = "memory-review-groups"; reviewSelection.id = "memory-review-selection";
  const reviewKey = input("memory-review-key", "input", 120), reviewContent = input("memory-review-content", "textarea", 2000), reviewCategory = el("select"), reviewKind = el("select"), reviewKeep = el("select");
  reviewCategory.id = "memory-review-category"; reviewKind.id = "memory-review-kind"; reviewKeep.id = "memory-review-keep";
  options(reviewCategory, [["fact", "Fact"], ["preference", "Preference"], ["project", "Project"]]);
  options(reviewKind, [["consolidates", "Combine wording I reviewed"], ["corrects", "Replace older statements with my correction"]]);
  const preparedMemoryPanel = el("section", "section-card"), preparedMemoryPreview = el("div");
  preparedMemoryPanel.id = "memory-prepared-review"; preparedMemoryPanel.hidden = true;
  let preparedMemoryReview = null;
  function clearPreparedMemory() { preparedMemoryReview = null; preparedMemoryPanel.hidden = true; preparedMemoryPreview.replaceChildren(); }
  function showSelectedMemories(fill = false) {
    clearPreparedMemory();
    const selected = [...selectedMemories.values()], oldKeep = reviewKeep.value;
    reviewKeep.replaceChildren();
    for (const row of selected) options(reviewKeep, [[row.id, row.memory_key + " · revision " + row.revision]]);
    if (selectedMemories.has(oldKeep)) reviewKeep.value = oldKeep;
    reviewSelection.replaceChildren(el("p", "caption", selected.length + " selected. Select two to twenty records with the same project scope. The earliest expiration is retained."));
    for (const row of selected) reviewSelection.append(el("p", "note", row.memory_key + " · revision " + row.revision + ": " + row.content));
    if (fill && selected.length) {
      const row = selectedMemories.get(reviewKeep.value) || selected[0];
      reviewKey.value = row.memory_key; reviewContent.value = row.content; reviewCategory.value = row.category;
    }
  }
  reviewKeep.onchange = () => showSelectedMemories(true);
  for (const control of [reviewKey, reviewContent, reviewCategory, reviewKind]) control.addEventListener("input", clearPreparedMemory);
  const prepareExactMemory = button("Prepare wording from exact sources", async () => {
    const scope = accountScope(), selected = [...selectedMemories.values()];
    if (selected.length < 2 || selected.length > 20) return;
    const signature = () => JSON.stringify([[...selectedMemories.values()].map(row => [row.id, row.revision]), reviewKeep.value, reviewKind.value]);
    const before = signature(); clearPreparedMemory();
    const result = await action(() => api().prepare_memory_consolidation(selected.map(row => ({id: row.id, revision: row.revision})), reviewKeep.value, reviewKind.value));
    if (!result || scope !== accountScope() || before !== signature()) return;
    preparedMemoryReview = result;
    reviewKey.value = result.proposal.key; reviewContent.value = result.proposal.content; reviewCategory.value = result.proposal.category;
    preparedMemoryPreview.replaceChildren(el("h4", "", "Exact proposed wording"), el("p", "note", result.proposal.key), el("pre", "evidence-json", result.proposal.content), el("p", "caption", result.method));
    for (const source of result.sources || []) preparedMemoryPreview.append(el("p", "caption", source.key + " · revision " + source.revision + " · " + (source.output_span ? "wording retained verbatim" : "superseded by your selected correction") + ": " + source.content));
    preparedMemoryPreview.append(el("p", "caption", result.note)); preparedMemoryPanel.hidden = false; paint();
  }); prepareExactMemory.id = "memory-prepare-exact";
  const approveExactMemory = button("Review exact proposal in native dialog", async () => {
    const scope = accountScope(), prepared = preparedMemoryReview;
    if (!prepared) return;
    clearPreparedMemory();
    const result = await action(() => api().apply_memory_consolidation(prepared.review_id));
    if (result?.approved && scope === accountScope()) { selectedMemories.clear(); reviewKey.value = reviewContent.value = ""; await loadMemories(); }
  }, "primary"); approveExactMemory.id = "memory-approve-exact";
  preparedMemoryPanel.append(preparedMemoryPreview, approveExactMemory);
  const clearSelected = button("Clear selection", () => { selectedMemories.clear(); reviewKey.value = reviewContent.value = relationshipNote.value = ""; renderMemories(); });
  const reviewApply = button("Review and save this wording", async () => {
    const scope = accountScope(), selected = [...selectedMemories.values()], keeper = reviewKeep.value;
    selected.sort((a, b) => Number(b.id === keeper) - Number(a.id === keeper));
    if (selected.length < 2 || selected.length > 20) return;
    const revisions = selected.map(row => ({id: row.id, revision: row.revision}));
    const final = {key: reviewKey.value, content: reviewContent.value, category: reviewCategory.value, kind: reviewKind.value};
    const approved = await dialog("Save this reviewed memory?", "Your final wording:\n" + final.key + ": " + final.content + "\n\nReplaces these exact revisions:\n" + selected.map(row => row.memory_key + " (revision " + row.revision + "): " + row.content).join("\n") + "\n\nThe selected keeper becomes active. Other selected records become superseded. Original source snapshots are retained; expiry is never extended automatically.", null);
    if (!approved || scope !== accountScope()) return;
    const result = await action(() => api().reconcile_memories(revisions, final.key, final.content, final.category, final.kind));
    if (result && scope === accountScope()) { selectedMemories.clear(); reviewKey.value = reviewContent.value = ""; await loadMemories(); }
  }, "primary"); reviewApply.id = "memory-review-apply";
  const relationshipKind = el("select"), relationshipNote = input("memory-relationship-note", "textarea", 500), relationshipList = el("div"), reconciliationHistory = el("div");
  relationshipKind.id = "memory-relationship-kind"; relationshipList.id = "memory-relationships"; reconciliationHistory.id = "memory-review-history";
  options(relationshipKind, [["related_to", "Related to"], ["depends_on", "Depends on"], ["contradicts", "Contradicts"]]);
  const relationshipSave = button("Review and link selected memories", async () => {
    const scope = accountScope(), selected = [...selectedMemories.values()];
    if (selected.length !== 2) return;
    const revisions = selected.map(row => ({id: row.id, revision: row.revision})), relation = relationshipKind.value, note = relationshipNote.value;
    const approved = await dialog("Save your explicit relationship?", selected[0].memory_key + " " + relation.replaceAll("_", " ") + " " + selected[1].memory_key + "\n\nYour evidence: " + note + "\n\nThis is your assertion. APRIL does not infer or independently verify it. If either memory changes, this relationship needs review again.", null);
    if (!approved || scope !== accountScope()) return;
    if (await action(() => api().link_memories(revisions, relation, note)) && scope === accountScope()) { relationshipNote.value = ""; await loadMemories(); }
  }); relationshipSave.id = "memory-relationship-save";
  reviewPanel.append(el("h3", "", "Review corrections and related wording"), el("p", "caption", "APRIL suggests review when a key has different statements. You choose the final wording. Select records below or use a review group; similarity and recency never silently establish a fact."), reviewGroups, reviewSelection, clearSelected,
    field("Record to keep and edit", reviewKeep), field("Final memory key", reviewKey), field("Exact wording to use", reviewContent), field("Category", reviewCategory), field("Reason for replacement", reviewKind),
    prepareExactMemory, el("p", "caption", "Prepare a combined statement from the saved wording, or keep exactly the correction you selected. Different statements sharing a key require a correction choice. Previewing leaves all memories unchanged."), preparedMemoryPanel, reviewApply,
    el("h3", "", "Explicit relationships"), el("p", "caption", "Choose exactly two approved records in order, then state the evidence for their relationship. Relationships cannot enable tools or add unrelated memories to a request."), field("First selected memory…", relationshipKind), field("Your explicit evidence", relationshipNote), relationshipSave, relationshipList,
    el("h3", "", "Recent review history"), reconciliationHistory);
  memory.body.append(reviewPanel);
  const previewPanel = el("section", "section-card"), previewQuery = input("memory-preview-query", "textarea", 12000), previewResult = el("div"); previewResult.id = "memory-preview-result";
  const previewButton = button("Preview memory for this request", async () => {
    const scope = accountScope(), chat = current;
    const value = await action(() => api().preview_memory_context(chat, previewQuery.value));
    if (!value || scope !== accountScope() || chat !== current) return;
    previewResult.replaceChildren(el("p", "note", value.selected + " memories selected for " + (value.project || "this ungrouped chat") + ". " + value.method));
    if (value.coverage) previewResult.append(el("p", "caption", value.coverage.lexical_examined + " / " + value.coverage.stored + " stored records eligible for lexical lookup · " + value.coverage.semantic_examined + " checked with local embeddings · " + value.coverage.relevant + " relevant candidates."));
    if (value.budget) previewResult.append(el("p", "caption", value.budget.records_used + " / " + value.budget.records_limit + " memory slots · " + value.budget.characters_used + " / " + value.budget.characters_limit + " characters."));
    if (value.retrieval) previewResult.append(el("p", "caption", value.retrieval.reason + " " + value.retrieval.language_note + (value.retrieval.truncated ? " The local embedding candidate budget was reached." : "")));
    const queryCoverage = value.retrieval?.query_coverage;
    if (queryCoverage) previewResult.append(el("p", "caption", queryCoverage.usable_facets + " / " + queryCoverage.facets.length + " request excerpts have usable local embeddings · " + queryCoverage.covered_chars + " / " + queryCoverage.source_chars + " request characters sampled. " + (queryCoverage.latest_usable ? "The latest request participates in similarity matching." : "The latest request retains lexical matching; its local embedding is unavailable.")));
    for (const row of value.records || []) {
      const card = el("section", "section-card");
      card.append(el("strong", "", row.memory_key), el("p", "note", row.content), el("p", "caption", (row.reasons || []).join(" · ")),
        el("p", "caption", row.provenance?.label || "Approved owner statement")); previewResult.append(card);
    }
    const omitted = Object.entries(value.omitted || {}).filter(([, count]) => count).map(([reason, count]) => count + " " + reason.replaceAll("_", " "));
    previewResult.append(el("p", "caption", (omitted.length ? "Not used: " + omitted.join("; ") + ". " : "") + (value.confidence_note || "")));
  }); previewButton.id = "memory-preview";
  previewPanel.append(el("h3", "", "See what APRIL would remember"), el("p", "caption", "This local preview uses the current chat's project. It does not submit a message or call the model."), field("Request to preview", previewQuery), previewButton, previewResult); memory.body.append(previewPanel);
  auto.onchange = async () => { const scope = accountScope(), selected = auto.checked; const result = await action(() => api().set_auto_memory(selected)); if (scope !== accountScope()) return; if (result) await loadMemories(); auto.checked = !!memoryData.auto; };
  autoSave.onchange = async () => { const scope = accountScope(); await action(() => api().set_memory_autosave(autoSave.checked)); if (scope === accountScope()) await loadMemories(); };
  filter.onchange = renderMemories;
  function resetEditor() { editing = null; key.value = content.value = ""; category.value = "fact"; replace.checked = false; editorTitle.textContent = "Add memory"; showPolicy(); savePolicy.hidden = true; }
  async function loadMemories() {
    const scope = accountScope();
    const result = await action(() => api().memory_state());
    if (scope !== accountScope()) return;
    if (result && Array.isArray(result.records)) {
      combined.checked=!!result.combined_context;
      depth.disabled=!combined.checked;
      depth.checked=!!result.expanded_context;
      historyContext.checked = !!result.history_context;
      historyContext.disabled = !depth.checked || !combined.checked;
      memoryData = result; auto.checked = !!result.auto; autoSave.checked = !!result.auto_save_preferences;
      const preferences = result.response_preferences || state.settings?.response_preferences || {};
      responseDetail.value = preferences.detail || "adaptive"; responseLanguage.value = preferences.language || "auto"; responseTone.value = preferences.tone || "natural";
      if (!editing) showPolicy(); renderMemories();
    }
  }
  function renderMemories() {
    records.replaceChildren();
    overviewBody.replaceChildren();
    const overview = memoryData.summary;
    if (overview && Array.isArray(overview.groups)) {
      overviewBody.append(el("p", "note", overview.note || ""), el("p", "caption", String(overview.shown) + " of " + String(overview.active) + " approved memories shown · " + String(overview.pending) + " pending review · " + String(overview.expired) + " expired"));
      for (const group of overview.groups) {
        const section = el("section", "section-card");
        section.append(el("h4", "", group.project || "General memory"));
        for (const entry of group.entries || []) section.append(el("strong", "", entry.key), el("p", "note", entry.content), el("p", "caption", entry.category + " · " + entry.source + (entry.pinned ? " · Pinned" : "") + (entry.expires_at ? " · Expires " + new Date(entry.expires_at * 1000).toLocaleDateString() : "")));
        overviewBody.append(section);
      }
      if (overview.pending) overviewBody.append(button("Review pending memories", () => { filter.value = "suggested"; renderMemories(); }));
    }
    const selected = memoryData.records.filter(row => filter.value === "all" || (filter.value === "expired" ? row.expired : !row.expired && (filter.value === "current" ? ["active", "suggested"].includes(row.state) : row.state === filter.value)));
    memoryCount.textContent = memoryData.records.filter(row => row.state === "active" && !row.expired).length + " usable approvals · " + memoryData.records.filter(row => row.state === "suggested" && !row.expired).length + " suggestions · " + memoryData.records.filter(row => row.expired).length + " expired · " + memoryData.records.length + " / 300 total";
    for (const row of selected) {
      const card = el("section", "section-card"), head = el("div", "section-row"), actions = el("div", "section-row"); card.dataset.memoryId = row.id;
      head.append(el("strong", "grow", row.memory_key), el("span", "pill", row.state)); card.append(head, el("p", "note", row.content));
      if (["active", "suggested"].includes(row.state) && !row.expired) {
        const choice = el("input"), label = el("label", "check-label"); choice.type = "checkbox"; choice.dataset.reviewMemory = row.id; choice.checked = selectedMemories.has(row.id);
        choice.onchange = () => { if (choice.checked) selectedMemories.set(row.id, row); else selectedMemories.delete(row.id); showSelectedMemories(selectedMemories.size === 1); paint(); };
        label.append(choice, document.createTextNode(" Select for correction or relationship review")); card.append(label);
      }
      const origin = row.source_message ? "User message " + row.source_message : row.source_quote ? "Original conversation was removed" : "Owner entry";
      card.append(el("p", "caption", (row.provenance?.label || origin) + " · revision " + row.revision),
        el("p", "caption", (row.scope_project ? "Project: " + row.scope_project : "All projects when relevant") + (row.pinned ? " · pinned" : "") +
          (row.expires_at ? " · " + (row.expired ? "Expired " : "Expires ") + new Date(row.expires_at * 1000).toLocaleString() : "")));
      if (row.source_quote && row.source_quote !== row.content) card.append(el("p", "caption", "Original source wording: " + row.source_quote));
      if (row.source_chat) actions.append(button("Open source", () => { memory.node.close(); select(row.source_chat); }));
      if ((row.conflicts || []).length) card.append(el("p", "inline-error", "Conflicts with: " + row.conflicts.map(item => item.content).join(" · ")));
      if (row.state === "suggested") {
        actions.append(button("Approve", async () => {
          let resolveConflict = false;
          if ((row.conflicts || []).length) {
            resolveConflict = !!(await dialog("Replace conflicting memory?", "Approve: " + row.content + "\n\nThis supersedes: " + row.conflicts.map(item => item.content).join("\n"), null));
            if (!resolveConflict) return;
          }
          const result = await action(() => api().review_memory(row.id, "approve", row.revision, resolveConflict)); if (result) await loadMemories();
        }, "primary"));
        actions.append(button("Reject", async () => { if (await action(() => api().review_memory(row.id, "reject", row.revision, false))) await loadMemories(); }));
      }
      actions.append(button("Edit", () => { editing = row; key.value = row.memory_key; content.value = row.content; category.value = row.category; replace.checked = false; showPolicy(row); savePolicy.hidden = false; editorTitle.textContent = "Edit memory · revision " + row.revision; key.focus(); }));
      actions.append(button("Delete", async () => { if (await action(() => api().review_memory(row.id, "delete", row.revision, false))) { if (editing?.id === row.id) resetEditor(); await loadMemories(); } }));
      card.append(actions); records.append(card);
    }
    if (!selected.length) records.append(el("p", "help-empty", "No memories in this view."));
    duplicates.replaceChildren();
    for (const group of memoryData.duplicates || []) {
      const card = el("section", "section-card"), selectedKeep = el("select"); selectedKeep.setAttribute("aria-label", "Memory to keep");
      for (const row of group.records) options(selectedKeep, [[row.id, row.key + " · revision " + row.revision]]);
      selectedKeep.value = group.keep_id;
      const combine = button("Review and combine duplicates", async () => {
        const scope = accountScope(), keep = selectedKeep.value;
        const approved = await dialog("Combine these duplicate memories?", group.content + "\n\nProject: " + (group.scope_project || "All projects") + "\nKeep the selected record and supersede " + (group.records.length - 1) + " others. Their source records remain available.", null);
        if (!approved || scope !== accountScope()) return;
        if (await action(() => api().consolidate_memories(keep, group.records.slice(0, 20).map(row => ({id: row.id, revision: row.revision}))))) await loadMemories();
      });
      card.append(el("p", "note", group.content), field("Keep", selectedKeep), combine); duplicates.append(card);
    }
    if (!(memoryData.duplicates || []).length) duplicates.append(el("p", "caption", "No exact duplicate approvals."));
    reviewGroups.replaceChildren();
    for (const group of memoryData.review_groups || []) {
      const card = el("section", "section-card"); card.append(el("strong", "", group.key), el("p", "caption", group.reason));
      if (group.method) card.append(el("p", "caption", "Suggested by " + group.method + "; review both original statements."));
      if (group.coverage) {
        const coverage = group.coverage;
        card.append(el("p", "caption", "Compared " + Number(coverage.candidate_memories || 0) + " of " + Number(coverage.eligible_memories || 0) + " eligible memories" +
          (coverage.truncated ? " · recent candidate limit reached" : "") + ". " + (coverage.semantic_note || "")));
      }
      card.append(button("Review these statements", () => {
        selectedMemories.clear();
        for (const item of group.records || []) { const row = memoryData.records.find(row => row.id === item.id && row.revision === item.revision); if (row) selectedMemories.set(row.id, row); }
        renderMemories(); showSelectedMemories(true); reviewContent.focus();
      })); reviewGroups.append(card);
    }
    if (!(memoryData.review_groups || []).length) reviewGroups.append(el("p", "caption", "No related statements found in this bounded review. Select records manually to review other paraphrases or an explicit relationship."));
    for (const [id, old] of selectedMemories) if (!memoryData.records.some(row => row.id === id && row.revision === old.revision && ["active", "suggested"].includes(row.state) && !row.expired)) selectedMemories.delete(id);
    showSelectedMemories(); relationshipList.replaceChildren();
    for (const row of memoryData.relationships || []) {
      const card = el("section", "section-card"); card.append(el("strong", "", row.source_key + " " + row.relation.replaceAll("_", " ") + " " + row.target_key), el("p", "note", row.note), el("p", row.state === "current" ? "caption" : "inline-error", row.state === "current" ? row.provenance : "Needs review: a linked memory changed or expired. This relationship is not used."));
      card.append(button("Remove relationship", async () => { const scope = accountScope(); if (await action(() => api().remove_memory_relationship(row.id, row.revision)) && scope === accountScope()) await loadMemories(); })); relationshipList.append(card);
    }
    reconciliationHistory.replaceChildren();
    for (const review of memoryData.reconciliation_history || []) {
      const details = el("details"), heading = el("summary", "", review.kind.replaceAll("_", " ") + " · " + new Date(review.created * 1000).toLocaleString()); details.append(heading);
      if (review.result?.content) details.append(el("p", "note", "Approved wording: " + review.result.content));
      for (const source of review.sources || []) details.append(el("p", "caption", source.memory_key + " · revision " + source.revision + ": " + source.content + (source.source_quote && source.source_quote !== source.content ? " · Original quote: " + source.source_quote : "")));
      reconciliationHistory.append(details);
    }
    paint();
  }

  const summary = makeDialog("context-summary-dialog", "Conversation context");
  const summaryOpen = button("Context", async () => { summaryChat = current; summary.node.showModal(); await loadSummary(false); await loadRecovery(); }); summaryOpen.id = "context-summary-open";
  $("activity-open").parentElement.append(summaryOpen);
  const summaryText = el("pre", "evidence-json"), summaryMeta = el("p", "caption"), recovery = el("div"); summaryText.id = "context-summary-text"; recovery.id = "context-recovery";
  const refreshSummary = button("Create or refresh digest", () => loadSummary(true)); refreshSummary.id = "context-summary-refresh";
  async function loadRecovery() {
    const scope = accountScope(), chat = summaryChat;
    const plan = await action(() => api().get_resume_plan(chat)); if (!plan || scope !== accountScope() || chat !== summaryChat) return;
    recoveryPlan = plan;
    recovery.replaceChildren(el("h3", "", "Recovery plan"), el("p", "note", plan.summary || "No saved work checkpoint."), el("p", "note", plan.next_step || "No next step recorded."), el("p", "caption", plan.guidance || ""));
    if (plan.budget) recovery.append(el("p", "caption", "Segment " + (plan.segment || 1) + " / " + (plan.max_segments || 12) + " · " + plan.budget.calls_executed + " / " + plan.budget.call_limit + " tool calls · " + plan.budget.rounds_used + " / " + plan.budget.round_limit + " rounds. Continuing starts one bounded segment."));
    if (plan.selection) {
      const selected = [plan.selection.connector ? "apps: " + plan.selection.connector : "", ...["web", "execute", "browser", "desktop", "images", "parallel"].filter(key => plan.selection[key])].filter(Boolean);
      recovery.append(el("p", "caption", "Saved selection: " + (selected.join(", ") || "standard tools") + ". Existing reviews and grants still apply."));
    }
    for (const item of plan.needs_provider_check || []) recovery.append(el("p", "inline-error", "Check outcome before retrying: " + item.provider + " · " + item.action));
    if (plan.unresolved_action_count) recovery.append(el("p", "caption", plan.unresolved_action_count + " actions have an unresolved outcome." + (plan.unresolved_actions_truncated ? " The oldest 100 are shown. Check the full action history before continuing." : "")));
    for (const item of plan.completed_actions || []) recovery.append(el("p", "note", "Already succeeded: " + item.provider + " · " + item.action));
    paint();
  }
  const recoveryButton = button("Show recovery plan", loadRecovery);
  const continueSaved = button("Continue saved work", async () => {
    const scope = accountScope(), chat = summaryChat;
    if (!recoveryPlan?.can_continue || !chat) return;
    const started = await action(() => api().resume_work(chat, model()));
    if (scope !== accountScope() || chat !== summaryChat) return;
    if (started) { recoveryPlan = null; resetTurnTools(); summary.node.close(); select(chat); }
  }, "primary"); continueSaved.id = "context-continue-work"; continueSaved.disabled = true;
  const summaryActions = el("div", "section-row"); summaryActions.append(refreshSummary, recoveryButton, continueSaved);
  summary.body.append(el("p", "note", "The digest keeps attributed goals, choices, requirements and outstanding work. Assistant claims remain unverified, and excerpts may omit details. APRIL saves a digest automatically when older messages exceed its context budget."), summaryActions, summaryMeta, summaryText, recovery);
  async function loadSummary(refresh) {
    if (!summaryChat) return;
    const scope = accountScope(), chat = summaryChat;
    const value = await action(() => api().get_conversation_summary(chat, refresh));
    if (scope !== accountScope() || chat !== summaryChat) return;
    summaryText.textContent = value?.text || "No digest saved yet. Create one to inspect the retained excerpts.";
    summaryMeta.textContent = value ? "Extractive task digest · " + (value.source_ids || []).length + (value.coverage ? " / " + value.coverage.source_messages : "") + " source messages · through message " + value.through_message : "";
    if (value?.diagnostics) {
      const data = value.diagnostics;
      summaryMeta.textContent += "\n" + data.model + " · retained " + data.retained_messages + " / " + data.source_messages + " complete messages · " +
        data.retained_upper_bound.toLocaleString() + " / " + data.input_tokens.toLocaleString() + " estimated input budget · " +
        data.personalization_tokens.toLocaleString() + " reserved for personalization. " + data.estimator + ". " + data.note;
    }
    if (!refresh) { recovery.replaceChildren(); recoveryPlan = null; }
  }

  const evidence = makeDialog("project-evidence-dialog", "Project evidence");
  let evidenceChat = null, evidenceCursor = "", evidenceQuery = "", evidenceFile = "", evidenceRange = null;
  const evidenceOpen = button("Evidence", async () => {
    evidenceChat = current; evidenceCursor = ""; evidenceRange = null; evidenceResults.replaceChildren();
    evidence.node.showModal(); const scope = accountScope(), chat = evidenceChat;
    const result = await action(() => api().project_knowledge_sources(chat));
    if (!result || scope !== accountScope() || chat !== evidenceChat) return;
    evidenceFiles.replaceChildren(); options(evidenceFiles, [["", "All linked files"]]);
    for (const file of result.files || []) options(evidenceFiles, [[file.id, file.name + (file.index_truncated ? " · partial index" : "")]]);
    evidenceNote.textContent = result.project + " · " + (result.files || []).length + " linked files. " + result.note;
    paint();
  });
  evidenceOpen.id = "project-evidence-open"; $("activity-open").parentElement.append(evidenceOpen);
  const evidenceFiles = el("select"), evidenceSearch = input("evidence-query", "input", 12000), evidenceResults = el("div"), evidenceNote = el("p", "note");
  evidenceFiles.id = "evidence-file"; evidenceFiles.setAttribute("aria-label", "Project file"); evidenceResults.id = "evidence-results";
  const searchEvidence = async (more = false) => {
    const scope = accountScope(), chat = evidenceChat;
    if (!more) { evidenceQuery = evidenceSearch.value; evidenceFile = evidenceFiles.value; evidenceCursor = ""; evidenceResults.replaceChildren(); }
    const result = await action(() => api().search_project_knowledge(chat, evidenceQuery, more ? evidenceCursor : "", evidenceFile));
    if (!result || scope !== accountScope() || chat !== evidenceChat) return;
    evidenceCursor = result.next_cursor || "";
    for (const row of result.matches || []) {
      const card = el("section", "section-card"); card.append(el("strong", "", row.citation), el("pre", "evidence-json", row.text)); evidenceResults.append(card);
    }
    evidenceNote.textContent = (result.method || "Search") + " · " + (result.total_matches || 0) + " distinct matching passages. " + (evidenceCursor ? "More passages are available." : "No more indexed matches; read original ranges for material outside the index.");
    paint();
  };
  const evidenceFind = button("Search passages", () => searchEvidence(false)), evidenceMore = button("More passages", () => searchEvidence(true)); evidenceMore.id = "evidence-more";
  const evidenceActions = el("div", "section-row"); evidenceActions.append(evidenceFind, evidenceMore);
  evidence.body.append(evidenceNote, field("Source", evidenceFiles), field("Question or terms", evidenceSearch), evidenceActions, evidenceResults);
  const rangeUnit = el("select"), rangeStart = input("evidence-range-start"), rangeEnd = input("evidence-range-end"), rangeSheet = input("evidence-range-sheet", "input", 100);
  rangeUnit.id = "evidence-range-unit"; options(rangeUnit, [["pages", "PDF pages"], ["slides", "Presentation slides"], ["paragraphs", "Document paragraphs"], ["rows", "Spreadsheet rows"], ["lines", "Text lines"]]);
  for (const item of [rangeStart, rangeEnd]) { item.type = "number"; item.min = "1"; item.max = "100000"; } rangeStart.value = "1"; rangeEnd.value = "3";
  const rangeText = el("pre", "evidence-json"), rangeNote = el("p", "caption"); rangeText.id = "evidence-range-text";
  const readRange = button("Read original range", async () => {
    const scope = accountScope(), chat = evidenceChat, file = evidenceFiles.value;
    const result = await action(() => api().read_project_range(chat, file, rangeUnit.value, Number(rangeStart.value), Number(rangeEnd.value), rangeSheet.value));
    if (!result || scope !== accountScope() || chat !== evidenceChat) return;
    evidenceRange = result; rangeText.textContent = result.text || "Worksheets: " + (result.sheets || []).join(", ");
    rangeNote.textContent = result.requires_sheet ? "Enter an exact worksheet name and read again." : result.start + "–" + result.end + " of " + result.total_units + " " + result.unit + ". " + result.coverage + (result.truncated ? " Some requested content was truncated." : "");
    paint();
  }); readRange.id = "evidence-read-range";
  const rangeNext = button("Next range", () => { if (!evidenceRange?.next_start) return; const count = Math.max(1, Number(rangeEnd.value) - Number(rangeStart.value) + 1); rangeStart.value = String(evidenceRange.next_start); rangeEnd.value = String(Math.min(evidenceRange.total_units, evidenceRange.next_start + count - 1)); readRange.click(); });
  const useEvidence = button("Ask about this range", () => {
    if (!evidenceRange?.text) return;
    $("input").value = "Read the original " + evidenceRange.unit + " " + evidenceRange.start + "–" + evidenceRange.end + " in project file " + evidenceRange.name + " (file ID " + evidenceRange.file_id + ")" + (evidenceRange.sheet ? ", sheet " + evidenceRange.sheet : "") + ". Use the knowledge tools and explain the key findings with source references.";
    $("input").dispatchEvent(new Event("input")); evidence.node.close(); $("input").focus();
  });
  const rangeActions = el("div", "section-row"); rangeActions.append(readRange, rangeNext, useEvidence);
  evidence.body.append(el("h3", "", "Read beyond the index"), el("p", "caption", "Choose one linked file. Read up to 20 pages/slides, 100 paragraphs, 250 rows or 200 lines per request. This reads the stored original bytes without changing the file."), field("Range type", rangeUnit), field("First", rangeStart), field("Last", rangeEnd), field("Worksheet (for spreadsheet rows)", rangeSheet), rangeActions, rangeNote, rangeText);
  evidenceFiles.onchange = () => { evidenceCursor = ""; evidenceRange = null; rangeText.textContent = rangeNote.textContent = ""; paint(); };
  evidenceSearch.oninput = () => { evidenceCursor = ""; paint(); };

  const fileReview = makeDialog("artifact-review-dialog", "Review the exported file");
  let reviewChat = null, reviewId = "", reviewRemaining = [], reviewGeneration = 0;
  const reviewNote = el("p", "note"), reviewPages = el("div"), reviewChecks = el("div"); reviewPages.id = "artifact-review-pages";
  const showReview = result => {
    reviewId = result.review_id; reviewRemaining = result.remaining_pages || []; reviewPages.replaceChildren(); reviewChecks.replaceChildren();
    reviewNote.textContent = (result.rendered_in_session || []).length + " / " + result.page_count + " pages rendered from one file · " + (reviewRemaining.length ? reviewRemaining.length + " pages remaining." : "Every page has been rendered in this review.") + " Check each image for layout and content. File fingerprint " + result.sha256.slice(0,12) + ".";
    for (const item of result.layout_checks || []) reviewChecks.append(el("p", "caption", "Slide " + item.page + ": " + item.check));
    for (const page of result.pages || []) {
      const figure = el("figure"), picture = el("img"); picture.className = "image-preview"; picture.alt = "Rendered page " + page.number; picture.src = page.data_url;
      figure.append(el("figcaption", "caption", "Page " + page.number), picture); reviewPages.append(figure);
    }
    document.dispatchEvent(new CustomEvent("april:artifact-review", {detail:{chat_id:reviewChat,...result}}));
    paint();
  };
  const reviewNext = button("Render next pages", async () => {
    const scope = accountScope(), chat = reviewChat, generation = reviewGeneration;
    const result = await action(() => api().next_artifact_review(chat,reviewId));
    if (result && scope === accountScope() && chat === reviewChat && generation === reviewGeneration) showReview(result);
  }); reviewNext.id = "artifact-review-next";
  const reviewSave = button("Save this exact file", async () => { await action(() => api().save_reviewed_artifact(reviewChat,reviewId)); }, "primary"); reviewSave.id = "artifact-review-save";
  const reviewActions = el("div", "section-row"); reviewActions.append(reviewNext,reviewSave); fileReview.body.append(reviewNote,reviewActions,reviewChecks,reviewPages);
  const priorResponseDecorator = window.aprilDecorateResponse;
  window.aprilDecorateResponse = (body,message) => {
    if (priorResponseDecorator) priorResponseDecorator(body,message);
    for (const saveButton of body.querySelectorAll(".artifact-save")) {
      let spec; try { spec = JSON.parse(saveButton.dataset.spec); } catch (_) { continue; }
      if (!["pdf","docx","xlsx","pptx"].includes(spec.format)) continue;
      const open = button("Review full file", async () => {
        const scope = accountScope(), chat = current, generation = ++reviewGeneration; reviewChat = chat; reviewId = ""; reviewRemaining = []; reviewPages.replaceChildren(); reviewChecks.replaceChildren(); reviewNote.textContent = "Preparing the exact export and its rendered pages…"; fileReview.node.showModal();
        const result = await action(() => api().start_artifact_review(chat,spec,message.id));
        if (result && scope === accountScope() && chat === reviewChat && generation === reviewGeneration) showReview(result);
      }); open.classList.add("artifact-full-review"); open.aprilEligible = () => message.status === "complete" && state.connected; open.disabled = localBusy || state.busy || !open.aprilEligible(); saveButton.after(open);
    }
  };
  fileReview.node.addEventListener("close", () => { ++reviewGeneration; reviewId = ""; reviewChat = null; reviewRemaining = []; reviewPages.replaceChildren(); document.dispatchEvent(new CustomEvent("april:artifact-review", {detail:null})); });

  const dependencies = makeDialog("dependencies-dialog", "Task prerequisites"), dependencyChoices = el("div"), dependencyNote = el("p", "note"); dependencyChoices.id = "dependency-choices";
  const dependencySave = button("Save prerequisites", async () => {
    const selected = Array.from(dependencyChoices.querySelectorAll("input:checked")).map(node => node.value);
    const result = await action(() => api().set_work_dependencies(dependencyTask, selected)); if (result) dependencies.node.close();
  }, "primary"); dependencySave.id = "dependency-save";
  dependencies.body.append(dependencyNote, el("p", "caption", "A task becomes ready after each prerequisite is reviewed and marked complete. Cycles and references to another account are rejected."), dependencyChoices, dependencySave);
  const nextWork = button("Run next ready task", async () => {
    const id = await action(() => api().resume_ready_work(model(), genOptions()));
    if (id) { resetTurnTools(); $("work-dialog").close(); select(id); }
  }, "primary"); nextWork.id = "work-next-ready";
  const workNote = el("div", "caption"), workToolbar = el("div", "section-row"); workToolbar.append(nextWork, workNote); $("work-list").before(workToolbar);
  function editDependencies(job) {
    dependencyTask = job.id; dependencyNote.textContent = job.title; dependencyChoices.replaceChildren();
    const chosen = new Set((job.dependencies || []).map(row => row.id));
    for (const candidate of state.work_items || []) {
      if (candidate.id === job.id) continue;
      const check = el("input"); check.type = "checkbox"; check.value = candidate.id; check.checked = chosen.has(candidate.id);
      const label = el("label", "check-label"); label.append(check, document.createTextNode(candidate.title + " · " + candidate.status)); dependencyChoices.append(label);
    }
    if (!(state.work_items || []).some(row => row.id !== job.id)) dependencyChoices.append(el("p", "caption", "Add another work item to use it as a prerequisite."));
    dependencies.node.showModal(); paint();
  }

  const monitor = makeDialog("monitor-dialog", "Schedule notifications"), monitorTitle = el("p", "note"), monitorMode = el("select"); monitorMode.id = "monitor-mode";
  options(monitorMode, [["always", "After every successful run"], ["change", "Only when source evidence changes"], ["match", "When source evidence starts containing text"]]);
  const match = input("monitor-match", "input", 300), matchField = field("Text to detect", match), monitorHistory = el("div"); monitorHistory.id = "monitor-history";
  const monitorSave = button("Save notification rule", async () => {
    const value = await action(() => api().configure_monitor(monitoredSchedule, monitorMode.value, match.value));
    if (value) await loadMonitorEvents();
  }, "primary"); monitorSave.id = "monitor-save";
  monitor.body.append(monitorTitle, field("Notify me", monitorMode), matchField, el("p", "caption", "Change detection compares bounded structured read-tool results. The first run establishes a baseline. Different wording in the model's answer does not trigger an alert. Web-only runs without structured read evidence cannot establish a baseline."), monitorSave, el("h3", "", "Recent observations"), monitorHistory);
  monitorMode.onchange = () => { matchField.hidden = monitorMode.value !== "match"; };
  async function openMonitor(job) {
    monitoredSchedule = job.id; monitorTitle.textContent = job.title; monitorMode.value = job.notify_mode || "always"; match.value = job.match_text || ""; monitorMode.onchange();
    monitor.node.showModal(); await loadMonitorEvents();
  }
  async function loadMonitorEvents() {
    const scope = accountScope(), schedule = monitoredSchedule;
    const events = await action(() => api().monitor_events(schedule)); if (!Array.isArray(events) || scope !== accountScope() || schedule !== monitoredSchedule) return;
    monitorHistory.replaceChildren();
    for (const event of events) {
      const card = el("section", "section-card"); card.append(el("strong", "", event.state), el("p", "caption", new Date(event.created * 1000).toLocaleString()), el("p", "note", event.description));
      if (event.chat_id) card.append(button("Open observation", () => { monitor.node.close(); $("schedules-dialog").close(); select(event.chat_id); }));
      monitorHistory.append(card);
    }
    if (!events.length) monitorHistory.append(el("p", "help-empty", "No observations yet. The rule applies to the next scheduled run."));
  }

  function paint() {
    const scope = accountScope();
    if (scope !== identity || (sourceChat && sourceChat !== current)) clearSources();
    if (scope !== identity) {
      identity = scope;
      if (memory.node.open && $("modal").open) $("modal").close("cancel");
      for (const view of [memory, summary, dependencies, monitor, evidence, fileReview]) if (view.node.open) view.node.close();
      memoryData = {records: [], auto: false}; resetEditor(); auto.checked = false; autoSave.checked = false; filter.value = "current";
      historyContext.checked = depth.checked = combined.checked = false;
      responseDetail.value = "adaptive"; responseLanguage.value = "auto"; responseTone.value = "natural";
      duplicates.replaceChildren(); previewQuery.value = ""; previewResult.replaceChildren();
      clearPreparedMemory();
      selectedMemories.clear(); reviewGroups.replaceChildren(); reviewSelection.replaceChildren(); relationshipList.replaceChildren(); reconciliationHistory.replaceChildren(); reviewKeep.replaceChildren(); reviewKey.value = reviewContent.value = relationshipNote.value = "";
      dependencyTask = monitoredSchedule = summaryChat = null; recoveryPlan = null;
      records.replaceChildren(); memoryCount.textContent = ""; overviewBody.replaceChildren(); memoryOverview.open = false;
      summaryText.textContent = summaryMeta.textContent = ""; recovery.replaceChildren();
      dependencyChoices.replaceChildren(); dependencyNote.textContent = "";
      match.value = ""; monitorTitle.textContent = ""; monitorHistory.replaceChildren();
      evidenceChat = evidenceRange = null; evidenceCursor = evidenceQuery = evidenceFile = ""; evidenceFiles.replaceChildren(); evidenceResults.replaceChildren(); evidenceSearch.value = rangeSheet.value = ""; rangeText.textContent = rangeNote.textContent = evidenceNote.textContent = "";
      ++reviewGeneration; reviewId = ""; reviewChat = null; reviewRemaining = []; reviewPages.replaceChildren(); reviewChecks.replaceChildren(); reviewNote.textContent = "";
    }
    const busy = isBusy(); memoryOpen.disabled = busy; summaryOpen.disabled = busy || !current;
    for (const node of root.querySelectorAll("button, input, textarea, select")) {
      if (node.dataset.close) continue;
      node.disabled = busy;
    }
    depth.disabled = busy || !combined.checked;
    historyContext.disabled = busy || !depth.checked || !combined.checked;
    continueSaved.disabled = busy || !recoveryPlan?.can_continue || !state.models.length;
    reviewApply.disabled = busy || selectedMemories.size < 2 || selectedMemories.size > 20;
    prepareExactMemory.disabled = busy || selectedMemories.size < 2 || selectedMemories.size > 20;
    approveExactMemory.disabled = busy || !preparedMemoryReview;
    relationshipSave.disabled = busy || selectedMemories.size !== 2 || [...selectedMemories.values()].some(row => row.state !== "active");
    evidenceOpen.disabled = busy || !current; evidenceMore.disabled = busy || !evidenceCursor;
    readRange.disabled = busy || !evidenceFiles.value; rangeNext.disabled = busy || !evidenceRange?.next_start || !evidenceFiles.value; useEvidence.disabled = busy || !evidenceRange?.text;
    reviewNext.disabled = busy || !reviewId || !reviewRemaining.length; reviewSave.disabled = busy || !reviewId;
    for (const error of root.querySelectorAll("[data-memory-error]")) error.textContent = uiError || state.error || "";
    const ready = (state.work_items || []).filter(job => job.ready || !job.dependencies?.length && ["queued", "failed", "stopped", "blocked"].includes(job.status));
    nextWork.disabled = busy || !state.models.length || !ready.length; workNote.textContent = ready.length + " ready · prerequisites require reviewed completion";
    Array.from($("work-list").children).forEach((row, index) => {
      const job = (state.work_items || [])[index]; if (!job || !row.classList.contains("connection-row")) return;
      let edit = row.querySelector("[data-edit-dependencies]");
      if (!edit) { edit = button("Prerequisites", () => editDependencies((state.work_items || []).find(item => item.id === job.id) || job)); edit.dataset.editDependencies = job.id; row.append(edit); }
      edit.disabled = busy || job.status === "running";
      let note = row.querySelector("[data-dependency-note]"); if (!note) { note = el("div", "caption"); note.dataset.dependencyNote = "true"; row.firstElementChild.append(note); }
      note.textContent = (job.dependencies || []).length ? (job.dependencies || []).map(item => item.title + " · " + item.status).join("; ") : "No prerequisites";
      if ((job.blocked_by || []).length) { const run = row.children[1]; if (run?.tagName === "BUTTON") { run.disabled = true; run.title = "Finish and review prerequisite tasks first"; } }
    });
    Array.from($("schedule-list").children).forEach((row, index) => {
      const job = (capabilities().schedules || [])[index]; if (!job || !row.classList.contains("section-card")) return;
      let open = row.querySelector("[data-monitor-settings]");
      if (!open) { open = button("Notification rule", () => openMonitor((capabilities().schedules || []).find(item => item.id === job.id) || job)); open.dataset.monitorSettings = job.id; row.append(open); }
      open.disabled = busy || job.state === "running";
    });
  }
  document.addEventListener("april:state", paint);
  $("work-board").addEventListener("click", paint);
  $("schedules").addEventListener("click", paint);
  paint();
})();
