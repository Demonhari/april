/* Explicit-session native voice controls. No microphone or wake activation on load. */
(() => {
  "use strict";
  const body=$("voice-dialog").querySelector(".dialog-body"),section=el("section","section-card");
  section.innerHTML='<label class="stack-field">Conversation style<select id="voice-conversation-mode"><option value="turn">Take turns · pause microphone during replies</option><option value="interrupt">Spoken interruption · native echo cancellation required</option></select></label><label class="check-label"><input id="voice-wake-session" type="checkbox"> Wait for “Hey April” before each request in this session</label><p class="caption">Spoken interruption listens during replies and keeps the first words of your interruption. It requires a supported Mac audio device. Wake listening starts only after you start this session; ending voice stops it. Device changes require restarting voice.</p><button id="voice-audio-check">Check voice audio</button><p id="voice-audio-health" class="caption" role="status"></p>';
  body.append(section);
  let identity=null;
  const account=()=>state.connected?(capabilities().account_scope||state.email):null;
  $("voice-start").onclick=async()=>{
    const owner=account(),tools=selectedToolLabels(),mode=$("voice-conversation-mode").value,wake=$("voice-wake-session").checked;
    const result=await action(async()=>{
      if(!current){const created=await api().new_chat(false,$("project-filter").value);if(created.error)return created;current=created.value;version++;snapshot="";}
      return api().start_voice(current,model(),genOptions(),$("voice-locale").value,mode,wake);
    });
    if(result&&owner===account()){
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
    if(value.speech?.notice)parts.push(value.speech.notice);
    $("voice-audio-health").textContent=parts.join(" · ");
  };
  function paint(){
    const owner=account(),voice=capabilities().voice||{},active=!!voice.active;
    if(owner!==identity){identity=owner;$("voice-conversation-mode").value="turn";$("voice-wake-session").checked=false;$("voice-audio-health").textContent="";}
    $("voice-conversation-mode").disabled=$("voice-wake-session").disabled=active||localBusy||!state.connected;
    $("voice-audio-check").disabled=localBusy||!state.connected;
    if(voice.error)$("voice-audio-health").textContent=voice.error;
    else if(voice.speech?.fallback&&voice.speech.notice)$("voice-audio-health").textContent=voice.speech.notice;
    if(active){
      const label=voice.monitoring_reply?"Listening for a spoken interruption":voice.wake&&!voice.text?"Waiting for “Hey April”":voice.state==="listening"?"Listening":voice.state==="authorizing"?"Checking native speech permissions":voice.state==="finalizing"?"Finishing your speech":null;
      if(label){$("voice-status").textContent=label+" · "+(voice.locale||$("voice-locale").value);$("voice-banner-label").textContent=label;}
    }
  }
  document.addEventListener("april:state",paint);paint();
})();
