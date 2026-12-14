"""Verify provider deliveries before resolving a configured read-only job."""
import hashlib
import hmac
import json
import re

MAX_BYTES = 512 * 1024


class EventError(ValueError):
    pass


def validate_source(source):
    if not isinstance(source, dict):
        raise EventError("Choose a scoped GitHub or Slack event.")
    if source.get("provider") == "github" and set(source) in ({"provider", "repository", "event"}, {"provider", "repository", "event", "review"}):
        if "review" in source and (source["review"] is not True or source["event"] != "pull_request"):
            raise EventError("Review triggers require pull_request events.")
        if (source["event"] in ("pull_request", "push", "issues")
                and isinstance(source["repository"], str)
                and re.fullmatch(r"[A-Za-z0-9_-]{1,100}/[A-Za-z0-9_.-]{1,100}", source["repository"])):
            return
    if source.get("provider") == "slack" and set(source) == {"provider", "team", "channel", "app"}:
        if all(isinstance(source[k], str) and re.fullmatch(prefix + "[A-Z0-9]{5,30}", source[k])
               for k, prefix in (("team", "T"), ("channel", "[CG]"), ("app", "A"))):
            return
    raise EventError("Configure an exact GitHub repository and event or Slack team, channel and app.")


def verify_event(trigger, headers, raw, now):
    source = trigger["source"]
    github = source["provider"] == "github"
    if not isinstance(raw, bytes) or not 0 < len(raw) <= MAX_BYTES:
        raise EventError("A bounded original request body is required.")
    if github:
        signed, prefix, header = raw, "sha256=", "X-Hub-Signature-256"
    else:
        stamp = headers.get("X-Slack-Request-Timestamp", "")
        if not re.fullmatch(r"[0-9]{1,12}", stamp) or abs(now - int(stamp)) > 300:
            raise EventError("Slack event timestamp expired.")
        signed, prefix, header = b"v0:" + stamp.encode() + b":" + raw, "v0=", "X-Slack-Signature"
    expected = prefix + hmac.new(trigger["token"].encode(), signed, "sha256").hexdigest()
    actual = headers.get(header, "")
    if not isinstance(actual, str) or not actual.isascii() or not hmac.compare_digest(expected, actual):
        raise EventError("Event signature verification failed.")
    try:
        body = json.loads(raw.decode("utf-8"))
    except (ValueError, RecursionError):
        raise EventError("Invalid JSON delivery.") from None
    if not isinstance(body, dict):
        raise EventError("Invalid delivery.")
    if github:
        repository = body.get("repository")
        event = headers.get("X-GitHub-Event")
        if not isinstance(repository, dict) or repository.get("full_name") != source["repository"]:
            raise EventError("Unexpected event repository.")
        if event == "ping" and isinstance(body.get("zen"), str):
            return {"ok": True}
        # The event header alone is not signed. Require the corresponding
        # event structure in the signed bytes and deduplicate by body digest.
        if event != source["event"]:
            return {"ignored": True}
        if event == "push":
            if not isinstance(body.get("ref"), str) or not body["ref"].startswith("refs/heads/") or body.get("deleted") is not False:
                return {"ignored": True}
        else:
            item = body.get("pull_request" if event == "pull_request" else "issue")
            if (not isinstance(item, dict) or type(item.get("number")) is not int
                    or body.get("action") not in ("opened", "reopened", "synchronize", "closed")):
                return {"ignored": True}
            if source.get("review"):
                number = item["number"]
                head = item.get("head")
                sha = head.get("sha") if isinstance(head, dict) else None
                if (item.get("draft") is not False or item.get("state") != "open"
                        or not 1 <= number < 10**9 or body["action"] == "closed"
                        or not isinstance(sha, str) or not re.fullmatch("[0-9a-f]{40}", sha)):
                    return {"ignored": True}
                target = {"repository":source["repository"], "number":number, "head_sha":sha}
                digest = hashlib.sha256(json.dumps(target, sort_keys=True).encode()).hexdigest()
                return {"event_id":digest[:48], "target":target}
        data = raw
    else:
        if body.get("type") == "url_verification":
            challenge = body.get("challenge")
            if not isinstance(challenge, str) or not 1 <= len(challenge) <= 512:
                raise EventError("Invalid Slack challenge.")
            return {"challenge": challenge}
        if body.get("team_id") != source["team"] or body.get("api_app_id") != source["app"]:
            raise EventError("Unexpected Slack app or team.")
        event, ident = body.get("event"), body.get("event_id")
        if (body.get("type") != "event_callback" or not isinstance(event, dict)
                or event.get("type") != "message" or event.get("channel") != source["channel"]
                or event.get("subtype") or event.get("bot_id") or not event.get("user")):
            return {"ignored": True}
        if not isinstance(ident, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{4,128}", ident):
            raise EventError("Invalid Slack event identifier.")
        data = ident.encode()
    return {"event_id": hashlib.sha256(data).hexdigest()[:48]}
