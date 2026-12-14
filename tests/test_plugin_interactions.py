"""Native review, account separation and moderated catalog round trips."""
import copy
import json
import unittest
from pathlib import Path

from assistant_profiles import AssistantProfiles, ASSISTANT_TEMPLATES
from chat import ChatError
from extension_skills import InstructionSkills
from plugin_catalog import discover
from plugin_drafts import draft_manifest
from plugin_interactions import panel_output, read_text_copy
from plugin_packages import decode_manifest, validate_manifest
from tests.test_marketplace import configure, transport, KEY
from tests.test_plugin_packages import Host
from tests.test_ui_workspace import BrowserHarness
from workspace import WorkspaceStore


PANEL = discover("brief", "writing")["items"][0]["manifest"]
VALUES = {"goal": "Make it readable", "tone": "Formal", "word_limit": "40"}
SHARE = {"package_id": "personal.tutor", "version": "1.0.0", "include_knowledge": False}


class InteractivePackages(unittest.TestCase):
    def setUp(self):
        configure(self)
        self.store = WorkspaceStore(self.path / "test.db")
        self.addCleanup(self.store.db.close)
        self.host = Host(self.store, self.path / "input.md")

    def install(self, manifest):
        review = self.host.review_plugin_draft(manifest)["value"]
        row = self.host.install_plugin_package(review["review_id"])["value"]
        return row["id"], row["revision"], row["digest"]

    def test_shape_required_values_and_untrusted_text(self):
        panel = PANEL["panel"]
        self.assertEqual(draft_manifest(PANEL), PANEL)
        raw = '<script>alert(1)</script>\n  unchanged  '
        result = json.loads(panel_output(panel, VALUES, raw).split("\n", 1)[1])
        self.assertEqual(result, {"fields": dict(VALUES, word_limit=40), "document": raw})
        self.assertNotIn("document", panel_output(panel, VALUES))
        for values in (dict(VALUES, goal=" "), dict(VALUES, other="x"), dict(VALUES, tone="Other"),
                       dict(VALUES, word_limit="20.0"), dict(VALUES, word_limit="0"*1000)):
            with self.assertRaises(ChatError):
                panel_output(panel, values)
        for invalid in (dict(panel, url="https://example.org"), dict(panel, file="upload"),
                        dict(panel, fields=panel["fields"]*2), dict(panel, fields=[None]),
                        dict(panel, fields=[dict(panel["fields"][0], type="script")]),
                        dict(panel, fields=[dict(panel["fields"][0], required=1)]),
                        dict(panel, fields=[dict(panel["fields"][0], label="x\u202ey")]),
                        dict(panel, fields=[dict(panel["fields"][1], choices=["one","one"])])):
            with self.assertRaises(ChatError):
                validate_manifest(dict(PANEL, panel=invalid))
        required = {"fields":[{"id":"flag","type":"toggle","required":True,"label":"Flag"}],"file":"none"}
        for bad in (False, 1, "yes"):
            with self.assertRaises(ChatError):
                panel_output(required, {"flag":bad})
        with self.assertRaises(ChatError):
            panel_output(required, {"flag":True}, raw)

    def test_natively_chosen_file_and_revision_checked_non_destructive_copy(self):
        ref = self.install(PANEL)
        original = self.host.path
        original.write_text("  original\n")
        self.assertEqual(self.host.plugin_panel("open", *ref)["value"]["text"], "  original\n")
        self.assertIn("error", self.host.plugin_panel("save", *ref, text="replacement"))
        self.assertEqual(original.read_text(), "  original\n")
        self.host.path = self.path / "output.md"
        self.host.approve = False
        self.assertIsNone(self.host.plugin_panel("save", *ref, text="edited")["value"])
        self.assertFalse(self.host.path.exists())
        self.host.approve = True
        self.assertTrue(self.host.plugin_panel("save", *ref, text="edited")["value"])
        self.assertEqual(self.host.path.read_text(), "edited")
        self.host.owner = "other"
        self.assertIn("error", self.host.plugin_panel("preview", *ref, VALUES))
        self.host.owner = "owner"
        latest = self.install(dict(PANEL, version="2.0.0", panel=dict(PANEL["panel"], file="view")))
        self.assertIn("error", self.host.plugin_panel("preview", *ref, VALUES))
        self.assertIn("error", self.host.plugin_panel("save", *latest, text="edited"))
        skill = self.host._packages().get("owner", ref[0])["skill_id"]
        InstructionSkills(self.store).save("owner", "Changed", "New", ident=skill, expected_revision=2)
        self.assertIn("error", self.host.plugin_panel("preview", *latest, VALUES))

    def test_unsafe_files_and_changed_account_at_picker(self):
        for name, raw in [("test.html", b"<h1>"), ("test.txt",b"\x00"), ("test.md", b"\xff"),
                          ("test.json", b"x"*32769)]:
            path = self.path / name
            path.write_bytes(raw)
            with self.assertRaises(ChatError):
                read_text_copy(path)
        link = self.path / "linked.txt"
        link.symlink_to(self.path / "test.txt")
        with self.assertRaises(ChatError):
            read_text_copy(link)
        ref = self.install(PANEL)
        self.host.path.write_text("private")
        def switch(*args, **kwargs):
            self.host.owner = "other"
            return self.host.path
        self.host._pick = switch
        self.assertIn("error", self.host.plugin_panel("open", *ref))

    def test_public_assistant_requires_separate_knowledge_review_and_curator(self):
        profiles = AssistantProfiles(self.store)
        profile = profiles.save("owner", dict(ASSISTANT_TEMPLATES[0], knowledge="private notes"))
        key = profile["id"], profile["revision"]
        path = self.host.path = self.path / "export.json"
        package = self.host.assistant_package
        safe = package("preview", *key, SHARE)["value"]
        self.assertNotIn("private notes", json.dumps(safe))
        self.assertNotIn(profile["id"], json.dumps(safe))
        with_notes = dict(SHARE, include_knowledge=True)
        self.assertIn("private notes", json.dumps(package("preview", *key, with_notes)))
        self.assertIn("error", package("export", *key, with_notes, safe["digest"]))
        self.host.approve = False
        self.assertIsNone(package("export", *key, SHARE, safe["digest"])["value"])
        self.assertFalse(path.exists())
        self.host.approve = True
        self.assertTrue(package("export", *key, SHARE, safe["digest"])["value"])
        manifest = decode_manifest(path.read_bytes())
        self.assertEqual(manifest, safe["manifest"])
        submission = json.dumps({"category":"assistants","manifest":manifest}).encode()
        response = transport("POST","/submit",submission)
        self.assertEqual(response["status"], 201)
        self.assertNotIn(b"personal.tutor", transport("GET","/catalog.json")["body"])
        self.assertEqual(transport("POST","/approve",response["body"],"Bearer "+KEY)["status"],200)
        self.assertIn(b"personal.tutor", transport("GET","/catalog.json")["body"])
        self.host.owner = "recipient"
        ident, rev, digest = self.install(manifest)
        self.assertEqual(profiles.list("recipient"), [])
        new = package("create", ident, rev, None, digest)["value"]
        self.assertIsNone(profiles.default("recipient")["selection"])
        created = profiles.get("recipient", new["id"])
        self.assertEqual(created["knowledge"], "")
        self.assertEqual(created["recommended_tools"], profile["recommended_tools"])
        self.assertNotEqual(created["id"], profile["id"])
        self.assertIn("error", package("preview", *key, SHARE))

    def test_nested_secrets_blocked_and_changes_abort_export(self):
        manifest = dict(copy.deepcopy(PANEL), id="personal.panel")
        manifest["panel"]["fields"][0]["label"] = "token=oops"
        submission = json.dumps({"category":"x","manifest":manifest}).encode()
        self.assertEqual(transport("POST","/submit",submission)["status"],400)
        profiles = AssistantProfiles(self.store)
        profile = profiles.save("owner", dict(ASSISTANT_TEMPLATES[1], knowledge="token=oops"))
        key = profile["id"], 1
        package = self.host.assistant_package
        self.assertIn("error", package("preview", *key, dict(SHARE, include_knowledge=True)))
        review = package("preview", *key, SHARE)["value"]
        def modify(*args):
            profiles.save("owner", ASSISTANT_TEMPLATES[0], *key)
            return True
        self.host._confirm_native = modify
        self.assertIn("error", package("export", *key, SHARE, review["digest"]))
        self.assertFalse(self.host.path.exists())


class PanelBrowser(BrowserHarness):
    def setUp(self):
        super().setUp()
        self.page.set_default_timeout(4000)
        self.page.evaluate("""manifest=>{
            const base=window.pywebview.api;
            window.pywebview.api=new Proxy(base,{get(target,name){
              if(name==="plugin_packages_list")return async()=>({value:[{manifest,id:manifest.id,revision:1,
                digest:"abc",skill_status:"managed",readiness:{providers:[],extensions:[],notice:""}}]});
              if(name==="review_plugin_draft")return async(...args)=>{
                uiCalls.push({name,args});
                return {value:{review_id:"draft",manifest:args[0],digest:"abc",expected_revision:1,
                  changed_fields:["panel"],skill_status:"managed",notice:"Review panel changes."}};
              };
              if(name==="plugin_panel")return async(...args)=>{
                uiCalls.push({name,args});
                return {value:args[0]==="open"?{text:"<img id=bad>source"}:{draft:JSON.stringify(args.slice(4))}};
              };
              if(name==="list_assistants")return async()=>({value:{assistants:[{id:"profile",title:"Tutor",revision:1}]}});
              if(name==="assistant_package")return async(...args)=>{
                uiCalls.push({name,args});return {value:{manifest:{name:"Tutor",instructions:"<img id=bad>"},digest:"abc"}};
              };
              return target[name];
            }});
        }""", PANEL)
        self.page.locator("#capabilities").click()
        self.page.locator("#plugin-packages-open").click()
        self.page.get_by_text("Open side panel", exact=True).wait_for()

    def test_review_text_stays_local_until_insert_and_account_switch_clears(self):
        page = self.page
        page.get_by_text("Open side panel",exact=True).click()
        panel = page.locator("#plugin-panel")
        panel.get_by_label("What should change?").fill("Status")
        panel.get_by_text("Open TXT, MD or JSON",exact=True).click()
        panel.get_by_text("Review chat draft",exact=True).click()
        panel.get_by_text("Add to message",exact=True).wait_for()
        self.assertNotIn("source",panel.locator("pre").text_content())
        panel.get_by_label("Include this text").check()
        self.assertEqual(panel.locator("pre").count(),0)
        panel.get_by_text("Review chat draft",exact=True).click()
        panel.get_by_text("Add to message",exact=True).wait_for()
        self.assertIn("source",panel.locator("pre").text_content())
        self.assertEqual(page.locator("#bad").count(),0)
        self.assertEqual(page.locator("#input").input_value(),"")
        panel.get_by_text("Add to message",exact=True).click()
        page.wait_for_function("document.getElementById('input').value.includes('source')")
        self.assertFalse(page.evaluate("uiCalls.some(c=>c.name==='send')"))
        self.assertEqual(page.evaluate("genOptions().skills"),[])
        page.evaluate("() => {uiState.email='other@example.invalid';return refreshState();}")
        self.assertEqual(panel.count(),0)

    def test_export_preview_requires_opt_in_for_knowledge_and_invalidates(self):
        page = self.page
        page.get_by_text("Share an assistant",exact=True).click()
        page.get_by_label("Public package ID").fill("mine.tutor")
        page.get_by_text("Review public package",exact=True).click()
        page.get_by_text("Save assistant package",exact=True).wait_for()
        self.assertFalse(page.evaluate("uiCalls.find(c=>c.name==='assistant_package').args[3].include_knowledge"))
        self.assertEqual(page.locator("#bad").count(),0)
        page.get_by_label("Include knowledge notes").check()
        self.assertEqual(page.get_by_text("Save assistant package",exact=True).count(),0)
        self.assertFalse(page.evaluate("uiCalls.some(c=>c.name==='assistant_package'&&c.args[0]==='export')"))

    def test_visual_builder_preserves_schema_and_distinct_fields(self):
        page = self.page
        page.get_by_text("Edit plugin", exact=True).click()
        editor = page.locator("#plugin-draft")
        self.assertEqual(editor.get_by_label("Local file mode").input_value(), "edit")
        editor.get_by_text("Add form field", exact=True).click()
        editor.get_by_label("ID, e.g. target").last.fill("action")
        editor.get_by_label("Label",exact=True).last.fill("Include next actions")
        editor.get_by_label("Control",exact=True).last.select_option("toggle")
        editor.get_by_label("Required",exact=True).last.check()
        page.locator("#plugin-draft-review").click()
        page.wait_for_function("uiCalls.some(c=>c.name==='review_plugin_draft')")
        data = page.evaluate("uiCalls.find(c=>c.name==='review_plugin_draft').args[0]")
        panel = validate_manifest(data)["panel"]
        self.assertEqual(panel["fields"][:-1],PANEL["panel"]["fields"])
        self.assertEqual(panel["fields"][-1],{"id":"action","label":"Include next actions",
                                              "type":"toggle","required":True})

    def test_assistant_marketplace_opens_without_losing_local_edits(self):
        page = self.page
        page.locator("#plugin-packages-close").click()
        page.evaluate("""catalog=>{
            const base=window.pywebview.api;
            window.pywebview.api=new Proxy(base,{get(target,name){
              if(name==="plugin_packages_discover")return async()=>({value:catalog});
              return target[name];
            }});
        }""", discover())
        page.locator("#assistants-open").click()
        page.locator("#assistant-name").fill("Unpublished draft")
        page.get_by_text("Browse assistant marketplace",exact=True).click()
        page.locator("#plugin-discovery-list h4").first.wait_for()
        self.assertEqual(page.locator("#plugin-discovery-list h4").all_text_contents(),["Study guide"])
        self.assertFalse(page.evaluate("uiCalls.some(c=>['plugin_catalog_fetch','plugin_marketplace','open_link'].includes(c.name))"))
        page.locator("#plugin-packages-close").click()
        self.assertEqual(page.locator("#assistant-name").input_value(),"Unpublished draft")
