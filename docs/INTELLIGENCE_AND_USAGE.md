# Intelligence & Usage on macOS

The desktop header now has two independent controls. **APRIL** selects the workflow (Chat, Work, Code or Research). The **Auto** button beside it selects where a new typed message goes. You can also open the panel in **Settings → Account → Intelligence & Usage**.

## Connect the two projects

1. Rebuild with `./install.sh` and open the new APRIL app. Sign in with ChatGPT to establish your existing local identity. Your existing ChatGPT model list and chat history remain available.
2. In your API organisation, check **Data controls → Sharing**. Only the dedicated **APRIL-FREE** project should be opted into sharing inputs and outputs. Check that **APRIL** is excluded. Look for the complimentary daily tokens enrolment notice. If there is any doubt about sharing or eligibility, leave Free disconnected.
3. In Intelligence & Usage, scroll to **Project keys**. Connect **APRIL** with its APRIL-MAC key. Connect **APRIL-FREE** with its different APRIL-FREE-MAC key. Match each project in the provider dashboard before pasting. A key name cannot establish its project or eligibility. APRIL rejects a duplicate key across the two slots.
4. Paste secrets only into the native secure macOS fields. Each signed-in account has separate Keychain entries. The panel checks saved keys on first use. You can keep using your existing keys after updating. Remove deletes the local copy. To revoke a key use the provider dashboard. Sign-out does not erase saved keys.
5. Check [Credit grants](https://platform.openai.com/settings/organization/billing/credit-grants). Enter the funds you want APRIL to use for this cycle and your next renewal date. Allow for other usage in the same organisation. Save and confirm the limit. For example, 41 USD produces a 36.90 USD ceiling. Reconfirm the next actual grant when it arrives. A 100 USD grant produces a 90 USD ceiling.
6. Optionally allow Auto to use API projects. Check the label above the composer before pressing Send or Return. This action approves the displayed destination for that message without a second APRIL dialog. Change the destination with the header button. If the route or model changes before submission, APRIL keeps your draft. A missing key, denied request or exhausted budget never starts another route.

## Keychain access

Opening or refreshing Usage does not read project secrets. The first submitted message for each project can trigger a macOS Keychain dialog. If you trust the installed APRIL app and recognise the requested item (`local.april.responses.free` or `local.april.responses.private`), you can choose [Always Allow](https://support.apple.com/guide/mac-help/kychn002/mac) to give APRIL ongoing access to that item. Only enter the login keychain password in the macOS dialog. An app update may require fresh permission.

APRIL reuses each unlocked key in native memory for later messages and tool calls. Signing out, changing accounts or quitting clears those copies. Native Mac lock, sleep and user-switch notifications also clear them. Switching apps leaves them available. Replacing or removing a key in APRIL revokes the old copy. If you edit Keychain outside APRIL, quit and reopen APRIL to pick up the change. Saving a key can check the other project for duplicates.

Denying access stops the send. An HTTP 401 forgets the rejected key in memory without retrying. While macOS asks for access, the composer shows which key it is waiting for. APRIL keeps the draft and blocks duplicate sends until the request is resolved.

## Choose a destination

| Destination | Behaviour |
| --- | --- |
| Auto | Handles simple local commands first. By default, other requests use the signed-in plan. When API routing is enabled in the automatic workflow, a standalone question matching a known public topic can use Free in any regular chat without a project. For example, asking about quantum computing, neural networks and then comparing Python and JavaScript uses Nano, Mini and Mini. A contextual request such as “Compare them” or an unrecognised topic uses Private credits. Check the label and model on each draft. Manual effort, Guided Auto and plan-only tools stay on the plan. |
| Local | Supports expressions such as `(17 + 8) * 3`, `time`, `date`, `list reminders` and `remind me in 20 minutes to stretch`. Confirm new reminders locally. Results appear above the composer and stay out of the transcript. Nothing goes to a model. |
| Free | A single public text message of up to 2,400 characters. No earlier messages, system instructions, project context, memory, tools, files, repositories or connected app data are sent. No automatic follow-ups. Replies remain in local chat history. |
| Private | For plain questions outside projects, APRIL can send just the current text, up to two relevant completed exchanges, custom instructions, manual notes and up to four ranked memory records. The focused path omits older attachments, global search and tool definitions. Other tasks can include full chat context, selected files, authorised tools and relevant memory. A task can use up to 12 API calls, with a fresh budget check for each. Hosted web search, parallel research, browser, desktop, image generation and coding execution remain on their existing paths. |
| ChatGPT | Keeps the existing signed-in catalog, model pair, effort selection and workflow approvals. An unavailable plan or model never falls back to a paid key. |

Private is a cloud destination. The separate encrypted vault, temporary chats, voice sessions, schedules and background workers keep their existing authorisation paths. The keys added here are limited to foreground typed messages. External changes still require APRIL’s existing approvals.

**Free shares data with OpenAI for model improvement.** The local checks recognise some sensitive patterns but cannot identify all private information. Check the composer label and draft. Never send confidential code, personal data or other material you cannot share. Choosing Private for a later message can include prior history from the same conversation. Use a new chat when you need separate context.

## Personal assistant

- In a standard chat with Auto or Local selected and no attachments or tools, try **Remember that my time zone is Europe/London**. This explicitly saves a memory for the current project or, outside a project, your account. It can inform later model replies that use memory. Read it locally with **What do you remember about my time zone?**. **Forget my time zone** checks the exact name and asks for confirmation before deletion. Open Memory to resolve conflicting values. Deleting a record leaves prior chat messages intact.
- Ask **What’s on my agenda?** for overdue and remaining local reminders today plus queued work with satisfied dependencies. In **Intelligence & Usage → Personal assistant**, turn on suggestions and set the hours in local time. The empty composer shows one reminder due within the hour or an available task. Snoozing for 15 minutes and dismissing for the day affect the suggestion only. These controls do not schedule or start work.
- Start an on-device voice session and optionally select wake listening. Say **Hey April, what’s on my agenda?** or pause for up to five seconds after the wake phrase. **April**, **Hi April**, **Hello April** and **OK April** also work. With wake listening enabled, say **Hey April, end voice** to stop. A local answer uses native speech. Use typed commands to manage personal memories. Other spoken requests still use the selected plan and authorised tools.
- In **Capabilities → Selected Mac apps**, grant access to up to four running apps. Open **Window workflows** and enter part of a title. Run a local search, or select focus to bring matching windows forward in order. APRIL checks up to 30 windows per app. Focus requires exactly one visible match per app in that set and a native review for each window. If a review fails or an action has an uncertain outcome, inspect the apps before starting again. Earlier steps can remain applied. **Keep for this session** adds a shortcut. Disconnecting revokes the grants and clears the shortcuts. No window content is sent to a model by this workflow.

## Check your setup

- Try `2+2` on Local. The result should be 4 and the API counters should stay unchanged.
- Choose Free in a new chat and send a short public question. Check the sharing notice before sending, then check the response label. In [API Usage](https://platform.openai.com/usage), select APRIL-FREE and inspect the data sharing incentive tier for both input and output. Stop using Free if it is billed unexpectedly.
- Choose Private with a short non-sensitive test. Verify the APRIL project records the request. The response label shows observed tokens and estimated cost. **Review again** restores the draft for explicit submission.
- Check the grant and actual charges in the dashboard. No billing settings are changed by APRIL.

## How budgets work

- Daily local ceilings are 2,250,000 shared Mini/Nano tokens and 225,000 advanced tokens, resetting at 00:00 UTC. Both are 90% of the advertised 2.5 million and 250,000 allowances. There is no automatic overflow. Use only if your organisation qualifies. Tool usage is excluded from the sharing incentive.
- The API credit ceiling expires at the start of the selected renewal date UTC. APRIL pauses API use until you confirm the next grant. Editing an active cycle retains existing spending. This avoids assuming that a new grant was credited. The ChatGPT subscription allowance stays separate.
- Each request reserves a conservative amount in the local SQLite store before transmission. Charges assume standard rates and ignore cache discounts. Documents and images reserve the full model context at applicable rates until usage arrives. Reasoning is included in output. A stream without reliable final usage keeps its reservation. The dashboard displays holds, per-model totals, per-turn activity and warnings at 80%.
- Public calls are estimated as complimentary when eligible. APRIL cannot observe your organisation’s complete bill, sharing configuration, usage on other devices, or usage from other projects. Free usage can be charged if the programme changes, a request crosses the provider quota, or the project is misconfigured. The panel shows estimated savings only for Free calls with reported usage. It separates pending Private reservations from estimates based on completed usage. Both estimates ignore caching discounts. A positive account balance is required.
- Set provider-side spend limits where available, check for existing paid balances and leave auto recharge off if you want to avoid extra charges. Project and key limits can be delayed and may reset on different dates. The local controls do not cover other apps, audio, image generation, or previously connected services.

Rates and eligibility are pinned to the dated GPT-5.4, Mini and Nano snapshots in `intelligence_budget.py`. If model support changes, review the [sharing terms](https://help.openai.com/en/articles/10306912), [credit terms](https://help.openai.com/en/articles/20001626) and [pricing](https://developers.openai.com/api/docs/pricing) before revising the allowlist. No API keys or prompts go into the budget ledger.
