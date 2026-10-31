# APRIL Claude session diagnostics

## Diagnose a macOS Claude session mismatch without exposing credentials

If `claude auth status --text` in Terminal reports a Claude Pro account but
the APRIL Developer screen reports `not_signed_in`, APRIL's Core API is
running Claude as a separate child process. Do not delete Keychain items,
export OAuth tokens, or turn on paid API fallback.

From a checkout of the same feature branch (Python 3.11–3.13):

```sh
conda activate april-dev-312
python -m scripts.diagnose_claude_auth
```

This read-only comparison invokes only the official CLI `auth status`
subcommands, using two carefully restricted environments. It **never starts
a model**, calls an inference API, prints token values, email addresses,
the CLI executable's absolute path, or outputs raw Claude diagnostics.

- If `same_cli_binary` is false, the Terminal uses a different CLI binary.
- If `terminal_path_login.authenticated` is true but
  `april_path_login_from_terminal.authenticated` is false, the sanitized
  environment likely omits a necessary configuration setting. A custom
  `CLAUDE_CONFIG_DIR` is forwarded only when it is a real owner-controlled
  directory under the user's home and is explicitly present.
- If both are true from Terminal but the APRIL app still reports false, the
  Mac app's different process/Keychain authorization context is a possible
  cause. Check for macOS Keychain prompts for the *official* Claude CLI.
  Avoid globally disabling Keychain/Gatekeeper or copying credentials.
- If both fail, the official CLI status is failing in subprocesses despite the
  interactive CLI login. The interactive auth status alone is not proof a
  background coding task can authenticate.

The Developer page now includes `probe_states.json_status` and
`probe_states.text_status`, which report bounded status codes only. The
existing API-key exclusion and owner approval gates remain in place.
