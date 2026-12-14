"""Read-only GitHub pull request desk. A separate native action queue owns writes."""
import asyncio
import json
import re
import httpx

from chat import ChatError
from coding_lifecycle import repository_target
from work_engine import _redact_text


def annotate(patch):
    lines = []
    new = None
    for text in patch.splitlines()[:1800]:
        match = re.match(r"^@@ -\d+(?:,\d+)? \+(\d+)", text)
        if match:
            new = int(match[1])
        line = {"text": text[:1800]}
        if new is not None and text.startswith((" ", "+")):
            line["line"] = new
            new += 1
            if text.startswith("+"):
                if re.match(r"^\+\s*(?:<{7}|={7}|>{7})", text):
                    line["finding"] = "Possible unresolved merge marker"
                elif re.search(r"\b(?:it|describe|test)\.only\(|\b(?:debugger;|breakpoint\(\))", text):
                    line["finding"] = "Check for focused tests or a leftover breakpoint"
                elif text.endswith((" ", "\t")):
                    line["finding"] = "Trailing whitespace"
        lines.append(line)
    return lines


async def fetch(repository, number, inbox, token, transport=None):
    if inbox not in ("open", "authored", "assigned") or type(number) is not int or not 0 <= number < 10**9:
        raise ChatError("Choose a pull request or inbox.")
    if number or inbox == "open":
        repository, _ = repository_target(repository,"main")
    async with httpx.AsyncClient(headers={"Authorization":"Bearer "+token,"Accept":"application/vnd.github+json"},
                               transport=transport,trust_env=False,follow_redirects=False,timeout=25) as client:
        async def get(path):
            async with client.stream("GET", "https://api.github.com"+path) as res:
                if res.status_code != 200:
                    raise ChatError("GitHub could not read this view. Check pull request and check run access.")
                raw = bytearray()
                async for part in res.aiter_bytes():
                    if len(raw)+len(part)>3_000_000:
                        raise ChatError("This GitHub view is too large. Open it on GitHub.")
                    raw.extend(part)
                return json.loads(raw)
        def safe(text, limit=500):
            return _redact_text(str(text or ""), (token,))[:limit]
        def card(r):
            return {"number":r["number"],"title":safe(r["title"]),"repository":r.get("repository_url","").split("/repos/")[-1]
                    or r.get("base",{}).get("repo",{}).get("full_name",repository),
                    "author":safe(r["user"]["login"]),"draft":bool(r.get("draft"))}
        try:
            if inbox != "open" and not number:
                role = "author" if inbox=="authored" else "review-requested"
                result = await get("/search/issues?q=is:pr+is:open+"+role+":@me&per_page=50")
                return {"items":[card(row) for row in result["items"]]}
            root = "/repos/"+repository
            pulls = await get(root+"/pulls?state=open&per_page=50")
            if not number:
                return {"items":[card(row) for row in pulls]}
            target = root+"/pulls/"+str(number)
            pr = await get(target)
            head = pr["head"]["sha"]
            if not re.fullmatch("[a-f0-9]{40}",head):
                raise ValueError()
            files, comments, checks = await asyncio.gather(get(target+"/files?per_page=50"),
                get(target+"/comments?per_page=100"),get(root+"/commits/"+head+"/check-runs?per_page=50"),
                return_exceptions=True)
            latest = await get(target)
            if latest["head"]["sha"] != head or latest["base"]["sha"] != pr["base"]["sha"]:
                raise ChatError("This pull request changed. Reload it.")
            if not isinstance(files,list):
                raise ChatError("Could not load this diff. Try opening the pull request on GitHub.")
            linked = [card(r) for r in pulls if r["number"] != number and
                      (r["head"]["label"] == pr["base"]["label"] or r["base"]["label"] == pr["head"]["label"])]
            diffs = []
            budget = 240000
            for item in files:
                raw = safe(item.get("patch"), min(budget,48000))
                budget -= len(raw)
                diffs.append({"path":safe(item["filename"],300), "rows":annotate(raw),
                              "partial":not raw or len(raw)!=len(item["patch"]) or len(raw.splitlines())>1800})
            return {**card(pr),"state":latest.get("state"),"head":head,"base":pr["base"]["ref"],"files":diffs,"related":linked,
                    "checks":[safe(c["name"])+" · "+str(c.get("conclusion") or c["status"]) for c in checks["check_runs"]]
                    if isinstance(checks,dict) else ["Check runs unavailable"],
                    "comments":[{"path":safe(c["path"]),"line":c.get("line"),"body":safe(c["body"],1800),
                                 "author":safe(c["user"]["login"])} for c in comments] if isinstance(comments,list) else None}
        except (ValueError, KeyError, TypeError, httpx.HTTPError):
            raise ChatError("GitHub returned incomplete review data.") from None
