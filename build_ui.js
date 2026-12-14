(() => {
  "use strict";
  const area=el("section","section-card");
  area.innerHTML=`<h3>Scheduled builds</h3>
  <p class="caption">Choose the same Git folder for Coding workspace and Local work. Each run uses a new copy of the reviewed source. The schedule ends on a patch, an unverified check, a changed project, sign-out or app exit.</p>
  <label class="stack-field">Task<textarea id="build-request" rows="3" maxlength="8000" placeholder="Check the parser and propose a fix for a failing test"></textarea></label>
  <label class="stack-field">Required check<select id="build-check"></select></label>
  <div class="field-grid"><label>Start in minutes<input id="build-delay" type="number" min="0" max="1440" value="0"></label>
  <label>Minutes between runs<input id="build-interval" type="number" min="15" max="1440" value="60"></label>
  <label>Runs<input id="build-count" type="number" min="1" max="32" value="1"></label></div>
  <div class="dialog-actions"><button id="build-start" class="primary">Review schedule</button><button id="build-stop">Stop schedule</button><button id="build-history">Refresh results</button></div>
  <button id="build-pair">Review one run with paired device</button>
  <p class="caption" id="build-status" role="status"></p><div id="build-list"></div><pre class="evidence-json" id="build-report"></pre><button id="build-copy" hidden>Copy patch</button>`;
  $("coding-dialog").querySelector(".dialog-body").append(area);
  for(const check of ["python3 -m unittest discover -s tests","python3 -m pytest","npm test","npm run build","swift test","go test ./...","cargo test --offline"]){
    for(const id of ["build-check","remote-check"])$(id).append(new Option(check,check));
  }
  let scope="",seq=0,patch="";
  const clear=()=>{$("build-report").textContent="";$("build-copy").hidden=true;patch="";};
  const refresh=async()=>{
    const stamp=++seq;
    const rows=await action(()=>api().build_receipts(),true);
    if(stamp!==seq||!Array.isArray(rows))return;
    const list=$("build-list");list.replaceChildren();
    for(const row of rows){
      const btn=el("button","",row.state+" · "+row.label+" · "+new Date(row.created*1000).toLocaleString());
      btn.onclick=async()=>{
        const result=await action(()=>api().build_receipts(row.id),true);
        if(!result||seq!==stamp)return;
        patch=result.patch||"";$("build-copy").hidden=!patch;
        $("build-report").textContent=result.source+"\n"+result.report+"\n"+patch;
      };
      list.append(btn);
    }
    if(!rows.length)list.append(el("p","caption","No isolated builds yet."));
  };
  $("build-copy").onclick=()=>{if(patch)copyNative(patch);};
  $("build-start").onclick=async()=>{
    if(await action(()=>api().schedule_build($("build-request").value.trim(),model(),$("build-check").value,
      $("build-delay").valueAsNumber,$("build-interval").valueAsNumber,$("build-count").valueAsNumber))){
      $("build-status").textContent="Schedule active. Refresh results to inspect each run.";clear();refresh();
    }
  };
  $("build-pair").onclick=async()=>{
    if(await action(()=>api().schedule_build($("build-request").value.trim(),model(),$("build-check").value,0,15,1,true))){
      $("build-status").textContent="Waiting for a decision on the paired device. Stop schedule also revokes this request.";
    }
  };
  $("build-history").onclick=refresh;
  $("build-stop").onclick=async()=>{if(await action(()=>api().cancel_build(),true)){$("build-status").textContent="Schedule stopped.";refresh();}};
  document.addEventListener("april:state",()=>{
    const next=state.connected?capabilities().account_scope||state.email:"";
    if(next!==scope){scope=next;seq++;clear();$("build-request").value="";$("build-status").textContent="";$("build-list").replaceChildren();}
  });
})();
