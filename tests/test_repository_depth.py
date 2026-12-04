import base64
import json
import unittest
from unittest.mock import AsyncMock, patch

import httpx

from github_read import (GitHubReadError, read_file_lines, list_repository_tree,
                         search_repository, repository_context)
from connections import dispatch_many


HEAD = "a" * 40


def source(body):
    return {"type": "file", "encoding": "base64", "content": base64.b64encode(body.encode()).decode()}


class RepositoryDepthTests(unittest.IsolatedAsyncioTestCase):
    async def test_line_read_reaches_beyond_old_excerpt_and_keeps_commit(self):
        body = "\n".join("line %d %s" % (n, "x" * 100) for n in range(1, 701))
        def handler(request):
            self.assertEqual(request.method, "GET")
            self.assertEqual(request.url.host, "api.github.com")
            self.assertEqual(request.headers["Authorization"], "Bearer scoped")
            self.assertEqual(request.url.params["ref"], HEAD)
            return httpx.Response(200, json=source(body))
        result = await read_file_lines({"repository": "owner/repo", "path": "src/main.py", "ref": HEAD,
                                       "start": 600, "end": 620}, httpx.MockTransport(handler), "scoped")
        self.assertTrue(result["content"].startswith("line 600 "))
        self.assertEqual(result["total_lines"], 700)
        self.assertEqual(result["next_start"], 621)
        self.assertEqual(result["commit"], HEAD)

    async def test_line_range_and_sensitive_paths_fail_before_network(self):
        for path, start, end in ((".env", 1, 10), ("../private", 1, 10), ("app.py", 0, 10),
                                 ("app.py", 1, 301), ("app.py", True, 3)):
            with self.subTest(path=path, start=start), self.assertRaises(GitHubReadError):
                await read_file_lines({"repository": "owner/repo", "path": path, "ref": HEAD,
                                       "start": start, "end": end}, httpx.MockTransport(lambda _: self.fail("network")))

    async def test_tree_and_search_are_pinned_and_do_not_read_secret_files(self):
        requests = []
        def handler(request):
            self.assertEqual(request.url.params["ref"], HEAD)
            requests.append(request.url.path)
            path = request.url.path.split("/contents", 1)[1]
            if path == "":
                return httpx.Response(200, json=[{"name": "src", "type": "dir"},
                                                {"name": ".env", "type": "file"},
                                                {"name": "node_modules", "type": "dir"}])
            if path == "/src":
                return httpx.Response(200, json=[{"name": "audio.py", "type": "file"},
                                                {"name": "unrelated.py", "type": "file"}])
            return httpx.Response(200, json=source("first\nvoice_handshake = True\n" if path.endswith("audio.py") else "unrelated = 1\n"))
        transport = httpx.MockTransport(handler)
        tree = await list_repository_tree({"repository": "owner/repo", "path": "", "ref": HEAD}, transport)
        self.assertEqual([r["path"] for r in tree["entries"]], ["src", "src/audio.py", "src/unrelated.py"])
        result = await search_repository({"repository": "owner/repo", "path": "", "ref": HEAD,
                                          "query": "voice_handshake"}, transport)
        self.assertEqual(result["matches"][0]["line"], 2)
        self.assertEqual(result["matches"][0]["path"], "src/audio.py")
        self.assertEqual(len(result["scanned_files"]), 2)
        self.assertFalse(result["truncated"])
        self.assertFalse(any(".env" in p or "node_modules" in p for p in requests))

    async def test_nested_discovery_fetches_relevant_source(self):
        observed = []
        async def execute(call):
            args = json.loads(call["arguments"])
            observed.append(args)
            path = args["path"]
            if not path:
                return {"commit": HEAD, "entries": [{"name": "README.md", "type": "file"}, {"name": "backend", "type": "dir"}]}
            self.assertEqual(args["ref"], HEAD)
            if path == "backend":
                return {"commit": HEAD, "entries": [{"name": "voice.py", "type": "file"}]}
            return {"commit": HEAD, "content": "verified source", "url": "https://github.com/owner/repo/blob/" + HEAD + "/" + path}
        result = await repository_context("owner/repo", execute, query="diagnose voice")
        self.assertIn("backend/voice.py", [r["path"] for r in result["files"]])
        self.assertIn("backend/voice.py", result["discovered_paths"])

    async def test_new_github_tool_uses_only_selected_github_credential(self):
        call = {"name": "github.read_file_lines", "arguments": "{}"}
        supplier = AsyncMock(return_value="scoped")
        with patch("github_read.execute_github", new=AsyncMock(return_value={"commit": HEAD})) as execute:
            await dispatch_many(call, ("gmail",), supplier)
            supplier.assert_not_awaited()
            execute.assert_awaited_with(call)
            await dispatch_many(call, ("gmail", "github"), supplier)
            supplier.assert_awaited_once_with("github")
            execute.assert_awaited_with(call, token="scoped")
