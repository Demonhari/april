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
  let owner;
  document.addEventListener('april:state', () => {
    const current = state.connected ? capabilities().account_scope || state.email : null;
    if (current !== owner) { owner = current; $('oauth-provider-result').textContent = ''; $('oauth-provider-writes').checked = false; }
    for (const id of ['oauth-provider', 'oauth-provider-writes', 'oauth-provider-template', 'oauth-provider-connect', 'oauth-provider-health'])
      $(id).disabled = !state.connected || localBusy || state.busy;
  });
})();
