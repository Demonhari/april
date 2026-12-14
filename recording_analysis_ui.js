/* Trusted native recording controls. Media and API credentials never enter this UI. */
(() => {
  "use strict";
  const section=el("section","section-card");
  section.innerHTML=`<h3>Audio and video analysis</h3><p class="caption">Ask about speech, sounds or events in a recording. Use reviewed stills and an on-device transcript with plan chat, or connect a separately billed API to analyze the recording. Review the file and question before each analysis.</p><div class="dialog-actions"><button id="recording-open">Open recording analysis</button><button id="recording-connect">Connect recording API</button><button id="recording-disconnect">Disconnect recording API</button></div><p id="recording-setup" class="note" role="status"></p>`;
  $("capabilities-dialog").querySelector(".dialog-body").append(section);
  const dialog=el("dialog","workspace-dialog");dialog.id="recording-dialog";
  dialog.setAttribute("aria-labelledby","recording-title");
  dialog.innerHTML=`<div class="dialog-head"><h2 id="recording-title">Analyze a recording</h2><button id="recording-close">Close</button></div><div class="dialog-body"><p class="caption">Choose audio up to 32 MiB and twenty minutes, or video up to 128 MiB and ten minutes. FFmpeg and FFprobe inspect the selected file locally. Plan chat receives only the reviewed still frames and transcript. The separate recording API can inspect original audio or requested video segments.</p><button id="recording-choose">Choose recording</button><p id="recording-source" class="note"></p><label class="stack-field">What would you like to know?<textarea id="recording-question" maxlength="6000" rows="3" placeholder="Summarize the discussion with timestamps, or inspect the event around 00:30."></textarea></label><h3>Use plan chat</h3><label><input type="checkbox" id="recording-speech" checked> Transcribe up to five minutes on this Mac using the selected voice language</label><div class="dialog-actions"><button id="recording-prepare">Review local evidence</button><button id="recording-plan" class="primary" disabled>Ask in chat</button></div><div id="recording-evidence"></div><h3>Separate recording API</h3><div class="dialog-actions"><button id="recording-start">Review and analyze</button><button id="recording-cancel">Cancel analysis</button><button id="recording-refresh">Refresh results</button></div><p id="recording-status" class="note" role="status" aria-live="polite"></p><div id="recording-results"></div></div>`;
  document.body.append(dialog);
  const shortcut=el("button","","Recording");
  shortcut.id="composer-recording";
  shortcut.title="Review an audio or video file in chat or use the recording API";
  $("attach").after(shortcut);
  shortcut.onclick=async()=>{
    if(!current){
      const id=await action(()=>api().new_chat(false,$("project-filter").value));
      if(!id)return;
      select(id);
    }
    paint();

    if(!$("recording-question").value)$("recording-question").value=$("input").value.slice(0,6000);
    $("recording-open").click();
    if(!selected)$("recording-choose").click();
  };
  let scope=null,chat=null,selected=null,job=null,epoch=0,polling=false,timer=null;
  const who=()=>state.connected?(capabilities().account_scope||state.email):null;
  const valid=(token,owner,id)=>token===epoch&&owner===who()&&id===current;
  const cap=()=>capabilities().recording_analysis||{};
  let localKey="";
  function clearEvidence(){localKey="";$("recording-evidence").replaceChildren();$("recording-plan").disabled=true;}
  $("recording-speech").onchange=clearEvidence;
  $("recording-prepare").onclick=async()=>{
    if(!selected)return;
    const token=epoch,owner=who(),id=current,file=selected;
    clearEvidence();
    const r=await action(()=>api().recording_chat(id,file.id,"prepare",$("recording-speech").checked,$("voice-locale").value));
    if(!r||file!==selected||!valid(token,owner,id))return;
    const root=$("recording-evidence");
    for(const part of r.evidence){
      if(part.type==="input_text")root.append(el("p","caption",part.text));
      else if(part.type==="input_image"&&/^data:image\/png;base64,/.test(part.image_url)){
        const img=el("img");img.src=part.image_url;img.alt="Selected recording frame";img.style.maxWidth="100%";root.append(img);
      }else {clearEvidence();return;}
    }
    localKey=r.key;paint();
  };
  $("recording-plan").onclick=async()=>{
    if(!localKey||!selected)return;
    const token=epoch,owner=who(),id=current,question=$("recording-question").value;
    const r=await action(()=>api().recording_chat(id,selected.id,"send",true,"",question,model(),localKey));
    if(!valid(token,owner,id))return;
    clearEvidence();
    if(r){
      if($("input").value===question){$("input").value="";$("input").dispatchEvent(new Event("input"));}
      dialog.close();$("capabilities-dialog").close();
    }
  };
  function clear(){clearEvidence();epoch++;selected=null;job=null;$("recording-question").value="";$("recording-source").textContent="";$("recording-results").replaceChildren();$("recording-status").textContent="";if(timer)clearTimeout(timer);timer=null;dialog.close();}
  function paint(){
    if(scope!==who()||chat!==current){clear();scope=who();chat=current;}
    const busy=!scope||!chat||state.temporary||state.private_chat||state.private||localBusy||state.busy;
    const info=cap();
    shortcut.disabled=!!(!scope||state.temporary||state.private_chat||state.private||localBusy||state.busy);
    $("recording-open").disabled=busy;
    $("recording-connect").disabled=busy||job?.status==="running";
    $("recording-disconnect").disabled=!scope||!info.connected||localBusy;
    $("recording-choose").disabled=busy||job?.status==="running";
    $("recording-prepare").disabled=busy||!selected||job?.status==="running";
    $("recording-plan").disabled=$("recording-prepare").disabled||!localKey;
    $("recording-start").disabled=busy||!selected||!info.connected||job?.status==="running";
    $("recording-cancel").disabled=!scope||job?.status!=="running";
    $("recording-refresh").disabled=busy;
    $("recording-setup").textContent=info.error||(info.connected?"Recording API connected. ":"Plan chat available. Add a key only for the separate recording API. ")+(info.decoder?.available?"Local decoder ready.":"Install FFmpeg and FFprobe for recording inspection.");
  }
  function showResults(results){
    const root=$("recording-results");root.replaceChildren();
    for(const row of results||[]){
      const card=el("section","section-card"),answer=el("p","",row.answer||""),use=el("button","","Add analysis to a message");answer.style.whiteSpace="pre-wrap";
      card.append(el("h3","",row.source?.name||"Recording"),el("p","caption",row.question||""),answer);
      const reads=row.video_reads||[],coverage=row.coverage;
      if(coverage){
        card.append(el("p","caption",coverage.sampled_frames+" distinct frame times · "+coverage.read_window_seconds+" s of read windows across "+coverage.duration_seconds+" s. "+coverage.note));
        const gaps=[...(coverage.outside_read_windows||[]).map(interval=>["",interval]),
          ...(coverage.largest_frame_gaps||[]).map(interval=>["visual detail ",interval]),
          ...(coverage.audio_gaps||[]).map(interval=>["sound ",interval])];
        for(const [focus,[start,end]] of gaps){

          const fill=el("button","","Ask about "+focus+start+"–"+end+" s");
          fill.onclick=()=>{
            $("recording-question").value="Focus on "+focus+start+"–"+end+" seconds. Describe what you actually observe and cite the timestamps. Flag any remaining gaps.";
            $("recording-status").textContent="Choose the same video and review the new request before running it.";
            $("recording-question").focus();
          };
          card.append(fill);
        }
      }
      if(reads.length)card.append(el("p","caption","Inspected intervals: "+reads.map(r=>`${r.start_seconds}–${r.end_seconds}s (${r.frame_count} frames${r.audio_returned?", audio":""}; ${r.state})`).join(" · ")));
      card.append(el("p","caption",row.note||""),use);
      use.onclick=async()=>{const token=epoch,owner=who(),id=current;const value=await action(()=>api().recording_attach_result(id,row.id));if(value&&valid(token,owner,id)){dialog.close();$("capabilities-dialog").close();$("input").focus();}};
      root.append(card);
    }
  }
  async function refresh(){
    if(polling||!dialog.open||!scope||!chat)return;
    polling=true;const token=epoch,owner=who(),id=current;
    try{
      // Read-only status polling uses the same scoped bridge but does not hold
      // the composer's action lock while an independent recording task runs.
      const response=await api().recording_status(id);
      if(!valid(token,owner,id))return;
      const value=response?.value;
      if(!value){$("recording-status").textContent=response?.error||"Recording status is unavailable.";return;}
      job=value.job;showResults(value.results);
      $("recording-status").textContent=job?.status==="running"?"Analyzing the reviewed recording…":job?.error||(job?.status==="complete"?"Analysis complete. Inspect its timestamps and read receipts.":job?.status==="cancelled"?"Analysis cancelled. No automatic retry.":"");
      paint();
      if(job?.status==="running")timer=setTimeout(refresh,1500);
    }catch(_){if(valid(token,owner,id))$("recording-status").textContent="Recording status is unavailable.";}
    finally{polling=false;}
  }
  $("recording-connect").onclick=async()=>{await action(()=>api().recording_connect());paint();};
  $("recording-disconnect").onclick=async()=>{await action(()=>api().recording_disconnect());job=null;paint();};
  $("recording-open").onclick=()=>{paint();dialog.showModal();refresh();};
  $("recording-close").onclick=()=>dialog.close();
  $("recording-choose").onclick=async()=>{const token=epoch,owner=who(),id=current;const value=await action(()=>api().recording_choose(id));if(!value||!valid(token,owner,id))return;clearEvidence();selected=value;$("recording-source").textContent=`${value.name} · ${value.kind} · ${(value.bytes/1048576).toFixed(2)} MiB · ${value.metadata.duration_seconds.toFixed(2)} seconds`;paint();};
  $("recording-start").onclick=async()=>{if(!selected)return;const token=epoch,owner=who(),id=current;const value=await action(()=>api().recording_start(id,selected.id,$("recording-question").value));if(value&&valid(token,owner,id)){job=value;paint();refresh();}};
  $("recording-cancel").onclick=async()=>{const token=epoch,owner=who(),id=current;await action(()=>api().recording_cancel(id));if(valid(token,owner,id))refresh();};
  $("recording-refresh").onclick=refresh;
  dialog.addEventListener("close",()=>{if(timer)clearTimeout(timer);timer=null;});
  document.addEventListener("april:state",paint);paint();
})();
