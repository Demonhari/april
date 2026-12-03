"""Only the credential interface needed by the official OAuth module."""
from enum import StrEnum
from typing import Protocol

class CredentialKey(StrEnum):
    CHATGPT_OAUTH = "chatgpt-oauth"

class CredentialStoreError(RuntimeError):
    pass

class CredentialStore(Protocol):
    def get(self, key: CredentialKey) -> str | None: ...
    def set(self, key: CredentialKey, value: str) -> None: ...
    def delete(self, key: CredentialKey) -> None: ...

class MacOSKeychain:
    SERVICE = "local.april.chat.oauth"

    def __init__(self):
        import sys
        if sys.platform != "darwin":
            raise CredentialStoreError("macOS Keychain is required.")
        from keyring.backends.macOS import Keyring
        self.backend = Keyring()

    def get(self, key):
        try:
            return self.backend.get_password(self.SERVICE, str(key))
        except Exception:
            raise CredentialStoreError("Keychain access failed.") from None

    def set(self, key, value):
        try:
            self.backend.set_password(self.SERVICE, str(key), value)
        except Exception:
            raise CredentialStoreError("Keychain save failed.") from None

    def delete(self, key):
        try:
            if self.get(key) is not None:
                self.backend.delete_password(self.SERVICE, str(key))
        except Exception:
            raise CredentialStoreError("Keychain sign-out failed.") from None
