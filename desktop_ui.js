/* Trusted native UI for opt-in desktop, browser profiles and on-device voice. */
(() => {
  let interfaceIdentity = null, interfaceGeneration = 0, lastPreferredLocale = "";
  const node = (tag, className = "", text = "") => {
    const result = document.createElement(tag);
    result.className = className;
    result.textContent = text;
    return result;
  };
  const body = $("capabilities-dialog").querySelector(".dialog-body");
  const desktop = node("section", "section-card");
  desktop.innerHTML = '<div class="section-row"><h3 class="grow">Selected Mac app</h3><button id="desktop-disable" hidden>Disconnect app</button></div><p id="desktop-status" class="note"></p><div class="field-grid"><label>Running applications · select up to four<select id="desktop-app" multiple size="5"><option value="">Refresh to list running apps</option></select></label><div class="section-row"><button id="desktop-refresh">Refresh apps</button><button id="desktop-enable" class="primary">Enable selected app</button></div></div><p class="caption">Select Desktop for a message to share this app’s Accessibility text. Actions and window images each require review. macOS Accessibility permission is required. Terminal, password managers and security settings use their own explicit workflows.</p>';
  body.prepend(desktop);

  if (!$("tool-desktop")) {
    const label = node("label", "check-label");
    const check = node("input");
    check.type = "checkbox";
    check.id = "tool-desktop";
    label.append(check, document.createTextNode(" Use the selected Mac app"));
    $("tool-browser").closest("label").after(label);
    check.addEventListener("change", paintTurnOptions);
  }
  const browserCard = $("browser-local").closest("section");
  const rememberLabel = node("label", "check-label");
  const remember = node("input");
  remember.type = "checkbox";
  remember.id = "browser-remember";
  rememberLabel.append(remember, document.createTextNode(" Remember browser sign-ins on this Mac · encrypted"));
  browserCard.append(rememberLabel);
  const liveLabel = node("label", "check-label");
  const live = node("input");
  live.type = "checkbox";
  live.id = "browser-live";
  liveLabel.append(live, document.createTextNode(" Allow live website connections to the same approved origin"));
  browserCard.append(liveLabel);
  const forget = node("button", "", "Forget browser sign-ins");
  forget.id = "browser-forget";
  browserCard.append(forget);
  $("browser-toggle").onclick = () => action(() => capabilities().browser ? api().disable_browser() :
    api().enable_browser($("browser-local").checked, remember.checked, live.checked));
  forget.onclick = () => action(() => api().clear_browser_profile());

  $("desktop-refresh").onclick = async () => {
    const generation = interfaceGeneration;
    const apps = await readAction(() => api().list_desktop_apps());
    if (!apps || generation !== interfaceGeneration || !state.connected) return;
    const selector = $("desktop-app");
    selector.replaceChildren();
    const placeholder = node("option", "", apps.length ? "Choose an app" : "No supported running app found");
    placeholder.value = "";
    selector.append(placeholder);
    for (const app of apps) {
      const option = node("option", "", app.name + " · " + app.bundle_id);
      option.value = app.id;
      selector.append(option);
    }
    paint();
  };
  $("desktop-app").onchange = () => paint();
  $("desktop-enable").onclick = () => action(() => api().enable_desktop_apps([...$("desktop-app").selectedOptions].map(option => option.value).filter(Boolean)));
  $("desktop-disable").onclick = () => action(() => api().disable_desktop());

  const voiceActions = $("voice-dialog").querySelector(".dialog-actions");
  const sendSpeech = node("button", "", "Send speech now");
  sendSpeech.id = "voice-finish";
  sendSpeech.onclick = () => directAction(() => api().finish_voice_utterance());
  voiceActions.prepend(sendSpeech);
  const voiceExtras = node("div", "section-row");
  const tune = node("button", "", "Voice settings");
  const transcribe = node("button", "", "Transcribe an audio file");
  tune.id = "voice-tune";
  transcribe.id = "voice-transcribe";
  voiceExtras.append(tune, transcribe);
  $("voice-dialog").querySelector(".dialog-body").append(voiceExtras);

  const settings = node("dialog", "workspace-dialog");
  settings.id = "voice-settings-dialog";
  settings.setAttribute("aria-labelledby", "voice-settings-title");
  settings.innerHTML = '<div class="dialog-head"><h2 id="voice-settings-title">On-device voice settings</h2><button id="voice-settings-close">Close</button></div><div class="dialog-body"><p id="voice-audio-route" class="note"></p><label class="stack-field">Mac speaking voice<select id="voice-preferred"><option value="">Automatic · match reply language</option></select></label><div class="field-grid"><label>Words per minute<input id="voice-rate" type="number" min="80" max="400" step="5"></label><label>Playback volume<input id="voice-volume" type="number" min="0" max="1" step="0.1"></label><label>Finish after silence (seconds)<input id="voice-silence" type="number" min="0.4" max="4" step="0.1"></label><label>Initial listening timeout (seconds)<input id="voice-wait" type="number" min="5" max="60" step="1"></label></div><label class="stack-field">Preferred recognition language<select id="voice-preferred-locale"></select></label><p class="caption">Recognition stays on this Mac. Replies pause the microphone; use Interrupt reply to speak again. Additional voices and dictation languages can be installed in macOS System Settings.</p><div id="voice-settings-error" class="inline-error" role="status"></div><button id="voice-settings-save" class="primary">Save voice settings</button></div>';
  document.body.append(settings);
  $("voice-settings-close").onclick = () => settings.close();
  tune.onclick = async () => {
    const generation = interfaceGeneration;
    const result = await readAction(() => api().voice_settings());
    if (!result || generation !== interfaceGeneration || !state.connected) return;
    const value = result.settings;
    const select = $("voice-preferred");
    select.replaceChildren();
    const defaultVoice = node("option", "", "Automatic · match reply language");
    defaultVoice.value = "";
    select.append(defaultVoice);
    for (const voice of result.voices || []) {
      const option = node("option", "", voice.name + (voice.locale ? " · " + voice.locale : ""));
      option.value = voice.id;
      select.append(option);
    }
    select.value = value.voice;
    $("voice-rate").value = value.rate;
    $("voice-volume").value = value.volume;
    $("voice-silence").value = value.silence_seconds;
    $("voice-wait").value = value.initial_timeout;
    const locale = $("voice-preferred-locale");
    locale.replaceChildren();
    const supported = [...new Set([value.locale, ...(result.locales || []).map(item => item.locale)])];
    for (const name of supported) {
      const option = node("option", "", name);
      option.value = name;
      locale.append(option);
    }
    locale.value = value.locale;
    $("voice-audio-route").textContent = result.audio_route + (result.speech?.notice ? " " + result.speech.notice : "");
    $("voice-settings-error").textContent = "";
    settings.showModal();
  };
  $("voice-settings-save").onclick = async () => {
    const generation = interfaceGeneration;
    const value = {voice: $("voice-preferred").value, rate: Number($("voice-rate").value), volume: Number($("voice-volume").value),
      silence_seconds: Number($("voice-silence").value), initial_timeout: Number($("voice-wait").value), locale: $("voice-preferred-locale").value};
    const saved = await action(() => api().save_voice_settings(value));
    if (saved && generation === interfaceGeneration && state.connected) {
      let option = [...$("voice-locale").options].find(item => item.value === saved.locale);
      if (!option) {
        option = node("option", "", saved.locale);
        option.value = saved.locale;
        $("voice-locale").append(option);
      }
      $("voice-locale").value = saved.locale;
      settings.close();
    } else $("voice-settings-error").textContent = uiError || "The voice settings could not be saved.";
  };
  transcribe.onclick = async () => {
    const generation = interfaceGeneration;
    const result = await action(() => api().transcribe_audio($("voice-locale").value));
    if (!result || generation !== interfaceGeneration || !state.connected) return;
    const input = $("input");
    input.value += (input.value ? "\n\n" : "") + "Audio transcript · " + result.name + "\n" + result.text;
    input.dispatchEvent(new Event("input", {bubbles: true}));
    $("voice-dialog").close();
    input.focus();
    paintControls();
  };

  function paint() {
    const cap = capabilities();
    const busy = localBusy || state.busy;
    const who = state.connected ? (cap.account_scope || state.email) : null;
    if (who !== interfaceIdentity) {
      interfaceIdentity = who;
      ++interfaceGeneration;
      lastPreferredLocale = "";
      const option = node("option", "", "Refresh to list running apps");
      option.value = "";
      $("desktop-app").replaceChildren(option);
      $("tool-desktop").checked = false;
      remember.checked = live.checked = false;
      if (settings.open) settings.close();
    }
    const info = cap.desktop || {};
    $("desktop-status").textContent = info.enabled ? "Connected · " + info.application + (info.applications?.length > 1 ? " · " + info.applications.length + " granted apps" : "") + (info.window ? " · " + info.window : "") :
      info.available ? "Choose up to four running apps for this session." : "Desktop control requires APRIL on macOS.";
    $("desktop-disable").hidden = !info.enabled;
    for (const id of ["desktop-refresh", "desktop-app", "desktop-disable"])
      $(id).disabled = busy || !state.connected || !info.available;
    $("desktop-enable").disabled = busy || !state.connected || !info.available || !$("desktop-app").value;
    $("tool-desktop").disabled = busy || !state.connected || !info.enabled;
    if (!info.enabled || !state.connected) $("tool-desktop").checked = false;
    remember.disabled = busy || !!cap.browser;
    live.disabled = busy || !!cap.browser;
    forget.disabled = busy || !state.connected;
    const browser = cap.browser_session || {};
    if (browser.enabled) {
      $("browser-status").textContent = "Connected · " + browser.tabs + " tabs · " + browser.downloads + " downloads" +
        (browser.remember_signins ? " · encrypted sign-in storage" : " · temporary sign-ins") +
        (browser.persistence_error ? "\n" + browser.persistence_error : "");
    }
    const voice = cap.voice || {};
    sendSpeech.disabled = !voice.active || !["listening","holding"].includes(voice.state) || !voice.text;
    tune.disabled = transcribe.disabled = busy || !state.connected || !!voice.active;
    const preferred = cap.voice_preferences?.locale;
    if (preferred && preferred !== lastPreferredLocale && !voice.active) {
      lastPreferredLocale = preferred;
      if (![...$("voice-locale").options].some(item => item.value === preferred)) {
        const option = node("option", "", preferred);
        option.value = preferred;
        $("voice-locale").append(option);
      }
      $("voice-locale").value = preferred;
    }
  }
  document.addEventListener("april:state", paint);
  paint();
})();
