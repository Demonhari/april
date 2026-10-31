# APRIL Developer Mode — local proposal-only preview

The new local Developer page supports creating an explicit task, inspecting and approving a bounded source snapshot, and requesting review-only Claude and Codex proposals. It does not run generated code, edit original repositories, commit, push, or deploy. It does not expose coding actions to cloud/phone clients.

The personal Intel Mac DMG and safe updater are implemented in `install.sh`, `update.sh`, `scripts/macos_preview.py`, and `apps/macos_preview/launch.py`, with a GitHub Intel macOS packaging workflow. They are **unsigned, not notarized**, and contain a venv tied to the builder Mac's Python; verify the DMG on the actual owner Mac before installation.

See `docs/developer-preview-guide.md` for developer-mode opt-in, project size limits, tool restrictions, provider subscription login acceptance gates and remaining implementation. See `docs/personal-mac-preview.md` for installation and update instructions.

The original local APRIL defaults and cloud/device approval policies are preserved. `main` remains unchanged; PR #2 is a review preview, not a production-approved release.
