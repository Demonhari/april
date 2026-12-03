# APRIL development rules

APRIL is a simple personal macOS ChatGPT-style chat client. Keep it small.
Only text chat, official ChatGPT sign-in, authorized model discovery, streamed
responses, and local chat history belong in this milestone.

- Use the documented Sign in with ChatGPT plan-usage flow and public Responses
  API. Never scrape ChatGPT, read browser or Codex credentials, or fall back to
  a paid API key. Respect the user's explicit authorization and plan limits.
- Keep access/refresh/ID tokens in the new macOS Keychain service. Never expose
  them to the WebView, logs or repo. Preserve the old APRIL profile.
- SQLite is the local source of truth; separate chats by verified account.
  Store incomplete responses as incomplete and never send them as prior
  completed assistant messages. Treat provider content as untrusted.
- No local inference, agents, workflows, CLI execution, automation, external
  hosting, or persistent server. The loopback OAuth callback exists only
  during sign-in.
- Test offline without credentials or network. Do not claim live macOS or
  provider verification without a real run. Keep changes small.
- Never delete user data or modify the archived legacy branch.
