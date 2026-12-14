# Preview combined context

Enable conversation recall and turn on **Refresh context from relevant chats, linked project files and previously read app data** under **Memory**. Approve the setting in APRIL.

1. In an ordinary saved chat, write a draft of up to 12,000 characters.
2. Choose any connected app you want to include in the composer. Leaving the selection empty excludes previous app reads.
3. Open **Memory** and choose **Preview sources for my draft**. Review the excerpts, source labels and identifiers. Close Memory to clear the preview and return to the draft.

The preview runs locally. It does not send the draft, invoke the model or query an app. APRIL resolves follow-up questions against the current chat and checks the sources again when you send. Editing the draft, changing a connection, archiving a source chat or changing project permissions can change the result.

## Scope and limits

Combined context uses the signed-in account and the current project. Ungrouped chats share an ungrouped scope. Temporary chats, private chats, archived chats and the current chat are excluded as source chats. This preview covers only the additional combined context. Custom instructions, reviewed memories, conversation history and independent project retrieval have separate controls.

Each match contains up to 400 characters. By default APRIL selects up to six distinct excerpts by relevance, reserving space for each source type with a match. It applies the local sensitivity and memory opt-out filters. These filters cannot detect every private detail.

| Identifier | Source and bound |
| --- | --- |
| m followed by a message ID | Up to 240 prior completed user messages of up to 6,000 characters each, with a total candidate budget of 360,000 characters |
| a followed by a work step ID | Up to 60 completed app reads from completed runs over the past 30 days, each up to 12,000 characters, recorded after opt-in for a selected, unchanged connection |
| f followed by a file ID and @offset | Up to eight matched passages from linked files with retrieval enabled for this project |

The **Context sources** work step stores identifiers for the excerpts selected at send time. It does not store a second copy of the excerpts. Turning off combined context clears the app-read index. Existing work records, saved chats and linked files retain their own histories.

## Expand recall and rank sources

With combined context and conversation recall enabled, select **Expand recall and refresh project recaps** in Memory and approve the expanded scope. This setting applies separately to each account on this Mac.

- Ask “Catch me up” or “Give me a project overview” to include recent user statements about goals, deadlines, decisions and progress. The list is rebuilt when you preview or send. Treat earlier statements as historical context.
- Expanded recall examines up to 1,800 eligible user messages with a 720,000-character candidate budget, up to 120 reads from currently selected and unchanged apps over the previous 30 days, and the same linked project files. Older messages are filtered by the terms in the request. Up to 16 excerpts of 400 characters each can be sent. Other personalization and retrieval controls still operate independently.
- Choose **Preview sources for my draft** and set any match to **Prefer when relevant**, **Default ranking** or **Lower priority**. The preference changes the order of matching excerpts in combined context. It does not exclude a source. Archiving a chat removes it from combined retrieval. Editing a draft or changing an account invalidates a stale preview.
- The Mac keeps up to 500 source rankings as project-scoped fingerprints and weights. These values stay out of model input. Disabling expanded recall or combined context clears the rankings. No live app query runs as part of the preview.
