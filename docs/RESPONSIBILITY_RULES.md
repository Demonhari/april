# Proactive follow-ups and schedule templates

## React to evidence from a recurring check

1. In **Responsibilities**, create an objective such as “Track the release readiness of this repository.” Link the saved work or schedule to inspect. Select **Schedule read-only check** and review the model, app access, web access and first run.
2. The check initially watches for changes. Its first structured observation establishes a baseline. To watch for a phrase instead, open **Schedules** and use **Notification rule** to choose a literal match. A match fires when the phrase appears after being absent, including on the first successful read. Repeated matches do not trigger additional follow-ups until the phrase disappears and reappears.
3. Return to **Responsibilities**, refresh the saved evidence and expand **Add a follow-up rule** on the active check. Choose what to do and approve **Review rule** in the native window.

| Action | Result |
| --- | --- |
| Pause and notify | Pauses when the condition is met and records the update in the Inbox. Desktop notifications use your existing settings. |
| Queue a work item | Creates one saved item with your instructions and a bounded excerpt of the report, then pauses. Start the item yourself with your chosen tools. |
| Analyze the report | Adds a text-only analysis to the same result using your instruction and an excerpt of up to 8,000 characters. Each trigger spends one additional model request. Choose 1–20 triggers. The check pauses after the last one. |

For example, use “List the three biggest release risks and draft a message to the team for me to review” as an analysis instruction. No message is sent. The follow-up cannot use apps, web search, files, a browser or code execution. External actions keep their individual review requirements.

Triggers use complete structured evidence from the existing monitor. Prose from the model alone cannot trigger an action. Local linked records contribute an evidence hash, so use a connected read tool when matching text from a provider. A change in what was read can change the evidence even if the underlying system is unchanged. Check the records in **Activity** and **Open check result**.

The limit counts follow-ups. Your underlying checks continue on the approved cadence until a condition pauses them or you stop the schedule. The check and any extra analysis share the existing 15-minute deadline. Restarting APRIL retains unspent grants for idle checks. Changing the responsibility, recording a review, pausing the check or changing its notification settings clears the rule. Interrupted or failed checks pause and require review. A different app connection also stops the rule. **Remove follow-up rule** leaves the original check active. A queued item stays in Work items.

These rules run on the Mac. The optional macOS agent can run scheduled checks while APRIL is closed. The Mac must be awake and signed in. No server or email delivery service is installed.

## Share an editable schedule

1. In **Schedules**, choose **Prepare shareable template** beside an ordinary one-time or recurring task.
2. Read and edit the JSON before copying it. Remove names, company data and any other sensitive text. Common credentials, links, email addresses and long identifiers are filtered, but automatic filtering can miss private details.
3. Choose **Copy reviewed template** and send the text through a channel you trust. APRIL writes to the clipboard only when you choose Copy.
4. The recipient opens **Schedules → Import a schedule template**, pastes the JSON and chooses **Review as new schedule**. Inspect and edit the task, choose a local start time and select a model, connected apps and web permissions. **Create schedule** opens a separate native review.

Only the title, instructions, repeat interval, watch limit and format identifier are shared. The recipient uses their own account. The first run, app permissions, match phrase, check history, local links and follow-up rules stay with the sender. For a finite watch, the recipient can choose a new match phrase or leave it blank to stop on change. Briefings, memory profile refreshes and linked responsibility monitors depend on private sources and cannot be exported this way.
