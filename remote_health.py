"""Explicit server credential lifetime metadata; never inspect or return tokens."""
import math


class CredentialExpired(RuntimeError):
    pass


def validate_expiry(account):
    values = account.get("provider_expires_at", {})
    if not isinstance(values, dict) or set(values) - set(account.get("providers", {})):
        raise ValueError("Credential expiry metadata must name configured providers only.")
    for stamp in [account.get("chatgpt_expires_at"), *values.values()]:
        if stamp is not None and (type(stamp) not in {int, float} or not 0 < stamp < 4_102_444_800 or not math.isfinite(stamp)):
            raise ValueError("Use a valid Unix timestamp for known credential expiry, or omit it.")


def _status(expires, now):
    if expires is None:
        return {"state": "unknown", "expires_at": None, "seconds_remaining": None}
    seconds = max(0, int(expires - now))
    return {"state": "expired" if expires <= now else "expiring" if expires - now <= 3600 else "valid",
            "expires_at": expires, "seconds_remaining": seconds}


def credential_health(account, now):
    return {"chatgpt": _status(account.get("chatgpt_expires_at"), now),
            "providers": {name: _status(account.get("provider_expires_at", {}).get(name), now)
                          for name in account["providers"]},
            "source": "operator_configured_expiry", "live_authorization_verified": False,
            "recovery": "Renew credentials through their authorized provider flow on the server, update the private configuration, and restart the worker. Review incomplete jobs before continuing; nothing is replayed automatically."}


def require_credentials(account, providers, now):
    if account.get("chatgpt_expires_at") is not None and account["chatgpt_expires_at"] <= now:
        raise CredentialExpired("The server ChatGPT-plan credential has expired. Renew it on the server and review this job before continuing.")
    if any((stamp := account.get("provider_expires_at", {}).get(name)) is not None and stamp <= now for name in providers):
        raise CredentialExpired("A selected server provider credential has expired. Renew it on the server and review this job before continuing.")
