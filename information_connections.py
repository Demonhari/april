"""Account-bound, provider-isolated API tokens. No secret enters UI state."""
import hashlib
import json
import uuid

from information_providers import PROVIDERS, ProviderError, token_value

SERVICE = "local.april.chat.information"


class InformationConnections:
    def __init__(self, backend):
        self.backend = backend

    @staticmethod
    def _key(owner, provider):
        if not isinstance(owner, str) or not owner or provider not in PROVIDERS:
            raise ProviderError("Sign in and choose a supported information provider.")
        return hashlib.sha256(owner.encode()).hexdigest() + ":" + provider

    def get(self, owner, provider):
        raw = self.backend.get_password(SERVICE, self._key(owner, provider))
        if not raw:
            return None
        try:
            if not isinstance(raw, str) or len(raw) > 8192:
                raise ValueError()
            record = json.loads(raw)
            if not isinstance(record, dict) or set(record) != {"token", "connection_id"} or not isinstance(record["connection_id"], str):
                raise ValueError()
            uuid.UUID(record["connection_id"])
            token_value(record["token"])
            return record
        except (ValueError, TypeError, KeyError, RecursionError, ProviderError):
            raise ProviderError("The stored information credential is invalid. Disconnect and reconnect this provider.") from None

    def connect(self, owner, provider, token):
        record = {"token": token_value(token), "connection_id": str(uuid.uuid4())}
        self.backend.set_password(SERVICE, self._key(owner, provider), json.dumps(record, separators=(",", ":")))

    def disconnect(self, owner, provider):
        key = self._key(owner, provider)
        # Invalid stored records must also be removable, without decoding them.
        if self.backend.get_password(SERVICE, key):
            self.backend.delete_password(SERVICE, key)
