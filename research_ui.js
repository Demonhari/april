/* Trusted source/evidence and chart controls. Model data is already validated. */
(() => {
  const style = document.createElement("style");
  style.textContent = `.assistant .body .source-citation{display:inline-flex;align-items:center;justify-content:center;min-width:1.5em;font-size:.78em;font-weight:600;line-height:1.4;padding:0 .25em;margin:0 .1em;border:1px solid var(--line);border-radius:5px;vertical-align:super;text-decoration:none;background:var(--side)}.response-sources>details>summary{cursor:pointer;font-weight:650;padding:4px 0}.source-count{font-weight:400;color:var(--muted);font-size:12px}.source-list{list-style:none;padding:0!important}.source-list>li{padding:12px 0;border-top:1px solid var(--line)}.source-domain{margin:3px 0;overflow-wrap:anywhere}.source-passage{margin:8px 0;padding-left:12px;border-left:2px solid var(--line)}.source-passage p{margin:3px 0}.evidence-comparison>label{display:flex;align-items:center;gap:8px;margin:12px 0}.evidence-comparison select{width:auto;max-width:240px}.evidence-claim{padding:12px 0;border-top:1px solid var(--line)}.evidence-claim[hidden]{display:none}.evidence-claim h4{margin:6px 0}.evidence-status{display:inline-block;padding:3px 7px;border:1px solid var(--line);border-radius:5px;font-size:12px;font-weight:600}.evidence-source{margin-top:10px;padding-left:12px;border-left:2px solid var(--line)}.evidence-source p{margin:4px 0}.evidence-count,.chart-series-status{font-size:12px;color:var(--muted);display:block;margin:8px 0}.response-timeline ol{padding:0!important;list-style:none}.response-timeline li{display:grid;grid-template-columns:minmax(80px,130px) minmax(0,1fr);gap:15px;padding:12px 0;border-top:1px solid var(--line)}.response-timeline li p{margin:6px 0}.timeline-when{font-size:13px;color:var(--muted)}.chart-actions{display:flex;gap:8px;margin:8px 0}.chart-series-controls{display:flex;flex-wrap:wrap;gap:12px;margin:8px 0;padding:8px;border:1px solid var(--line);border-radius:7px}.chart-series-controls legend{font-size:12px;color:var(--muted)}.chart-series-controls label{display:inline-flex;align-items:center;gap:4px;font-size:12px}.chart-series-controls input{width:auto}.data-chart svg g[hidden]{display:none}@media(max-width:600px){.response-timeline li{grid-template-columns:1fr;gap:4px}}`;
  style.textContent += `.information-card .information-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,240px),1fr));gap:12px;margin-top:14px}.information-grid>article{min-width:0;padding:15px;border:1px solid var(--line);border-radius:10px;background:var(--side)}.information-card h4{margin:0 0 9px;font-size:16px}.information-card p{margin:8px 0}.information-label{display:inline-block;font-size:12px;color:var(--muted);margin:3px 0 8px}.information-value{font-size:26px;font-weight:650;letter-spacing:-.02em}.information-source{margin-top:12px;padding-top:10px;border-top:1px solid var(--line);overflow-wrap:anywhere}.information-source>.caption{display:block;margin-top:5px}.information-freshness.is-stale,.is-stale{font-weight:600;color:var(--muted)}.information-card dl{margin:12px 0}.information-card dl>div{display:flex;justify-content:space-between;gap:14px;padding:7px 0;border-bottom:1px solid var(--line)}.information-card dt{color:var(--muted);font-size:13px;flex:0 1 45%}.information-card dd{margin:0;text-align:right;flex:1;overflow-wrap:anywhere}.information-card .rich-actions{display:flex;flex-wrap:wrap;gap:7px}.information-card button{max-width:100%;overflow-wrap:anywhere}.weather-current{display:flex;align-items:center;gap:18px;margin:10px 0}.weather-current>.information-value{font-size:36px}.information-table{overflow-x:auto;margin:16px 0}.information-table table{border-collapse:collapse;width:100%;font-size:13px}.information-table caption{text-align:left;font-size:12px;color:var(--muted);margin-bottom:8px}.information-table th,.information-table td{padding:9px 10px;text-align:left;border-bottom:1px solid var(--line)}.information-table thead{background:var(--side)}.research-coverage{padding:11px 0;border-block:1px solid var(--line);margin:12px 0}.research-coverage summary{cursor:pointer;font-size:13px;font-weight:600}.research-coverage ul{padding-left:22px!important}.source-date,.evidence-stance,.timeline-status{display:block;margin-top:5px}.evidence-counter{padding:12px;border-left:3px solid var(--line);background:var(--side);margin:10px 0}.evidence-counter p{margin-bottom:0}.timeline-controls{display:flex;align-items:center;gap:8px;margin:12px 0}.timeline-controls select{width:auto;max-width:230px}.timeline-count{display:block;font-size:12px;color:var(--muted);margin:8px 0}.response-timeline li[hidden]{display:none}`;
  document.head.append(style);
  const edits = new Map();
  let scope;
  function accountChanged() {
    const next = state.connected ? (state.capabilities?.account_scope || state.email || "") : null;
    if (scope !== next) { edits.clear(); scope = next; }
  }
  function remember(key, value) {
    if (!edits.has(key) && edits.size >= 300) edits.delete(edits.keys().next().value);
    edits.set(key, value);
  }
  const previous = window.aprilDecorateResponse;
  window.aprilDecorateResponse = (body, message) => {
    if (previous) previous(body, message);
    accountChanged();
    for (const status of body.querySelectorAll(".information-freshness")) {
      const checked = Number(status.dataset.checkedAt), hours = Number(status.dataset.staleHours);
      const stale = Number.isFinite(checked) && Number.isFinite(hours) && Date.now() / 1000 - checked > hours * 3600;
      status.classList.toggle("is-stale", stale);
      status.textContent = stale ? "Older snapshot; check the source for updates." : "Snapshot; not automatically refreshed.";
    }
    for (const [index, section] of [...body.querySelectorAll(".response-sources,.evidence-comparison,.data-chart,.response-timeline,.research-coverage")].entries()) {
      const key = current + ":" + message.id + ":" + index;
      const saved = edits.get(key) || {};
      if (section.classList.contains("response-sources") || section.classList.contains("research-coverage")) {
        const details = section.classList.contains("research-coverage") ? section : section.querySelector("details");
        details.open = saved.open === true;
        const renderedScope = scope;
        details.querySelector("summary").onclick = event => {
          // Native toggle events are queued. A polling repaint can replace
          // this disclosure before that event persists its new state.
          // Summary keyboard activation also clicks, so save the actual
          // state synchronously and leave no detached toggle handler behind.
          event.preventDefault();
          if (!details.isConnected || renderedScope !== scope) return;
          details.open = !details.open;
          remember(key, {open: details.open});
        };
      } else if (section.classList.contains("evidence-comparison")) {
        const select = section.querySelector(".evidence-filter");
        select.value = saved.filter || "all";
        const apply = () => {
          let count = 0;
          for (const claim of section.querySelectorAll(".evidence-claim")) {
            claim.hidden = select.value !== "all" && claim.dataset.evidenceStatus !== select.value;
            if (!claim.hidden) count++;
          }
          section.querySelector(".evidence-count").textContent = count + (count === 1 ? " claim" : " claims");
        };
        select.onchange = () => { remember(key, {filter: select.value}); apply(); };
        apply();
      } else if (section.classList.contains("response-timeline")) {
        const select = section.querySelector(".timeline-filter");
        select.value = saved.filter || "all";
        const apply = () => {
          let count = 0;
          for (const event of section.querySelectorAll("li[data-timeline-status]")) {
            event.hidden = select.value !== "all" && event.dataset.timelineStatus !== select.value;
            if (!event.hidden) count++;
          }
          section.querySelector(".timeline-count").textContent = count + (count === 1 ? " event" : " events");
        };
        select.onchange = () => { remember(key, {filter: select.value}); apply(); };
        apply();
      } else {
        const buttons = [...section.querySelectorAll("[data-chart-toggle]")];
        for (const button of buttons) button.checked = !(saved.hidden || []).includes(button.dataset.chartToggle);
        const apply = () => {
          const hidden = buttons.filter(button => !button.checked).map(button => button.dataset.chartToggle);
          for (const group of section.querySelectorAll("g[data-chart-series]")) {
            const hide = hidden.includes(group.dataset.chartSeries);
            group.toggleAttribute("hidden", hide); group.setAttribute("aria-hidden", String(hide));
          }
          const status = section.querySelector(".chart-series-status");
          if (status) status.textContent = (buttons.length - hidden.length) + " of " + buttons.length + " series shown. Axes stay fixed; the data table includes all series.";
          return hidden;
        };
        for (const button of buttons) button.onchange = () => remember(key, {hidden: apply()});
        apply();
        const copy = section.querySelector(".chart-copy-data");
        if (copy) copy.onclick = () => copyNative(copy.dataset.chartCsv, copy);
      }
    }
  };
  const auditDialog = el("dialog", "workspace-dialog"), auditHead = el("div", "dialog-head"), auditClose = el("button", "", "Close");
  auditDialog.id = "research-audit-dialog"; auditDialog.setAttribute("aria-labelledby", "research-audit-title");
  const auditTitle = el("h2", "", "Saved research evidence"); auditTitle.id = "research-audit-title";
  auditClose.onclick = () => auditDialog.close(); auditHead.append(auditTitle, auditClose);
  const auditBody = el("div", "dialog-body"), auditStatus = el("p", "caption"), auditList = el("div"), auditFilter = el("select");
  auditStatus.id = "research-audit-status"; auditStatus.setAttribute("role", "status"); auditList.id = "research-audit-list"; auditFilter.id = "research-audit-filter";
  for (const [value, label] of [["all", "All claims"], ["conflicting_attributions", "Conflicting evidence"], ["not_supported", "Missing support"], ["challenged", "Contrary evidence"], ["has_supporting_passages", "Supporting passages"]]) {
    const option = el("option", "", label); option.value = value; auditFilter.append(option);
  }
  const filterLabel = el("label", "stack-field", "Show claims"); filterLabel.append(auditFilter);
  const auditPages = el("div", "section-row"), auditNewest = el("button", "", "Newest audits"), auditOlder = el("button", "", "Older audits");
  auditNewest.id = "research-audit-newest"; auditOlder.id = "research-audit-older";
  auditNewest.disabled = auditOlder.disabled = true; auditPages.append(auditNewest, auditOlder);
  auditBody.append(auditStatus, filterLabel, auditList, auditPages); auditDialog.append(auditHead, auditBody); document.body.append(auditDialog);
  const auditOpen = el("button", "", "Research evidence"); auditOpen.id = "research-audit-open";
  document.querySelector(".workspace-nav").append(auditOpen);
  let auditRequest = 0, auditChat = null, auditScope = null, auditNext = null;
  function clearAudit() { auditRequest++; auditNext = null; auditDialog.close(); auditStatus.textContent = ""; auditList.replaceChildren(); auditFilter.value = "all"; auditNewest.disabled = auditOlder.disabled = true; }
  function paintAuditAvailability() {
    accountChanged();
    if (scope !== auditScope || current !== auditChat) { clearAudit(); auditScope = scope; auditChat = current; }
    auditOpen.disabled = !state.connected || !current || localBusy;
  }
  auditFilter.onchange = () => {
    for (const card of auditList.querySelectorAll("[data-audit-status]")) card.hidden = auditFilter.value !== "all" && card.dataset.auditStatus !== auditFilter.value;
  };
  async function loadAudits(before = null) {
    const ownerScope = scope, chat = current, request = ++auditRequest;
    auditList.replaceChildren(); auditNext = null; auditNewest.disabled = auditOlder.disabled = true;
    auditStatus.textContent = "Reading saved audit receipts…";
    const value = await readAction(() => before === null ? api().research_evidence_state(chat) : api().research_evidence_state(chat, before));
    if (request !== auditRequest || scope !== ownerScope || current !== chat || !auditDialog.open) return;
    auditNewest.disabled = before === null && !!value;
    if (!value) { auditStatus.textContent = "Unable to read saved audits. Use Newest audits to try again."; return; }
    auditNext = Number.isSafeInteger(value.next_before) && value.next_before > 0 ? value.next_before : null;
    auditOlder.disabled = auditNext === null;
    auditStatus.textContent = (before === null ? "Newest page. " : "Older page. ") + (value.note || "Saved source evidence only.");
    for (const audit of value.audits || []) {
      const section = el("section", "section-card"), report = audit.report || {}, coverage = report.coverage || {};
      section.append(el("h3", "", "Audit from " + new Date(audit.recorded_at * 1000).toLocaleString()), el("p", "caption", "Run status: " + audit.run_status + ". Evidence can be useful even when the run did not complete."),
        el("p", "caption", (coverage.receipts_examined || 0) + " / " + (coverage.receipts_total || 0) + " receipts examined · " + (coverage.passages || 0) + " catalog passages. " + (coverage.complete ? "The bounded receipt catalog fit." : "Some receipts or passages were outside the catalog budget.")));
      if (coverage.additional_passages_resolved) section.append(el("p", "caption", coverage.additional_passages_resolved + " additional passages from " + coverage.additional_receipts_resolved + " receipts were read directly using their saved source identifiers."));
      for (const claim of report.claims || []) {
        const card = el("section", "section-card"); card.dataset.auditStatus = claim.status;
        card.append(el("h4", "", claim.claim), el("p", "note", String(claim.status || "unavailable").replaceAll("_", " ")), el("p", "caption", claim.interpretation || "Claim interpretation is a model judgment."));
        const observations = claim.source_observations;
        if (observations) {
          card.append(el("p", "caption", observations.distinct_receipts + " saved receipts · " + observations.distinct_source_urls + " source URLs · " + observations.passages_with_reported_publication_or_update_date + " passages with reported publication/update dates. These counts do not establish authority or independence."));
          for(const pair of observations.overlapping_passages||[])card.append(el("p","note","Overlapping quotations · "+pair.join(" and ")));
          if(observations.supporting_hostnames?.length)card.append(el("p","caption","Supporting hosts · "+observations.supporting_hostnames.join(", ")));
          for (const repeated of observations.repeated_source_urls || []) card.append(el("p", "caption", "Repeated source across " + repeated.receipt_ids.length + " receipts: " + repeated.url));
        }
        for (const passage of claim.passages || []) {
          const detail = el("details"), label = el("summary", "", passage.stance + " · receipt " + passage.evidence_id + " · " + passage.tool);
          detail.append(label, el("blockquote", "source-passage", passage.quote), el("p", "caption", passage.path + " · " + String(passage.coverage || "unavailable").replaceAll("_", " ")),
            el("p", passage.source_receipt_current ? "caption" : "inline-error", passage.source_receipt_current ? "The saved source receipt still matches this audit." : "The original receipt is missing or changed. Recheck this passage before relying on it."));
          for (const date of passage.source_dates || []) detail.append(el("p", "caption", "Source-reported " + String(date.kind).replaceAll("_", " ") + " (" + date.field + "): " + String(date.value) + ". Date not independently verified."));
          for (const url of passage.urls || []) {
            const link = el("button", "", "Open source: " + url); link.onclick = () => { if (scope === ownerScope && current === chat) readAction(() => api().open_link(url)); }; detail.append(link);
          }
          card.append(detail);
        }
        for (const gap of claim.missing_evidence || []) card.append(el("p", "caption", "Still needed: " + gap));
        section.append(card);
      }
      auditList.append(section);
    }
    if (!(value.audits || []).length) auditList.append(el("p", "note", auditNext !== null || before !== null ? "No displayable audits on this page. Other saved pages may be available." : "No research claim audit has been saved in this conversation. In Work or Research mode, ask APRIL to compare source passages and audit the claims. This view does not start that work."));
    auditFilter.onchange();
  }
  auditOpen.onclick = () => {
    paintAuditAvailability(); auditFilter.value = "all";
    auditDialog.showModal(); loadAudits();
  };
  auditNewest.onclick = () => loadAudits();
  auditOlder.onclick = () => { if (auditNext !== null) loadAudits(auditNext); };
  auditDialog.addEventListener("close", () => { auditRequest++; auditNext = null; });
  document.addEventListener("april:state", paintAuditAvailability);
  paintAuditAvailability();
})();
