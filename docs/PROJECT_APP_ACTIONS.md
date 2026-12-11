# Linear and ClickUp project workflows

Linear and ClickUp now support fixed create, update and comment actions through
APRIL's existing review flow. Connect them read-only in **Setup → Connected apps**
or explicitly enable **separately reviewed actions** when entering a personal
key through the native prompt. Existing connections stay read-only until the
owner reconnects with this opt-in. Credentials remain account-scoped in Keychain.
Select the app for the message before asking APRIL to read its data or prepare
an action.

The model receives only read tools. A proposed action is a data-only payload,
shown for review and bound to one account, connection and one-use review handle.
Native confirmation is required for each external write. Provider permissions
still apply: a Linear key needs the relevant issue or comment permission and
team access; a ClickUp personal token follows its owner's permissions.

## Available actions

| Provider | Action | Exact arguments |
| --- | --- | --- |
| Linear | `create_issue` | `team_id`, `title`, `description`, `state_id`, `priority` |
| Linear | `update_issue` | `issue_id`, `expected_updated_at`, `changes` |
| Linear | `add_comment` | `issue_id`, `expected_updated_at`, `body` |
| ClickUp | `create_task` | `list_id`, `name`, `description`, `status`, `priority`, `notify_all` |
| ClickUp | `update_task` | `task_id`, `expected_updated_at_ms`, `changes` |
| ClickUp | `add_comment` | `task_id`, `expected_updated_at_ms`, `body`, `notify_all` |

For Linear updates, `changes` is a nonempty object containing only the fields to
change: `title`, `description`, `state_id`, and/or `priority`. For ClickUp,
supported fields are `name`, `description`, `status`, and/or `priority`. Omitted
fields are preserved. Use the exact observed workflow-state ID or status name.
Linear priorities are integers from 0 through 4; ClickUp priorities are null or
integers from 1 through 4. An empty `state_id` or `status` on creation selects the
provider's default. ClickUp description clearing requires a single space,
included explicitly in the reviewed payload.

Read the issue/task first and copy its exact `updatedAt`/`updated_at_ms` value
into the expected timestamp. Before updating or commenting, APRIL re-reads the
same record and stops if its identity or timestamp changed. The supported
provider endpoints do not expose an atomic version condition for these
operations: another editor can still race the final check. The review and
receipt disclose that limitation. Every update checks the returned record's
reviewed field values before reporting confirmed success. A receipt describes
the provider's response; it is not a later independent persistence check.

ClickUp creation explicitly enforces required custom fields. If a list requires
fields this adapter cannot supply, the provider must reject the creation; APRIL
does not silently bypass the requirement. Task membership, custom-field edits,
attachments, bulk changes and deletion are outside these fixed action schemas.

Comments, subscriptions and mentions can notify people. ClickUp's
`notify_all=false` does **not** silence notifications to all assignees/watchers.
APRIL shows this before approval. HTTP failures, partial GraphQL responses,
malformed responses, timeouts and uncertain outcomes are never automatically
retried. Inspect the provider's current state before preparing another action.

## Scoped reads and pagination

Linear adds team-scoped issue lists and workflow states, with 20 records per
page and explicit cursors. Detailed issue reads include team, state and
assignee IDs and priority, alongside the observed update timestamp. Search
still searches titles; it is not a claim of full-text issue search.

ClickUp exposes workspace spaces, space folders, folder lists, folderless
lists, list statuses and list-scoped task pages. Hierarchy reads return up to
100 active records with an omitted count because those provider endpoints have
no pagination. Task pages are bounded to 100 records, numbered 0–100, with
`next_page`, `has_more`, and an explicit page-limit flag. Workspace title search
filters one page; continue through `next_page` even if it has no matches.
Descriptions, custom fields, attachments, private configuration and membership
lists are omitted from metadata listings. Existing discussion paging remains
available for both providers.

All provider output is untrusted evidence. Requests use fixed provider hosts,
fixed Linear query/mutation documents and fixed ClickUp routes. No proposed
URL, arbitrary GraphQL document, token or header becomes a model tool argument.

## Validation and references

Offline MockTransport tests cover raw personal-key authentication, exact
requests, returned IDs, timestamp conflicts, strict nested change schemas,
isolated accounts, one-use reviews, pagination and no retries. SQLite tests and
browser workflow tests separately cover the plugin editor. No live provider
mutation or native macOS approval was exercised by these offline tests.

Provider contracts were checked against these primary sources:

- [Linear GraphQL guide](https://linear.app/developers/graphql): personal-key
  authentication, issue creation/update and GraphQL errors.
- [Linear API keys and permissions](https://linear.app/docs/api-and-webhooks).
- [Linear SDK fetching and modifying data](https://linear.app/developers/sdk-fetching-and-modifying-data).
- [Linear's schema reference for comments](https://github.com/linear/linear-node-sdk/blob/master/schema.md).
- [Linear team workflow-state query](https://linear.app/developers/agent-best-practices).
- [ClickUp Create Task](https://developer.clickup.com/reference/createtask),
  [Update Task](https://developer.clickup.com/reference/updatetask), and
  [Create Task Comment](https://developer.clickup.com/reference/createtaskcomment).
- [ClickUp Get Spaces](https://developer.clickup.com/reference/getspaces),
  [Get Folders](https://developer.clickup.com/reference/getfolders),
  [Get Lists](https://developer.clickup.com/reference/getlists),
  [Get Folderless Lists](https://developer.clickup.com/reference/getfolderlesslists),
  [Get List](https://developer.clickup.com/reference/getlist), and
  [Get Tasks](https://developer.clickup.com/reference/gettasks).
