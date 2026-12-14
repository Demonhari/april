"""Reusable worker recipes, scoped to the authenticated owner. Recipes cannot start jobs."""
import json
import re

from remote_coding import validate_target, ProposalError


def validate(recipe):
    value=validate_target(recipe)
    project=value.get("project")
    if not project or project["previous"] or project["track_branch"]:
        raise ProposalError("Choose a pinned project and leave the continuation job blank.")
    return value


def update(worker,owner,method,payload,error):
    account=worker.account(owner)
    if not account.get("allow_isolated_checks") or not account["providers"].get("github"):
        raise error("This worker does not allow project checks.",403)
    db=worker.db
    with worker.lock,db:
        db.execute("""CREATE TABLE IF NOT EXISTS hosted_environments(
            owner TEXT,name TEXT,config TEXT,PRIMARY KEY(owner,name))""")
        if method=="POST":
            if (not isinstance(payload,dict) or set(payload)!={"name","code"} or
                    not isinstance(payload["name"],str) or not re.fullmatch(r"[\w .-]{1,60}",payload["name"])
                    or not payload["name"].strip()):
                raise error("Use a short environment name and reviewed configuration.")
            name=payload["name"]
            if payload["code"] is None:
                db.execute("DELETE FROM hosted_environments WHERE owner=? AND name=?",(owner,name))
            else:
                try:
                    code=validate(payload["code"])
                except (ValueError,TypeError,KeyError):
                    raise error("Review the pinned project scope and check.") from None
                body=json.dumps(code,ensure_ascii=False)
                if len(body.encode())>18500:
                    raise error("Reduce the setup to 18 KB.")
                if db.execute("SELECT count(*) FROM hosted_environments WHERE owner=?",(owner,)).fetchone()[0]>=30:
                    raise error("Remove an old setup before adding another.",409)
                if db.execute("INSERT OR IGNORE INTO hosted_environments VALUES(?,?,?)",(owner,name,body)).rowcount!=1:
                    raise error("Use a new setup name. Existing configurations are immutable.",409)
        elif method!="GET":
            raise error("Unsupported environment action.")
        rows=db.execute("SELECT name,config FROM hosted_environments WHERE owner=? ORDER BY name",(owner,))
        return {"setups":[{"name":name,"code":json.loads(data)} for name,data in rows]}
