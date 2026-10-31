# APRIL Cloud preview — beginner setup

**Read this first:** this is a private implementation preview, not a completed all-device
assistant. Use a new test workspace and harmless sample files. Keep the existing local
APRIL installation and `main` branch unchanged. The precise limitations and remaining
phases are in [cloud-edition.md](cloud-edition.md). Do not expose APRIL publicly.

## A. What you need

An Oracle Always Free account with available ARM capacity, a Cloudflare account on
Workers **Free**, a Tailscale Personal account, and your own phone/computers. Account
identity/payment verification, accepting terms and OS permissions must be done by you.
Do not send passwords, private keys, tokens or invitations to ChatGPT or commit them.
No Firebase, paid domain, GPU, app-store purchase or paid build service is required for
this preview. Hardware, electricity and internet/mobile data are not made free.

### 1. Create only the free Oracle server

1. In Oracle Cloud, choose your home region carefully; it cannot simply be changed later.
2. Open Compute -> Instances -> Create instance. Name it `april-cloud`.
3. Select **Ubuntu 24.04 LTS ARM64**. This provides Python 3.12; APRIL supports 3.11–3.13.
4. Choose **VM.Standard.A1.Flex**, 2 OCPUs and 12 GB RAM, only when the console marks it
   Always Free eligible. Start with a 50 GB boot disk, staying within your account-wide
   storage allowance. Do not select a GPU, paid replacement shape or premium disk.
5. Save the generated SSH private key securely. Do not put it in the APRIL repository.
6. For setup SSH, allow port 22 only from your own current public IP. Do not open ports
   8765, 8766 or 8780 to the internet. Retain a tested recovery login before changing SSH.
7. Review the cost/eligibility summary before creating. If the eligible shape is unavailable,
   stop. Trial credits and a paid replacement are not this £0 plan.

Oracle may reclaim qualifying idle free instances. Do not create artificial load to avoid
reclamation. Keep independent backups. Verify the current Always Free documentation.

### 2. Create the Cloudflare token

1. Sign in to Cloudflare and keep Workers on the **Free** plan.
2. Open Workers & Pages / Workers AI, then the REST API setup instructions.
3. Record your 32-character Account ID.
4. Create a Workers AI API token using the documented template (account-scoped Read/Edit
   permissions). Do not use the unrestricted global API key.
5. Save the token in your password manager. It will be entered invisibly in the server
   console; it never goes in the phone app, source files or chat.

APRIL's internal budget is conservative but does not verify provider billing state.
The Free provider limit is also shared with other applications on that account.

### 3. Install Tailscale on the server and phone

Connect to the new Ubuntu server from Terminal. Replace the placeholders; do not copy
`YOUR_...` literally:

```sh
chmod 600 ~/Downloads/YOUR_ORACLE_KEY.key
ssh -i ~/Downloads/YOUR_ORACLE_KEY.key ubuntu@YOUR_ORACLE_IP
```

Use Tailscale's official Linux installation instructions. One reviewable installation path is:

```sh
curl -fsSLo /tmp/tailscale-install.sh https://tailscale.com/install.sh
less /tmp/tailscale-install.sh
sudo sh /tmp/tailscale-install.sh
sudo tailscale up --hostname=april-cloud
sudo tailscale serve --bg http://127.0.0.1:8780
```

The service is not running yet, so a temporary backend error is expected. Follow Tailscale's
sign-in/HTTPS prompts. Copy the displayed **HTTPS .ts.net origin** (for example
`https://april-cloud.example.ts.net`, with no path). Do **not** enable Funnel.
Install Tailscale on your phone and computers, sign in to the same personal tailnet, and
connect. Limit tailnet membership/access to your own approved devices. You do not need a
purchased domain. Keep the app connected when accessing APRIL away from home.

## B. Install the private preview on the server

### 4. Download the implementation branch

Run these commands on the **Ubuntu server**, not on your Mac:

```sh
sudo apt update
sudo apt install -y git python3-venv
sudo git clone --branch feature/april-cloud-devices --single-branch https://github.com/Demonhari/april.git /opt/april
cd /opt/april
git log -1 --oneline
sudo python3 -m venv /opt/april/.venv
sudo /opt/april/.venv/bin/python -m pip install -e '/opt/april[security]' -c /opt/april/constraints-dev.txt
sudo useradd --system --user-group --home-dir /var/lib/april-cloud --shell /usr/sbin/nologin april
```

Review the exact commit and CI results in GitHub before installing. The root-owned source
and virtual environment must not be writable by the runtime `april` user. A pre-existing
`/opt/april` or user is not a reason to delete anything; inspect rather than overwrite.

### 5. Initialise a NEW cloud profile

```sh
cd /opt/april
sudo /opt/april/.venv/bin/python -m services.cloud.admin init   --origin https://YOUR_APRIL_HOST.YOUR_TAILNET.ts.net   --account-id YOUR_32_CHARACTER_CLOUDFLARE_ACCOUNT_ID
```

Type `FREE` when asked to confirm the account plans, then paste the Cloudflare token into
the hidden prompt. The command creates a separate home under `/var/lib/april-cloud/home`
and encrypted secrets. It refuses to overwrite existing initialization. No old APRIL
memories are uploaded. No models are downloaded. Never work around a failure by setting
production to development or enabling an unsandboxed override.

### 6. Start the three services

```sh
sudo cp /opt/april/deploy/cloud/april-*.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now april-runtime.service april-core.service april-gateway.service
sudo systemctl status april-runtime april-core april-gateway --no-pager
curl http://127.0.0.1:8780/health
sudo tailscale serve status
```

All three services must be active. Gateway liveness returns `production_verified: false`
on purpose; liveness is not completed acceptance. Services may still require corrections
revealed by real cloud/model testing. For diagnosis:

```sh
sudo journalctl -u april-runtime -u april-core -u april-gateway --since '10 minutes ago' --no-pager
```

Redact secrets, invitations, personal content and addresses before sharing diagnostics.
Do not open the backend ports publicly to fix a connection problem.

## C. Put APRIL on the phone

### 7. Create one controller invitation

On the server:

```sh
sudo /opt/april/.venv/bin/python -m services.cloud.admin invite controller
```

Copy the displayed single-use invitation privately. It expires after ten minutes.
Every phone/browser gets its own invitation; do not reuse a consumed one.

### 8. Connect from the phone

The immediately available cross-platform route is the web client:

1. Turn on Tailscale on the phone.
2. Open the private HTTPS .ts.net address in the browser.
3. Paste the controller invitation, name this client and connect.
4. Use the browser menu's Install/Add to Home Screen option where supported.
5. Send a harmless chat. Confirm the answer actually comes from the configured model.

For Android, a native client is in `apps/android`. Use only the debug-preview APK produced
by the branch's successful Android build, or build the reviewed source in Android Studio
with JDK 17, Android SDK 35 and Gradle 8.11.1. No paid Expo/cloud build is required.
A debug APK is NOT a signed production release. Android distribution/developer-verification
requirements depend on device/region; follow the official personal-testing path where
applicable. Do not disable platform protections. A stable personal release needs your own
retained signing key; never commit it.

In the native app, enter the private HTTPS server and a new controller invitation.
Set a phone PIN/password before approving tasks. Grant the microphone only when using
Record. Recording is foreground-only, limited to 30 seconds. Stop, review the transcript,
and press Send. Enable Speak Replies only after installing an offline English TTS voice
in the phone settings. No always-listening wake word or background push is included yet.

The web preview stores its token for the browser session. Disconnecting clears the local
copy but does not revoke the server identity. Revoke lost/old clients through the server.
Do not share the server's Cloudflare token with either client.

## D. Connect your Mac safely

### 9. Make a separate agent checkout and test folder

Open **Mac Terminal**. Keep the current APRIL checkout untouched. Check Python first:

```sh
python3 --version
```

Use Python 3.11, 3.12 or 3.13. Python 3.9 from an old Conda environment is not suitable.
Then:

```sh
git clone --branch feature/april-cloud-devices --single-branch https://github.com/Demonhari/april.git "$HOME/april-cloud-agent"
cd "$HOME/april-cloud-agent"
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[security]' -c constraints-dev.txt
mkdir -p "$HOME/APRIL-Workspace"
printf 'Hello from my APRIL test workspace.
' > "$HOME/APRIL-Workspace/hello.txt"
```

Install/connect Tailscale on this Mac too. Do not select your whole home directory,
Downloads, SSH folder or a private client repository as the agent workspace.

### 10. Issue a restricted worker invitation

On the **server**:

```sh
sudo /opt/april/.venv/bin/python -m services.cloud.admin invite worker   --capabilities system.info,files.list,files.read
sudo /opt/april/.venv/bin/python -m services.cloud.admin public-key
```

Keep the invitation and public signing key available privately. On the **Mac**:

```sh
cd "$HOME/april-cloud-agent"
.venv/bin/python -m apps.device_agent.main enroll   --server https://YOUR_APRIL_HOST.YOUR_TAILNET.ts.net   --workspace "$HOME/APRIL-Workspace" --name 'Hari Mac'
.venv/bin/python -m apps.device_agent.main run
```

Enter the invitation when asked. Create the requested local encryption passphrase and
retain it securely. Compare the server signing key against the server-console value before
typing `MATCH`. The local identity is encrypted outside the repository. Starting the agent
requires its passphrase; unattended autostart is not implemented. Keep this terminal open
and the Mac awake during testing. Ctrl+C stops the agent. Do not run it with sudo.

### 11. Complete the first phone-to-device test

1. On the phone, open Devices and refresh. `Hari Mac` should be online.
2. Request System Information, then open Tasks and refresh.
3. Read the exact device/action details and approve (native app asks for phone unlock).
4. Refresh until the result says succeeded and includes actual system information.
5. Ask APRIL in chat to read `hello.txt` from `Hari Mac`. It should create a proposal,
   not claim success. Approve the exact read, then inspect its task result.
6. Ask APRIL to inspect that task's result. Confirm it quotes the real file, not a guess.

A task can remain waiting while a device is offline. Approvals expire. No action should
silently move to another device. After a disconnection, an uncertain task must be reviewed;
it is not automatically repeated. Stop the agent and inspect the device before reconciling
unknown side effects. There is deliberately no remote arbitrary command escape hatch.

### Windows and Linux

Linux uses the same dedicated workspace flow. On Windows, use Python 3.12 and the
`.venv\Scripts\python.exe` executable, but issue a worker invitation granting **only
`system.info`**. Windows filesystem/GUI automation and native untrusted-code isolation are
not implemented in this preview. Do not promise Windows read/write parity based on a
Python unit test running on Linux.

## E. Operating and recovering the preview

### Emergency stop and revocation

The phone's Emergency Stop prevents new dispatch. It cannot undo an OS action that already
ran. Resume only after inspecting the task/device state, from the server console:

```sh
sudo /opt/april/.venv/bin/python -m services.cloud.admin status
sudo /opt/april/.venv/bin/python -m services.cloud.admin revoke DEVICE_ID
sudo /opt/april/.venv/bin/python -m services.cloud.admin resume
```

`resume` asks you to type `RESUME`. It is not available to the model. Revoke a lost phone,
then remove it from Tailscale as well. Do not paste the status output publicly if it
contains identifying device names.

### Quotas and bills

Use the phone's Usage screen. On exhaustion, new model work stops; no paid fallback is
selected. Manual task/status/approval controls still work. Check the actual Oracle and
Cloudflare dashboards too. An application quota is not a cloud-provider billing cap.
No automatic provisioning is included, and the code cannot guarantee costs on a paid
account. Do not upgrade to make a failed request succeed.

### Encrypted recovery export

This preview creates/validates backups but does not yet implement automatic upload,
retention, or full restore. Do not entrust irreplaceable data to it before a real restore
drill is implemented and passed. Store recovery exports outside the Oracle account.

On the server, choose a NEW backup filename outside `/var/lib/april-cloud`:

```sh
sudo systemctl stop april-gateway april-core april-runtime
sudo /opt/april/.venv/bin/python -m services.cloud.admin backup /root/april-preview.april-backup
sudo systemctl start april-runtime april-core april-gateway
sudo /opt/april/.venv/bin/python -m services.cloud.admin verify-backup /root/april-preview.april-backup
```

Use a new strong passphrase and keep it separately. A successful decrypt/checksum result is
not a completed restore test. Copy the encrypted export off-account through your approved
secure transfer method. Never share the backup or its passphrase in chat.

### Updates and rollback

Do not blindly `git pull` onto a live data directory. Back up, record `git rev-parse HEAD`,
stop the services, review the new commit/dependency changes and test against a copy first.
Keep the previous source commit and backup. Signed automatic updates are not implemented.
Removing the cloud preview must not delete the original local APRIL installation.

## Final acceptance checklist

Before using sensitive data, demonstrate genuine model output, correct tool routing,
phone microphone release on backgrounding, exact-action approval, forbidden-path denial,
offline behavior, task reconciliation without duplicate effects, revoke/stop behavior,
quota failure without billing, cloud restart persistence, and a real independent restore.
Tests involving real services/devices remain unverified until actually performed.

Official operator references are linked in `cloud-edition.md`. This document is a setup
runbook for the code provided, not a claim that every planned phase is complete.
