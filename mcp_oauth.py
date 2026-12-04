"""MCP public-client OAuth with PKCE, pinned audiences and Keychain grants.

Implements the 2025-11-25 authorization profile for pre-registered public
clients. No confidential client secrets, dynamic registration, token forwarding,
automatic scope elevation, or automatic replay of MCP calls.

References: modelcontextprotocol.io/specification/2025-11-25/basic/authorization
and RFCs 8252 (native apps), 8414, 9728, 7636, 8707 and 9207.
"""
import base64
import hashlib
import hmac
from http.server import BaseHTTPRequestHandler, HTTPServer
import ipaddress
import json
import re
import secrets
import socket
import threading
import time
from urllib.parse import parse_qs, urlencode, urlsplit, unquote
import webbrowser

import httpx

from mcp_client import ExtensionError

SERVICE = "local.april.chat.extensions.oauth"
_LOCK = threading.RLock()
MAX_JSON = 65536


def public_url(value, *, resolve=False):
    if (not isinstance(value, str) or not 1 <= len(value) <= 2048
            or any(ord(c) <= 32 for c in value) or "\\" in value):
        raise ExtensionError("OAuth metadata must use ordinary public HTTPS URLs.")
    try:
        parsed = urlsplit(value)
        host = parsed.hostname or ""
        if (parsed.scheme != "https" or not host or parsed.username or parsed.password
                or parsed.query or parsed.fragment or "%" in host or parsed.port not in {None, 443}
                or host.lower() == "localhost" or host.lower().endswith((".localhost", ".local", ".internal"))):
            raise ValueError()
        decoded_path = unquote(parsed.path)
        if "\\" in decoded_path or any(part in {".",".."} for part in decoded_path.split("/")):
            raise ValueError()
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            address = None
        if address is not None and not address.is_global:
            raise ValueError()
        if resolve:
            answers = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
            if not answers or any(not ipaddress.ip_address(item[4][0]).is_global for item in answers):
                raise ValueError()
    except (ValueError, OSError):
        raise ExtensionError("OAuth uses public HTTPS endpoints on port 443; private network destinations are not allowed.") from None
    return value


def _origin(value):
    parsed = urlsplit(value)
    return parsed.scheme.lower(), parsed.hostname.lower(), parsed.port or 443


def _canonical(value):
    parsed = urlsplit(public_url(value))
    host = parsed.hostname.lower()
    if ":" in host:
        host = "["+host+"]"
    return "https://"+host+(parsed.path.rstrip("/") or "")


def _bounded_request(method, url, *, transport=None, data=None, payload=None):
    public_url(url, resolve=transport is None)
    try:
        with httpx.Client(timeout=25, follow_redirects=False, trust_env=False, transport=transport) as client:
            with client.stream(method, url, headers={"Accept":"application/json, text/event-stream" if payload else "application/json"}, data=data, json=payload) as response:
                chunks, total = [], 0
                for chunk in response.iter_bytes():
                    total += len(chunk)
                    if total > MAX_JSON:
                        raise ExtensionError("OAuth metadata or token response exceeded its size limit.")
                    chunks.append(chunk)
                return response.status_code, response.headers, b"".join(chunks)
    except httpx.HTTPError:
        raise ExtensionError("The OAuth service could not be reached. No request was automatically retried.") from None


def _object(body):
    try:
        data = json.loads(body, parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
        if not isinstance(data, dict):
            raise ValueError()
        return data
    except (ValueError, TypeError, UnicodeError, RecursionError):
        raise ExtensionError("OAuth metadata or token response was not a valid JSON object.") from None


def _scopes(value):
    if isinstance(value, list):
        if len(value) > 100 or any(not isinstance(item,str) for item in value):
            raise ExtensionError("OAuth scopes exceed the supported limit.")
        value = " ".join(value)
    if value is None:
        return ""
    if not isinstance(value,str) or len(value)>4000 or any(ord(c)<32 or ord(c)>126 or c in '\\"' for c in value):
        raise ExtensionError("OAuth scopes are invalid.")
    return " ".join(dict.fromkeys(value.split()))


def _check_cancelled(cancelled):
    if cancelled and cancelled():
        raise ExtensionError("Extension sign-in was cancelled.")


def discover(endpoint, approve, transport=None, cancelled=None):
    _check_cancelled(cancelled)
    def request(method, url, **kwargs):
        _check_cancelled(cancelled)
        result = _bounded_request(method, url, transport=transport, **kwargs)
        _check_cancelled(cancelled)
        return result
    endpoint = public_url(endpoint)
    parsed = urlsplit(endpoint)
    origin = "https://"+parsed.netloc
    # Initialize is a read-only protocol handshake and has no credentials.
    status, headers, _ = request("POST", endpoint,
        payload={"jsonrpc":"2.0","id":secrets.token_hex(16),"method":"initialize",
                 "params":{"protocolVersion":"2025-11-25","capabilities":{},"clientInfo":{"name":"april","version":"2.1"}}})
    challenge = headers.get("www-authenticate", "")[:8000] if status == 401 else ""
    metadata_match = re.search(r'\bresource_metadata\s*=\s*"([^"\\]+)"', challenge, re.I)
    scope_match = re.search(r'\bscope\s*=\s*"([^"\\]*)"', challenge, re.I)
    candidates = []
    if metadata_match:
        url = public_url(metadata_match[1])
        if _origin(url) != _origin(endpoint):
            raise ExtensionError("Protected resource metadata must be on the selected MCP server's origin.")
        candidates.append(url)
    else:
        if parsed.path.rstrip("/"):
            candidates.append(origin+"/.well-known/oauth-protected-resource"+parsed.path.rstrip("/"))
        candidates.append(origin+"/.well-known/oauth-protected-resource")
    resource = None
    for url in candidates:
        code, _, body = request("GET",url)
        if code in {404,405}:
            continue
        if code != 200:
            raise ExtensionError("The MCP server's protected resource metadata is unavailable.")
        resource = _object(body); break
    if resource is None:
        raise ExtensionError("This server publishes no supported OAuth protected resource metadata. Use its documented access-token connection instead.")
    audience = public_url(resource.get("resource"))
    endpoint_key, audience_key = _canonical(endpoint), _canonical(audience)
    if _origin(audience) != _origin(endpoint) or not (endpoint_key == audience_key or endpoint_key.startswith(audience_key+"/")):
        raise ExtensionError("OAuth resource metadata does not describe the selected MCP endpoint.")
    servers = resource.get("authorization_servers")
    if not isinstance(servers,list) or not 1<=len(servers)<=5:
        raise ExtensionError("The MCP resource did not identify a supported authorization server.")
    issuer = public_url(servers[0])
    if not approve("Connect this sign-in provider?", "MCP endpoint: "+endpoint+"\nResource: "+audience+"\nAuthorization issuer: "+issuer+"\nContinue only if this is the service you intended to connect."):
        raise ExtensionError("Extension sign-in was cancelled.")
    _check_cancelled(cancelled)
    part = urlsplit(issuer)
    authority = "https://"+part.netloc
    suffix = part.path.rstrip("/")
    candidates = [authority+"/.well-known/oauth-authorization-server"+suffix,
                  authority+"/.well-known/openid-configuration"+suffix]
    if suffix:
        candidates.append(issuer.rstrip("/")+"/.well-known/openid-configuration")
    metadata = None
    for url in candidates:
        code, _, body = request("GET",url)
        if code in {404,405}:
            continue
        if code != 200:
            raise ExtensionError("The OAuth issuer metadata is unavailable.")
        metadata = _object(body); break
    if metadata is None or metadata.get("issuer") != issuer:
        raise ExtensionError("OAuth issuer metadata did not match the advertised issuer.")
    pkce_methods = metadata.get("code_challenge_methods_supported", [])
    if not isinstance(pkce_methods,list) or "S256" not in pkce_methods:
        raise ExtensionError("This OAuth issuer does not advertise required S256 PKCE support.")
    response_types = metadata.get("response_types_supported", [])
    if not isinstance(response_types,list) or "code" not in response_types:
        raise ExtensionError("This issuer does not support the authorization-code flow.")
    grants = metadata.get("grant_types_supported", ["authorization_code","implicit"])
    if not isinstance(grants,list) or "authorization_code" not in grants:
        raise ExtensionError("This issuer does not support authorization-code grants.")
    methods = metadata.get("token_endpoint_auth_methods_supported", ["none"])
    if not isinstance(methods,list) or "none" not in methods:
        raise ExtensionError("This connection requires a pre-registered public OAuth client with token authentication method 'none'.")
    authorization = public_url(metadata.get("authorization_endpoint"))
    token = public_url(metadata.get("token_endpoint"))
    if _origin(authorization) != _origin(issuer) or _origin(token) != _origin(issuer):
        raise ExtensionError("This client requires authorization and token endpoints on the confirmed issuer origin.")
    return {"endpoint":endpoint,"resource":audience,"issuer":issuer,
            "authorization_endpoint":authorization,"token_endpoint":token,
            "scope":_scopes(scope_match[1] if scope_match else resource.get("scopes_supported")),
            "require_iss":metadata.get("authorization_response_iss_parameter_supported") is True}


def _opaque(value, name):
    if not isinstance(value,str) or not 1<=len(value)<=4096 or not value.isascii() or any(ord(c)<33 or ord(c)>126 for c in value):
        raise ExtensionError("OAuth returned an invalid "+name+".")
    return value


def _token_result(data, previous=None):
    if not isinstance(data.get("token_type"),str) or data["token_type"].lower() != "bearer":
        raise ExtensionError("The OAuth service did not issue a Bearer access token.")
    token = _opaque(data.get("access_token"),"access token")
    refresh = data.get("refresh_token") or (previous or {}).get("refresh_token")
    if refresh is not None:
        refresh = _opaque(refresh,"refresh token")
    expiry = data.get("expires_in")
    if expiry is not None and (type(expiry) not in {int,float} or not 0<expiry<=366*86400):
        raise ExtensionError("OAuth returned an invalid token lifetime.")
    return {"access_token":token,"refresh_token":refresh,
            "expires_at":time.time()+expiry if expiry is not None else None,
            "scope":_scopes(data.get("scope", (previous or {}).get("scope", "")))}


class OAuthFlow:
    def __init__(self, metadata, client_id, redirect_uri):
        self.metadata = dict(metadata)
        self.client_id = _opaque(client_id, "public client ID")
        self.redirect_uri = redirect_uri
        self.state, self.verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(64)
        self.deadline, self.consumed = time.monotonic()+300, False

    def authorization_url(self):
        challenge = base64.urlsafe_b64encode(hashlib.sha256(self.verifier.encode()).digest()).rstrip(b"=").decode()
        params = {"response_type":"code","client_id":self.client_id,"redirect_uri":self.redirect_uri,
                  "state":self.state,"code_challenge":challenge,"code_challenge_method":"S256","resource":self.metadata["resource"]}
        if self.metadata["scope"]:
            params["scope"] = self.metadata["scope"]
        return self.metadata["authorization_endpoint"]+"?"+urlencode(params)

    def valid_callback(self, query):
        return (not self.consumed and time.monotonic()<self.deadline and isinstance(query,dict)
                and all(isinstance(values,list) and len(values)==1 and isinstance(values[0],str) for values in query.values())
                and isinstance(query.get("state", [None])[0],str)
                and query.get("state", [""])[0].isascii()
                and hmac.compare_digest(query.get("state", [""])[0],self.state)
                and not (query.get("code") and query.get("error"))
                and (bool(query.get("code",[""])[0]) or bool(query.get("error",[""])[0])))

    def exchange(self, query, transport=None):
        if not self.valid_callback(query):
            raise ExtensionError("Invalid, expired or already used OAuth callback.")
        self.consumed = True
        issuer = query.get("iss",[None])[0]
        if issuer is not None and issuer != self.metadata["issuer"] or self.metadata["require_iss"] and issuer is None:
            raise ExtensionError("The OAuth callback issuer did not match the confirmed issuer.")
        if query.get("client_id",[self.client_id])[0] != self.client_id:
            raise ExtensionError("OAuth callback client ID did not match this sign-in.")
        if query.get("error"):
            raise ExtensionError("The OAuth service declined or cancelled authorization.")
        code = _opaque(query.get("code",[None])[0],"authorization code")
        try:
            status, _, body = _bounded_request("POST",self.metadata["token_endpoint"],transport=transport,
                data={"grant_type":"authorization_code","code":code,"client_id":self.client_id,"redirect_uri":self.redirect_uri,
                      "code_verifier":self.verifier,"resource":self.metadata["resource"]})
        finally:
            self.verifier = ""
        if status != 200:
            raise ExtensionError("The OAuth token exchange failed. Start a new sign-in; the code will not be replayed.")
        return {"version":1,"endpoint":self.metadata["endpoint"],"resource":self.metadata["resource"],
                "issuer":self.metadata["issuer"],"token_endpoint":self.metadata["token_endpoint"],"client_id":self.client_id,
                **_token_result(_object(body),self.metadata)}


class LoopbackCallback(HTTPServer):
    allow_reuse_address = False
    def get_request(self):
        connection,address = super().get_request()
        connection.settimeout(2)
        return connection,address
    def handle_error(self, request, client_address):
        # A local malformed request must never log its query, code or verifier.
        pass


def authorize(endpoint, client_id_prompt, approve, *, port=0, transport=None, opener=None, cancelled=None):
    if type(port) is not int or port != 0 and not 1024<=port<=65535:
        raise ExtensionError("Use callback port 0 (automatic) or a port from 1024 to 65535.")
    metadata = discover(endpoint,approve,transport,cancelled)
    _check_cancelled(cancelled)
    client_id = client_id_prompt(metadata)
    if not client_id:
        raise ExtensionError("Extension sign-in was cancelled.")
    _check_cancelled(cancelled)
    received, flow = {}, None
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args): pass
        def do_GET(self):
            try:
                parsed = urlsplit(self.path)
                query = parse_qs(parsed.query,keep_blank_values=True,max_num_fields=12)
                valid = (len(self.path)<=12000 and self.headers.get("Host")=="127.0.0.1:"+str(self.server.server_port)
                         and not parsed.scheme and not parsed.netloc and parsed.path=="/oauth/callback"
                         and not received and flow.valid_callback(query))
            except (ValueError,TypeError):
                valid = False
            self.send_response(200 if valid else 400)
            self.send_header("Content-Type","text/plain; charset=utf-8")
            self.send_header("Cache-Control","no-store")
            self.send_header("Referrer-Policy","no-referrer")
            self.send_header("Content-Security-Policy","default-src 'none'; frame-ancestors 'none'")
            self.end_headers()
            if valid:
                received.update(query)
            self.wfile.write(b"Authorization received. Return to APRIL." if valid else b"Invalid authorization callback.")
    try:
        with LoopbackCallback(("127.0.0.1",port),Handler) as server:
            server.timeout = 0.5
            redirect = "http://127.0.0.1:"+str(server.server_port)+"/oauth/callback"
            flow = OAuthFlow(metadata,client_id,redirect)
            if not approve("Authorize this extension?", "Issuer: "+metadata["issuer"]+"\nResource: "+metadata["resource"]+"\nRequested scopes: "+(metadata["scope"] or "Provider default")+"\nRedirect: "+redirect+"\nAPRIL opens your system browser. This registration must permit this loopback redirect. Tokens stay in this account's Keychain."):
                raise ExtensionError("Extension sign-in was cancelled.")
            _check_cancelled(cancelled)
            if not (opener or webbrowser.open)(flow.authorization_url()):
                raise ExtensionError("The system browser could not be opened.")
            while not received and time.monotonic()<flow.deadline and not (cancelled and cancelled()):
                server.handle_request()
            if cancelled and cancelled():
                raise ExtensionError("Extension sign-in was cancelled.")
            if not received:
                raise ExtensionError("Extension sign-in timed out. Try connecting again.")
            return flow.exchange(received,transport)
    except OSError:
        raise ExtensionError("The OAuth loopback callback could not open. Choose an available port and retry.") from None
    finally:
        if flow:
            flow.verifier = ""


def save_grant(backend,key,grant):
    with _LOCK:
        backend.set_password(SERVICE,key,json.dumps(grant,ensure_ascii=True,separators=(",",":")))


def forget_grant(backend,key,access_service=None):
    with _LOCK:
        if backend.get_password(SERVICE,key) is not None:
            backend.delete_password(SERVICE,key)
        if access_service and backend.get_password(access_service,key) is not None:
            backend.delete_password(access_service,key)


def access_token(backend,key,endpoint,access_service,transport=None):
    """Called off-loop; serializes rotation and never repeats an uncertain refresh."""
    with _LOCK:
        encoded = backend.get_password(SERVICE,key)
        if not isinstance(encoded,str) or len(encoded)>MAX_JSON:
            raise ExtensionError("OAuth authorization is unavailable. Reconnect this extension.")
        grant = _object(encoded)
        if grant.get("version") != 1 or grant.get("endpoint") != endpoint or grant.get("refresh_pending"):
            raise ExtensionError("OAuth authorization changed or a refresh was interrupted. Reconnect this extension.")
        public_url(grant.get("resource")); public_url(grant.get("issuer")); public_url(grant.get("token_endpoint"))
        if _origin(grant["resource"]) != _origin(endpoint) or not (_canonical(endpoint)==_canonical(grant["resource"]) or _canonical(endpoint).startswith(_canonical(grant["resource"])+"/")):
            raise ExtensionError("OAuth resource no longer matches this extension.")
        if _origin(grant["issuer"]) != _origin(grant["token_endpoint"]):
            raise ExtensionError("OAuth token endpoint no longer matches the confirmed issuer.")
        expiry = grant.get("expires_at")
        if expiry is None or type(expiry) in {int,float} and expiry>time.time()+30:
            token = _opaque(grant.get("access_token"),"access token")
            if backend.get_password(access_service,key) != token:
                backend.set_password(access_service,key,token)
            return token
        refresh = _opaque(grant.get("refresh_token"),"refresh token; reconnect the extension")
        pending = json.dumps({**grant,"refresh_pending":True},ensure_ascii=True,separators=(",",":"))
        backend.set_password(SERVICE,key,pending)
        # A failed/uncertain request leaves refresh_pending set. Reauthorization is
        # safer than replaying a rotating refresh token and revoking its family.
        status, _, body = _bounded_request("POST",grant["token_endpoint"],transport=transport,
            data={"grant_type":"refresh_token","refresh_token":refresh,
                  "client_id":_opaque(grant.get("client_id"),"public client ID"),"resource":grant["resource"]})
        if status != 200:
            raise ExtensionError("OAuth refresh failed. Reconnect this extension; the refresh token will not be replayed.")
        updated = {**grant,**_token_result(_object(body),grant)}
        if backend.get_password(SERVICE,key) != pending:
            raise ExtensionError("OAuth authorization was removed during refresh.")
        backend.set_password(SERVICE,key,json.dumps(updated,ensure_ascii=True,separators=(",",":")))
        backend.set_password(access_service,key,updated["access_token"])
        return updated["access_token"]
