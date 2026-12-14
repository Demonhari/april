// Run only as a dedicated unprivileged user on an isolated, firewalled host.
// Install the version of Playwright pinned in APRIL requirements.txt alongside this script.
"use strict";
const {chromium}=require("playwright");
const crypto=require("node:crypto");

function openManager(name){
  // Never accept paths, shell text, origins, passwords or command arguments.
  const path=name==="1password"?"/usr/bin/1password":name==="keepassxc"?"/usr/bin/keepassxc":null;
  if(!path){process.stdout.write("unavailable\n");return;}
  const app=require("node:child_process").spawn(path,[],{stdio:"ignore",detached:true});
  app.once("error",()=>process.stdout.write("unavailable\n"));
  app.once("spawn",()=>{app.unref();process.stdout.write("opened\n");});
}

async function main(){
  const flags=process.argv.slice(2);
  const paired=flags[0]==="--paired";
  if(paired)flags.shift();
  const interactive=flags.length===1&&flags[0]==="--interactive";
  if(flags.length&&!interactive)throw Error("Unsupported mode.");
  if(process.getuid?.()===0 || (paired
       ? (!process.env.SSH_CONNECTION||process.stdin.isTTY||process.stdout.isTTY)
       : (!process.stdin.isTTY||!process.stderr.isTTY)))
    throw Error("Use a private terminal or APRIL SSH as an unprivileged user.");
  const key=crypto.randomBytes(32).toString("hex");
  const route=(interactive?"/interactive/":"/")+key;
  const server=await chromium.launchServer({host:"127.0.0.1",port:18768,wsPath:route,
    chromiumSandbox:true,headless:!interactive});
  if(server.wsEndpoint()!=="ws://127.0.0.1:18768"+route){
    await server.close();
    throw Error("Unexpected endpoint.");
  }
  const timer=setTimeout(()=>server.close(),60*60*1000);
  server.on("close",()=>{clearTimeout(timer);if(paired)process.stdin.destroy();});
  if(paired){
    let buffer="";
    process.stdin.setEncoding("utf8");
    process.stdin.on("data",chunk=>{
      buffer+=chunk;
      if(!interactive||buffer.length>24){server.close();return;}
      if(buffer.endsWith("\n")){openManager(buffer.slice(0,-1));buffer="";}
    });
    process.stdin.once("end",()=>server.close());
    process.stdout.write("APRIL/1 "+(interactive?"interactive":"public")+" "+key+"\n");
    return;
  }
  if(interactive)process.stderr.write("Interactive browser. Use only a private graphical desktop.\n");
  process.stderr.write("Private APRIL browser key for this session (one hour maximum). Stop with Ctrl+C.\n"+key+"\n");
}
main().catch(()=>{process.stderr.write("Browser startup failed. Check Chromium sandbox support, user, port and terminal.\n");process.exitCode=1;});
