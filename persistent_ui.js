(() => {
  const host=$("running-tasks-dialog").querySelector(".dialog-body");
  const section=el("section","section-card");
  section.innerHTML='<h3>Persistent reasoning · Astra beta</h3>'+
    '<p class="caption">Run one text task on the OpenAI API for up to 24 hours. Separate billing and provider storage apply. No chat history, apps or files are sent. Cancel running tasks before deleting this chat.</p>'+
    '<div class="section-row"><button id="persistent-load">Load tasks for this chat</button><button id="persistent-key" hidden></button></div>'+
    '<div id="persistent-form" hidden><label class="stack-field">Task<textarea id="persistent-prompt" rows="4" maxlength="12000"></textarea></label>'+
    '<label>Output token limit<select id="persistent-limit"><option>16384</option><option>65536</option><option>131072</option></select></label>'+
    '<button id="persistent-send">Review billed task</button></div>'+
    '<label><input type="checkbox" id="persistent-auto"> Refresh one running task each minute while this panel is open</label>'+
    '<div id="persistent-rows"></div><pre id="persistent-result" style="white-space:pre-wrap;overflow-wrap:anywhere"></pre>'+
    '<details><summary>Other optional API connections</summary><p class="caption">Each service uses its own Keychain entry and separate billing. On-device dictation and meeting transcription need no API key.</p>'+
    '<button id="api-voice">Connect real-time voice</button> <button id="api-recording">Connect recording analysis</button> <button id="api-image">Connect images</button></details>';
  host.append(section);
  const key=$("persistent-key"),rows=$("persistent-rows"),result=$("persistent-result"),field=$("persistent-prompt");
  let scope="",generation=0,waiting=false,connected=false;
  let queue=[],pointer=0;
  setInterval(()=>{
    if(!waiting&&queue.length&&$("running-tasks-dialog").open&&!document.hidden&&$("persistent-auto").checked){
      run("check",queue[pointer++%queue.length]);
    }
  },60000);
  async function run(op,id=""){
    if(waiting||!current)return;
    const stamp=generation;waiting=true;
    try{
      const r=await action(()=>api().persistent_task(current,op,id,op==="start"?field.value:"",Number($("persistent-limit").value)),true);
      if(stamp!==generation||!r)return;
      if(op==="view"){result.textContent=r.prompt+"\n\n"+(r.answer||r.status);return;}
      if(op==="start")field.value="";
      key.hidden=false;key.textContent=r.connected?"Disconnect API key":"Connect dedicated API key";connected=r.connected;
      $("persistent-form").hidden=!connected;rows.replaceChildren();
      queue=[];
      for(const row of r.tasks){
        const item=el("div","section-card"),view=el("button","","View");
        view.onclick=()=>run("view",row.id);item.append(el("p","",row.title+" · "+row.status),view);
        if(r.connected&&["queued","in_progress"].includes(row.status)){
          queue.push(row.id);
          const refresh=el("button","","Check status"),stop=el("button","","Cancel task");
          refresh.onclick=()=>run("check",row.id);stop.onclick=()=>run("cancel",row.id);item.append(refresh,stop);
        }
        rows.append(item);
      }
      if(!r.tasks.length)rows.append(el("p","caption","No tasks in this chat."));
    }finally{if(stamp===generation)waiting=false;}
  }
  $("persistent-load").onclick=()=>run("list");key.onclick=()=>run(connected?"disconnect":"connect");
  $("persistent-send").onclick=()=>run("start");
  $("api-voice").onclick=()=>action(()=>api().connect_realtime_voice());
  $("api-recording").onclick=()=>action(()=>api().recording_connect());
  $("api-image").onclick=()=>action(()=>api().connect_images());
  document.addEventListener("april:state",()=>{
    const next=JSON.stringify([state.connected,capabilities().account_scope||state.email,current,state.private_chat,state.temporary]);
    if(scope!==next){
      scope=next;generation++;waiting=connected=false;rows.replaceChildren();key.hidden=$("persistent-form").hidden=true;
      queue=[];pointer=0;$("persistent-auto").checked=false;
      result.textContent=field.value="";
    }
    section.hidden=!state.connected||!current||!!state.temporary||!!state.private_chat;
  });
})();
