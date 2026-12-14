# APRIL plugin package format

Open **Capabilities → Plugin packages → Create plugin** to author a package in
the visual editor. Fill in its ID, version, name and instructions; optionally
add provider IDs and MCP connection recommendations. **Save draft** keeps an
incomplete form locally for this signed-in account, without installing a skill.
Saved drafts can be resumed after closing APRIL. Each save checks the last saved
revision, so an old editor cannot overwrite a newer draft. Up to 50 drafts are
kept per account. Before closing or switching away from unsaved changes, save
them or choose **Discard changes**; discarding editor changes keeps saved drafts.

Use **Review plugin** to validate the complete package. An update shows exact
before/after field values, including the instruction text. Native confirmation
installs the reviewed package as a local instruction skill. Select that skill
through **Tools → Instruction skills** for a message. Connections are set up
separately. You can also save an example JSON package, edit it externally, and
choose **Import package**.

```json
{
  "schema_version": 1,
  "id": "personal.research",
  "version": "1.0.0",
  "name": "Source-backed research",
  "description": "A reusable evidence review workflow.",
  "instructions": "Inspect selected sources, cite material findings and distinguish evidence from inference. Use only tools selected for this turn.",
  "extensions": [],
  "providers": []
}
```

Required fields are `schema_version`, `id`, `version`, `name` and `instructions`.
The ID is a lowercase name such as `personal.research` or `project-review`.
Version has three numeric components, for example `1.2.0`. Changed content needs
a newer version. An older version can only be restored from exact retained
version history through a separate review. Instructions are limited to 24,000 characters, description
to 500 and name to 80. The complete UTF-8 file must not exceed 128 KB. Duplicate
JSON keys and unknown fields are rejected.

An optional connection declaration has this shape:

```json
{
  "id": "notes",
  "name": "My notes service",
  "endpoint": "https://your-service.example/mcp",
  "authentication": "oauth",
  "tools": ["search_notes", "read_note"]
}
```

Place it in the `extensions` list after replacing the example endpoint with a
service you intend to use. Up to six connection declarations and eighty distinct
recommended tools per connection are supported. Authentication is `none`,
`bearer` or `oauth`. Endpoints use HTTPS, or explicit localhost HTTP with a port.
Inline credentials, queries/fragments, shell commands, hooks and downloads are
not supported. Never put credentials in instructions or JSON; enter them only
in the existing native secure credential flow.

The optional `providers` list contains supported built-in IDs such as `github`,
`gmail` or `calendar`. A recommendation is a setup hint, without tool grants.
Local readiness compares saved endpoint metadata and allowed tool names. It
does not perform a request or verify credentials. Use explicit provider checks
and actual reviewed MCP reads to establish live access.

An installed package owns one normal instruction skill. Updating checks the
package revision and the managed skill revision. If the skill was edited
separately, first remove the package; the edited skill is retained. Restore uses
an available historical manifest through the same preview/native review flow.
Export writes a credential-free manifest to a native-selected destination.
The installed package records its SHA-256 digest and whether it came from the
visual editor, an imported filename, an unverified catalog snapshot, or a
historical restore. Catalog installs retain the catalog source and digest.
These records describe local provenance; they do not authenticate a publisher.
Exported manifests remain portable data-only packages, without local account
IDs, draft records, credential records or permission grants.

The loader is data-only. Generated instructions remain subordinate to the
current request and APRIL's existing scopes/reviews. There are no executable
assets or implicit capability grants. The [optional marketplace](../deploy/marketplace/README.md)
can distribute reviewed instructions and suggested built-in provider IDs.
Use **Discover workflows → Community marketplace** to open an operator's
HTTPS origin in your browser. Loading a downloaded file and installing a
reviewed skill remain separate steps.

## Open a side panel

1. In a regular conversation, open **Capabilities → Manage plugin packages → Discover workflows**. Under **Package type**, choose **Interactive panels** and review the bundled **Writing brief panel**. Install it after checking the instructions and field definitions.
2. Choose **Open side panel** on the installed package. The controls sit alongside your conversation. Labels and choices come from the package author. Never enter passwords, keys or private details in a form you do not trust.
3. Enter an editing goal. Optionally open a local TXT, MD or JSON file in the native picker. Files up to 32 KiB open as UTF-8 text. APRIL displays JSON and Markdown as text without rendering, interpreting or validating their contents.
4. To keep edited text, choose **Review copy** and **Choose new file**, then select a new filename and confirm. Existing files stay unchanged. The text editor may normalize line endings and remove a UTF-8 byte order mark.
5. **Include this text in the chat draft** starts off. **Review chat draft** shows the exact form data to add. **Add to message** appends that preview to your draft. Select any desired skill and tools separately and check the draft before sending.

Panel contents are temporary. Closing the panel or changing chats or accounts clears them. The panel cannot contact its author, fetch URLs or execute code. A changed package, removed skill or edited skill invalidates the panel. Save a copy before updating the package.

### Create a panel

Choose **Create plugin → Interactive panel**. Add up to twelve fields, choose a file mode and review the resulting package. Each field has a unique lowercase ID starting with a letter, a label, a type and a required checkbox. IDs support digits and underscores. Only choice fields accept an options list. The optional `panel` object in the JSON manifest follows this format.

```json
{
  "file": "edit",
  "fields": [
    {"id": "goal", "type": "paragraph", "label": "What should change?", "required": true},
    {"id": "style", "type": "choice", "label": "Style", "required": false, "choices": ["Brief", "Detailed"]}
  ]
}
```

File modes are `none`, `view` and `edit`. Supported field types are `text` (200 characters), `paragraph` (2,400 characters), `integer` (up to nine digits), `toggle` and `choice` (two to twenty options). The total chat draft from a panel is limited to 32,000 characters. File-only panels are supported. Settings define controls and never contain completed form values.

## Browse and share assistants

Open **Assistants → Browse assistant marketplace** or filter **Package type** to **Assistants** in **Discover workflows**. Try **Study guide** offline or load a community directory. Review the instructions, knowledge notes and recommended tools. After installing a template, choose **Create local assistant** and approve the copy. You can select or edit it under **Assistants**. Changing or removing the package later leaves this independent profile unchanged. No default or access permissions change.

Follow these steps to contribute your own assistant.

1. Save its current profile in **Assistants**. Use a public-facing name of up to 80 characters.
2. Open **Capabilities → Manage plugin packages → Share an assistant**. Choose the assistant, enter a unique public ID such as `personal.tutor`, and set the package version. Keep the knowledge checkbox off unless every note is intended for publication.
3. Choose **Review public package**. Examine all text for sensitive content. Only the name, description, instructions, suggested tool names, optional notes and package metadata belong in the export. The package contains no automatic account or chat history export. Saving the unencrypted JSON requires a native confirmation and a new filename. A changed profile requires a fresh review.
4. To publish, open the [community marketplace](../deploy/marketplace/README.md) in your browser, choose **Submit a package**, select the exported JSON, enter a category such as `assistants`, review the full text and confirm submission. A curator must approve it. Anyone who can access a published listing can save a copy.

The optional `assistant` manifest field contains `knowledge` and `recommended_tools`. It uses the package name, description and instructions for the other profile fields. Assistant instructions and knowledge are each limited to 12,000 characters. Upgrade both the marketplace and desktop clients before distributing packages with new fields. Older clients reject catalogs with unfamiliar fields.

## Save a workflow directory

1. Open **Capabilities → Manage plugin packages → Discover workflows → Community marketplace**.
2. Enter the public HTTPS origin without a path, query or credentials. For signed catalogs enter the 64-character SHA-256 fingerprint of the publisher's public key. Obtain it independently. A blank fingerprint means the publisher is unverified.
3. Choose **Save directory** and confirm. This saves one origin and optional fingerprint per account on this Mac without contacting the host.
4. Choose **Check for updates** and review the URL. APRIL fetches one public `/catalog.json` snapshot, rejects redirects and checks the configured signature. The snapshot is limited to 512 KB and 50 instruction packages.
5. Filter by **Show updates and changed packages only**. Review the version, instructions, signing status, integrations and new providers. Select **Review catalog package** and approve an installation only if you trust it. Connections and tool grants remain separate.

**Forget directory** removes the saved origin and fingerprint and clears the current snapshot and pending review. Installed workflows remain available. **Open marketplace in browser** only opens the address. The environment setting below remains an independent way to load a catalog.

## In-app discovery and built-in integrations

Set `APRIL_MARKETPLACE_ORIGIN` in the desktop app's environment to a trusted
public HTTPS origin with no path. Restart APRIL. Choose **Browse configured
marketplace in APRIL** to review the exact URL and fetch its public
`/catalog.json` snapshot. The request sends no account credentials and
does not follow redirects. A signing fingerprint requires a signed catalog.
The bundled marketplace service serves unsigned snapshots. Review every package
and provider recommendation separately. An operator can allow specific public
MCP endpoints with `APRIL_CATALOG_MCP_ENDPOINTS`.

A version 1 package may include an optional array of distinct built-in
`integrations`. Use the editor checkboxes or select from these values.

- `require_connections` checks whether the recommended providers and configured tools are selected for the turn. Missing requirements stop submission.
- `count_links` records the count of distinct HTTPS links in a finished answer in Activity. It neither visits links nor saves their addresses in this step.
- `browser_panel` allows the owner to enter the installed package ID in the updated browser side panel. The native confirmation identifies the skill and digest. Browser side chat has no app grants.

These rules apply to the managed skill at its installed revision. Resolve any
local skill edits before using them. Use a new package version to change or
remove integrations. Arbitrary scripts and executable hooks remain unsupported.
