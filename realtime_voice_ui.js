/* Native cloud-audio controls. No credential, media capture or audio in the page. */
(() => {
  "use strict";
  const section=el("section","section-card"),body=$("voice-dialog").querySelector(".dialog-body");
  section.innerHTML='<h3>Real-time audio · optional</h3><p class="caption">A separate speech-to-speech conversation with natural audio and spoken interruption. Requires a dedicated OpenAI API key and separate API billing. Microphone audio goes to OpenAI during the session. Chat history, memory, files and connected tools are not included. APRIL does not save audio or captions.</p><div class="form-grid"><label class="stack-field">Voice<select id="realtime-voice"><option value="marin">Marin</option><option value="cedar">Cedar</option><option value="coral">Coral</option></select></label><label class="stack-field">Time limit<select id="realtime-minutes"><option value="5">5 minutes</option><option value="15" selected>15 minutes</option><option value="30">30 minutes</option></select></label></div><p id="realtime-status" class="caption" role="status"></p><p id="realtime-caption" class="voice-transcript" aria-label="Ephemeral real-time reply caption"></p><div class="dialog-actions"><button id="realtime-connect">Connect audio key</button><button id="realtime-disconnect">Disconnect</button><button id="realtime-mute">Mute microphone</button><button id="realtime-end">End real-time audio</button><button id="realtime-start" class="primary">Start real-time audio</button></div>';
  body.append(section);
  const banner=el("div","note");banner.id="realtime-banner";banner.hidden=true;
  const label=el("span"),end=el("button");end.textContent="End real-time audio";
  banner.append(label,end);$("voice-banner").insertAdjacentElement("afterend",banner);
  const call=(name,...args)=>action(()=>api()[name](...args));
  const control=(name,...args)=>directAction(()=>api()[name](...args));
  $("realtime-connect").onclick=()=>call("connect_realtime_voice");
  $("realtime-disconnect").onclick=()=>control("disconnect_realtime_voice");
  $("realtime-start").onclick=()=>call("start_realtime_voice",$("realtime-voice").value,Number($("realtime-minutes").value));
  $("realtime-mute").onclick=()=>control("mute_realtime_voice",!capabilities().realtime_voice?.muted);
  $("realtime-end").onclick=end.onclick=()=>control("end_realtime_voice");
  let identity=null;
  function paint(){
    const owner=state.connected?(capabilities().account_scope||state.email):null;
    if(owner!==identity){identity=owner;$("realtime-voice").value="marin";$("realtime-minutes").value="15";}
    const value=capabilities().realtime_voice||{},active=!!value.active;
    const phase={connecting:"Connecting",authorizing:"Checking microphone permission",listening:"Listening",responding:"Replying",ended:"Session ended",time_limit:"Session time limit reached",error:"Session stopped"}[value.state]||"Ready";
    const text=value.error||(!value.available?"Available in the macOS app.":active?`${value.muted?"Microphone muted":phase} · ${value.seconds||0}s / ${(value.limit_minutes||15)*60}s`:value.connected?`${phase} · Audio API connected` :"Connect a dedicated audio API key to enable this option.");
    $("realtime-status").textContent=text;
    $("realtime-caption").textContent=active?(value.caption||""):"";
    $("realtime-connect").disabled=!state.connected||active||localBusy;
    $("realtime-disconnect").disabled=!state.connected||!value.connected;
    $("realtime-start").disabled=!state.connected||!value.available||!value.connected||active||capabilities().voice?.active||localBusy||state.busy;
    $("realtime-end").disabled=!active;
    $("realtime-mute").disabled=!active||["connecting","authorizing"].includes(value.state);
    $("realtime-mute").textContent=value.muted?"Unmute microphone":"Mute microphone";
    $("realtime-voice").disabled=$("realtime-minutes").disabled=active;
    banner.hidden=!active;label.textContent="Real-time audio · "+text+" ";
    if(active){$("voice-start").disabled=true;$("voice-interrupt").disabled=true;}
  }
  document.addEventListener("april:state",paint);paint();
})();
