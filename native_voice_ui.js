/* Explicit-session native voice controls. No microphone or wake activation on load. */
(() => {
  "use strict";
  const body=$("voice-dialog").querySelector(".dialog-body"),section=el("section","section-card");
  section.innerHTML='<label class="stack-field">Conversation style<select id="voice-conversation-mode"><option value="turn">Take turns · pause microphone during replies</option><option value="interrupt">Spoken interruption · native echo cancellation required</option></select></label><label class="check-label"><input id="voice-wake-session" type="checkbox"> Wait for “Hey April” before each request in this session</label><p class="caption">Spoken interruption listens during replies and keeps the first words of your interruption. It requires a supported Mac audio device. Try “Hey April, what’s on my agenda?” or “OK April, end voice”. Wake listening runs only in this session. Device changes require restarting voice.</p><button id="voice-audio-check">Check voice audio</button><p id="voice-audio-health" class="caption" role="status"></p>';
  body.append(section);
  const ending=el("label","stack-field");
  ending.innerHTML='Voice turn endings<select id="voice-endpointing"><option value="fixed">Saved pause</option><option value="fast">Fast · pause up to 0.8 seconds</option><option value="adaptive">Adaptive · allow slower phrases</option><option value="manual">Manual · choose Send speech</option></select><span class="caption">Fast endings may cut off slower speech. Adaptive uses local transcript cadence and can wait up to four seconds. Manual pauses recognition and holds text after a final result or 50 seconds. In spoken-interruption mode the shared microphone stays active until End voice; turn-based mode stops its microphone while text is held.</span>';
  section.prepend(ending);
  let identity=null,dialogGeneration=0;
  const account=()=>state.connected?(capabilities().account_scope||state.email):null;
  const voiceDialog=$("voice-dialog"),invalidateStart=()=>{++dialogGeneration;};
  voiceDialog.querySelector('[data-close="voice-dialog"]').addEventListener("click",invalidateStart,true);
  voiceDialog.addEventListener("cancel",invalidateStart);
  voiceDialog.addEventListener("close",()=>{if(!voiceDialog.open)invalidateStart();});
  $("voice-start").onclick=async()=>{
    const owner=account(),origin=current,lifetime=dialogGeneration,tools=selectedToolLabels(),mode=$("voice-conversation-mode").value,wake=$("voice-wake-session").checked;
    const chosenModel=model(),options=genOptions(),locale=$("voice-locale").value,endpointing=$("voice-endpointing").value;
    let startedChat=origin;
    const result=await action(async()=>{
      if(!origin){
        const created=await api().new_chat(false,$("project-filter").value);if(created.error)return created;
        if(owner!==account()||lifetime!==dialogGeneration||current!==origin||!voiceDialog.open)return {value:false};
        startedChat=created.value;current=startedChat;version++;snapshot="";
      }
      if(owner!==account()||lifetime!==dialogGeneration||current!==startedChat||!voiceDialog.open)return {value:false};
      return api().start_voice(startedChat,chosenModel,options,locale,mode,wake,endpointing);
    });
    if(result&&owner===account()&&current===startedChat){
      voiceToolDescription="This voice session · "+(tools.length?tools.join(" · "):"No connected tools");resetTurnTools();paintVoice();paint();
    }
  };
  $("voice-audio-check").onclick=async()=>{
    const owner=account(),value=await readAction(()=>api().voice_health());
    if(!value||owner!==account())return;
    const health=value.health,parts=[];
    if(health){
      parts.push(health.voice_processing?"Native echo cancellation active":"Native echo cancellation inactive");
      if(health.sample_rate)parts.push(Math.round(health.sample_rate/1000)+" kHz input");
      parts.push("Input level "+Math.round((health.input_level||0)*100)+"%");
      if(health.last_audio_ms!==null)parts.push("Last microphone buffer "+health.last_audio_ms+" ms ago");
      if(health.error)parts.push(health.error);
    }else parts.push(value.active?"Turn-based on-device recognition; audio devices are selected in macOS Sound.":"Start a voice session to check the active audio route. Checking does not open the microphone.");
    if(value.first_transcript_ms!==null&&value.first_transcript_ms!==undefined)parts.push("First transcript "+value.first_transcript_ms+" ms after listening began");
    if(value.finalization_ms!==null&&value.finalization_ms!==undefined)parts.push("Finalization "+value.finalization_ms+" ms");
    const measured=value.measurements;
    if(measured?.sample_count){
      parts.push(measured.sample_count+" measured turns (up to "+measured.window+")");
      for(const [key,label] of [["first_transcript_ms","First transcript"],["finalization_ms","Finalization"],["utterance_ms","Utterance"],["review_wait_ms","Manual review wait"]]){const summary=measured.metrics[key];if(summary?.count)parts.push(label+" median "+summary.median+" ms · p95 "+summary.p95+" ms");}
      if(measured.completion_counts)parts.push((measured.completion_counts.finalization_timeout||0)+" of "+measured.sample_count+" measured turns used partial-transcript timeout fallback; "+(measured.completion_counts.manual_send||0)+" manual sends");
      for(const [mode,group] of Object.entries(measured.endpointing_modes||{})){
        const timing=group.metrics?.finalization_ms;
        parts.push(mode+" endpointing: "+group.sample_count+" turns, "+group.timeout_count+" timeouts"+(timing?.count?", finalization median "+timing.median+" ms":""));
      }
      if(measured.last_turn?.completion_reason==="finalization_timeout")parts.push("Last turn used the latest partial transcript after its finalization timeout; check the text.");
      if(measured.last_turn?.review_wait_ms!==null&&measured.last_turn?.review_wait_ms!==undefined)parts.push("Last manual review wait "+measured.last_turn.review_wait_ms+" ms (excluded from recognition timing)");
      parts.push(measured.note);
    }else parts.push("No completed local timing samples yet.");
    if(value.speech?.notice)parts.push(value.speech.notice);
    $("voice-audio-health").textContent=parts.join(" · ");
  };
  function paint(){
    const owner=account(),voice=capabilities().voice||{},active=!!voice.active;
    if(owner!==identity){identity=owner;$("voice-conversation-mode").value="turn";$("voice-wake-session").checked=false;$("voice-endpointing").value="fixed";$("voice-audio-health").textContent="";}
    $("voice-conversation-mode").disabled=$("voice-wake-session").disabled=$("voice-endpointing").disabled=active||localBusy||!state.connected;
    $("voice-audio-check").disabled=localBusy||!state.connected;
    if(voice.error)$("voice-audio-health").textContent=voice.error;
    else if(voice.speech?.fallback&&voice.speech.notice)$("voice-audio-health").textContent=voice.speech.notice;
    if(active){
      const label=voice.local_reply?"Answering on this Mac":voice.state==="holding"?"Speech ready · recognition paused · choose Send speech":voice.monitoring_reply?"Listening for a spoken interruption":voice.wake&&!voice.text?"Waiting for “Hey April”":voice.state==="listening"?"Listening":voice.state==="authorizing"?"Checking native speech permissions":voice.state==="finalizing"?"Finishing your speech":null;
      if(label){$("voice-status").textContent=label+" · "+(voice.locale||$("voice-locale").value);$("voice-banner-label").textContent=label;}
    }
  }
  document.addEventListener("april:state",paint);paint();
})();
