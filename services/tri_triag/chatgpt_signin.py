"""Official Sign in with ChatGPT for APRIL's local hosted-only profile.

Uses OpenAI's documented dynamic public-client registration, loopback PKCE and
OAuth Responses API. No ChatGPT browser scraping, cookies, or backend-api calls.
This module does not activate a session without a validated ID token and a
separately granted chatgpt.tokens.use.direct scope.
"""

from __future__ import annotations

import asyncio
import base64
import fcntl
import hashlib
import json
import os
import secrets
import stat
import tempfile
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from math import isfinite
from pathlib import Path
from urllib.parse import urlencode

import httpx

from april_common.credentials import CredentialKey, CredentialStore, CredentialStoreError

AUTH_ORIGIN = "https://auth.openai.com"
RESOURCE = "https://api.openai.com/v1"
SCOPES = "openid profile email offline_access resource.invoke chatgpt.tokens.use.direct"
SCOPE_REQUIRED = {"chatgpt.tokens.use.direct", "resource.invoke"}
MAX_TOKEN_REPLY = 32768
CHATGPT_MODEL_CACHE_SECONDS = 600
CHATGPT_ERROR_REASONS = frozenset(
    {
        "not_initiated_or_expired",
        "state_mismatch",
        "provider_declined",
        "code_missing",
        "client_id_missing",
        "client_id_changed",
        "token_exchange_failed",
        "token_response_invalid",
        "id_token_library_missing",
        "id_token_invalid",
        "identity_changed",
        "nonce_mismatch",
        "scope_missing",
        "token_type_invalid",
        "access_token_missing",
        "credential_file_invalid",
        "reconnect_unavailable",
        "network_failed",
        "credential_store_failed",
        "internal_error",
        "callback_path_rejected",
        "native_unavailable",
        "native_error",
        "other",
    }
)


class ChatGPTConnectionError(RuntimeError):
    """Redacted, user-actionable sign-in/connection error."""

    def __init__(self, message: str, reason: str = "other") -> None:
        self.reason = (
            reason if isinstance(reason, str) and reason in CHATGPT_ERROR_REASONS else "other"
        )
        super().__init__(message)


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
        raise ChatGPTConnectionError(
            "Credentials path cannot be a symbolic link.", "credential_file_invalid"
        )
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


def _acquire_shared_refresh_lock() -> int:
    """Acquire the profile-shared OS lock without exposing credential data."""
    lock_path = Path(tempfile.gettempdir()) / f"april-chatgpt-refresh-{os.getuid()}.lock"
    flags = os.O_CREAT | os.O_RDWR
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    descriptor = os.open(lock_path, flags, 0o600)
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
            raise ChatGPTConnectionError(
                "ChatGPT connection could not be safely refreshed.", "credential_store_failed"
            )
        os.fchmod(descriptor, 0o600)
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        return descriptor
    except BaseException:
        os.close(descriptor)
        raise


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
        self._chatgpt_model_cache: dict[str, tuple[float, tuple[tuple[str, str], ...]]] = {}

    def invalidate_model_cache(self) -> None:
        """Drop cached model labels when this account's authorization changes."""
        self._chatgpt_model_cache.clear()

    def cached_models(self, subject: str, *, now: float) -> list[dict[str, str]] | None:
        entry = self._chatgpt_model_cache.get(subject)
        if entry is None:
            return None
        expires_at, rows = entry
        if now >= expires_at:
            self._chatgpt_model_cache.pop(subject, None)
            return None
        return [{"slug": slug, "display_name": label} for slug, label in rows]

    def cache_models(
        self,
        subject: str,
        models: list[dict[str, str]],
        *,
        expires_at: float,
    ) -> None:
        # Retain only the two labels the picker and permission check need.
        self._chatgpt_model_cache[subject] = (
            expires_at,
            tuple((row["slug"], row["display_name"]) for row in models),
        )

    def _host_id(self) -> str:
        if self.host_path.exists():
            try:
                result = json.loads(self.host_path.read_text(encoding="utf-8"))
                value = result["ext_agent_host_id"]
                if isinstance(value, str) and value.startswith("urn:uuid:"):
                    uuid.UUID(value.removeprefix("urn:uuid:"))
                    return value
            except (OSError, ValueError, KeyError, TypeError) as exc:
                raise ChatGPTConnectionError(
                    "Invalid persisted ChatGPT host identity.", "credential_file_invalid"
                ) from exc
            raise ChatGPTConnectionError(
                "Invalid persisted ChatGPT host identity.", "credential_file_invalid"
            )
        value = "urn:uuid:" + str(uuid.uuid4())
        _write_private_json(self.host_path, {"ext_agent_host_id": value})
        return value

    def _save_record(self, record: dict[str, object]) -> None:
        self.invalidate_model_cache()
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
                self.invalidate_model_cache()
                return None
            try:
                data = json.loads(raw)
                if not isinstance(data, dict):
                    raise ValueError("not an object")
                return data
            except ValueError as exc:
                raise ChatGPTConnectionError(
                    "Invalid ChatGPT account record.", "credential_file_invalid"
                ) from exc
        try:
            if self.identity_path.is_symlink():
                raise ChatGPTConnectionError(
                    "Refusing symbolic-link credential file.", "credential_file_invalid"
                )
            if self.identity_path.stat().st_mode & 0o077:
                raise ChatGPTConnectionError(
                    "ChatGPT credentials must be owner-only (0600).", "credential_file_invalid"
                )
            value = json.loads(self.identity_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            self.invalidate_model_cache()
            return None
        except (ValueError, OSError) as exc:
            raise ChatGPTConnectionError(
                "Invalid ChatGPT credential record.", "credential_file_invalid"
            ) from exc
        if not isinstance(value, dict):
            raise ChatGPTConnectionError(
                "Invalid ChatGPT credential record.", "credential_file_invalid"
            )
        return value

    @staticmethod
    def _stored_scopes(record: dict[str, object]) -> set[str]:
        raw = record.get("scopes")
        if not isinstance(raw, list) or not all(isinstance(x, str) for x in raw):
            raise ChatGPTConnectionError(
                "Stored ChatGPT scopes are invalid.", "credential_file_invalid"
            )
        return set(raw)

    @staticmethod
    def _expires_at(record: dict[str, object]) -> float:
        expiry = record.get("expires_at")
        if not isinstance(expiry, (int, float)) or not isfinite(expiry):
            raise ChatGPTConnectionError(
                "Stored ChatGPT token expiry is invalid.", "credential_file_invalid"
            )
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
            raise ChatGPTConnectionError("A valid local callback port is required.", "other")
        self.invalidate_model_cache()
        existing = self.read() if returning else None
        if returning and not existing:
            raise ChatGPTConnectionError(
                "No previously authorized account to reconnect.", "reconnect_unavailable"
            )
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
            raise ChatGPTConnectionError(
                "ChatGPT sign-in was not initiated or expired.", "not_initiated_or_expired"
            )
        if not isinstance(state, str) or not secrets.compare_digest(state, pending.state):
            raise ChatGPTConnectionError("ChatGPT sign-in state does not match.", "state_mismatch")
        if error:
            raise ChatGPTConnectionError(
                "ChatGPT sign-in was declined or unavailable.", "provider_declined"
            )
        if not isinstance(code, str) or not 1 <= len(code) <= 2048:
            raise ChatGPTConnectionError("ChatGPT authorization code is missing.", "code_missing")
        if pending.client_id == "dynamic_agent_client":
            if not returned_client_id or not returned_client_id.startswith("oaiapp_"):
                raise ChatGPTConnectionError(
                    "ChatGPT did not return an issued client ID.", "client_id_missing"
                )
            client_id = returned_client_id
        else:
            if returned_client_id and returned_client_id != pending.client_id:
                raise ChatGPTConnectionError(
                    "ChatGPT client identity changed.", "client_id_changed"
                )
            client_id = pending.client_id

        transport = self.http or httpx.AsyncClient(
            timeout=20, follow_redirects=False, trust_env=False
        )
        try:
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
            except httpx.HTTPError as exc:
                raise ChatGPTConnectionError(
                    "ChatGPT token exchange failed.", "network_failed"
                ) from exc
            if response.status_code != 200 or len(response.content) > MAX_TOKEN_REPLY:
                raise ChatGPTConnectionError(
                    "ChatGPT token exchange failed.", "token_exchange_failed"
                )
            try:
                payload = response.json()
            except ValueError as exc:
                raise ChatGPTConnectionError(
                    "Invalid ChatGPT token response.", "token_response_invalid"
                ) from exc
            if not isinstance(payload, dict):
                raise ChatGPTConnectionError(
                    "Invalid ChatGPT token response.", "token_response_invalid"
                )
            claims = await self._validate_id_token(
                str(payload.get("id_token", "")), client_id, pending.nonce
            )
            if pending.expected_subject is not None and claims["sub"] != pending.expected_subject:
                raise ChatGPTConnectionError(
                    "ChatGPT account identity changed.", "identity_changed"
                )
            raw_scope = payload.get("scope", "")
            if not isinstance(raw_scope, str):
                raise ChatGPTConnectionError(
                    "Invalid ChatGPT token response.", "token_response_invalid"
                )
            scopes = set(raw_scope.split())
            if not scopes >= SCOPE_REQUIRED:
                raise ChatGPTConnectionError(
                    "ChatGPT plan inference consent is missing.", "scope_missing"
                )
            token_type = payload.get("token_type", "")
            if not isinstance(token_type, str) or token_type.lower() != "bearer":
                raise ChatGPTConnectionError("Unexpected ChatGPT token type.", "token_type_invalid")
            if not isinstance(payload.get("access_token"), str) or not payload["access_token"]:
                raise ChatGPTConnectionError(
                    "ChatGPT access token is missing.", "access_token_missing"
                )
            expires_in = payload.get("expires_in", 0)
            if not isinstance(expires_in, (int, float)) or not isfinite(expires_in):
                raise ChatGPTConnectionError(
                    "Invalid ChatGPT token response.", "token_response_invalid"
                )
            record: dict[str, object] = {
                "client_id": client_id,
                "ext_agent_host_id": self._host_id(),
                "subject": claims["sub"],
                "email": claims.get("email"),
                "id_token": payload["id_token"],
                "access_token": payload["access_token"],
                "refresh_token": payload.get("refresh_token"),
                "scopes": sorted(scopes),
                "expires_at": time.time() + max(0, int(expires_in)),
            }
            try:
                self._save_record(record)
                return self.status()
            except CredentialStoreError as exc:
                raise ChatGPTConnectionError(
                    "ChatGPT credentials could not be saved.", "credential_store_failed"
                ) from exc
        finally:
            if self.http is None:
                await transport.aclose()

    async def _validate_id_token(
        self, token: str, client_id: str, nonce: str | None
    ) -> dict[str, object]:
        """Verify signature, trusted issuer, audience, expiry and login nonce."""
        if self.id_token_validator is not None:
            try:
                value = await self.id_token_validator(token, client_id, nonce)
            except Exception as exc:
                raise ChatGPTConnectionError(
                    "ChatGPT identity verification failed.", "id_token_invalid"
                ) from exc
        else:
            try:
                import jwt
                from jwt import PyJWKClient
            except ImportError as exc:
                raise ChatGPTConnectionError(
                    "ChatGPT identity verification failed.", "id_token_library_missing"
                ) from exc

            try:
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
            except ImportError as exc:
                raise ChatGPTConnectionError(
                    "ChatGPT identity verification failed.", "id_token_library_missing"
                ) from exc
            except Exception as exc:
                raise ChatGPTConnectionError(
                    "ChatGPT identity verification failed.", "id_token_invalid"
                ) from exc
        if not isinstance(value, dict) or not isinstance(value.get("sub"), str):
            raise ChatGPTConnectionError("Invalid ChatGPT account identity.", "id_token_invalid")
        if nonce is not None and value.get("nonce") != nonce:
            raise ChatGPTConnectionError(
                "ChatGPT login nonce verification failed.", "nonce_mismatch"
            )
        return value

    async def access_token(self) -> str:
        try:
            record = self.read()
        except ChatGPTConnectionError as exc:
            raise ChatGPTConnectionError(str(exc), "credential_file_invalid") from exc
        if not record:
            raise ChatGPTConnectionError(
                "Sign in with ChatGPT and enable plan usage first.", "reconnect_unavailable"
            )
        if not self._stored_scopes(record) >= SCOPE_REQUIRED:
            raise ChatGPTConnectionError(
                "Sign in with ChatGPT and enable plan usage first.", "scope_missing"
            )
        if self._expires_at(record) > time.time() + 60:
            return str(record["access_token"])
        lock_future = asyncio.get_running_loop().run_in_executor(None, _acquire_shared_refresh_lock)
        try:
            lock_descriptor = await asyncio.shield(lock_future)
        except asyncio.CancelledError:
            # flock keeps waiting in its thread after coroutine cancellation.
            # Preserve its result so a late acquisition cannot leak the lock.
            def release_cancelled_acquire(future):
                if future.cancelled():
                    return
                try:
                    descriptor = future.result()
                except Exception:
                    return
                try:
                    fcntl.flock(descriptor, fcntl.LOCK_UN)
                finally:
                    os.close(descriptor)

            lock_future.add_done_callback(release_cancelled_acquire)
            raise
        try:
            # A second APRIL profile may have completed rotation while we waited.
            try:
                record = self.read()
            except ChatGPTConnectionError as exc:
                raise ChatGPTConnectionError(str(exc), "credential_file_invalid") from exc
            if not record:
                raise ChatGPTConnectionError(
                    "Sign in with ChatGPT and enable plan usage first.", "reconnect_unavailable"
                )
            if not self._stored_scopes(record) >= SCOPE_REQUIRED:
                raise ChatGPTConnectionError(
                    "Sign in with ChatGPT and enable plan usage first.", "scope_missing"
                )
            if self._expires_at(record) > time.time() + 60:
                return str(record["access_token"])
            if not record.get("refresh_token"):
                raise ChatGPTConnectionError(
                    "ChatGPT connection expired; sign in again.", "reconnect_unavailable"
                )
            transport = self.http or httpx.AsyncClient(
                timeout=20, follow_redirects=False, trust_env=False
            )
            try:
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
                except httpx.HTTPError as exc:
                    raise ChatGPTConnectionError(
                        "ChatGPT connection expired; sign in again.", "reconnect_unavailable"
                    ) from exc
                if response.status_code != 200 or len(response.content) > MAX_TOKEN_REPLY:
                    raise ChatGPTConnectionError(
                        "ChatGPT session expired; sign in again.", "reconnect_unavailable"
                    )
                payload = response.json()
                if not isinstance(payload, dict):
                    raise ChatGPTConnectionError(
                        "ChatGPT token refresh returned invalid data.", "token_response_invalid"
                    )
                scopes = set(str(payload.get("scope", "")).split())
                if not scopes >= SCOPE_REQUIRED:
                    raise ChatGPTConnectionError(
                        "ChatGPT plan usage permission was revoked.", "scope_missing"
                    )
                access_token = payload.get("access_token")
                refresh_token = payload.get("refresh_token")
                if (
                    not isinstance(access_token, str)
                    or not access_token
                    or not isinstance(refresh_token, str)
                    or not refresh_token
                ):
                    raise ChatGPTConnectionError(
                        "ChatGPT refresh tokens are incomplete.", "token_response_invalid"
                    )
                expires_in = payload.get("expires_in", 0)
                if not isinstance(expires_in, (int, float)) or not isfinite(expires_in):
                    raise ChatGPTConnectionError(
                        "ChatGPT token refresh returned invalid data.", "token_response_invalid"
                    )
                if payload.get("id_token"):
                    claims = await self._validate_id_token(
                        str(payload["id_token"]), str(record["client_id"]), None
                    )
                    if claims["sub"] != record["subject"]:
                        raise ChatGPTConnectionError(
                            "ChatGPT account changed during refresh.", "identity_changed"
                        )
                    record["id_token"] = payload["id_token"]
                record.update(
                    {
                        "access_token": access_token,
                        "refresh_token": refresh_token,
                        "scopes": sorted(scopes),
                        "expires_at": time.time() + max(0, int(expires_in)),
                    }
                )
                self._save_record(record)
                return str(record["access_token"])
            except (ValueError, TypeError) as exc:
                raise ChatGPTConnectionError(
                    "ChatGPT token refresh returned invalid data.", "token_response_invalid"
                ) from exc
            finally:
                if self.http is None:
                    await transport.aclose()
        finally:
            fcntl.flock(lock_descriptor, fcntl.LOCK_UN)
            os.close(lock_descriptor)
