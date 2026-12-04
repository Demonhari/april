"""Registered provider OAuth clients with native loopback and Keychain-only tokens.

No app registration is invented. Public clients use S256 PKCE. Notion's
confidential-client secret is selected locally and never crosses the WebView.
"""
import base64
import hashlib
import hmac
import json
import math
import re
import secrets
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx

READ_SCOPES = {
    "slack": ["search:read", "channels:read", "channels:history", "groups:read", "groups:history", "im:read", "im:history", "mpim:read", "mpim:history"],
    "dropbox": ["account_info.read", "files.metadata.read", "files.content.read"],
    "microsoft": ["offline_access", "https://graph.microsoft.com/User.Read", "https://graph.microsoft.com/Mail.Read", "https://graph.microsoft.com/Calendars.Read", "https://graph.microsoft.com/Files.Read"],
    "notion": [],
}
WRITE_SCOPES = {"slack": ["chat:write"], "dropbox": ["files.content.write"],
    "microsoft": ["https://graph.microsoft.com/Mail.Send", "https://graph.microsoft.com/Calendars.ReadWrite"], "notion": []}
_locks = {}
_locks_guard = threading.Lock()


class ProviderOAuthError(ValueError):
    pass


def config(provider, value):
    if provider not in READ_SCOPES or not isinstance(value, dict) or set(value) - {"provider", "client_id", "client_secret", "tenant", "callback_port"}:
        raise ProviderOAuthError("Choose a registered provider OAuth client configuration.")
    if value.get("provider", provider) != provider:
        raise ProviderOAuthError("This client configuration belongs to another provider.")
    ident = value.get("client_id")
    if not isinstance(ident, str) or not re.fullmatch(r"[A-Za-z0-9._-]{3,200}", ident):
        raise ProviderOAuthError("A registered client ID is required.")
    port = value.get("callback_port", 0)
    if type(port) is not int or port != 0 and not 1024 <= port <= 65535:
        raise ProviderOAuthError("Choose a callback port above 1023, or zero for an assigned port.")
    tenant = value.get("tenant", "common")
    if provider == "microsoft" and (not isinstance(tenant,str) or not re.fullmatch(r"common|organizations|consumers|[0-9a-fA-F-]{36}", tenant)):
        raise ProviderOAuthError("Choose a Microsoft tenant ID or a supported public tenant selector.")
    result = {"provider": provider, "client_id": ident, "callback_port": port}
    if provider == "microsoft": result["tenant"] = tenant
    if provider == "notion":
        secret = value.get("client_secret")
        if not isinstance(secret, str) or not 8 <= len(secret) <= 4096 or any(ord(c) < 33 or ord(c) > 126 for c in secret):
            raise ProviderOAuthError("Notion requires its registered OAuth client secret in the native-selected configuration.")
        result["client_secret"] = secret
    elif value.get("client_secret"):
        raise ProviderOAuthError("Use a public desktop client; do not supply a client secret for this provider.")
    return result


def endpoints(cfg):
    provider = cfg["provider"]
    return {
        "slack": ("https://slack.com/oauth/v2/authorize", "https://slack.com/api/oauth.v2.access"),
        "dropbox": ("https://www.dropbox.com/oauth2/authorize", "https://api.dropboxapi.com/oauth2/token"),
        "notion": ("https://api.notion.com/v1/oauth/authorize", "https://api.notion.com/v1/oauth/token"),
        "microsoft": ("https://login.microsoftonline.com/" + cfg.get("tenant", "common") + "/oauth2/v2.0/authorize",
                      "https://login.microsoftonline.com/" + cfg.get("tenant", "common") + "/oauth2/v2.0/token"),
    }[provider]


def authorization(cfg, redirect, allow_write=False):
    verifier = secrets.token_urlsafe(48)
    state = secrets.token_urlsafe(32)
    provider = cfg["provider"]
    scopes = READ_SCOPES[provider] + (WRITE_SCOPES[provider] if allow_write else [])
    fields = {"client_id": cfg["client_id"], "redirect_uri": redirect, "response_type": "code", "state": state}
    if provider != "notion":
        fields.update(code_challenge=base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode(), code_challenge_method="S256")
    if provider == "slack": fields["user_scope"] = ",".join(scopes)
    elif scopes: fields["scope"] = " ".join(scopes)
    if provider == "dropbox": fields["token_access_type"] = "offline"
    if provider == "notion": fields["owner"] = "user"
    return {"url": endpoints(cfg)[0] + "?" + urlencode(fields), "state": state, "verifier": verifier, "scopes": scopes}


def _opaque(value):
    if not isinstance(value, str) or not 1 <= len(value) <= 20000 or any(ord(c) < 33 or ord(c) > 126 for c in value):
        raise ProviderOAuthError("Provider returned invalid authorization data.")
    return value


def exchange(cfg, fields, *, previous=None, transport=None):
    provider = cfg["provider"]
    token_url = endpoints(cfg)[1]
    body = {"client_id": cfg["client_id"], **fields}
    headers = {"Accept": "application/json"}
    kwargs = {"data": body}
    if provider == "notion":
        body.pop("client_id", None)
        kwargs = {"json": body, "auth": httpx.BasicAuth(cfg["client_id"], cfg["client_secret"])}
    try:
        with httpx.Client(transport=transport, timeout=25, trust_env=False, follow_redirects=False) as client:
            with client.stream("POST", token_url, headers=headers, **kwargs) as response:
                if response.status_code != 200: raise ProviderOAuthError("Provider authorization failed. Check the registered app and reconnect.")
                raw = bytearray()
                for chunk in response.iter_bytes():
                    raw.extend(chunk)
                    if len(raw) > 65536: raise ProviderOAuthError("Provider authorization response exceeded its limit.")
        data = json.loads(raw)
        if not isinstance(data, dict) or data.get("error") or data.get("ok") is False:
            raise ProviderOAuthError("Provider authorization was rejected. Check app registration and scopes.")
        if provider == "slack" and isinstance(data.get("authed_user"), dict): data = data["authed_user"]
        token = _opaque(data.get("access_token"))
        refresh = data.get("refresh_token") or (previous or {}).get("refresh_token")
        if refresh is not None: refresh = _opaque(refresh)
        expires = data.get("expires_in")
        if expires is not None and (type(expires) not in (int, float) or not math.isfinite(expires) or not 0 < expires <= 366 * 86400):
            raise ProviderOAuthError("Provider returned an invalid expiry.")
        return {"access_token": token, "refresh_token": refresh, "expires_at": time.time() + expires if expires else None,
                "granted_scopes": str(data.get("scope", ""))[:4000]}
    except (httpx.HTTPError, ValueError, UnicodeError) as error:
        if isinstance(error, ProviderOAuthError): raise
        raise ProviderOAuthError("Authorization outcome is uncertain. Reconnect; the exchange was not retried.") from None


def authorize(provider, configuration, approve, allow_write=False, *, transport=None, opener=None, cancelled=None):
    cfg = config(provider, configuration)
    result = {}
    cancel = cancelled or (lambda: False)
    flow = None
    class Server(HTTPServer):
        def get_request(self):
            connection, address = super().get_request(); connection.settimeout(3); return connection, address
        def handle_error(self, request, client_address): pass
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args): pass
        def do_GET(self):
            parsed = urlsplit(self.path)
            query = parse_qs(parsed.query, keep_blank_values=True)
            valid = (len(self.path) <= 12000 and self.headers.get("Host") == callback_host + ":" + str(self.server.server_port)
                     and parsed.path == "/oauth/callback" and not parsed.scheme and not parsed.netloc
                     and all(len(query.get(key, [])) == 1 for key in ("state",))
                     and all(len(query.get(key, [])) <= 1 for key in ("code", "error"))
                     and hmac.compare_digest(query.get("state", [""])[0], flow["state"]))
            self.send_response(200 if valid else 400); self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Cache-Control", "no-store"); self.send_header("Referrer-Policy", "no-referrer"); self.end_headers()
            if valid and not result: result.update(code=query.get("code", [None])[0], error=query.get("error", [None])[0])
            self.wfile.write(b"Return to APRIL." if valid else b"Invalid authorization callback.")
    callback_host = "localhost" if provider in {"slack", "microsoft"} else "127.0.0.1"
    with Server(("127.0.0.1", cfg["callback_port"]), Handler) as server:
        server.timeout = 0.3
        redirect = "http://" + callback_host + ":" + str(server.server_port) + "/oauth/callback"
        flow = authorization(cfg, redirect, allow_write)
        explanation = "Provider: " + provider + "\nRegistered client: " + cfg["client_id"] + "\nCallback: " + redirect + "\nScopes: " + ", ".join(flow["scopes"])
        if provider == "notion": explanation += "\nAccess is limited by your registered Notion integration and selected pages."
        if provider == "slack": explanation += "\nYour registered Slack app must have PKCE enabled for desktop user authorization."
        if approve("Connect registered provider app?", explanation) is not True or cancel(): return None
        if not (opener or webbrowser.open)(flow["url"]): raise ProviderOAuthError("Could not open the provider authorization page.")
        deadline = time.monotonic() + 180
        while not result and time.monotonic() < deadline and not cancel(): server.handle_request()
        if cancel() or not result or result.get("error") or not result.get("code"):
            raise ProviderOAuthError("Authorization was declined, cancelled or timed out.")
        fields = {"grant_type": "authorization_code", "code": _opaque(result["code"]), "redirect_uri": redirect}
        if provider != "notion": fields["code_verifier"] = flow["verifier"]
        grant = exchange(cfg, fields, transport=transport)
        if cancel(): raise ProviderOAuthError("The account changed during authorization. Connect again.")
        return {"provider_oauth": {"config": cfg, "grant": grant, "refresh_pending": False}, "token": grant["access_token"],
                "allow_reviewed_writes": allow_write is True, "auth_method": "provider_oauth"}


def token(connections, owner, provider, transport=None):
    with _locks_guard: lock = _locks.setdefault((id(connections.backend), owner, provider), threading.Lock())
    with lock:
        record = connections.get(owner, provider)
        oauth = record.get("provider_oauth") if record else None
        if not isinstance(oauth, dict) or oauth.get("refresh_pending"):
            raise ProviderOAuthError("Authorization needs reconnecting; an earlier renewal may be incomplete.")
        cfg = config(provider, oauth["config"])
        grant = oauth["grant"]
        if not grant.get("expires_at") or grant["expires_at"] > time.time() + 90:
            return _opaque(grant["access_token"])
        if not grant.get("refresh_token"): raise ProviderOAuthError("This provider session expired. Reconnect the registered app.")
        pending = {**record, "provider_oauth": {**oauth, "refresh_pending": True}}
        pending = connections.compare_set(owner, provider, record, pending)
        # Connections.set assigns a stable identity to records created by older
        # releases as well. Compare the stored version during renewal.
        renewed = exchange(cfg, {"grant_type": "refresh_token", "refresh_token": grant["refresh_token"]}, previous=grant, transport=transport)
        try:
            connections.compare_set(owner, provider, pending, {**pending, "token": renewed["access_token"],
                "provider_oauth": {"config": cfg, "grant": renewed, "refresh_pending": False}})
        except Exception:
            raise ProviderOAuthError("The connection changed during renewal. Reconnect if needed.") from None
        return renewed["access_token"]
