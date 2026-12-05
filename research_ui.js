/* Trusted source/evidence and chart controls. Model data is already validated. */
(() => {
  const style = document.createElement("style");
  style.textContent = `.assistant .body .source-citation{display:inline-flex;align-items:center;justify-content:center;min-width:1.5em;font-size:.78em;font-weight:600;line-height:1.4;padding:0 .25em;margin:0 .1em;border:1px solid var(--line);border-radius:5px;vertical-align:super;text-decoration:none;background:var(--side)}.response-sources>details>summary{cursor:pointer;font-weight:650;padding:4px 0}.source-count{font-weight:400;color:var(--muted);font-size:12px}.source-list{list-style:none;padding:0!important}.source-list>li{padding:12px 0;border-top:1px solid var(--line)}.source-domain{margin:3px 0;overflow-wrap:anywhere}.source-passage{margin:8px 0;padding-left:12px;border-left:2px solid var(--line)}.source-passage p{margin:3px 0}.evidence-comparison>label{display:flex;align-items:center;gap:8px;margin:12px 0}.evidence-comparison select{width:auto;max-width:240px}.evidence-claim{padding:12px 0;border-top:1px solid var(--line)}.evidence-claim[hidden]{display:none}.evidence-claim h4{margin:6px 0}.evidence-status{display:inline-block;padding:3px 7px;border:1px solid var(--line);border-radius:5px;font-size:12px;font-weight:600}.evidence-source{margin-top:10px;padding-left:12px;border-left:2px solid var(--line)}.evidence-source p{margin:4px 0}.evidence-count,.chart-series-status{font-size:12px;color:var(--muted);display:block;margin:8px 0}.response-timeline ol{padding:0!important;list-style:none}.response-timeline li{display:grid;grid-template-columns:minmax(80px,130px) minmax(0,1fr);gap:15px;padding:12px 0;border-top:1px solid var(--line)}.response-timeline li p{margin:6px 0}.timeline-when{font-size:13px;color:var(--muted)}.chart-actions{display:flex;gap:8px;margin:8px 0}.chart-series-controls{display:flex;flex-wrap:wrap;gap:12px;margin:8px 0;padding:8px;border:1px solid var(--line);border-radius:7px}.chart-series-controls legend{font-size:12px;color:var(--muted)}.chart-series-controls label{display:inline-flex;align-items:center;gap:4px;font-size:12px}.chart-series-controls input{width:auto}.data-chart svg g[hidden]{display:none}@media(max-width:600px){.response-timeline li{grid-template-columns:1fr;gap:4px}}`;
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
    for (const [index, section] of [...body.querySelectorAll(".response-sources,.evidence-comparison,.data-chart")].entries()) {
      const key = current + ":" + message.id + ":" + index;
      const saved = edits.get(key) || {};
      if (section.classList.contains("response-sources")) {
        const details = section.querySelector("details");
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
  document.addEventListener("april:state", accountChanged);
})();
