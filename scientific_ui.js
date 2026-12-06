/* Fixed local spatial transforms and explicit bounded numeric sensitivity runs. */
(() => {
  "use strict";
  const style = el("style");
  style.textContent = `.spatial-view{width:100%;overflow:hidden;margin:12px 0;background:var(--side);border-radius:8px}.spatial-view svg{display:block;width:100%;height:auto;max-height:440px}.spatial-grid{stroke:currentColor;stroke-width:.7;opacity:.17}.spatial-axis{stroke:currentColor;stroke-width:1.3;opacity:.6}.spatial-edge{stroke:#548491;stroke-width:1.5;opacity:.7}.spatial-point{fill:#2878b5;stroke:var(--side);stroke-width:1.4;cursor:pointer}.spatial-point.selected{stroke:currentColor;stroke-width:3}.spatial-point:focus{outline:none;stroke:currentColor;stroke-width:4}.spatial-label{font-size:12px;fill:currentColor}.spatial-controls,.sweep-controls{display:flex;flex-wrap:wrap;align-items:end;gap:10px;margin:12px 0}.spatial-controls label,.sweep-controls label{display:flex;flex-direction:column;gap:5px}.spatial-controls input[type=range]{width:145px}.spatial-controls select{max-width:250px}.spatial-selection{display:block;white-space:pre-wrap;padding:9px 0;min-height:30px}.sweep-controls input{width:115px}.sweep-result{display:block;margin:10px 0}.sweep-result .chart{max-width:100%}`;
  document.head.append(style);
  const namespace = "http://www.w3.org/2000/svg", colors = ["#2878b5", "#d86717", "#238566", "#9752ac", "#bf425a", "#65722d", "#527a91", "#93633d"];
  const who = () => state.connected ? capabilities().account_scope || state.email : null;
  const views = new Map(); let identity = null;
  function remember(key, value) { if (views.size >= 40 && !views.has(key)) views.delete(views.keys().next().value); views.set(key, value); }
  function svgElement(tag, attributes = {}, text) { const node = document.createElementNS(namespace, tag); for (const [key, value] of Object.entries(attributes)) node.setAttribute(key, String(value)); if (text !== undefined) node.textContent = text; return node; }
  function control(parent, text, node) { const label = el("label", "", text); label.append(node); node.setAttribute("aria-label", text); parent.append(label); return node; }
  function option(select, value, label) { const node = el("option", "", label); node.value = value; select.append(node); }
  function figure(section, spec, isMap, message, index) {
    const controls = section.querySelector(".spatial-controls"), root = section.querySelector(".spatial-view"), selection = section.querySelector(".spatial-selection"), capturedOwner = who(), capturedChat = current;
    const key = [capturedOwner, capturedChat, message.id, isMap ? "map" : "3d", index].join(":"), saved = views.get(key);
    const view = saved?.signature === section.dataset.spec ? {...saved} : {signature: section.dataset.spec, group: "", point: -1, fit: false, yaw: 35, pitch: 25};
    const groups = [...new Set(spec.points.map(point => point.group).filter(Boolean))], filter = control(controls, "Group", el("select"));
    option(filter, "", "All points"); for (const group of groups) option(filter, group, group); filter.value = view.group;
    const picker = control(controls, "Inspect point", el("select"));
    const valid = () => capturedOwner === who() && capturedChat === current && section.isConnected;
    const visible = () => spec.points.map((point, index) => ({point, index})).filter(row => !view.group || row.point.group === view.group);
    const paintSelection = () => {
      selection.replaceChildren(); const point = spec.points[view.point];
      if (!point || view.group && point.group !== view.group) { selection.textContent = "Select a point to inspect its coordinates."; return; }
      selection.append(el("strong", "", point.label || "Point " + (view.point + 1)), el("div", "", isMap ? "Latitude " + point.latitude + " · Longitude " + point.longitude : spec.axes.map((label, i) => label + ": " + point[["x", "y", "z"][i]]).join(" · ")));
      if (point.group) selection.append(el("div", "caption", point.group)); if (point.detail) selection.append(el("p", "", point.detail));
      if (isMap && Number.isFinite(point.latitude) && Math.abs(point.latitude) <= 90 && Number.isFinite(point.longitude) && Math.abs(point.longitude) <= 180) {
        const mapLink = el("button", "external-link", "Open coordinates in OpenStreetMap");
        mapLink.type = "button"; mapLink.disabled = message.status !== "complete";
        mapLink.dataset.externalUrl = "https://www.openstreetmap.org/?mlat=" + encodeURIComponent(point.latitude) + "&mlon=" + encodeURIComponent(point.longitude) + "#map=14/" + encodeURIComponent(point.latitude) + "/" + encodeURIComponent(point.longitude);
        mapLink.title = "Open these supplied coordinates in your browser; this does not verify the location or calculate a route.";
        selection.append(mapLink);
      }
      if (point.source) { const link = el("button", "external-link", point.source.title); link.type = "button"; link.dataset.externalUrl = point.source.url; link.disabled = message.status !== "complete"; selection.append(link); }
    };
    const select = index => { if (!valid()) return; view.point = index; remember(key, {...view}); picker.value = String(index); draw(); };
    const pointNode = (x, y, index) => { const point = spec.points[index], node = svgElement("circle", {cx: x, cy: y, r: view.point === index ? 7 : 5, class: "spatial-point" + (view.point === index ? " selected" : ""), tabindex: message.status === "complete" ? "0" : "-1", role: "button", "aria-label": point.label || "Point " + (index + 1), "data-point": index});
      node.style.fill = colors[Math.max(0, groups.indexOf(point.group)) % colors.length]; node.append(svgElement("title", {}, point.label || "Point " + (index + 1))); node.onclick = () => { if (message.status === "complete") select(index); }; node.onkeydown = event => { if (["Enter", " "].includes(event.key)) { event.preventDefault(); if (message.status === "complete") select(index); } }; return node; };
    function mapBounds(rows) {
      if (!view.fit || !rows.length) return [-180, 180, -90, 90];
      const longitude = rows.map(row => row.point.longitude), latitude = rows.map(row => row.point.latitude), west = Math.min(...longitude), east = Math.max(...longitude), south = Math.min(...latitude), north = Math.max(...latitude);
      const scale = Math.max(Math.max(2, east - west) * 1.2 / 640, Math.max(1, north - south) * 1.2 / 320), width = Math.min(360, scale * 640), height = Math.min(180, scale * 320);
      const middleX = Math.max(-180 + width / 2, Math.min(180 - width / 2, (west + east) / 2)), middleY = Math.max(-90 + height / 2, Math.min(90 - height / 2, (south + north) / 2));
      return [middleX - width / 2, middleX + width / 2, middleY - height / 2, middleY + height / 2];
    }
    function draw() {
      if (!valid()) return; const rows = visible(), svg = svgElement("svg", {viewBox: isMap ? "0 0 720 400" : "0 0 640 400", role: "group", "aria-label": spec.title}); svg.append(svgElement("title", {}, spec.title));
      if (isMap) {
        const [west, east, south, north] = mapBounds(rows), project = point => [40 + (point.longitude - west) * 640 / (east - west), 40 + (north - point.latitude) * 320 / (north - south)];
        for (let step = 0; step <= 4; step++) { const x = 40 + step * 160, y = 40 + step * 80, longitude = west + (east - west) * step / 4, latitude = north - (north - south) * step / 4;
          svg.append(svgElement("line", {x1: x, x2: x, y1: 40, y2: 360, class: "spatial-grid"}), svgElement("text", {x, y: 382, "text-anchor": "middle", class: "spatial-label"}, longitude.toFixed(view.fit ? 2 : 0) + "°"), svgElement("line", {x1: 40, x2: 680, y1: y, y2: y, class: "spatial-grid"}), svgElement("text", {x: 35, y: y + 4, "text-anchor": "end", class: "spatial-label"}, latitude.toFixed(view.fit ? 1 : 0) + "°")); }
        svg.append(svgElement("text", {x: 360, y: 17, class: "spatial-label", "text-anchor": "middle"}, "Longitude / latitude · " + rows.length + " visible points"));
        for (const row of rows) svg.append(pointNode(...project(row.point), row.index));
      } else {
        const low = ["x", "y", "z"].map(axis => Math.min(...spec.points.map(point => point[axis]))), high = ["x", "y", "z"].map(axis => Math.max(...spec.points.map(point => point[axis]))), span = Math.max(...high.map((value, i) => value - low[i]), 1e-9), yaw = view.yaw * Math.PI / 180, pitch = view.pitch * Math.PI / 180;
        const project = values => { const [x, y, z] = values.map((value, i) => (value - (low[i] + high[i]) / 2) / span), a = x * Math.cos(yaw) - z * Math.sin(yaw), depth = x * Math.sin(yaw) + z * Math.cos(yaw), b = y * Math.cos(pitch) - depth * Math.sin(pitch); return [320 + a * 260, 200 - b * 260, y * Math.sin(pitch) + depth * Math.cos(pitch)]; };
        const from = project(low); spec.axes.forEach((label, axis) => { const values = [...low]; values[axis] = high[axis]; const to = project(values); svg.append(svgElement("line", {x1: from[0], y1: from[1], x2: to[0], y2: to[1], class: "spatial-axis"}), svgElement("text", {x: to[0] + 7, y: to[1] - 7, class: "spatial-label"}, label + " [" + low[axis] + ", " + high[axis] + "]")); });
        const projected = spec.points.map(point => project([point.x, point.y, point.z])), included = new Set(rows.map(row => row.index));
        for (const [left, right] of spec.edges) if (included.has(left) && included.has(right)) svg.append(svgElement("line", {x1: projected[left][0], y1: projected[left][1], x2: projected[right][0], y2: projected[right][1], class: "spatial-edge"}));
        for (const row of [...rows].sort((a, b) => projected[a.index][2] - projected[b.index][2])) svg.append(pointNode(projected[row.index][0], projected[row.index][1], row.index));
      }
      root.replaceChildren(svg); paintSelection();
    }
    function fillPicker() { const rows = visible(); picker.replaceChildren(); option(picker, "-1", "Select a point"); for (const row of rows) option(picker, String(row.index), row.point.label || "Point " + (row.index + 1)); if (!rows.some(row => row.index === view.point)) view.point = -1; picker.value = String(view.point); }
    filter.onchange = () => { view.group = filter.value; fillPicker(); remember(key, {...view}); draw(); }; picker.onchange = () => select(Number(picker.value));
    if (isMap) { const fit = el("button", "", view.fit ? "Show world" : "Fit visible points"); fit.type = "button"; fit.onclick = () => { view.fit = !view.fit; fit.textContent = view.fit ? "Show world" : "Fit visible points"; remember(key, {...view}); draw(); }; controls.append(fit); }
    else { for (const [keyName, title, minimum, maximum] of [["yaw", "Rotation", -180, 180], ["pitch", "Tilt", -89, 89]]) { const range = control(controls, title, el("input")); range.type = "range"; range.min = minimum; range.max = maximum; range.step = 1; range.value = view[keyName]; let scheduled = false; range.oninput = () => { view[keyName] = Number(range.value); remember(key, {...view}); if (!scheduled) { scheduled = true; requestAnimationFrame(() => { scheduled = false; draw(); }); } }; }
      const reset = el("button", "", "Reset view"); reset.type = "button"; reset.onclick = () => { view.yaw = 35; view.pitch = 25; controls.querySelector('[aria-label="Rotation"]').value = "35"; controls.querySelector('[aria-label="Tilt"]').value = "25"; remember(key, {...view}); draw(); }; controls.append(reset); }
    for (const input of controls.querySelectorAll("input,select,button")) input.disabled = message.status !== "complete";
    fillPicker(); draw();
    // During response decoration the section may not be attached yet.
    if (!section.isConnected) requestAnimationFrame(() => { if (valid()) draw(); });
  }
  function sweep(section, spec, message, index) {
    const details = el("details", "scenario-sweep"), summary = el("summary", "", "Explore a parameter range"), controls = el("div", "sweep-controls"), inputChoice = control(controls, "Vary input", el("select"));
    for (const row of spec.inputs) option(inputChoice, row.id, row.label);
    const start = control(controls, "Sweep start", el("input")), stop = control(controls, "Sweep stop", el("input")), steps = control(controls, "Samples", el("input"));
    start.type = stop.type = steps.type = "number"; start.step = stop.step = "any"; steps.min = "2"; steps.max = "101"; steps.step = "1"; steps.value = "21";
    const run = el("button", "", "Calculate sweep"), output = el("output", "sweep-result"); run.type = "button"; output.setAttribute("aria-live", "polite"); controls.append(run); details.append(summary, el("p", "caption", "Vary one input across a stated range while holding the current values of all other inputs fixed. Sampling is local and does not verify the assumptions."), controls, output); section.append(details);
    const capturedOwner = who(), capturedChat = current, key = [capturedOwner, capturedChat, message.id, "sweep", index].join(":"), cached = views.get(key); let generation = 0;
    const values = () => Object.fromEntries([...section.querySelectorAll(".scenario-input")].map(node => [node.dataset.input, Number(node.value)]));
    const valid = () => capturedOwner === who() && capturedChat === current && section.isConnected;
    function bounds() { const row = spec.inputs.find(row => row.id === inputChoice.value), width = Math.max(1, Math.abs(row.value) * 0.5); start.value = Math.max(row.min, row.value - width); stop.value = Math.min(row.max, row.value + width); start.min = stop.min = row.min; start.max = stop.max = row.max; }
    function changed() { generation++; output.textContent = "Inputs changed. Calculate a new sweep."; remember(key, {signature: section.dataset.spec, input: inputChoice.value, start: start.value, stop: stop.value, steps: steps.value}); }
    inputChoice.onchange = () => { bounds(); changed(); }; start.oninput = stop.oninput = steps.oninput = changed;
    for (const node of section.querySelectorAll(".scenario-input")) node.addEventListener("input", changed);
    section.querySelector(".scenario-reset").addEventListener("click", () => { bounds(); changed(); });
    bounds();
    function result(value) {
      output.replaceChildren(el("p", "caption", value.note)); const chart = el("div"); chart.innerHTML = value.chart_html; output.append(chart);
      const copy = chart.querySelector(".chart-copy-data"); if (copy) copy.onclick = () => { if (valid()) copyNative(copy.dataset.chartCsv, copy); };
      const toggles = [...chart.querySelectorAll("[data-chart-toggle]")], hidden = views.get(key)?.hidden || [];
      for (const toggle of toggles) toggle.checked = !hidden.includes(toggle.dataset.chartToggle);
      const apply = () => {
        const omitted = toggles.filter(toggle => !toggle.checked).map(toggle => toggle.dataset.chartToggle);
        for (const group of chart.querySelectorAll("g[data-chart-series]")) { const hide = omitted.includes(group.dataset.chartSeries); group.style.display = hide ? "none" : ""; group.setAttribute("aria-hidden", String(hide)); }
        const note = chart.querySelector(".chart-series-status"); if (note) note.textContent = `${toggles.length - omitted.length} of ${toggles.length} series shown. Axes stay fixed; the data table includes all series.`;
        return omitted;
      };
      for (const toggle of toggles) toggle.onchange = () => { if (valid()) remember(key, {...views.get(key), hidden: apply()}); };
      apply();
    }
    if (cached?.signature === section.dataset.spec) { inputChoice.value = cached.input; start.value = cached.start; stop.value = cached.stop; steps.value = cached.steps; if (cached.result && cached.values === JSON.stringify(values())) result(cached.result); }
    run.onclick = async () => {
      if (!valid() || message.status !== "complete") return;
      const fields = [...section.querySelectorAll(".scenario-input"), start, stop, steps];
      if (fields.some(node => !node.value.trim() || !Number.isFinite(Number(node.value)) || !node.reportValidity())) { output.textContent = "Enter finite input values and a valid sample range."; return; }
      const serial = ++generation, inputValues = values(), input = inputChoice.value, from = Number(start.value), to = Number(stop.value), count = Number(steps.value); run.disabled = true; output.textContent = "Calculating samples locally…";
      try { const response = await api().sweep_scenario(spec, inputValues, input, from, to, count); if (!valid() || serial !== generation) return; if (response?.error) { output.textContent = response.error; return; } if (!response?.value) { output.textContent = "The sweep did not finish."; return; } result(response.value); remember(key, {signature: section.dataset.spec, input, start: String(from), stop: String(to), steps: String(count), values: JSON.stringify(inputValues), result: response.value}); }
      catch (_) { if (valid() && serial === generation) output.textContent = "The local sweep could not finish."; }
      finally { if (section.isConnected) run.disabled = message.status !== "complete"; }
    };
    for (const control of controls.querySelectorAll("input,select,button")) control.disabled = message.status !== "complete";
  }
  const previous = window.aprilDecorateResponse;
  window.aprilDecorateResponse = (root, message) => { if (previous) previous(root, message);
    [...root.querySelectorAll(".map-block,.plot3d-block")].forEach((section, index) => { let spec; try { spec = JSON.parse(section.dataset.spec); } catch (_) { return; } figure(section, spec, section.classList.contains("map-block"), message, index); });
    [...root.querySelectorAll(".scenario-block")].forEach((section, index) => { let spec; try { spec = JSON.parse(section.dataset.spec); } catch (_) { return; } sweep(section, spec, message, index); });
  };
  document.addEventListener("april:state", () => { const next = who(); if (identity !== next) { identity = next; views.clear(); } });
})();
