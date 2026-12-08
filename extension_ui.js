// Trusted, fixed UI for reusable skills, extension permissions and data blocks.
(() => {
  const selectedSkills = new Set(), componentEdits = new Map();
  let identity = null, editingSkill = null, activeExtension = null;
  let templateSpec = null, templateAccount = null, templateRequest = 0;
  window.aprilSelectedSkills = () => [...selectedSkills];
  window.aprilResetSkills = () => { selectedSkills.clear(); paint(); };
  const style = document.createElement("style");
  style.textContent = `.extension-upgrades{margin-top:16px}.skill-choice{display:flex;align-items:center;gap:8px;margin:8px 0}.skill-choice input{width:auto}.upgrade-grid{display:grid;grid-template-columns:220px minmax(0,1fr);gap:18px}.upgrade-list{display:flex;flex-direction:column;gap:7px;max-height:55vh;overflow:auto}.upgrade-editor{display:flex;flex-direction:column;gap:10px}.upgrade-editor textarea{min-height:180px}.upgrade-editor label{display:flex;flex-direction:column;gap:5px}.extension-tool{padding:12px 0;border-bottom:1px solid var(--line)}.extension-tool label{display:flex;align-items:center;gap:9px}.extension-tool input{width:auto}.extension-tool p{white-space:pre-wrap;font-size:12px;color:var(--muted);max-height:120px;overflow:auto}.artifact-preview{padding:16px;border:1px solid var(--line);border-radius:10px;margin:10px 0;overflow:auto;max-height:65vh}.artifact-prose{white-space:pre-wrap;overflow-wrap:anywhere;font:inherit}.slide-preview{padding:24px;border:1px solid var(--line);margin:14px 0;border-radius:12px;min-height:180px}.preview-columns{display:grid;grid-template-columns:1fr 1fr;gap:20px}.interactive-quiz fieldset{margin:12px 0;border:1px solid var(--line);border-radius:8px}.interactive-quiz fieldset label{display:block;padding:5px}.interactive-quiz input{width:auto}.interactive-quiz output{display:block;font-weight:600;margin:6px}.interactive-form>label{display:flex;flex-direction:column;gap:5px;margin:12px 0}.interactive-form input,.interactive-form textarea,.interactive-form select{width:100%}.table-sort{font-weight:600;text-align:left}.table-filter{max-width:260px}.table-count{display:block;font-size:12px;color:var(--muted);margin-top:8px}.quiz-explanation{white-space:pre-wrap}.extension-upgrades .dialog-actions{flex-wrap:wrap}@media(max-width:650px){.upgrade-grid{grid-template-columns:1fr}.upgrade-list{max-height:180px}}`;
  document.head.append(style);
  const templateStyle = document.createElement("style");
  templateStyle.textContent = `.template-fields{display:flex;flex-direction:column;gap:14px}.template-fields textarea{min-height:100px}.template-part{padding:14px;border:1px solid var(--line);border-radius:10px}.template-part>summary{cursor:pointer;font-weight:600}.template-part .template-fields{margin-top:12px}.template-sheet input{min-width:100px;width:100%;padding:7px}.template-sheet th,.template-sheet td{padding:6px}.template-sheet th:first-child,.template-sheet td:first-child{min-width:140px}.template-sheet .template-formula{display:block;min-width:125px;font:12px ui-monospace,monospace;white-space:nowrap;color:var(--muted)}.template-sheet caption{text-align:left;padding:8px 0}.template-fields .template-columns{display:grid;grid-template-columns:1fr 1fr;gap:12px}.template-fields .template-columns label{min-width:0}.template-empty{color:var(--muted);padding:14px 0}@media(max-width:650px){.template-fields .template-columns{grid-template-columns:1fr}}`;
  document.head.append(templateStyle);

  function makeDialog(id, title, content) {
    const node = el("dialog", "workspace-dialog"); node.id = id;
    const head = el("div", "dialog-head"), close = el("button", "", "Close");
    close.onclick = () => node.close(); head.append(el("h2", "", title), close);
    const body = el("div", "dialog-body"); body.innerHTML = content; node.append(head, body); document.body.append(node); return node;
  }
  const skillsDialog = makeDialog("instruction-skills-dialog", "Reusable instruction skills", `<p class="note">Create instructions once and select them for a message. Skills grant no tool permissions and run no code.</p><div class="upgrade-grid"><aside><button id="instruction-skill-new" class="primary">New skill</button><div id="instruction-skill-list" class="upgrade-list"></div></aside><section class="upgrade-editor"><label>Name<input id="instruction-skill-title" maxlength="100"></label><label>Description<input id="instruction-skill-description" maxlength="500"></label><label>Instructions<textarea id="instruction-skill-body" maxlength="24000"></textarea></label><div class="dialog-actions"><button id="instruction-skill-delete">Delete</button><button id="instruction-skill-save" class="primary">Save skill</button></div><p id="instruction-skill-status" class="caption"></p></section></div>`);
  const extensionDialog = makeDialog("extension-tools-dialog", "Extension tool permissions", `<p class="note">Choose which tools APRIL can discover for this connection. Every actual call still requires native review. Changed or newly discovered tools are disabled after refresh.</p><strong id="extension-tools-title"></strong><div id="extension-tools-list"></div><div class="dialog-actions"><button id="extension-tools-refresh">Refresh discovery</button><button id="extension-tools-save" class="primary">Save selected tools</button></div>`);
  const templateDialog = makeDialog("artifact-templates-dialog", "Artifact templates", `<p class="note">Choose a starting point, edit its contents, then preview and save your file.</p><div class="upgrade-editor"><label>Template<select id="artifact-template-choice"></select></label><label>Document title<input id="artifact-template-title" maxlength="180" placeholder="Choose a template to begin"></label><div id="artifact-template-fields" class="template-fields"><p class="template-empty">Choose a template to start editing.</p></div><div class="dialog-actions"><button id="artifact-template-preview">Preview contents</button><button id="artifact-template-save" class="primary">Save file</button></div><p id="artifact-template-status" class="caption" role="status"></p><div id="artifact-template-output"></div></div>`);
  const section = el("section", "section-card extension-upgrades");
  section.innerHTML = `<h3>Skills, tool permissions and templates</h3><div class="dialog-actions"><button id="instruction-skills-open">Manage skills</button><button id="artifact-templates-open">Artifact templates</button></div><label class="stack-field" style="margin-top:12px">Extension connection<select id="extension-manage-choice"></select></label><button id="extension-manage-open">Choose allowed tools</button>`;
  $("capabilities-dialog").querySelector(".dialog-body").append(section);
  const oauth = el("details", "extension-upgrades");
  oauth.innerHTML = `<summary>Connect with OAuth</summary><p class="caption">Use the name and endpoint in “Add an extension” above. This requires the service's pre-registered public/native client ID and published MCP OAuth metadata. APRIL opens your system browser and keeps tokens in Keychain. Confidential clients and automatic app registration are not supported.</p><label>Registered callback port (0 chooses an available port)<input id="extension-oauth-port" type="number" min="0" max="65535" step="1" value="0"></label><button id="extension-oauth-connect">Sign in to extension</button><button id="extension-oauth-cancel" hidden>Cancel extension sign-in</button>`;
  section.append(oauth);
  const skillChoices = el("div", "extension-upgrades");
  skillChoices.innerHTML = `<strong>Instruction skills</strong><p class="caption">Select up to six reusable skills for this message.</p><div id="turn-skill-list"></div>`;
  $("turn-extension-list").parentElement.after(skillChoices);
  const ocr = el("div", "section-card extension-upgrades");
  ocr.innerHTML = `<h3>Scanned PDF OCR</h3><p class="caption">Recognize selected PDF pages on this Mac using Apple Vision. Up to 20 pages per run; verify the transcription.</p><label>PDF<select id="library-ocr-file"></select></label><label>Pages (comma separated, blank for first 20)<input id="library-ocr-pages" maxlength="120" placeholder="1,2,3"></label><button id="library-ocr-run">Recognize selected pages</button><p id="library-ocr-status" class="caption"></p>`;
  $("library-list").after(ocr);

  function updateChoices(select, rows, placeholder) {
    const old = select.value, key = JSON.stringify(rows);
    if (select.dataset.upgradeKey === key) return;
    select.dataset.upgradeKey = key; select.replaceChildren();
    const empty = el("option", "", placeholder); empty.value = ""; select.append(empty);
    for (const row of rows) { const item = el("option", "", row.label); item.value = row.id; select.append(item); }
    if (rows.some(row => row.id === old)) select.value = old;
  }
  function useSkill(skill) {
    editingSkill = skill;
    $("instruction-skill-title").value = skill?.title || "";
    $("instruction-skill-description").value = skill?.description || "";
    $("instruction-skill-body").value = skill?.instructions || "";
    $("instruction-skill-status").textContent = skill ? "Revision " + skill.revision : "New instruction skill";
    $("instruction-skill-delete").disabled = !skill;
  }
  function paint() {
    const who = state.connected ? (capabilities().account_scope || state.email) : null;
    if (who !== identity) { identity = who; selectedSkills.clear(); componentEdits.clear(); useSkill(null); activeExtension = null; $("extension-tools-list").replaceChildren(); templateSpec = templateAccount = null; templateRequest++; $("artifact-template-title").value = ""; $("artifact-template-choice").value = ""; $("artifact-template-fields").replaceChildren(el("p", "template-empty", "Choose a template to start editing.")); $("artifact-template-status").textContent = ""; $("artifact-template-output").replaceChildren(); }
    const cap = capabilities(), skills = cap.skills || [], busy = localBusy || state.busy;
    const allowed = new Set(skills.map(skill => skill.id));
    for (const id of selectedSkills) if (!allowed.has(id)) selectedSkills.delete(id);
    const choices = $("turn-skill-list"), key = JSON.stringify(skills);
    if (choices.dataset.key !== key) {
      choices.dataset.key = key; choices.replaceChildren();
      for (const skill of skills) {
        const label = el("label", "skill-choice"), check = el("input"); check.type = "checkbox"; check.dataset.skill = skill.id;
        check.onchange = () => { if (check.checked && selectedSkills.size < 6) selectedSkills.add(skill.id); else selectedSkills.delete(skill.id); paint(); };
        label.append(check, el("span", "", skill.title)); label.title = skill.description; choices.append(label);
      }
      if (!skills.length) choices.append(el("p", "caption", "Create reusable skills in Capabilities."));
      const list = $("instruction-skill-list"); list.replaceChildren();
      for (const skill of skills) { const button = el("button", "", skill.title); button.onclick = async () => { const result = await action(() => api().get_skill(skill.id)); if (result) useSkill(result); }; list.append(button); }
    }
    for (const check of choices.querySelectorAll("input")) { check.checked = selectedSkills.has(check.dataset.skill); check.disabled = busy || !state.connected || (!check.checked && selectedSkills.size >= 6); }
    updateChoices($("extension-manage-choice"), (cap.extensions || []).map(item => ({id: item.id, label: item.name + " · " + item.tools + "/" + (item.discovered_tools ?? item.tools) + " allowed"})), "Choose a connection");
    updateChoices($("library-ocr-file"), (state.library || []).filter(file => file.name.toLowerCase().endsWith(".pdf")).map(file => ({id: file.id, label: file.name})), "Choose a PDF");
    updateChoices($("artifact-template-choice"), (cap.artifact_templates || []).map(item => ({id: item.id, label: item.name + " · " + item.format.toUpperCase()})), "Choose a template");
    for (const id of ["instruction-skills-open", "artifact-templates-open", "extension-manage-open", "instruction-skill-new", "instruction-skill-save", "extension-tools-refresh", "extension-tools-save", "library-ocr-run", "artifact-template-preview", "artifact-template-save", "extension-oauth-connect"]) $(id).disabled = busy || !state.connected;
    $("instruction-skill-delete").disabled = busy || !state.connected || !editingSkill;
    $("artifact-template-choice").disabled = busy || !state.connected;
    $("artifact-template-title").disabled = busy || !state.connected || !templateSpec;
    for (const control of $("artifact-template-fields").querySelectorAll("input,textarea,button")) control.disabled = busy || !state.connected || control.dataset.atLimit === "true";
    for (const id of ["artifact-template-preview", "artifact-template-save"]) $(id).disabled = busy || !state.connected || !templateSpec || templateAccount !== who;
    $("extension-oauth-cancel").hidden = !cap.extension_signin;
    for (const button of $("instruction-skill-list").querySelectorAll("button")) button.disabled = busy || !state.connected;
  }
  $("instruction-skills-open").onclick = () => { $("capabilities-dialog").close(); paint(); skillsDialog.showModal(); };
  $("instruction-skill-new").onclick = () => useSkill(null);
  $("instruction-skill-save").onclick = async () => {
    const row = await action(() => api().save_skill($("instruction-skill-title").value, $("instruction-skill-body").value, $("instruction-skill-description").value, editingSkill?.id || null, editingSkill?.revision || null));
    if (row) useSkill(row);
  };
  $("instruction-skill-delete").onclick = async () => {
    if (editingSkill && await dialog("Delete reusable skill?", editingSkill.title, null)) {
      const id = editingSkill.id, result = await action(() => api().delete_skill(id, editingSkill.revision));
      if (result) { selectedSkills.delete(id); useSkill(null); }
    }
  };
  function showExtension(catalog) {
    activeExtension = catalog; $("extension-tools-title").textContent = catalog.name + " · " + catalog.url;
    const list = $("extension-tools-list"); list.replaceChildren();
    for (const tool of catalog.tools) {
      const row = el("div", "extension-tool"), label = el("label"), check = el("input"); check.type = "checkbox"; check.checked = tool.enabled; check.dataset.tool = tool.name;
      label.append(check, el("strong", "", tool.name)); row.append(label, el("p", "", tool.description));
      const details = el("details"), schema = el("pre", "evidence-json", JSON.stringify(tool.inputSchema, null, 2)); details.append(el("summary", "", "Input schema"), schema); row.append(details); list.append(row);
    }
  }
  $("extension-manage-open").onclick = async () => { const id = $("extension-manage-choice").value; if (!id) return; const result = await action(() => api().extension_tools(id)); if (result) { showExtension(result); $("capabilities-dialog").close(); extensionDialog.showModal(); } };
  $("extension-tools-refresh").onclick = async () => { if (!activeExtension) return; const result = await action(() => api().refresh_extension(activeExtension.id)); if (result) showExtension(result); };
  $("extension-tools-save").onclick = async () => { if (!activeExtension) return; const names = [...$("extension-tools-list").querySelectorAll("input:checked")].map(input => input.dataset.tool); const result = await action(() => api().set_extension_tools(activeExtension.id, names)); if (result) { showExtension(result); extensionDialog.close(); } };
  $("extension-oauth-connect").onclick = async () => { const result = await action(() => api().connect_oauth_extension($("extension-name").value.trim(), $("extension-endpoint").value.trim(), Number($("extension-oauth-port").value))); if (result) { $("extension-name").value = ""; $("extension-endpoint").value = ""; } };
  $("extension-oauth-cancel").onclick = () => api().cancel_oauth_signin();
  $("artifact-templates-open").onclick = () => { $("capabilities-dialog").close(); paint(); templateDialog.showModal(); };
  function accountScope() { return state.connected ? (capabilities().account_scope || state.email) : null; }
  function templateChanged() { $("artifact-template-status").textContent = "Edits are ready. Preview to refresh the contents shown below."; }
  function templateField(parent, labelText, value, setValue, {multiline = false, maximum = 2000, numeric = false, tag = ""} = {}) {
    const label = el("label"), input = el(multiline ? "textarea" : "input");
    label.append(el("span", "", labelText)); input.setAttribute("aria-label", labelText);
    input.dataset.templateField = tag || labelText;
    if (!multiline) { input.type = numeric ? "number" : "text"; if (numeric) input.step = "any"; }
    else input.rows = 4;
    input.maxLength = maximum; input.value = value == null ? "" : String(value);
    input.oninput = () => { if (templateAccount !== accountScope()) return; setValue(numeric ? (input.value === "" ? null : Number(input.value)) : input.value); templateChanged(); };
    label.append(input); parent.append(label); return input;
  }
  function templateLines(parent, label, values, setValues, maximum = 12000, tag = "") {
    return templateField(parent, label + " · one per line", values.join("\n"), text => setValues(text.split("\n").filter(line => line.trim())), {multiline: true, maximum, tag});
  }
  function templateTable(parent, headers, rows, label, maximumRows = 12) {
    const wrap = el("div", "table-scroll"), table = el("table", "template-sheet"), head = el("thead"), tr = el("tr"), body = el("tbody");
    table.append(el("caption", "", label));
    for (const [column, header] of headers.entries()) {
      const cell = el("th"), input = el("input"); input.value = header; input.maxLength = 160;
      input.setAttribute("aria-label", label + " column " + (column + 1)); input.dataset.templateCell = "header-" + column;
      input.oninput = () => { if (templateAccount !== accountScope()) return; headers[column] = input.value; templateChanged(); }; cell.append(input); tr.append(cell);
    }
    tr.append(el("th", "", "Rows")); head.append(tr);
    for (const [rowIndex, row] of rows.entries()) {
      const line = el("tr");
      for (const [column, value] of row.entries()) {
        const cell = el("td"), input = el("input"); input.value = value == null ? "" : String(value); input.maxLength = 1000;
        input.setAttribute("aria-label", label + " row " + (rowIndex + 1) + ", " + (headers[column] || "column " + (column + 1)));
        input.dataset.templateCell = rowIndex + "-" + column;
        input.oninput = () => { if (templateAccount !== accountScope()) return; row[column] = input.value; templateChanged(); }; cell.append(input); line.append(cell);
      }
      const actions = el("td"), remove = el("button", "", "Remove"); remove.setAttribute("aria-label", "Remove " + label + " row " + (rowIndex + 1));
      remove.onclick = () => { if (templateAccount !== accountScope()) return; rows.splice(rowIndex, 1); renderTemplateFields(); templateChanged(); }; actions.append(remove); line.append(actions); body.append(line);
    }
    table.append(head, body); wrap.append(table); parent.append(wrap);
    const add = el("button", "", "Add row"); add.dataset.atLimit = String(rows.length >= maximumRows);
    add.onclick = () => { if (templateAccount !== accountScope() || rows.length >= maximumRows) return; rows.push(headers.map(() => "")); renderTemplateFields(); templateChanged(); }; parent.append(add);
  }
  function templateWorkbook(parent) {
    parent.append(el("p", "caption", "Edit category names and amounts. Formula cells stay fixed and calculate when you open the workbook in your spreadsheet application."));
    const sheets = templateSpec.sheets || [{name: "Budget", rows: templateSpec.rows}];
    for (const sheet of sheets) {
      const wrap = el("div", "table-scroll"), table = el("table", "template-sheet"), head = el("thead"), body = el("tbody");
      table.append(el("caption", "", sheet.name));
      for (const [rowIndex, row] of sheet.rows.entries()) {
        const line = el("tr");
        for (const [column, cellValue] of row.entries()) {
          const cell = el(rowIndex === 0 ? "th" : "td"), descriptor = "Row " + (rowIndex + 1) + ", " + (sheet.rows[0][column] || "column " + (column + 1));
          if (cellValue && typeof cellValue === "object" && cellValue.formula) {
            const formula = el("output", "template-formula", "Formula " + cellValue.formula); formula.setAttribute("aria-label", descriptor + " formula"); cell.append(formula);
          } else {
            const typed = cellValue && typeof cellValue === "object", value = typed ? cellValue.value : cellValue, numeric = typeof value === "number" || rowIndex > 0 && column > 0;
            const input = el("input"); input.type = numeric ? "number" : "text"; if (numeric) input.step = "any";
            input.value = value == null ? "" : String(value); input.maxLength = 2000; input.setAttribute("aria-label", descriptor); input.dataset.templateCell = rowIndex + "-" + column;
            input.oninput = () => { if (templateAccount !== accountScope()) return; const updated = numeric ? (input.value === "" ? null : Number(input.value)) : input.value; row[column] = typed ? {...cellValue, value: updated} : updated; templateChanged(); }; cell.append(input);
          }
          line.append(cell);
        }
        (rowIndex === 0 ? head : body).append(line);
      }
      table.append(head, body); wrap.append(table); parent.append(wrap);
    }
  }
  function renderTemplateFields() {
    const parent = $("artifact-template-fields"); parent.replaceChildren();
    if (!templateSpec) { parent.append(el("p", "template-empty", "Choose a template to start editing.")); return; }
    $("artifact-template-title").value = templateSpec.title;
    if (templateSpec.format === "xlsx") templateWorkbook(parent);
    else if (templateSpec.format === "pptx") {
      for (const [index, slide] of templateSpec.slides.entries()) {
        const section = el("details", "template-part"), summary = el("summary", "", "Slide " + (index + 1) + " · " + slide.title), fields = el("div", "template-fields"); section.open = index === 0;
        templateField(fields, "Slide title", slide.title, value => { slide.title = value; summary.textContent = "Slide " + (index + 1) + " · " + value; }, {maximum: 180, tag: "slide-" + index + "-title"});
        if (["title", "section"].includes(slide.layout)) templateField(fields, "Subtitle", slide.subtitle || "", value => slide.subtitle = value, {multiline: true, tag: "slide-" + index + "-subtitle"});
        else if (slide.layout === "bullets") templateLines(fields, "Bullet points", slide.bullets, values => slide.bullets = values, 4000, "slide-" + index + "-bullets");
        else if (slide.layout === "two_column") {
          const columns = el("div", "template-columns");
          templateLines(columns, "Left column", slide.left, values => slide.left = values, 4000, "slide-" + index + "-left");
          templateLines(columns, "Right column", slide.right, values => slide.right = values, 4000, "slide-" + index + "-right"); fields.append(columns);
        } else if (slide.layout === "table") templateTable(fields, slide.headers, slide.rows, "Slide " + (index + 1) + " table", 12);
        templateField(fields, "Speaker notes", slide.notes || "", value => slide.notes = value, {multiline: true, maximum: 5000, tag: "slide-" + index + "-notes"});
        section.append(summary, fields); parent.append(section);
      }
    } else if (templateSpec.blocks) {
      let sectionName = "Document";
      for (const [index, block] of templateSpec.blocks.entries()) {
        if (block.type === "heading") { sectionName = block.text || "Section"; templateField(parent, "Heading", block.text, value => block.text = value, {maximum: 12000, tag: "block-" + index + "-heading"}); }
        else if (block.type === "paragraph") templateField(parent, sectionName + " text", block.text, value => block.text = value, {multiline: true, maximum: 12000, tag: "block-" + index + "-text"});
        else if (block.type === "bullets") templateLines(parent, sectionName + " bullet points", block.items, values => block.items = values, 24000, "block-" + index + "-bullets");
        else if (block.type === "table") templateTable(parent, block.headers, block.rows, sectionName, 100);
      }
    } else templateField(parent, "Contents", templateSpec.body || "", value => templateSpec.body = value, {multiline: true, maximum: 120000, tag: "body"});
    paint();
  }
  function editedTemplate() {
    if (!templateSpec || !state.connected || templateAccount !== accountScope()) return null;
    for (const control of $("artifact-template-fields").querySelectorAll("input,textarea")) if (!control.reportValidity()) return null;
    return JSON.parse(JSON.stringify(templateSpec));
  }
  async function renderTemplate() {
    const spec = editedTemplate(), owner = accountScope(), request = ++templateRequest; if (!spec) return;
    const result = await action(() => api().preview_artifact(spec));
    if (owner !== accountScope() || templateAccount !== owner || request !== templateRequest) return;
    if (result) { $("artifact-template-output").innerHTML = result.html; $("artifact-template-status").textContent = "Preview updated. Save file to choose where to keep it."; }
    else $("artifact-template-status").textContent = uiError || "The preview could not be created.";
  }
  $("artifact-template-title").oninput = () => { if (templateSpec && templateAccount === accountScope()) { templateSpec.title = $("artifact-template-title").value; templateChanged(); } };
  $("artifact-template-choice").onchange = async () => {
    const id = $("artifact-template-choice").value, owner = accountScope(), request = ++templateRequest;
    if (!id) { templateSpec = templateAccount = null; $("artifact-template-title").value = ""; $("artifact-template-status").textContent = ""; $("artifact-template-output").replaceChildren(); renderTemplateFields(); paint(); return; }
    const spec = await action(() => api().get_artifact_template(id));
    if (owner !== accountScope() || request !== templateRequest || !spec) return;
    templateSpec = JSON.parse(JSON.stringify(spec)); templateAccount = owner; renderTemplateFields(); await renderTemplate();
  };
  $("artifact-template-preview").onclick = renderTemplate;
  $("artifact-template-save").onclick = async () => { const spec = editedTemplate(); if (spec) await exportSpec(spec); };
  $("library-ocr-run").onclick = async () => {
    const id = $("library-ocr-file").value, raw = $("library-ocr-pages").value.trim(); if (!id) return;
    let pages = null;
    if (raw) { if (!/^\d+(?:\s*,\s*\d+)*$/.test(raw)) { $("library-ocr-status").textContent = "Enter page numbers separated by commas."; return; } pages = raw.split(",").map(Number); }
    $("library-ocr-status").textContent = "Recognizing pages on this Mac…";
    const result = await action(() => api().ocr_library_pdf(id, pages)); $("library-ocr-status").textContent = result?.status || uiError || "OCR did not complete.";
  };

  function applyFilter(section) {
    const term = section.querySelector(".table-filter").value.toLocaleLowerCase(); let visible = 0;
    for (const row of section.querySelectorAll("tbody tr")) { row.hidden = !row.textContent.toLocaleLowerCase().includes(term); if (!row.hidden) visible++; }
    section.querySelector(".table-count").textContent = visible + " rows";
  }
  window.aprilDecorateResponse = (body, message) => {
    let index = 0;
    for (const section of body.querySelectorAll(".interactive-table,.interactive-quiz,.interactive-form")) {
      const key = current + ":" + message.id + ":" + index++, saved = componentEdits.get(key) || {};
      if (section.classList.contains("interactive-table")) {
        const filter = section.querySelector(".table-filter"); filter.value = saved.filter || "";
        filter.oninput = () => { componentEdits.set(key, {filter: filter.value}); applyFilter(section); }; applyFilter(section);
        for (const button of section.querySelectorAll(".table-sort")) button.onclick = () => {
          const column = Number(button.dataset.column), ascending = button.dataset.order !== "asc"; button.dataset.order = ascending ? "asc" : "desc";
          const tbody = section.querySelector("tbody"), rows = [...tbody.rows];
          rows.sort((left,right) => { const a = left.cells[column].textContent, b = right.cells[column].textContent, numeric = a.trim() && b.trim() && Number.isFinite(Number(a)) && Number.isFinite(Number(b)); const value = numeric ? Number(a)-Number(b) : a.localeCompare(b); return ascending ? value : -value; });
          for (const row of rows) tbody.append(row); button.setAttribute("aria-label", "Sort " + button.textContent + (ascending ? " descending" : " ascending"));
        };
      } else if (section.classList.contains("interactive-quiz")) {
        const questions = [...section.querySelectorAll("fieldset")];
        for (const [i, field] of questions.entries()) for (const input of field.querySelectorAll("input")) {
          input.name = "quiz-" + key + "-" + i; input.checked = saved.answers?.[i] === Number(input.dataset.option);
          input.onchange = () => { const answers = questions.map(q => { const checked = q.querySelector("input:checked"); return checked ? Number(checked.dataset.option) : null; }); componentEdits.set(key, {answers}); };
        }
        section.querySelector(".quiz-check").onclick = () => {
          let score = 0; for (const field of questions) { const choice = field.querySelector("input:checked"), correct = choice && choice.dataset.option === field.dataset.answer; if (correct) score++; field.querySelector(".quiz-result").textContent = !choice ? "Choose an answer." : correct ? "Correct" : "Try again"; field.querySelector(".quiz-explanation").hidden = !choice; }
          section.querySelector(".quiz-score").textContent = score + " of " + questions.length + " correct";
        };
      } else {
        const fields = [...section.querySelectorAll("[data-field]")];
        const fieldValue = item => item.multiple ? [...item.selectedOptions].map(option=>option.value) : item.value;
        const saveFields = () => componentEdits.set(key,Object.fromEntries(fields.map(item=>[item.dataset.field,fieldValue(item)])));
        for (const field of fields) {
          const previous=saved[field.dataset.field];
          if(field.multiple){
            const choices=Array.isArray(previous)?previous:[];
            for(const option of field.options)option.selected=choices.includes(option.value);
          }else field.value=typeof previous==="string"?previous:"";
          field.oninput=saveFields;
          field.onchange=saveFields;
        }
        section.querySelector(".form-use").onclick = () => {
          if (localBusy || state.busy || !state.connected) { section.querySelector(".form-result").textContent = "Wait for APRIL to finish before preparing a message."; return; }
          if (fields.some(field => !field.reportValidity())) return;
          const text = section.dataset.title + "\n" + fields.map(field => field.dataset.label + ": " + (field.multiple ? JSON.stringify(fieldValue(field)) : field.value)).join("\n");
          const input = $("input"); input.value = (input.value ? input.value + "\n\n" : "") + text; input.dispatchEvent(new Event("input")); input.focus(); section.querySelector(".form-result").textContent = "Added to your message. Review it before sending.";
        };
      }
    }
  };
  document.addEventListener("april:state", paint); paint();
})();
