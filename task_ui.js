"use strict";
(() => {
  const button=el("button","","Running tasks");button.id="running-tasks-open";
  $("work-board").after(button);
  const dialogNode=el("dialog","workspace-dialog");dialogNode.id="running-tasks-dialog";
  const heading=el("div","dialog-head"),close=el("button","","Close");
  heading.append(el("h2","","Running tasks"),close);close.onclick=()=>dialogNode.close();
  const body=el("div","dialog-body"),list=el("div"),note=el("p","note",
    "Run up to four independent chats, including scheduled reads. To use the same browser, coding workspace, app controls or voice output, wait for its current task to finish. Stop affects only the selected task.");
  body.append(note,list);dialogNode.append(heading,body);document.body.append(dialogNode);
  const panel=el("fieldset"),legend=el("legend","","Keep working");panel.id="task-continuation-options";
  const label=el("label"),enabled=el("input");enabled.type="checkbox";enabled.checked=true;enabled.id="task-auto-continue";
  label.append(enabled,document.createTextNode(" Continue this task automatically"));
  const segments=el("select"),minutes=el("select");segments.id="task-max-segments";minutes.id="task-max-minutes";
  for(const n of [2,4,8,12,24,48,96]){const option=el("option","",n+" segments");option.value=String(n);segments.append(option);}segments.value="4";
  for(const n of [10,20,45,60,120,240,480,1440]){const option=el("option","",n+" minutes");option.value=String(n);minutes.append(option);}minutes.value="20";
  const durationLabel=el("label","","Task time limit ");durationLabel.append(minutes);
  const segmentLabel=el("label","","Task segment limit ");segmentLabel.append(segments);
  panel.append(legend,label,segmentLabel,durationLabel,el("p","note",
    "Work, Code and Research can continue with the same selected tools. Usage counts toward your plan. APRIL pauses for review, changed permissions, uncertain actions or repeated work. Closing APRIL stops local tasks."));
  $("research-plan").closest("details").before(panel);
  window.aprilAutoOptions=()=>{
    const auto_continue=$("experience").value!=="chat"&&enabled.checked;
    if(!auto_continue)return {auto_continue,max_segments:4,max_minutes:20};
    const max_segments=Number(segments.value),max_minutes=Number(minutes.value);
    return {auto_continue,max_segments,max_minutes,...(max_segments>12||max_minutes>120?{long_session:true}:{})};
  };
  function paint(){
    const rows=state.running_tasks||[];button.textContent="Running tasks"+(rows.length?" · "+rows.length:"");
    button.disabled=!state.connected||localBusy;
    const busy=localBusy||state.busy;enabled.disabled=busy;segments.disabled=minutes.disabled=busy||!enabled.checked;
    panel.hidden=$("experience").value==="chat";
    if(!dialogNode.open)return;
    list.replaceChildren();
    if(!rows.length)list.append(el("p","note","No tasks are running. Start another chat to work independently."));
    for(const row of rows){
      const item=el("div","work-row"),info=el("div","grow"),title=(state.chats||[]).find(chat=>chat.id===row.chat_id)?.title||"Temporary conversation";
      info.append(el("strong","",title),el("p","note",row.activity+" · "+row.elapsed_seconds+" seconds"));
      const open=el("button","","Open"),stop=el("button","",row.stopping?"Stopping…":"Stop");
      open.onclick=()=>{select(row.chat_id);dialogNode.close();};stop.disabled=row.stopping;
      stop.onclick=async()=>{await api().stop(row.chat_id);await refreshState();};
      item.append(info,open,stop);list.append(item);
    }
  }
  button.onclick=()=>{dialogNode.showModal();paint();};enabled.onchange=paint;
  $("experience").addEventListener("change",paint);document.addEventListener("april:state",paint);
  paint();
})();
