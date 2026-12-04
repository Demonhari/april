"""Offline tests for explicit preview runtime policy and bounded user events."""
import copy
import io
import json
import os
from pathlib import Path
import shlex
import stat
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


def option_values(arguments,name):
    result=[]
    for index,value in enumerate(arguments):
        if value==name and index+1<len(arguments):result.append(arguments[index+1])
        elif value.startswith(name+"="):result.append(value[len(name)+1:])
    return result


class ContainerInputTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import container_preview
        cls.module=container_preview

    def test_user_events_accept_only_the_bounded_pixel_and_keyboard_contract(self):
        accepted=[{"kind":"click","x":0,"y":0},{"kind":"click","x":1099,"y":759},
                  {"kind":"wheel","dx":-2000,"dy":2000},{"kind":"text","value":"Hello\n\tworld"}]
        accepted += [{"kind":"press","key":key} for key in ("Enter","Tab","Backspace","Delete","Escape",
            "ArrowUp","ArrowDown","ArrowLeft","ArrowRight","Home","End","PageUp","PageDown","Space")]
        for action in accepted:
            with self.subTest(action=action):
                self.assertEqual(self.module._validate_input(action),action)

    def test_unbounded_or_executable_events_are_rejected_before_the_worker(self):
        rejected=[None,[],"click",{}, {"kind":"evaluate","script":"fetch('https://example.invalid')"},
            {"kind":"click","x":True,"y":0},{"kind":"click","x":1.5,"y":0},
            {"kind":"click","x":1100,"y":0},{"kind":"click","x":0,"y":760},
            {"kind":"click","x":-1,"y":0},{"kind":"click","x":0,"y":0,"selector":"body"},
            {"kind":"wheel","dx":0,"dy":2001},{"kind":"wheel","dx":False,"dy":0},
            {"kind":"press","key":"Meta+r"},{"kind":"press","key":"F12"},
            {"kind":"press","key":"Enter","script":"1+1"},
            {"kind":"text","value":""},{"kind":"text","value":"x"*2001},
            {"kind":"text","value":"a\0b"},{"kind":"text","value":"\x1b"},
            {"kind":"text","value":"\x7f"},{"kind":"text","value":12}]
        for action in rejected:
            with self.subTest(action=repr(action)[:120]):
                with self.assertRaises(self.module.PreviewError):self.module._validate_input(action)


class ContainerLaunchPolicyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import container_preview
        cls.module=container_preview

    def test_launch_is_local_immutable_without_host_network_storage_or_privileges(self):
        runtime={"docker":"/installed/docker","endpoint":"unix:///local/docker.sock","image_id":"sha256:"+"a"*64}
        arguments=self.module._docker_args(runtime,"april-preview-"+"b"*32,"/private/cid","/private/seccomp.json")
        self.assertEqual(arguments[0],runtime["docker"])
        self.assertEqual(option_values(arguments,"--config"),["/private/docker-empty-config"])
        self.assertIn(runtime["endpoint"],arguments)
        self.assertIn(runtime["image_id"],arguments)
        self.assertNotIn(self.module.IMAGE_TAG,arguments)
        self.assertEqual(option_values(arguments,"--pull"),["never"])
        self.assertEqual(option_values(arguments,"--network"),["none"])
        self.assertIn("--read-only",arguments)
        self.assertIn("--rm",arguments)
        self.assertEqual(option_values(arguments,"--cap-drop"),["ALL"])
        security=option_values(arguments,"--security-opt")
        self.assertTrue(any(value.startswith("no-new-privileges") for value in security))
        self.assertIn("seccomp=/private/seccomp.json",security)
        self.assertFalse(any("unconfined" in value for value in security))
        self.assertTrue(option_values(arguments,"--tmpfs"))
        self.assertTrue(option_values(arguments,"--memory"))
        self.assertTrue(option_values(arguments,"--pids-limit"))
        user=option_values(arguments,"--user")
        self.assertEqual(len(user),1)
        self.assertNotIn(user[0],("0","root","0:0","root:root"))
        for forbidden in ("--privileged","--volume","-v","--mount","--publish","-p","--publish-all","--env-file"):
            self.assertFalse(any(value==forbidden or value.startswith(forbidden+"=") for value in arguments),forbidden)
        for forbidden in ("--no-sandbox","--disable-setuid-sandbox"):
            self.assertFalse(any(forbidden in value for value in arguments))

    def test_remote_unprotected_and_ambiguous_endpoints_are_rejected(self):
        for endpoint in ("tcp://localhost:2375","ssh://host","https://engine.invalid","unix://host/run/docker.sock",
                         "unix:///run/docker.sock?x=1","unix:///run/docker.sock#x","unix:///tmp/%2fsecret","unix:///tmp/a\0b"):
            with self.subTest(endpoint=endpoint):
                with self.assertRaises(self.module.PreviewError):self.module._endpoint(endpoint,check_socket=False)
        endpoint=Path("/protected/docker.sock")
        with patch.object(self.module.Path,"resolve",return_value=endpoint),\
                patch.object(self.module.Path,"stat",return_value=SimpleNamespace(st_uid=os.getuid(),st_mode=stat.S_IFSOCK|0o600)) as metadata:
            self.assertEqual(self.module._endpoint("unix://"+str(endpoint)),"unix://"+str(endpoint))
            for mode in (stat.S_IFSOCK|0o666,stat.S_IFREG|0o600):
                metadata.return_value=SimpleNamespace(st_uid=os.getuid(),st_mode=mode)
                with self.assertRaisesRegex(self.module.PreviewError,"protected local"):
                    self.module._endpoint("unix://"+str(endpoint))
        with patch.dict(os.environ,{"DOCKER_HOST":"tcp://remote.invalid:2375"},clear=True),\
                patch.object(self.module,"_docker_binary",return_value="/installed/docker"),\
                patch.object(self.module,"_run_json") as read:
            with self.assertRaises(self.module.PreviewError):self.module._local_engine()
            read.assert_not_called()
        with patch.dict(os.environ,{"DOCKER_CONTEXT":"remote"},clear=True),\
                patch.object(self.module,"_docker_binary",return_value="/installed/docker"),\
                patch.object(self.module,"_run_json",return_value=[{"Endpoints":{"docker":{"Host":"ssh://remote.invalid"}}}]) as read:
            with self.assertRaises(self.module.PreviewError):self.module._local_engine()
            self.assertEqual(read.call_args.args[0],["/installed/docker","context","inspect","remote"])

    def test_host_credentials_proxies_and_remote_settings_are_not_delegated(self):
        environment={"PATH":"/usr/bin","HOME":"/owner","LANG":"C.UTF-8","OPENAI_API_KEY":"test-secret",
            "DOCKER_HOST":"tcp://remote.invalid","DOCKER_CONTEXT":"remote","DOCKER_CONFIG":"/private/credentials",
            "HTTPS_PROXY":"https://private.invalid","SSH_AUTH_SOCK":"/private/agent","PYTHONPATH":"/untrusted"}
        with patch.dict(os.environ,environment,clear=True):
            self.assertEqual(self.module._docker_env(),{key:environment[key] for key in ("PATH","HOME","LANG")})

    def test_image_must_match_fixed_entry_version_and_unprivileged_configuration(self):
        runtime={"docker":"/installed/docker","endpoint":"unix:///local/docker.sock"}
        identity="sha256:"+"a"*64;entry_hash="b"*64
        image={"Id":identity,"Os":"linux","Config":{"User":"1000:1000",
            "Entrypoint":["/usr/bin/python3","/opt/april/preview_container_entry.py"],
            "Labels":{self.module.IMAGE_LABEL:self.module.RUNTIME_VERSION,
                "org.april.preview.playwright":self.module.PLAYWRIGHT_VERSION,
                "org.april.preview.entry-sha256":entry_hash}}}
        with patch.object(self.module,"_entry_hash",return_value=entry_hash),\
                patch.object(self.module,"_run_json",return_value=[image]):
            self.assertEqual(self.module._inspect_image(runtime),identity)
            self.assertEqual(self.module._inspect_image(runtime,identity),identity)
            with self.assertRaises(self.module.PreviewError):self.module._inspect_image(runtime,"sha256:"+"c"*64)
        mutations=[("Id","untrusted:latest"),("Os","windows"),("User","root"),
            ("Entrypoint",["/bin/sh"]),("Volumes",{"/host":{}}),("ExposedPorts",{"80/tcp":{}}),
            ("Cmd",["--no-sandbox"]),("org.april.preview.playwright","0"),
            ("org.april.preview.entry-sha256","changed")]
        for key,value in mutations:
            altered=copy.deepcopy(image)
            target=altered if key in {"Id","Os"} else altered["Config"]["Labels"] if key.startswith("org.") else altered["Config"]
            target[key]=value
            with self.subTest(field=key),patch.object(self.module,"_entry_hash",return_value=entry_hash),\
                    patch.object(self.module,"_run_json",return_value=[altered]):
                with self.assertRaises(self.module.PreviewError):self.module._inspect_image(runtime)

    def test_private_launcher_rejects_sandbox_disabling_and_executable_input(self):
        normal=["--headless","--remote-debugging-pipe","--user-data-dir=/disposable/profile"]
        self.module._validate_browser_args(normal)
        rejected=[normal+[flag] for flag in ("--no-sandbox","--disable-setuid-sandbox","--disable-gpu-sandbox",
            "--renderer-cmd-prefix=/bin/sh","--remote-debugging-port=9222","--proxy-server=https://remote.invalid",
            "https://example.invalid/", "--user-data-dir=/second/profile")]
        rejected.extend(([],["--headless"],normal+["--headless\n--no-sandbox"]))
        for arguments in rejected:
            with self.subTest(arguments=arguments):
                with self.assertRaises(self.module.PreviewError):self.module._validate_browser_args(arguments)
        with patch.object(self.module.os,"execve") as execute,patch("sys.stderr",io.StringIO()):
            self.assertEqual(self.module.launch_container_stdio(["sha256:"+"a"*64,"unix:///local/docker.sock",*normal,"--no-sandbox"]),1)
            execute.assert_not_called()

    def test_source_and_packaged_launcher_quote_only_fixed_metadata(self):
        runtime={"docker":"/installed/docker","endpoint":"unix:///local/docker.sock","image_id":"sha256:"+"a"*64}
        name="april-preview-"+"b"*32
        for frozen in (False,True):
            with self.subTest(packaged=frozen),tempfile.TemporaryDirectory(prefix="preview 'quoted-") as directory,\
                    patch.object(self.module.sys,"frozen",frozen,create=True),\
                    patch.object(self.module,"_remove_container") as cleanup:
                with self.module._container_launcher(runtime,directory,name) as launcher:
                    script=Path(launcher).read_text()
                    command=shlex.split(script.split("\nexec ",1)[1])
                    self.assertIn("--april-preview-container-launcher",command)
                    self.assertEqual(command[-3:],[runtime["image_id"],runtime["endpoint"],"$@"])
                    self.assertNotIn("-c",command)
                    self.assertEqual(Path(launcher).stat().st_mode & 0o777,0o700)
                    assignments=dict(shlex.split(line)[1].split("=",1) for line in script.splitlines() if line.startswith("export "))
                    self.assertEqual(assignments["APRIL_PREVIEW_CONTAINER_NAME"],name)
                    self.assertEqual(assignments["APRIL_PREVIEW_CIDFILE"],str(Path(directory)/"container.cid"))
                self.assertFalse(Path(launcher).exists());cleanup.assert_called_once_with(runtime,name)

    def test_positive_browser_sandbox_evidence_is_required_before_html(self):
        for status,accepted in (("Namespace sandbox\nYes\nSeccomp-BPF sandbox\nYes",True),
                                ("Layer 1 Sandbox\nNamespace\nPID namespaces Yes Seccomp-BPF sandbox Yes",True),
                                ("Layer 1 Sandbox None Seccomp-BPF sandbox Yes",False),
                                ("Layer 1 Sandbox SUID Seccomp-BPF sandbox Yes",False),
                                ("Layer 1 Sandbox Namespace Seccomp-BPF sandbox No",False),
                                ("Namespace sandbox No Seccomp-BPF sandbox Yes",False),
                                ("Namespace sandbox Yes Seccomp-BPF sandbox No",False),
                                ("Unknown status",False)):
            context=Mock();browser=Mock(new_context=Mock(return_value=context))
            context.new_page.return_value.locator.return_value.inner_text.return_value=status
            with self.subTest(status=status):
                if accepted:self.module._verify_browser_sandbox(browser)
                else:
                    with self.assertRaises(self.module.PreviewError):self.module._verify_browser_sandbox(browser)
                context.close.assert_called_once()
                self.assertEqual(context.new_page.return_value.goto.call_args.args,("chrome://sandbox",))
                self.assertTrue(browser.new_context.call_args.kwargs["offline"])

    def test_kernel_profile_denies_ip_sockets_and_alternate_socket_syscalls(self):
        profile=json.loads(self.module._profile_path().read_text())
        self.assertEqual(profile["defaultAction"],"SCMP_ACT_ERRNO")
        allowed=[rule for rule in profile["syscalls"] if rule["action"]=="SCMP_ACT_ALLOW"]
        for rule in allowed:
            self.assertFalse(set(rule["names"])&{"socketcall","io_uring_setup","io_uring_enter","io_uring_register"})
            if "socket" in rule["names"]:
                self.assertEqual(len(rule["args"]),1)
                argument=rule["args"][0]
                self.assertEqual((argument["index"],argument["op"]),(0,"SCMP_CMP_EQ"))
                self.assertIn(argument["value"],(1,16))  # Linux AF_UNIX or AF_NETLINK only.
            if "socketpair" in rule["names"]:
                self.assertEqual([(arg["index"],arg["op"],arg["value"]) for arg in rule["args"]],[(0,"SCMP_CMP_EQ",1)])

    def test_pipe_launcher_passes_only_validated_runtime_and_private_descriptors(self):
        identity="sha256:"+"a"*64;endpoint="unix:///protected/docker.sock"
        name="april-preview-"+"b"*32
        with tempfile.TemporaryDirectory() as directory:
            environment={"APRIL_PREVIEW_CONTAINER_NAME":name,"APRIL_PREVIEW_CIDFILE":str(Path(directory)/"container.cid"),
                         "PATH":"/usr/bin","DOCKER_HOST":"tcp://must-not-be-used.invalid","OPENAI_API_KEY":"must-not-be-forwarded"}
            with patch.dict(os.environ,environment,clear=True),\
                    patch.object(self.module,"_docker_binary",return_value="/installed/docker"),\
                    patch.object(self.module,"_endpoint",return_value=endpoint),\
                    patch.object(self.module,"_inspect_image",return_value=identity),\
                    patch.object(self.module,"_profile_path",return_value=Path(directory)/"seccomp.json"),\
                    patch.object(self.module.os,"fstat") as examined,patch.object(self.module.os,"dup2") as duplicated,\
                    patch.object(self.module.os,"close") as closed,\
                    patch.object(self.module.os,"execve",side_effect=SystemExit(0)) as execute:
                with self.assertRaises(SystemExit):
                    self.module.launch_container_stdio([identity,endpoint,"--remote-debugging-pipe","--user-data-dir=/driver/profile"])
                self.assertEqual([entry.args for entry in examined.call_args_list],[(3,),(4,)])
                self.assertEqual([entry.args for entry in duplicated.call_args_list],[(3,0),(4,1)])
                self.assertEqual([entry.args for entry in closed.call_args_list],[(3,),(4,)])
                binary,arguments,delegated=execute.call_args.args
                self.assertEqual(binary,"/installed/docker")
                self.assertIn(identity,arguments);self.assertIn(endpoint,arguments)
                self.assertNotIn("/driver/profile",arguments)
                self.assertEqual(delegated,{"PATH":"/usr/bin"})


if __name__=="__main__":
    unittest.main()
