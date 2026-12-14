# Using the updated APRIL desktop

Pull the latest main branch and run `./install.sh` on the Mac. This updates the desktop app. Update any private worker and browser host separately. The features below are optional. The saved model pair, recall settings, permissions and counters belong to the signed-in account.

## Use two models in one conversation

1. In a regular saved chat, open **Tools & options → Automatic model switching**.
2. Pick two different models available to your account. Choose **Everyday** for ordinary chat and **More involved tasks** for longer work. Choose **Review and enable** and check the two models in the Mac confirmation.
3. Leave the everyday model selected with **Auto** and **Auto effort**. Submit a short greeting, then a request to work on code or analyze a file. Check the selected model and effort above the composer.
4. To override the pair, select a model other than the everyday one, a specific workflow or a manual effort. To remove the preference, select **Turn off**.

APRIL makes one choice at the start of each eligible message. The choice uses the local workflow, message length, attached materials and tool selections. Work, code, research and multi-app requests can use the second model. APRIL keeps the everyday model if the second one disappears or has a smaller input budget. There is no automatic failover after a request. Private or temporary chats, voice, retries, resumed tasks and schedules keep their own model settings.

Use [Guided Auto](SMART_WORK.md) to review suggestions for extra tools. The model pair grants no app access. With automatic effort, later requests in the same task can adjust the thinking level up to High while the model stays fixed.

## Read the usage dashboard

Open **Usage** in the account menu. Saved chats and supported local schedules contribute to the totals. APRIL shows the last observed remaining requests and tokens for each model when the provider returns a complete rate window. Each reading includes the time observed and disappears at reset. Other sessions may have used some of that capacity since the reading.

The ChatGPT plan percentage is a separate manual entry. The sign-in integration does not supply the live percentage. Use **Manage usage in ChatGPT** for your current plan information. An integration limit, rate limit or suggested retry time can also appear here. APRIL never submits extra requests to measure your allowance.

## Set up other workflows

| Goal | How it works |
| --- | --- |
| Recall older answers and get a suggested next question | [Review the additional memory scope](CONTEXT_UPGRADE.md#search-older-exchanges) and enable local suggestions. Edit each question before sending. |
| Investigate a change across apps | [Create a read-only responsibility](RESPONSIBILITY_RULES.md) and choose the investigation and verification action. Gmail arrival rules check on the approved schedule, at most once an hour. |
| Prepare a document on a schedule | [Connect a Space draft to an eligible schedule](SITE_AND_SPACE_UPGRADE.md#refresh-a-draft-from-scheduled-work). Review drafts before saving or publishing. Live collaboration requires a sharing host. |
| Continue a project from a phone | [Grant up to three additional project runs](PRIVATE_PROJECT_SESSIONS.md#continue-coding-from-the-phone) on an HTTPS worker. Review and publish eligible changes on the Mac. |
| Work with a remote browser | [Start a temporary SSH browser](BROWSER_UPGRADE.md#connect-a-temporary-browser-over-ssh) on a trusted machine. Pause for manual sign-in with an installed password manager. |
| Dictate or locate a control | [Use continuous dictation or a visual guide](VOICE_AND_VISUAL_GUIDES.md) on the Mac. A guide highlights an approved control for up to ten seconds. It takes no action. |
