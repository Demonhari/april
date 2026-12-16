/* Native audio controls. The page receives text/metadata, never keys or media capture. */
(() => {
  "use strict";
  const section=el("section","section-card"),body=$("voice-dialog").querySelector(".dialog-body");
  section.innerHTML='<h3>Real-time audio · optional paid API</h3><p class="caption">Natural speech with spoken interruption and automatic language matching. Requires a dedicated OpenAI API key and separate API billing. Microphone audio goes to OpenAI only during a session you start. Raw audio is never saved by APRIL.</p>'+
    '<label class="stack-field">Voice engine<select id="realtime-engine"><option value="realtime">Realtime · linked tasks and turn controls</option><option value="live">GPT-Live 1.1 · independent conversation</option><option value="live_linked">GPT-Live 1.1 · saved chat and reviewed tasks</option></select></label>'+
    '<div class="form-grid"><label class="stack-field">Voice<select id="realtime-voice"><option value="marin">Marin</option><option value="cedar">Cedar</option><option value="coral">Coral</option></select></label><label class="stack-field">Time limit<select id="realtime-minutes"><option value="5">5 minutes</option><option value="15" selected>15 minutes</option><option value="30">30 minutes</option></select></label></div>'+
    '<label class="stack-field">Turn ending<select id="realtime-turn-style"><option value="balanced">Balanced · pause to reply</option><option value="patient">Patient · wait for a complete thought</option><option value="manual">Send each turn · you choose when</option></select></label><p id="realtime-turn-note" class="caption"></p>'+
    '<label class="check-label"><input id="realtime-linked" type="checkbox"> Link audio to this saved conversation</label><p id="realtime-scope-note" class="caption"></p>'+
    '<div id="realtime-scope"><label class="check-label"><input id="realtime-history" type="checkbox"> Share recent completed messages from this chat</label><label class="check-label"><input id="realtime-memory" type="checkbox"> Share a bounded approved-memory snapshot</label><label class="check-label"><input id="realtime-transcript-enabled" type="checkbox"> Keep live captions for review and optional saving</label><p class="caption">Captions use separately billed transcription. Unsaved captions expire 15 minutes after the session ends. Context is fixed when the session starts; earlier attachments and other chats are excluded.</p><label class="stack-field">Read-only apps for this session<select id="realtime-connector"><option value="">No connected app</option></select></label><label class="check-label"><input id="realtime-session-reads" type="checkbox"> Authorize selected read-only apps for this voice session</label><p class="caption">Default: review each read. The optional session grant is reviewed once at Start and allows up to twelve reads without interrupting the conversation. Results go to the audio model. End, account changes and disconnected apps revoke access. No external changes.</p></div>'+
    '<p id="realtime-status" class="caption" role="status"></p><p id="realtime-timing" class="caption"></p><p id="realtime-caption" class="voice-transcript" aria-label="Ephemeral real-time reply caption"></p><div class="dialog-actions"><button id="realtime-connect">Connect audio key</button><button id="realtime-disconnect">Disconnect</button><button id="realtime-mute">Mute microphone</button><button id="realtime-send-turn" class="primary" hidden>Send spoken turn</button><button id="realtime-end">End real-time audio</button><button id="realtime-start" class="primary">Start real-time audio</button></div>'+
    '<section id="realtime-transcript-panel" hidden><h4>Conversation captions</h4><div id="realtime-transcript" class="voice-transcript" aria-label="Real-time conversation captions"></div><p id="realtime-transcript-note" class="caption"></p><button id="realtime-review">Review captions to save</button><div id="realtime-review-panel" hidden><h4>Reviewed caption snapshot</h4><div id="realtime-reviewed-transcript" class="voice-transcript"></div><p class="caption">Recognition can be wrong. Interrupted replies remain incomplete in chat history. Saving requires a final native review.</p><button id="realtime-save" class="primary">Save reviewed captions</button><label class="stack-field">Use a completed spoken request as a draft<select id="realtime-task-caption" aria-label="Completed spoken request"></select></label><button id="realtime-task-prepare">Prepare text task</button><p class="caption">Review the text in its original conversation, select Work or other tools yourself, and send only when ready. This does not start work or save audio.</p><button id="realtime-review-close">Cancel review</button></div></section>'+
    '<details id="realtime-visual-panel" hidden><summary>Ask about selected images or video frames</summary><p class="caption">Choose local images, capture a screen region, or review sampled video frames. Only checked images are sent after a separate native review. There is no continuous camera/screen stream or video audio.</p><div class="dialog-actions"><button id="realtime-visual-file">Choose images</button><button id="realtime-visual-screen">Capture screen region</button><button id="realtime-visual-video">Review video frames</button></div><div id="realtime-visual-files"></div><label class="stack-field">Question about these images<textarea id="realtime-visual-question" maxlength="4000" placeholder="Compare the visible changes at the sampled timestamps."></textarea></label><button id="realtime-visual-send" class="primary">Review and send selected images</button></details><p id="realtime-action-note" class="caption" role="status"></p>';
  body.append(section);
  $("realtime-review").textContent="Review captions and tasks";
  $("realtime-task-caption").parentElement.firstChild.textContent="Completed spoken request";
  $("realtime-task-prepare").nextElementSibling.textContent="Prepare text task adds the reviewed wording to an empty composer for a separate Send. Run reviewed task starts the work after native review. Neither option saves raw audio.";
  const handoff=el("button","","End audio and review a task");handoff.id="realtime-handoff";
  $("realtime-review").insertAdjacentElement("afterend",handoff);
  const liveTask=el("button","","Review task and keep talking");liveTask.id="realtime-live-task";
  handoff.insertAdjacentElement("beforebegin",liveTask);
  const taskEditor=el("div");
  taskEditor.innerHTML='<label class="stack-field">Review the request<textarea id="realtime-task-text" maxlength="8000" rows="4" aria-label="Reviewed spoken task"></textarea></label><label id="realtime-task-separate-label" class="check-label" hidden><input id="realtime-task-separate" type="checkbox"> Run in a separate saved conversation</label><p id="realtime-task-settings" class="caption"></p><div class="dialog-actions"><button id="realtime-task-tools">Choose task tools</button><button id="realtime-task-run" class="primary">Run reviewed task</button></div><p class="caption">Run starts ordinary work after a native review of your destination, text, model, selected tools and queued attachments. Separate tasks can run concurrently; they do not copy the linked conversation history or project. Audio-session app access does not carry over. External changes keep their existing approvals. Your composer draft stays unsent.</p>';
  $("realtime-task-prepare").insertAdjacentElement("beforebegin",taskEditor);
  const taskPanel=el("section","section-card");taskPanel.id="realtime-task-status-panel";taskPanel.hidden=true;
  taskPanel.innerHTML='<h4>Spoken tasks</h4><label id="realtime-task-picker-label" class="stack-field" hidden>Choose task<select id="realtime-task-picker"></select></label><p id="realtime-task-status" role="status" aria-live="polite"></p><div class="dialog-actions"><button id="realtime-task-open">Open task conversation</button><button id="realtime-task-stop">Stop task</button><button id="realtime-task-result">Review saved result</button><button id="realtime-task-share-status">Discuss status in voice</button></div><div id="realtime-task-result-panel" hidden><pre id="realtime-task-result-text" class="voice-transcript" aria-label="Saved spoken task result"></pre><p id="realtime-task-result-note" class="caption"></p><button id="realtime-task-share-result">Discuss saved result in voice</button><button id="realtime-task-speak">Read result aloud on this Mac</button><button id="realtime-task-speech-stop">Stop reading</button></div><p class="caption">Status follows this exact task, including interruption and required review. You can keep linked audio open while work runs. Discussing status or a bounded saved result requires a separate native review; task updates are never sent automatically. Local reading uses the Mac system voice.</p>';
  section.append(taskPanel);
  const style=el("style");style.textContent="#realtime-transcript,#realtime-reviewed-transcript{max-height:260px;overflow:auto;overflow-wrap:anywhere}#realtime-transcript p,#realtime-reviewed-transcript p{margin:6px 0 14px}#realtime-scope{padding:10px 0}#realtime-visual-panel{margin-top:16px}#realtime-visual-files label{display:flex;gap:8px;margin:8px 0}";document.head.append(style);
  const banner=el("div","note");banner.id="realtime-banner";banner.hidden=true;
  const label=el("span"),end=el("button");end.textContent="End real-time audio";
  banner.append(label,end);$("voice-banner").insertAdjacentElement("afterend",banner);
  const call=(name,...args)=>action(()=>api()[name](...args));
  const control=(name,...args)=>directAction(()=>api()[name](...args));
  const who=()=>state.connected?(capabilities().account_scope||state.email):null;
  const note=text=>{$("realtime-action-note").textContent=text;};
  let identity=null,review=null,reviewRequest=null,taskResult=null,resultRequest=0;
  const title=id=>(state.chats||[]).find(chat=>chat.id===id)?.title||"the selected saved conversation";
  const taskRows=value=>Array.isArray(value?.tasks)&&value.tasks.length?value.tasks:(value?.task?[value.task]:[]);
  const sourceChat=task=>task?.source_chat_id||task?.chat_id;
  function selectedTask(value=capabilities().realtime_voice){
    const rows=taskRows(value), selected=$("realtime-task-picker").value;
    return rows.find(row=>row.id===selected)||rows[0];
  }
  function canInspect(task,chat=current){return task&&(task.chat_id===chat||sourceChat(task)===chat);}
  function paintTaskPicker(value){
    const rows=taskRows(value), picker=$("realtime-task-picker"), previous=picker.value;
    const key=JSON.stringify(rows.map(row=>[row.id,title(row.chat_id),row.status]));
    if(picker.dataset.key!==key){
      picker.dataset.key=key;picker.replaceChildren();
      for(const row of rows)picker.append(new Option(title(row.chat_id)+" · "+row.status.replaceAll("_"," "),row.id));
      if(rows.some(row=>row.id===previous))picker.value=previous;
    }
    $("realtime-task-picker-label").hidden=rows.length<2;
  }
  function closeReview(){review=null;reviewRequest=null;$("realtime-task-separate").checked=false;$("realtime-task-caption").replaceChildren();$("realtime-task-text").value="";$("realtime-review-panel").hidden=true;$("realtime-reviewed-transcript").replaceChildren();$("realtime-reviewed-transcript").dataset.key="";}
  function clearTaskResult(){++resultRequest;taskResult=null;$("realtime-task-result-text").textContent="";$("realtime-task-result-note").textContent="";$("realtime-task-result-panel").hidden=true;}
  function chooseCaption(){const value=review?.rows?.[Number($("realtime-task-caption").value)];$("realtime-task-text").value=value?.text||"";paint();}
  async function requestReview(mode="ended"){
    const request={owner:who(),chat:current};reviewRequest=request;
    const value=await action(()=>mode==="live"?api().review_live_realtime_task(request.chat):mode==="handoff"?api().review_realtime_task(request.chat):api().review_realtime_transcript(),mode!=="ended");
    if(!value||reviewRequest!==request||request.owner!==who()||request.chat!==current||!$("voice-dialog").open)return;
    if(value.chat_id!==request.chat){note("Return to the conversation that owns these captions before reviewing them.");return;}
    reviewRequest=null;review={id:value.id,owner:request.owner,chat:value.chat_id,rows:value.rows||[],live:value.audio_active===true};
    $("realtime-task-separate").checked=review.live&&state.busy;
    const picker=$("realtime-task-caption");picker.replaceChildren();review.rows.forEach((row,index)=>{if(row.role==="user"&&row.status==="complete"&&typeof row.text==="string"&&row.text.trim()&&row.text.trim().length<=8000)picker.append(new Option(row.text.slice(0,100),String(index)));});
    if(picker.options.length)picker.selectedIndex=picker.options.length-1;
    captions($("realtime-reviewed-transcript"),review.rows);$("realtime-review-panel").hidden=false;note(value.note||"");chooseCaption();
  }
  const voiceDialog=$("voice-dialog"),discardVoiceReview=()=>{closeReview();clearTaskResult();};
  voiceDialog.querySelector('[data-close="voice-dialog"]').addEventListener("click",discardVoiceReview,true);
  voiceDialog.addEventListener("cancel",discardVoiceReview);
  // A close event can arrive after another showModal(). It belongs to the old
  // dialog lifetime and must not erase a new review in the reopened dialog.
  voiceDialog.addEventListener("close",()=>{if(!voiceDialog.open)discardVoiceReview();});
  function captions(root,rows){const key=JSON.stringify(rows);if(root.dataset.key===key)return;root.dataset.key=key;root.replaceChildren();for(const row of rows){if(!row.text)continue;root.append(el("strong","",(row.role==="user"?"You":"APRIL")+(row.status!=="complete"?" · "+row.status:"")),el("p","",row.text));}if(!root.childElementCount)root.append(el("p","caption","Captions will appear after speech is recognized."));}
  $("realtime-connect").onclick=()=>call("connect_realtime_voice");
  $("realtime-disconnect").onclick=()=>{closeReview();return control("disconnect_realtime_voice");};
  $("realtime-start").onclick=async()=>{
    const owner=who(),linked=$("realtime-linked").checked;
    const args=[$("realtime-voice").value,Number($("realtime-minutes").value)];
    if($("realtime-engine").value==="live")args.push(null,null,"balanced","live");
    else if($("realtime-engine").value==="live_linked"){
      if(!current||state.temporary||!linked)return;
      args.push(current,{history:$("realtime-history").checked,memory:$("realtime-memory").checked,transcript:$("realtime-transcript-enabled").checked,connector:"",read_policy:"each_read"},"balanced","live_linked");
    }
    else if(linked){if(!current||state.temporary){note("Select an ordinary saved conversation first.");return;}args.push(current,{history:$("realtime-history").checked,memory:$("realtime-memory").checked,transcript:$("realtime-transcript-enabled").checked,connector:$("realtime-connector").value,read_policy:$("realtime-session-reads").checked?"session":"each_read"});}
    if($("realtime-turn-style").value!=="balanced"){if(!linked)args.push(null,null);args.push($("realtime-turn-style").value);}
    closeReview();note("");const result=await call("start_realtime_voice",...args);if(owner===who()&&!result)note(uiError||"Session was not started.");
  };
  $("realtime-mute").onclick=()=>control("mute_realtime_voice",!capabilities().realtime_voice?.muted);
  $("realtime-send-turn").onclick=()=>control("submit_realtime_turn");
  $("realtime-engine").onchange=()=>{
    $("realtime-linked").checked=$("realtime-engine").value==="live_linked";
    for(const id of ["realtime-history","realtime-memory","realtime-transcript-enabled","realtime-session-reads"])$(id).checked=false;
    $("realtime-connector").value="";$("realtime-turn-style").value="balanced";paint();};
  $("realtime-turn-style").onchange=paint;
  $("realtime-end").onclick=end.onclick=()=>control("end_realtime_voice");
  $("realtime-linked").onchange=paint;
  $("realtime-connector").onchange=paint;
  $("realtime-review").onclick=()=>requestReview();
  $("realtime-handoff").onclick=()=>requestReview("handoff");
  $("realtime-live-task").onclick=()=>requestReview("live");
  $("realtime-task-caption").onchange=chooseCaption;
  $("realtime-task-text").oninput=paint;
  $("realtime-task-separate").onchange=paint;
  $("realtime-task-picker").onchange=()=>{clearTaskResult();paint();};
  $("realtime-task-tools").onclick=()=>$("turn-options-dialog").showModal();
  $("turn-options-dialog").addEventListener("close",paint);
  $("realtime-task-prepare").onclick=async()=>{
    const selected=review,chat=current,input=$("input"),index=$("realtime-task-caption").value;
    if(!selected||selected.owner!==who()||selected.chat!==chat||state.temporary||!index)return;
    if(input.value.trim()){note("Keep or clear your existing composer draft before preparing a spoken request.");return;}
    const result=await call("prepare_realtime_task",selected.id,Number(index),chat,$("realtime-task-text").value);
    if(!result||selected!==review||selected.owner!==who()||chat!==current||state.temporary||input.value.trim()||result.chat_id!==chat||result.sent!==false||result.grants_changed!==false)return;
    input.value=result.draft;input.dispatchEvent(new Event("input"));closeReview();$("voice-dialog").close();input.focus();
  };
  const steer=el("div","section-row");
  steer.innerHTML='<label>Running chat <select id="spoken-target"></select></label><button id="spoken-steer">Send as a correction</button>';
  $("realtime-task-run").parentElement.after(steer);
  $("spoken-steer").onclick=async()=>{
    const selected=review, chat=current, index=$("realtime-task-caption").value, target=$("spoken-target").value;
    if(!selected?.live||!index||!target||selected.owner!==who()||selected.chat!==chat)return;
    const result=await action(()=>api().steer_realtime_task(selected.id,Number(index),chat,$("realtime-task-text").value,target),true);
    if(selected!==review||selected.owner!==who()||chat!==current)return;
    if(result?.queued){closeReview();note("Queued the correction for the selected chat. Audio stays open.");}
    else note(uiError||"Correction cancelled.");
  };
  $("realtime-task-run").onclick=async()=>{
    const selected=review,chat=current,index=$("realtime-task-caption").value;
    if(!selected||selected.owner!==who()||selected.chat!==chat||state.temporary||!index)return;
    const separate=selected.live&&$("realtime-task-separate").checked;
    const args=[selected.id,Number(index),chat,$("realtime-task-text").value,model(),genOptions()];
    if(separate)args.push(true);
    const result=await action(()=>api().run_realtime_task(...args),true);
    if(selected.owner!==who()||chat!==current)return;
    if(result?.started&&sourceChat(result)===chat&&result.grants_changed===false){
      closeReview();clearTaskResult();resetTurnTools();paintTaskPicker(capabilities().realtime_voice);
      $("realtime-task-picker").value=result.id;
      note(separate?"Spoken request started in a separate saved conversation.":"Spoken request started in this conversation. Review its progress and saved result below.");paint();
    }
    else note(uiError||"The spoken task was not started.");
  };
  $("realtime-task-open").onclick=()=>{const value=selectedTask();if(value?.chat_id){$("voice-dialog").close();select(value.chat_id);}};
  $("realtime-task-stop").onclick=()=>{const value=selectedTask();if(value?.chat_id)return control("stop",value.chat_id);};
  $("realtime-task-result").onclick=async()=>{
    const owner=who(),chat=current,selected=selectedTask(),request=++resultRequest;
    if(!canInspect(selected,chat))return;
    const result=await action(()=>api().realtime_task_result(selected.id,selected.chat_id),true);
    if(!result||request!==resultRequest||owner!==who()||chat!==current||!$("voice-dialog").open||selectedTask()?.id!==selected.id)return;
    taskResult={...result,owner};$("realtime-task-result-text").textContent=result.text||"";
    $("realtime-task-result-note").textContent=(result.complete?"Saved reply. ":"Partial or unfinished result; review the task status. ")+(result.truncated?"This view shows the first 24,000 characters; open the conversation for the full reply.":"");
    $("realtime-task-result-panel").hidden=false;paint();
  };
  $("realtime-task-speak").onclick=()=>{if(taskResult?.owner===who()&&canInspect(taskResult)&&taskResult.complete)return control("speak_text",taskResult.text.slice(0,12000));};
  async function shareTask(kind){
    const owner=who(),chat=current,selected=selectedTask();
    if(!selected||sourceChat(selected)!==chat)return;
    const result=await action(()=>api().share_realtime_task(selected.id,chat,kind),true);
    if(owner!==who()||chat!==current||selectedTask()?.id!==selected.id)return;
    note(result?.submitted?"Queued the reviewed task "+kind+" for this audio conversation. Other task data and tools were not shared.":uiError||"Task information was not shared.");paint();
  }
  $("realtime-task-share-status").onclick=()=>shareTask("status");
  $("realtime-task-share-result").onclick=()=>shareTask("result");
  $("realtime-task-speech-stop").onclick=()=>control("stop_speech");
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
    if(owner!==identity){identity=owner;$("realtime-engine").value="realtime";$("realtime-voice").value="marin";$("realtime-minutes").value="15";$("realtime-turn-style").value="balanced";for(const id of ["realtime-linked","realtime-history","realtime-memory","realtime-transcript-enabled","realtime-session-reads"])$(id).checked=false;$("realtime-connector").value="";$("realtime-visual-question").value="";$("realtime-visual-files").replaceChildren();$("realtime-visual-files").dataset.key="";$("realtime-transcript").replaceChildren();$("realtime-transcript").dataset.key="";closeReview();clearTaskResult();$("realtime-task-picker").replaceChildren();$("realtime-task-picker").dataset.key="";note("");}
    const value=capabilities().realtime_voice||{},active=!!value.active;
    if(!active&&(!current||state.temporary))$("realtime-linked").checked=false;
    const linkedLive=$("realtime-engine").value==="live_linked";
    const live=linkedLive||$("realtime-engine").value==="live";
    if(linkedLive&&!active)$("realtime-linked").checked=!!current&&!state.temporary;
    $("realtime-engine").disabled=active;
    const voices=live?["marin","gleam","halo","nira","ripple","meridian","willow"]:["marin","cedar","coral"];
    choices($("realtime-voice"),voices.map(v=>[v,v[0].toUpperCase()+v.slice(1)]),"marin");
    const linked=$("realtime-linked").checked;
    const phase={connecting:"Connecting",authorizing:"Checking microphone permission",listening:"Listening",responding:"Replying",playing:"Playing reply",ended:"Session ended",time_limit:"Session time limit reached",error:"Session stopped"}[value.state]||"Ready";
    const text=value.error||(!value.available?"Available in the macOS app.":active?(value.muted?"Microphone muted":phase)+" · "+(value.seconds||0)+"s / "+((value.limit_minutes||15)*60)+"s":value.connected?phase+" · Audio API connected":"Connect a dedicated audio API key to enable this option.");
    $("realtime-status").textContent=text;
    const turnStyle=active?(value.turn_style||"balanced"):$("realtime-turn-style").value;
    if(active)$("realtime-turn-style").value=turnStyle;
    $("realtime-turn-note").textContent=turnStyle==="manual"?"Audio is transmitted while listening, up to 60 seconds per turn. Choose Send spoken turn to request a reply; input pauses during the reply and automatic interruption is off."+(active?" Current input: "+((value.manual_input_ms||0)/1000).toFixed(1)+"s.":""):turnStyle==="patient"?"Waits for a more complete thought and tolerates longer pauses. It can respond more slowly. Speak to interrupt a reply.":"A short pause ends your turn. Speak to interrupt a reply. Turn style is fixed until End.";
    $("realtime-send-turn").hidden=!active||turnStyle!=="manual";
    $("realtime-send-turn").disabled=!value.can_submit_turn;
    const timing=value.timing;
    $("realtime-timing").textContent=active&&timing?.samples?"Observed first audio: "+timing.latest_first_audio_ms+" ms latest · "+timing.median_first_audio_ms+" ms median across "+timing.samples+" recent turns. Measured from "+(timing.measurement==="send_to_first_audio"?"Send":"the service's speech-stop event")+" to received audio; excludes speaker playback delay. No audio is stored for this measurement.":"";
    $("realtime-caption").textContent=active?(value.caption||""):"";
    $("realtime-connect").disabled=!state.connected||active||localBusy;
    $("realtime-disconnect").disabled=!state.connected||!value.connected;
    $("realtime-start").disabled=!state.connected||!value.available||!value.connected||active||capabilities().voice?.active||localBusy||state.busy||((linked||linkedLive)&&(!current||state.temporary));
    $("realtime-end").disabled=!active;
    $("realtime-mute").disabled=!active||["connecting","authorizing"].includes(value.state);
    $("realtime-mute").textContent=value.muted?"Unmute microphone":"Mute microphone";
    $("realtime-voice").disabled=$("realtime-minutes").disabled=$("realtime-turn-style").disabled=active;
    if(live){$("realtime-turn-style").disabled=true;$("realtime-turn-note").textContent=linkedLive?"Select captions to review spoken tasks. Choose apps per task. Reviewed results can be discussed during this call.":"GPT-Live manages interruptions and timing. Only microphone audio is shared. Choose Realtime for linked tasks.";}
    $("realtime-linked").disabled=live||active||!current||state.temporary||!state.connected;
    $("realtime-scope").hidden=!linked;
    $("realtime-scope-note").textContent=active&&value.chat_id?"Linked to "+title(value.chat_id)+". Context settings are fixed until End.":!current||state.temporary?"Choose an ordinary saved conversation to share context, save captions or ask visual questions.":linked?"You choose exactly what to share from "+title(current)+" below.":"Independent audio: no chat history, memory, files, tools or saved captions.";
    for(const id of ["realtime-history","realtime-memory","realtime-transcript-enabled","realtime-connector"])$(id).disabled=active||!linked;
    $("realtime-session-reads").disabled=active||!linked||!$("realtime-connector").value;
    if(!active&&(!linked||!$("realtime-connector").value))$("realtime-session-reads").checked=false;
    if(linkedLive){
      $("realtime-connector").disabled=true;$("realtime-session-reads").disabled=true;
    }
    const apps=Object.keys(state.connections||{}).filter(name=>state.connections[name]),selector=$("realtime-connector"),appKey=JSON.stringify(apps);
    if(selector.dataset.key!==appKey&&!active){const prior=selector.value;selector.dataset.key=appKey;selector.replaceChildren(new Option("No connected app",""));for(const name of apps)selector.append(new Option(connectionNames[name]||name,name));if(apps.length>1)selector.append(new Option("All connected read-only apps","all"));selector.value=apps.includes(prior)||(prior==="all"&&apps.length>1)?prior:"";}
    const rows=Array.isArray(value.transcript)?value.transcript:[];
    $("realtime-transcript-panel").hidden=!value.transcript_enabled;captions($("realtime-transcript"),rows);
    $("realtime-transcript-note").textContent=value.transcript_saved?"Saved in "+title(value.chat_id)+". No audio was saved.":active?"Review a completed spoken request to start a task while audio stays open. End this session to review and save captions.":"Unsaved captions for "+title(value.chat_id)+". Review within 15 minutes; starting a new session replaces them.";
    $("realtime-review").disabled=active||value.chat_id!==current||value.transcript_saved||!rows.some(row=>row.text)||localBusy||state.busy;
    $("realtime-handoff").hidden=!active;
    $("realtime-handoff").disabled=!active||value.chat_id!==current||!rows.some(row=>row.role==="user"&&row.status==="complete"&&row.text?.trim())||localBusy;
    $("realtime-live-task").hidden=!active;
    const taskBusy=!!state.busy, exclusiveBusy=taskBusy&&!(state.running_tasks||[]).length;
    $("realtime-live-task").disabled=$("realtime-handoff").disabled||exclusiveBusy;
    $("realtime-save").disabled=localBusy||state.busy||!review||active||review.live;
    $("realtime-task-separate-label").hidden=!review?.live;
    const separate=!!review?.live&&$("realtime-task-separate").checked;
    const taskReady=!localBusy&&!exclusiveBusy&&(!active||review?.live)&&review&&review.chat===current&&!state.temporary&&$("realtime-task-caption").options.length&&$("realtime-task-text").value.trim();
    $("realtime-task-prepare").disabled=!taskReady||taskBusy||separate;
    $("realtime-task-run").disabled=!taskReady||!state.models.length||(taskBusy&&!separate)||(state.running_tasks||[]).length>=4||(review?.live&&genOptions().speak);
    const destinations=(state.running_tasks||[]).filter(t=>t.saved_chat&&!t.stopping&&t.accepting_input);
    const spoken=$("spoken-target"), destKey=JSON.stringify(destinations.map(t=>t.id));
    if(spoken.dataset.key!==destKey){
      const old=spoken.value;spoken.dataset.key=destKey;spoken.replaceChildren();
      destinations.forEach(t=>spoken.append(new Option(title(t.chat_id),t.id)));
      if(destinations.some(t=>t.id===old))spoken.value=old;
    }
    steer.hidden=!review?.live||!destinations.length;
    $("spoken-steer").disabled=!taskReady||!review?.live;
    $("realtime-task-tools").disabled=localBusy||exclusiveBusy||!review;
    $("realtime-task-settings").textContent="Current turn · "+($("experience").value||"chat")+" · "+(model()||"Choose a model")+" · "+(selectedToolLabels().join(" · ")||"No connected tools")+(genOptions().speak?" · Local spoken reply":"");
    if(review&&(review.owner!==owner||review.chat!==current||review.chat!==value.chat_id||active!==review.live||value.transcript_saved))closeReview();
    paintTaskPicker(value);
    const task=selectedTask(value);$("realtime-task-status-panel").hidden=!task;
    if(task){const label={running:task.stopping?"Stopping":"Working",complete:"Complete",awaiting_review:"Needs review",awaiting_approval:"Awaiting approval",blocked:"Blocked",paused:"Paused",stopped:"Stopped",failed:"Failed",unavailable:"Status unavailable"}[task.status]||"Review task status";$("realtime-task-status").textContent=label+" · "+title(task.chat_id)+(task.activity?" · "+task.activity:"")+(task.error?" · "+task.error:"");}else $("realtime-task-status").textContent="";
    $("realtime-task-stop").disabled=!task||task.status!=="running"||!!task.stopping;
    $("realtime-task-result").disabled=!task?.result_available||!canInspect(task)||localBusy;
    const shareReady=task&&sourceChat(task)===current&&active&&value.chat_id===current&&value.state==="listening"&&!localBusy;
    $("realtime-task-share-status").disabled=!shareReady;
    $("realtime-task-share-result").disabled=!shareReady||!task?.result_available||!taskResult;
    if(taskResult&&(taskResult.owner!==owner||!canInspect(taskResult)||taskResult.id!==task?.id||taskResult.message_id!==task.message_id||taskResult.status!==task.status))clearTaskResult();
    $("realtime-task-speak").disabled=!taskResult?.complete||!taskResult.text||active||capabilities().voice?.active;
    $("realtime-task-speak").textContent=taskResult?.text?.length>12000?"Read first 12,000 characters aloud":"Read result aloud on this Mac";
    $("realtime-visual-panel").hidden=live||!active||!value.chat_id;
    const visualReady=!live&&active&&value.chat_id===current&&!localBusy,files=$("realtime-visual-files"),candidates=Array.isArray(value.visual_candidates)?value.visual_candidates:[],fileKey=JSON.stringify([current,value.chat_id,candidates]);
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
