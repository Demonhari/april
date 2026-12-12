/* Recommendations are calculated locally. Only deliberate selections grant tools. */
(() => {
  "use strict";
  const root=$("suggested-tools"), auto=$("smart-web"), repairs=$("repair-attempts");
  let last="", scope="", serial=0, timer=null;
  function refresh(){
    const account=capabilities().account_scope || state.email || "";
    const blocked=!state.connected||state.private_chat||state.private||state.temporary;
    const key=JSON.stringify([account,current,!!blocked]);
    if(key!==scope){
      if($("web").dataset.single){$("web").checked=false;delete $("web").dataset.single;}
      $("source-filter").value="";$("source-start").value="1";
      scope=key;auto.checked=false;repairs.value="0";
    }
    $("source-choose").disabled=!!blocked||state.busy||localBusy;
    auto.disabled=!!blocked||state.busy||localBusy||$("experience").value!=="auto";
    repairs.disabled=!!blocked||state.busy||localBusy||!$("tool-execute").checked;
    const text=$("input").value.trim(), connector=$("connector");
    const fingerprint=JSON.stringify([key,text,connector.value,state.connections,$("web").checked,
      auto.checked,$("experience").value,!!state.busy,localBusy]);
    if(fingerprint===last)return;
    last=fingerprint;const request=++serial;
    root.replaceChildren();root.hidden=true;clearTimeout(timer);
    if(blocked||state.busy||localBusy||text.length<4||text.length>16000||$("experience").value!=="auto")return;
    timer=setTimeout(async()=>{
      try{
        const hints=(await api().suggest_turn_tools(text))?.value;
        if(!hints||serial!==request||text!==$("input").value.trim())return;
        function offer(label,choose){
          const button=el("button","",label);
          button.onclick=()=>{if(request!==serial)return;choose();paintTurnOptions();refresh();};
          root.append(button);
        }
        if(hints.web&&!$("web").checked){
          if(auto.checked)root.append(el("span","","Current information · automatic search selected"));
          else offer("Search the web for this message",()=>{$("web").checked=true;$("web").dataset.single="yes";});
        }
        if(!connector.value)for(const app of hints.apps||[]){
          if(state.connections?.[app]&&Array.from(connector.options).some(o=>o.value===app))
            offer("Use "+connectionNames[app],()=>{connector.value=app;});
        }
        root.hidden=!root.childNodes.length;
      }catch(_){/* Suggestions must never block normal chat. */}
    },250);
  }
  $("source-choose").onclick=async()=>{
    if(!$("source-start").reportValidity())return;
    const saved=scope,added=await action(()=>api().choose_source_window(Number($("source-start").value),$("source-filter").value));
    if(added&&saved===scope)$("turn-options-dialog").close();
  };
  $("web").addEventListener("change",()=>{delete $("web").dataset.single;});
  for(const id of ["smart-web","web","connector","experience","tool-execute"])
    $(id).addEventListener("change",()=>{refresh();paintTurnOptions();});
  $("input").addEventListener("input",refresh);
  document.addEventListener("april:state",refresh);
  refresh();
})();
