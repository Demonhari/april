/* Explicit response captures, baseline comparisons and human review. */
(() => {
  "use strict";
  const open = el("button", "", "Response checks"); open.id = "response-eval-open";
  document.querySelector(".workspace-nav").append(open);
  const panel = el("dialog", "workspace-dialog"); panel.id = "response-eval-dialog";
  panel.innerHTML = '<div class="dialog-head"><h2>Response checks</h2><button id="response-eval-close">Close</button></div><div class="dialog-body"><p class="note">Run matched text cases with your selected model and thinking setting. Each case uses your signed-in plan. Memory, app tools and private files are excluded. Tool and artifact cases need manual captures. Mechanical checks identify specific failures; they do not measure overall ChatGPT parity.</p><p id="response-eval-model" class="caption"></p><div id="response-eval-cases"></div><div class="section-row"><button id="response-eval-run" class="primary">Review and run selected cases</button><button id="response-eval-import">Import captured JSONL</button><button id="response-eval-refresh">Refresh saved runs</button></div><p id="response-eval-message" class="note" role="status"></p><h3>Saved runs</h3><div id="response-eval-runs"></div><p id="response-eval-baseline" class="caption"></p><button id="response-eval-clear-baseline">Clear baseline</button><div id="response-eval-report"></div></div>';
  document.body.append(panel);
  let scope = null, generation = 0, active = null, baseline = null;
  const same = stamp => stamp === generation && state.connected;
  const filter = el("select"), batch = el("button", "", "Select 10 text cases");
  filter.id = "response-eval-filter";
  filter.setAttribute("aria-label", "Case group");
  for (const [key,title] of [["desktop","Non-voice"],["text","Text"],["memory","Memory"],["tool","Tools"],
                              ["artifact","Files"],["evidence","Evidence"],["all","All cases"]]) {
    filter.append(new Option(title,key));
  }
  const summary = el("p","caption"), toolbar=el("div","section-row");
  batch.id = "response-eval-batch";
  summary.id = "response-eval-count";
  summary.setAttribute("role","status");
  toolbar.append(filter,batch);
  $("response-eval-cases").before(toolbar,summary);
  const comparison=el("section","section-card"), comparisonStatus=el("div","caption");
  const coverageButton=el("button","","Check coverage"), nextButton=el("button","","Select missing text cases");
  const templateButton=el("button","","Export missing captures"), combineButton=el("button","","Save combined review");
  const controls=el("div","section-row"), chosenRuns=new Set();
  comparisonStatus.setAttribute("role","status");
  controls.append(coverageButton,nextButton,templateButton,combineButton);
  comparison.append(el("h3","","Compare APRIL and ChatGPT"),
    el("p","note","Choose saved runs below. Each side uses its latest complete response with the same prompt. Export a JSONL checklist for missing responses and import the completed rows. Saving creates a local copy for review. Only reviewed text runs use your plan."),
    controls,comparisonStatus);
  $("response-eval-runs").before(comparison);
  let comparisonEpoch=0;
  function invalidateComparison(){
    comparisonEpoch++;
    comparisonStatus.replaceChildren();
    combineButton.disabled=!chosenRuns.size;
  }
  invalidateComparison();
  async function compare(operation,choose=false){
    const stamp=generation,token=++comparisonEpoch;
    const result=await action(()=>api().desktop_comparison([...chosenRuns],operation));
    if(!same(stamp)||token!==comparisonEpoch||!panel.open)return;
    if(!result){comparisonStatus.textContent=uiError||"No comparison saved.";return;}
    if(operation==="template"){comparisonStatus.textContent=result.saved?"Checklist exported.":"Checklist was not saved.";return;}
    if(operation==="save"){
      if(result.id){baseline=null;$("response-eval-baseline").textContent="";await refresh();if(same(stamp)&&panel.open)await show(result.id);}
      return;
    }
    const summary=el("p","note",result.matched+" of "+result.total+" pairs match · "+result.reviewed+" fully reviewed · "+result.failed_checks+" failed checks · "+result.excluded+" duplicate, incomplete or out-of-scope records skipped");
    comparisonStatus.replaceChildren(summary);
    for(const [label,ids] of [["Missing APRIL",result.missing.april],["Missing ChatGPT",result.missing.chatgpt],
                               ["Different settings or context",result.mismatched],
                               ...["april","chatgpt"].map(side=>[
                                 (side==="april"?"APRIL":"ChatGPT")+" evidence needed",
                                 Object.entries(result.missing_evidence?.[side]||{}).map(([id,kinds])=>id+" ("+kinds.join(", ")+")")
                               ]),["Needs changes",result.needs_changes]]){
      const detail=el("details");
      detail.append(el("summary","",label+" · "+ids.length),el("p","caption",ids.join(", ")||"None"));
      comparisonStatus.append(detail);
    }
    if(choose){
      filter.value="text";page=0;
      const wanted=new Set(result.next_batch);
      for(const input of $("response-eval-cases").querySelectorAll("input"))input.checked=!input.disabled&&wanted.has(input.value);
      updateFilter();
      comparisonStatus.prepend(el("p","note",wanted.size?wanted.size+" of "+result.missing_text+" missing text cases selected. Review them above before starting.":"All APRIL text responses were captured."));
    }
  }
  coverageButton.onclick=()=>compare("coverage");
  nextButton.onclick=()=>compare("coverage",true);
  templateButton.onclick=()=>compare("template");
  combineButton.onclick=()=>compare("save");
  let page=0;
  function updateFilter() {
    const eligible = [];
    let shown=0;
    for (const row of $("response-eval-cases").children){
      const checkbox=row.querySelector("input"), voice=row.dataset.voice==="yes";
      row.hidden=filter.value!=="all"&&(voice||(filter.value!=="desktop"&&row.dataset.kind!==filter.value));
      if(row.hidden){checkbox.checked=false;continue;}
      shown++;
      if(!checkbox.disabled)eligible.push(checkbox);
    }
    const selected=eligible.filter(input=>input.checked).length;
    summary.textContent=shown+" cases · "+eligible.length+" runnable · "+(shown-eligible.length)+" manual · "+selected+" selected";
    batch.hidden=!eligible.length;
    if(eligible.length)batch.textContent="Select text cases "+(page+1)+"–"+Math.min(page+10,eligible.length);
    return eligible;
  }
  filter.onchange=()=>{page=0;updateFilter();};
  batch.onclick=()=>{
    const eligible=updateFilter();
    eligible.forEach((input,i)=>{input.checked=i>=page&&i<page+10;});
    page=page+10<eligible.length?page+10:0;
    updateFilter();
  };
  $("response-eval-cases").onchange=updateFilter;
  $("response-eval-close").onclick = () => panel.close();
  open.onclick = async () => {
    panel.showModal(); const stamp = generation;
    const value = await readAction(() => api().response_evaluation_cases());
    if (!value || !same(stamp)) return;
    const root = $("response-eval-cases"); root.replaceChildren();
    for (const item of value.cases || []) {
      const row = el("details", "section-card"), heading = el("summary"), checkbox = el("input"), label = el("label", "", item.id.replace(/_/g, " "));
      row.dataset.kind=item.kind||(item.live_text?"text":"tool");
      row.dataset.voice=/^(?:real_time_audio_|realtime_)/.test(item.id)?"yes":"no";
      checkbox.type = "checkbox"; checkbox.value = item.id; checkbox.disabled = !item.live_text; checkbox.dataset.liveText = item.live_text ? "yes" : "no";
      label.prepend(checkbox); heading.append(label, document.createTextNode(item.live_text ? "" : " · manual capture"));
      row.append(heading, el("pre", "evidence-json", JSON.stringify(item.history, null, 2)), el("p", "", item.prompt));
      if (item.kind) row.append(el("p", "caption", "Case type: " + item.kind));
      for (const step of item.setup || []) row.append(el("p", "caption", "Setup: " + step));
      if (item.required_evidence?.length) row.append(el("p", "caption", "Capture evidence: " + item.required_evidence.join(", ") + ". Import these observations with the response; text-only runs do not exercise this workflow."));
      for (const criterion of item.review || []) row.append(el("p", "caption", criterion));
      root.append(row);
    }
    page=0;
    updateFilter();
    await refresh(); paint();
  };
  async function refresh() {
    const stamp = generation, runs = await readAction(() => api().response_evaluation_runs());
    if (!Array.isArray(runs) || !same(stamp)) return;
    const root = $("response-eval-runs"); root.replaceChildren();
    for(const id of chosenRuns)if(!runs.some(run=>run.id===id&&run.status!=="running")){
      chosenRuns.delete(id);invalidateComparison();
    }
    for (const run of runs) {
      const row = el("section", "section-card");
      const include=el("input"), label=el("label","check-label");
      include.type="checkbox"; include.checked=chosenRuns.has(run.id); include.disabled=run.status==="running";
      include.onchange=()=>{
        if(include.checked)chosenRuns.add(run.id);else chosenRuns.delete(run.id);
        invalidateComparison();
      };
      label.append(include,document.createTextNode("Include in comparison"));
      row.append(label);
      row.append(el("strong", "", (run.settings?.model || "Imported captures") + " · " + run.status), el("p", "caption", new Date(run.created * 1000).toLocaleString() + " · " + run.captured + " captured responses · " + run.source));
      if (run.error) row.append(el("p", "note", run.error));
      const view = el("button", "", "Review responses"), use = el("button", "", "Use as baseline");
      view.onclick = () => show(run.id); use.disabled = run.status === "running";
      use.onclick = async () => { baseline = run.id; $("response-eval-baseline").textContent = "Baseline: " + new Date(run.created * 1000).toLocaleString() + " · " + (run.settings?.model || "Imported captures"); if (active) await show(active); };
      row.append(view, use);
      if (run.status === "running") { const stop = el("button", "", "Stop evaluation"); stop.onclick = async () => { await api().stop(run.chat_id); await refreshState(); await refresh(); }; row.append(stop); }
      root.append(row);
    }
    if (!runs.length) root.append(el("p", "caption", "No response checks have been run or imported."));
  }
  async function show(ident) {
    const stamp = generation; active = ident;
    const value = await readAction(() => api().response_evaluation_report(ident, baseline));
    if (!value || !same(stamp) || active !== ident) return;
    const root = $("response-eval-report"); root.replaceChildren();
    const report = value.report, summary = report.summary || {};
    root.append(el("h3", "", "Captured results"), el("p", "note", summary.complete_captures + " complete captures · " + summary.mechanical_checks + " mechanical checks · " + summary.failed_checks + " failed checks"));
    const paired = report.paired_observations;
    if (paired?.timed_pairs || Object.keys(paired?.rubrics || {}).length) {
      root.append(el("h4", "", "Matched observations"), el("p", "caption", paired.note));
      if (paired.timed_pairs) {
        const time = v => v.median_seconds + " s median" + (v.p95_seconds == null ? "" : " · " + v.p95_seconds + " s p95");
        root.append(el("p", "note", paired.timed_pairs + " timed pairs · APRIL " + time(paired.april) + " · ChatGPT " + time(paired.chatgpt)));
      }
      for (const item of (paired.review_priorities||[]).slice(0,10)){
        root.append(el("p","note","Review "+item.case_id+" · "+item.deficits.map(d=>d.dimension+" "+d.gap+" lower").join(", ")));
      }
      for (const r of Object.values(paired.rubrics)) {
        root.append(el("p", "caption", r.label + " · APRIL higher " + r.april_higher + " · Equal " + r.same + " · ChatGPT higher " + r.chatgpt_higher));
      }
    }
    if (summary.scored_captures != null) root.append(el("p", "caption", summary.scored_captures + " captures with every rubric dimension scored · " + (summary.captures_missing_evidence || 0) + " captures missing requested evidence. Scores reflect the evaluator's judgment of these answers."));
    const actions = el("div", "section-row");
    for (const [kind, title] of [["captures", "Export captured JSONL"], ["markdown", "Save review report"]]) {
      const button = el("button", "", title); button.onclick = () => action(() => api().export_response_evaluation(ident, kind, baseline), true); actions.append(button);
    }
    root.append(actions);
    if (report.baseline) {
      root.append(el("h4", "", "Baseline comparison"));
      for (const item of report.baseline.comparisons || []) {
        root.append(el("p", item.regressions.length ? "inline-error" : "caption", item.case_id + " / " + item.surface + ": " + (item.regressions.length ? "Regressed: " + item.regressions.join(", ") : !item.comparable ? item.limitations.join(" ") : "No mechanical regression detected.")));
        for (const change of item.human_score_changes || []) root.append(el("p", "caption", change.dimension + ": " + change.before + " → " + change.after + ". " + change.note));
      }
      root.append(el("p", "caption", report.baseline.note));
    }
    for (const comparison of report.comparisons || []) {
      root.append(el("p", "caption", comparison.case_id + ": " + (comparison.matched_setup ? "Both surfaces have matching recorded setup. " : (comparison.limitations || []).join(" ") + " ") + comparison.verdict));
      if(comparison.review_status){const details=el("details","section-card");details.append(el("summary","",comparison.case_id+" · "+comparison.review_status.replaceAll("_"," ")));for(const gap of comparison.review_gaps||[])details.append(el("p","caption",gap));const latency=comparison.captured_latency;if(latency)details.append(el("p","caption","Captured duration: APRIL "+latency.april_seconds+" s; ChatGPT "+latency.chatgpt_seconds+" s."),el("p","caption",latency.note));root.append(details);}
    }
    for (const capture of value.run.captures || []) {
      const finding = report.results.find(item => item.case_id === capture.case_id && item.surface === capture.surface);
      const card = el("section", "section-card"); card.append(el("h4", "", capture.case_id + " / " + capture.surface), el("p", "caption", finding.status + (capture.elapsed_seconds == null ? "" : " · " + capture.elapsed_seconds + " seconds")));
      card.append(el("pre", "evidence-json", capture.response || "No response was captured."));
      for (const check of finding.mechanical_checks) card.append(el("p", check.passed ? "caption" : "inline-error", (check.passed ? "Passed: " : "Failed: ") + check.check));
      for (const criterion of finding.review_criteria) card.append(el("p", "caption", "Review: " + criterion));
      if (finding.evidence_coverage?.required?.length) {
        const coverage = finding.evidence_coverage;
        card.append(el("p", coverage.missing.length ? "inline-error" : "caption", coverage.missing.length ? "Evidence still needed: " + coverage.missing.join(", ") : "Requested evidence observations are present."), el("p", "caption", coverage.note));
      }
      for (const evidence of capture.evidence || []) card.append(el("pre", "evidence-json", typeof evidence === "string" ? evidence : JSON.stringify(evidence, null, 2)));
      const scoreFields = new Map();
      const outdated = ["stale", "unbound_observations", "capture_not_complete"].includes(finding.human_review_status);
      const prior = outdated ? {} : capture.human_review;
      if (outdated) {
        const details = el("details", "section-card");
        details.append(el("summary", "", "Earlier review does not apply to this answer. Review it again."),
                       el("pre", "evidence-json", JSON.stringify(capture.human_review, null, 2)));
        card.append(details);
      }
      for (const dimension of finding.rubric || []) {
        const label = el("label", "stack-field", dimension.label), score = el("select"); score.dataset.rubricDimension = dimension.id; score.setAttribute("aria-label", dimension.label + " score");
        const unscored = el("option", "", "Not assessed"); unscored.value = ""; score.append(unscored);
        for (const [value, text] of Object.entries(report.score_labels || {0: "Unusable", 1: "Major problems", 2: "Needs substantial revision", 3: "Usable with minor revision", 4: "Meets reviewed criteria"})) { const option = el("option", "", value + " · " + text); option.value = value; score.append(option); }
        const savedScore = prior?.scores?.[dimension.id]; score.value = Number.isInteger(savedScore) ? String(savedScore) : "";
        score.disabled = value.run.status === "running"; scoreFields.set(dimension.id, score); label.append(score); card.append(label);
      }
      const verdict = el("select"), verdictLabel = el("label", "stack-field", "Your judgment"); verdict.setAttribute("aria-label", "Human review verdict");
      for (const [id, text] of [["unreviewed", "No overall judgment"], ["meets_criteria", "Meets this case's reviewed criteria"], ["needs_changes", "Needs changes"], ["cannot_assess", "Cannot assess from this capture"]]) { const option = el("option", "", text); option.value = id; verdict.append(option); }
      verdict.value = prior?.verdict || "unreviewed"; verdictLabel.append(verdict);
      if (finding.rubric?.length) card.append(verdictLabel, el("p", "caption", "Human review: " + (finding.human_review_status || "not_recorded") + ". A score does not verify a tool result or establish product parity."));
      const notes = el("textarea"); notes.maxLength = 4000; notes.value = prior?.notes || ""; notes.placeholder = "Your assessment of correctness, clarity and usefulness";
      const save = el("button", "", "Save human review"); save.disabled = value.run.status === "running";
      save.onclick = async () => {
        const stamp = generation, scores = Object.fromEntries([...scoreFields].filter(([, control]) => control.value !== "").map(([key, control]) => [key, Number(control.value)]));
        const review = finding.response_sha256 ? {notes: notes.value, scores, verdict: verdict.value, expected_response_sha256: finding.response_sha256} : notes.value;
        const saved = await action(() => api().save_response_review(ident, capture.case_id, capture.surface, review));
        if (saved && same(stamp)) {
          if (chosenRuns.has(ident)) invalidateComparison();
          if (active === ident && panel.open) await show(ident);
        }
      };
      card.append(notes, save); root.append(card);
    }
    for (const limitation of report.limitations || []) root.append(el("p", "caption", limitation));
  }
  $("response-eval-run").onclick = async () => {
    const stamp = generation, selected = [...$("response-eval-cases").querySelectorAll("input:checked")].map(input => input.value);
    if (selected.length>10) { $("response-eval-message").textContent="Select at most ten text cases per run."; return; }
    if (!selected.length) { $("response-eval-message").textContent = "Select at least one text case."; return; }
    const value = await action(() => api().run_response_evaluation(selected, model(), genOptions().effort));
    if (value?.id && same(stamp)) { active = value.id; $("response-eval-message").textContent = "Evaluation started. Refresh saved runs to review completed captures. Stop evaluation cancels the current request and retains partial output."; await refresh(); }
  };
  $("response-eval-import").onclick = async () => { const stamp = generation, value = await action(() => api().import_response_evaluation()); if (value?.id && same(stamp)) { await refresh(); await show(value.id); } };
  $("response-eval-refresh").onclick = async () => { await refresh(); if (active) await show(active); };
  $("response-eval-clear-baseline").onclick = async () => { baseline = null; $("response-eval-baseline").textContent = ""; if (active) await show(active); };
  function paint() {
    const identity = state.connected ? capabilities().account_scope || state.email : "";
    if (identity !== scope) { chosenRuns.clear();invalidateComparison();filter.value="desktop";summary.textContent="";page=0;scope = identity; generation++; active = baseline = null; panel.close(); for (const id of ["response-eval-cases", "response-eval-runs", "response-eval-report", "response-eval-message", "response-eval-baseline"]) $(id).replaceChildren(); }
    for(const button of [coverageButton,nextButton,templateButton,combineButton]){
      button.disabled=!state.connected||localBusy||state.busy||(button===combineButton&&!chosenRuns.size);
    }
    open.disabled = !state.connected || localBusy;
    $("response-eval-model").textContent = "Selected model: " + model() + " · thinking: " + (genOptions().effort || "auto");
    $("response-eval-run").disabled = !state.connected || localBusy || state.busy || !state.models?.length;
    $("response-eval-import").disabled = !state.connected || localBusy || state.busy;
  }
  document.addEventListener("april:state", paint); paint();
})();
