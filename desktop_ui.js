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
  desktop.innerHTML = '<div class="section-row"><h3 class="grow">Selected Mac apps</h3><button id="desktop-disable" hidden>Disconnect apps</button></div><p id="desktop-status" class="note"></p><div class="field-grid"><label>Running applications · select up to four<select id="desktop-app" multiple size="5"><option value="">Refresh to list running apps</option></select></label><div class="section-row"><button id="desktop-refresh">Refresh apps</button><button id="desktop-enable" class="primary">Enable selected apps</button></div></div><p class="caption">Select Desktop for a message to discover the selected apps and inspect the active window’s Accessibility text. APRIL can search current controls and recover fresh evidence after an uncertain action. Switching apps or windows, changing controls and sharing window images each require review. macOS Accessibility permission is required. Terminal, password managers and security settings use their own explicit workflows.</p>';
  body.prepend(desktop);
  const guideLabel=node("label","check-label"), guide=node("input");
  guide.id="desktop-guide";guide.type="checkbox";
  guideLabel.append(guide,document.createTextNode("Allow ten-second visual guides when enabling these apps"));
  desktop.append(guideLabel,node("p","caption","Keep the control visible and ask APRIL to point it out. The blue outline allows clicks to pass through to the app."));
  const hideGuide=node("button","","Clear visual guide");
  hideGuide.id="desktop-guide-clear";hideGuide.hidden=true;
  hideGuide.onclick=()=>directAction(()=>api().clear_desktop_guide());
  $("turn-summary").after(hideGuide);
  const shot=node("button","","Attach app window + text"), preview=node("pre","evidence-json");
  shot.id="desktop-appshot";preview.style.maxHeight="180px";preview.style.overflow="auto";
  desktop.append(shot,preview);
  const routine=node("details"), query=node("input"), focus=node("input");
  const runWindows=node("button","primary","Run workflow"), saveWindows=node("button","","Keep for this session");
  const presets=node("div","section-row"), report=node("div","caption"), apps=node("p","caption");
  routine.id="window-workflow";
  query.id="window-query";query.placeholder="All visible windows";query.maxLength=100;
  focus.type="checkbox";focus.id="window-focus";
  const filter=node("label","stack-field","Window title contains"), raise=node("label","check-label");
  filter.append(query);
  raise.append(focus,document.createTextNode("Bring each match forward after native review"));
  runWindows.id="window-run";
  const controls=node("div","section-row");
  controls.append(runWindows,saveWindows);
  report.setAttribute("role","status");
  routine.append(node("summary","","Window workflows"),apps,filter,raise,
    node("p","caption","Scans up to 30 windows per granted app on this Mac. Focus needs one match per app. Disconnect apps to stop. No typing, uploads or automatic retries."),
    controls,presets,report);
  desktop.append(routine);
  let scopeKey="",inFlight=false;
  const grantList=()=>capabilities().desktop?.applications||[];
  function paintWorkflow(){
    const list=grantList();
    const valid=state.connected&&!state.private_chat&&!state.temporary&&capabilities().desktop?.enabled&&list.length;
    const next=valid?JSON.stringify([capabilities().account_scope||state.email,list.map(item=>item.id)]):"";
    if(scopeKey!==next){
      scopeKey=next;
      query.value="";focus.checked=false;
      presets.replaceChildren();report.replaceChildren();routine.open=false;
    }
    routine.hidden=!valid;
    apps.textContent=valid?"In order · "+list.map(item=>item.name).join(" → "):"";
    runWindows.disabled=saveWindows.disabled=inFlight||!valid||!!state.global_busy||!!localBusy;
  }
  saveWindows.onclick=()=>{
    if(presets.childElementCount>=8){report.textContent="Remove a shortcut before keeping another.";return;}
    const phrase=query.value.trim(),bring=focus.checked;
    if(bring&&!phrase){report.textContent="Enter a window title for focus mode.";return;}
    const pair=node("span"),use=node("button","",(bring?"Focus · ":"Find · ")+(phrase||"All windows"));
    const remove=node("button","","×");
    remove.setAttribute("aria-label","Remove "+use.textContent);
    remove.onclick=()=>pair.remove();
    use.onclick=()=>{query.value=phrase;focus.checked=bring;runWindows.click();};
    pair.append(use,remove);presets.append(pair);
  };
  runWindows.onclick=async()=>{
    if(inFlight||!scopeKey)return;
    const token=scopeKey,ids=grantList().map(item=>item.id),phrase=query.value.trim(),bring=focus.checked;
    if(bring&&!phrase){report.textContent="Enter a window title for focus mode.";return;}
    inFlight=true;paintWorkflow();report.textContent="Checking selected windows…";
    try{
      const rows=await readAction(()=>api().desktop_window_workflow(ids,phrase,bring));
      if(scopeKey!==token)return;
      report.replaceChildren();
      if(Array.isArray(rows)){
        for(const row of rows)report.append(node("p","",[row.app,row.status,...row.matches].join(" · ")));
      }else report.textContent=uiError||"Workflow stopped.";
    }finally{inFlight=false;paintWorkflow();}
  };
  document.addEventListener("april:state",paintWorkflow);
  paintWorkflow();
  shot.onclick=async()=>{
    const value=await action(()=>api().capture_appshot());
    preview.textContent=value?.preview||uiError||"";
  };
  document.addEventListener("april:state",()=>{
    shot.disabled=!capabilities().desktop?.enabled||localBusy||state.busy;
    if(!state.connected||!(state.pending_files||[]).some(r=>r.name==="Window text.txt"))preview.textContent="";
  });
  document.addEventListener("keydown",event=>{
    if(event.metaKey&&event.shiftKey&&event.code==="KeyI"&&!event.repeat&&!shot.disabled){
      event.preventDefault();shot.click();
    }
  });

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
  const side=node("button","","Enable side chat");
  side.id="browser-side-chat";
  side.onclick=()=>action(()=>api().configure_side_chat(capabilities().side_chat?null:model()),true);
  browserCard.append(side,node("p","caption","Chrome and Edge · Requires the APRIL Side Chat extension and native host. Approve each selected excerpt and reply on this Mac."));
  document.addEventListener("april:state",()=>{
    side.disabled=!state.connected||localBusy||(!capabilities().side_chat&&!model());
    side.textContent=capabilities().side_chat?"Disconnect side chat":"Enable side chat";
  });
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
  const host=node("button","","Use my hosted browser");
  host.id="browser-hosted";
  const manual=node("button","","Pause for password manager");
  manual.id="browser-manual";
  const hostNote=node("p","caption","");
  browserCard.append(forget,manual,host,hostNote);
  const modes=node("details");
  modes.innerHTML='<summary>Interactive hosting</summary><p class="caption">Requires --interactive on your dedicated graphical browser host. Take over in its private desktop. Forms and files require review.</p><label><input id="host-interact" type="checkbox"> Allow interactive hosting</label><label><input id="host-remember" type="checkbox"> Remember remote sign-ins for this host</label><input id="host-name" placeholder="Verified SSH hostname"><button id="host-forget">Forget remote sign-ins</button>';
  const ssh=node("details");
  ssh.innerHTML='<summary>Start a private browser over SSH</summary><p class="caption">Requires node and the APRIL browser script in ~/april-browser on your trusted host. The browser and its private tunnel run for up to one hour. No saved profile.</p><label class="stack-field">SSH destination<input id="browser-ssh-address" placeholder="ssh://user@hostname" autocomplete="off" spellcheck="false"></label><label class="check-label"><input id="browser-ssh-interactive" type="checkbox"> Interactive mode on a private graphical desktop</label><button id="browser-ssh-connect">Review and start browser</button>';
  browserCard.insertBefore(ssh,host);
  browserCard.insertBefore(modes,host);
  $("browser-ssh-connect").onclick=()=>action(()=>api().connect_browser_host($("browser-ssh-address").value.trim(),$("browser-ssh-interactive").checked));
  const hostName=()=>$("host-name").value.trim().toLowerCase();
  $("host-forget").onclick=()=>action(()=>api().forget_hosted_profile(hostName()));
  host.onclick=()=>action(()=>api().enable_hosted_browser($("host-interact").checked,$("host-remember").checked,hostName()));
  manual.onclick=async()=>{
    if(await action(()=>api().manual_browser_signin()))$("capabilities-dialog").close();
  };
  const renderBrowserMode=()=>{
    const session=capabilities().browser_session;
    host.disabled=!!capabilities().browser||!state.connected||localBusy||state.busy;
    $("browser-ssh-connect").disabled=host.disabled;
    manual.disabled=!session?.tabs||(session.hosted&&!session.interactive)||!!session.handoff;
    if(session?.managed_host){
      hostNote.textContent=!session.host_connected?"SSH browser disconnected. Disable Browser and reconnect.":session.interactive?"Private SSH session · complete sign-in on your trusted desktop.":"Private SSH session · public pages only.";
      return;
    }
    hostNote.textContent=session?.interactive?"Interactive hosting · take over in the host desktop during a pause.":session?.hosted?"Hosted session · public pages only. Disable Browser to disconnect.":"Hosted browsing requires your own isolated Chromium server and private SSH tunnel.";
  };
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
  $("desktop-enable").onclick = () => {
    const apps=[...$("desktop-app").selectedOptions].map(option => option.value).filter(Boolean);
    const requested=guide.checked;
    guide.checked=false;
    return action(() => requested ? api().enable_desktop_apps(apps,true) : api().enable_desktop_apps(apps));
  };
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
  const dictate=node("button","","Dictate a message");dictate.id="voice-dictate";
  const longDictate=node("button","","Continuous dictation · 20 min");longDictate.id="voice-dictate-long";
  voiceExtras.append(tune, transcribe,dictate,longDictate);
  const clip=node("details","section-card");
  clip.innerHTML=`<summary>Transcribe part of a video or audio file on this Mac</summary>
    <p class="caption">Choose up to five minutes of speech. Video up to 10 minutes or audio up to 20 minutes. Requires FFmpeg, FFprobe and an installed on-device speech language. Only reviewed text can be added to your message.</p>
    <div class="field-grid"><label>Start in seconds<input id="clip-start" type="number" min="0" max="1199" required value="0"></label>
    <label>Length in seconds<input id="clip-length" type="number" min="1" max="300" required value="60"></label></div>
    <button id="clip-select">Choose recording and transcribe locally</button>`;
  $("voice-dialog").querySelector(".dialog-body").append(voiceExtras,clip);

  const settings = node("dialog", "workspace-dialog");
  settings.id = "voice-settings-dialog";
  settings.setAttribute("aria-labelledby", "voice-settings-title");
  settings.innerHTML = '<div class="dialog-head"><h2 id="voice-settings-title">On-device voice settings</h2><button id="voice-settings-close">Close</button></div><div class="dialog-body"><p id="voice-audio-route" class="note"></p><label class="stack-field">Mac speaking voice<select id="voice-preferred"><option value="">Automatic · match reply language</option></select></label><div class="field-grid"><label>Words per minute<input id="voice-rate" type="number" min="80" max="400" step="5"></label><label>Playback volume<input id="voice-volume" type="number" min="0" max="1" step="0.1"></label><label>Finish after silence (seconds)<input id="voice-silence" type="number" min="0.4" max="4" step="0.1"></label><label>Initial listening timeout (seconds)<input id="voice-wait" type="number" min="5" max="60" step="1"></label></div><label class="stack-field">Preferred recognition language<select id="voice-preferred-locale"></select></label><p class="caption">Recognition stays on this Mac. Replies pause the microphone; use Interrupt reply to speak again. Additional voices and dictation languages can be installed in macOS System Settings.</p><div id="voice-settings-error" class="inline-error" role="status"></div><button id="voice-settings-save" class="primary">Save voice settings</button></div>';
  document.body.append(settings);
  const deviceBox=node("div","field-grid");
  $("voice-audio-route").after(deviceBox);
  const pitch=node("label","","Pitch · 1 is natural");
  pitch.innerHTML+=' <input id="voice-pitch" type="number" min="0.7" max="1.4" step="0.05">';
  $("voice-volume").parentElement.after(pitch);
  function paintDevices(devices){
    deviceBox.replaceChildren();
    for(const direction of ["input","output"]){
      const choices=devices?.[direction];
      if(!choices?.length)continue;
      const label=node("label","stack-field",direction==="input"?"Mac microphone":"Mac playback");
      const menu=node("select"),apply=node("button","","Set Mac "+direction);
      menu.id="voice-device-"+direction;
      for(const device of choices){
        const option=node("option","",device.name);
        option.value=device.token;option.selected=device.selected;menu.append(option);
      }
      menu.onchange=()=>{apply.disabled=choices.some(d=>d.selected&&d.token===menu.value);};
      menu.onchange();
      apply.onclick=async()=>{
        const generation=interfaceGeneration;
        apply.disabled=true;
        const result=await action(()=>api().choose_voice_device(direction,menu.value));
        if(generation!==interfaceGeneration||!settings.open)return;
        if(result)paintDevices(result);
        else {$("voice-settings-error").textContent=uiError||"Reopen settings and try again.";menu.onchange();}
      };
      label.append(menu,apply);deviceBox.append(label);
    }
  }
  $("voice-settings-close").onclick = () => settings.close();
  tune.onclick = async () => {
    const generation = interfaceGeneration;
    const result = await readAction(() => api().voice_settings());
    if (!result || generation !== interfaceGeneration || !state.connected) return;
    const value = result.settings;
    const select = $("voice-preferred");
    select.replaceChildren();
    const defaultVoice = node("option", "", "Automatic · prefer female voices in the reply language");
    defaultVoice.value = "";
    select.append(defaultVoice);
    for (const voice of result.voices || []) {
      const quality=voice.quality>=3?" · Premium":voice.quality>=2?" · Enhanced":voice.modern?"":" · Legacy";
      const option = node("option", "", voice.name + (voice.locale ? " · " + voice.locale : "")+quality);
      option.value = voice.id;
      select.append(option);
    }
    select.value = value.voice;
    $("voice-rate").value = value.rate;
    $("voice-pitch").value = value.pitch??1;
    paintDevices(result.devices);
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
      pitch: Number($("voice-pitch").value),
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
  const transcriptDialog=node("dialog","workspace-dialog");transcriptDialog.id="audio-transcript-review";
  transcriptDialog.innerHTML='<div class="dialog-head"><h2>Review audio transcript</h2><button id="audio-transcript-close">Close</button></div><div class="dialog-body"><p id="audio-transcript-info" class="note"></p><textarea id="audio-transcript-text" rows="12" maxlength="100000" aria-label="Review and edit transcript"></textarea><p class="caption">Recognized locally. Check the wording before adding it to a message. Nothing is sent automatically.</p><button id="audio-transcript-use" class="primary">Add reviewed transcript to composer</button></div>';
  document.body.append(transcriptDialog);
  let audioReview=null,audioRequest=null;
  function addDraft(text){const input=$("input");input.value+=(input.value?"\n\n":"")+text;input.dispatchEvent(new Event("input",{bubbles:true}));input.focus();paintControls();}
  function discardAudioReview(){audioReview=null;$("audio-transcript-text").value="";$("audio-transcript-info").textContent="";}
  $("audio-transcript-close").onclick=()=>{discardAudioReview();transcriptDialog.close();};
  transcriptDialog.addEventListener("cancel",discardAudioReview);
  transcriptDialog.addEventListener("close",()=>{if(!transcriptDialog.open)discardAudioReview();});
  // Closing and reopening Voice must not revive a selection still being
  // transcribed. The native operation remains bounded and local; its result is
  // discarded unless this exact review request is still open.
  // The native close event is queued. Invalidate in the initiating click or
  // Escape event, before any promise can settle or this dialog can reopen.
  const voiceDialog=$("voice-dialog"),discardAudioRequest=()=>{audioRequest=null;};
  voiceDialog.querySelector('[data-close="voice-dialog"]').addEventListener("click",discardAudioRequest,true);
  voiceDialog.addEventListener("cancel",discardAudioRequest);
  voiceDialog.addEventListener("close",()=>{if(!voiceDialog.open)discardAudioRequest();});
  $("audio-transcript-text").oninput=()=>paint();
  $("audio-transcript-use").onclick=()=>{
    if(!audioReview||!state.connected||audioReview.generation!==interfaceGeneration||audioReview.chat!==current||localBusy||state.busy)return;
    const text=$("audio-transcript-text").value.trim();if(!text)return;
    const source=audioReview.result;
    const label="Audio transcript · "+source.name+(source.start===undefined?"":" · from "+source.start+"s for "+source.seconds+"s")+" (reviewed text)";
    discardAudioReview();transcriptDialog.close();addDraft(label+"\n"+text);
  };
  transcribe.onclick = () => beginTranscription(false);
  $("clip-select").onclick=()=>{
    if($("clip-start").reportValidity() && $("clip-length").reportValidity())beginTranscription(true);
  };
  async function beginTranscription(useClip) {
    const request={generation:interfaceGeneration,chat:current};audioRequest=request;
    const result = await action(() => useClip ?
      api().transcribe_clip($("voice-locale").value,Number($("clip-start").value),Number($("clip-length").value)) :
      api().transcribe_audio($("voice-locale").value));
    if (!result || audioRequest!==request || request.generation !== interfaceGeneration || !state.connected || request.chat!==current || !$("voice-dialog").open) return;
    audioRequest=null;audioReview={...request,result};
    $("audio-transcript-info").textContent=result.name+(result.start===undefined?"":" · start "+result.start+"s")+" · "+result.seconds+" seconds · "+result.locale+" · SHA-256 "+result.sha256;
    $("audio-transcript-text").value=result.text;
    $("voice-dialog").close();transcriptDialog.showModal();
  };

  const dictationDialog=node("dialog","workspace-dialog");dictationDialog.id="dictation-dialog";
  dictationDialog.innerHTML='<div class="dialog-head"><h2>Dictate a message</h2><button id="dictation-close">Discard</button></div><div class="dialog-body"><p id="dictation-status" role="status" class="note"></p><div id="dictation-text" class="voice-transcript" aria-live="polite"></div><p class="caption">Speech stays on your Mac. Finish recording and review before adding the text to the composer.</p><div class="dialog-actions"><button id="dictation-finish">Finish recording</button><button id="dictation-use" class="primary">Use transcript</button></div></div>';
  const transcript=dictationDialog.querySelector("#dictation-text");
  transcript.style.maxHeight="38vh";transcript.style.overflow="auto";transcript.style.overflowWrap="anywhere";
  const showTranscript=node("button","","Hide live text");showTranscript.id="dictation-visibility";
  showTranscript.onclick=()=>{
    transcript.hidden=!transcript.hidden;
    showTranscript.textContent=transcript.hidden?"Show live text":"Hide live text";
  };
  transcript.before(showTranscript);
  document.body.append(dictationDialog);
  let dictationReview=null;
  function cancelDictation(review){if(review?.id&&state.connected)api().cancel_dictation(review.id).catch(()=>{});}
  function discardDictation(){const prior=dictationReview;dictationReview=null;cancelDictation(prior);$("dictation-text").textContent="";$("dictation-status").textContent="";}
  $("dictation-close").onclick=()=>{discardDictation();dictationDialog.close();};
  dictationDialog.addEventListener("cancel",discardDictation);
  dictationDialog.addEventListener("close",()=>{if(!dictationDialog.open)discardDictation();});
  dictate.onclick=()=>startDictation(false);
  longDictate.onclick=()=>startDictation(true);
  async function startDictation(continuous){
    transcript.hidden=false;showTranscript.textContent="Hide live text";
    const review={generation:interfaceGeneration,chat:current,id:null};
    dictationReview=review;$("voice-dialog").close();dictationDialog.showModal();$("dictation-status").textContent="Review native microphone permission.";
    $("dictation-finish").disabled=$("dictation-use").disabled=true;
    const value=await action(()=>api().start_dictation(review.chat,$("voice-locale").value,continuous));
    if(value?.id)review.id=value.id;
    if(dictationReview!==review||review.generation!==interfaceGeneration||review.chat!==current||!dictationDialog.open){cancelDictation(review);return;}
    if(!value?.id){$("dictation-status").textContent=uiError||"Dictation was not started.";return;}
    paint();
  };
  $("dictation-finish").onclick=()=>{if(dictationReview?.id)action(()=>api().finish_dictation(dictationReview.id));};
  $("dictation-use").onclick=async()=>{
    const review=dictationReview;if(!review?.id||review.chat!==current)return;
    const value=await action(()=>api().take_dictation(review.id,review.chat));
    if(!value?.text||!dictationDialog.open||dictationReview!==review||review.generation!==interfaceGeneration||review.chat!==current)return;
    dictationReview=null;discardDictation();dictationDialog.close();addDraft(value.text);
  };

  function paint() {
    renderBrowserMode();
    const cap = capabilities();
    const busy = localBusy || state.busy;
    const who = state.connected ? (cap.account_scope || state.email) : null;
    if (who !== interfaceIdentity) {
      interfaceIdentity = who;
      ++interfaceGeneration;
      audioRequest=null;
      lastPreferredLocale = "";
      const option = node("option", "", "Refresh to list running apps");
      option.value = "";
      $("desktop-app").replaceChildren(option);
      $("tool-desktop").checked = false;
      guide.checked=false;
      remember.checked = live.checked = false;
      $("browser-ssh-address").value=$("host-name").value="";
      $("browser-ssh-interactive").checked=$("host-interact").checked=$("host-remember").checked=false;
      modes.open=ssh.open=false;
      if (settings.open) settings.close();
      discardAudioReview();if(transcriptDialog.open)transcriptDialog.close();
      discardDictation();if(dictationDialog.open)dictationDialog.close();
    }
    const info = cap.desktop || {};
    $("desktop-status").textContent = info.enabled ? "Connected · " + info.application + (info.applications?.length > 1 ? " · " + info.applications.length + " granted apps" : "") + (info.window ? " · " + info.window : "") :
      info.available ? "Choose up to four running apps for this session." : "Desktop control requires APRIL on macOS.";
    if(info.enabled&&info.recovery?.requires_inspection)$("desktop-status").textContent+=" · Inspect the application's current state before another action";
    if(info.guide_enabled)$("desktop-status").textContent+=" · Visual guides enabled";
    hideGuide.hidden=!state.connected||!info.guide_visible;
    guide.disabled=busy||!state.connected||!info.available;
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
    const dictation=cap.dictation||{};
    $("clip-select").disabled = tune.disabled = transcribe.disabled = dictate.disabled = longDictate.disabled = busy || !state.connected || !!voice.active || !!cap.realtime_voice?.active || !!dictation.active;
    if(audioReview&&audioReview.chat!==current){discardAudioReview();if(transcriptDialog.open)transcriptDialog.close();}
    $("audio-transcript-use").disabled=busy||!audioReview||!$("audio-transcript-text").value.trim();
    if(dictationReview&&dictationReview.chat!==current){discardDictation();if(dictationDialog.open)dictationDialog.close();}
    if(dictationReview?.id&&dictation.id===dictationReview.id){
      if(transcript.textContent!==(dictation.text||"")){
        const following=transcript.scrollTop+transcript.clientHeight+30>=transcript.scrollHeight;
        transcript.textContent=dictation.text||"";
        if(following)transcript.scrollTop=transcript.scrollHeight;
      }
      $("dictation-status").textContent=dictation.error||(dictation.ready?"Transcript ready for review.":dictation.state==="holding"?"Speech captured. Finish recording to review.":dictation.state==="listening"?"Listening on this Mac…":dictation.state==="finalizing"?"Finishing transcript…":"Preparing on-device recognition…");
      if(dictation.continuous){
        const secs=Math.max(0,dictation.elapsed_seconds||0);
        $("dictation-status").textContent+=" · "+Math.floor(secs/60)+":"+String(secs%60).padStart(2,"0")+" / 20:00";
      }
      if(dictation.ready){
        transcript.hidden=false;
        showTranscript.hidden=true;
      }else showTranscript.hidden=false;
      $("dictation-finish").disabled=busy||!["listening","holding"].includes(dictation.state)||!dictation.text;
      $("dictation-use").disabled=busy||!dictation.ready;
    }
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
