/* Trusted local responsibilities, evidence reviews and checkpointed work. */
(() => {
  "use strict";
  function panel(id, title, html) {
    const dialog = el("dialog", "workspace-dialog"), head = el("div", "dialog-head"), close = el("button", "", "Close");
    dialog.id = id; const heading = el("h2", "", title); heading.id = id + "-title";
    dialog.setAttribute("aria-labelledby", heading.id); close.onclick = () => dialog.close();
    head.append(heading, close); const body = el("div", "dialog-body"); body.innerHTML = html;
    dialog.append(head, body); document.body.append(dialog); return dialog;
  }
  const dialog = panel("responsibilities-dialog", "Responsibilities", `
    <p class="note">Keep an ongoing objective linked to saved work and scheduled evidence. Reviews and next actions persist across restarts.</p>
    <div class="section-row"><button id="responsibilities-refresh">Refresh saved evidence</button><button id="responsibility-new">New responsibility</button><button id="responsibility-work">Open work items</button><button id="responsibility-schedules">Open schedules</button></div>
    <p id="responsibility-status" class="caption" role="status"></p><section id="responsibility-brief" class="section-card" aria-label="Attention brief"></section><div id="responsibilities-list"></div>
    <section id="responsibility-editor" class="section-card" hidden><h3 id="responsibility-editor-title">New responsibility</h3>
      <label class="stack-field">Title<input id="responsibility-title" maxlength="160"></label>
      <label class="stack-field">Ongoing objective<textarea id="responsibility-objective" maxlength="4000" rows="4"></textarea></label>
      <label class="stack-field">Review every (hours)<input id="responsibility-cadence" type="number" min="1" max="8784" step="1" value="24"></label>
      <div class="field-grid"><label class="stack-field">Linked work (up to ten)<select id="responsibility-work-links" multiple size="5" aria-label="Linked work items"></select></label>
      <label class="stack-field">Linked schedules (up to ten)<select id="responsibility-schedule-links" multiple size="5" aria-label="Linked schedules"></select></label></div>
      <p class="caption">Linking does not create a schedule or grant access. Configure recurring checks separately in Schedules.</p>
      <div class="section-row"><button id="responsibility-save" class="primary">Save responsibility</button><button id="responsibility-cancel">Cancel edit</button></div>
    </section>`);
  const preview = panel("responsibility-action-dialog", "Review next action", `
    <p id="responsibility-action-note" class="note"></p><pre id="responsibility-action-prompt" class="evidence-json" style="white-space:pre-wrap;max-height:50vh;overflow:auto;user-select:text"></pre>
    <p class="caption">This queues a saved work item. Start it from Work items with your chosen model, apps and tools. Nothing runs merely by preparing or queuing it.</p>
    <button id="responsibility-action-queue" class="primary">Queue this next action</button>`);
  const activity = panel("responsibility-activity-dialog", "Responsibility activity", '<p id="responsibility-activity-note" class="note"></p><div id="responsibility-activity-list"></div>');
  const open = el("button", "", "Responsibilities"); open.id = "responsibilities-open";
  document.querySelector(".workspace-nav").append(open);
  let identity = null, generation = 0, request = 0, data = null, editing = null, pending = null;
  const currentScope = () => state.connected && !state.private_chat ? capabilities().account_scope || state.email : null;
  const valid = token => token === generation && !!currentScope();
  const goWork = () => { dialog.close(); preview.close(); $("work-board").click(); };
  function clear() {
    generation++; request++; data = editing = pending = null;
    dialog.close(); preview.close(); activity.close();
    $("responsibilities-list").replaceChildren(); $("responsibility-brief").replaceChildren(); $("responsibility-activity-list").replaceChildren();
    for (const id of ["responsibility-status", "responsibility-action-note", "responsibility-action-prompt", "responsibility-activity-note"]) $(id).textContent = "";
    $("responsibility-title").value = $("responsibility-objective").value = "";
    $("responsibility-work-links").replaceChildren(); $("responsibility-schedule-links").replaceChildren();
    $("responsibility-editor").hidden = true;
  }
  function paintAvailability() {
    const who = currentScope(); if (who !== identity) { identity = who; clear(); }
    const busy = localBusy || !currentScope(), due = capabilities().responsibilities?.due || 0;
    open.textContent = "Responsibilities" + (due ? " (" + due + " due)" : ""); open.disabled = busy;
    for (const id of ["responsibilities-refresh", "responsibility-new", "responsibility-save", "responsibility-work", "responsibility-schedules"]) $(id).disabled = busy;
    $("responsibility-action-queue").disabled = busy || !pending;
    for (const button of $("responsibilities-list").querySelectorAll("button")) button.disabled = busy || button.dataset.unavailable === "true";
  }
  async function refresh() {
    const token = generation, serial = ++request;
    const value = await readAction(() => api().personal_agent_state());
    if (!value || !valid(token) || serial !== request) return;
    data = value; render();
  }
  function render() {
    const root = $("responsibilities-list"); root.replaceChildren();
    $("responsibility-status").textContent = `${data.attention || 0} need attention · ${(data.items || []).length} responsibilities. ${data.note || ""}`;
    const brief = $("responsibility-brief"); brief.replaceChildren(el("h3", "", "Attention brief"));
    const labels = {blocked: "need attention in linked work or schedules", awaiting_review: "waiting for work review", changed: "with changed evidence", ready: "with work ready to start", due: "due for a review", paused: "paused"};
    for (const [kind, count] of Object.entries(data.brief?.counts || {})) if (count) brief.append(el("p", "caption", count + " " + (labels[kind] || kind)));
    if (!data.attention) brief.append(el("p", "caption", "No active responsibility currently needs review from saved evidence."));
    brief.append(el("p", "caption", data.brief?.note || "Inspect saved evidence before preparing a next action."));
    for (const row of data.items || []) {
      const card = el("section", "section-card"), head = el("div", "section-row");
      head.append(el("strong", "grow", row.title), el("span", "pill", row.state)); card.append(head, el("p", "note", row.objective));
      card.append(el("p", "caption", "Next review: " + new Date(row.next_review * 1000).toLocaleString() + " · revision " + row.revision));
      if (row.attention_reason) card.append(el("p", "note", row.attention_reason));
      if (row.changes) {
        const changes = el("details"), summary = el("summary", "", "Changes since your last review" + (row.changes.available ? " (" + (row.changes.total || 0) + ")" : ""));
        changes.append(summary, el("p", "caption", row.changes.note || ""));
        for (const change of row.changes.items || []) {
          const item = el("section", "section-card");
          item.append(el("strong", "", change.title + " · " + change.field.replaceAll("_", " ")), el("p", "caption", "Before: " + change.before), el("p", "note", "Now: " + change.after));
          changes.append(item);
        }
        if (row.changes.truncated) changes.append(el("p", "caption", "Only the bounded comparison is shown. Open linked results for the remaining evidence."));
        card.append(changes);
      }
      for (const suggestion of row.suggestions || []) card.append(el("p", "caption", suggestion.label + " — " + suggestion.reason));
      if (row.latest_action) card.append(el("p", "caption", "Latest next action: " + (row.latest_action.status || "removed") + ". Its exact checkpoint is saved in activity."));
      for (const check of row.monitors || []) {
        const health = el("div", "responsibility-check"), controls = el("div", "section-row");
        health.append(el("strong", "", "Read-only check · " + check.state), el("p", "caption", check.model + " · apps: " + ((check.providers || []).join(", ") || "none") + (check.web ? " · web enabled" : "") + (check.enabled ? " · next due " + new Date(check.next_due * 1000).toLocaleString() : " · paused")));
        health.append(el("p", check.scope_current ? "caption" : "note", check.scope_note));
        if (check.last_error) health.append(el("p", "note", check.last_error));
        const toggle = el("button", "", check.enabled ? "Pause read-only check" : "Review and resume check");
        toggle.dataset.unavailable = String(check.state === "running" || !check.enabled && !check.scope_current);
        toggle.onclick = async () => { const token = generation; const value = await action(() => api().set_responsibility_monitor(check.id, check.control_digest, !check.enabled), true); if (value && valid(token)) await refresh(); };
        controls.append(toggle);
        if (check.chat_id) { const result = el("button", "", "Open check result"); result.onclick = () => { dialog.close(); select(check.chat_id); }; controls.append(result); }
        health.append(controls);
        if (check.enabled && check.scope_current) {
          const ruleBox = el("details");
          const rule = check.rule;
          const gmail = (check.providers || []).includes("gmail");
          const mailStatus = rule?.event === "gmail" ? (rule.baseline_ready ? " · Gmail inbox" : " · Gmail baseline pending") : "";
          ruleBox.append(el("summary", "", rule ? "Follow-up rule · " + rule.effect + mailStatus + " · " + rule.remaining + " left" : "Add a follow-up rule"));
          const trigger = check.notify_mode === "match" ? "When this text first appears in structured results: " + check.match_text
            : check.notify_mode === "change" ? "When structured evidence changes after the first check" : "";
          const condition = el("p", "caption", trigger || "Select change or match under Notification rule in Schedules.");
          ruleBox.append(condition);
          if (trigger) {
            const source = el("select");
            if (gmail) {
              source.setAttribute("aria-label", "Follow-up trigger");
              source.add(new Option("Use the schedule notification rule", "evidence"));
              source.add(new Option("Only when new Gmail inbox messages arrive", "gmail"));
              source.value = rule?.event || "evidence";
              source.onchange = () => {
                condition.textContent = source.value === "gmail"
                  ? "On approval the next poll skips existing messages. Each later poll runs the check once per new batch. Removing the rule restores ordinary scheduled runs."
                  : trigger;
              };
              source.onchange();
              condition.before(source);
            }
            const effect = el("select"), limit = el("input"), instruction = el("textarea");
            effect.setAttribute("aria-label", "Follow-up action");
            effect.add(new Option("Pause and notify me", "pause"));
            effect.add(new Option("Queue a work item for review, then pause", "review"));
            effect.add(new Option("Analyze the report without tools", "analyze"));
            if (check.web || check.providers?.length) {
              effect.add(new Option("Investigate, verify and prepare next steps", "investigate"));
            }
            effect.value = rule?.effect || "pause";
            instruction.maxLength = 1500; instruction.rows = 3; instruction.value = rule?.instruction || "";
            instruction.placeholder = "What should happen when the condition is met?";
            instruction.setAttribute("aria-label", "Follow-up instruction");
            limit.type = "number"; limit.min = "1"; limit.max = "20"; limit.value = String(rule?.remaining || 1);
            const count = el("label", "stack-field", "Additional requests before pausing (1–20)");
            count.append(limit);
            const helper = el("p", "caption");
            const repeat = () => ["analyze", "investigate"].includes(effect.value);
            effect.onchange = () => {
              instruction.hidden = effect.value === "pause";
              count.hidden = !repeat();
              count.firstChild.textContent = effect.value === "investigate" ? "Triggers before pausing (1–20)" : "Additional requests before pausing (1–20)";
              helper.textContent = effect.value === "investigate"
                ? "Each trigger allows two more passes with the same read-only apps and web setting, up to 12 extra model rounds total. No external changes."
                : effect.value === "analyze" ? "Analysis uses one extra text-only model request per trigger." : "";
            };
            effect.onchange();
            ruleBox.append(effect, instruction, count, helper, el("p", "caption", "Pausing, reviewing or changing the responsibility or notification rule clears this permission."));
            const status = el("p", "note");
            async function saveRule(spec) {
              const token = generation;
              const saved = await action(() => api().set_responsibility_rule(check.id, check.control_digest, spec), true);
              if (!valid(token)) return;
              if (saved) await refresh();
              else status.textContent = uiError || "Rule unchanged.";
            }
            const apply = el("button", "", "Review rule");
            apply.dataset.unavailable = String(check.state === "running");
            apply.onclick = () => saveRule({effect: effect.value, instruction: effect.value === "pause" ? "" : instruction.value,
              limit: repeat() ? limit.valueAsNumber : 1, ...(source.value === "gmail" ? {event: "gmail"} : {})});
            ruleBox.append(apply);
            if (rule) {
              const revoke = el("button", "", "Remove follow-up rule");
              revoke.dataset.unavailable = apply.dataset.unavailable;
              revoke.onclick = () => saveRule(null); ruleBox.append(revoke);
            }
            ruleBox.append(status);
          }
          health.append(ruleBox);
        }
        card.append(health);
      }
      const controls = el("div", "section-row"), next = el("button", "", "Prepare next action"), review = el("button", "", "Record review"), timeline = el("button", "", "Activity"), edit = el("button", "", "Edit"), toggle = el("button", "", row.state === "active" ? "Pause" : "Resume"), remove = el("button", "", "Remove");
      const note = el("textarea"); note.maxLength = 2000; note.rows = 2; note.placeholder = "Optional review note"; note.setAttribute("aria-label", "Review note for " + row.title);
      next.dataset.unavailable = review.dataset.unavailable = String(row.state !== "active");
      next.onclick = async () => {
        const token = generation; const value = await readAction(() => api().prepare_responsibility_action(row.id, row.revision, row.review_digest));
        if (!value || !valid(token)) return; pending = value;
        $("responsibility-action-note").textContent = value.title + " · source " + value.evidence_digest + ". " + value.note;
        $("responsibility-action-prompt").textContent = value.prompt; preview.showModal(); paintAvailability();
      };
      review.onclick = async () => { const token = generation; const value = await action(() => api().review_responsibility(row.id, row.revision, row.review_digest, note.value), true); if (value && valid(token)) await refresh(); };
      timeline.onclick = async () => {
        const token = generation; const value = await readAction(() => api().responsibility_activity(row.id));
        if (!value || !valid(token)) return; $("responsibility-activity-note").textContent = value.title + ". " + value.note;
        const list = $("responsibility-activity-list"); list.replaceChildren();
        for (const entry of Array.isArray(value.events) ? value.events : []) {
          const item = el("section", "section-card"); item.append(el("strong", "", entry.label), el("p", "note", entry.detail), el("p", "caption", entry.kind + " · " + new Date(entry.created * 1000).toLocaleString()));
          if (entry.evidence_digest) item.append(el("p", "caption", "Evidence " + entry.evidence_digest));
          if (entry.chat_id) { const result = el("button", "", "Open result"); result.onclick = () => { activity.close(); dialog.close(); select(entry.chat_id); }; item.append(result); }
          list.append(item);
        }
        if (!list.childElementCount) list.append(el("p", "caption", "No saved linked activity yet.")); activity.showModal();
      };
      edit.onclick = () => editRow(row);
      toggle.onclick = async () => { const token = generation; const value = await action(() => api().change_responsibility(row.id, row.revision, row.state !== "active"), true); if (value && valid(token)) await refresh(); };
      remove.onclick = async () => { const token = generation; const value = await action(() => api().remove_responsibility(row.id, row.revision), true); if (value && valid(token)) await refresh(); };
      const monitor = el("button", "", "Schedule read-only check"); monitor.dataset.unavailable = String(row.state !== "active");
      monitor.onclick = () => document.dispatchEvent(new CustomEvent("april:responsibility-monitor", {detail: row}));
      const autoQueue = el("button", "", row.auto_queue?.enabled ? "Stop preparing follow-ups" : "Prepare follow-ups automatically");
      autoQueue.dataset.unavailable = String(row.state !== "active" && !row.auto_queue?.enabled);
      autoQueue.onclick = async () => {
        const token = generation;
        const value = await action(() => api().set_responsibility_auto_queue(row.id, row.revision, row.review_digest, !row.auto_queue?.enabled), true);
        if (value && valid(token)) await refresh();
      };
      if (row.auto_queue?.enabled) card.append(el("p", "caption", "Local follow-up preparation enabled. Next check: " + new Date(row.auto_queue.next_check * 1000).toLocaleString() + (row.run_next?". Automatic runs enabled.":". Starting work needs approval.")));
      else if (row.auto_queue?.needs_review) card.append(el("p", "caption", "Follow-up preparation paused after a responsibility change. Review and enable again if needed."));
      if (row.auto_queue?.blocked_by_unresolved_action) card.append(el("p", "note", "A previously prepared action is unresolved or removed. Finish it or record a new responsibility review before preparing another."));
      controls.append(next, autoQueue, monitor, review, timeline, edit, toggle, remove);
      if(row.state==="active"){
        const timer=row.timed_checks, cadence=el("select"), limit=el("input");
        cadence.setAttribute("aria-label","Check-in frequency");
        for(const minutes of [15,60,240,1440])cadence.add(new Option("Every "+minutes+" minutes",minutes));
        cadence.add(new Option("Adaptive · parallel analysis and synthesis","0"));
        limit.type="number";limit.min="1";limit.max="20";limit.value="1";limit.setAttribute("aria-label","Number of timed checks");
        const button=el("button","",timer?.remaining?"Stop timed checks":"Review timed checks");
        if(timer?.remaining)controls.append(el("span","caption",timer.remaining+" left · "+new Date(timer.due*1000).toLocaleString()));
        else controls.append(cadence,limit);
        button.onclick=async()=>{const stamp=generation;
          if(await action(()=>api().responsibility_timer(row.id,row.revision,row.review_digest,model(),Number(cadence.value),timer?.remaining?0:limit.valueAsNumber),true)&&valid(stamp))await refresh();};
        controls.append(button);
        if(timer?.phase)controls.append(el("span","caption","Adaptive · "+timer.phase));
        if(timer?.team?.length===2)for(const [i,id] of timer.team.entries()){
          const open=el("button","","Perspective "+(i+1));open.onclick=()=>{dialog.close();select(id);};controls.append(open);
        }
        if(timer?.last){const see=el("button","","Open check-in");see.onclick=()=>{dialog.close();select(timer.last);};controls.append(see);}
      }
      if(row.auto_queue?.enabled){
        const count=el("input");count.type="number";count.min="1";count.max="20";count.value=String(row.runs_remaining||1);
        count.disabled=row.run_next;count.setAttribute("aria-label","Maximum automatic follow-ups");
        const once=el("button","",row.run_next?"Cancel automatic runs":"Approve follow-up runs");
        once.onclick=async()=>{const stamp=generation;
          if(await action(()=>api().authorize_followup(row.id,row.revision,row.review_digest,model(),!row.run_next,count.valueAsNumber))&&valid(stamp))await refresh();};
        controls.append(el("span","caption",row.run_next?"Remaining":"Run limit"),count,once);
      }
      if (row.latest_action?.chat_id) { const result = el("button", "", "Open latest result"); result.onclick = () => { dialog.close(); select(row.latest_action.chat_id); }; controls.append(result); }
      card.append(note, controls); root.append(card);
    }
    if (!root.childElementCount) root.append(el("p", "caption", "Add an ongoing objective, choose its evidence and review interval, then prepare the next action when it needs attention."));
    paintAvailability();
  }
  function editRow(row) {
    editing = row ? {id: row.id, revision: row.revision} : null;
    $("responsibility-editor").hidden = false; $("responsibility-editor-title").textContent = row ? "Edit responsibility" : "New responsibility";
    $("responsibility-title").value = row?.title || ""; $("responsibility-objective").value = row?.objective || ""; $("responsibility-cadence").value = (row?.cadence_seconds || 86400) / 3600;
    for (const [id, choices, selected] of [["responsibility-work-links", data?.work_choices || [], row?.work_ids || []], ["responsibility-schedule-links", data?.schedule_choices || [], row?.schedule_ids || []]]) {
      $(id).replaceChildren(); for (const item of choices) { const option = el("option", "", item.title + " · " + (item.status || item.state)); option.value = item.id; option.selected = selected.includes(item.id); $(id).append(option); }
    }
    $("responsibility-title").focus();
  }
  open.onclick = async () => { dialog.showModal(); await refresh(); };
  $("responsibilities-refresh").onclick = refresh; $("responsibility-new").onclick = () => editRow(null);
  $("responsibility-work").onclick = goWork;
  $("responsibility-schedules").onclick = () => { dialog.close(); $("schedules").click(); };
  $("responsibility-cancel").onclick = () => { editing = null; $("responsibility-editor").hidden = true; };
  $("responsibility-save").onclick = async () => {
    const token = generation, spec = {title: $("responsibility-title").value, objective: $("responsibility-objective").value, cadence_seconds: Number($("responsibility-cadence").value) * 3600,
      work_ids: [...$("responsibility-work-links").selectedOptions].map(option => option.value), schedule_ids: [...$("responsibility-schedule-links").selectedOptions].map(option => option.value)};
    const value = await action(() => api().save_responsibility(spec, editing?.id || null, editing?.revision || null), true);
    if (!value || !valid(token)) return; editing = null; $("responsibility-editor").hidden = true; await refresh();
  };
  $("responsibility-action-queue").onclick = async () => {
    if (!pending) return; const token = generation, saved = pending; pending = null; paintAvailability();
    const value = await action(() => api().queue_responsibility_action(saved.responsibility_id, saved.revision, saved.review_digest), true);
    if (!value || !valid(token)) return; preview.close(); await refresh();
    if (valid(token)) $("responsibility-status").textContent = value.note + " Open Work items to continue.";
  };
  document.addEventListener("april:state", paintAvailability); paintAvailability();
  document.addEventListener("april:responsibility-scheduled", refresh);
})();
