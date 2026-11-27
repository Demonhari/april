# Conversation-first repository work

Status: implemented (owner decision 2026-11-27, recorded in `AGENTS.md`).

APRIL works on code the way a coding chat does. You talk; she finds the
repository, reads it, changes it and reports back.

```
You:   hey april, look into april git repo. why does a new chat keep old messages?
April: ● Read Demonhari/april
       New chat doesn't clear … (assistant.js:407) … Say "go ahead" and I'll make the change.
You:   go ahead
April: Fix code · ✓ Worktree ✓ Coding ✓ Tests ● Review ○ Land on main
You:   now also reset the composer when that happens
April: (another Fix code run on APRIL, same conversation)
```

## How a message is routed

`services/brain/repo_intent.py` decides, with fixed rules and no model call:

| Message | Action | Target |
| --- | --- | --- |
| "look into / explain / why does / how does / where is / review …" | read | named repo |
| "fix / make changes / add / update / implement / refactor …", or a problem word ("bug", "broken") | change | named repo |
| "go ahead", "do it", "make the change" right after a read | change, with the findings | conversation repo |
| a follow-up that mentions code or the product ("make the drawer wider") | as above | conversation repo |
| anything else ("what's the weather in April?") | normal chat | none |

Repository names come from APRIL itself ("april git repo", "april's code",
"your code", "fix yourself"), registered projects, and the GitHub catalog
(`owner/name`, or the name next to a code noun like "repo", "app", "code").
Common words and a bare "April" never count. Two matches get "Which
repository do you mean?".

## Reading: the explorer

`services/brain/explorer.py` runs `codex exec --sandbox read-only` in the
repository checkout (APRIL's own checkout, a registered project, or a GitHub
repo materialized under the managed folder). The chat shows one status line
("Reading Demonhari/april · 12s"), then the answer. Answers stay in the
conversation; the last one is kept (bounded) so "go ahead" can hand it to the
coder as advisory context.

## Changing: Fix code

Change requests start the Fix code workflow on the resolved repository for that
run only. The saved workflow is not modified. Everything in
`docs/self-healing.md` applies: healing, the approval gate, and auto-land
for APRIL itself when opted in. Unregistered GitHub repositories are
materialized and registered on demand, as before.

## UI

- **Drawer → Repos** lists APRIL first, then registered projects, then your
  GitHub repositories, with search. Picking one sets the conversation's repo.
  Local folders moved under "Local folders (advanced)".
- **The chip** in the top bar shows the conversation's repo ("No repo" when none).
- **Activity line** while reading; **progress strip** for Fix code runs, with
  the step list under Details.
- **Inbox** lists Fix code runs waiting for you, from any conversation.

## API

- `GET /brain/repos?q=`: merged repository choices.
- `GET` / `PUT /brain/conversations/{conversation_id}/repo`: the
  conversation's repo (`{"repo": RepoRef | null}`).
- `POST /chat/stream` accepts an optional `repo` (a `RepoRef`) from the
  drawer selection. New SSE events: `repo_selected`, `repo_activity`.
