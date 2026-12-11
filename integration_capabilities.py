"""Owner-facing provider setup and connection health; no credentials in UI state."""
import asyncio
import json
import time

from chat import ChatError
from connections import PROVIDERS, ConnectionError
from extra_connectors import verify_token
from provider_oauth import READ_SCOPES, WRITE_SCOPES, ProviderOAuthError, authorize
from connection_checks import probe_provider


class IntegrationCapabilitiesMixin:
    def connect_oauth_app(self, provider, allow_write=False):
        def action():
            owner = self._require()
            if provider not in READ_SCOPES or type(allow_write) is not bool:
                raise ChatError("Choose a supported provider and permission mode.")
            path = self._pick("OPEN", file_types=("Registered OAuth client (*.json)",))
            if path is None: return False
            try:
                with path.open("rb") as stream: raw = stream.read(32769)
                if len(raw) > 32768: raise ValueError()
                configuration = json.loads(raw)
            except (OSError, ValueError, UnicodeError):
                raise ChatError("Choose a provider client JSON file no larger than 32 KiB.") from None
            try:
                record = authorize(provider, configuration, self._confirm_native, allow_write,
                    cancelled=lambda: self.owner != owner)
                if record is None: return False
                asyncio.run(verify_token(provider, record["token"]))
                if self.owner != owner: raise ChatError("The signed-in account changed. Reconnect the provider.")
                self.connections.set(owner, provider, record)
            except (ValueError, ProviderOAuthError) as error:
                raise ConnectionError(str(error)) from None
            self.reviews.clear(); self.action_reviews.clear()
            self.connection_state = self.connections.status(owner)
            self.write_state = self.connections.write_status(owner)
            return {"provider": provider, "connected": True, "reviewed_actions": allow_write,
                    "refresh_available": bool(record["provider_oauth"]["grant"].get("refresh_token"))}
        return self._action(action)

    def connection_health(self, provider):
        def action():
            owner = self._require()
            if provider not in PROVIDERS: raise ChatError("Choose a connected app.")
            record = self.connections.get(owner, provider)
            if not record: return {"provider": provider, "connected": False}
            oauth = record.get("provider_oauth", {})
            grant = oauth.get("grant", {})
            expires = grant.get("expires_at")
            checked = getattr(self, "_connection_checks", {}).get((owner, provider, record.get("connection_id")))
            return {"provider": provider, "connected": True, "method": record.get("auth_method", "google_oauth" if record.get("google") else "manual_token"),
                "expires_at": expires, "expired": bool(expires and expires <= time.time()),
                "can_refresh": bool(grant.get("refresh_token") or record.get("google", {}).get("refresh_token")),
                "needs_reconnect": bool(oauth.get("refresh_pending")), "reviewed_actions": self.write_state.get(provider, False),
                "live_verified": False, "last_check": checked,
                "note": "Stored connection status. Use Check connection now for a fresh provider read."}
        return self._action(action, allow_during_work=True)

    async def _check_connection(self, owner, provider):
        record = self.connections.get(owner, provider)
        if not record:
            return {"provider": provider, "state": "not_connected", "live_verified": False,
                    "note": "Connect this app before checking it."}
        identity = record.get("connection_id")
        try:
            token = await asyncio.to_thread(self.connections.token, owner, provider)
            if self.owner != owner or (self.connections.get(owner, provider) or {}).get("connection_id") != identity:
                raise ChatError("The account or connection changed. Check the current connection again.")
            result = await probe_provider(provider, token)
        except (ConnectionError, ProviderOAuthError):
            result = {"provider": provider, "state": "needs_reconnect", "live_verified": False,
                      "checked_at": time.time(), "note": "Authorization could not be renewed. Reconnect this app."}
        if self.owner != owner or (self.connections.get(owner, provider) or {}).get("connection_id") != identity:
            raise ChatError("The account or connection changed. Check the current connection again.")
        checks = getattr(self, "_connection_checks", {})
        checks[(owner, provider, identity)] = result
        self._connection_checks = dict(list(checks.items())[-50:])
        return result

    def check_connection(self, provider):
        def action():
            owner = self._require()
            if provider not in PROVIDERS:
                raise ChatError("Choose a supported provider.")
            return asyncio.run(self._check_connection(owner, provider))
        return self._action(action, allow_during_work=True)

    def check_connections(self, providers):
        """The user selects the providers; a probe never expands that selection."""
        def action():
            owner = self._require()
            if (not isinstance(providers, list) or not 1 <= len(providers) <= len(PROVIDERS)
                    or any(not isinstance(p, str) or p not in PROVIDERS for p in providers)
                    or len(set(providers)) != len(providers)):
                raise ChatError("Select one or more connected apps to check.")
            async def run():
                semaphore = asyncio.Semaphore(3)
                async def one(provider):
                    async with semaphore:
                        return await self._check_connection(owner, provider)
                return await asyncio.gather(*(one(p) for p in providers))
            return asyncio.run(run())
        return self._action(action, allow_during_work=True)

    def setup_overview(self):
        def action():
            owner = self._require()
            rows = []
            writes = self.connections.write_status(owner)
            for provider, label in PROVIDERS.items():
                record = self.connections.get(owner, provider)
                rows.append({"provider": provider, "label": label, "connected": bool(record),
                    "reviewed_actions": bool(writes.get(provider)),
                    "last_check": getattr(self, "_connection_checks", {}).get((owner, provider, (record or {}).get("connection_id")))})
            return {"models_available": len(self.models), "inference_verified": False,
                    "runtime": self.execution.status(), "coding": self.code_workspace.status(owner), "providers": rows,
                    "note": "The model list confirms discovery. A completed chat or coding run is the evidence for live inference."}
        return self._action(action, allow_during_work=True)

    def provider_setup_guide(self, provider):
        def action():
            self._require()
            if provider not in PROVIDERS:
                raise ChatError("Choose a supported provider.")
            callback = None
            if provider in READ_SCOPES:
                host = "localhost" if provider in {"slack", "microsoft"} else "127.0.0.1"
                callback = "http://" + host + ":8769/oauth/callback"
                steps = ["Register an application you control with the provider.",
                         "Register the callback below, matching the port in your client configuration.",
                         "Save the setup template, fill it with your registered client details, then select it using Sign in.",
                         "Choose the minimum resource access and grant reviewed writes only if you need them.",
                         "Run Check connection now after sign-in."]
            elif provider in {"gmail", "drive", "calendar"}:
                steps = ["Enable the relevant Gmail, Drive or Calendar API in your Google Cloud project.",
                         "Create a Desktop OAuth client and download its client JSON file.",
                         "Use Connect and select the JSON in the native file picker. Complete Google consent.",
                         "Run Check connection now. Resource-specific permissions are checked during use."]
            elif provider in {"linear", "clickup"}:
                from project_connectors import TOKEN_HELP
                steps = [TOKEN_HELP[provider], "Use Connect and enter the personal token only in the native secure field.",
                         "Select this app for chat reads or read-only schedules. Separately enabled create, update and comment actions require exact native review. Credentials are not renewed automatically.",
                         "Run Check connection now; specific reads still depend on your permissions."]
            else:
                steps = ["Create a fine-grained GitHub token limited to the repositories you need." if provider == "github" else
                         "Create a Render API key for the workspace you need.",
                         "Use Connect and enter the token only in the native secure field.",
                         "Enable reviewed actions separately when you need publication or deployment.",
                         "Run Check connection now."]
            return {"provider": provider, "label": PROVIDERS[provider], "callback": callback,
                    "read_scopes": READ_SCOPES.get(provider, []), "write_scopes": WRITE_SCOPES.get(provider, []),
                    "steps": steps, "registration_required": provider in READ_SCOPES,
                    "note": "Tokens and client secrets stay in native secure storage; never paste them into chat."}
        return self._action(action, allow_during_work=True)

    def export_provider_setup(self, provider):
        def action():
            self._require()
            if provider not in READ_SCOPES: raise ChatError("Choose a supported provider.")
            config = {"provider": provider, "client_id": "YOUR_REGISTERED_CLIENT_ID", "callback_port": 8769}
            if provider == "microsoft": config["tenant"] = "common"
            if provider == "notion": config["client_secret"] = "YOUR_REGISTERED_CLIENT_SECRET"
            path = self._pick("SAVE", save_filename="april-" + provider + "-oauth.json")
            if path is None: return False
            return self._save_bytes(path, json.dumps(config, indent=2).encode())
        return self._action(action)
