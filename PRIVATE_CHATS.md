# Private conversations

APRIL keeps **private conversations in a separate, passphrase-encrypted vault**. Their titles, messages, attachments, saved documents, document revisions, conversation summaries and task receipts stay outside ordinary history and account memory.

Use **Lock chat** to move an eligible saved conversation into the vault. Encryption protects the vault going forward. It cannot erase earlier copies, other branches, exports, separately saved memories, file library entries, remote history or backups.

## Use private chats

1. Sign in to the account whose private conversations you want to use.
2. Open **Chat history options** beside **Chats** and choose **Set up private chats**. Enter a passphrase of at least 12 characters in the native macOS secure dialog, then enter it again. The web page and model never receive the passphrase.
3. Choose **+ Private**. Use the private conversation normally for text, selected attachments, reasoning or web research. The header reads **Private · encrypted · memory off**.
4. Choose **Lock now** when finished. After reopening APRIL, open **Chat history options**, choose **Unlock private chats** and enter the same passphrase to see that account's private titles and conversations again.

Keep the passphrase somewhere safe. APRIL has no recovery key and cannot reset a forgotten passphrase to recover its contents. APRIL does not support changing the passphrase.

The private list can be searched while unlocked. Locked private titles and messages are absent from both lists and search results; the application exposes no locked conversation count. Selecting a stale private conversation ID, document, or attachment cannot reopen the vault.

## Move one conversation

Finish or clear the composer draft and attachments first. End voice, stop device pairing and wait for running work to finish. Each move requires a separate native confirmation. Check the title and content counts before approving.

| In the current conversation | Choose | Result |
| --- | --- | --- |
| Temporary | **Save chat** | Move it into regular history. Search, recall and sync can use it according to your settings. |
| Regular | **Lock chat** | Set up or unlock the vault if prompted. APRIL moves the chat and immediately locks the vault. |
| Private | **Move to history** | Remove vault protection for this chat and return it to regular, potentially unencrypted storage. Opening a private chat alone never does this. |

The move includes messages with their original completion status, message attachments, document revisions, generated images and supported task history. Generated images become accessible again after returning to ordinary history. Project membership, pins, version links, notifications and indexes stay behind. The destination gets a new conversation ID.

A chat with pending follow-ups, linked memories, external action receipts, a coding runtime, scheduled work or other dependent records may be ineligible. **Branch** lets you move a separate transcript up to the chosen message. The original remains in place. Each transfer supports up to 64 MiB and 10,000 rows per record type. Existing document and vault capacity limits still apply.

APRIL verifies the destination before removing the original. If interrupted, check both locations before retrying. Two copies may remain. Until the move completes, assume the original is still accessible as before. When moving into the vault, this Mac records account-specific hashes of former chat IDs to keep ordinary sync and same-account imports from restoring those IDs. Independent shared copies and other devices retain their own history.

## Switch between message versions

Edit a sent message to create a branch. Use the arrows beside the version count to visit the original or a later edit with its replies. The branches remain independent. Navigation covers edits made after this update in the same account, project and storage location. Archived and deleted branches are excluded. Retry on the last assistant message still follows the ordinary retry workflow.

## Locking behavior

Private chats lock after five minutes without user interaction. State polling and incoming model output do not extend that period. An expired session requires another native authentication; a late interaction cannot revive it.

On macOS, native application, session, screen-lock and sleep notifications also request a lock when APRIL becomes inactive, the Mac session becomes inactive, the screen locks, or the Mac sleeps. The sidebar discloses when those native notifications are unavailable. In that case the inactivity lease still applies, and **Lock now** remains available. Closing APRIL or changing accounts also locks the vault. APRIL never persists an unlocked state.

Locking cancels private responses, rejects subsequent callbacks, removes displayed private titles, text, file names, editor content and unsent private drafts, closes review dialogs, and invalidates pending UI results. The last committed partial response is retained in the encrypted vault as an incomplete response. It is not silently resumed when the vault is unlocked.

Switching from a private conversation to a normal conversation clears the private composer's unsent draft and attachments. This prevents those materials from being submitted to a normal conversation by accident.

## Supported scope

Private conversations support Chat and Research, reasoning settings, the automatic workflow router within those modes, native attachment selection, follow-ups, editing and branching, renaming and deleting, private document editing/revisions, explicit file export, and explicit copy. Public web information, public repository reads and bounded local arithmetic can be used without joining an ordinary account store. Research evidence and task receipts use the encrypted private store.

The private boundary disables ordinary account memory, cross-chat recall, project grouping and project exports, sync, shared library imports, assistants, study decks, schedules, remote jobs, background notifications, connected applications, extensions, image generation, voice, desktop/browser control, coding workspaces and Python sessions. These features have shared storage or execution paths that are not part of the private vault. Unsupported UI operations and synthetic model tool calls are rejected in the native application, including calls for tools that were never registered in the private request. Artifact layout inspection is disabled because its external renderers can create plaintext temporary files.

Normal chats continue to use the existing account store, including its existing optional Keychain-backed history encryption. Creating or unlocking a private vault does not migrate or change that store.

## What the protection covers

The vault is an authenticated AES-256-GCM encrypted SQLite snapshot. Its key is derived from the native passphrase using scrypt (`N=131072`, `r=8`, `p=1`) with a random 16-byte salt, then HKDF-SHA256 bound to the verified account identity. Copying the vault files into another account's directory does not make them unlockable with the same passphrase. The passphrase and derived key are not written to the WebView, ordinary SQLite history, logs or Keychain.

The open database lives in memory, with SQLite temporary storage in memory. Successful writes use the existing atomic encrypted-snapshot adapter; streaming snapshots are coalesced and flushed when locking. The vault has the adapter's 256 MiB database limit. Wrong passphrases, malformed configuration, missing files, tampering and uncertain persistence fail closed instead of replacing history or falling back to plaintext. Initial setup activates a complete encrypted directory; it never stages a plaintext database on disk.

An observer of the profile directory can still learn that a vault exists, its file size and update times, and a hash of the account identity. This is local conversation protection, not anonymity or a guarantee against a compromised application, operating system, keylogger, screen recorder or memory inspection. Python and SQLite do not provide a guarantee that previously allocated memory or OS swap can be securely erased.

**Submitted messages and selected attachments still go to the chosen model provider.** Web or repository queries go to their respective services. Provider account policies and retention remain outside the local lock. Files deliberately exported through the native Save dialog and text explicitly copied to the clipboard are outside the vault's protection; locking does not delete those copies. Existing source files selected as attachments remain where the owner originally stored them.

## Verification

Offline regressions exercise real encryption and account-bound key derivation, wrong passwords and tampering, setup/save failures, symlink rejection, revoked store references, inactivity expiry, saved partial responses, attachments/documents/receipts, ordinary search/recall/project-export exclusion, native-prompt cancellation, native-export expiry, and denied shared APIs and synthetic model tools. Composed UI tests cover native-only authentication controls, private mode restrictions, immediate UI clearing, and switching back to a normal chat.

The Linux development environment has no functioning Chromium binary and cannot run real macOS secure dialogs or notifications. A passing offline suite is not a claim of live macOS acceptance. Before a release, run the composed browser tests with `APRIL_REQUIRE_UI_BROWSER=1` and verify on macOS that:

- The secure passphrase fields remain native and cancellation leaves the vault unchanged.
- App switching, screen locking, sleep, five minutes of inactivity, account switching and application restart require another unlock.
- A running private response stops at a lock boundary and remains incomplete after reopening.
- Titles, attachments, editor drafts and dialogs disappear immediately, and stale export/review actions fail.
- Before using Move to history, confirm that ordinary memory, search, project export and sync exclude a unique phrase entered only in a private conversation.
