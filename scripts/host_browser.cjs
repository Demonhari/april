// Run only as a dedicated unprivileged user on an isolated, firewalled host.
// Install the version of Playwright pinned in APRIL requirements.txt alongside this script.
"use strict";
const {chromium}=require("playwright");
const crypto=require("node:crypto");
async function main(){
  if(!process.stdin.isTTY||!process.stderr.isTTY||process.getuid?.()===0)
    throw Error("Use a private interactive terminal as an unprivileged user.");
  const key=crypto.randomBytes(32).toString("hex");
  const server=await chromium.launchServer({host:"127.0.0.1",port:18768,wsPath:"/"+key,
    chromiumSandbox:true,headless:true});
  if(server.wsEndpoint()!=="ws://127.0.0.1:18768/"+key){
    await server.close();
    throw Error("Unexpected endpoint.");
  }
  const timer=setTimeout(()=>server.close(),60*60*1000);
  server.on("close",()=>clearTimeout(timer));
  process.stderr.write("Private APRIL browser key for this session (one hour maximum). Stop with Ctrl+C.\n"+key+"\n");
}
main().catch(()=>{process.stderr.write("Browser startup failed. Check Chromium sandbox support, user, port and terminal.\n");process.exitCode=1;});
