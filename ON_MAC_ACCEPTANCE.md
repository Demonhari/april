# APRIL 2.2 live acceptance

These checks establish behavior that offline tests and unsigned CI builds cannot
establish. Run them on the intended Mac and account after updating the checkout.
Record the commit, macOS version, architecture, audio device, model and observed
result. Do not record tokens, private provider responses or microphone audio in
the repository. A skipped check remains unverified.

## Start and setup

1. Run `./run.sh`, sign in through the official ChatGPT flow, and send a short
   text request. Verify streaming, Stop and saved history after reopening.
2. Open Setup. Opening it should show stored readiness without contacting every
   provider. Select a connected app and use Check connection. Confirm its live
   result and time; a disconnected/revoked grant must not show a successful read.
3. In a disposable project with known dependencies, export the setup program.
   Review its source and exact commands in Terminal before proceeding. Declining
   either review must install nothing. Changing a manifest after export must
   invalidate the program. Confirm ordinary dependency setup does not enable
   network or escalation inside the coding runtime.
4. Enable the supported coding runtime for that folder and run the Setup smoke
   request. Review actual command exit codes and source changes. If the required
   protocol or sandbox is unavailable, the app must explain the requirement.

## Independent work and publication

1. Start a bounded research task with Keep working enabled, then start a second
   text chat. Both should update independently. Stop one from Running tasks and
   verify the other continues. A failure in one chat should stay in that chat.
2. Choose a short time/segment limit and confirm partial output remains marked
   incomplete at the deadline. Cancellation may need an open native dialog to
   be dismissed while the worker cleans up; late approval must not perform the
   abandoned action. Closing APRIL must not silently restart paid work later.
3. Run a meaningful test in the disposable coding project, review the exact
   source diff and publish through the normal reviewed branch workflow. Reopen
   Publication history and refresh CI. Its commit must match the published
   commit, and missing check permissions must remain explicitly incomplete.

## Voice

1. Use the built application so macOS can present its microphone and Speech
   permission prompts. Start turn-based voice in a supported on-device locale.
   Confirm recognition, reply playback, Interrupt and End voice. Denying Speech
   permission or choosing an unavailable locale must not use cloud transcription.
2. Start Spoken interruption with the Mac microphone/speakers. Check voice audio
   should show native voice processing and recent input buffers. Speak over a
   long answer and confirm playback stops, the opening interruption words remain,
   and only the voice chat is cancelled. Silence and echoed reply audio should
   not submit a new request. Repeat in a noisy room and with the intended headset.
3. Enable session wake gating. Speech without “April” or “Hey April” should not
   submit a request; a correctly prefixed request should. Ending the session
   must stop listening. This feature does not install a background wake service.
4. Change or disconnect the audio device during a session. The app must stop and
   explain the route change instead of continuing with unverified echo handling.
   Confirm an unrelated Read aloud click cannot replace active voice output.

## Sources, artifacts and images

1. Link an ordinary PDF longer than 120 pages to an opted-in project. In Evidence,
   search for a known passage, paginate results and read a known later page by
   range. Check the reported hash, page and truncation against the source.
2. Ask for a multilingual preference to be remembered. Check the exact source
   quote in Memory, reject it, and confirm it is absent from active memory.
   Approve a harmless replacement and confirm its source is retained.
3. Create a document and an editable custom-layout slide deck. Review the actual
   exported pages through every batch, then Save this exact file. Compare hashes
   and inspect the result in the intended Office/PDF app for clipping, missing
   fonts, spreadsheet calculations and editable shapes. Rendering is not itself
   proof that every page was visually inspected.
4. With a separately configured Images account, paint a region on a harmless
   reference image and prepare the edit. There should be no paid request until
   sending and native approval. Decline once; then approve the exact prompt and
   inspect whether the returned image follows the region/sketch. Record model
   behavior and billing entitlement separately from transport success.

## Browser, desktop and hosted results

1. On a disposable test form, approve an exact multi-field-and-button workflow.
   Change a reviewed control before approval and confirm no stale action runs.
   Test a canvas click from a fresh screenshot; a changed screenshot, form field
   or unapproved origin must be rejected. Confirm control/text pagination reaches
   a known item beyond the first excerpt.
2. Grant a harmless native app. Start a reviewed action, press Stop while its
   native review is pending, then dismiss/approve the old dialog. The action must
   remain revoked and require a newly enabled app grant before another run.
3. If a remote worker has already been independently provisioned, submit one
   read-only test job, enable automatic result import, and confirm one completed
   conversation appears. Repeated checks must not duplicate it. Pause collection
   or reconnect during a delayed response and confirm the obsolete result is not
   imported. Worker hosting, credentials and server-token rotation remain separate
   setup steps described in `REMOTE_WORKER.md`.

Use Diagnostics for content-free environment information when reporting an
issue. Native signing/notarization for distribution needs the owner's Developer
ID and remains separate from a successful local acceptance run.
