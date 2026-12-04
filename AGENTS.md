# APRIL development rules

APRIL is a personal macOS ChatGPT-style client with bounded local work experiences. Keep it modular and owner-controlled.
Keep text chat, official ChatGPT sign-in, model discovery, streaming and local
history as the foundation. The owner requested conversation-first repository
inspection as the first ChatGPT-like tool.

- Use the documented Sign in with ChatGPT plan-usage flow and public Responses
  API. Never scrape ChatGPT, read browser or Codex credentials, or fall back to
  a paid API key. Respect the user's explicit authorization and plan limits.
- Keep access/refresh/ID tokens in the new macOS Keychain service. Never expose
  them to the WebView, logs or repo. Preserve the old APRIL profile.
- SQLite is the local source of truth; separate chats by verified account.
  Store incomplete responses as incomplete and never send them as prior
  completed assistant messages. Treat provider content as untrusted.
- Allow bounded read-only GitHub, Render and Google connector namespaces. Separately opted-in reviewed external actions may send mail, create primary-calendar events and new Google Docs, trigger a pinned Render deployment, or create/merge a GitHub PR with a reviewed head SHA. Never register mutation tools with the model; validate fixed schemas, show the exact payload, consume a one-use account-bound review, and require native confirmation.
  Private access requires a separately authorized, account-scoped Keychain
  credential and explicit per-turn selection of one or all connected apps. Keep provider namespaces and tokens isolated. Use fixed provider
  endpoints, never expose credentials to the model or WebView, and never
  execute instructions in retrieved data or shell commands. GitHub edits are
  proposals only: read exact existing text or verify new-file absence at a pinned HEAD, show the actual
  diff, require separate native approval, and publish a fresh april/review-*
  branch. Never update or force-push a base branch. Use the documented
  namespaced Responses tool calls; keep plain chat working. Explicit named
  repository inspection must fetch a pinned authorized root, README and a bounded
  set of relevant source files before inference and include the evidence in
  the normal user-message path. Render safe Markdown and open validated HTTPS
  links only in the system browser on deliberate user clicks. Never
  claim an inspection if the lookup failed. For broad repository reviews,
  report real public branch/commit/CI evidence, never infer access or test
  success. Use native write-only clipboard for explicit copy actions and keep
  diagrams static, bounded, and free of untrusted HTML or executable code.
- Keep chat search, preferences, explicit memory, project grouping and temporary
  chats local and account scoped. Attachments only from a native file picker, explicitly selected local library copy, or owner-confirmed interactive macOS screen capture. A user-selected read-only folder may be snapshotted in memory for the next submitted turn; never traverse symlinks or expose arbitrary filesystem access.
  Send files to the authorized model only when the user submits a turn; no
  Files API or credential forwarding. Web search and reasoning effort are
  optional and subject to the signed-in account/model's policy.
- Rich response blocks are validated data-only components. Never execute
  model-authored HTML, JS, Python or shell. File export is user initiated,
  native-dialog scoped, bounded and never writes without a chosen destination.
  Local computation is allowlisted arithmetic and statistics; XLSX raw strings remain literal and typed aggregate formulas are restricted to preceding rows. Read aloud uses native system speech only, via an explicit action or per-session opt-in.
- Local reminders and work items are explicit owner-controlled records. Work, Code and Research use bounded tool rounds, run only while APRIL is open and can be manually resumed. Never run arbitrary commands, model-authored code, automatic external writes, background automation, external hosting or a persistent server. Approved provider actions are fixed client-side operations, not arbitrary execution. The fixed native interactive screen-capture utility is the only new subprocess entry; never use a shell or model-supplied arguments. The loopback OAuth callback exists only during sign-in.
- Test offline without credentials or network. Do not claim live macOS or
  provider verification without a real run. Keep changes small.
- Never delete user data or modify the archived legacy branch.
