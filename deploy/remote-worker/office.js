"use strict";
const by=id=>document.getElementById(id);
let selected=null, job="", busy=false, excel=false;
const status=text=>by("status").textContent=text;
function controls(){
  by("key").disabled=busy;
  by("read").disabled=busy||!!job;
  by("addRange").disabled=busy||!!job;
  by("scenario").disabled=by("insertScenario").disabled=busy||!!job||!selected?.workbook;
  by("resetRanges").disabled=busy;
  by("send").disabled=busy||!selected||!!job;
  by("poll").disabled=busy||!job;
  by("apply").disabled=busy||!!job||!selected||!by("draft").value.trim();
}
function click(id,fn){
  by(id).onclick=async()=>{
    if(busy)return;
    busy=true;controls();
    try{await fn();}catch(err){status(err.message||"Action unavailable. Check your selection and connection.");}
    finally{busy=false;controls();}
  };
}
function common(write){
  return new Promise((resolve,reject)=>{
    const done=r=>r.status===Office.AsyncResultStatus.Succeeded?resolve(r.value):reject(Error("Select editable plain text in the document."));
    if(write===undefined)Office.context.document.getSelectedDataAsync(Office.CoercionType.Text,done);
    else Office.context.document.setSelectedDataAsync(write,{coercionType:Office.CoercionType.Text},done);
  });
}
async function selection(write){
  if(excel)return Excel.run(async ctx=>{
    const cell=ctx.workbook.getSelectedRange();
    cell.load("rowCount,columnCount,address");await ctx.sync();
    if(cell.rowCount!==1||cell.columnCount!==1)throw Error("Select one cell.");
    cell.load("values,formulas");await ctx.sync();
    const raw=cell.values[0][0];
    if(typeof raw!=="string"||raw!==cell.formulas[0][0])throw Error("Choose a plain text cell without a formula.");
    if(write!==undefined){
      if(cell.address!==selected.address||raw!==selected.text||/^[\s\u0000-\u001f]*[=+\-@]/.test(write))throw Error("Selection changed or formula-like input.");
      cell.values=[[write]];await ctx.sync();
    }
    return {text:raw,address:cell.address};
  });
  const text=await common();
  if(write!==undefined){
    if(text!==selected.text)throw Error("The selected text changed. Read it again.");
    await common(write);
  }
  return {text};
}
async function call(path,body){
  const key=by("key").value;
  if(!/^[a-zA-Z0-9_-]{43}$/.test(key))throw Error("Enter your Office-only key.");
  const res=await fetch("/office/api/draft"+path,{method:body?"POST":"GET",credentials:"omit",redirect:"error",
    headers:{"Content-Type":"application/json","Authorization":"Office "+key},body:body?JSON.stringify(body):undefined});
  if(!res.ok)throw Error("Request unconfirmed. Check access and the worker queue before retrying.");
  return res.json();
}
function clear(){window.aprilWorkbook?.reset();by("grid").replaceChildren();selected=null;job="";by("draft").value=by("selection").value="";controls();}
Office.onReady(info=>{
  excel=info.host===Office.HostType.Excel;
  if(![Office.HostType.Excel,Office.HostType.Word,Office.HostType.PowerPoint].includes(info.host))return;
  controls();
  by("workbook").hidden=!excel||!window.aprilWorkbook;
  click("resetRanges",async()=>{clear();status("Cleared.");});
  click("addRange",async()=>{
    if(!excel||!window.aprilWorkbook)return;
    if(!selected?.workbook)clear();
    selected=await window.aprilWorkbook.capture();
    by("selection").value=selected.text;
    by("draft").value="";
    status("Add another range or describe the edits.");
  });
  const grid=()=>{
    const step=by("step").valueAsNumber;
    const rows=window.aprilWorkbook.scenarios(step,false);
    by("grid").replaceChildren();
    rows.forEach((values,i)=>{
      const row=by("grid").insertRow();
      values.forEach(v=>{row.insertCell().textContent=String(v);});
    });
    status("Local scenarios shown. Columns vary price and rows vary units.");
    return step;
  };
  by("step").oninput=()=>by("grid").replaceChildren();
  click("scenario",grid);
  click("insertScenario",async()=>{
    by("draft").value=JSON.stringify(window.aprilWorkbook.scenarios(grid(),true));
    status("Review the draft before applying the grid.");
  });
  by("draft").oninput=controls;
  by("key").oninput=()=>{if(!busy)clear();};
  click("read",async()=>{
    clear();
    const item=await selection();
    if(!item.text?.trim()||item.text.length>6000)throw Error("Select 1 to 6,000 characters.");
    selected=item;by("selection").value=item.text;status("Review the selection and instructions.");
  });
  click("send",async()=>{
    const res=await call("",{...(selected.workbook?{workbook:true}:{}),selection:selected.text,prompt:by("prompt").value,id:crypto.randomUUID().replaceAll("-","")});
    job=res.id;status("Submitted. Check the draft when ready.");
  });
  click("poll",async()=>{
    const result=await call("/"+job);
    if(result.state==="completed"){by("draft").value=result.text;job="";}
    status(result.state);
  });
  click("apply",async()=>{
    const value=by("draft").value;
    if(value.length>(selected.workbook?24000:6000))throw Error("Shorten the replacement before applying.");
    if(selected.workbook){
      try{if(!await window.aprilWorkbook.apply(value))return;}
      catch(error){if(error.message.startsWith("Outcome uncertain"))clear();throw error;}
    }else await selection(value);
    clear();status("Applied. Check formatting in the document.");
  });
});
