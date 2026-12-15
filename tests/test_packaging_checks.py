"""Static crypto repair and real SSL/crypto runtime checks without credentials."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from packaging_checks import PackagingError,dynamic_openssl,prepare_cryptography,static_openssl_directory


class CryptoLinkageTests(unittest.TestCase):
    def test_native_linkage_inspection_recognizes_both_openssl_libraries(self):
        output='''/venv/_rust.abi3.so:
    /usr/local/opt/openssl@3/lib/libssl.3.dylib (compatibility version 3.0.0, current version 3.6.0)
    @rpath/libcrypto.3.dylib (compatibility version 3.0.0, current version 3.6.0)
    /usr/lib/libSystem.B.dylib (compatibility version 1.0.0, current version 1351.0.0)
'''
        with patch("packaging_checks.subprocess.run",return_value=SimpleNamespace(returncode=0,stdout=output)):
            self.assertEqual(dynamic_openssl(Path("/venv/_rust.abi3.so")),
                ["/usr/local/opt/openssl@3/lib/libssl.3.dylib","@rpath/libcrypto.3.dylib"])
        with patch("packaging_checks.subprocess.run",return_value=SimpleNamespace(returncode=0,stdout="")):
            with self.assertRaises(PackagingError):dynamic_openssl(Path("/venv/_rust.abi3.so"))

    def test_static_official_wheel_does_not_require_a_source_toolchain(self):
        with patch("packaging_checks.sys.platform","darwin"),patch("packaging_checks.metadata.version",return_value="50.0.2"),\
                patch("packaging_checks.cryptography_extension",return_value=Path("/venv/_rust.abi3.so")),\
                patch("packaging_checks.dynamic_openssl",return_value=[]),patch("packaging_checks.static_openssl_directory") as prefix,\
                patch("packaging_checks.subprocess.run") as process:
            result=prepare_cryptography()
        self.assertFalse(result["rebuilt"]);prefix.assert_not_called();process.assert_not_called()

    def test_dynamic_build_is_repaired_at_same_version_without_old_wheel_cache(self):
        with patch("packaging_checks.sys.platform","darwin"),patch("packaging_checks.metadata.version",return_value="50.0.2"),\
                patch("packaging_checks.cryptography_extension",return_value=Path("/venv/_rust.abi3.so")),\
                patch("packaging_checks.dynamic_openssl",side_effect=[["/brew/lib/libssl.3.dylib"],[]]),\
                patch("packaging_checks.static_openssl_directory",return_value=Path("/current/Open SSL")),\
                patch.dict(os.environ,{"OPENSSL_LIB_DIR":"/old/lib","X86_64_APPLE_DARWIN_OPENSSL_STATIC":"0"}),\
                patch("packaging_checks.subprocess.run",return_value=SimpleNamespace(returncode=0)) as process:
            result=prepare_cryptography()
        command=process.call_args.args[0];environment=process.call_args.kwargs["env"]
        self.assertEqual(command[-1],"cryptography==50.0.2")
        for option in ("--no-cache-dir","--force-reinstall","--no-binary=cryptography","--no-deps"):
            self.assertIn(option,command)
        self.assertEqual(environment["OPENSSL_STATIC"],"1")
        self.assertEqual(environment["OPENSSL_DIR"],"/current/Open SSL")
        self.assertNotIn("OPENSSL_LIB_DIR",environment)
        self.assertNotIn("X86_64_APPLE_DARWIN_OPENSSL_STATIC",environment)
        self.assertTrue(result["rebuilt"])

    def test_failed_or_still_dynamic_repair_never_reports_a_working_package(self):
        for status,after in ((1,[]),(0,["@rpath/libcrypto.3.dylib"])):
            with self.subTest(status=status,after=after),patch("packaging_checks.sys.platform","darwin"),\
                    patch("packaging_checks.metadata.version",return_value="50.0.2"),\
                    patch("packaging_checks.cryptography_extension",return_value=Path("/venv/_rust.abi3.so")),\
                    patch("packaging_checks.dynamic_openssl",side_effect=[["/brew/lib/libssl.3.dylib"],after]),\
                    patch("packaging_checks.static_openssl_directory",return_value=Path("/brew/openssl")),\
                    patch("packaging_checks.subprocess.run",return_value=SimpleNamespace(returncode=status)):
                with self.assertRaises(PackagingError):prepare_cryptography()

    def test_an_unexpected_version_change_fails_instead_of_silently_downgrading(self):
        with patch("packaging_checks.sys.platform","darwin"),patch("packaging_checks.metadata.version",side_effect=["50.0.2","48.0.1"]),\
                patch("packaging_checks.cryptography_extension",return_value=Path("/venv/_rust.abi3.so")),\
                patch("packaging_checks.dynamic_openssl",return_value=["/brew/lib/libssl.3.dylib"]),\
                patch("packaging_checks.static_openssl_directory",return_value=Path("/brew/openssl")),\
                patch("packaging_checks.subprocess.run",return_value=SimpleNamespace(returncode=0)):
            with self.assertRaises(PackagingError):prepare_cryptography()

    def test_source_repair_requires_matching_static_library_pair_and_headers(self):
        with tempfile.TemporaryDirectory() as folder,patch.dict(os.environ,{"OPENSSL_DIR":folder}):
            prefix=Path(folder)
            with self.assertRaisesRegex(PackagingError,"brew install openssl@3 rust"):
                static_openssl_directory()
            for name in ("include/openssl/ssl.h","lib/libssl.a","lib/libcrypto.a"):
                target=prefix/name;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(b"test")
            self.assertEqual(static_openssl_directory(),prefix.resolve())
        with patch.dict(os.environ,{"OPENSSL_DIR":""}),patch("packaging_checks.shutil.which",return_value=None):
            with self.assertRaisesRegex(PackagingError,"OPENSSL_DIR"):static_openssl_directory()


class PackagingRuntimeTests(unittest.TestCase):
    def test_normal_application_imports_then_ssl_and_crypto_work_in_a_fresh_process(self):
        root=Path(__file__).resolve().parents[1]
        result=subprocess.run([sys.executable,str(root/"app.py"),"--april-packaging-smoke"],
            cwd=root,capture_output=True,text=True,timeout=45,check=False)
        self.assertEqual(result.returncode,0,result.stderr)
        output=json.loads(result.stdout)
        for check in ("tls_default_trust","aes_gcm","scrypt","jwt_rs256"):
            self.assertEqual(output[check],"passed")
        self.assertEqual(output["tls_ca_source"],"certifi")
        self.assertTrue(output["python_openssl"]);self.assertTrue(output["cryptography_openssl"])
        self.assertNotIn("not-a-user-secret",result.stdout)
        self.assertNotIn("authenticated package smoke",result.stdout)


class ReleaseArchiveTests(unittest.TestCase):
    def run_release(self, version):
        import plistlib
        import shlex

        source = Path(__file__).resolve().parents[1] / "scripts" / "release.sh"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "release repository"
            scripts = root / "scripts"
            tools = root / "test tools"
            scripts.mkdir(parents=True)
            tools.mkdir()
            plist = root / ".april-build" / "dist" / "APRIL.app" / "Contents" / "Info.plist"
            plist.parent.mkdir(parents=True)
            plist.write_bytes(plistlib.dumps({} if version is None else {"CFBundleShortVersionString": version}))
            log = root / "commands.jsonl"
            stub = '''#!PYTHON
import hashlib, json, os, plistlib, sys
from pathlib import Path
name=Path(sys.argv[0]).name
args=sys.argv[1:]
with open(os.environ["APRIL_RELEASE_TEST_LOG"],"a") as stream:
    stream.write(json.dumps({"name":name,"args":args})+"\\n")
if name=="uname":
    print("Darwin" if args==["-s"] else "arm64")
elif name=="PlistBuddy":
    assert args[:2]==["-c","Print CFBundleShortVersionString"], args
    data=plistlib.loads(Path(args[2]).read_bytes())
    if "CFBundleShortVersionString" not in data:
        sys.exit(3)
    print(data["CFBundleShortVersionString"])
elif name=="ditto":
    Path(args[-1]).write_bytes(b"offline archive fixture")
elif name=="shasum":
    assert args[:2]==["-a","256"], args
    print(hashlib.sha256(Path(args[-1]).read_bytes()).hexdigest()+"  "+args[-1])
'''.replace("#!PYTHON", "#!" + sys.executable)
            for name in ("uname", "PlistBuddy", "ditto", "xcrun", "codesign", "spctl", "shasum"):
                path = tools / name
                path.write_text(stub)
                path.chmod(0o755)
            text = source.read_text()
            for absolute in ("/usr/libexec/PlistBuddy", "/usr/bin/ditto", "/usr/bin/xcrun", "/usr/bin/codesign", "/usr/sbin/spctl", "/usr/bin/shasum"):
                text = text.replace(absolute, shlex.quote(str(tools / Path(absolute).name)))
            script = scripts / "release.sh"
            script.write_text(text)
            install = root / "install.sh"
            install.write_text("#!/bin/bash\nexit 0\n")
            install.chmod(0o755)
            environment = dict(os.environ, PATH=str(tools) + os.pathsep + os.environ["PATH"],
                APRIL_SIGN_IDENTITY="Developer ID Application: Offline Fixture (TESTTEAM)",
                APRIL_NOTARY_PROFILE="offline-fixture", APRIL_RELEASE_TEST_LOG=str(log))
            result = subprocess.run(["bash", str(script)], cwd=root, env=environment,
                capture_output=True, text=True, timeout=10)
            calls = [json.loads(line) for line in log.read_text().splitlines()]
            archives = sorted(path.name for path in (root / ".april-build").glob("*.zip*"))
            return result, calls, archives

    def test_archive_uses_the_built_application_version_for_every_release_step(self):
        result, calls, archives = self.run_release("9.4.7")
        self.assertEqual(result.returncode, 0, result.stderr)
        name = "APRIL-9.4.7-arm64.zip"
        self.assertEqual(archives, [name, name + ".sha256"])
        packaging = [call for call in calls if call["name"] == "ditto"]
        self.assertEqual(len(packaging), 2)
        self.assertTrue(all(Path(call["args"][-1]).name == name for call in packaging))
        submission = [call for call in calls if call["name"] == "xcrun" and call["args"][:2] == ["notarytool", "submit"]]
        self.assertEqual(len(submission), 1)
        self.assertEqual(Path(submission[0]["args"][2]).name, name)
        checksum = [call for call in calls if call["name"] == "shasum"]
        self.assertEqual(len(checksum), 1)
        self.assertEqual(Path(checksum[0]["args"][-1]).name, name)
        self.assertIn(name, result.stdout)

    def test_empty_application_version_stops_before_packaging(self):
        result, calls, archives = self.run_release("")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("empty CFBundleShortVersionString", result.stderr)
        self.assertEqual(archives, [])
        self.assertFalse(any(call["name"] in {"ditto", "xcrun"} for call in calls))

    def test_missing_application_version_stops_before_packaging(self):
        result, calls, archives = self.run_release(None)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(archives, [])
        self.assertFalse(any(call["name"] in {"ditto", "xcrun"} for call in calls))


if __name__=="__main__":unittest.main()
