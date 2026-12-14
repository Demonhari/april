"""Real, credential-free container/browser verification after explicit setup.

The dedicated CI job builds the fixed local image with scripts/setup_preview.sh
and requires this suite. Ordinary offline discovery does not provision or run
containers. Once explicitly enabled, missing engines/images are test failures.
"""
import base64
import io
import json
import os
import shutil
import subprocess
import time
import unittest

from PIL import Image


SOURCE = '''<!doctype html><style>
  body{margin:0;font:18px sans-serif} .signal{position:absolute;top:16px;width:80px;height:80px;background:rgb(200,0,0)}
  #clicked{left:16px} #typed{left:180px} #isolated{left:344px}
  button,input{position:absolute;top:120px;height:40px;box-sizing:border-box}
  button{left:16px;width:100px} input{left:180px;width:180px}
</style><div id="clicked" class="signal"></div><div id="typed" class="signal"></div><div id="isolated" class="signal"></div>
<button onclick="document.getElementById('clicked').style.background='rgb(0,180,0)'">Click me</button>
<input aria-label="Verification input" oninput="if(this.value==='verified')document.getElementById('typed').style.background='rgb(0,180,0)'">
<script>
  let parentBlocked=false,storageBlocked=false;
  try{parent.document.body.dataset.escaped='yes';}catch(_){parentBlocked=true;}
  try{localStorage.setItem('never-persist','test');}catch(_){storageBlocked=true;}
  const immutable=['RTCPeerConnection','WebSocket','Worker'].every(name=>{
    const descriptor=Object.getOwnPropertyDescriptor(window,name);
    return typeof window[name]==='undefined'&&descriptor&&!descriptor.writable&&!descriptor.configurable;
  });
  fetch('https://example.invalid/container-preview-test').then(()=>{}).catch(()=>{
    if(parentBlocked&&storageBlocked&&immutable&&self.origin==='null')
      document.getElementById('isolated').style.background='rgb(0,180,0)';
  });
</script>'''


class ContainerPreviewSmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        required=os.environ.get("APRIL_REQUIRE_CONTAINER_PREVIEW")=="1"
        if not required:
            raise unittest.SkipTest("Real container smoke requires explicit APRIL_REQUIRE_CONTAINER_PREVIEW=1")
        if not shutil.which("docker"):
            raise RuntimeError("The required preview smoke test needs a real local Docker engine.")
        import container_preview as preview
        try:
            preview._local_engine()
        except preview.PreviewError as exc:
            raise RuntimeError("The required local Docker engine is unavailable: "+str(exc)) from exc
        cls.module=preview
        # No implicit image download/build. A present engine with missing or
        # invalid runtime must fail and explain the explicit setup requirement.
        cls.runtime=preview._runtime()

    def image(self,session):
        frame=session.frame()
        self.assertEqual((frame["width"],frame["height"]),(1100,760))
        self.assertTrue(frame["data_url"].startswith("data:image/png;base64,"))
        encoded=frame["data_url"].split(",",1)[1]
        pixels=base64.b64decode(encoded,validate=True)
        self.assertLess(len(pixels),8*1024*1024)
        image=Image.open(io.BytesIO(pixels)).convert("RGB")
        self.assertEqual(image.size,(1100,760))
        return frame,image

    def wait_green(self,session,point):
        deadline=time.monotonic()+15
        while True:
            frame,image=self.image(session)
            red,green,blue=image.getpixel(point)
            if green>120 and green>red+80 and green>blue+80:
                return frame
            if time.monotonic()>=deadline:
                self.fail("The real preview did not reach its expected visible state; pixel="+repr((red,green,blue)))
            time.sleep(0.15)

    def inspect(self,name):
        result=subprocess.run([self.runtime["docker"],"--host",self.runtime["endpoint"],"inspect",name],
            stdin=subprocess.DEVNULL,capture_output=True,text=True,timeout=15,check=False)
        self.assertEqual(result.returncode,0,result.stderr[-2000:])
        return json.loads(result.stdout)[0]

    def test_rendered_phone_preview_restores_approved_state(self):
        from site_bundle import bundle
        page,missing=bundle({"index.html":b"""<body style="background:red">
            <template id="april-server"></template>
            <script type="module">
            if(window.innerWidth===390 && document.querySelector("h1")?.textContent==="3"){
                const reply=await fetch("/api/count",{method:"PATCH",body:"4"});
                if(await reply.json()===4) document.body.style.background="lime";
            }
            </script>"""},handler="""def render():
    return '<h1>'+str(preview_state['count'])+'</h1>'
def handle(method,path,body):
    if method=='PATCH' and path=='/api/count':
        preview_state['count']=body
        return body
""",viewport="phone")
        self.assertEqual(missing,0)
        page.saved_state={"data":{"count":3}}
        session=self.module.InteractivePreview("offline-test-owner",page)
        try:
            self.wait_green(session,(550,300))
            self.assertEqual(page.saved_state["data"],{"count":4})
        finally:
            session.close()

    def test_sqlite_state_restored_only_inside_disposable_api(self):
        from site_bundle import bundle
        source={"index.html":b"""<body style="background:red"><script type="module">
        const reply=await fetch('/api/visit',{method:'POST',body:'true'});
        if(await reply.json()===EXPECTED)document.body.style.background='lime';
        </script>"""}
        handler="""preview_db.execute("create table if not exists visits(n integer)")
def handle(method,path,body):
    preview_db.execute("insert into visits values(?)",(int(body),))
    return preview_db.execute("select sum(n) from visits").fetchone()[0]
"""
        restored={}
        for expected in (1,2):
            page,_=bundle({"index.html":source["index.html"].replace(b"EXPECTED",str(expected).encode())},handler)
            page.saved_state=restored
            session=self.module.InteractivePreview("offline-test-owner",page)
            try:
                self.wait_green(session,(550,300))
                self.assertIn("__april_preview_sqlite_v1",page.saved_state["data"])
                restored=dict(page.saved_state)
            finally:
                session.close()

    def test_isolated_project_api_and_nested_module(self):
        from site_bundle import bundle
        page,missing=bundle({
            "index.html":b'<body style="background:red"><script type="module" src="/app/main.js"></script>',
            "app/main.js":b'import {run} from "./run.js";run()',
            "app/run.js":b"""export async function run(){
                document.body.style.background='blue';
                const r=await fetch('/api/test',{method:'POST',body:'{"test":42}'});
                document.body.style.background='purple';
                if((await r.json()).ok)document.body.style.background='lime';
            }""",
        },'def handle(method,path,body):\n    return {"ok": method=="POST" and path=="/api/test" and body=={"test":42}}')
        self.assertEqual(missing,0)
        session=self.module.InteractivePreview("offline-test-owner",page)
        try:
            self.wait_green(session,(60,100))
        finally:
            session.close()

    def test_real_network_denial_browser_sandbox_and_user_interaction(self):
        evidence=self.module.container_policy_probe(self.runtime)
        self.assertEqual(evidence["uid"],1000)
        for key in ("seccomp","no_new_privileges","read_only","unix_ipc"):
            self.assertIs(evidence[key],True,key)
        self.assertEqual(evidence["ip_socket_types_denied"],4)
        self.assertEqual(evidence["interfaces"],["lo"])
        session=self.module.InteractivePreview("offline-test-owner",SOURCE)
        try:
            status=session.status()
            self.assertTrue(status["active"])
            self.assertIs(status["sandbox_verified"],True)
            self.assertEqual(status["runtime"],"local-container")
            self.assertFalse(status["network"])
            self.assertFalse(status["storage"])
            self.assertFalse(status["application_bridge"])
            running=self.inspect(status["container_name"])
            host=running["HostConfig"]
            self.assertEqual(host["NetworkMode"],"none")
            self.assertFalse(host["Privileged"])
            self.assertTrue(host["ReadonlyRootfs"])
            self.assertIn("ALL",host["CapDrop"])
            self.assertTrue(any(value.startswith("no-new-privileges") for value in host["SecurityOpt"]))
            self.assertFalse(any("unconfined" in value for value in host["SecurityOpt"]))
            self.assertFalse(host.get("PortBindings"))
            self.assertFalse([item for item in running["Mounts"] if item["Type"]!="tmpfs"])
            self.assertNotIn(running["Config"]["User"],("","0","root","0:0","root:root"))
            process_list=subprocess.run([self.runtime["docker"],"--host",self.runtime["endpoint"],
                "top",status["container_name"],"-eo","pid,args"],stdin=subprocess.DEVNULL,
                capture_output=True,text=True,timeout=15,check=False)
            self.assertEqual(process_list.returncode,0,process_list.stderr[-2000:])
            self.assertIn("chrome",process_list.stdout)
            self.assertNotIn("--no-sandbox",process_list.stdout)
            self.assertNotIn("--disable-setuid-sandbox",process_list.stdout)
            first=self.wait_green(session,(384,96))
            _,before=self.image(session)
            self.assertGreater(before.getpixel((56,96))[0],150)
            self.assertGreater(before.getpixel((220,96))[0],150)
            session.input({"kind":"click","x":60,"y":180})
            clicked=self.wait_green(session,(56,96))
            self.assertGreater(clicked["sequence"],first["sequence"])
            session.input({"kind":"click","x":260,"y":180})
            session.input({"kind":"text","value":"verified"})
            self.wait_green(session,(220,96))
            session.input({"kind":"press","key":"Tab"})
            session.input({"kind":"wheel","dx":0,"dy":120})
        finally:
            session.close()
        self.assertFalse(session.status()["active"])
        with self.assertRaises(self.module.PreviewError):session.frame()
        with self.assertRaises(self.module.PreviewError):session.input({"kind":"text","value":"after close"})


if __name__=="__main__":
    unittest.main()
