"""Official Sign in with ChatGPT for APRIL's local hosted-only profile.

Uses OpenAI's documented dynamic public-client registration, loopback PKCE and
OAuth Responses API. No ChatGPT browser scraping, cookies, or backend-api calls.
This module does not activate a session without a validated ID token and a
separately granted chatgpt.tokens.use.direct scope.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import tempfile
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlencode

import httpx

from april_common.credentials import CredentialKey, CredentialStore

AUTH_ORIGIN = "https://auth.openai.com"
RESOURCE = "https://api.openai.com/v1"
SCOPES = "openid profile email offline_access resource.invoke chatgpt.tokens.use.direct"
SCOPE_REQUIRED = {"chatgpt.tokens.use.direct", "resource.invoke"}
MAX_TOKEN_REPLY = 32768


class ChatGPTConnectionError(RuntimeError):
    """Redacted, user-actionable sign-in/connection error."""


@dataclass(frozen=True, slots=True)
class PendingAuthorization:
    state: str
    nonce: str
    verifier: str
    redirect_uri: str
    client_id: str
    expected_subject: str | None
    expires_at: float


def _b64url(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


def _write_private_json(path: Path, document: dict[str, object]) -> None:
    """Atomic owner-only write; never emit token contents to application logs."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.is_symlink():
        raise ChatGPTConnectionError("Credentials path cannot be a symbolic link.")
    fd, temporary = tempfile.mkstemp(prefix=".oauth-", dir=str(path.parent))
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(document, stream, sort_keys=True)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


class ChatGPTAccount:
    """One locally authorized ChatGPT account. No implicit account switching."""

    def __init__(
        self,
        directory: Path,
        *,
        http: httpx.AsyncClient | None = None,
        id_token_validator: (
            Callable[[str, str, str | None], Awaitable[dict[str, object]]] | None
        ) = None,
        credential_store: CredentialStore | None = None,
    ) -> None:
        self.directory = directory
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.identity_path = self.directory / "chatgpt-account.json"
        self.host_path = self.directory / "chatgpt-host.json"
        self.http = http
        self.id_token_validator = id_token_validator
        self.credential_store = credential_store
        self.pending: PendingAuthorization | None = None

    def _host_id(self) -> str:
        if self.host_path.exists():
            try:
                result = json.loads(self.host_path.read_text(encoding="utf-8"))
                value = result["ext_agent_host_id"]
                if isinstance(value, str) and value.startswith("urn:uuid:"):
                    uuid.UUID(value.removeprefix("urn:uuid:"))
                    return value
            except (OSError, ValueError, KeyError, TypeError) as exc:
                raise ChatGPTConnectionError("Invalid persisted ChatGPT host identity.") from exc
            raise ChatGPTConnectionError("Invalid persisted ChatGPT host identity.")
        value = "urn:uuid:" + str(uuid.uuid4())
        _write_private_json(self.host_path, {"ext_agent_host_id": value})
        return value

    def _save_record(self, record: dict[str, object]) -> None:
        if self.credential_store is not None:
            self.credential_store.set(
                CredentialKey.CHATGPT_OAUTH,
                json.dumps(record, sort_keys=True, separators=(",", ":")),
            )
        else:
            # Isolated preview and test compatibility only. Core injects Keychain.
            _write_private_json(self.identity_path, record)

    def read(self) -> dict[str, object] | None:
        if self.credential_store is not None:
            raw = self.credential_store.get(CredentialKey.CHATGPT_OAUTH)
            if raw is None:
                return None
            try:
                data = json.loads(raw)
                if not isinstance(data, dict):
                    raise ValueError("not an object")
                return data
            except ValueError as exc:
                raise ChatGPTConnectionError("Invalid ChatGPT account record.") from exc
        try:
            if self.identity_path.is_symlink():
                raise ChatGPTConnectionError("Refusing symbolic-link credential file.")
            if self.identity_path.stat().st_mode & 0o077:
                raise ChatGPTConnectionError("ChatGPT credentials must be owner-only (0600).")
            value = json.loads(self.identity_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (ValueError, OSError) as exc:
            raise ChatGPTConnectionError("Invalid ChatGPT credential record.") from exc
        if not isinstance(value, dict):
            raise ChatGPTConnectionError("Invalid ChatGPT credential record.")
        return value

    @staticmethod
    def _stored_scopes(record: dict[str, object]) -> set[str]:
        raw = record.get("scopes")
        if not isinstance(raw, list) or not all(isinstance(x, str) for x in raw):
            raise ChatGPTConnectionError("Stored ChatGPT scopes are invalid.")
        return set(raw)

    @staticmethod
    def _expires_at(record: dict[str, object]) -> float:
        expiry = record.get("expires_at")
        if not isinstance(expiry, (int, float)):
            raise ChatGPTConnectionError("Stored ChatGPT token expiry is invalid.")
        return float(expiry)

    def status(self) -> dict[str, object]:
        value = self.read()
        if value is None:
            return {"connected": False, "plan_usage_enabled": False}
        scopes = self._stored_scopes(value)
        return {
            "connected": True,
            "plan_usage_enabled": scopes >= SCOPE_REQUIRED,
            "access_token_valid": self._expires_at(value) > time.time() + 60,
            "email": value.get("email"),
        }

    def begin(self, *, port: int, returning: bool = False) -> str:
        if not 1024 <= port <= 65535:
            raise ChatGPTConnectionError("A valid local callback port is required.")
        existing = self.read() if returning else None
        if returning and not existing:
            raise ChatGPTConnectionError("No previously authorized account to reconnect.")
        client_id = str(existing["client_id"]) if existing else "dynamic_agent_client"
        verifier = secrets.token_urlsafe(64)
        state = secrets.token_urlsafe(32)
        nonce = secrets.token_urlsafe(32)
        redirect = f"http://127.0.0.1:{port}/auth/callback"
        self.pending = PendingAuthorization(
            state,
            nonce,
            verifier,
            redirect,
            client_id,
            str(existing["subject"]) if existing else None,
            time.monotonic() + 600,
        )
        params = {
            "client_id": client_id,
            "ext_agent_host_id": self._host_id(),
            "response_type": "code",
            "redirect_uri": redirect,
            "scope": SCOPES,
            "resource": RESOURCE,
            "state": state,
            "nonce": nonce,
            "code_challenge_method": "S256",
            "code_challenge": _b64url(hashlib.sha256(verifier.encode()).digest()),
        }
        if existing:
            if isinstance(existing.get("id_token"), str):
                params["id_token_hint"] = str(existing["id_token"])
        else:
            params["agent_name_hint"] = "APRIL"
        return AUTH_ORIGIN + "/api/accounts/authorize?" + urlencode(params)

    async def finish(
        self,
        *,
        state: str,
        code: str | None,
        returned_client_id: str | None = None,
        error: str | None = None,
    ) -> dict[str, object]:
        pending = self.pending
        # One-time callback and expiration check, including provider errors.
        self.pending = None
        if pending is None or time.monotonic() > pending.expires_at:
            raise ChatGPTConnectionError("ChatGPT sign-in was not initiated or expired.")
        if not isinstance(state, str) or not secrets.compare_digest(state, pending.state):
            raise ChatGPTConnectionError("ChatGPT sign-in state does not match.")
        if error:
            raise ChatGPTConnectionError("ChatGPT sign-in was declined or unavailable.")
        if not isinstance(code, str) or not 1 <= len(code) <= 2048:
            raise ChatGPTConnectionError("ChatGPT authorization code is missing.")
        if pending.client_id == "dynamic_agent_client":
            if not returned_client_id or not returned_client_id.startswith("oaiapp_"):
                raise ChatGPTConnectionError("ChatGPT did not return an issued client ID.")
            client_id = returned_client_id
        else:
            if returned_client_id and returned_client_id != pending.client_id:
                raise ChatGPTConnectionError("ChatGPT client identity changed.")
            client_id = pending.client_id

        transport = self.http or httpx.AsyncClient(
            timeout=20, follow_redirects=False, trust_env=False
        )
        try:
            response = await transport.post(
                AUTH_ORIGIN + "/api/accounts/oauth/token",
                data={
                    "grant_type": "authorization_code",
                    "client_id": client_id,
                    "code": code,
                    "code_verifier": pending.verifier,
                    "redirect_uri": pending.redirect_uri,
                    "resource": RESOURCE,
                },
            )
            if response.status_code != 200 or len(response.content) > MAX_TOKEN_REPLY:
                raise ChatGPTConnectionError("ChatGPT token exchange failed.")
            try:
                payload = response.json()
            except ValueError as exc:
                raise ChatGPTConnectionError("Invalid ChatGPT token response.") from exc
            claims = await self._validate_id_token(
                str(payload.get("id_token", "")), client_id, pending.nonce
            )
            if pending.expected_subject is not None and claims["sub"] != pending.expected_subject:
                raise ChatGPTConnectionError("ChatGPT account identity changed.")
            scopes = set(str(payload.get("scope", "")).split())
            if not scopes >= SCOPE_REQUIRED:
                raise ChatGPTConnectionError("ChatGPT plan inference consent is missing.")
            if payload.get("token_type", "").lower() != "bearer":
                raise ChatGPTConnectionError("Unexpected ChatGPT token type.")
            if not isinstance(payload.get("access_token"), str) or not payload["access_token"]:
                raise ChatGPTConnectionError("ChatGPT access token is missing.")
            record: dict[str, object] = {
                "client_id": client_id,
                "ext_agent_host_id": self._host_id(),
                "subject": claims["sub"],
                "email": claims.get("email"),
                "id_token": payload["id_token"],
                "access_token": payload["access_token"],
                "refresh_token": payload.get("refresh_token"),
                "scopes": sorted(scopes),
                "expires_at": time.time() + max(0, int(payload.get("expires_in", 0))),
            }
            self._save_record(record)
            return self.status()
        finally:
            if self.http is None:
                await transport.aclose()

    async def _validate_id_token(
        self, token: str, client_id: str, nonce: str | None
    ) -> dict[str, object]:
        """Verify signature, trusted issuer, audience, expiry and login nonce."""
        if self.id_token_validator is not None:
            value = await self.id_token_validator(token, client_id, nonce)
        else:
            try:
                import jwt
                from jwt import PyJWKClient

                # JWKS is obtained from OpenAI's issuer; never from token headers.
                jwks = PyJWKClient(AUTH_ORIGIN + "/.well-known/jwks.json")
                key = jwks.get_signing_key_from_jwt(token).key
                value = jwt.decode(
                    token,
                    key,
                    algorithms=["RS256"],
                    audience=client_id,
                    issuer=AUTH_ORIGIN,
                    options={"require": ["sub", "iss", "aud", "exp"]},
                )
            except Exception as exc:
                raise ChatGPTConnectionError("ChatGPT identity verification failed.") from exc
        if not isinstance(value, dict) or not isinstance(value.get("sub"), str):
            raise ChatGPTConnectionError("Invalid ChatGPT account identity.")
        if nonce is not None and value.get("nonce") != nonce:
            raise ChatGPTConnectionError("ChatGPT login nonce verification failed.")
        return value

    async def access_token(self) -> str:
        record = self.read()
        if not record or not self._stored_scopes(record) >= SCOPE_REQUIRED:
            raise ChatGPTConnectionError("Sign in with ChatGPT and enable plan usage first.")
        if self._expires_at(record) > time.time() + 60:
            return str(record["access_token"])
        if not record.get("refresh_token"):
            raise ChatGPTConnectionError("ChatGPT connection expired; sign in again.")
        transport = self.http or httpx.AsyncClient(
            timeout=20, follow_redirects=False, trust_env=False
        )
        try:
            response = await transport.post(
                AUTH_ORIGIN + "/api/accounts/oauth/token",
                data={
                    "grant_type": "refresh_token",
                    "refresh_token": record["refresh_token"],
                    "client_id": record["client_id"],
                    "resource": RESOURCE,
                },
            )
            if response.status_code != 200 or len(response.content) > MAX_TOKEN_REPLY:
                raise ChatGPTConnectionError("ChatGPT session expired; sign in again.")
            payload = response.json()
            scopes = set(str(payload.get("scope", "")).split())
            if not scopes >= SCOPE_REQUIRED:
                raise ChatGPTConnectionError("ChatGPT plan usage permission was revoked.")
            if not payload.get("access_token") or not payload.get("refresh_token"):
                raise ChatGPTConnectionError("ChatGPT refresh tokens are incomplete.")
            # Refresh is bound to the existing verified identity; do not switch accounts.
            if payload.get("id_token"):
                claims = await self._validate_id_token(
                    str(payload["id_token"]), str(record["client_id"]), None
                )
                if claims["sub"] != record["subject"]:
                    raise ChatGPTConnectionError("ChatGPT account changed during refresh.")
                record["id_token"] = payload["id_token"]
            record.update(
                {
                    "access_token": payload["access_token"],
                    "refresh_token": payload["refresh_token"],
                    "scopes": sorted(scopes),
                    "expires_at": time.time() + max(0, int(payload.get("expires_in", 0))),
                }
            )
            self._save_record(record)
            return str(record["access_token"])
        except (ValueError, TypeError) as exc:
            raise ChatGPTConnectionError("ChatGPT token refresh returned invalid data.") from exc
        finally:
            if self.http is None:
                await transport.aclose()
