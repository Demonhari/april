"""Native preview and reviewed scheduling controls for local daily briefings."""
import json

from chat import ChatError
from connections import selected_providers
from daily_briefings import DailyBriefings


class DailyBriefingCapabilitiesMixin:
    def _daily_briefings(self):
        value = getattr(self, "_daily_briefing_store", None)
        if value is None or value.store is not self.store:
            value = self._daily_briefing_store = DailyBriefings(self.store)
        return value

    def briefing_state(self):
        return self._action(lambda: self._daily_briefings().state(self._require()), allow_during_work=True)

    def save_briefing_profile(self, spec, expected_revision):
        return self._action(lambda: self._daily_briefings().save(self._require(), spec, expected_revision), allow_during_work=True)

    def prepare_briefing_draft(self, revision, evidence_digest):
        return self._action(lambda: self._daily_briefings().draft(self._require(), revision, evidence_digest), allow_during_work=True)

    def schedule_daily_briefing(self, revision, model, connector, web, when):
        def action():
            owner = self._require()
            if model not in {row["slug"] for row in self.models}:
                raise ChatError("Choose an available model.")
            prepared = self._daily_briefings().prepare(owner, revision, model,
                selected_providers(connector, self.connection_state), web, when)
            if not self._confirm_native("Schedule daily briefing?", json.dumps(prepared["profile"]["spec"], ensure_ascii=False, indent=2) +
                    "\n\n" + json.dumps(prepared["schedule"], ensure_ascii=False, indent=2) +
                    "\n\nDaily recurrence: " + json.dumps(prepared["wall_clock"], ensure_ascii=False) +
                    "\n\nEach run reads current and future records in the selected local categories, plus only the read-only apps and web access listed above. "
                    "Results use ChatGPT plan allowance. The selected instant establishes the daily clock time in the saved briefing timezone. Nonexistent clock times move forward by the transition gap; repeated times run once. "
                    "Changing briefing preferences pauses this schedule. Your Mac must be awake, connected and signed in; running with the window closed requires the separately enabled background agent."):
                return False
            if self._require() != owner:
                raise ChatError("The account changed. Review the briefing again.")
            return self._daily_briefings().create(owner, prepared)
        return self._action(action)
