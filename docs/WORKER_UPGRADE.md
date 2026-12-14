# Linked conversations and adaptive background work

Update the Mac and your independently hosted worker, then reconnect in Remote work to discover the new options. Keep the worker database on persistent storage. The Mac can sleep while the worker runs. Hosting and worker plan usage still apply. A connection alone starts no work.

## Continue a saved conversation

1. Configure a separate device key on the HTTPS worker. Open its `/phone/` page on your phone. Treat the device key like a password. Anyone with it can read worker results, run tasks and cancel jobs.
2. In a saved Mac conversation, open Remote work, enter your next request and choose a model. Turn off web and app access. Choose **Share and link replies to this chat** and review the outgoing text in the native confirmation.
3. Open the completed job on your phone. Expand **Shared conversation** and review each follow-up. While visible, the page checks for updates every 20 seconds unless you pause it. Drafting a reply pauses these reads.
4. On the Mac, enable **Automatic import** for this connection or import the completed jobs manually in order. Automatic collection includes other completed worker jobs. While APRIL is open and signed in, each check imports up to five results, with parents before replies. Leaving the Mac asleep delays import.
5. Choose **Unlink this chat** to stop appending future replies. Reconnecting also invalidates old links. Imported copies stay local. Remove hosted job receipts separately if needed.

Each handoff shares up to six recent completed plain-text exchanges, limited to 6,000 characters per message and 18,000 total, plus your new prompt. The worker retains this context in job receipts. Later Mac edits stay local until you explicitly share them. Temporary and private chats cannot be linked. Original files, tools and Mac credentials stay on the Mac.

To share a reference with a linked conversation, select a saved file under **Include a saved text excerpt with linked replies** before choosing **Share and link replies to this chat**. Check the file name and up to 4,000 characters of extracted text in the native confirmation. This excerpt can be incomplete. Only approve text you want to share with the worker, its device key holders and the model. The whole request must fit in 32,000 encoded bytes. The optional excerpt is off by default and requires an updated worker connection.

On your phone, open **Shared conversation** to check the excerpt. Replying resends it with the recent conversation and stores another copy. A change to the shared excerpt prevents the reply from appending to the linked Mac chat. To use a newer file, start a new handoff. Unlinking a conversation or removing a local file leaves existing worker copies in place.

APRIL checks the saved transcript and project against the last linked version. Local edits, archived chats, sibling replies and missing parents result in separate conversations, preserving the original. When importing manually, start with the original handoff. A child already imported separately stays there. Partial results require manual review and cannot append to the linked thread.

## Schedule an adaptive task

Choose a read-only task, a first run and a minimum interval between 15 minutes and one day. Under **Limited watch**, select **Let APRIL choose when to check again** and set 1–20 checks. For 21–96 checks, explicitly select **Review an extended task** and approve the additional plan use in the separate confirmation. Each attempt counts. Review the chosen providers, model, web permissions, history window and stop condition before confirming.

For example, monitor an issue and stop when the release is confirmed. With a 30-minute minimum interval, a completed check can end the task or wait 30, 60, 120 or 240 minutes. The result ends with `NEXT STOP` or `NEXT 1`, `NEXT 2`, `NEXT 4` or `NEXT 8`. An absent or invalid decision ends the task. Earlier evidence conditions and attempt limits take precedence. Each check uses up to 4,000 characters of prior completed output. The model cannot change permissions, the task, or the attempt budget.

To accelerate a longer wait, optionally supply the ID of an existing authenticated event trigger for the same worker account. A newly accepted event still starts its separately configured job and can advance the next check after a completed run. It cannot shorten the minimum interval, wake a paused task or pass event content into the adaptive task. Duplicate deliveries do not wake it again. The worker needs the last completed job receipt for an early wake.

Review the next scheduled time and decision in Remote work. Pausing prevents new checks. Cancel an active job separately. Failed and interrupted tasks pause for review. The worker retains the next due time and attempt count across restarts.
