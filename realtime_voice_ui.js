/* Native audio controls. The page receives text/metadata, never keys or media capture. */
(() => {
  "use strict";
  const section=el("section","section-card"),body=$("voice-dialog").querySelector(".dialog-body");
  section.innerHTML='<h3>Real-time audio · optional</h3><p class="caption">Natural speech with spoken interruption and automatic language matching. Requires a dedicated OpenAI API key and separate API billing. Microphone audio goes to OpenAI only during a session you start. Raw audio is never saved by APRIL.</p>'+
    '<div class="form-grid"><label class="stack-field">Voice<select id="realtime-voice"><option value="marin">Marin</option><option value="cedar">Cedar</option><option value="coral">Coral</option></select></label><label class="stack-field">Time limit<select id="realtime-minutes"><option value="5">5 minutes</option><option value="15" selected>15 minutes</option><option value="30">30 minutes</option></select></label></div>'+
    '<label class="check-label"><input id="realtime-linked" type="checkbox"> Link audio to this saved conversation</label><p id="realtime-scope-note" class="caption"></p>'+
    '<div id="realtime-scope"><label class="check-label"><input id="realtime-history" type="checkbox"> Share recent completed messages from this chat</label><label class="check-label"><input id="realtime-memory" type="checkbox"> Share a bounded approved-memory snapshot</label><label class="check-label"><input id="realtime-transcript-enabled" type="checkbox"> Keep live captions for review and optional saving</label><p class="caption">Captions use separately billed transcription. Unsaved captions expire 15 minutes after the session ends. Context is fixed when the session starts; earlier attachments and other chats are excluded.</p><label class="stack-field">Read-only apps for this session<select id="realtime-connector"><option value="">No connected app</option></select></label><p class="caption">Every concrete app read shows a native review before its result goes to the audio model. Up to twelve reads per session; no external changes.</p></div>'+
    '<p id="realtime-status" class="caption" role="status"></p><p id="realtime-caption" class="voice-transcript" aria-label="Ephemeral real-time reply caption"></p><div class="dialog-actions"><button id="realtime-connect">Connect audio key</button><button id="realtime-disconnect">Disconnect</button><button id="realtime-mute">Mute microphone</button><button id="realtime-end">End real-time audio</button><button id="realtime-start" class="primary">Start real-time audio</button></div>'+
    '<section id="realtime-transcript-panel" hidden><h4>Conversation captions</h4><div id="realtime-transcript" class="voice-transcript" aria-label="Real-time conversation captions"></div><p id="realtime-transcript-note" class="caption"></p><button id="realtime-review">Review captions to save</button><div id="realtime-review-panel" hidden><h4>Reviewed caption snapshot</h4><div id="realtime-reviewed-transcript" class="voice-transcript"></div><p class="caption">Recognition can be wrong. Interrupted replies remain incomplete in chat history. Saving requires a final native review.</p><button id="realtime-save" class="primary">Save reviewed captions</button><label class="stack-field">Use a completed spoken request as a draft<select id="realtime-task-caption" aria-label="Completed spoken request"></select></label><button id="realtime-task-prepare">Prepare text task</button><p class="caption">Review the text in its original conversation, select Work or other tools yourself, and send only when ready. This does not start work or save audio.</p><button id="realtime-review-close">Cancel review</button></div></section>'+
    '<details id="realtime-visual-panel" hidden><summary>Ask about selected images or video frames</summary><p class="caption">Choose local images, capture a screen region, or review sampled video frames. Only checked images are sent after a separate native review. There is no continuous camera/screen stream or video audio.</p><div class="dialog-actions"><button id="realtime-visual-file">Choose images</button><button id="realtime-visual-screen">Capture screen region</button><button id="realtime-visual-video">Review video frames</button></div><div id="realtime-visual-files"></div><label class="stack-field">Question about these images<textarea id="realtime-visual-question" maxlength="4000" placeholder="Compare the visible changes at the sampled timestamps."></textarea></label><button id="realtime-visual-send" class="primary">Review and send selected images</button></details><p id="realtime-action-note" class="caption" role="status"></p>';
  body.append(section);
  const style=el("style");style.textContent="#realtime-transcript,#realtime-reviewed-transcript{max-height:260px;overflow:auto;overflow-wrap:anywhere}#realtime-transcript p,#realtime-reviewed-transcript p{margin:6px 0 14px}#realtime-scope{padding:10px 0}#realtime-visual-panel{margin-top:16px}#realtime-visual-files label{display:flex;gap:8px;margin:8px 0}";document.head.append(style);
  const banner=el("div","note");banner.id="realtime-banner";banner.hidden=true;
  const label=el("span"),end=el("button");end.textContent="End real-time audio";
  banner.append(label,end);$("voice-banner").insertAdjacentElement("afterend",banner);
  const call=(name,...args)=>action(()=>api()[name](...args));
  const control=(name,...args)=>directAction(()=>api()[name](...args));
  const who=()=>state.connected?(capabilities().account_scope||state.email):null;
  const note=text=>{$("realtime-action-note").textContent=text;};
  let identity=null,review=null;
  const title=id=>(state.chats||[]).find(chat=>chat.id===id)?.title||"the selected saved conversation";
  function closeReview(){review=null;$("realtime-task-caption").replaceChildren();$("realtime-review-panel").hidden=true;$("realtime-reviewed-transcript").replaceChildren();$("realtime-reviewed-transcript").dataset.key="";}
  function captions(root,rows){const key=JSON.stringify(rows);if(root.dataset.key===key)return;root.dataset.key=key;root.replaceChildren();for(const row of rows){if(!row.text)continue;root.append(el("strong","",(row.role==="user"?"You":"APRIL")+(row.status!=="complete"?" · "+row.status:"")),el("p","",row.text));}if(!root.childElementCount)root.append(el("p","caption","Captions will appear after speech is recognized."));}
  $("realtime-connect").onclick=()=>call("connect_realtime_voice");
  $("realtime-disconnect").onclick=()=>{closeReview();return control("disconnect_realtime_voice");};
  $("realtime-start").onclick=async()=>{
    const owner=who(),linked=$("realtime-linked").checked;
    const args=[$("realtime-voice").value,Number($("realtime-minutes").value)];
    if(linked){if(!current||state.temporary){note("Select an ordinary saved conversation first.");return;}args.push(current,{history:$("realtime-history").checked,memory:$("realtime-memory").checked,transcript:$("realtime-transcript-enabled").checked,connector:$("realtime-connector").value});}
    closeReview();note("");const result=await call("start_realtime_voice",...args);if(owner===who()&&!result)note(uiError||"Session was not started.");
  };
  $("realtime-mute").onclick=()=>control("mute_realtime_voice",!capabilities().realtime_voice?.muted);
  $("realtime-end").onclick=end.onclick=()=>control("end_realtime_voice");
  $("realtime-linked").onchange=paint;
  $("realtime-review").onclick=async()=>{
    const owner=who(),value=await call("review_realtime_transcript");if(!value||owner!==who())return;
    review={id:value.id,owner,chat:value.chat_id};const rows=value.rows||[],picker=$("realtime-task-caption");picker.replaceChildren();rows.forEach((row,index)=>{if(row.role==="user"&&row.status==="complete"&&typeof row.text==="string"&&row.text.trim()&&row.text.trim().length<=8000)picker.append(new Option(row.text.slice(0,100),String(index)));});captions($("realtime-reviewed-transcript"),rows);$("realtime-review-panel").hidden=false;note(value.note||"");paint();
  };
  $("realtime-task-caption").onchange=paint;
  $("realtime-task-prepare").onclick=async()=>{
    const selected=review,chat=current,input=$("input"),index=$("realtime-task-caption").value;
    if(!selected||selected.owner!==who()||selected.chat!==chat||state.temporary||!index)return;
    if(input.value.trim()){note("Keep or clear your existing composer draft before preparing a spoken request.");return;}
    const result=await call("prepare_realtime_task",selected.id,Number(index),chat);
    if(!result||selected!==review||selected.owner!==who()||chat!==current||state.temporary||input.value.trim()||result.chat_id!==chat||result.sent!==false||result.grants_changed!==false)return;
    input.value=result.draft;input.dispatchEvent(new Event("input"));closeReview();$("voice-dialog").close();input.focus();
  };
  $("realtime-review-close").onclick=closeReview;
  $("realtime-save").onclick=async()=>{
    const selected=review;if(!selected||selected.owner!==who())return;
    const result=await call("save_realtime_transcript",selected.id);if(selected.owner!==who())return;
    if(result){closeReview();note("Saved "+result.messages+" caption messages to "+title(result.chat_id)+".");}else note(uiError||"Captions were not saved.");
  };
  $("realtime-visual-file").onclick=()=>call("choose_files");
  $("realtime-visual-screen").onclick=()=>call("capture_screen");
  $("realtime-visual-video").onclick=()=>$("video-review-open")?.click();
  $("realtime-visual-question").oninput=paint;
  $("realtime-visual-send").onclick=async()=>{
    const owner=who(),chat=current,indices=[...$("realtime-visual-files").querySelectorAll("input:checked")].map(input=>Number(input.value));
    const result=await action(()=>api().submit_realtime_visual(chat,$("realtime-visual-question").value,indices),true);
    if(owner!==who()||chat!==current)return;
    if(result){note("Queued "+result.images+" selected images for the active audio session.");$("realtime-visual-question").value="";for(const input of $("realtime-visual-files").querySelectorAll("input"))input.checked=false;paint();}else note(uiError||"Visual input was not sent.");
  };
  function paint(){
    const owner=who();
    if(owner!==identity){identity=owner;$("realtime-voice").value="marin";$("realtime-minutes").value="15";for(const id of ["realtime-linked","realtime-history","realtime-memory","realtime-transcript-enabled"])$(id).checked=false;$("realtime-connector").value="";$("realtime-visual-question").value="";$("realtime-visual-files").replaceChildren();$("realtime-visual-files").dataset.key="";$("realtime-transcript").replaceChildren();$("realtime-transcript").dataset.key="";closeReview();note("");}
    const value=capabilities().realtime_voice||{},active=!!value.active;
    if(!active&&(!current||state.temporary))$("realtime-linked").checked=false;
    const linked=$("realtime-linked").checked;
    const phase={connecting:"Connecting",authorizing:"Checking microphone permission",listening:"Listening",responding:"Replying",ended:"Session ended",time_limit:"Session time limit reached",error:"Session stopped"}[value.state]||"Ready";
    const text=value.error||(!value.available?"Available in the macOS app.":active?(value.muted?"Microphone muted":phase)+" · "+(value.seconds||0)+"s / "+((value.limit_minutes||15)*60)+"s":value.connected?phase+" · Audio API connected":"Connect a dedicated audio API key to enable this option.");
    $("realtime-status").textContent=text;
    $("realtime-caption").textContent=active?(value.caption||""):"";
    $("realtime-connect").disabled=!state.connected||active||localBusy;
    $("realtime-disconnect").disabled=!state.connected||!value.connected;
    $("realtime-start").disabled=!state.connected||!value.available||!value.connected||active||capabilities().voice?.active||localBusy||state.busy||(linked&&(!current||state.temporary));
    $("realtime-end").disabled=!active;
    $("realtime-mute").disabled=!active||["connecting","authorizing"].includes(value.state);
    $("realtime-mute").textContent=value.muted?"Unmute microphone":"Mute microphone";
    $("realtime-voice").disabled=$("realtime-minutes").disabled=active;
    $("realtime-linked").disabled=active||!current||state.temporary||!state.connected;
    $("realtime-scope").hidden=!linked;
    $("realtime-scope-note").textContent=active&&value.chat_id?"Linked to "+title(value.chat_id)+". Context settings are fixed until End.":!current||state.temporary?"Choose an ordinary saved conversation to share context, save captions or ask visual questions.":linked?"You choose exactly what to share from "+title(current)+" below.":"Independent audio: no chat history, memory, files, tools or saved captions.";
    for(const id of ["realtime-history","realtime-memory","realtime-transcript-enabled","realtime-connector"])$(id).disabled=active||!linked;
    const apps=Object.keys(state.connections||{}).filter(name=>state.connections[name]),selector=$("realtime-connector"),appKey=JSON.stringify(apps);
    if(selector.dataset.key!==appKey&&!active){const prior=selector.value;selector.dataset.key=appKey;selector.replaceChildren(new Option("No connected app",""));for(const name of apps)selector.append(new Option(connectionNames[name]||name,name));if(apps.length>1)selector.append(new Option("All connected read-only apps","all"));selector.value=apps.includes(prior)||(prior==="all"&&apps.length>1)?prior:"";}
    const rows=Array.isArray(value.transcript)?value.transcript:[];
    $("realtime-transcript-panel").hidden=!value.transcript_enabled;captions($("realtime-transcript"),rows);
    $("realtime-transcript-note").textContent=value.transcript_saved?"Saved in "+title(value.chat_id)+". No audio was saved.":active?"Live captions are unsaved. End this session to review and save them.":"Unsaved captions for "+title(value.chat_id)+". Review within 15 minutes; starting a new session replaces them.";
    $("realtime-review").disabled=active||value.transcript_saved||!rows.some(row=>row.text)||localBusy||state.busy;
    $("realtime-save").disabled=localBusy||state.busy||!review;
    $("realtime-task-prepare").disabled=localBusy||state.busy||active||!review||review.chat!==current||state.temporary||!$("realtime-task-caption").options.length;
    if(review&&(review.owner!==owner||review.chat!==value.chat_id||active||value.transcript_saved))closeReview();
    $("realtime-visual-panel").hidden=!active||!value.chat_id;
    const visualReady=active&&value.chat_id===current&&!localBusy,files=$("realtime-visual-files"),candidates=Array.isArray(value.visual_candidates)?value.visual_candidates:[],fileKey=JSON.stringify([current,value.chat_id,candidates]);
    if(files.dataset.key!==fileKey){files.dataset.key=fileKey;files.replaceChildren();for(const row of candidates){const label=el("label","check-label"),check=el("input");check.type="checkbox";check.value=String(row.index);check.onchange=paint;label.append(check,document.createTextNode(row.name+" · "+row.kind));files.append(label);}if(!candidates.length)files.append(el("p","caption","No queued images. Choose or capture an image, then check it here."));}
    for(const input of files.querySelectorAll("input"))input.disabled=!visualReady;
    for(const id of ["realtime-visual-file","realtime-visual-screen","realtime-visual-video"])$(id).disabled=!visualReady||state.busy;
    $("realtime-visual-question").disabled=!visualReady;
    const selected=files.querySelectorAll("input:checked").length;
    $("realtime-visual-send").disabled=!visualReady||value.state!=="listening"||selected<1||selected>4||!$("realtime-visual-question").value.trim();
    banner.hidden=!active;label.textContent="Real-time audio · "+text+" ";
    if(active){$("voice-start").disabled=true;$("voice-interrupt").disabled=true;}
  }
  document.addEventListener("april:state",paint);paint();
})();
