import base64
import json
import unittest
from unittest.mock import patch

import httpx

from chat import ChatError, chat_with_tools, repository_overview
from github_read import read_repository, GitHubReadError, execute_github, requested_repository, repository_context, is_overview_request

SHA = "a" * 40

class FakeAccount:
    async def access_token(self):
        return "fake-plan-token"

class GitHubTests(unittest.IsolatedAsyncioTestCase):
    async def test_april_root_is_public_and_pinned(self):
        requested = []
        def handler(request):
            self.assertEqual(request.url.host, "api.github.com")
            self.assertEqual(request.method, "GET")
            self.assertNotIn("Authorization", request.headers)
            requested.append(request.url.path)
            if request.url.path.endswith("/commits"):
                self.assertEqual(request.url.params["per_page"], "6")
                return httpx.Response(200, json=[{"sha": SHA, "commit": {"message": "New commit\nDetails",
                    "committer":{"date":"2026-12-03T12:42:00Z"}}}])
            if request.url.path.endswith("/contents"):
                self.assertEqual(request.url.params["ref"], SHA)
                return httpx.Response(200, json=[{"name": "README.md", "type": "file"}])
            if request.url.path.endswith("/branches"):
                return httpx.Response(200, json=[{"name":"main"},{"name":"archive/april-legacy"}])
            if request.url.path.endswith("/actions/runs"):
                if "head_sha" in request.url.params:
                    self.assertEqual(request.url.params["head_sha"], SHA)
                else:
                    self.assertEqual(request.url.params["branch"],"main")
                return httpx.Response(200,json={"workflow_runs":[{"id":123,"head_sha":SHA,
                    "name":"Offline tests","status":"completed","conclusion":"success"}]})
            return httpx.Response(200,json={"default_branch":"main","private":False})
        result = await read_repository({"repository":"april","path":"","ref":""},
                                       httpx.MockTransport(handler))
        self.assertEqual(requested[:2], ["/repos/Demonhari/april/commits", "/repos/Demonhari/april/contents"])
        self.assertEqual(requested.count("/repos/Demonhari/april/actions/runs"),2)
        self.assertEqual(result["default_branch"],"main")
        self.assertEqual(result["branches"],["main","archive/april-legacy"])
        self.assertEqual(result["head_workflows"][0]["conclusion"],"success")
        self.assertEqual(result["recent_workflows"][0]["sha"],SHA)
        self.assertEqual(result["access"],"read_only")
        self.assertEqual(result["recent_commits"][0]["date"],"2026-12-03T12:42:00Z")
        self.assertEqual(result["commit"], SHA)
        self.assertEqual(result["entries"][0]["name"], "README.md")
        self.assertEqual(result["recent_commits"][0]["message"], "New commit")

    async def test_read_pinned_text_file(self):
        def handler(request):
            self.assertEqual(request.url.path, "/repos/Demonhari/april/contents/README.md")
            self.assertEqual(request.url.params["ref"], SHA)
            return httpx.Response(200, json={"type":"file", "encoding":"base64",
                "content":base64.b64encode(b"# APRIL").decode()})
        result = await read_repository({"repository":"Demonhari/april","path":"README.md","ref":SHA},
                                       httpx.MockTransport(handler))
        self.assertEqual(result["content"], "# APRIL")
        self.assertIn(SHA, result["url"])

    async def test_invalid_paths_never_make_a_request(self):
        for repo,path,ref in [("https://example.com","",""), ("april","../../secret",""),
                              ("april",".env",""), ("april","key.pem",""),
                              ("april","README.md","../main")]:
            with self.subTest(repo=repo,path=path,ref=ref), self.assertRaises(GitHubReadError):
                await read_repository({"repository":repo,"path":path,"ref":ref},
                    httpx.MockTransport(lambda _: self.fail("network request")))

    async def test_no_private_auth_or_unknown_tools(self):
        transport = httpx.MockTransport(lambda _: httpx.Response(404))
        with self.assertRaisesRegex(GitHubReadError,"Private repositories"):
            await read_repository({"repository":"owner/private","path":"","ref":""}, transport)
        self.assertIn("error", await execute_github({"name":"shell","arguments":"{}"}))

def sse(*events):
    return httpx.Response(200, headers={"content-type":"text/event-stream"},
        content="".join("data: "+json.dumps(e)+"\n\n" for e in events).encode())

class ToolChatTests(unittest.IsolatedAsyncioTestCase):
    async def test_normal_chat_does_not_execute_tools(self):
        def handler(request):
            payload = json.loads(request.content)
            self.assertEqual(payload["tools"][0]["type"], "namespace")
            self.assertEqual(payload["tools"][0]["name"], "github")
            self.assertFalse(payload["store"])
            self.assertTrue(payload["stream"])
            return sse({"type":"response.output_text.delta","delta":"Hello"},
                       {"type":"response.completed"})
        async def execute(call):
            self.fail("Unexpected tool call")
        parts = []
        await chat_with_tools(FakeAccount(),"model",[{"role":"user","content":"Hi"}],
                              parts.append,httpx.MockTransport(handler),execute)
        self.assertEqual(parts,["Hello"])

    async def test_repository_call_then_streamed_answer(self):
        call = {"type":"function_call", "id":"fc_test", "call_id":"call_test",
                "name":"read_repository","namespace":"github",
                "arguments":json.dumps({"repository":"april","path":"","ref":""})}
        reasoning = {"type":"reasoning", "id":"rs_test", "summary":[],
                     "encrypted_content":"encrypted-test"}
        requests = []
        def handler(request):
            payload = json.loads(request.content)
            requests.append(payload)
            self.assertEqual(request.headers["Authorization"], "Bearer fake-plan-token")
            self.assertFalse(payload["store"])
            self.assertTrue(payload["stream"])
            self.assertNotIn("previous_response_id", payload)
            if len(requests) == 1:
                self.assertIn("Demonhari/april",payload["input"][0]["content"])
                return sse({"type":"response.output_item.done","item":reasoning},
                           {"type":"response.output_item.done","item":call},
                           {"type":"response.completed","response":{"output":[reasoning,call]}})
            self.assertIn(reasoning,payload["input"])
            self.assertIn(call,payload["input"])
            self.assertEqual(payload["input"][-1]["call_id"],"call_test")
            self.assertIn("README.md",payload["input"][-1]["output"])
            return sse({"type":"response.output_text.delta","delta":"APRIL has a README.md."},
                       {"type":"response.completed"})
        async def execute(item):
            self.assertEqual(item,call)
            return {"entries":[{"name":"README.md"}]}
        parts, activity = [], []
        await chat_with_tools(FakeAccount(),"model",
                              [{"role":"user","content":"inspect the repository we discussed"}],
                              parts.append,httpx.MockTransport(handler),execute,activity.append)
        self.assertEqual(parts,["APRIL has a README.md."])
        self.assertEqual(len(requests),2)
        self.assertIn("Reading GitHub repository…",activity)

    async def test_tool_limit_and_duplicate_id(self):
        call = {"type":"function_call","call_id":"duplicate","name":"read_repository",
                "arguments":"{}"}
        transport = httpx.MockTransport(lambda _: sse(
            {"type":"response.output_item.done","item":call},{"type":"response.completed"}))
        async def execute(item):
            return {"error":"test"}
        with self.assertRaisesRegex(ChatError,"invalid tool call ID"):
            await chat_with_tools(FakeAccount(),"model",[],lambda _:None,transport,execute)


class ExplicitRepositoryTests(unittest.IsolatedAsyncioTestCase):
    async def test_exact_reported_request_fetches_evidence_before_inference(self):
        calls = []
        requests = []
        async def execute(item):
            args = json.loads(item["arguments"])
            calls.append(args)
            if args["path"] == "":
                return {"repository":"Demonhari/april","commit":SHA,
                        "url":"https://github.com/Demonhari/april/tree/"+SHA,
                        "commit_url":"https://github.com/Demonhari/april/commit/"+SHA,
                        "entries":[{"name":"README.md","type":"file"}],
                        "recent_commits":[{"message":"Current implementation"}]}
            self.assertEqual(args["ref"],SHA)
            return {"commit":SHA,"content":"APRIL is a minimal desktop chat app.",
                    "url":"https://github.com/Demonhari/april/blob/"+SHA+"/README.md"}
        def handler(request):
            requests.append(json.loads(request.content))
            self.assertEqual(len(calls),2)
            payload = requests[-1]
            github = next(tool for tool in payload["tools"] if tool.get("name") == "github")
            self.assertIn("read_file_lines", {tool["name"] for tool in github["tools"]})
            self.assertIn("search_repository", {tool["name"] for tool in github["tools"]})
            self.assertIn("reasoning.encrypted_content", payload["include"])
            self.assertFalse(payload["store"])
            self.assertTrue(payload["stream"])
            self.assertEqual(payload["input"][-1]["role"],"user")
            self.assertIn("APRIL is a minimal desktop chat app.",payload["input"][-1]["content"])
            self.assertIn("hey can you look in to april repo",payload["input"][-1]["content"])
            self.assertIn(SHA,payload["input"][-1]["content"])
            return sse({"type":"response.output_text.delta","delta":"I inspected the current APRIL implementation."},
                       {"type":"response.completed"})
        prompt = [{"role":"user","content":"hey can you look in to april repo"}]
        parts, activity = [], []
        await chat_with_tools(FakeAccount(),"model",prompt,parts.append,
                              httpx.MockTransport(handler),execute,activity.append)
        self.assertEqual(prompt,[{"role":"user","content":"hey can you look in to april repo"}])
        self.assertEqual(len(requests),1)
        self.assertEqual(calls[0],{"repository":"Demonhari/april","path":"","ref":""})
        self.assertIn("Reading GitHub repository…",activity)
        self.assertIn("Sources checked:", "".join(parts))
        self.assertIn("[Repository]", "".join(parts))
        self.assertIn(SHA[:12], "".join(parts))

    async def test_unavailable_repository_does_not_invent_inspection(self):
        async def execute(item):
            return {"error":"GitHub public access is rate-limited or unavailable."}
        with self.assertRaisesRegex(ChatError,"Unable to inspect Demonhari/april"):
            await chat_with_tools(FakeAccount(),"model",
                [{"role":"user","content":"look into april repo"}],lambda _:self.fail("unexpected answer"),
                httpx.MockTransport(lambda _:self.fail("unexpected inference")),execute)

    def test_narrow_detection(self):
        cases = {
            "hey can you look in to april repo": "Demonhari/april",
            "review APRIL's Git repository": "Demonhari/april",
            "inspect https://github.com/Demonhari/april": "Demonhari/april",
            "check owner/project repo": "owner/project",
            "look at April weather": None,
            "don't look into april repo": None,
            "what is a repository?": None,
            "hi APRIL": None,
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(requested_repository([{"role":"user","content":text}]),expected)


    async def test_review_reads_real_source_files_at_pinned_commit(self):
        calls = []
        async def execute(item):
            args = json.loads(item["arguments"])
            calls.append(args)
            if not args["path"]:
                return {"commit":SHA, "entries":[{"name":name,"type":"file"} for name in
                        ("README.md","app.py","chat.py","github_read.py","april.html","requirements.txt",".env")]}
            self.assertEqual(args["ref"],SHA)
            if args["path"] == "chat.py":
                return {"error":"unavailable"}
            return {"commit":SHA,"url":"https://github.com/Demonhari/april/blob/"+SHA+"/"+args["path"],
                    "content":"source"*3000}
        result = await repository_context("Demonhari/april",execute)
        self.assertEqual(len(calls),6)
        self.assertEqual([a["path"] for a in calls[1:]],["README.md","app.py","chat.py","github_read.py","april.html"])
        self.assertEqual(result["unavailable"],["chat.py"])
        self.assertTrue(all(len(row["content"]) == 14000 and row["truncated"] for row in result["files"]))


class OverviewTests(unittest.TestCase):
    def test_overview_matches_broad_requests_only(self):
        for text in ("hey can you look into april repo.", "review APRIL's Git repository",
                     "inspect https://github.com/Demonhari/april"):
            self.assertTrue(is_overview_request(text),text)
        for text in ("inspect april repo for streaming bugs", "hi April", "check april repo and fix it"):
            self.assertFalse(is_overview_request(text),text)

    def test_real_status_and_unknown_status(self):
        base = "https://github.com/Demonhari/april"
        root = {"commit":SHA,"url":base+"/tree/"+SHA,"commit_url":base+"/commit/"+SHA,
                "default_branch":"main","branches":["main","archive/april-legacy"],
                "recent_commits":[{"sha":SHA,"url":base+"/commit/"+SHA,"message":"Fix | render","date":"2026-12-03T12:42:00Z"}],
                "head_workflows":[{"name":"Offline tests","status":"completed","conclusion":"success","url":base+"/actions/runs/123"}],
                "recent_workflows":[{"status":"completed","conclusion":"success"},{"status":"in_progress","conclusion":None}],
                "workflow_branch":"main"}
        prefix,suffix=repository_overview("Demonhari/april",root)
        self.assertIn("Current repository status",prefix)
        self.assertIn("Fix \\| render",prefix)
        self.assertIn("Public · Read-only",prefix)
        self.assertIn("archive/april",suffix.replace("\\",""))
        self.assertIn("1 of the 2 most recent",suffix)
        self.assertIn("Success",suffix)
        root["head_workflows"]=None
        root["branches"]=None
        root["recent_workflows"]=None
        prefix,suffix=repository_overview("Demonhari/april",root)
        self.assertIn("Unavailable",prefix)
        self.assertIn("Branch listing is unavailable",suffix)
        self.assertNotIn("Success",suffix)
