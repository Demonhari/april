"""One approved native workspace capture → one conditional GitHub commit."""
import base64
import json

import httpx

from git_changes import ChangeError, GitClient, SHA, _source_bytes

MUTATION = """mutation PublishWorkspace($input:CreateCommitOnBranchInput!) {
  createCommitOnBranch(input:$input) {
    commit { oid tree { oid } parents(first:2) { nodes { oid } } }
  }
}"""


def commit_input(proposal):
    if (proposal.get("source_capture") is not True or
            proposal.get("new_branch") != proposal["branch"] or
            not SHA.fullmatch(proposal["base_sha"])):
        raise ChangeError("Direct publication requires a reviewed local source capture.")
    additions, deletions = [], []
    total = 0
    for row in proposal["files"]:
        if row["operation"] == "delete":
            deletions.append({"path":row["path"]})
        elif (row["operation"] in {"create", "replace"} and
              row["mode"] == row.get("base_mode", "100644") == "100644"):
            raw = _source_bytes(row)
            total += len(raw)
            if total > 8*1024*1024:
                raise ChangeError("Use a review branch for direct changes larger than 8 MiB.")
            additions.append({"path":row["path"], "contents":base64.b64encode(raw).decode("ascii")})
        else:
            raise ChangeError("Use a review branch for executable files or permission changes.")
    if not (additions or deletions):
        raise ChangeError("No captured changes.")
    return {"branch":{"repositoryNameWithOwner":proposal["repository"],"branchName":proposal["branch"]},
            "expectedHeadOid":proposal["base_sha"],"message":{"headline":proposal["message"]},
            "fileChanges":{"additions":additions,"deletions":deletions}}


async def publish_direct(proposal, token, transport, validate_local):
    payload = {"query":MUTATION, "variables":{"input":commit_input(proposal)}}
    repo, branch, base = proposal["repository"], proposal["branch"], proposal["base_sha"]
    async with GitClient(repo, token, transport) as api:
        if await api.head(branch) != base or await api.tree(base) != proposal["tree"]:
            raise ChangeError("The branch moved. Review the new revision before publishing.")
        validate_local()
        # GitHub checks expectedHeadOid inside the mutation. A REST ref update
        # with force=false alone would not protect against a concurrent rewind.
        try:
            async with api.client.stream("POST","https://api.github.com/graphql",json=payload) as response:
                response.raise_for_status()
                data = bytearray()
                async for chunk in response.aiter_bytes():
                    data.extend(chunk)
                    if len(data)>65536:
                        raise ValueError()
            result = json.loads(data)
            if result.get("errors"):
                raise ChangeError("GitHub did not confirm the update. Check branch rules, permissions and the latest commit.")
            commit = result["data"]["createCommitOnBranch"]["commit"]
            sha, tree = commit["oid"], commit["tree"]["oid"]
            if (not SHA.fullmatch(sha) or not SHA.fullmatch(tree) or
                    commit["parents"]["nodes"] != [{"oid":base}]):
                raise ValueError()
        except (httpx.HTTPError, KeyError, ValueError, TypeError, AttributeError, RecursionError):
            raise ChangeError("Publication is uncertain. Check GitHub before preparing another update.") from None
    return {"repository":repo, "branch":branch, "base_branch":branch, "base_sha":base,
            "commit":sha, "tree":tree, "verified":True, "operation":"update_reviewed_branch",
            "tests_run":False, "url":f"https://github.com/{repo}/commit/{sha}"}
