// Trusted application controls. Owner text is always rendered as text, never HTML.
(() => {
  let identity = null, profileSelection = null, profileEdit = null, deckEdit = null, reviewDeck = null;
  let assistantSession = 0, deckSession = 0, suggestionSession = 0, profileSignature = "", deckSignature = "";
  let templates = [], toolNames = [], reviewCard = null, revealed = false, profileUnsaved = false;
  let profileOverride = false;
  const labels = {web:"Web search",github:"GitHub",datasets:"Datasets",execution:"Local coding runtime",browser:"Browser",desktop:"Desktop apps",images:"Images",connected_apps:"Connected apps",project_knowledge:"Project knowledge"};
  const scope = () => state.connected ? (capabilities().account_scope || state.email) : null;
  const profiles = () => Array.isArray(capabilities().assistants) ? capabilities().assistants : [];
  const defaultState = () => capabilities().default_assistant?.account_scope === scope() ? capabilities().default_assistant : {selection:null,revision:0,status:"none"};
  const defaultProfile = () => {
    const saved = defaultState().selection;
    return saved ? profiles().find(row => row.id === saved.id && row.revision === saved.revision) || null : null;
  };
  const selectedProfile = () => profileOverride ? profileSelection : defaultProfile();
  const decks = () => Array.isArray(capabilities().study_decks) ? capabilities().study_decks : [];
  const valid = (generation, session, currentSession, node) => generation === accountGeneration && session === currentSession && node.open;
  function button(id, text, cls = "") { const node = el("button", cls, text); node.id = id; node.type = "button"; return node; }
  function field(parent, title, maximum, multiline = false) {
    const label = el("label", "stack-field"), input = el(multiline ? "textarea" : "input");
    input.maxLength = maximum; label.append(el("span", "", title), input); parent.append(label); return input;
  }
  function makeDialog(id, title) {
    const node = el("dialog", "workspace-dialog"); node.id = id; node.setAttribute("aria-label", title);
    const head = el("div", "dialog-head"), close = button(id + "-close", "Close");
    head.append(el("h2", "", title), close); close.onclick = () => node.close();
    const body = el("div", "dialog-body"); node.append(head, body); document.body.append(node); return {node, body};
  }
  function status(id, text) { $(id).textContent = text; }
  const styles = el("style");
  styles.textContent = `.intelligence-grid{display:grid;grid-template-columns:190px minmax(0,1fr);gap:18px}.intelligence-list{display:flex;flex-direction:column;gap:6px;max-height:60vh;overflow:auto}.intelligence-list button{text-align:left;border:1px solid var(--line);overflow-wrap:anywhere}.intelligence-editor{display:flex;flex-direction:column;gap:12px}.intelligence-editor textarea{min-height:110px}.intelligence-tools{display:flex;flex-wrap:wrap;gap:10px}.intelligence-tools label{display:flex;align-items:center;gap:5px;font-size:12px}.intelligence-tools input{width:auto}.intelligence-strip{display:flex;align-items:center;gap:10px;max-width:760px;margin:0 auto 6px;text-align:left}.intelligence-strip button{font-size:12px;padding:5px 8px;border:1px solid var(--line)}.intelligence-strip span{font-size:12px;color:var(--muted)}.intelligence-suggestions{display:flex;flex-direction:column;gap:8px}.intelligence-suggestions button{text-align:left;border:1px solid var(--line)}.study-card{padding:18px;border:1px solid var(--line);border-radius:12px;white-space:pre-wrap;overflow-wrap:anywhere;font-size:17px;line-height:1.5}.study-card.answer{font-size:15px;background:var(--bubble)}.study-editor-card{display:flex;flex-direction:column;gap:8px;padding:12px;border:1px solid var(--line);border-radius:10px}.study-editor-card textarea{min-height:60px}.study-editor-cards{display:flex;flex-direction:column;gap:10px;max-height:45vh;overflow:auto}.study-grades{display:flex;gap:8px;flex-wrap:wrap}.study-grades button{border:1px solid var(--line)}@media(max-width:650px){.intelligence-grid{grid-template-columns:1fr}.intelligence-list{max-height:140px}}`;
  document.head.append(styles);

  const assistantOpen = button("assistants-open", "Assistants"), studyOpen = button("study-open", "Study cards");
  document.querySelector(".workspace-nav").append(assistantOpen, studyOpen);
  const turn = el("section", "section-card"); turn.append(el("h3", "", "Assistant & learning"));
  const choiceLabel = el("label", "stack-field"); choiceLabel.append(el("span", "", "Assistant for the next message"));
  const choice = el("select"); choice.id = "assistant-turn"; choiceLabel.append(choice); turn.append(choiceLabel);
  const studyLabel = el("label", "check-label"), studyMode = el("input"); studyMode.type = "checkbox"; studyMode.id = "study-mode";
  studyLabel.append(studyMode, el("span", "", "Study mode · guided explanations and active recall")); turn.append(studyLabel);
  const turnNote = el("p", "note"); turnNote.id = "assistant-turn-note"; turn.append(turnNote);
  document.querySelector("#turn-options-dialog .dialog-body").append(turn);
  window.aprilIntelligenceOptions = () => { const selected = selectedProfile(); return {assistant: selected ? {id:selected.id, revision:selected.revision} : null, study:studyMode.checked}; };
  window.aprilResetIntelligence = () => { profileSelection = null; profileOverride = false; studyMode.checked = false; profileSignature = ""; paint(); };
  choice.onchange = () => {
    const row = profiles().find(row => row.id === choice.value);
    profileOverride = choice.value !== "__default__";
    profileSelection = row ? {id:row.id,revision:row.revision,title:row.title} : null; paintTurn();
  };
  studyMode.onchange = () => paintTurn();

  const assistant = makeDialog("assistants-dialog", "Your assistants");
  assistant.body.append(el("p", "note", "Save instructions and knowledge notes for this account. Choose an assistant for one message, or select a saved revision as your default for new messages. Tool recommendations never enable access."));
  const defaultPanel = el("section", "section-card"), defaultNote = el("p", "note"), defaultClear = button("assistant-default-clear", "Clear default");
  defaultNote.id = "assistant-default-note"; defaultNote.setAttribute("role", "status");
  defaultPanel.append(el("h3", "", "Default assistant"), defaultNote, defaultClear); assistant.body.append(defaultPanel);
  const assistantGrid = el("div", "intelligence-grid"), assistantList = el("div", "intelligence-list"), editor = el("div", "intelligence-editor");
  assistantList.id = "assistant-list"; assistantGrid.append(assistantList, editor); assistant.body.append(assistantGrid);
  const newProfile = button("assistant-new", "New assistant"), templateChoice = el("select"); templateChoice.id = "assistant-template"; templateChoice.setAttribute("aria-label", "Assistant template");
  const profileStart = el("div", "section-row"); profileStart.append(newProfile, templateChoice); editor.append(profileStart);
  field(editor, "Name", 100).id = "assistant-name"; field(editor, "Description", 500).id = "assistant-description";
  field(editor, "Instructions", 12000, true).id = "assistant-instructions"; field(editor, "Knowledge notes", 12000, true).id = "assistant-knowledge";
  editor.append(el("p", "note", "Knowledge notes are supplied by you and sent to the selected model when you use this assistant. Check their accuracy and keep credentials out of notes."));
  const toolLabel = el("div", "caption", "Recommended tools · suggestions only"), toolChoices = el("div", "intelligence-tools"); toolChoices.id = "assistant-tools"; editor.append(toolLabel, toolChoices);
  const profileActions = el("div", "dialog-actions"), profileSave = button("assistant-save", "Save assistant", "primary"), profileUse = button("assistant-use", "Use for next message"), profileDelete = button("assistant-delete", "Delete assistant");
  const profileDefault = button("assistant-default-set", "Use this revision by default");
  profileActions.append(profileDelete, profileUse, profileDefault, profileSave); editor.append(profileActions);
  const profileStatus = el("p", "note"); profileStatus.id = "assistant-status"; profileStatus.setAttribute("role", "status"); editor.append(profileStatus);
  function fillProfile(row = null) {
    assistantSession++; profileEdit = row && row.id ? {id:row.id,revision:row.revision} : null;
    profileUnsaved = false;
    for (const [id,key] of [["assistant-name","title"],["assistant-description","description"],["assistant-instructions","instructions"],["assistant-knowledge","knowledge"]]) $(id).value = row?.[key] || "";
    for (const input of toolChoices.querySelectorAll("input")) input.checked = (row?.recommended_tools || []).includes(input.value);
    templateChoice.value = ""; status("assistant-status", row?.id ? "Saved revision " + row.revision + ". Changes must be saved before use." : "New assistant · not saved or selected."); paint();
  }
  function profileData() { return {title:$("assistant-name").value,description:$("assistant-description").value,instructions:$("assistant-instructions").value,knowledge:$("assistant-knowledge").value,recommended_tools:[...toolChoices.querySelectorAll("input:checked")].map(input=>input.value)}; }
  const profileDirty = () => { profileUnsaved = true; profileUse.disabled = profileDefault.disabled = true; status("assistant-status", "Unsaved changes. Save before selecting this version."); };
  for (const input of editor.querySelectorAll("input,textarea")) input.addEventListener("input", profileDirty);
  newProfile.onclick = () => fillProfile();
  templateChoice.onchange = () => { const row = templates[Number(templateChoice.value)]; if (templateChoice.value !== "" && row) fillProfile(row); };
  assistant.node.addEventListener("close", () => assistantSession++);
  assistantOpen.onclick = async () => {
    assistant.node.showModal(); fillProfile(); const generation = accountGeneration, request = assistantSession;
    const result = await readAction(() => api().list_assistants());
    if (!result || !valid(generation, request, assistantSession, assistant.node)) return;
    templates = Array.isArray(result.templates) ? result.templates : []; toolNames = Array.isArray(result.recommended_tools) ? result.recommended_tools : [];
    templateChoice.replaceChildren(new Option("Start from a template…", ""));
    templates.forEach((row,index) => templateChoice.add(new Option(row.title, String(index))));
    toolChoices.replaceChildren();
    for (const name of toolNames) {
      if (!labels[name]) continue; const label = el("label"), input = el("input"); input.type = "checkbox"; input.value = name; input.onchange = profileDirty;
      label.append(input, el("span", "", labels[name])); toolChoices.append(label);
    }
    paint();
  };
  profileSave.onclick = async () => {
    const generation = accountGeneration, request = assistantSession, editing = profileEdit, submitted = profileData(); status("assistant-status", "Saving…");
    const result = await action(() => api().save_assistant(submitted, editing?.id || null, editing?.revision ?? null));
    if (valid(generation, request, assistantSession, assistant.node)) {
      if (result?.id && JSON.stringify(profileData()) === JSON.stringify(submitted)) fillProfile(result);
      else if (result?.id) { profileEdit = {id:result.id,revision:result.revision}; profileUnsaved = true; status("assistant-status", "Unsaved changes. Earlier content was saved as revision " + result.revision + ". Save your newer edits before use."); paint(); }
      else status("assistant-status", uiError || "Could not save this assistant.");
    }
  };
  profileUse.onclick = () => {
    if (!profileEdit || profileUse.disabled) return;
    profileOverride = true;
    profileSelection = {...profileEdit,title:$("assistant-name").value}; profileSignature = ""; assistant.node.close(); paint();
  };
  async function changeDefault(selection) {
    const generation = accountGeneration, request = assistantSession, revision = defaultState().revision;
    const result = await action(() => api().set_default_assistant(selection, revision));
    if (!valid(generation, request, assistantSession, assistant.node)) return;
    if (result && result.account_scope === scope()) {
      profileOverride = false; profileSelection = null; profileSignature = ""; paint();
    } else status("assistant-default-note", uiError || "The default could not be changed. Reload and try again.");
  }
  profileDefault.onclick = () => { if (profileEdit && !profileDefault.disabled) changeDefault({...profileEdit}); };
  defaultClear.onclick = () => { if (!defaultClear.disabled) changeDefault(null); };
  profileDelete.onclick = async () => {
    if (!profileEdit) return; const generation = accountGeneration, request = assistantSession, editing = {...profileEdit};
    const result = await action(() => api().delete_assistant(editing.id, editing.revision));
    if (!valid(generation, request, assistantSession, assistant.node) || !result) return;
    if (profileSelection?.id === editing.id) profileSelection = null; fillProfile();
  };

  const strip = el("div", "intelligence-strip"), suggestOpen = button("intelligence-suggest", "Suggestions"), turnStatus = el("span"); turnStatus.id = "intelligence-turn-status";
  strip.append(suggestOpen, turnStatus); $("turn-summary").after(strip);
  const suggestions = makeDialog("intelligence-suggestions-dialog", "Suggestions for your next message");
  const suggestionNote = el("p", "note"), suggestionList = el("div", "intelligence-suggestions"); suggestionNote.id = "intelligence-suggestions-note"; suggestionList.id = "intelligence-suggestions-list";
  suggestions.body.append(suggestionNote, suggestionList); suggestions.node.addEventListener("close", () => suggestionSession++);
  suggestOpen.onclick = async () => {
    suggestions.node.showModal(); const generation = accountGeneration, request = ++suggestionSession;
    suggestionList.replaceChildren(); suggestionNote.textContent = "Preparing local suggestions…";
    const lastUser = [...(state.messages || [])].reverse().find(row => row.role === "user");
    const text = $("input").value.trim() || lastUser?.body || "";
    const result = await readAction(() => api().composer_guidance(text, genOptions(), current));
    if (!valid(generation, request, suggestionSession, suggestions.node)) return;
    if (!result || !Array.isArray(result.followups)) { suggestionNote.textContent = uiError || "Suggestions are unavailable."; return; }
    suggestionNote.textContent = result.note || "Suggestions stay local. Review the draft before sending.";
    for (const row of (result.suggestions || [])) {
      const item = button("", row.label + " · " + row.action); item.removeAttribute("id");
      item.title = row.reason; item.onclick = () => {
        suggestions.node.close();
        const target = row.capability === "datasets" ? "dataset-open" : row.capability === "project_knowledge" ? "project-knowledge" : row.capability === "connected_apps" && !row.ready ? "connected-apps" : null;
        if (target && $(target)) $(target).click(); else $(row.ready ? "turn-options-dialog" : "capabilities-dialog").showModal();
      }; suggestionList.append(item);
    }
    suggestionList.append(el("strong", "", "Continue the conversation"));
    for (const text of result.followups) {
      if (typeof text !== "string") continue; const item = button("", text); item.removeAttribute("id"); item.dataset.followup = "true";
      item.onclick = () => { const composer = $("input"); composer.value = composer.value.trim() ? composer.value.replace(/\s+$/, "") + "\n\n" + text : text; composer.dispatchEvent(new Event("input", {bubbles:true})); suggestions.node.close(); composer.focus(); }; suggestionList.append(item);
    }
  };

  const study = makeDialog("study-dialog", "Study cards");
  study.body.append(el("p", "note", "Practice saved cards with active recall. Reveal the answer, then grade your own recall. Scheduling uses your grade; it does not measure mastery."));
  const studyGrid = el("div", "intelligence-grid"), studyList = el("div", "intelligence-list"), studyMain = el("div", "intelligence-editor"); studyList.id = "study-list"; studyGrid.append(studyList, studyMain); study.body.append(studyGrid);
  const studyNew = button("study-new", "New deck"), studyEditButton = button("study-edit", "Edit deck"), studyDelete = button("study-delete", "Delete deck"), studyActions = el("div", "section-row"); studyActions.append(studyNew, studyEditButton, studyDelete); studyMain.append(studyActions);
  const studyTitle = el("h3", "", "Choose a deck"), studyInfo = el("p", "note"), review = el("section", "intelligence-editor"); studyTitle.id = "study-title"; studyInfo.id = "study-info"; studyMain.append(studyTitle, studyInfo, review);
  const front = el("div", "study-card"), back = el("div", "study-card answer"), cardSource = el("p", "note"), reveal = button("study-reveal", "Reveal answer", "primary"), gradeRow = el("div", "study-grades");
  front.id = "study-front"; back.id = "study-back"; cardSource.id = "study-source"; gradeRow.id = "study-grades"; review.append(front, reveal, back, cardSource, gradeRow);
  const studyStatus = el("p", "note"); studyStatus.id = "study-status"; studyStatus.setAttribute("role", "status"); studyMain.append(studyStatus);
  const deckEditor = el("section", "intelligence-editor"); deckEditor.id = "study-editor"; deckEditor.hidden = true;
  field(deckEditor, "Deck name", 100).id = "study-name"; field(deckEditor, "Description", 500).id = "study-description";
  const cardEditors = el("div", "study-editor-cards"); cardEditors.id = "study-editor-cards"; deckEditor.append(cardEditors);
  const addCard = button("study-add-card", "Add card"); deckEditor.append(addCard);
  const importDetails = el("details"); importDetails.append(el("summary", "", "Import reviewed card JSON"));
  field(importDetails, "JSON array with front, back and optional source text", 220000, true).id = "study-json";
  const importCards = button("study-import-json", "Review imported cards"); importDetails.append(importCards, el("p", "note", "Import fills the editor. Check every card, then choose Save deck. No model call runs and nothing is saved automatically.")); deckEditor.append(importDetails);
  const saveDeck = button("study-save", "Save deck", "primary"), cancelDeck = button("study-cancel-edit", "Cancel editing"), deckActions = el("div", "dialog-actions"); deckActions.append(cancelDeck, saveDeck); deckEditor.append(deckActions); studyMain.append(deckEditor);
  function appendCard(value = {}) {
    if (cardEditors.children.length >= 200) { status("study-status", "A deck supports at most 200 cards."); return; }
    const item = el("div", "study-editor-card"), index = cardEditors.children.length;
    for (const [key,title,maximum] of [["front","Question",1500],["back","Answer",3000],["source","Source note (optional)",500]]) {
      const label = el("label", "stack-field"), input = el(key === "source" ? "input" : "textarea"); input.maxLength = maximum; input.dataset.cardField = key; input.setAttribute("aria-label", title + " " + (index + 1)); input.value = value[key] || ""; label.append(el("span", "", title), input); item.append(label);
    }
    const remove = button("", "Remove card"); remove.removeAttribute("id"); remove.onclick = () => item.remove(); item.append(remove); cardEditors.append(item);
  }
  function editDeck(value = null) {
    deckSession++; deckEdit = value?.id ? {id:value.id,revision:value.revision} : null; deckEditor.hidden = false; review.hidden = true;
    $("study-name").value = value?.title || ""; $("study-description").value = value?.description || ""; $("study-json").value = ""; cardEditors.replaceChildren();
    for (const card of value?.cards || [{}]) appendCard(card); status("study-status", "Review questions and answers before saving. Editing card content resets that card's recall progress."); paint();
  }
  function showReview(value, preferred = null) {
    reviewDeck = value; deckEdit = null; deckEditor.hidden = true; review.hidden = false; revealed = false;
    studyTitle.textContent = value?.title || "Choose a deck";
    reviewCard = value ? (value.cards.find(card => card.id === preferred) || value.cards.filter(card => card.due_now).sort((a,b) => a.progress.due - b.progress.due)[0] || null) : null;
    studyInfo.textContent = value ? `${value.due} due · ${value.count} cards · ${value.reviewed} practiced` : "Create a deck or choose one from the list.";
    front.textContent = reviewCard?.front || (value ? "All caught up for now." : "Your study cards stay local to this account."); back.textContent = reviewCard?.back || ""; cardSource.textContent = reviewCard?.source || "";
    if (value && !reviewCard && value.cards.length) { const next = Math.min(...value.cards.map(card=>card.progress.due)); studyInfo.textContent += " · Next review " + new Date(next*1000).toLocaleString(); }
    reveal.hidden = !reviewCard; back.hidden = cardSource.hidden = gradeRow.hidden = true; paint();
  }
  async function openDeck(ident) {
    const generation = accountGeneration, request = ++deckSession; status("study-status", "Loading deck…");
    const result = await readAction(() => api().get_study_deck(ident));
    if (valid(generation, request, deckSession, study.node) && result?.id) { showReview(result); status("study-status", "Recall the answer before revealing it."); return true; }
    return false;
  }
  studyOpen.onclick = () => { study.node.showModal(); deckSession++; showReview(null); status("study-status", ""); paint(); };
  study.node.addEventListener("close", () => { deckSession++; revealed = false; back.hidden = cardSource.hidden = gradeRow.hidden = true; });
  studyNew.onclick = () => { reviewDeck = null; studyTitle.textContent = "New study deck"; studyInfo.textContent = ""; editDeck(); };
  studyEditButton.onclick = () => { if (reviewDeck) editDeck(reviewDeck); };
  cancelDeck.onclick = () => { deckSession++; showReview(reviewDeck); status("study-status", ""); };
  addCard.onclick = () => appendCard();
  importCards.onclick = () => {
    try {
      const value = JSON.parse($("study-json").value);
      if (!Array.isArray(value) || !value.length || value.length > 200 || value.some(card => !card || typeof card !== "object" || Array.isArray(card) || Object.keys(card).some(key=>!["front","back","source"].includes(key)) || typeof card.front !== "string" || typeof card.back !== "string" || !card.front.trim() || !card.back.trim() || (card.source != null && typeof card.source !== "string") || card.front.length > 1500 || card.back.length > 3000 || (card.source || "").length > 500)) throw Error("Invalid cards");
      cardEditors.replaceChildren(); value.forEach(appendCard); status("study-status", "Imported into the editor. Review each card, then save the deck.");
    } catch (_) { status("study-status", "Use a JSON array of 1–200 cards with front and back text and an optional source. Keep each question under 1,500 and each answer under 3,000 characters."); }
  };
  function deckData() {
    const cards = [...cardEditors.children].map(item => Object.fromEntries([...item.querySelectorAll("[data-card-field]")].map(input => [input.dataset.cardField,input.value])));
    return {title:$("study-name").value,description:$("study-description").value,cards};
  }
  saveDeck.onclick = async () => {
    const generation = accountGeneration, request = deckSession, editing = deckEdit, data = deckData(); status("study-status", "Saving…");
    const result = await action(() => api().save_study_deck(data, editing?.id || null, editing?.revision ?? null));
    if (valid(generation, request, deckSession, study.node)) {
      if (result?.id && JSON.stringify(deckData()) === JSON.stringify(data)) { showReview(result); status("study-status", "Saved. Recall the answer before revealing it."); }
      else if (result?.id) { deckEdit = {id:result.id,revision:result.revision}; reviewDeck = result; status("study-status", "Earlier cards were saved. Your newer edits remain in the editor; save them when ready."); paint(); }
      else status("study-status", uiError || "Could not save this deck.");
    }
  };
  studyDelete.onclick = async () => {
    if (!reviewDeck) return; const generation = accountGeneration, request = deckSession, currentDeck = reviewDeck;
    const result = await action(() => api().delete_study_deck(currentDeck.id, currentDeck.revision));
    if (result && valid(generation, request, deckSession, study.node)) { showReview(null); status("study-status", "Deck deleted."); }
  };
  reveal.onclick = () => { if (!reviewCard) return; revealed = true; back.hidden = false; cardSource.hidden = !reviewCard.source; gradeRow.hidden = false; reveal.hidden = true; };
  for (const [grade,text] of [["again","Again · 10 min"],["hard","Hard"],["good","Good"],["easy","Easy"]]) {
    const item = button("study-grade-" + grade, text); gradeRow.append(item);
    item.onclick = async () => {
      if (!revealed || !reviewDeck || !reviewCard || localBusy || state.busy) return;
      const generation = accountGeneration, request = deckSession, currentDeck = reviewDeck, card = reviewCard; revealed = false;
      const result = await action(() => api().review_study_card(currentDeck.id,currentDeck.revision,card.id,card.progress.revision,grade));
      if (!valid(generation, request, deckSession, study.node)) return;
      if (result?.progress) { const loaded = await openDeck(currentDeck.id); if (loaded) status("study-status", "Your grade was saved. Next review: " + new Date(result.progress.due*1000).toLocaleString()); }
      else { revealed = true; status("study-status", uiError || "The card was not graded. Reopen the deck if it changed."); }
    };
  }

  function paintTurn() {
    const selection = selectedProfile(), selected = profiles().find(row => row.id === selection?.id), changed = selection && (!selected || selected.revision !== selection.revision);
    turnNote.textContent = selection ? (changed ? "This assistant changed or was removed. Review and select it again before sending." : (profileOverride ? "Selected revision " : "Default revision ") + selection.revision + ". Recommendations: " + ((selected.recommended_tools || []).map(name=>labels[name] || name).join(", ") || "none") + ". Enable needed tools separately.") : "No assistant selected. Study mode and assistant overrides apply to the next message.";
    const summary = []; if (selection) summary.push((profileOverride ? "" : "Default: ") + selection.title + " · r" + selection.revision); if (studyMode.checked) summary.push("Study mode"); turnStatus.textContent = summary.join(" · ");
    choice.value = profileOverride ? profileSelection?.id || "" : defaultProfile() ? "__default__" : "";
    const saved = defaultState(), activeDefault = defaultProfile();
    defaultNote.textContent = activeDefault ? activeDefault.title + " · revision " + activeDefault.revision + " is used for new messages. Override it in turn options. Editing or deleting this assistant clears the default; background schedules are unchanged." : saved.status === "profile_changed" ? "The default was cleared because its assistant was edited. Review the saved revision and select it again." : saved.status === "profile_removed" ? "The default was cleared because its assistant was deleted." : "No default assistant selected. A saved default applies only to your interactive messages and enables no tools.";
  }
  function clearOwner() {
    profileSelection = profileEdit = deckEdit = reviewDeck = reviewCard = null; templates = []; toolNames = []; revealed = profileUnsaved = false; profileSignature = deckSignature = "";
    profileOverride = false; defaultNote.textContent = "";
    assistantSession++; deckSession++; suggestionSession++; studyMode.checked = false;
    for (const node of [assistant.node,study.node,suggestions.node]) { if (node.open) node.close(); for (const input of node.querySelectorAll("input,textarea")) { input.value = ""; input.checked = false; } }
    templateChoice.replaceChildren(); toolChoices.replaceChildren(); assistantList.replaceChildren(); studyList.replaceChildren(); cardEditors.replaceChildren(); suggestionList.replaceChildren(); suggestionNote.textContent = "";
    for (const id of ["assistant-status","study-status","study-title","study-info","study-front","study-back","study-source"]) status(id, "");
    deckEditor.hidden = true; review.hidden = false; back.hidden = cardSource.hidden = gradeRow.hidden = true;
  }
  function paint() {
    if (identity !== scope()) { identity = scope(); clearOwner(); }
    const busy = !state.connected || localBusy || state.busy;
    for (const item of [assistantOpen,studyOpen,suggestOpen,choice,studyMode,profileSave,profileDelete,studyNew,studyEditButton,studyDelete,saveDeck]) item.disabled = busy;
    profileDelete.disabled ||= !profileEdit; profileUse.disabled = profileDefault.disabled = busy || !profileEdit || profileUnsaved;
    defaultClear.disabled = busy || !defaultState().selection;
    studyEditButton.disabled ||= !reviewDeck; studyDelete.disabled ||= !reviewDeck;
    for (const item of gradeRow.querySelectorAll("button")) item.disabled = busy;
    const nextProfiles = JSON.stringify([profiles(), defaultState()]);
    if (nextProfiles !== profileSignature) {
      profileSignature = nextProfiles; choice.replaceChildren(new Option("No assistant", "")); assistantList.replaceChildren();
      const savedDefault = defaultProfile();
      if (savedDefault) choice.add(new Option("Use default: " + savedDefault.title + " · r" + savedDefault.revision, "__default__"));
      for (const row of profiles()) {
        choice.add(new Option(row.title + " · r" + row.revision, row.id));
        const item = button("", row.title + " · r" + row.revision); item.removeAttribute("id"); item.dataset.assistantId = row.id; item.title = row.description;
        item.onclick = async () => { const generation = accountGeneration, request = ++assistantSession, draft = JSON.stringify(profileData()); const value = await readAction(() => api().get_assistant(row.id)); if (value?.id && valid(generation, request, assistantSession, assistant.node) && JSON.stringify(profileData()) === draft) fillProfile(value); }; assistantList.append(item);
      }
      if (profileSelection && !profiles().some(row=>row.id===profileSelection.id)) choice.add(new Option(profileSelection.title + " · unavailable",profileSelection.id));
      if (!profiles().length) assistantList.append(el("p", "note", "Create your first assistant or start from a template."));
    }
    const nextDecks = JSON.stringify(decks());
    if (nextDecks !== deckSignature) {
      deckSignature = nextDecks; studyList.replaceChildren();
      for (const row of decks()) { const item = button("", row.title + " · " + row.due + " due"); item.removeAttribute("id"); item.dataset.deckId = row.id; item.onclick = () => openDeck(row.id); studyList.append(item); }
      if (!decks().length) studyList.append(el("p", "note", "No decks yet. Add your own questions and answers or import reviewed cards."));
    }
    paintTurn();
  }
  document.addEventListener("april:state", paint); paint();
})();
