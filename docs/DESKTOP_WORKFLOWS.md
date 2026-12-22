# Desktop workflows

## Pick up a conversation

Try these messages in the same chat.

1. “Review the APRIL desktop release. We need a clean build, a working export and a microphone test.”
2. “Leave the microphone test until last. What else is left?”
3. “Continue with the rest.”

APRIL uses the original request and recent turns when selecting context for short follow-ups. Focused Private requests can also include up to 1,800 characters of complete earlier user instructions in chronological order. This keeps a correction between the original goal and the latest exchange available even after several short follow-ups. The selection is bounded to recent history and can omit long or unrelated messages. “New topic” starts a separate thread of discussion. Keep the chat if you want to continue a task. Explicit saved preferences are separate from the current chat.

When preference autosave is enabled, standalone instructions such as “Always reply in the same language I use”, “Keep replies brief” or “Use tables for comparisons” can qualify. Review saved preferences in Memory. Sensitive, quoted and conflicting statements still require separate handling.

## Resume and verify work

Open **Activity → Outcome review**. Check the next step against its acceptance condition and look at the supporting activity. When a result loses its evidence, any steps relying on it need another review. Existing automatic continuation can pick up eligible work within its limits. A blocked dependency or an uncertain external change needs inspection. Check the provider before repeating an action.

### Repository tasks

1. Open **Repository tasks**. Choose distinct folders for up to three repositories.
2. Use **Prepare dependencies** on a folder with root `requirements.txt` or `requirements-dev.txt`, or `package.json` with `package-lock.json` or `npm-shrinkwrap.json`. Both Python files are included when present. The development file may reference the reviewed base file with `-r requirements.txt`. Shrinkwrap takes precedence over package-lock. Review the proposed program, save it and inspect it. APRIL checks the folder and manifests again before saving.
3. If you want to install the dependencies, run the saved program with Python 3.11 or later in Terminal and review the download prompt. The per-repository path keeps npm install scripts disabled. Recheck readiness afterwards.
4. Select the repositories under **Turn tools** for this request. Specify the order, for example “Run the API checks first. Only test the web client if those checks pass.”
5. To allow one additional repair request per eligible task, enable **Allow one repair and retest** for that repository session. This uses your plan. The option starts off and works in a saved chat. A known failed check can start a follow-up in the same restricted thread. A denied action, an unknown outcome or a second failure stops the loop.
6. Inspect the command results. An unrelated successful command cannot clear a failure. A successful rerun must match the command and working directory. An unidentified failure, an unavailable result or an intentionally nonzero exit may need manual review.

For an exact command, put it in backticks. For example, ask “Run `pytest tests/api` and `npm run build` in the API folder. Continue with the website only after both pass.” Use separate commands. APRIL checks recognizable test, build, lint and type-check commands and their exit codes. A later recorded file edit invalidates earlier passing checks within that task. An unfamiliar wrapper may require review. A zero exit code alone cannot establish coverage. Inspect the test summary and any skipped cases.

Local repository tasks do not publish changes. Use the separate reviewed publication and release controls. For an existing site deployment, **Review and check live pages** accepts one check per line.

```text
/ | Welcome
/about | link: Contact
/contact | field: Email
/contact | button: Send
```

After a reviewed deployment, **Watch for up to 2 minutes** makes up to twelve status reads at ten-second intervals while the release panel is open. Stop watching at any time. This leaves the deployment running. A provider status for the exact commit enables the separate page review. A missing phrase, an incomplete control list or a mismatched result for a requested check records a failed check.

Check the commit shown in the report. A partial list cannot establish that a control is unique. Inspect that page before relying on it. The check does not submit forms.

### Browser and Mac windows

Select the website or applications for the turn. Try “Find the Email, Name and Send controls together. Stop before editing.” APRIL can map up to twelve labels from one snapshot and find matching window titles across the selected apps. Ambiguous or partial matches need a new inspection. Changes still go through the usual review.

## Set up suggestions and choose a route

Under **Intelligence & Usage → Personal assistant**, enable next-step suggestions, choose local hours and optionally include reviews and saved monitor changes. Due reminders come first. Monitor suggestions use the latest recorded result from the last day. Enabling suggestions starts no new monitor or inbox fetch. **View** opens the relevant panel. You can defer a suggestion for 15 minutes or dismiss it for today.

Check the destination above the composer. With API Auto routing enabled, short public questions that fit a limited set of topics can use Free. Shared requests can be used for model improvement and can incur charges. The estimated hold uses the message envelope and maximum output allowance. Actual usage can differ. Questions needing conversation context can use Private credits. Choose ChatGPT explicitly to use your signed-in plan.

The separate **Suggest unfinished chats** option uses local titles, timestamps and status. It can surface an unresolved external action, a failed website check, a paused or failed response after fifteen minutes, or a draft untouched for two to fourteen days. An archived chat is excluded. View opens the chat or the Documents panel. Nothing is sent, resumed or redeployed by the suggestion.

## Review research and exports

Check each flagged figure and possible reversal against the original passage. Word overlap and numeric comparisons can miss paraphrases, units and calculations. Open exported PDF, Word, Excel and PowerPoint files in their target viewers to check line breaks, tables, charts and fonts.

**Response checks** starts on the non-voice group. Choose a category or select a batch of up to ten text cases. Changing groups clears hidden selections. Only **Review and run selected cases** starts a model run with your chosen settings. Tool, file, memory and evidence cases require manual captures. Inspect the actual responses alongside mechanical checks.

### Compare all 94 non-voice cases

1. Open **Response checks**. Choose any saved runs with **Include in comparison**, then **Check coverage**. With no runs selected, the checklist starts empty.
2. Choose **Select missing text cases**. Review the prompts, model and settings before starting. The 40 text cases take four batches of ten when starting from scratch. Refresh and include finished batches before selecting the next one. A selected batch sends no requests until reviewed.
3. **Export missing captures** saves a JSONL checklist. Fill the missing ChatGPT responses and the 54 manual APRIL cases using the original prompts, setup and evidence. Keep each input fingerprint intact. Record the actual model, effort, tools, memory and mode. Manual comparisons also require matching source or environment digests. Leave out unobserved rows. See [response evaluation](../evals/README.md) for the record format.
4. Import the completed rows and select their runs alongside the text batches. Check coverage again. The latest complete capture with the current case definition and matching prompt is used for each side. Different settings or context remain visible as mismatches. A changed prompt requires a new capture.
5. **Save combined review** creates a separate local snapshot. Open it to inspect answers, enter reviews and export the report. A matched pair means the recorded conditions agree. The result still needs evidence and a human assessment. No percentage of overall parity is calculated.

## Optional AI PC

APRIL runs independently of a PC. The separate **Intelligence & Usage → AI PC · one-off question** panel accepts a question of up to 8,000 characters. It sends only the text entered there and fixed model options. It has no access to chat history, files, tools or APRIL credentials. Avoid including private data in the question itself.

The panel expects a trusted Ollama-compatible service at `http://127.0.0.1:11434/api/chat` on the Mac, serving a local model named `april-local`. Set up that alias on your machine before testing. If the service runs on another computer, keep its listener on that computer's loopback interface. With trusted SSH access already configured, you can forward the port from the Mac using your own account and host.

```sh
ssh -N -o ExitOnForwardFailure=yes -L 127.0.0.1:11434:127.0.0.1:11434 user@private-pc-host
```

Check the host and port before sending. The app cannot determine how the service itself stores or forwards requests. **Ask AI PC** sends one request without an HTTP proxy, redirects or cloud fallback. Closing the dialog discards the displayed result. Clearing the panel does not cancel work already sent to the service.

## Check on your Mac

Run `.venv-chat/bin/python -m unittest tests.test_native_ui_startup -v` after
building APRIL. Both Mac CI jobs use this command. It starts an isolated Cocoa
view, checks app discovery and permission state without requesting access,
reopens a temporary project and a 94-case comparison fixture, checks editable
Office files and renders two PDF pages with Quartz. The fixture contains no
model results. A signed-in comparison, visual inspection in Office and actions
in your granted apps still need separate checks.

For Malayalam PDFs, APRIL looks for a compatible local Malayalam font. If
needed, install Noto Sans Malayalam Regular or export a DOCX. Check the
rendered text before sharing.

- Test a follow-up in an existing chat and confirm a new chat starts cleanly.
- Check a granted application with Accessibility enabled, then repeat after closing its window.
- Confirm a changed project manifest invalidates setup review before any file is saved.
- Open each exported file format and inspect the longest row on a narrow window.
- If using the PC, try an innocuous question, close the tunnel and confirm the next request reports an unavailable PC.
