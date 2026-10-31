# APRIL personal Mac preview: DMG and update workflow

This is a **same-Mac, unsigned, unnotarized preview**, not a production release.
It packages APRIL source and Python dependencies, but its Python virtual
environment still references the Python installation on the machine that built
it. A DMG built on another Mac (including GitHub Actions) must **not** be
assumed portable to yours. The native GUI attempts the existing pywebview
desktop and falls back to a browser if that integration is unavailable.

## Build and install on the original Intel Mac

Use a Python 3.11–3.13 environment (such as \`april-dev-312\`). From a
**clean checkout of the reviewed feature branch**:

\`\`\`sh
conda activate april-dev-312
./install.sh --doctor
./install.sh
\`\`\`

The second command builds \`dist/APRIL-<commit>-x86_64-<unique>.dmg\`, verifies it with
\`hdiutil verify\`, and writes a SHA-256 sidecar. Drag APRIL.app to the
**Applications** link inside the DMG (the current user's \`~/Applications\`).

An alternative first-time installation is \`./install.sh --install\`, which also
places the bundle under \`~/Applications/APRIL.app\`.

**Quit APRIL before updating**, then from a clean checkout on its tracked
branch use:

\`\`\`sh
./update.sh
\`\`\`

It only fast-forwards the checked-out branch and installs an updated, verified
app. For a detached, already-reviewed checkout use \`./update.sh --no-pull\`.
It refuses to replace a different application's bundle ID and backs up a
previous APRIL preview into \`~/Library/Application Support/APRIL/backups\`.
It never force-resets files or merges branches.

User memory, project settings, models, and secrets are stored separately under
\`~/Library/Application Support/APRIL/personal-preview\`. A first-run profile is
initialized with random owner-only tokens and a **simulated** backend, so it can
launch without GGUF files or cloud credentials. Updates never overwrite its
existing configs, agent prompts, or \`.env\`.

If an app is blocked by Gatekeeper, use macOS's normal **Privacy & Security**
review for unsigned apps you built yourself. Do not disable Gatekeeper globally.
A signed/notarized public release requires Apple Developer credentials and
separate verification; none are configured here.

## Acceptance evidence

The GitHub Intel macOS workflow may build and verify a native DMG, but that
artifact uses the CI builder's Python installation and is **not** the
same-Mac installer. Run the commands on the actual target Mac to verify an
installable image for your machine.

After installing, open \`~/Applications/APRIL.app\`; check for the existing
APRIL dashboard in native mode or the browser fallback. Check the runtime
shows **simulated**. If it does not open, inspect your private
\`~/Library/Application Support/APRIL/personal-preview\` profile without
sharing token values. The live Claude/Codex workflows, phone/browser bridge,
voice inference, Apple signing, and notarization remain separate release gates.
