# Desktop workflows and verification

Updated 12 December 2026. These changes extend the macOS client and its optional read-only worker. Existing accounts keep their setup. No new service starts automatically.

See also [desktop review and recovery](DESKTOP_REVIEW_AND_RECOVERY.md) for newer linked Live, Git and large-file options.

## Changes you can try on a Mac

| Workflow | How to try it | What to verify |
| --- | --- | --- |
| Search and apps | In Auto, ask for current information. Choose the one-message search suggestion or turn on automatic web search for this chat. Mention a connected app to see its shortcut. | The suggestion alone sends nothing. Only chosen app permissions reach the turn. Automatic search ignores historical text, private and temporary chats, and resumed work. Disable it when working offline. |
| Project recall | Enable conversation recall. Complete one exchange, open another saved chat in the same project and ask to continue. | Local context includes a bounded historical excerpt with source message identifiers. Archived and incomplete responses are excluded from this handoff. Turning recall off removes it. |
| Documents and code archives | Attach up to ten files. For a ZIP, ask which original paths were sampled. | Local files are limited to 32 MiB each, images to 19 MiB each and the encoded batch to 46 MiB. A ZIP contributes a listing of up to 120 eligible paths and up to 80 excerpts. It stays in memory without extraction. Hidden, generated, suspiciously named and oversized entries can be omitted. Review the archive before sending. Connected downloads retain their separate 8 MiB bound. Model, context, library and portable-project limits still apply. |
| Images | With the separate Images connection and Images selected for the turn, ask for an animated GIF. Choose Name reference on a generated image for later use. | Review the billing prompt. A GIF uses 512 × 512 frames, 2–16 frames and 20–2,000 ms per frame in 10 ms increments. A saved reference or edit preview of an animation uses its first frame. Reattach the named local copy explicitly in another chat. |
| Recording analysis | Type a question and choose Recording in an ordinary chat. Choose an audio or video source and review the request. | The picker does not submit anything. Video results separate sampled frames, read windows and uncovered time. Selecting a gap drafts another question. A new request requires review. Recordings require a separate API connection and FFmpeg tools. |
| Voice | Connect the separate audio API, then select GPT-Live in Voice. | The Live transport requests client delegation, disables session storage and checks the model and PCM settings before opening the microphone. The independent mode has no task backend. Use linked Live for reviewed tasks or Realtime for direct app reads and manual turns. Test native audio, interruption, mute, end and denial on the target Mac. |
| Local code | In Coding workspace, export a pinned checkout with optional dependency review. Inspect and run it in Terminal. Select the folder, enable Local work and choose a repair limit for a message. | Checkout and dependency downloads require separate confirmations. Root npm lockfiles and Python requirements are checked against the pinned Git objects. npm lifecycle scripts and Python source builds remain disabled. The additional repair turns require a saved chat, a fresh checkpoint, a recognized failed test on unchanged captured Git source, and the same execution grant. Denial, uncertain or stale evidence, a repeated failing source or the selected maximum stops automatic repair. Inspect the actual final test receipt. |
| Deployed website | Enter checks such as `/about \| Our team` or `/contact \| button: Send` under Observe live pages. Use `field:` or `link:` for other labels. | Up to twelve reviewed observations check the exact URL, tab and frame. Control checks look for one enabled, unambiguous match in the bounded snapshot. No form submission or account action is performed. |
| Office | Ask for an edited copy with a replacement in a simple Word table cell, an Excel color scale, or a change to a uniquely named slide text box. | Inspect the proposal and export the reviewed copy. Word requires exact existing text and one unmerged, simple run. Excel requires a numeric range. PowerPoint positioning uses slide percentages. Check the result in the target application. |
| Space | Save two revisions. Load history and compare an earlier revision. Add a review note, reply and resolve it. | The comparison shows at most 5,000 lines per side and 24,000 output characters. It identifies image data by digest. Notes preserve the original revision across edits and stay local to the account. A stale reply requires a fresh view. |
| Research | Audit citations from saved reads. | The audit separates supporting hosts from contrary evidence, flags repeated quotations and warns about single-host support. Confirm source independence manually. |
| Evaluation | Import real paired responses with the same setup and input. Score the requested criteria on both surfaces. | Matching timed pairs get median durations and a paired difference. Nearest-rank p95 appears at 20 timed pairs. Rubric counts require matching current response hashes, all requested scores and evidence on both sides. No product-wide score is inferred. |

## Optional automation

The [worker configuration](../REMOTE_WORKER.md#signed-github-and-slack-events) now accepts scoped, signed GitHub and Slack event delivery. The [inbox configuration](../deploy/remote-worker/EMAIL_SETUP.md#optional-document-and-image-analysis) can enable bounded Office, PDF and normalized image input. The server needs independently provisioned credentials, a public HTTPS endpoint and durable storage. No webhook payload changes the task or supplies code to run.

## Verification scope

Run `APRIL_REQUIRE_UI_BROWSER=1 ./verify.sh` with the dependencies and Playwright Chromium installed. Tests use controlled transports and fixture media. They cannot establish access to a particular model, actual paid billing, real microphone quality, provider webhook registration, live performance or output equivalence with ChatGPT.

Running the desktop app still requires macOS. Public account hosting, a distributed coding environment, simultaneous multi-user editing, a public app marketplace and continuous camera capture remain outside this implementation. No personal API credential, hosted instance, production traffic or signing identity is included.

## Integration references

- [Live WebSocket sessions](https://developers.openai.com/api/docs/guides/voice-websockets)
- [Image generation and GIF settings](https://developers.openai.com/api/docs/guides/image-generation)
- [GitHub webhook verification](https://docs.github.com/en/webhooks/using-webhooks/validating-webhook-deliveries)
- [Slack request verification](https://docs.slack.dev/authentication/verifying-requests-from-slack/)
