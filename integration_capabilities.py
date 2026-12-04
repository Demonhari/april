"""Owner-facing provider setup and connection health; no credentials in UI state."""
import asyncio
import json
import time

from chat import ChatError
from connections import PROVIDERS, ConnectionError
from extra_connectors import verify_token
from provider_oauth import READ_SCOPES, WRITE_SCOPES, ProviderOAuthError, authorize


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
                record = authorize(provider, configuration, self._window.create_confirmation_dialog, allow_write,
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
            return {"provider": provider, "connected": True, "method": record.get("auth_method", "google_oauth" if record.get("google") else "manual_token"),
                "expires_at": expires, "expired": bool(expires and expires <= time.time()),
                "can_refresh": bool(grant.get("refresh_token") or record.get("google", {}).get("refresh_token")),
                "needs_reconnect": bool(oauth.get("refresh_pending")), "reviewed_actions": self.write_state.get(provider, False),
                "live_verified": False, "note": "Stored connection status. Provider permissions are checked when an operation runs."}
        return self._action(action)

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
