# Information snapshots and provider setup

APRIL can fetch structured information through documented, fixed HTTPS APIs.
Enable **Web** for the submitted turn. Provider connections are separate from
ChatGPT sign-in and do not change the text model's authorization or billing.

## Available reads

| Tool | Source and requirements | Returned evidence and limits |
| --- | --- | --- |
| `search_locations` | Open-Meteo / GeoNames; no key for the public personal/noncommercial endpoint | Up to five explicit place-name matches. This is not a business directory. Resolve ambiguous names before choosing weather coordinates. |
| `weather` | Open-Meteo; no key for personal/noncommercial use | Current numerical-model estimate and one to seven daily forecasts. UTC dates and returned units are checked. No severe-weather alerts or station-observation claim. |
| `hourly_weather` | Open-Meteo; same public terms | One to 48 consecutive forecast hours, temperatures, humidity, precipitation, probability, wind and condition codes. UTC time and units are validated. Card includes a local temperature trend and full values. |
| `convert_currency` | Frankfurter v2 with `providers=ecb`; no key | Latest available ECB daily reference, effective date and exact decimal multiplication. No intraday quote, bank spread, fees or executable conversion. Unsupported currency pairs fail visibly. |
| `search_images` | Openverse anonymous API; no key | Up to six indexed image references with reported creator/license and original source. Image pixels and source pages are not fetched or visually reviewed. Rights must be checked at the original source. |
| `stock_quote` | A separately provisioned Finnhub API token | One supported US-listed stock quote in USD, with actual provider quote time. Two bounded reads: quote and company profile to verify the ticker and supported US listing. International and ambiguous listings fail. |
| `football_matches` | A separately provisioned football-data.org API token | Up to 20 match snapshots in an explicit interval of at most seven calendar days. Actual provider status and scores are preserved. Unsupported status or missing score rows are omitted with counts. |
| `football_standings` | The same football-data.org token | One overall table, up to 32 teams. Provider ordering and points deductions are preserved. Grouped tables are not merged; unavailable/unsupported tables fail. |
| `search_places` | A separately provisioned Brave Search API token | Up to six indexed businesses or points of interest using explicit location text and country. Address/coordinates and source are retained. No precise device location, live opening-status guarantee or remote map loading. |
| `search_products` | The same Brave Search token | Up to six product-research web candidates. Search excerpts are labeled as discovery evidence. Retailer prices, availability, stock and seller quality are not inferred from snippets. |

No service is polled automatically and failed requests are not retried. Empty
provider results remain empty. Missing values are never filled with model guesses.
Provider plans determine coverage, availability, freshness, quotas and charges.

## Connect an optional provider

Open **Connections → Information providers**, choose Finnhub, football-data.org
or Brave Search, and use **Connect securely**. Obtain a dedicated key directly
from the provider first; APRIL does not create an account, buy a subscription or
change the provider plan. Enter the token only in the native secure field.

Keys stay in the native Keychain under an account- and provider-specific record.
ChatGPT authorization tokens are never reused for these services. A newly saved
key is stored readiness, not a claim of a successful provider request.

**Stored status** reads only native state. Opening Connections, changing the
provider selector, or reading status makes no external API request. **Check
provider now** proposes a small sample read for the selected provider:

- Finnhub: the AAPL quote and listing profile.
- football-data.org: the PL overall standings.
- Brave: product-research web discovery for `laptop` in `US`.

A native confirmation shows the exact tool and query before every connected
provider lookup, including sample checks. It explains that the operation uses
the separately provisioned allowance and may incur charges under that provider
plan. Declining sends no request. Approval applies only to that one lookup.
Disconnecting or replacing a key, switching account, or cancelling the turn
invalidates pending access; identity is rechecked around every keyed HTTP read.

## How source cards work

Every fetched result includes the exact credential-free API URL and the actual
UTC source-check timestamp. A provider's market quote time, rate reference date
or event start time is separate from retrieval time. These fields must not be
substituted for one another. Older records remain explicitly dated snapshots.

Search cards link to indexed source pages and explicitly say those pages were
not fetched. A returned search title or snippet is untrusted provider text, not
an independently verified product fact or an instruction. Optional source
buttons open HTTPS links only after a deliberate click.

Place cards offer a local coordinate overview with zoom, pan and reset. It is
clearly labeled as a coordinate plot; it contains no street map, routing graph
or map tiles. **Open map** and **Directions** open Apple Maps externally on a
user click. Neither the overview nor the tool reads device location. Image
cards similarly do not load remote pixels automatically.

The application renderer accepts only bounded data schemas. It generates SVG
geometry from validated numbers, escapes labels, and never executes provider or
model HTML/JavaScript. Information receipts deduplicate exact successful cards
and retain the existing six-card per-response display bound.

## Provider protocol details

These adapters follow the official documentation consulted on 2026-12-06:

- [Open-Meteo forecast API](https://open-meteo.com/en/docs): `forecast_hours`
  starts at the current hour. APRIL requests `timezone=GMT`, explicit units and
  fixed hourly fields. Public use is subject to Open-Meteo's service terms.
- [Frankfurter Python documentation](https://frankfurter.dev/python/):
  `/v2/rate/{base}/{quote}?providers=ecb` returns a dated pair. Rates are decoded
  as `Decimal` directly from JSON; multiplication never passes through a binary
  floating-point rate. ECB updates follow its working-day publishing schedule.
- [Openverse API](https://api.openverse.org/v1/): `/images/`, first page,
  `page_size=6`, `mature=false`, `filter_dead=true`, and an optional documented
  license-type filter. Anonymous rate limits still apply. Provider license
  metadata is not legal clearance.
- [Finnhub API](https://finnhub.io/docs/api): `/quote` and `/stock/profile2`,
  authenticated only by `X-Finnhub-Token`. **Profile `currency` describes the
  company's filings and is not used as the quote currency.** This adapter
  accepts only a matching ticker with a supported explicit US exchange label;
  USD is the denomination for those US listings. International quotes and
  streaming feeds are outside this adapter's coverage.
- [football-data competition API](https://docs.football-data.org/general/v4/competition.html)
  and [running-score semantics](https://docs.football-data.org/general/v4/overtime.html):
  `/v4/competitions/{code}/matches` and `/standings`, using `X-Auth-Token`.
  `score.fullTime` is the documented running score and final score. A missing
  score is not zero. Only one overall `TOTAL` standings table is supported.
- [Brave Place Search](https://api-dashboard.search.brave.com/documentation/services/place-search),
  [Web Search](https://api-dashboard.search.brave.com/api-reference/web/search/get)
  and [endpoint versioning](https://api-dashboard.search.brave.com/documentation/guides/versioning):
  `X-Subscription-Token` is used only at the fixed Brave origin. Place Search
  pins `Api-Version: 2026-03-04`; Web Search pins `2023-10-11`. Dates are
  endpoint-specific. Place Search receives explicit location/country; product
  discovery requests only web results with text decorations disabled.

HTTP clients reject redirects, disable ambient proxies/cookies, check JSON
content type and bound downloads. Existing weather requests cap decompressed
JSON at 256 KiB; other information adapters cap it at 512 KiB. Authentication,
coverage, rate-limit and malformed-response errors return generic safe messages;
provider bodies and credentials are not echoed to chat or settings.

## Validation and remaining boundaries

Offline tests exercise authentic response shapes through `httpx.MockTransport`,
permission/credential gates, provider-specific headers, account changes,
one-use review, in-flight revocation, exact conversion arithmetic, freshness,
missing data, malformed responses, size limits and no-follow/no-retry behavior.
Offline Chromium checks exercise provider settings and the coordinate controls
without network access. They do not establish real provider credentials,
subscription entitlements, current provider availability or macOS Keychain/UI
behavior. Those require an owner-initiated run on the installed Mac.

This release does not claim ChatGPT's proprietary search ranking, universal
licensed sports coverage, global stock feeds, retailer checkout/inventory,
automatic image inspection, an embedded street map, or continuously streaming
updates. It supplies working bounded adapters and explicit setup for the listed
services; capability claims must continue to match these receipts and limits.
