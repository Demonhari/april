# APRIL 2.6: broader information, connected work and real-time audio

Version **2.6.0**, build **20600**. This release extends the existing desktop
assistant without replacing its ChatGPT sign-in, account-scoped local data or
explicit tool selection. Existing chats, memory, assistants, study cards and
work receipts remain in the same stores. New API connections are optional.

## Delivered workflows

| Area | What now works | Where to use it |
| --- | --- | --- |
| Connected discovery | One bounded search across up to four selected apps, using the existing account and read routes. Results expose provider/source IDs, excerpts, dates, pagination, read-next arguments, failures and actual search coverage. Each underlying read consumes the normal tool budget. | Select relevant connected apps for the turn; ask to find information across them. |
| Task coordination | Guidance can preserve several intents in one request, order dependent phases, recognize available capabilities and require evidence before claiming a result. | Ordinary Work, Code and Research requests. |
| Follow-up context | Short follow-ups expand local retrieval from completed user messages in the same chat. Existing memory/recall/project switches and account boundaries still determine what can be retrieved. | Continue a conversation with a revision or follow-up. |
| Live information | Hourly weather, decimal currency reference conversion, licensed image discovery, optional stock quotes, football results/standings and place/product discovery. Cards retain source links, timestamps, coverage and unknown values. | Enable Web for the turn; configure optional keys through Live information providers. |
| Local maps | A coordinate overview with pan, zoom and reset for sourced places. Opening an external map remains a deliberate action. | Place-result cards with coordinates. |
| Data work | Exact-key joins across two selected immutable datasets with cardinality checks, duplicate/unmatched counts, bounded output and source hashes; sorting and quality diagnostics; native review/export controls. | Data analysis or selected dataset tools. |
| Artifact inspection | Checks the actual exported bytes for workbook cell/type/chart preservation, editable slide objects/notes/bounds, DOCX structure and PDF text/glyph indicators. Findings can be converted into page review comments. | The existing artifact export and review workflow. |
| Website release | Creates a hashed static-build package and optional Render blueprint; deploys an already configured matching service after exact-source publication, successful CI and one-use review; checks the resulting live commit. | Coding workspace → website release controls. |
| Real-time audio | Separately enabled speech-to-speech audio with native echo cancellation, spoken interruption, microphone mute, visible end controls and a bounded session lifetime. | Voice → Real-time audio. |

Search metadata is a lead, not the full document. The model is instructed to read
relevant originals before making substantive claims. A failed source is reported
as failed; an empty response is not silently treated as exhaustive coverage.
The client does not create new provider permissions or bypass reviewed actions.

## Optional information providers

Public weather, reference exchange rates and image discovery need Web selection
and network availability. Finnhub, football-data.org and Brave require separate
provider keys. Enter them in native secure dialogs; no key field is present in
the WebView. Each optional keyed lookup discloses its provider and exact query
for native review, including the possibility of consuming the provider allowance.
Connection identity is rechecked before each request and after its result.

Provider coverage, quotas and licensing remain provider-specific. Currency rates
are dated reference rates. Football is the supported sports feed. Stock quotes
are limited to verified supported US listings. Product discovery does not verify
price, availability, delivery or checkout. The coordinate overview has no street
tiles or route engine. Opening a result or image does not establish a reuse right.

See [INFORMATION_PROVIDERS.md](INFORMATION_PROVIDERS.md) for precise endpoints,
official documentation and setup requirements.

## Real-time audio setup and behavior

1. In **Voice → Real-time audio**, choose **Connect audio key**. Enter a dedicated
   OpenAI API key in the native secure field. It is stored in a separate,
   account-specific Mac Keychain entry.
2. Choose Marin, Cedar or Coral, and a 5-, 15- or 30-minute session limit.
3. Choose **Start real-time audio** and approve the exact native disclosure.
   This uses `gpt-realtime-2.1` and separate API billing. ChatGPT sign-in and the
   Images API key are not reused.
4. Allow microphone access when macOS requests it. APRIL verifies the service's
   accepted audio settings before opening the microphone. Unsupported native
   echo cancellation stops this mode; it does not switch modes automatically.
5. Speak normally. Spoken interruption stops queued playback and truncates
   unheard output in the remote conversation using completed native playback
   buffers. Cancelled response IDs suppress late audio and captions.
6. **Mute microphone** prevents further microphone transmission and discards
   queued input. A response already in progress can still play. **End real-time
   audio** stops capture/playback and closes the connection. The persistent
   banner provides an End control outside the dialog.

The session is separate from saved chats: no chat history, memory, files or
connected apps are forwarded. Use APRIL's existing on-device voice conversation
for those workflows. Cloud audio is sent to OpenAI; APRIL stores neither raw
audio nor captions in its database or diagnostics. This statement concerns
APRIL's local storage, not the provider's data policies.

The native transport has a one-second unsent-input budget, bounded playback and
event sizes, a fixed TLS endpoint, no redirects or environment proxies, and no
automatic reconnect. Device changes, rejected settings, incomplete responses,
network failures or queue overflow stop the session. A new connection requires
another explicit start. The feature is protocol-tested offline; actual device
compatibility, interruption quality and latency require an on-Mac acceptance run.

References: [Realtime conversations](https://developers.openai.com/api/docs/guides/realtime-conversations),
[voice activity detection](https://developers.openai.com/api/docs/guides/realtime-vad),
[Realtime client events](https://developers.openai.com/api/reference/resources/realtime/client-events).

## Data, artifacts and website deployment

See [DATA_ARTIFACT_SITE_WORKFLOWS.md](docs/DATA_ARTIFACT_SITE_WORKFLOWS.md) for exact
join semantics, export diagnostics and release/deployment review requirements.
Diagnostics identify concrete structural issues and preserve evidence. They do
not certify visual fidelity in every Office application. Inspect the exported
pages and editability in the target application before delivery.

A website package is a real local artifact. A prepared deployment is a review
proposal. A successful API submission is a deployment request. APRIL reports a
live result only when provider status and the deployed commit support it. New
hosting accounts, paid resources, domains and credentials still need real setup.

## Verification and remaining boundaries

The regression suite exercises parser limits, exact arithmetic, cross-account
isolation, scope revocation, stale result rejection, cancellation, interrupted
audio, source-bound reviews, artifact bytes and native bridge contracts with
offline fixtures. CI retains the required Chromium interaction tests, isolated
preview runtime smoke test, and Intel/Apple Silicon application build checks.
Mac permissions and live provider behavior cannot be proved by mocked tests.

This release does not supply ChatGPT's private system context, trained model
weights, hosted account infrastructure, mobile clients, public collaboration
backend, live co-editing, continuous camera understanding or a provisioned cloud
coding machine. The existing remote worker remains independently hosted and
read-only. Installing client code does not create service entitlements.

Use the expanded [response evaluation cases](evals/README.md) for real matched
captures and human review. Test counts, model names, structural diagnostics and
source presence do not establish a product-wide ChatGPT parity percentage.

## Update

Quit APRIL, update the existing checkout with `git pull --ff-only origin main`,
then run `./update.sh` or build with `./install.sh`. Reopen the newly built app.
The new microphone privacy disclosure is included in the packaged application.
No live keys or credentials are required to install or run the offline tests.
