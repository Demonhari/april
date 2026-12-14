/** @OnlyCurrentDoc */
const worker_ = "WORKER_ORIGIN";

function onOpen() {
  SpreadsheetApp.getUi().createMenu("APRIL")
    .addItem("Review range", "openApril")
    .addItem("Set Office key", "setAprilKey")
    .addItem("Remove Office key", "forgetAprilKey").addToUi();
}

function openApril() {
  SpreadsheetApp.getUi().showSidebar(HtmlService.createHtmlOutputFromFile("Sidebar").setTitle("APRIL"));
}

function setAprilKey() {
  const ui = SpreadsheetApp.getUi();
  const reply = ui.prompt("Office-only key for " + worker_,
    "Use only in a private workbook. Your key will be visible while entering it.", ui.ButtonSet.OK_CANCEL);
  if (reply.getSelectedButton() !== ui.Button.OK) return;
  const key = reply.getResponseText().trim();
  if (!/^[a-zA-Z0-9_-]{43}$/.test(key)) throw Error("Use a 43-character Office key.");
  PropertiesService.getUserProperties().setProperty("officeKey", key);
}

function forgetAprilKey() {
  PropertiesService.getUserProperties().deleteProperty("officeKey");
}

function reviewed_(expected) {
  const book = SpreadsheetApp.getActiveSpreadsheet();
  const list = book.getActiveRangeList();
  if (!list || list.getRanges().length !== 1) throw Error("Select a single rectangle.");
  const target = list.getRanges()[0], sheet = target.getSheet();
  const rows = target.getNumRows(), cols = target.getNumColumns();
  if (rows * cols > 1000 || target.isPartOfMerge()) throw Error("Choose up to 1,000 unmerged cells.");
  const values = target.getValues();
  const formulas = target.getFormulas().flatMap((row,r)=>row.flatMap((f,c)=>f?[[r,c,f]]:[]));
  const text = JSON.stringify([{range:0,address:sheet.getName()+"!"+target.getA1Notation(),values,formulas}]);
  if (text.length > 12000) throw Error("Choose a smaller range, up to 12,000 characters.");
  const details = JSON.stringify([book.getId(),sheet.getSheetId(),text,
    target.getNumberFormats(),target.getBackgrounds(),target.getFontWeights()]);
  const digest = Utilities.base64EncodeWebSafe(Utilities.computeDigest(Utilities.DigestAlgorithm.SHA_256,
    details,Utilities.Charset.UTF_8));
  if (expected !== undefined && digest !== expected) throw Error("Selection changed. Read it again.");
  return {target, text, digest, rows, cols, top:target.getRow()-1, left:target.getColumn()-1};
}

function readApril() {
  const {text,digest} = reviewed_();
  return {text,digest};
}

function workerRequest_(suffix, body) {
  const key = PropertiesService.getUserProperties().getProperty("officeKey");
  if (!key) throw Error("Set an Office key from the APRIL menu.");
  if (body && JSON.stringify(body).includes(key)) throw Error("Remove the key from the request.");
  const request = {method:body?"post":"get",followRedirects:false,muteHttpExceptions:true,
    headers:{Authorization:"Office "+key}};
  if (body) Object.assign(request,{contentType:"application/json",payload:JSON.stringify(body)});
  const result = UrlFetchApp.fetch(worker_+"/office/api/draft"+suffix,request);
  if (Math.floor(result.getResponseCode()/100)!==2) throw Error("Check worker access and the queue before retrying.");
  return JSON.parse(result.getContentText());
}

function sendApril(digest,prompt) {
  if (!digest || typeof prompt!=="string" || !prompt.trim() || prompt.length>1500) throw Error("Review the selection and instruction.");
  const selection = reviewed_(digest).text;
  const result = workerRequest_("",{workbook:true,selection,prompt,id:Utilities.getUuid().replace(/-/g,"")});
  return result.id;
}

function checkApril(id) {
  if (!/^[a-f0-9]{32}$/.test(id)) throw Error("Unknown draft.");
  const result = workerRequest_("/"+id);
  return {state:result.state, text:result.text};
}

function applyApril(digest,draft) {
  if (!digest || typeof draft!=="string" || draft.length>24000) throw Error("Read the range and review a shorter draft.");
  const entry = reviewed_(digest);
  const edits = aprilPlan_(draft,[entry]);
  const ui = SpreadsheetApp.getUi();
  const review = edits.map(op=>JSON.stringify(op)).join("\n");
  if (ui.alert("Apply edits in "+entry.target.getA1Notation()+"?","Save a copy first. Partial changes are possible.\n"+review,
               ui.ButtonSet.YES_NO)!==ui.Button.YES) return false;
  const lock = LockService.getDocumentLock();
  lock.waitLock(5000);
  try {
    const {target} = reviewed_(digest);
    if (!target.canEdit()) throw Error("The selected range is protected.");
    const sheet = target.getSheet();
    for (const op of edits) {
      if (op.chart) {
        const types = {ColumnClustered:Charts.ChartType.COLUMN,Line:Charts.ChartType.LINE,Pie:Charts.ChartType.PIE};
        sheet.insertChart(sheet.newChart().setChartType(types[op.chart]).addRange(target)
          .setPosition(target.getRow(),target.getColumn(),0,0).build());
        continue;
      }
      const cell = target.getCell(op.cell[0]+1,op.cell[1]+1);
      if (op.style) {
        if (op.style.bold!==undefined) cell.setFontWeight(op.style.bold?"bold":"normal");
        if (op.style.fill) cell.setBackground(op.style.fill);
        if (op.style.format) cell.setNumberFormat(op.style.format);
      } else if (op.formula) cell.setFormula(op.formula);
      else cell.setValue(op.value);
    }
    SpreadsheetApp.flush();
    return true;
  } finally {
    lock.releaseLock();
  }
}
