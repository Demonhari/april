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

## Search older exchanges

Under **Memory**, turn on combined context and expanded recall. Select **Include older messages and completed APRIL replies** and review the separate native prompt. This adds a longer search to the combined preview and to new ordinary messages. Your existing expanded recall preference alone leaves this option off.

For example, if a previous answer explained why the Quartz build needed a custom index, try “Why did we need an index for Quartz?” in a different saved conversation in the same project. Choose **Preview sources for my draft**. An identifier beginning with **r** marks an unverified APRIL reply. Review any details from previous work before sending. Prior answers may contain sensitive material, mistakes or stale claims. They never grant tools or create approved memories.

The additional search examines up to 10,000 completed messages of up to 12,000 characters each, with an eight-million-character scan limit. It prioritizes messages matching several query terms. It checks both a reply and its immediately preceding user request for opt-outs and potentially sensitive text. It skips unpaired replies. This screening is imperfect. The limit of 16 combined excerpts still applies. Only source identifiers are recorded in the task history for this selection.

Turning off this option, expanded recall or combined context ends the longer search. Disabling expanded recall or combined context also resets this option. The separate conversation recall feature can still find earlier user and assistant messages. Turn off conversation recall in preferences to stop both paths.

## Get an editable follow-up question

In **Tools & options**, enable **Suggest completions and follow-up questions locally**. When a saved chat ends with a completed reply and the composer is empty, APRIL may suggest a question. For example, a failed check can prompt a question about how to verify a fix. Suggestions use local rules and fixed wording in English, Malayalam, Tamil or Hindi. They do not make a model request or copy instructions from a reply.

Click a suggestion or press Tab in the empty composer to edit it. Press Escape or choose **Dismiss** to hide it. Sending the message remains a separate step. The automatic suggestion skips temporary, private and archived chats, incomplete turns, long exchanges and detected sensitive content.
