# APRIL plugin package format

Open **Capabilities → Plugin packages → Save example package**, edit the JSON,
then choose **Import package**. Review the instructions, endpoints and digest
before installing. Use **Tools → Instruction skills** to select the installed
skill for a message. Connections are set up separately.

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
a different version. Instructions are limited to 24,000 characters, description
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

The loader is data-only. Generated instructions remain subordinate to the
current request and APRIL's existing scopes/reviews. There are no executable
assets or implicit capability grants, and there is no hosted marketplace.
