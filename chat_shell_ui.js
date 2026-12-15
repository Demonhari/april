/* Trusted conversation-first shell. Existing handlers and review boundaries are retained. */
(function aprilChatShell(){
 "use strict";
 const side=$("side"),main=$("main"),header=main.querySelector("header"),footer=main.querySelector(".footer"),composer=footer.querySelector(".composer"),workspace=side.querySelector(".workspace-nav"),account=$("account"),accountActions=$("account-actions"),history=$("history"),scroll=$("scroll");
 const style=el("style");style.textContent=String.raw`
 :root{--shell-content:760px;--shell-sidebar:258px;--shell-shadow:0 8px 28px #00000016}
 body{overflow:hidden;min-width:0;min-height:0}
 #main{position:relative;min-height:0;min-width:320px;overflow:hidden}
 #side{width:var(--shell-sidebar);min-width:0;flex:none;padding:12px 10px;gap:7px;overflow-y:auto;overscroll-behavior:contain}
 #side .brand{font-size:16px;letter-spacing:0;padding:3px 8px 8px}
 #side .brand .caption{display:none}
 #side .primary#new{background:transparent;color:var(--ink);text-align:left;font-weight:550;padding:10px;border:0}
 #side #new:hover:not(:disabled){background:var(--bubble);opacity:1}
 #side #search{width:100%;font-size:13px;background:transparent;border-color:transparent;padding:9px 10px}
 #side #search:focus{border-color:var(--line)}
 .shell-nav-primary,.shell-nav-more,.workspace-nav{display:flex;flex-direction:column;gap:2px}
 #side .shell-nav-primary button,#side .workspace-nav button,#side .shell-toggle{border:0;border-radius:8px;background:transparent;text-align:left;padding:8px 10px;font-size:13px;line-height:1.4}
 #side .shell-nav-primary button:hover:not(:disabled),#side .workspace-nav button:hover:not(:disabled),#side .shell-toggle:hover{background:var(--bubble)}
 #side .workspace-nav{border-left:1px solid var(--line);margin-left:8px;padding-left:5px;max-height:260px;overflow-y:auto}
 #side .history-controls{gap:2px}
 #side .history-controls select{background:transparent;border:0;padding:7px 4px;font-size:12px}
 #side .history-controls button{padding:6px;font-size:12px}
 #history{overflow:auto;flex:1;min-height:108px;scrollbar-width:thin}
 .chat-row{min-width:0;position:relative;gap:0}
 .chat-row>button:first-child{flex:1;min-width:0;font-size:13px;padding:9px 8px}
 .chat-menu{flex:none;min-width:0}
 .chat-menu>summary{list-style:none;cursor:pointer;padding:6px 8px;border-radius:6px;color:var(--muted)}
 .chat-menu>summary::-webkit-details-marker{display:none}
 .chat-menu>summary:hover{background:var(--bubble)}
 .chat-menu-actions{display:flex;flex-wrap:wrap;gap:1px;padding:3px;justify-content:flex-end}
 body[data-shell-expanded="true"] .chat-menu-actions button{flex:none!important;padding:5px!important;font-size:12px!important}
 .chat-menu[open]{max-width:130px}
 #account{flex:none;border-top:0;padding:4px 2px 0;margin-top:auto}
 #shell-account-toggle{display:flex;align-items:center;gap:8px;width:100%;text-align:left;padding:9px 5px}
 #shell-account-avatar{display:grid;place-items:center;flex:none;width:28px;height:28px;border-radius:50%;background:var(--bubble);color:var(--ink);font-size:12px;font-weight:600}
 #identity{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;flex:1;font-size:12px;min-width:0}
 #account-actions{display:flex;flex-direction:column;gap:7px;max-height:230px;overflow:auto;padding:5px 0}
 .shell-setting-group{display:flex;flex-direction:column;gap:1px}
 .shell-setting-group>.caption{padding:5px 8px 2px;font-size:10px;text-transform:uppercase;letter-spacing:.05em}
 #account-actions button{text-align:left;padding:6px 8px;font-size:12px}
 body:not([data-shell-expanded="true"]) #account[data-menu-open="false"] #account-actions{display:none}
 #shell-expanded{font-size:11px;color:var(--muted);text-align:left;padding:5px 8px}
 #main>header{flex:none;flex-wrap:nowrap;min-height:55px;border:0;gap:7px;padding:10px 16px;min-width:0}
 #main>header>strong{display:none}
 #main>header #model{border:0;background:transparent;max-width:min(44vw,260px);min-width:0;font-weight:600;font-size:15px;padding:7px}
 #main>header #refresh{padding:6px;color:var(--muted)}
 #main>header .header-spacer{display:block;flex:1;min-width:0}
 #main>header #chat-mode{margin-left:0;white-space:nowrap}
 #main>header #share-chat{font-size:13px}
 #shell-header-menu{display:flex;align-items:center;position:relative;flex:none}
 #shell-header-actions{position:absolute;z-index:22;right:0;top:100%;min-width:180px;background:var(--bg);border:1px solid var(--line);border-radius:12px;padding:5px;box-shadow:var(--shell-shadow);max-height:60vh;overflow:auto}
 #shell-header-actions button{display:block;text-align:left;width:100%;font-size:13px}
 #shell-sidebar-toggle,#shell-side-close,#shell-header-more{font-size:19px;padding:5px 8px;line-height:1.3}
 #scroll{min-height:0;flex:1;overscroll-behavior:contain;scrollbar-width:thin;overflow-anchor:none}
 #messages,#generated-images{max-width:var(--shell-content);padding:20px 22px 26px}
 #messages:empty{padding:0}
 .turn{margin:24px 0;line-height:1.72}
 .user .body{max-width:min(85%,580px);padding:11px 16px;border-radius:20px}
 .assistant .body{font-size:15px;line-height:1.72}
 .assistant .body p{margin-bottom:13px}
 .assistant .body h1,.assistant .body h2,.assistant .body h3{font-weight:650}
 .assistant .body .code-shell{border-radius:12px}
 .turn .tools{gap:3px;margin-top:5px;flex-wrap:wrap}
 .turn .tools>button{min-height:28px;padding:4px 7px;color:var(--muted)}
 .turn-streaming .activity{animation:shell-pulse 1.7s ease-in-out infinite}
 @keyframes shell-pulse{0%,100%{opacity:1}50%{opacity:.55}}
 .footer{flex:none;min-width:0;padding:0 20px 10px}
 .footer>.caption:last-child{font-size:11px}
 #error:empty,#attachments:empty,#turn-summary:empty,#due-reminders:empty{display:none}
 #error{min-height:0}
 .composer{position:relative;display:flex;flex-wrap:wrap;align-items:center;gap:4px;max-width:var(--shell-content);padding:10px 12px 8px;border-radius:26px;box-shadow:0 2px 8px #00000008;background:var(--bg)}
 .composer textarea{order:-2;flex:0 0 100%;width:100%;min-width:0;min-height:47px;padding:9px 7px 4px;max-height:160px;resize:none;font-size:15px;line-height:1.5}
 .composer textarea:focus{outline:none}
 .shell-composer-bar{display:flex;align-items:center;gap:5px;flex:1;min-width:0;order:1;flex-wrap:wrap}
 .shell-composer-bar .shell-spacer{flex:1;min-width:0}
 .composer button{height:34px;width:34px;margin:0;padding:0;border-radius:50%;font-size:17px;flex:none}
 .composer #experience{max-width:130px;min-width:0;border:0;background:transparent;font-size:13px;padding:6px 4px}
 .composer #voice-open,.composer #send,.composer #stop{margin:0}
 .composer #send:disabled{opacity:.35}
 #shell-tools-menu{position:absolute;left:8px;bottom:calc(100% + 6px);z-index:23;display:flex;flex-direction:column;min-width:218px;max-width:calc(100% - 16px);max-height:55vh;overflow:auto;gap:2px;padding:6px;background:var(--bg);border:1px solid var(--line);border-radius:14px;box-shadow:var(--shell-shadow)}
 #shell-tools-menu button{width:100%;height:auto;border-radius:8px;text-align:left;font-size:13px;padding:9px 10px;white-space:normal;line-height:1.4}
 #shell-tools-menu #attach{font-size:13px}
 #shell-tools-menu #workspace-folder,#shell-tools-menu #capture-screen,#shell-tools-menu #composer-recording{width:100%;font-size:13px;padding:9px 10px}
 #shell-tools-toggle{border:1px solid var(--line);font-size:23px;line-height:1}
 #shell-scroll-latest{flex:none;margin:-42px auto 7px;z-index:10;border:1px solid var(--line);border-radius:20px;background:var(--bg);box-shadow:var(--shell-shadow);font-size:12px;padding:7px 13px}
 #main.shell-empty #scroll{flex:0 1 auto;margin-top:auto;overflow:visible}
 #main.shell-empty #empty{margin:0 auto;padding:0 20px 20px;max-width:650px}
 #main.shell-empty #empty h1{font-size:clamp(22px,3.2vw,31px);letter-spacing:-.7px;font-weight:600;margin:0 0 12px}
 #main.shell-empty #empty p{font-size:13px;margin:0;color:var(--muted)}
 #main.shell-empty .footer{margin-bottom:auto}
 #main.shell-empty #generated-images[hidden]{display:none}
 body[data-shell-sidebar="closed"] #side{display:none}
 #shell-sidebar-backdrop{display:none}
 .shell-dock[open]{position:relative!important;inset:auto!important;align-self:stretch;flex:0 0 clamp(350px,43vw,790px);width:clamp(350px,43vw,790px)!important;min-width:0!important;max-width:50vw!important;max-height:none!important;height:100vh;margin:0!important;border:0!important;border-left:1px solid var(--line)!important;border-radius:0!important;background:var(--bg);overflow:auto;z-index:21}
 .shell-dock .dialog-head{padding:13px 15px}
 .shell-dock .dialog-body{padding:14px;gap:12px}
 .shell-dock .document-layout{display:flex;flex-direction:column}
 .shell-dock .document-sidebar{border:0;border-bottom:1px solid var(--line);padding:0 0 9px}
 .shell-dock .document-list{max-height:100px}
 .shell-dock #document-body{min-height:40vh}
 .shell-dock #interactive-preview-stage{min-width:0}
 .shell-dock #interactive-preview-stage:focus{outline:2px solid var(--muted)}
 .shell-dock #interactive-preview-stage+div{min-width:0}
 #shell-code-dialog pre{white-space:pre;overflow:auto;font:13px/1.6 ui-monospace,SFMono-Regular,monospace;background:var(--side);padding:14px;border-radius:10px;min-height:150px;margin:0;user-select:text}
 body[data-shell-expanded="true"] #side{display:flex;width:245px}
 body[data-shell-expanded="true"] #side .workspace-nav{max-height:none;overflow:visible;display:grid;grid-template-columns:1fr 1fr}
 body[data-shell-expanded="true"] #side .shell-nav-primary{display:grid;grid-template-columns:1fr 1fr}
 body[data-shell-expanded="true"] #account-actions{max-height:none;overflow:visible}
 body[data-shell-expanded="true"] #shell-tools-menu{display:flex!important;position:static;box-shadow:none;min-width:0;max-width:none;max-height:none;border:0;padding:0;flex-direction:row;flex-wrap:wrap;background:transparent;order:0}
 body[data-shell-expanded="true"] #shell-tools-menu button{width:auto!important;font-size:12px!important;padding:6px!important}
 body[data-shell-expanded="true"] #shell-tools-toggle{display:none}
 body[data-shell-expanded="true"] #shell-header-actions{display:flex!important;position:static;min-width:0;max-height:none;box-shadow:none;border:0;padding:0;gap:2px}
 body[data-shell-expanded="true"] #shell-header-more{display:none}
 body[data-shell-expanded="true"] #main>header{flex-wrap:wrap}
 body[data-shell-expanded="true"] .chat-menu>summary{display:none}
 body[data-shell-expanded="true"] .chat-menu-actions{display:flex!important}
 body[data-shell-expanded="true"] .chat-menu{max-width:120px}
 @media(max-width:1080px){
  .shell-dock[open]{position:fixed!important;inset:0 0 0 auto!important;width:min(94vw,600px)!important;max-width:none!important;box-shadow:-8px 0 24px #0003}
 }
 @media(max-width:850px){
  body:not([data-shell-expanded="true"]) #side{position:fixed;inset:0 auto 0 0;height:100vh;z-index:32;box-shadow:8px 0 24px #0003;width:min(280px,86vw)}
  body[data-shell-sidebar="open"]:not([data-shell-expanded="true"]) #shell-sidebar-backdrop{display:block;position:fixed;inset:0;background:#0005;z-index:31;border-radius:0;padding:0}
  #main>header{padding:9px 10px;gap:3px}
  #main>header #model{font-size:14px}
  #messages,#generated-images{padding:16px 13px 22px}
  .footer{padding:0 10px 8px}
  body[data-shell-expanded="true"] #side{width:185px}
 }
 @media(max-width:470px){#main>header #refresh{display:none}#main>header #share-chat{padding:5px}#main>header #chat-mode{max-width:85px;overflow:hidden;text-overflow:ellipsis}#main>header #model{max-width:43vw}#main.shell-empty #empty{padding-bottom:16px}}
 @media(prefers-reduced-motion:reduce){.turn-streaming .activity{animation:none}}
 `;
 document.head.append(style);
 const button=(id,label,title)=>{const node=el("button","",label);node.id=id;node.type="button";if(title){node.title=title;node.setAttribute("aria-label",title);}return node;};
 const wide=window.matchMedia("(min-width:851px)");
 let expanded=false,sidebarOpen=wide.matches,toolsOpen=false,headerOpen=false,accountOpen=false,navOpen=false;
 const sidebarToggle=button("shell-sidebar-toggle","▥","Toggle sidebar"),sideClose=button("shell-side-close","‹","Close sidebar");
 header.prepend(sidebarToggle);side.querySelector(".brand").append(sideClose);
 const backdrop=button("shell-sidebar-backdrop","","Close navigation");backdrop.tabIndex=-1;document.body.append(backdrop);
 function paintSidebar(){
  document.body.dataset.shellSidebar=sidebarOpen?"open":"closed";
  sidebarToggle.setAttribute("aria-expanded",String(sidebarOpen));
  const brand=side.querySelector(".brand");
  if(sidebarOpen&&wide.matches&&!expanded)brand.append(sidebarToggle);
  else header.prepend(sidebarToggle);
 }
 function toggleSidebar(open){sidebarOpen=open;paintSidebar();}
 sidebarToggle.onclick=()=>toggleSidebar(!sidebarOpen);sideClose.onclick=backdrop.onclick=()=>toggleSidebar(false);
 const onWidth=event=>{if(!expanded)toggleSidebar(event.matches);};
 if(wide.addEventListener)wide.addEventListener("change",onWidth);else wide.addListener(onWidth);
 // Move the original controls, rather than cloning them or creating a new privileged bridge.
 const primary=el("nav","shell-nav-primary");primary.setAttribute("aria-label","Main tools");workspace.before(primary);
 for(const id of ["work-board","documents","library","studio-open"]){const node=$(id);if(node)primary.append(node);}
 const navToggle=button("shell-nav-toggle","More tools","Show more workspace tools");navToggle.className="shell-toggle";workspace.before(navToggle);
 navToggle.onclick=()=>{navOpen=!navOpen;paintMenus();};
 for(const container of [workspace,accountActions]){
  container.addEventListener("click",event=>{
   if(expanded||!event.target.closest("button:not(:disabled)"))return;
   navOpen=accountOpen=false;paintMenus();
  });
 }
 const more=el("div");more.id="shell-header-menu";const moreButton=button("shell-header-more","⋯","More conversation actions"),headerActions=el("div");headerActions.id="shell-header-actions";headerActions.setAttribute("aria-label","Conversation actions");
 const keep=new Set([sidebarToggle,$("model"),$("refresh"),$("share-chat"),$("chat-mode"),$("experience"),$("turn-options"),header.querySelector("strong"),header.querySelector(".header-spacer")]);
 for(const node of Array.from(header.children))if(!keep.has(node))headerActions.append(node);
 more.append(moreButton,headerActions);header.append(more);moreButton.onclick=()=>{headerOpen=!headerOpen;paintMenus();};
 const profile=button("shell-account-toggle","","Account and settings"),avatar=el("span","","A");avatar.id="shell-account-avatar";
 account.prepend(profile);profile.append(avatar,$("identity"),el("span","","⌄"));
 profile.onclick=()=>{accountOpen=!accountOpen;paintMenus();};
 const categories=[["Preferences",["preferences","memory-open","capabilities"]],["Connections",["connected-apps","project-sharing"]],["Work and reminders",["reminders","usage"]],["Account",["reconnect","disconnect"]]];
 const remaining=Array.from(accountActions.children);
 for(const [name,ids] of categories){const group=el("div","shell-setting-group");group.append(el("div","caption",name));for(const id of ids){const node=$(id);if(node&&node.parentElement===accountActions)group.append(node);}if(group.children.length>1)accountActions.append(group);}
 const other=el("div","shell-setting-group");other.append(el("div","caption","Advanced"));for(const node of remaining)if(node.parentElement===accountActions)other.append(node);if(other.children.length>1)accountActions.append(other);
 const expand=button("shell-expanded","Show all shortcuts","Show all shortcuts");account.after(expand);
 expand.onclick=()=>{toolsOpen=navOpen=headerOpen=accountOpen=false;expanded=!expanded;if(expanded)sidebarOpen=true;paintMenus();paintSidebar();};
 const toolsToggle=button("shell-tools-toggle","+","Add attachments and tools"),tools=el("div");tools.id="shell-tools-menu";tools.setAttribute("aria-label","Message tools");
 const bar=el("div","shell-composer-bar"),spacer=el("span","shell-spacer");
 for(const [id,label] of [["attach","Attach files"],["workspace-folder","Choose local folder"],["capture-screen","Capture screen"],["composer-recording","Record or transcribe"],["turn-options","Tools & options"]]){const node=$(id);if(node){node.textContent=label;tools.append(node);}}
 bar.append(toolsToggle,$("experience"),spacer,$("voice-open"),$("send"),$("stop"));composer.append(tools,bar);
 toolsToggle.onclick=()=>{toolsOpen=!toolsOpen;paintMenus();};
 tools.addEventListener("click",event=>{if(event.target.closest("button:not(:disabled)")&&!expanded){toolsOpen=false;paintMenus();}});
 headerActions.addEventListener("click",event=>{if(event.target.closest("button:not(:disabled)")&&!expanded){headerOpen=false;paintMenus();}});
 let previousExpanded=expanded;
 function paintMenus(){
  if(previousExpanded&&!expanded)for(const menu of history.querySelectorAll("details.chat-menu"))menu.open=false;
  previousExpanded=expanded;
  document.body.dataset.shellExpanded=String(expanded);
  account.dataset.menuOpen=String(accountOpen||expanded);
  profile.setAttribute("aria-expanded",String(accountOpen||expanded));profile.setAttribute("aria-controls","account-actions");
  navToggle.setAttribute("aria-expanded",String(navOpen||expanded));workspace.hidden=!(navOpen||expanded);
  toolsToggle.setAttribute("aria-expanded",String(toolsOpen||expanded));toolsToggle.setAttribute("aria-controls","shell-tools-menu");tools.hidden=!(toolsOpen||expanded);
  moreButton.setAttribute("aria-expanded",String(headerOpen||expanded));moreButton.setAttribute("aria-controls","shell-header-actions");headerActions.hidden=!(headerOpen||expanded);
  expand.title=expanded?"Use compact shortcuts":"Show all shortcuts";expand.setAttribute("aria-label",expand.title);expand.setAttribute("aria-pressed",String(expanded));
  for(const menu of history.querySelectorAll("details.chat-menu"))if(expanded)menu.open=true;
 }
 document.addEventListener("pointerdown",event=>{
  if(expanded)return;let changed=false;
  for(const menu of history.querySelectorAll("details.chat-menu[open]"))if(!menu.contains(event.target)){menu.open=false;changed=true;}
  if(navOpen&&!workspace.contains(event.target)&&!navToggle.contains(event.target)){navOpen=false;changed=true;}
  if(toolsOpen&&!tools.contains(event.target)&&!toolsToggle.contains(event.target)){toolsOpen=false;changed=true;}
  if(headerOpen&&!more.contains(event.target)){headerOpen=false;changed=true;}
  if(accountOpen&&!account.contains(event.target)){accountOpen=false;changed=true;}
  if(changed)paintMenus();
 });
 document.addEventListener("keydown",event=>{
  if(event.key!=="Escape"||document.querySelector("dialog:modal"))return;
  const menus=expanded?[]:Array.from(history.querySelectorAll("details.chat-menu[open]"));
  if(toolsOpen||navOpen||headerOpen||accountOpen||menus.length){
   const target=menus[0]?.querySelector("summary")||(toolsOpen?toolsToggle:headerOpen?moreButton:navOpen?navToggle:profile);
   for(const menu of menus)menu.open=false;
   toolsOpen=navOpen=headerOpen=accountOpen=false;paintMenus();target.focus();
  }
 });
 side.addEventListener("click",event=>{
  if(!wide.matches&&!expanded&&event.target.closest("#new,.chat-row>button:first-child,.shell-nav-primary button,.workspace-nav button"))toggleSidebar(false);
 });
 const latest=button("shell-scroll-latest","↓  Latest message","Scroll to latest message");scroll.after(latest);latest.hidden=true;
 latest.onclick=()=>{scroll.scrollTop=scroll.scrollHeight;window.aprilScrollState();};
 window.aprilScrollState=()=>{latest.hidden=!(state.messages.length&&scroll.scrollHeight-scroll.scrollTop-scroll.clientHeight>=160);};
 scroll.addEventListener("scroll",window.aprilScrollState,{passive:true});
 window.aprilPaintShell=()=>{main.classList.toggle("shell-empty",!state.messages.length&&!(capabilities().generated_images||[]).length);window.aprilScrollState();paintMenus();};
 // The code viewer is text-only. HTML continues through the existing isolated raster preview.
 const codePanel=el("dialog","workspace-dialog"),codeHead=el("div","dialog-head"),codeTitle=el("h2","","Code"),codeClose=button("shell-code-close","Close","Close code viewer"),codeBody=el("div","dialog-body"),codePre=el("pre"),codeCopy=button("shell-code-copy","Copy code","Copy code from viewer");
 codePanel.id="shell-code-dialog";codePre.id="shell-code-content";codePanel.setAttribute("aria-label","Code viewer");codeHead.append(codeTitle,codeClose);codeBody.append(codeCopy,codePre);codePanel.append(codeHead,codeBody);document.body.append(codePanel);
 codeClose.onclick=()=>codePanel.close();codeCopy.onclick=()=>copyNative(codePre.textContent,codeCopy);
 codePanel.addEventListener("close",()=>{codePre.textContent="";codeTitle.textContent="Code";});
 window.aprilOpenDock=(panel,open,onCancel)=>{
  const chat=current,generation=accountGeneration;
  const finish=()=>{
   if(chat!==current||generation!==accountGeneration){onCancel?.();return;}
   for(const dock of document.querySelectorAll(".shell-dock[open]"))if(dock!==panel)dock.close();
   const studio=$("studio");if(studio&&studio!==panel&&!studio.hidden)$("studio-close").click();
   open();
  };
  const leaveStudio=()=>{
   if(chat!==current||generation!==accountGeneration){onCancel?.();return;}
   const studio=$("studio");
   if(studio&&studio!==panel&&!studio.hidden&&window.aprilStudioBusy?.()){
    dialog("Close GitHub studio?","The running preview or recording will stop.",null)
     .then(allowed=>{if(allowed)finish();else onCancel?.();});
   }else finish();
  };
  const documents=$("documents-dialog");
  if(documents!==panel&&documents.open&&documents.classList.contains("shell-dock")&&editorDirty()){
   mayLeaveEditor().then(allowed=>{if(allowed)leaveStudio();else onCancel?.();});
  }else leaveStudio();
 };
 window.aprilDockDialog=(panel,onCancel,onOpen)=>{
  if(expanded||state.private_chat||state.private||panel.open)return false;
  window.aprilOpenDock(panel,()=>{
   panel.classList.add("shell-dock");
   panel.addEventListener("close",()=>panel.classList.remove("shell-dock"),{once:true});
   panel.show();onOpen?.();
  },onCancel);
  // A pending confirmation is handled here too; cancellation must not open a modal.
  return true;
 };

 const actionIcons=new Map([["Copy","copy"],["Retry","retry"],["Read aloud","speaker"],
    ["Save reply","save"],["Branch","branch"],["Edit","newChat"],["Remember","bookmark"]]);
 window.aprilDecorateTurn=(node,message)=>{
  window.aprilDecorateActions?.(node,actionIcons);
  for(const code of node.querySelectorAll("pre code")){
   const heading=code.closest(".code-shell")?.querySelector(".code-head");if(!heading||message.status!=="complete")continue;
   const open=el("button","","Open code");open.title="Open code alongside the conversation";
   open.onclick=()=>{if(codePanel.open)codePanel.close();codePre.textContent=code.textContent;codeTitle.textContent=(Array.from(code.classList).find(x=>x.startsWith("language-"))?.slice(9)||"Code")+" · source";if(!window.aprilDockDialog(codePanel))codePanel.showModal();};
   heading.append(open);
  }
 };
 window.aprilBeforeSelect=(id,retry)=>{
  if(id===current)return true;
  if(codePanel.open)codePanel.close();
  const documents=$("documents-dialog");
  if(documents.open&&documents.classList.contains("shell-dock")){
   if(editorDirty()){mayLeaveEditor().then(allowed=>{if(allowed){documents.close();retry();}});return false;}
   documents.close();
  }
  return true;
 };
 window.aprilResetShell=()=>{toolsOpen=navOpen=headerOpen=accountOpen=false;codePre.textContent="";if(codePanel.open)codePanel.close();paintMenus();};
 let lastChat=current,lastGeneration=accountGeneration;
 document.addEventListener("april:state",()=>{
  if(lastChat!==current||lastGeneration!==accountGeneration){if(codePanel.open)codePanel.close();toolsOpen=headerOpen=false;lastChat=current;lastGeneration=accountGeneration;}
  const email=state.connected?String(state.email||"A"):"A";avatar.textContent=email.slice(0,1).toUpperCase();
  window.aprilPaintShell();
 });
 paintSidebar();paintMenus();window.aprilPaintShell();
})();
