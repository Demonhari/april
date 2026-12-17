/* Explicit-session native voice controls. No microphone or wake activation on load. */
(() => {
  "use strict";
  const body=$("voice-dialog").querySelector(".dialog-body"),section=el("section","section-card");
  section.innerHTML='<label class="stack-field">Conversation style<select id="voice-conversation-mode"><option value="turn">Take turns · ignore input during replies</option><option value="interrupt">Spoken interruption · native echo cancellation required</option></select></label><label class="check-label"><input id="voice-wake-session" type="checkbox"> Wait for “Hey April” before each request in this session</label><p class="caption">Spoken interruption listens during replies and keeps the first words of your interruption. It requires a supported Mac audio device. Try “Hey April, what’s on my agenda?” or “Hey April, end voice”. Wake listening runs only in this session. Device changes require restarting voice.</p><button id="voice-audio-check">Check voice audio</button><p id="voice-audio-health" class="caption" role="status"></p>';
  body.append(section);
  const route=el("label","stack-field"),intro=body.querySelector("p.note"),original=intro.textContent;
  route.innerHTML='Conversation recognition<select id="voice-local-engine"><option value="local">Automatic · English and Malayalam</option><option value="local-ml">Malayalam · on this Mac</option><option value="apple">Mac speech · selected language and tools</option></select>';
  intro.before(route);
  const engine=$("voice-local-engine"),language=$("voice-locale").parentElement;
  const localMode=()=>!!capabilities().local_voice_available&&engine.value!=="apple";
  function routeInfo(){
    const local=localMode();
    intro.textContent=local?"Wake detection, transcription and playback run on this Mac. Questions beyond local commands use your signed-in plan as text. No paid API fallback or connected tools.":original;
    language.firstChild.textContent=local?"Language for dictation and Mac speech":"Recognition language";
    $("voice-tools-note").hidden=local;
    if(local&&!capabilities().voice?.active)$("voice-transcript").textContent=$("voice-wake-session").checked?
      "Start a conversation, then say “Hey April, what time is it?” or pause after the greeting.":"Start a conversation and ask a question in English or Malayalam.";
  }
  engine.onchange=()=>{if(!localMode())$("voice-transcript").textContent="";routeInfo();};
  $("voice-wake-session").addEventListener("change",routeInfo);
  const level=el("label","caption","Microphone "),meter=el("meter");
  level.hidden=true;
  level.append(meter);
  $("voice-status").after(level);
  const wakeActions=el("div","dialog-actions");
  wakeActions.hidden=true;
  $("voice-transcript").after(wakeActions);
  function wakeButton(name,label){
    const button=el("button","",label);
    button.id="voice-wake-"+name;
    button.onclick=async()=>{
      const voice=capabilities().voice;
      if(!voice?.utterance_id||!voiceDialog.open)return;
      const id=voice.utterance_id;
      await action(()=>api().setup_voice_wake(name,id));
      if(!voiceDialog.open)discardCheck();
    };
    wakeActions.append(button);
    return button;
  }
  const check=wakeButton("check","Check “Hey April”"),clear=wakeButton("clear","Forget alternate phrase"),
    test=wakeButton("test","Test greeting"),ask=wakeButton("ask","Ask now"),
    cancel=wakeButton("cancel","Cancel"),use=wakeButton("use","Use for this session");
  ask.title="Skip the greeting for one question. Start speaking within five seconds.";
  test.title="Check your greeting against your approved examples without sending a question.";
  use.className="primary";
  function discardCheck(){
    const voice=capabilities().voice;
    if(voice?.wake_check&&voice.utterance_id&&state.connected){
      $("voice-transcript").textContent="";
      directAction(()=>api().setup_voice_wake("cancel",voice.utterance_id));
    }
  }
  const ending=el("label","stack-field");
  ending.innerHTML='Voice turn endings<select id="voice-endpointing"><option value="fixed">Saved pause</option><option value="fast">Fast · pause up to 0.8 seconds</option><option value="adaptive">Adaptive · allow slower phrases</option><option value="manual">Manual · choose Send speech</option></select><span class="caption">Fast endings may cut off slower speech. Adaptive uses local transcript cadence and can wait up to four seconds. Manual pauses recognition and holds text after a final result or 50 seconds. In spoken-interruption mode the shared microphone stays active until End voice; turn-based mode stops its microphone while text is held.</span>';
  section.prepend(ending);
  let identity=null,dialogGeneration=0,wasActive=false;
  const account=()=>state.connected?(capabilities().account_scope||state.email):null;
  const voiceDialog=$("voice-dialog"),invalidateStart=()=>{++dialogGeneration;};
  voiceDialog.querySelector('[data-close="voice-dialog"]').addEventListener("click",invalidateStart,true);
  voiceDialog.addEventListener("cancel",invalidateStart);
  voiceDialog.addEventListener("close",()=>{if(!voiceDialog.open){invalidateStart();discardCheck();}});
  $("voice-start").onclick=async()=>{
    const owner=account(),origin=current,lifetime=dialogGeneration,tools=selectedToolLabels(),mode=$("voice-conversation-mode").value,wake=$("voice-wake-session").checked;
    const chosenModel=model(),options=genOptions(),locale=$("voice-locale").value,endpointing=$("voice-endpointing").value;
    const local=localMode(),recognitionLocale=engine.value==="local-ml"?"ml-IN":locale.startsWith("en-")?locale:"en-US";
    let startedChat=origin;
    const result=await action(async()=>{
      if(!origin){
        const created=await api().new_chat(false,$("project-filter").value);if(created.error)return created;
        if(owner!==account()||lifetime!==dialogGeneration||current!==origin||!voiceDialog.open)return {value:false};
        startedChat=created.value;current=startedChat;version++;snapshot="";
      }
      if(owner!==account()||lifetime!==dialogGeneration||current!==startedChat||!voiceDialog.open)return {value:false};
      if(local)return api().start_voice(startedChat,chosenModel,{effort:options.effort||"auto"},recognitionLocale,mode,wake,endpointing,"local");
      return api().start_voice(startedChat,chosenModel,options,locale,mode,wake,endpointing);
    });
    if(result&&owner===account()&&current===startedChat){
      voiceToolDescription=local?"This voice session · Plan text only":"This voice session · "+(tools.length?tools.join(" · "):"No connected tools");if(!local)resetTurnTools();paintVoice();paint();
    }
  };
  $("voice-audio-check").onclick=async()=>{
    const owner=account(),value=await readAction(()=>api().voice_health());
    if(!value||owner!==account())return;
    const health=value.health,parts=[];
    if(value.wake&&value.detector)parts.push("Wake detector · "+value.detector);
    if(value.wake_counts?.attempts)parts.push(value.wake_counts.attempts+" attempts");
    if(health){
      parts.push(health.voice_processing?"Native echo cancellation active":"Native echo cancellation inactive");
      if(health.sample_rate)parts.push(Math.round(health.sample_rate/1000)+" kHz input");
      if(health.stalled)parts.push("No recent microphone audio. Check Sound → Input in System Settings, then restart voice.");
      else if(health.last_audio_ms==null)parts.push("Waiting for microphone audio");
      else {
        parts.push("Last microphone buffer "+health.last_audio_ms+" ms ago");
        if(health.input_level!=null)parts.push("Input level "+(health.input_level*100).toFixed(1)+"%");
      }
      if(value.wake_pending)parts.push("Wake phrase detected");
      else if(value.wake_notice==="no_words")parts.push("The microphone picked up sound, but speech recognition returned no words.");
      else if(value.wake_notice==="unmatched")parts.push("Speech recognised without a matching wake phrase.");
      else if(value.wake&&health.speech_detected&&!value.text)parts.push("Speech detected without a matching wake phrase");
      else if(health.last_signal_ms!=null)parts.push("Microphone signal detected");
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
  function voiceLabel(voice){
    if(voice.state==="authorizing")return "Checking native speech permissions";
    if(voice.local_auto&&voice.wake_check==="review")return voice.wake_testing?"Greeting test · input ignored":"Review greeting · input ignored";
    if(voice.wake_check==="review")return voice.wake_testing?"Microphone paused · greeting test":"Microphone paused · review wake phrase";
    if(voice.wake_check==="recording")return voice.state==="finalizing"?"Checking speech":"Say “Hey April” once";
    if(voice.wake_reply)return "Yes?";
    if(voice.state==="holding"&&voice.endpoint_reason==="language_review")return "Check the language · Send speech or Interrupt to retry";
    if(voice.decoding&&voice.state==="listening")return "Transcribing on this Mac";
    if(voice.local_reply)return "Answering on this Mac";
    if(voice.state==="holding")return "Speech ready · recognition paused · choose Send speech";
    if(voice.state==="finalizing")return voice.text?"Finishing your speech":"Checking speech";
    if(voice.health?.stalled)return "No microphone audio · check Sound → Input";
    if(voice.local_auto){
      if(voice.listener_state==="CAPTURING")return "Listening to your question";
      if(voice.listener_state==="QUESTION_WINDOW"||voice.wake_pending)return "Heard you — ask now (5 s)";
      if(voice.monitoring_reply)return "Listening for a spoken interruption";
      if(voice.state!=="listening"||voice.listener_state==="PLAYBACK_GATED")return "Answering";
      if(voice.wake)return "Listening for Hey April"+(voice.example_count?" · "+voice.example_count+(voice.example_count===1?" example":" examples"):"");
    }
    if(voice.wake_pending)return "I’m listening · ask now";
    if(voice.monitoring_reply)return "Listening for a spoken interruption";
    if(voice.state!=="listening")return null;
    if(!voice.wake||voice.text)return "Listening";
    if(voice.wake_notice==="unmatched"&&voice.wake_report)return "Greeting missed · waiting for “Hey April”";
    if(voice.health?.speech_detected||voice.wake_notice==="unmatched")return "Speech heard · waiting for “Hey April”";
    if(voice.wake_notice==="no_words")return "Audio received · no words recognised";
    return voice.wake_tuned?"Waiting for “Hey April” · alternate phrase enabled":"Waiting for “Hey April”";
  }
  function exampleResult(report){
    if(!report)return "";
    if(report.status==="long")return "I heard a longer sound. Pause before and after “Hey April”.";
    if(report.status==="short")return "I only heard part of the greeting. Wait for the microphone, then say “Hey April” once.";
    if(report.status==="quiet")return "I couldn’t hear the greeting. Check your Mac microphone or move closer.";
    if(report.status==="unclear")return "I couldn’t distinguish the greeting. Try again in a quieter place.";
    if(!Number.isFinite(report.distance))return "";
    return (report.matched?"Matched your example. ":"No example matched. ")+report.duration_ms+
      " ms of sound · distance "+report.distance+" (closer to zero is better, below "+report.limit+" matches).";
  }
  function exampleReview(voice){
    const result=exampleResult(voice.wake_report);
    if(voice.wake_testing)return (result||"No greeting detected.")+" Nothing was sent or added. Choose Done to resume listening.";
    if(!voice.example_ready){
      if(result)return result;
      return exampleResult({status:voice.example_status})||"I couldn’t distinguish the greeting. Try again in a quieter place.";
    }
    const more=voice.example_count>=voice.example_limit?"This replaces the oldest example. ":"You can add another example at a different speed. ";
    return (result?result+" ":"")+"Use this only if you said “Hey April” on its own. "+more+"Sound patterns stay on this Mac until you end voice.";
  }
  function paint(){
    const owner=account(),voice=capabilities().voice||{},active=!!voice.active;
    const input=voice.health?.input_level;
    level.hidden=!active||(!voice.wake&&!voice.local_auto)||voice.state!=="listening"||!!voice.health?.stalled||!Number.isFinite(input);
    meter.value=level.hidden?0:input;
    const checking=voice.wake_check==="recording",review=voice.wake_check==="review";
    wakeActions.hidden=!(active&&voice.wake&&voice.mode==="turn"&&voice.utterance_id&&
      (checking||review||(voice.state==="listening"&&!voice.text&&!voice.wake_pending)));
    check.hidden=checking||!!(review&&voice.wake_testing);
    ask.hidden=!voice.local_auto||checking||review;
    test.hidden=!voice.local_auto||!voice.example_count||checking||(review&&!voice.wake_testing);
    test.textContent=review?"Test again":"Test greeting";
    cancel.textContent=review&&voice.wake_testing?"Done":"Cancel";
    check.textContent=review?"Try again":!voice.local_auto?"Check “Hey April”":voice.example_count?"Teach another pace":"Teach my “Hey April”";
    clear.textContent=voice.local_auto?"Forget examples":"Forget alternate phrase";
    clear.hidden=!voice.wake_tuned||checking||review;
    use.hidden=!review||!!voice.wake_testing||!(voice.wake_sample||voice.example_ready);
    cancel.hidden=!checking&&!review;
    for(const button of wakeActions.children)button.disabled=localBusy||!state.connected;
    $("voice-interrupt").disabled=!active||checking||review;
    $("voice-banner-interrupt").disabled=checking||review;
    const hasLocal=!!capabilities().local_voice_available;
    if(owner!==identity||route.hidden===hasLocal){
      identity=owner;route.hidden=!hasLocal;engine.value=hasLocal?"local":"apple";
      $("voice-conversation-mode").value="turn";$("voice-wake-session").checked=hasLocal;
      $("voice-endpointing").value="fixed";$("voice-audio-health").textContent="";
    }
    engine.disabled=active||localBusy||!state.connected;
    routeInfo();
    $("voice-conversation-mode").disabled=$("voice-wake-session").disabled=$("voice-endpointing").disabled=active||localBusy||!state.connected;
    $("voice-audio-check").disabled=localBusy||!state.connected;
    if(active&&!wasActive)$("voice-audio-health").textContent="";
    wasActive=active;
    if(voice.error){
      $("voice-audio-health").textContent=voice.error;
      $("voice-status").textContent=voice.error;
    }
    else if(voice.speech?.fallback&&voice.speech.notice&&!$("voice-audio-health").textContent)$("voice-audio-health").textContent=voice.speech.notice;
    if(active){
      const label=voiceLabel(voice);
      if(label){$("voice-status").textContent=label+" · "+(voice.malayalam_only?"Malayalam":voice.local_auto?"English / Malayalam":voice.locale||$("voice-locale").value)+(voice.wake&&voice.detector?" · "+voice.detector:"");$("voice-banner-label").textContent=label;}
      if(checking){
        $("voice-transcript").textContent=voice.state==="authorizing"?"Preparing the microphone…":
          voice.wake_testing?"Say “Hey April” once, then pause. This test only compares your examples on this Mac. No question will be sent.":
          voice.local_auto?(voice.example_count?"Say “Hey April” once at a different speed, then pause.":"Say “Hey April” once at your usual speed, then pause."):
          "Say just “Hey April” and pause. This eight-second check stays on your Mac and sends no commands.";
      }else if(review){
        $("voice-transcript").textContent=!voiceDialog.open?"":voice.local_auto?
          exampleReview(voice):
          voice.wake_sample?
          "Your Mac heard “"+voice.wake_sample+"”. Use this only if it matches what you said. These words can wake APRIL and start a request until you end voice.":
          "No short greeting recognised. Check Sound → Input and your recognition language, then try again.";
      }else if(voice.wake&&!voice.text&&voice.state==="listening"){
        $("voice-transcript").textContent=voice.health?.stalled?"Select a working microphone in macOS, then end and restart voice.":
          voice.listener_state==="CAPTURING"?"Finish your question and pause.":
          voice.wake_pending?"Ask your question now. You can say “What time is it?”":
          voice.local_auto&&voice.example_count&&voice.wake_report?exampleResult(voice.wake_report)+" Choose Ask now to skip the greeting for one question.":
          voice.local_auto&&voice.example_count?"Say “Hey April” and wait for “Yes?”. Test greeting checks your examples. Ask now skips the greeting for one question.":
          voice.wake_notice==="unmatched"?(voice.mode==="turn"?"Choose Check “Hey April” to see what your Mac heard and approve an alternate phrase.":"Try “April, what time is it?” To check recognition, choose End voice, then Dictate a message."):
          voice.wake_notice==="no_words"?"Your microphone picked up sound. Check your recognition language and microphone input.":
          "Try “Hey April, what time is it?” Only the words after the greeting appear here.";
      }
    }
  }
  document.addEventListener("april:state",paint);paint();
})();
