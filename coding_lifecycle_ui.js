/* Trusted lifecycle controls: every stage shows actual saved source evidence. */
(() => {
  "use strict";
  const body = $("coding-dialog").querySelector(".dialog-body");
  const panel = el("section", "section-card");
  panel.innerHTML = '<h3>Project goal</h3><p class="caption">Save the intended result and how to verify it. The same goal links the selected folder, sandbox work, command evidence and publication. It stays available after restart.</p><label class="stack-field">Goal<textarea id="coding-goal" maxlength="4000" placeholder="What should this project do when the change is complete?"></textarea></label><label class="stack-field">Required verification<textarea id="coding-goal-verification" maxlength="2000" placeholder="Tests, build commands and behavior that must be checked"></textarea></label><div class="section-row"><button id="coding-goal-save">Save goal</button><button id="coding-goal-load">Load goal and current evidence</button><button id="coding-goal-setup">Prepare environment</button><button id="coding-goal-run" class="primary">Run saved goal and verification</button></div><p id="coding-goal-message" class="note" role="status"></p><div id="coding-goal-evidence"></div>';
  body.prepend(panel);
  const checkout = el("details", "section-card");
  checkout.innerHTML = '<summary>Start from a GitHub repository</summary><p class="caption">Pin the selected branch to an exact commit, then save an inspectable checkout program. Run it in Terminal and choose the resulting folder here.</p><div class="field-grid"><label>Repository<input id="coding-clone-repo" maxlength="201" placeholder="owner/repository"></label><label>Branch<input id="coding-clone-branch" maxlength="120" value="main"></label></div><label><input type="checkbox" id="coding-clone-deps"> Include a separate dependency setup review in Terminal for npm and Python</label><button id="coding-clone-export">Save exact checkout setup</button><p id="coding-clone-result" class="note" role="status"></p>';
  body.prepend(checkout);
  let scope = null, generation = 0, savedGoal = null;
  const currentScope = stamp => stamp === generation && state.connected;
  const matchesSaved = () => savedGoal && $("coding-goal").value.trim() === savedGoal.goal && $("coding-goal-verification").value.trim() === savedGoal.verification &&
    $("coding-publish-repo").value.trim().toLowerCase() === (savedGoal.repository || "").toLowerCase() && (!savedGoal.repository || $("coding-publish-base").value.trim() === savedGoal.branch);
  async function save() {
    const stamp = generation;
    if (!current) {
      const id = await action(() => api().new_chat(false, ""));
      if (!id || !currentScope(stamp)) return null;
      current = id; version++; snapshot = "";
    }
    const chat = current;
    const result = await action(() => api().save_code_goal(chat, $("coding-goal").value, $("coding-goal-verification").value,
      $("coding-publish-repo").value.trim(), $("coding-publish-base").value.trim()));
    if (!result || !currentScope(stamp)) return null;
    savedGoal = result;
    $("coding-goal-message").textContent = "Goal saved. Prepare the environment, then run it with the selected model.";
    paint(); return result;
  }
  $("coding-goal-save").onclick = save;
  $("coding-goal-setup").onclick = () => { $("coding-dialog").close(); $("setup-open").click(); };
  $("coding-goal-load").onclick = async () => {
    const stamp = generation;
    const result = await action(() => api().code_goal_status());
    if (!result || !currentScope(stamp)) return;
    savedGoal = result.goal || null;
    window.aprilCodingAcceptance?.load(result);
    if (savedGoal) {
      $("coding-goal").value = savedGoal.goal; $("coding-goal-verification").value = savedGoal.verification;
      if (savedGoal.repository) { $("coding-publish-repo").value = savedGoal.repository; $("coding-publish-base").value = savedGoal.branch; }
    }
    const root = $("coding-goal-evidence"); root.replaceChildren();
    const source = result.source || {}, proof = result.verification || {};
    root.append(el("p", source.error ? "note" : "caption", source.error || "HEAD " + source.head + " · " + result.changed_files + " changed files · source " + source.digest));
    const table = el("table"), tbody = el("tbody");
    const rows = [
      ["Goal", savedGoal ? "Saved in the linked conversation" : "Not saved"],
      ["Runtime", result.runtime?.running ? "Running in the selected folder" : result.runtime?.enabled ? "Enabled for the selected folder" : "Setup required"],
      ["Source verification", (proof.successful_commands || 0) + " successful and " + (proof.failed_commands || 0) + " failed matching command receipts"],
      ["Publication", result.publication ? result.publication.branch + " · " + result.publication.commit : "No publication matches the current source"],
      ["CI", result.ci ? result.ci.ci_state + " · checked " + new Date(result.ci.checked_at * 1000).toLocaleString() : "Not checked for a matching publication"]
    ];
    for (const [name, value] of rows) { const row = el("tr"); row.append(el("th", "", name), el("td", "", value)); tbody.append(row); }
    table.append(tbody); root.append(table);
    for (const command of proof.commands || []) {
      const detail = el("details"); detail.append(el("summary", "", "Exit " + (command.exit_code ?? "unknown") + " · " + String(command.command || "Recorded command")), el("pre", "evidence-json", String(command.output || "No output captured."))); root.append(detail);
    }
    root.append(el("p", "caption", result.note));
    $("coding-goal-message").textContent = result.next_step;
    paint();
  };
  $("coding-goal-run").onclick = async () => {
    if (!matchesSaved()) return;
    const stamp = generation, chat = savedGoal.chat_id;
    const result = await action(() => api().run_code_goal(model()));
    if (result && currentScope(stamp)) { select(chat); $("coding-dialog").close(); }
  };
  $("coding-clone-export").onclick = async () => {
    const stamp = generation;
    const result = await action(() => api().export_repository_bootstrap($("coding-clone-repo").value.trim(), $("coding-clone-branch").value.trim(), ...($("coding-clone-deps").checked ? [true] : [])));
    if (result && currentScope(stamp)) $("coding-clone-result").textContent = result.next_step + "\nCommit " + result.head + "\nDestination " + result.destination;
  };
  function paint() {
    const cap = capabilities(), coding = cap.coding || {};
    const identity = (state.connected ? cap.account_scope || state.email : "") + ":" + (coding.folder || "");
    if (identity !== scope) {
      scope = identity; generation++; savedGoal = null;
      for (const id of ["coding-goal", "coding-goal-verification", "coding-clone-repo"]) $(id).value = "";
      $("coding-clone-branch").value = "main"; $("coding-clone-deps").checked = false;
      $("coding-goal-message").textContent = ""; $("coding-clone-result").textContent = ""; $("coding-goal-evidence").replaceChildren();
    }
    const busy = localBusy || state.busy || !state.connected;
    for (const id of ["coding-goal-save", "coding-goal-load", "coding-goal-setup"]) $(id).disabled = busy || !coding.enabled;
    $("coding-goal-run").disabled = busy || !coding.enabled || !matchesSaved() || !cap.execution?.enabled || !state.models?.length;
    $("coding-clone-export").disabled = busy || !state.connections?.github;
  }
  for (const id of ["coding-goal", "coding-goal-verification", "coding-publish-repo", "coding-publish-base"]) $(id).addEventListener("input", paint);
  document.addEventListener("april:state", paint); paint();
})();

/* A captured build can be exported; an existing host uses a separate review. */
(() => {
  "use strict";
  const panel = el("details", "section-card"); panel.id = "coding-site-panel";
  panel.innerHTML = `<summary>Website build and publication</summary>
    <p class="caption">Run the project's build and verification in Local work, then choose its finished static output folder. This captures exact files without running website code. Repository and branch use the publication fields below.</p>
    <label class="stack-field">Hosting build command<input id="coding-site-build" maxlength="1000" placeholder="npm ci &amp;&amp; npm run build (empty for static source)"></label>
    <div class="section-row"><button id="coding-site-prepare">Choose built site and prepare handoff</button><button id="coding-site-export" disabled>Save website handoff ZIP</button></div>
    <div class="section-row"><button id="private-share">Copy 10-minute preview link</button><button id="private-revoke">Revoke last link</button></div>
    <p class="caption" id="private-note">Requires your connected HTTPS worker. Anyone with the link can view the static preview.</p>
    <details><summary>Include an independent HTTPS host</summary>
    <p class="caption">Optional. The ZIP includes a Caddy configuration, Docker Compose and hosting instructions. DNS, a server and startup are separate. No upload occurs here.</p>
    <label>Site domain<input type="text" id="site-domain" maxlength="253" placeholder="demo.example.org"></label>
    <button id="site-live-marker">Compare managed release</button>
    <label>Audience<select id="site-access"><option value="restricted">Password required</option><option value="public">Public</option></select></label>
    <label class="check-label"><input type="checkbox" id="site-backend">Include member sign-in, SQLite data, uploads, daily page counts and release switching</label>
    <p class="caption">Server configuration and account codes are required. Only use with trusted site scripts on a dedicated domain.</p></details>
    <details><summary>Publish to your configured APRIL host</summary>
    <p class="caption">Use the domain above and the publisher key from the optional hosting setup. Each change requires native confirmation.</p>
    <div class="section-row"><button id="host-read">Read versions</button><button id="host-publish">Review live publication</button></div>
    <label>Saved builds<select id="host-builds"></select></label><button id="host-activate">Review version switch</button>
    <p id="host-status" role="status"></p></details>
    <p id="coding-site-summary" class="note" role="status"></p><div id="coding-site-files"></div>
    <details><summary>New hosting service</summary><p class="caption">The ZIP includes static files, their hashes and an optional render.yaml. Review it, publish the source to GitHub, and create a Static Site or Blueprint in your own Render account. Select public visibility and any provider charges there. APRIL has not created a service or public URL.</p><pre id="coding-site-blueprint" class="evidence-json"></pre></details>
    <details><summary>Deploy to an existing Render Static Site</summary><p class="caption">Requires connected GitHub, Render reviewed actions, a publication matching the current source and matching provider build settings. GitHub CI for the exact commit is refreshed during preparation and again after native approval; unavailable, incomplete or nonpassing checks block deployment. This rebuilds the GitHub source on Render.</p>
    <label>Existing service ID<input id="coding-site-service" maxlength="104" placeholder="srv-…"></label><button id="coding-site-review" disabled>Prepare deployment review</button>
    <pre id="coding-site-review-payload" class="evidence-json"></pre><button id="coding-site-approve" hidden>Approve deployment in native dialog</button>
    <button id="coding-site-check" hidden>Check deployment now</button><button id="coding-site-watch" hidden>Watch for up to 2 minutes</button><button id="coding-site-open" hidden>Open verified live site</button><p id="coding-site-deployment" class="note" role="status"></p>
    <h4>Observe live pages</h4><p class="caption">Enable Browser in Capabilities, then enter up to twelve checks, one per line. Use /path | visible text or prefix an exact label with button:, link: or field:. After native review APRIL opens a visible tab and checks for the text or an enabled control. Forms and sign-in flows need separate checks.</p>
    <label class="stack-field">Paths and expected text<textarea id="coding-site-page-checks" maxlength="3000" placeholder="/ | Welcome\n/about | Our team\n/contact | button: Send"></textarea></label>
    <button id="coding-site-observe" disabled>Review and check live pages</button><p id="coding-site-observation-status" class="note" role="status"></p><div id="coding-site-observations"></div></details>`;
  $("coding-dialog").querySelector(".dialog-body").append(panel);
  let scope = "", epoch = 0, checkEpoch = 0, release = null, review = null, deployment = null, liveURL = "";
  let watchTimer, watchId=0, watching=false;
  const watch=$("coding-site-watch");
  function stopWatch(){
    clearTimeout(watchTimer); watchId++; watching=false;
    watch.textContent="Watch for up to 2 minutes";
  }
  watch.closest("dialog")?.addEventListener("close",stopWatch);
  panel.addEventListener("toggle",()=>{if(!panel.open)stopWatch();});
  function reset() {
    stopWatch(); watch.hidden=true;
    epoch++; checkEpoch++; release = review = deployment = null; liveURL = "";
    for (const id of ["coding-site-summary", "coding-site-blueprint", "coding-site-review-payload", "coding-site-deployment"]) $(id).textContent = "";
    clearHost();$("coding-site-files").replaceChildren(); $("coding-site-approve").hidden = $("coding-site-check").hidden = $("coding-site-open").hidden = true;
    $("coding-site-export").disabled = $("coding-site-review").disabled = true;
    $("coding-site-observation-status").textContent = ""; $("coding-site-observations").replaceChildren();
  }
  function same(stamp) { return stamp === epoch && state.connected; }
  $("coding-site-prepare").onclick = async () => {
    reset(); const stamp = epoch;
    const value = await action(() => api().prepare_site_release($("coding-publish-repo").value.trim(), $("coding-publish-base").value.trim(), $("coding-site-build").value));
    if (!value || !same(stamp)) return;
    release = value;
    $("coding-site-summary").textContent = `${value.file_count} static files · ${value.bytes.toLocaleString()} bytes · publish directory ${value.publish_path}. Source ${value.source_digest}. Build ${value.build_digest}. ${value.note}`;
    $("coding-site-blueprint").textContent = value.blueprint;
    const detail = el("details"), list = el("pre", "evidence-json"); detail.append(el("summary", "", "Inspect captured file hashes"));
    list.textContent = value.files.map(file => `${file.path} · ${file.bytes} bytes · ${file.sha256}`).join("\n"); detail.append(list); $("coding-site-files").append(detail);
    paint();
  };
  async function privateLink(revoke){
    const stamp=epoch;
    if(!release&&!revoke){$("private-note").textContent="Choose a built site first.";return;}
    const result=await action(()=>api().private_site_link(release?.id||"",revoke));
    if(stamp===epoch&&result)$("private-note").textContent=revoke?"Link revoked.":"Link copied. Access expires ten minutes after upload begins.";
  }
  $("private-share").onclick=()=>privateLink(false);
  $("private-revoke").onclick=()=>privateLink(true);
  function clearHost(){$("host-builds").replaceChildren();$("host-status").textContent="";}
  $("site-domain").oninput=clearHost;
  async function manage(operation){
    const stamp=epoch,domain=$("site-domain").value.trim(),status=$("host-status");
    if(operation==="publish"&&!release){status.textContent="Capture the build first.";return;}
    const result=await action(()=>api().managed_site(current,domain,operation,release?.id||"",$("host-builds").value));
    if(!same(stamp)||domain!==$("site-domain").value.trim()||!result)return;
    clearHost();
    status.textContent=result.host+" · "+result.access+" · active build "+result.current;
    for(const version of result.versions)if(version!==result.current)$("host-builds").add(new Option(version,version));
  }
  $("host-read").onclick=()=>manage("status");
  $("host-publish").onclick=()=>manage("publish");
  $("host-activate").onclick=()=>manage("activate");
  $("site-live-marker").onclick=async()=>{
    if(!release){$("coding-site-summary").textContent="Capture the build first.";return;}
    const stamp=epoch,id=release.id,domain=$("site-domain").value.trim();
    const v=await action(()=>api().check_site_release(id,domain));
    if(v&&same(stamp)&&release?.id===id&&domain===$("site-domain").value.trim())
      $("coding-site-summary").textContent=(v.matched?"Build marker matches · ":"Build marker differs · ")+v.digest;
  };
  $("coding-site-export").onclick = async () => {
    if (!release) return; const stamp = epoch, id = release.id;
    const domain=$("site-domain").value.trim();
    const value = await action(() => domain?api().export_site_release(id,domain,$("site-access").value,$("site-backend").checked):api().export_site_release(id));
    if (value && same(stamp) && release?.id === id) $("coding-site-summary").textContent = `Saved ${value.name}. Archive SHA-256 ${value.sha256}. ${value.next_step}`;
  };
  $("coding-site-review").onclick = async () => {
    if (!release) return; const stamp = epoch, id = release.id, service = $("coding-site-service").value.trim();
    review = null; $("coding-site-review-payload").textContent = ""; $("coding-site-approve").hidden = true;
    const value = await action(() => api().prepare_site_deployment(id, service));
    if (!value || !same(stamp) || release?.id !== id || $("coding-site-service").value.trim() !== service) return;
    review = value; $("coding-site-review-payload").textContent = value.preview; $("coding-site-approve").hidden = false; paint();
  };
  $("coding-site-approve").onclick = async () => {
    if (!review) return; const stamp = epoch, id = review.id;
    review = null; $("coding-site-approve").hidden = true;
    const value = await action(() => api().approve_site_deployment(id));
    if (!value || !same(stamp)) return;
    stopWatch(); watch.hidden=false;
    deployment = value; liveURL = ""; $("coding-site-open").hidden = true; $("coding-site-check").hidden = false;
    checkEpoch++; $("coding-site-observation-status").textContent = ""; $("coding-site-observations").replaceChildren();
    $("coding-site-deployment").textContent = `Deployment ${value.deploy_id} started for ${value.requested_commit}. Provider state: ${value.status || "unknown"}. Check the deployment for its actual outcome.`; paint();
  };
  async function readDeployment(token) {
    if (!deployment) return;
    const stamp = epoch, id = deployment.deploy_id;
    liveURL=""; $("coding-site-open").hidden=true; paint();
    const value = await action(() => api().site_deployment_status(id));
    if (!value || !same(stamp) || deployment?.deploy_id !== id || token!==watchId) return;
    $("coding-site-deployment").textContent = `${value.deployment_succeeded ? "Exact commit is live" : "Deployment status: " + value.status} · ${value.requested_commit}. ${value.commit_matches ? "Provider commit matches." : "Provider commit has not matched the requested commit."} ${value.note}`;
    liveURL = value.deployment_succeeded && /^https:\/\//i.test(value.site_url || "") ? value.site_url : ""; $("coding-site-open").hidden = !liveURL; paint();
    return value;
  }
  $("coding-site-check").onclick = () => {stopWatch(); return readDeployment(watchId);};
  watch.onclick=async()=>{
    if(watching){stopWatch();paint();return;}
    if(!deployment)return;
    const token=++watchId, end=Date.now()+120000;
    let remaining=12;
    watching=true; watch.textContent="Stop watching"; paint();
    async function tick(){
      if(token!==watchId)return;
      if(!panel.open||!state.connected||!panel.closest("dialog")?.open){stopWatch();paint();return;}
      if(Date.now()>=end || !remaining){
        stopWatch(); $("coding-site-deployment").textContent+=" Watch ended. Check again when ready.";paint();return;
      }
      remaining--;
      const result=await readDeployment(token);
      if(token!==watchId)return;
      if(!result||!["created","queued","build_in_progress","pre_deploy_in_progress","update_in_progress","pending"].includes(result.status)){
        stopWatch();paint();return;
      }
      watchTimer=setTimeout(tick,10000);
    }
    await tick();
  };
  $("coding-site-open").onclick = () => { if (liveURL) api().open_link(liveURL); };
  $("coding-site-page-checks").addEventListener("input", () => {
    checkEpoch++; $("coding-site-observation-status").textContent = ""; $("coding-site-observations").replaceChildren(); paint();
  });
  $("coding-site-observe").onclick = async () => {
    if (!deployment || !liveURL) return;
    const stamp = epoch, checkStamp = checkEpoch, id = deployment.deploy_id;
    const lines = $("coding-site-page-checks").value.split("\n").map(line => line.trim()).filter(Boolean);
    if (!lines.length || lines.length > 12 || lines.some(line => line.indexOf("|") < 1)) {
      $("coding-site-observation-status").textContent = "Use one to twelve lines in the form /path | expected visible text."; return;
    }
    const checks = lines.map(line => {
      const split = line.indexOf("|"), path = line.slice(0, split).trim(), text = line.slice(split + 1).trim();
      const match = /^(button|link|field):\s*(.+)$/i.exec(text);
      return match ? {path, text: match[2], kind: match[1].toLowerCase()} : {path, text};
    });
    $("coding-site-observation-status").textContent = "Review the pages in the native dialog, then wait for browser observations.";
    $("coding-site-observations").replaceChildren();
    const value = await action(() => api().check_site_pages(id, checks));
    if (!same(stamp) || checkStamp !== checkEpoch || deployment?.deploy_id !== id) return;
    if (!value) { $("coding-site-observation-status").textContent = "No new website observations were recorded."; return; }
    $("coding-site-observation-status").textContent = `${value.all_matched ? "All requested page checks passed" : "Some requested items were not observed or need review"} · commit ${value.commit}. ${value.note}`;
    const table = el("table"), head = el("tr"), rows = el("tbody");
    for (const name of ["Page", "Expected text", "Observation"]) head.append(el("th", "", name));
    const thead = el("thead"); thead.append(head); table.append(thead, rows);
    for (const check of value.checks || []) {
      const row = el("tr");
      const observation = check.controls_incomplete ? "Partial control list · inspect the page" :
        check.matched ? "Observed" : check.text_truncated ? "Partial page text · inspect the page" : "Not observed";
      row.append(el("td", "", check.path), el("td", "", (check.kind && check.kind !== "text" ? check.kind + " · " : "") + check.text), el("td", "", observation));
      rows.append(row);
    }
    $("coding-site-observations").append(table);
  };
  for (const id of ["coding-site-build", "coding-publish-repo", "coding-publish-base"]) $(id).addEventListener("input", reset);
  $("coding-site-service").addEventListener("input", () => { stopWatch(); watch.hidden=true; deployment=null; liveURL=""; $("coding-site-open").hidden=$("coding-site-check").hidden=true; epoch++; review = null; $("coding-site-review-payload").textContent = ""; $("coding-site-approve").hidden = true; });
  function paint() {
    const cap = capabilities(), coding = cap.coding || {};
    const identity = (state.connected ? cap.account_scope || state.email : "") + ":" + (coding.folder || "");
    if (identity !== scope) { scope = identity; reset(); $("site-domain").value="";$("site-backend").checked=false;$("site-access").value="restricted"; $("coding-site-build").value = ""; $("coding-site-service").value = ""; $("coding-site-page-checks").value = ""; panel.open = false; }
    const busy = localBusy || state.busy || !state.connected || !coding.enabled;
    $("coding-site-prepare").disabled = busy;
    $("coding-site-export").disabled = busy || !release;
    $("coding-site-review").disabled = busy || !release;
    $("coding-site-approve").disabled = busy || !review;
    watch.disabled = !watching && (busy || !deployment);
    $("coding-site-check").disabled = busy || !deployment || watching;
    $("coding-site-open").disabled = busy || !liveURL;
    $("coding-site-observe").disabled = busy || !deployment || !liveURL || !cap.browser || !$("coding-site-page-checks").value.trim();
  }
  document.addEventListener("april:state", paint); paint();
})();
