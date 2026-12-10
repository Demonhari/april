"""Native setup and one-use reviews for optional information-provider reads."""
import asyncio
import json

from chat import ChatError
from information_connections import InformationConnections
from information_providers import PROVIDERS, TOOL_PROVIDERS, ProviderError, now, parse_call
from live_information import execute_live_tool
from native_secrets import secret_prompt


class InformationCapabilitiesMixin:
    def _init_information_capabilities(self):
        self.information_connections = InformationConnections(self.connections.backend)
        self._information_checks = {}

    def info_provider_status(self):
        def action():
            owner = self._require()
            rows = []
            for provider, details in PROVIDERS.items():
                problem = None
                try:
                    record = self.information_connections.get(owner, provider)
                except ProviderError:
                    record = None
                    problem = "Stored credential needs reconnection."
                rows.append({"provider": provider, "label": details["label"], "docs": details["docs"], "scope": details["scope"],
                             "connected": bool(record), "live_verified": False, "problem": problem,
                             "last_check": self._information_checks.get((owner, provider, (record or {}).get("connection_id")))})
            return {"providers": rows, "public": ["Open-Meteo hourly/current/daily model forecasts", "Frankfurter ECB daily reference conversion", "Openverse image metadata search"],
                    "note": "Stored status only; no network request was made. Public tools require Web for the current turn. Connected providers additionally require native review for each lookup; quotas or separate charges may apply."}
        return self._action(action, allow_during_work=True)

    def info_provider_connect(self, provider):
        def action():
            owner = self._require()
            if provider not in PROVIDERS:
                raise ChatError("Choose a supported information provider.")
            details = PROVIDERS[provider]
            token = secret_prompt("Connect " + details["label"],
                                  details["scope"] + "\n\nEnter a dedicated provider API token. It stays in this account's native Keychain. No request is sent now. Each chat lookup needs Web and a separate native review. You manage any subscription or charges directly with the provider.")
            if token is None:
                return False
            if self.owner != owner:
                raise ChatError("The signed-in account changed. Connect from the current account.")
            try:
                self.information_connections.connect(owner, provider, token)
            except ProviderError as exc:
                raise ChatError(str(exc)) from None
            return {"provider": provider, "connected": True, "live_verified": False,
                    "note": "Credential saved in native secure storage. Use Check provider now to make an explicitly reviewed test read."}
        return self._action(action)

    def info_provider_disconnect(self, provider):
        def action():
            owner = self._require()
            try:
                self.information_connections.disconnect(owner, provider)
            except ProviderError as exc:
                raise ChatError(str(exc)) from None
            self._information_checks = {k: v for k, v in self._information_checks.items() if k[:2] != (owner, provider)}
            return {"provider": provider, "connected": False}
        return self._action(action, allow_during_work=True)

    async def _execute_information_tool(self, owner, call, *, enabled=False, require_current=None, transport=None):
        def current():
            if require_current:
                require_current()
            if self.owner != owner:
                raise ChatError("The account changed. This information lookup was discarded.")
        current()
        if enabled is not True:
            return {"error": "Information lookup needs Web access enabled for this turn."}
        raw_name = call.get("name", "") if isinstance(call, dict) else ""
        name = raw_name.removeprefix("live_info.") if isinstance(raw_name, str) else ""
        provider = TOOL_PROVIDERS.get(name)
        if not provider:
            result = await execute_live_tool(call, enabled=True, transport=transport)
            current()
            return result
        try:
            name, args = parse_call(call)
            record = self.information_connections.get(owner, provider)
            if not record:
                return {"error": "Connect " + PROVIDERS[provider]["label"] + " in Connections before using this lookup."}
            identity = record["connection_id"]
            def same_connection():
                current()
                latest = self.information_connections.get(owner, provider)
                if not latest or latest["connection_id"] != identity:
                    raise ChatError("The information-provider connection changed. Review a new lookup.")
            same_connection()
            review = (PROVIDERS[provider]["label"] + "\n" + PROVIDERS[provider]["scope"] + "\n\nRead: " + name +
                      "\nArguments sent to this provider:\n" + json.dumps(args, ensure_ascii=True, indent=2) +
                      "\n\nThis uses your provider allowance and may incur separately billed charges under your plan. Approve this single bounded lookup? No automatic polling or retry.")
            approved = await asyncio.to_thread(self._confirm_native, "Review information lookup", review)
            same_connection()
            if approved is not True:
                return {"error": "Information lookup was declined. No provider request was sent."}
            result = await execute_live_tool(call, enabled=True, credential=record["token"], transport=transport, request_guard=same_connection)
            same_connection()
            check = {"checked_at": now(), "live_verified": not bool(result.get("error")),
                     "state": "failed" if result.get("error") else "read_succeeded",
                     "note": result.get("error") or "The approved provider read succeeded. This does not prove all markets, competitions or endpoints are covered by your plan."}
            self._information_checks[(owner, provider, identity)] = check
            self._information_checks = dict(list(self._information_checks.items())[-30:])
            return result
        except ProviderError as exc:
            return {"error": str(exc)}

    def info_provider_check(self, provider):
        def action():
            owner = self._require()
            samples = {"finnhub": ("stock_quote", {"symbol": "AAPL"}), "football": ("football_standings", {"competition": "PL"}),
                       "brave": ("search_products", {"query": "laptop", "country": "US"}),
                       "openrouteservice": ("route", {"profile": "foot-walking", "stops": [
                           {"name": "Heidelberg sample start", "longitude": 8.681495, "latitude": 49.41461},
                           {"name": "Heidelberg sample end", "longitude": 8.686507, "latitude": 49.41943}]})}
            if provider not in samples:
                raise ChatError("Choose a supported information provider.")
            name, args = samples[provider]
            result = asyncio.run(self._execute_information_tool(owner, {"namespace": "live_info", "name": name, "arguments": json.dumps(args)}, enabled=True))
            if result.get("error"):
                return {"provider": provider, "live_verified": False, "note": result["error"]}
            return {"provider": provider, "live_verified": True, "checked_at": now(),
                    "note": "The approved sample read succeeded. Coverage and limits still depend on your provider plan."}
        return self._action(action, allow_during_work=True)
