# Run APRIL on an existing Linux host

Project Infinity can host an APRIL worker if it provides a trusted Linux machine with SSH and persistent storage. The installer targets a separate, unprivileged Linux account. It leaves the Infinity application and its repository untouched. A managed service without SSH or systemd user sessions needs a different deployment. See [remote worker options](../REMOTE_WORKER.md).

## Before setup

- Verify the host fingerprint independently and add the verified entry to your Mac's SSH known hosts. Use the standard port and public key authentication. APRIL ignores SSH configuration aliases, disables forwarding of your agent and rejects unknown host keys.
- Prepare a dedicated account with Python 3.11 or later, venv with ensurepip, tar, systemd user services, loginctl and access to Python package downloads. Keep port 8769 private. The worker binds to loopback.
- Have a separate authorized server-side ChatGPT plan token and a new, unique 32–256 character URL-safe worker key ready. Use a password manager to generate and store the key. A read-only GitHub token is optional. Never copy the Mac's sign-in credentials to the server.
- Check the trusted APRIL checkout on your Mac. The program transfers the listed source files from a committed revision. Review the list, including any custom Python modules, for sensitive content.

## Install

1. Select your chat model. In **Hosted read-only work**, enter the actual address in the form `ssh://april@host.example`. Open **Set up a private worker on an existing Linux server** and save the setup program. It contains the address, hashed owner namespace and selected model. Saving it never contacts the host.
2. From the root of your APRIL checkout in a private terminal, preview the source list and revision. Adjust the saved path as needed.

   ```sh
   python3 -I ~/Downloads/april-infinity.py
   ```

3. Run the same command with `--install`. Check the displayed destination and revision again. Approval starts the compatibility checks, upload to `~/april-private` and dependency installation. Enter the independent credentials in the private terminal and review the separate service confirmation. The desktop app receives the worker key through its existing native connection prompt only.
4. If the status shows `Linger=no`, approve lingering to start this user's services on boot and keep them running after logout. It applies to **all** services for the dedicated user. Host policy may require administrator assistance.
5. Use **Connect** with the same SSH address and worker key. Submit a small read-only job and check its receipt. Only work explicitly submitted to the server can continue while the Mac sleeps. The host must stay online and credentials must remain valid.

## Operations

Run `python3 -I ~/Downloads/april-infinity.py --status` to check lingering, service enablement and service activity over SSH. This checks systemd only. Confirm account authorization in APRIL. Rotate expired credentials on the host and restart the user service.

The installer refuses an existing setup. If interrupted, inspect the source directory, `~/.local/share/april-worker` and `~/.config/systemd/user/april-worker.service` before retrying. After canceling during the credential prompts, you can resume on the host from `~/april-private` with `.venv/bin/python scripts/setup_worker.py --start` if no configuration or unit has been created.

Pause schedules and cancel outstanding jobs before disconnecting. To stop future service starts, run `systemctl --user disable --now april-worker.service` on the host. Saved job data, credentials and per-user lingering remain until separately removed or revoked. Disconnecting the Mac alone leaves the worker running.
