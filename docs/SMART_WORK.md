# Guided Auto and connected workflows

Rebuild APRIL on your Mac with `./install.sh` from the updated checkout. The desktop installer leaves server, extension, Office and provider setup to you. Keep those components on the same revision when you use them.

## Start in one conversation

Choose **Auto** and open **Tools for the next message**. Turn on **Guided Auto for this chat**. Submit a new message in a regular saved chat. APRIL selects a workflow and, when effort is Auto, chooses a supported thinking level up to High. A manual thinking level takes precedence. The selected model stays the same unless you separately enable [automatic model switching](UNIFIED_DESKTOP.md#use-two-models-in-one-conversation).

For example, a request to check Gmail can trigger a native prompt to add the connected Gmail account. You can decline and edit the draft. Web search, an enabled browser session, the connected image service and an enabled local workspace can also be suggested. No unavailable service is connected for you. For example, asking to compare a GitHub issue with a Gmail thread can propose the two accounts together. All named apps must be connected. If you have manually selected an app, APRIL keeps that selection. The review lists the exact proposed accounts and does not authorize external writes. Adding local work allows restricted operations within the selected folder. Images may incur separate charges.

Guided Auto considers the typed message only for tool additions. Existing selections, automatic web search preferences and action reviews remain in effect. It asks for any extra grants once per task, including its follow-up steps. A new task needs new grants. Changing chats clears the per-chat choice. To make it the default on this Mac, select **Start with Guided Auto when opening a saved chat** and confirm. This saves an account preference. A new task still needs fresh approval for extra tools.

During tool use, APRIL can raise the next model request to Medium or High based on observed rounds, failed calls or the amount of evidence. A follow-up can change the recommended level again. The model and tool budget stay fixed. Open Activity to review **Thinking adjusted** entries. Manual effort settings always take precedence. Explicit retry, scheduled, temporary and private turns do not use this switch.

To inspect prior material before sending, choose **Memory → Preview sources for my draft**. The [context guide](CONTEXT_UPGRADE.md) explains how linked files, historical messages and previous app reads are selected. The task history records source identifiers. Previews can change if you edit the draft, grant an additional account or move the chat.

## Track usage

Open **Usage** in the account menu. The dashboard summarizes completed model requests from saved desktop chats and supported local schedules for today and the last seven and thirty UTC days. Each tool round can require a separate model request. Totals include only reported input and output tokens. Requests with missing counts are identified separately. The dashboard does not count worker requests, private or temporary chats, or charges for separate services.

Set a personal daily token target to show a remaining balance and the next midnight UTC reset. This changes neither your plan nor the model's ability to respond. APRIL keeps counters by account, model and day on this Mac. Opening the dashboard or recording a request removes older counters. Deleting an individual chat leaves the aggregate counts intact.

Under **ChatGPT plan**, check the latest observed request status for each model. A response can indicate an integration limit, a request rate limit or an unavailable allowance. If the provider supplies a valid Retry-After value, the panel shows when to try again. A successful request replaces that model's earlier signal. This is a record of requests made in the last 30 days. It does not infer a subscription reset time or retry a request.

When the provider supplies request or token rate windows, [dated readings](UNIFIED_DESKTOP.md#read-the-usage-dashboard) appear until the indicated reset.

Use **Manage usage in ChatGPT** to see your plan. APRIL cannot retrieve a live remaining balance through its sign-in integration. You can enter a percentage and local reset time from ChatGPT. APRIL displays your entry with its timestamp and drops it at the recorded reset. It never infers the plan balance from tokens.

## Set up the optional features

| Goal | Where to start | What to prepare |
| --- | --- | --- |
| Run work while the Mac sleeps | [Private worker setup](INFINITY_UPGRADE.md) | Existing Linux host, SSH, user services and separate credentials. Project Infinity is one possible host. |
| Continue a conversation across devices | [Linked replies and adaptive tasks](WORKER_UPGRADE.md) | Updated HTTPS worker with a separate device key. Outgoing context requires review. Automatic import is optional. |
| Transfer code or post a PR review | [Coding handoffs and reviews](GIT_UPGRADE.md) | Trusted checkout and handoff passphrase. Posting needs an authorized Mac and one approval per exact comment. |
| Navigate a trusted tab or inspect an app | [Browser controls](BROWSER_UPGRADE.md) | Reload the Chrome or Edge extension and pair it. Use Studio for local layout, CPU and request timing. |
| Edit Excel, Sheets or LaTeX | [Office and article guide](OFFICE_UPGRADE.md) | Install the relevant add-in or bound script. The local article editor works with a supported subset of LaTeX. |
| Review mentions and connect site accounts | [Sites and Space](SITE_AND_SPACE_UPGRADE.md) | For hosted use, provision member accounts, the sharing service and provider callbacks. |
| Find and install workflow updates | [Workflow directory](PLUGIN_PACKAGES.md#save-a-workflow-directory) | A trusted catalog origin and, for signed catalogs, an independently obtained fingerprint. |

## Acceptance checks

1. With a test account and an empty draft, ask for a web search. Decline the added tool. Check that the draft remains. Approve a second attempt and inspect workflow and effort in the task history.
2. Open **Usage**, set a small target and compare the reported totals with the completed requests. Switch accounts and confirm the previous account's numbers are absent.
3. With two saved conversations in one project and recall enabled, preview context, archive the source and send the draft. Check that its identifier is absent in the new run.
4. For a configured worker, try a two-device reply and edit the original chat before import. Confirm that a separate chat preserves the conflicting reply. For a real PR, review the target repository, commit and comment before granting publication.

These checks require your own accounts and hardware. Offline tests use local data, mocked responses and Chromium. They cannot confirm a live provider grant, deployment or native macOS permissions.
