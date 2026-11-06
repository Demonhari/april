# APRIL personal Mac preview: DMG and update workflow

This is a **same-Mac, unsigned, unnotarized preview**, not a production release.
It packages APRIL source and Python dependencies, but its Python virtual
environment still references the Python installation on the machine that built
it. A DMG built on another Mac must **not** be assumed portable to yours. The installed application uses pywebview and an embedded Python Core. A missing
native WebView runtime is a startup blocker: it does not silently start a
browser or local API listener.

## Build and install on the original Intel Mac

Use a Python 3.11–3.13 environment (such as `april-dev-312`). From the
reviewed feature branch (even if you have unrelated uncommitted changes):

\`\`\`sh
conda activate april-dev-312
./install.sh --doctor
./install.sh --preflight   # builds a temporary, isolated runtime
./install.sh
\`\`\`

The third command builds `dist/APRIL-<commit>-x86_64-<unique>.dmg`, verifies it with
\`hdiutil verify\`, and writes a SHA-256 sidecar. Drag APRIL.app to the
**Applications** link inside the DMG (the current user's \`~/Applications\`).

An alternative first-time installation is \`./install.sh --install\`, which also
places the bundle under \`~/Applications/APRIL.app\`.

**Quit APRIL before updating**. Local edits may remain in your checkout;
APRIL will not stash, reset or include them in the installed bundle. Then use:

\`\`\`sh
./update.sh
\`\`\`

It only fast-forwards the checked-out branch and installs an updated, verified
app; if an incoming commit would overwrite your local edits, Git refuses the
pull and APRIL leaves the existing app untouched. For a detached,
already-reviewed checkout use `./update.sh --no-pull`.
It refuses to replace a different application's bundle ID and backs up a
previous APRIL preview into \`~/Library/Application Support/APRIL/backups\`.
It never force-resets files or merges branches.

User memory, project settings, models, and secrets are stored separately under
\`~/Library/Application Support/APRIL/personal-preview\`. A first-run profile is
initialized with random owner-only tokens and a **hosted** backend. The interface can
open without GGUF models or cloud credentials, but live chat cannot answer
until an authorized AI connection is verified. Updates never overwrite its
existing configs, agent prompts, or \`.env\`.

If an app is blocked by Gatekeeper, use macOS's normal **Privacy & Security**
review for unsigned apps you built yourself. Do not disable Gatekeeper globally.
A signed/notarized public release requires Apple Developer credentials and
separate verification; none are configured here.

## Acceptance evidence

GitHub Actions is not a release prerequisite for the personal Mac app. Run
the commands on the actual Mac to verify the bundle and installation. The
packager copies committed HEAD into a temporary detached worktree, so dirty
local files are preserved and never silently included in the DMG.

After installing, open \`~/Applications/APRIL.app\`; check for the existing
APRIL native assistant interface. Check that the runtime is **hosted** and
that a verified Claude API connection or explicitly selected, verified
Claude Code subscription is available for chat. Use Settings → Voice → Read replies aloud to play answers through the
selected installed macOS voice without hosted TTS. Voice input still requires
a configured STT provider and target-Mac acceptance. If it does not open,
inspect your private
\`~/Library/Application Support/APRIL/personal-preview\` profile without
sharing token values. The live Claude/Codex workflows, phone/browser bridge,
voice inference, Apple signing, and notarization remain separate release gates.
