/* Workbook mode has an independent, data-only edit protocol. No formula strings from a model. */
"use strict";
window.aprilWorkbook=(()=>{
  const ranges=[];
  // BEGIN SHARED WORKBOOK PLANNER
  const fail=msg=>{throw Error(msg);};
  const exact=(obj,keys)=>obj&&typeof obj==="object"&&!Array.isArray(obj)&&Object.keys(obj).length===keys.length&&keys.every(k=>Object.prototype.hasOwnProperty.call(obj,k));
  const inside=(item,[r,c])=>Number.isInteger(r)&&Number.isInteger(c)&&r>=0&&c>=0&&r<item.rows&&c<item.cols;
  const plain=v=>(typeof v==="string"&&v.length<=500&&!/^[\s\u0000-\u001f]*[=+\-@']/.test(v)&&!v.includes("\0"))||
      typeof v==="boolean"||(typeof v==="number"&&Number.isFinite(v)&&Math.abs(v)<1e15);
  const cell=(item,r,c)=>{
    let n=item.left+c+1,letters="";
    while(n){letters=String.fromCharCode(65+(n-1)%26)+letters;n=Math.floor((n-1)/26);}
    return letters+(item.top+r+1);
  };
  function plan(input,items){
    let ops;
    try{ops=JSON.parse(input);}catch{fail("Enter a JSON array of operations.");}
    if(!Array.isArray(ops)||!ops.length||ops.length>250)fail("Review 1–250 operations.");
    const seen=new Set();
    return ops.map(op=>{
      if(!op||!Number.isInteger(op.range)||!items[op.range])fail("Unknown range number.");
      const entry=items[op.range];
      if(exact(op,["range","chart"])&&["ColumnClustered","Line","Pie"].includes(op.chart)){
        if(entry.rows<2||entry.cols<2||seen.has("chart"+op.range))fail("Use one chart per range with at least two rows and columns.");
        seen.add("chart"+op.range);
        return {range:op.range,chart:op.chart};
      }
      const pos=op.cell;
      if(!Array.isArray(pos)||pos.length!==2||!inside(entry,pos))fail("Cell outside reviewed range.");
      const k=op.range+"!"+pos;
      const fields=["range","cell"];
      if(exact(op,[...fields,"style"])){
        const style=op.style;
        if(!style||typeof style!=="object"||Array.isArray(style)||!Object.keys(style).length||
           Object.keys(style).some(name=>!["bold","fill","format"].includes(name))||
           ("bold" in style&&typeof style.bold!=="boolean")||
           ("fill" in style&&(typeof style.fill!=="string"||!/^#[a-f0-9]{6}$/i.test(style.fill)))||
           ("format" in style&&!["General","0","0.00","#,##0.00","0.00%","yyyy-mm-dd"].includes(style.format)))fail("Unsupported formatting.");
        if(seen.has(k+"style"))fail("Duplicate formatting.");
        seen.add(k+"style");return op;
      }
      if(seen.has(k))fail("Duplicate cell edit.");
      seen.add(k);
      if(exact(op,[...fields,"value"])&&plain(op.value))return op;
      const aggregate=[...fields,"aggregate","from","to"];
      const simple=exact(op,aggregate)&&["SUM","AVERAGE","MIN","MAX","COUNT","COUNTA","MEDIAN","PRODUCT","STDEV","VAR","SUMSQ"].includes(op.aggregate);
      const conditional=exact(op,[...aggregate,"operator","threshold"])&&["COUNTIF","SUMIF","AVERAGEIF"].includes(op.aggregate)&&
        ["=","<>",">","<",">=","<="].includes(op.operator)&&typeof op.threshold==="number"&&plain(op.threshold);
      if(simple||conditional){
        for(const p of [op.from,op.to])if(!Array.isArray(p)||p.length!==2||!inside(entry,p))fail("Formula outside reviewed range.");
        if(op.from[0]>op.to[0]||op.from[1]>op.to[1]||op.to[0]>=pos[0])fail("Select a rectangle of preceding rows.");
        const test=conditional?',"' + op.operator + op.threshold + '"':"";
        return {range:op.range,cell:pos,formula:"="+op.aggregate+"("+cell(entry,...op.from)+":"+cell(entry,...op.to)+test+")"};
      }
      fail("Use a literal, a supported aggregate or a format change. Formula-like text is blocked.");
    });
  }
  // END SHARED WORKBOOK PLANNER
  // Calculate a two-variable sensitivity grid locally, without running workbook formulas.
  function sensitivity(entry,step){
    if(!entry||entry.cols<3||!Number.isFinite(step)||step<=0||step>50)fail("Choose a percentage step from 0 to 50 and a three-column range.");
    const [price,units,cost]=entry.values[0];
    if([price,units,cost].some(v=>typeof v!=="number"||!plain(v)||v<0))fail("Use nonnegative numbers for price, units and unit cost.");
    const vary=v=>[-2,-1,0,1,2].map(i=>v*(1+i*step/100));
    const prices=vary(price);
    const round=v=>{if(!plain(v))fail("The scenario result is too large.");return Number(v.toFixed(4));};
    return [["Units / Price",...prices.map(round)],...vary(units).map(n=>[round(n),...prices.map(p=>round(n*(p-cost)))])];
  }
  function scenarios(step,insert){
    const grid=sensitivity(ranges[0],step);
    if(!insert)return grid;
    const dest=ranges[1];
    if(!dest||dest.rows<6||dest.cols<6)fail("Add a blank 6 × 6 output area as range 1.");
    return grid.flatMap((row,r)=>row.map((value,c)=>{
      if(dest.values[r][c]!==""||dest.formulas[r][c]!=="")fail("Choose a blank output area.");
      return {range:1,cell:[r,c],value};
    }));
  }
  async function inspect(ctx,area){
    const sheet=area.worksheet;
    sheet.load("id,name");area.load("address,rowCount,columnCount,rowIndex,columnIndex");
    await ctx.sync();
    if(area.rowCount*area.columnCount>1000)fail("Select up to 1,000 cells per range.");
    area.load("values,formulas,numberFormat");
    const formats=[];
    for(let r=0;r<area.rowCount;r++)for(let c=0;c<area.columnCount;c++){
      const f=area.getCell(r,c).format;
      f.font.load("bold");f.fill.load("color");formats.push(f);
      if(formats.length%150===0)await ctx.sync();
    }
    await ctx.sync();
    return {sheet:sheet.id,name:sheet.name,address:area.address,top:area.rowIndex,left:area.columnIndex,
      rows:area.rowCount,cols:area.columnCount,values:area.values,formulas:area.formulas,numberFormat:area.numberFormat,
      styles:formats.map(f=>[f.font.bold,f.fill.color])};
  }
  function display(items){
    return JSON.stringify(items.map((v,range)=>({range,address:v.address,values:v.values,
      formulas:v.formulas.flatMap((row,r)=>row.flatMap((f,c)=>f!==v.values[r][c]?[[r,c,f]]:[]))})));
  }
  async function capture(){
    if(ranges.length>=12)fail("Choose up to twelve ranges.");
    const row=await Excel.run(ctx=>inspect(ctx,ctx.workbook.getSelectedRange()));
    if(ranges.some(x=>x.sheet===row.sheet&&x.top<row.top+row.rows&&row.top<x.top+x.rows&&
        x.left<row.left+row.cols&&row.left<x.left+x.cols))fail("Choose non-overlapping ranges.");
    const text=display([...ranges,row]);
    if(text.length>12000||[...ranges,row].reduce((n,x)=>n+x.rows*x.cols,0)>2500)fail("Choose a smaller selection.");
    ranges.push(row);
    return {text,workbook:true};
  }
  async function apply(text){
    const ops=plan(text,ranges);
    const review=ops.map(op=>ranges[op.range].address+" · "+(op.cell?cell(ranges[op.range],...op.cell):"chart")+" "+JSON.stringify(op)).join("\n");
    if(!confirm("Apply these changes to the open workbook? Save a copy first. Excel can apply a partial batch.\n\n"+review))return false;
    await Excel.run(async ctx=>{
      const targets=[];
      for(const entry of ranges){
        const sheet=ctx.workbook.worksheets.getItem(entry.sheet);
        const range=sheet.getRangeByIndexes(entry.top,entry.left,entry.rows,entry.cols);
        if(JSON.stringify(await inspect(ctx,range))!==JSON.stringify(entry))fail("A reviewed range changed. Read it again.");
        targets.push(range);
      }
      for(const op of ops){
        const area=targets[op.range];
        if(op.chart){area.worksheet.charts.add(op.chart,area,"Auto");continue;}
        const target=area.getCell(...op.cell);
        if(op.style){
          if(op.style.bold!==undefined)target.format.font.bold=op.style.bold;
          if(op.style.fill)target.format.fill.color=op.style.fill;
          if(op.style.format)target.numberFormat=[[op.style.format]];
        }else if(op.formula)target.formulas=[[op.formula]];
        else target.values=[[op.value]];
      }
      try{await ctx.sync();}
      catch{fail("Outcome uncertain. Inspect the workbook before any further edits.");}
    });
    return true;
  }
  return {capture,apply,plan,sensitivity,scenarios,reset:()=>{ranges.length=0;}};
})();
