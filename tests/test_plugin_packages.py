"""Real SQLite package lifecycle and native-review boundary regressions."""
import copy
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from chat import ChatError
from extension_skills import InstructionSkills
from plugin_packages import PluginPackages, validate_manifest, decode_manifest, connection_readiness
from plugin_capabilities import PluginCapabilitiesMixin
from workspace import WorkspaceStore


def example(version="1.0.0"):
    return {"schema_version":1,"id":"personal.research","version":version,
        "name":"Research","description":"Inspect sources","instructions":"Cite each material source.",
        "extensions":[{"id":"notes","name":"Notes","endpoint":"https://example.test/mcp",
            "authentication":"bearer","tools":["read_note"]}],"providers":["github"]}


class PackageTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.store=WorkspaceStore(Path(self.tmp.name)/"history.db")
        self.packages=PluginPackages(self.store)
        self.skills=InstructionSkills(self.store)

    def tearDown(self):
        self.store.db.close();self.tmp.cleanup()

    def install(self, manifest=None, owner="owner"):
        return self.packages.apply(owner,self.packages.prepare(owner,manifest or example()))

    def test_install_is_only_an_explicitly_selectable_skill_and_isolated(self):
        row=self.install()
        self.assertEqual(self.packages.list("other"),[])
        self.assertEqual(self.skills.context("owner",[]),"")
        self.assertIn("Cite each material source",self.skills.context("owner",[row["skill_id"]]))
        with self.assertRaises(ChatError):self.packages.get("other",row["id"])
        with self.assertRaises(ChatError):self.packages.apply("other",self.packages.prepare("owner",example("2.0.0")))
        names={row[0] for row in self.store.db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertNotIn("extensions",names)

    def test_version_history_restore_and_stale_review_are_revision_bound(self):
        row=self.install();stale=self.packages.prepare("owner",example("2.0.0"))
        newer=example("3.0.0");newer["instructions"]="Check sources and their dates."
        self.install(newer)
        with self.assertRaisesRegex(ChatError,"changed after review"):self.packages.apply("owner",stale)
        restored=self.packages.apply("owner",self.packages.prepare_restore("owner",row["id"],1))
        self.assertEqual(restored["revision"],3)
        self.assertEqual(restored["manifest"]["version"],"1.0.0")
        self.assertEqual(self.skills.get("owner",row["skill_id"])["revision"],3)
        self.assertEqual([x["revision"] for x in self.packages.history("owner",row["id"])],[3,2,1])

    def test_local_edits_block_update_and_survive_uninstall(self):
        row=self.install()
        self.skills.save("owner","My research","Keep my exact changes.",ident=row["skill_id"],expected_revision=1)
        with self.assertRaisesRegex(ChatError,"edited or removed"):self.install(example("2.0.0"))
        self.assertEqual(self.packages.get("owner",row["id"])["revision"],1)
        removed=self.packages.remove("owner",row["id"],1)
        self.assertTrue(removed["edited_skill_kept"])
        self.assertEqual(self.skills.get("owner",row["skill_id"])["instructions"],"Keep my exact changes.")

    def test_manifest_rejects_executable_extra_secret_and_duplicate_fields(self):
        for field in ("hooks","script","api_key","permissions","download"):
            with self.subTest(field=field),self.assertRaises(ChatError):validate_manifest({**example(),field:"bad"})
        with self.assertRaisesRegex(ChatError,"duplicate"):decode_manifest(b'{"schema_version":1,"schema_version":1}')
        for endpoint in ("https://user:secret@example.test/mcp","https://example.test/mcp?token=secret","file:///tmp/plugin"):
            value=example();value["extensions"][0]["endpoint"]=endpoint
            with self.assertRaises(Exception):validate_manifest(value)
        value=example();value["extensions"][0]["tools"]=["bad:name"]
        with self.assertRaises(ChatError):validate_manifest(value)
        with self.assertRaises(ChatError):decode_manifest(b" "*(128*1024+1))

    def test_digest_tampering_and_unchanged_version_cannot_overwrite(self):
        self.install();pending=self.packages.prepare("owner",example("2.0.0"))
        pending["manifest"]["instructions"]="Unreviewed edits"
        with self.assertRaisesRegex(ChatError,"changed after review"):self.packages.apply("owner",pending)
        same=example();same["instructions"]="Reusing a release version"
        with self.assertRaisesRegex(ChatError,"different version"):self.install(same)
        self.assertEqual(self.packages.get("owner",same["id"])["revision"],1)

    def test_history_is_bounded_and_readiness_never_enables_tools(self):
        for number in range(23):self.install(example(f"1.0.{number}"))
        self.assertEqual(len(self.packages.history("owner","personal.research")),20)
        with self.assertRaises(ChatError):self.packages.prepare_restore("owner","personal.research",1)
        extensions=[{"id":"ext","url":"https://example.test/mcp","auth_method":"token"}]
        catalogs={"ext":{"tools":[{"name":"read_note","enabled":False}]}}
        before=copy.deepcopy(catalogs)
        status=connection_readiness(example(),extensions,catalogs,["github"])
        self.assertEqual(status["extensions"][0]["state"],"tools_disabled")
        self.assertFalse(status["live_verified"])
        self.assertFalse(status["extensions"][0]["credentials_verified"])
        self.assertEqual(catalogs,before)


class Host(PluginCapabilitiesMixin):
    def __init__(self, store, path):
        self.store=store;self.owner="owner";self.path=path;self.approve=True
        self.connection_state={};self.extensions=SimpleNamespace(list=lambda owner:[])
    def _action(self,fn,**kwargs):
        try:return {"value":fn()}
        except Exception as exc:return {"error":str(exc)}
    def _require(self):
        if not self.owner:raise ChatError("Sign in first.")
        return self.owner
    def _pick(self,*args,**kwargs):return self.path
    def _confirm_native(self,*args):return self.approve


class PackageBridgeTests(unittest.TestCase):
    setUp=PackageTests.setUp
    tearDown=PackageTests.tearDown
    install=PackageTests.install
    def host(self):
        path=Path(self.tmp.name)/"review.json";path.write_text(json.dumps(example()))
        return Host(self.store,path)

    def test_review_is_consumed_when_declined_or_account_changes(self):
        host=self.host();review=host.review_plugin_package()["value"]
        self.assertNotIn("_owner",review)
        self.assertEqual(self.packages.list("owner"),[])
        host.approve=False
        self.assertIsNone(host.install_plugin_package(review["review_id"])["value"])
        host.approve=True
        self.assertIn("error",host.install_plugin_package(review["review_id"]))
        review=host.review_plugin_package()["value"];host.owner="other"
        self.assertIn("error",host.install_plugin_package(review["review_id"]))
        self.assertEqual(self.packages.list("other"),[])

    def test_import_rejects_symlink_and_install_checks_concurrent_edits(self):
        host=self.host();original=host.path;host.path=original.with_name("link.json");host.path.symlink_to(original)
        self.assertIn("error",host.review_plugin_package())
        host.path=original;review=host.review_plugin_package()["value"]
        self.install(example("2.0.0"))
        self.assertIn("error",host.install_plugin_package(review["review_id"]))
        self.assertEqual(self.packages.get("owner","personal.research")["manifest"]["version"],"2.0.0")
