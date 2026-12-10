/* Registered-provider sign-in and content-free connection status. */
(() => {
  const root = document.createElement('section');
  root.className = 'section-card';
  root.innerHTML = '<h3>Provider sign-in</h3><p class="note">Connect a registered Slack, Notion, Dropbox or Microsoft app using its native-selected client configuration. Supported expiring sessions renew automatically. Existing manual-token connections remain available.</p><div class="field-grid"><label>Provider<select id="oauth-provider"><option value="slack">Slack</option><option value="notion">Notion</option><option value="dropbox">Dropbox</option><option value="microsoft">Microsoft 365</option></select></label><label class="check-label"><input id="oauth-provider-writes" type="checkbox"> Enable separately reviewed actions</label></div><div class="section-row"><button id="oauth-provider-template">Save setup template</button><button id="oauth-provider-connect" class="primary">Sign in with registered app</button><button id="oauth-provider-health">Connection status</button></div><p class="caption">Register the displayed callback with the provider. Client configuration and secrets stay native; they are never sent to the conversation.</p><pre id="oauth-provider-result" class="note"></pre>';
  $('connections-dialog').querySelector('.settings-form').insertBefore(root, $('connections-close'));
  $('oauth-provider-template').onclick = () => action(() => api().export_provider_setup($('oauth-provider').value));
  $('oauth-provider-connect').onclick = async () => {
    const result = await action(() => api().connect_oauth_app($('oauth-provider').value, $('oauth-provider-writes').checked));
    if (result) $('oauth-provider-result').textContent = 'Connected. ' + (result.refresh_available ? 'Token renewal is available.' : 'Reconnect when the provider session expires.');
  };
  $('oauth-provider-health').onclick = async () => {
    const result = await readAction(() => api().connection_health($('oauth-provider').value));
    if (result) $('oauth-provider-result').textContent = JSON.stringify(result, null, 2);
  };
  let healthPending = false;
  const live = el('button', '', 'Check connection now'); live.id = 'oauth-provider-check';
  $('oauth-provider-health').parentElement.append(live);
  live.onclick = async () => {
    if (healthPending) return;
    healthPending = true; live.disabled = true;
    const provider = $('oauth-provider').value;
    try {
      const result = await readAction(() => api().check_connection(provider));
      if (result && $('oauth-provider').value === provider) $('oauth-provider-result').textContent = result.note + (result.checked_at ? '\nChecked ' + new Date(result.checked_at * 1000).toLocaleString() : '');
    } finally { healthPending = false; live.disabled = !state.connected || localBusy; }
  };
  let owner;
  document.addEventListener('april:state', () => {
    const current = state.connected ? capabilities().account_scope || state.email : null;
    if (current !== owner) { owner = current; $('oauth-provider-result').textContent = ''; $('oauth-provider-writes').checked = false; }
    for (const id of ['oauth-provider', 'oauth-provider-writes', 'oauth-provider-template', 'oauth-provider-connect', 'oauth-provider-health'])
      $(id).disabled = !state.connected || localBusy || state.busy;
    live.disabled = !state.connected || localBusy || healthPending;
  });
})();

/* One explicit setup journey. Opening it reads local status; live probes run only
   after a user click and no runtime/download is launched by the WebView. */
(() => {
  'use strict';
  const dialog = el('dialog', 'workspace-dialog'); dialog.id = 'setup-dialog';
  dialog.innerHTML = `<div class="dialog-head"><h2>Set up APRIL</h2><button id="setup-close">Close</button></div><div class="dialog-body">
    <section class="section-card"><h3>1. ChatGPT account</h3><p id="setup-account" class="note"></p><p class="caption">A completed conversation confirms that inference works with the selected model. Connected ChatGPT apps are authorized separately below.</p></section>
    <section class="section-card"><h3>2. Local coding</h3><p id="setup-runtime" class="note"></p><p class="caption">Choose a project, prepare its environment, then enable the restricted coding runtime.</p>
      <div class="section-row"><button id="setup-choose-project">Choose project</button><button id="setup-runtime-install">Save Codex installer</button><button id="setup-runtime-enable">Enable for this project</button><button id="setup-readiness">Check readiness</button></div>
      <label class="check-label"><input id="setup-install-scripts" type="checkbox"> Allow package install and build scripts in the exported setup program</label>
      <div class="section-row"><button id="setup-dependencies">Save dependency setup</button><button id="setup-smoke">Run sandbox smoke check</button><button id="setup-code-open">Open coding workspace</button></div>
      <p class="caption">Setup programs are inspected and run separately in Terminal. They ask before downloading. Project setup supports locked npm packages and ordinary Python requirements; the coding sandbox keeps its network restrictions.</p><p id="setup-runtime-result" class="note" role="status"></p>
    </section>
    <section class="section-card"><h3>3. Connected apps</h3><div class="field-grid"><label>Provider<select id="setup-provider"></select></label><label class="check-label"><input type="checkbox" id="setup-provider-writes"> Enable separately reviewed actions</label></div>
      <div class="section-row"><button id="setup-provider-guide">Show setup steps</button><button id="setup-provider-template">Save client template</button><button id="setup-provider-connect">Connect</button><button id="setup-provider-check">Check selected connection</button><button id="setup-provider-check-all">Check all connected apps</button></div>
      <div id="setup-provider-guide-result"></div><div id="setup-provider-status"></div>
      <p class="caption">Checks make a small read request to the providers you select. Results contain no account profile, messages, documents or credentials. A successful check does not grant access to every resource or prove write permission.</p>
    </section><button id="setup-refresh">Refresh local status</button></div>`;
  document.body.append(dialog);
  const open = el('button', '', 'Setup'); open.id = 'setup-open'; $('account-actions').append(open);
  const labels = {github:'GitHub',render:'Render',gmail:'Gmail',drive:'Google Drive',calendar:'Google Calendar',slack:'Slack',notion:'Notion',dropbox:'Dropbox',microsoft:'Microsoft 365',linear:'Linear',clickup:'ClickUp'};
  const oauth = new Set(['slack','notion','dropbox','microsoft']);
  for (const [id, label] of Object.entries(labels)) { const option = el('option', '', label); option.value = id; $('setup-provider').append(option); }
  let account = null, generation = 0, overview = null, checking = false;
  const currentGeneration = saved => saved === generation && state.connected;
  const selected = () => $('setup-provider').value;
  $('setup-close').onclick = () => dialog.close();
  async function refresh() {
    const saved = generation, result = await readAction(() => api().setup_overview());
    if (!result || !currentGeneration(saved)) return;
    overview = result; renderStatus(); paint();
  }
  function renderStatus() {
    const root = $('setup-provider-status'); root.replaceChildren();
    for (const row of overview?.providers || []) {
      const line = el('div', 'connection-row'), text = el('div');
      text.append(el('strong', '', row.label));
      const check = row.last_check;
      text.append(el('p', 'caption', !row.connected ? 'Not connected' : !check ? 'Connected · live check pending' :
        (check.live_verified ? 'Last read succeeded' : check.state.replaceAll('_', ' ')) + ' · ' + new Date(check.checked_at * 1000).toLocaleString()));
      if (check?.note) text.append(el('p', 'caption', check.note));
      line.append(text); root.append(line);
    }
  }
  open.onclick = () => { dialog.showModal(); refresh(); };
  $('setup-refresh').onclick = refresh;
  $('setup-choose-project').onclick = async () => { if (await action(() => api().enable_code_workspace())) await refresh(); };
  $('setup-runtime-enable').onclick = async () => { if (await action(() => api().enable_code_execution())) await refresh(); };
  async function savedSetup(method) {
    const saved = generation, result = await action(method);
    if (result?.saved && currentGeneration(saved)) $('setup-runtime-result').textContent = 'Saved ' + result.name + '. ' + result.next_step;
  }
  $('setup-runtime-install').onclick = () => savedSetup(() => api().export_runtime_bootstrap());
  $('setup-dependencies').onclick = () => savedSetup(() => api().export_dependency_bootstrap($('setup-install-scripts').checked));
  $('setup-readiness').onclick = async () => {
    const saved = generation, result = await action(() => api().code_readiness());
    if (!result || !currentGeneration(saved)) return;
    $('setup-runtime-result').textContent = [result.runtime?.protocol_compatible ? 'Required Codex protocol is available.' : result.runtime?.setup_error || result.runtime?.next_step,
      result.same_workspace ? 'Coding and execution use the same project.' : 'Enable Local work for this selected project.',
      ...(result.setup || []).map(item => item.name + ': ' + (item.present ? 'environment directory present' : 'setup may be needed') + '\n' + item.command),
      'A successful live command and project tests are still needed.'].filter(Boolean).join('\n\n');
    await refresh();
  };
  $('setup-code-open').onclick = () => { dialog.close(); $('coding-open').click(); };
  $('setup-smoke').onclick = async () => {
    const saved = generation;
    if (!current) { const id = await action(() => api().new_chat(false, '')); if (!id || !currentGeneration(saved)) return; current = id; version++; snapshot = ''; }
    const result = await action(() => api().run_code_task(current,
      'Run only python3 -I -c \'print("APRIL sandbox smoke check")\' in this selected workspace. Do not edit files. Report the actual command, captured output and exit code. This checks live execution, not every sandbox boundary or project dependency.', model()), true);
    if (result && currentGeneration(saved)) dialog.close();
  };
  $('setup-provider').onchange = () => { $('setup-provider-guide-result').replaceChildren(); $('setup-provider-writes').checked = false; paint(); };
  $('setup-provider-guide').onclick = async () => {
    const saved = generation, provider = selected(), result = await readAction(() => api().provider_setup_guide(provider));
    if (!result || !currentGeneration(saved) || selected() !== provider) return;
    const root = $('setup-provider-guide-result'); root.replaceChildren();
    const list = el('ol'); for (const step of result.steps) list.append(el('li', '', step)); root.append(list);
    if (result.callback) root.append(el('p', 'caption', 'Default callback: ' + result.callback));
    if (result.read_scopes?.length) root.append(el('p', 'caption', 'Read scopes: ' + result.read_scopes.join(', ')));
    root.append(el('p', 'caption', result.note));
  };
  $('setup-provider-template').onclick = () => action(() => api().export_provider_setup(selected()));
  $('setup-provider-connect').onclick = async () => {
    const provider = selected(), writes = $('setup-provider-writes').checked;
    if (await action(() => oauth.has(provider) ? api().connect_oauth_app(provider, writes) : api().connect_app(provider, writes))) await refresh();
  };
  async function check(providers) {
    if (checking || !providers.length) return;
    checking = true; paint();
    try { await readAction(() => api().check_connections(providers)); await refresh(); }
    finally { checking = false; paint(); }
  }
  $('setup-provider-check').onclick = () => check([selected()]);
  $('setup-provider-check-all').onclick = () => check((overview?.providers || []).filter(row => row.connected).map(row => row.provider));
  function paint() {
    const who = state.connected ? capabilities().account_scope || state.email : null;
    if (who !== account) {
      account = who; generation++; overview = null;
      $('setup-runtime-result').textContent = ''; $('setup-provider-status').replaceChildren(); $('setup-provider-guide-result').replaceChildren();
      $('setup-install-scripts').checked = $('setup-provider-writes').checked = false;
      if (!state.connected) dialog.close();
    }
    const busy = !state.connected || localBusy || state.busy, runtime = capabilities().execution || {}, code = capabilities().coding || {};
    open.disabled = !state.connected || localBusy;
    $('setup-account').textContent = state.connected ? 'Signed in · ' + (state.models?.length || 0) + ' models discovered' : 'Continue with ChatGPT first.';
    $('setup-runtime').textContent = (runtime.available ? 'Codex executable found' : 'Codex is not installed or not discoverable') + (code.enabled ? ' · Project: ' + code.folder : ' · Choose a project');
    for (const id of ['setup-choose-project','setup-runtime-install','setup-provider-connect','setup-provider-writes','setup-provider-template','setup-install-scripts']) $(id).disabled = busy;
    for (const id of ['setup-dependencies','setup-runtime-enable','setup-readiness']) $(id).disabled = busy || !code.enabled;
    $('setup-runtime-enable').disabled = busy || !code.enabled || !runtime.available;
    $('setup-smoke').disabled = busy || !code.enabled || !runtime.enabled || !state.models?.length;
    $('setup-code-open').disabled = busy;
    $('setup-provider-template').disabled = busy || !oauth.has(selected());
    if (['linear','clickup'].includes(selected())) { $('setup-provider-writes').checked = false; $('setup-provider-writes').disabled = true; }
    for (const id of ['setup-provider-check','setup-provider-check-all','setup-refresh','setup-provider-guide']) $(id).disabled = !state.connected || localBusy || checking;
    $('setup-provider-check-all').disabled ||= !(overview?.providers || []).some(row => row.connected);
    $('setup-provider').disabled = !state.connected || checking;
  }
  document.addEventListener('april:state', paint); paint();
})();
