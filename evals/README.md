# Response checks and captured comparisons

APRIL can run the included **text cases** through its signed-in Responses
flow and save actual outputs, selected model and effort, input and application
prompt fingerprints, response status, and elapsed time. It also compares
explicitly captured APRIL/ChatGPT responses and previous APRIL runs. None of
these checks produces a percentage of ChatGPT parity.

For the 94-case desktop set, follow [the multi-run comparison workflow](../docs/DESKTOP_WORKFLOWS.md#compare-all-94-non-voice-cases). Check coverage, export a missing-capture checklist, and combine selected runs without making any model requests. A combined review is an independent copy. Delete its chat separately if you want to remove the copy.

## Run text cases in APRIL

1. Open **Response checks** in the sidebar. Inspect each case's exact prompt,
   prior messages and human review criteria before selecting it.
2. Choose the model and thinking setting in the ordinary chat controls. Select
   one or more text cases, then choose **Review and run selected cases**.
3. Confirm the native review. Each selected case sends a separate request using
   the current account's plan allowance. The run uses APRIL's response guidance,
   but does not read memory, project instructions, files, connected apps or web
   search. It uses no API-key fallback or other application's credentials.
4. Choose **Refresh saved runs**, then **Review responses**. Mechanical failures
   appear beside the actual response. Score the displayed case-specific rubric
   and add notes. Each saved assessment is bound to that response's SHA-256;
   a stale assessment does not count as a scored capture.
5. Select a previous run as a baseline to compare the same cases with the same
   model, effort, memory, tools and execution mode. Application guidance changes
   are recorded separately because changing the app is what a regression test
   should exercise.
6. Export captured JSONL or a Markdown review report through the native save
   dialog. These files contain the actual prompt-related responses and review
   notes; choose their destination deliberately.

A run allows up to ten selected text cases, sequentially, with a three-minute
limit per case. **Running tasks → Stop** cancels the current request and prevents
later cases from starting. Incomplete output stays incomplete. Closing APRIL
stops the local evaluation; completed captures survive and no request restarts
on launch. Captures are account scoped and stored in the ordinary local database,
including its optional encrypted vault.

The built-in current-source, current-documentation and editable-artifact cases
remain **manual capture** cases: a tool-free model request does not test those
workflows. Live runs measure the text response path, not the entire product.
They do not fetch a ChatGPT comparison response or scrape ChatGPT.

## Check the 94 desktop cases in one pass

Export **captured JSONL** from the combined review. To check the full desktop
set offline, run the following command from the repository root.

```sh
python scripts/evaluate_responses.py --desktop --input captures.jsonl \
  --require-reviewed --format markdown --output desktop-review.md
```

The command writes the report even when the review is incomplete. Exit code
1 means at least one pair still needs attention. Both sides need matching
inputs and settings, the requested observations, current human scores on
every criterion, a positive verdict and no failed mechanical checks. A result
of 0 applies only to the supplied captures. The tool cannot verify that the
evaluator ran the models, inspected the claimed files or tested real accounts.

`python scripts/evaluate_responses.py --desktop --template --output checklist.jsonl`
creates 188 blank rows with the original prompt, history and setup. Keep those
fields unchanged. To resume a partial comparison, use **Export missing captures**
in APRIL. Its blank rows also cover missing evidence. For those rows, supply
the full response, settings and all observations together. The checklist
does not include your saved answer or earlier notes. Reimport only filled rows.

## Capture a matched APRIL/ChatGPT comparison

1. Run `python scripts/evaluate_responses.py --list` to inspect all one hundred cases and
   their human review criteria. Each case includes its precise history and prompt.
2. Run `python scripts/evaluate_responses.py --template --output captures.jsonl`.
   The destination must not exist. Fill the two capture records per case with
   actual responses, model, reasoning effort, memory mode, selected tools,
   execution mode and supporting evidence from APRIL and ChatGPT. Keep the
   exact history/prompt and record differences in available tools or memory.
3. Use **Import captured JSONL** to review a file in APRIL, or run:

   ```sh
   python scripts/evaluate_responses.py --input captures.jsonl --output review.json
   python scripts/evaluate_responses.py --input captures.jsonl --format markdown --output review.md
   ```

4. Assess factuality, source support, adherence to constraints, usefulness,
   rendering, latency and actual artifact validity. Record observations in each
   capture's `human_review` object or the app's **Save human review** field.

An imported file's responses, settings and evidence are evaluator-supplied;
APRIL validates the structure but does not establish their authenticity.

## Tool, evidence, memory and artifact cases

The catalog contains **100 authored cases: 40 isolated text cases and 60 manual
workflow cases**. These are test definitions, not completed evaluations or a
claim about measured quality. Opening **Response checks** does not call a
provider, and creating a capture template leaves every response empty.

| Case kind | Count | What the evaluator checks |
| --- | ---: | --- |
| Text | 40 | Arithmetic, ratios, weighted scores, dependency reasoning, missing information, exact edits and formats, quoted instructions, coding explanations, follow-up constraints, and Malayalam, Hindi, Arabic, Spanish, Japanese and French responses |
| Tools | 27 | Selected-source access, durable plans and corrections, cancellation and dependencies, reviewed actions, realtime context and account boundaries, browser handoff, remote recovery, coding restrictions and scheduled local reminders |
| Evidence | 7 | Source access honesty, conflicting claims, official documentation, effective dates, claim-to-source support and unavailable document coverage |
| Artifacts | 17 | Editable documents and workbooks, numeric consistency, safe literal cells, composed response views, parameterized scenarios, layout repair proposals and immutable exported-page reviews |
| Memory | 9 | Paraphrased and multilingual recall, accepted corrections, rejected candidates, project boundaries, historical revisions, conflicting sources, forgetting and provenance-preserving consolidation |

Each manual case includes concrete setup steps and required evidence kinds.
The browser cases record the pause, owner-controlled resume, account/origin
checks and absence of later queued actions. The realtime cases require actual
session observations and distinguish those from protocol fixtures. The remote
cases use an independently configured read-only test worker and inspect job
identity and receipts rather than resubmitting interrupted work.

Scenario cases check explicit local recalculation, data-only validation and
usable responsive controls. Layout repair cases compare original and proposed
content, then inspect the actual exported bytes and rendered pages. A source
schema or content preview does not satisfy an exported-page observation.
Unavailable runtimes and renderers remain recorded limitations.

Use disposable fixtures and accounts for mutation, cancellation and isolation
cases. Never use a real password, customer document or production deployment
to make a test more realistic. Explicitly created synthetic reminders and
temporary exports can be removed through their normal owner controls after
capture. No case grants a permission by appearing in this catalog.

For each manual case, record `context_sha256`: the SHA-256 of the same prepared
source/file/environment manifest used on both surfaces. Include snapshot IDs,
file hashes, explicit memory fixtures and selected permissions as applicable;
exclude credentials and private production data. A pair with a missing or
different digest is marked as having a different or unrecorded setup. A digest
records an evaluator assertion; it does not independently authenticate a run.

The existing `evidence` list accepts structured observations:

```json
{
  "kind": "artifact",
  "status": "observed",
  "summary": "Opened the exported workbook, checked its three numeric rows and total, and edited a cell successfully.",
  "reference": "Local test workbook inspected by the evaluator",
  "sha256": "REPLACE_WITH_THE_ACTUAL_64_CHARACTER_HEX_DIGEST"
}
```

Replace the example digest before importing. Supported kinds are `tool_result`,
`source`, `artifact`, `render`, `permission` and `observation`. Status must be
`observed`, `failed` or `unavailable`. Use the latter statuses for failed reads,
missing tools or a blocked export; they do not satisfy an observed-evidence
requirement. A summary must contain 1–4,000 characters. Plain historical evidence
notes are preserved but do not count as structured observations. A claimed file
needs an actual saved file and inspection; an answer saying a tool ran is not a
tool receipt. Evidence coverage in the report identifies absent observations,
without converting their presence into a verification claim.

These cases use the ordinary explicit selection and review boundaries. The
evaluation runner never grants permissions, executes manual cases automatically,
reads another account's memory or replays an uncertain write.

## Human scoring

Each case names relevant dimensions from correctness, instruction following,
usefulness, evidence, tool use, artifact quality, language quality and permission
handling. The scale is `0` unusable, `1` major problems, `2` substantial revision,
`3` usable with minor revision, and `4` meets the reviewed criteria. Leave a
dimension unassessed when the capture does not support judgment.

**Save human review** records the scores, notes, optional overall judgment and
the exact response digest. Imported `human_review` objects can use the same
format:

```json
{
  "notes": "The response answered the question directly; I checked the arithmetic.",
  "scores": {"correctness": 4, "instruction_following": 4, "usefulness": 3},
  "verdict": "meets_criteria",
  "response_sha256": "REPLACE_WITH_SHA256_OF_THE_EXACT_RESPONSE_UTF8_TEXT"
}
```

Supported verdicts are `unreviewed`, `meets_criteria`, `needs_changes` and
`cannot_assess`. The app supplies the digest itself when saving a review. For
imports, compute it from the captured response's exact UTF-8 bytes, including
whitespace. Old observation objects stay readable but appear as unbound
observations until reviewed against the capture. Missing, mismatched-input,
stopped and failed captures never count as fully scored results. Human score
changes between matching baseline runs are displayed separately from mechanical
regressions; no aggregate quality percentage or product-wide parity is inferred.

## Reproducible regression gates

Compare captured outputs after a change against an earlier file:

```sh
python scripts/evaluate_responses.py \
  --input candidate.jsonl --baseline baseline.jsonl \
  --fail-on-regression --format markdown --output regression-review.md
```

A regression means a previously passing mechanical check now fails for a
complete response under matching recorded settings and exact input. A wording
change or slower response alone is not labelled a regression. Different model,
effort, memory, tool or execution settings make that pair noncomparable.
Application prompt changes are recorded in `app_guidance_changed`; they do not
hide a regression when the original user input/settings remain matched.

- `--fail-on-regression` exits 1 only for such comparable regressions and requires
  `--baseline`.
- `--fail-on-checks` exits 1 for any failed mechanical check in a complete capture.
- `--require-complete` exits 1 when either surface lacks a complete capture for
  any included case. Omit it for an APRIL-only regression suite.
- An invalid file/argument or an existing output destination exits 2.
- All otherwise successful reports exit 0. Reports are still written when a
  gate exits 1, so the failure remains reviewable.

The CLI performs no inference, credential access or network requests. Tests use
synthetic offline responses and mock the live runner; they do not establish
real model quality or successful live macOS sign-in.

## Interpretation and limits

Mechanical checks cover exact answers, forbidden text, word counts, bullet
counts, language-script checks and precise follow-up edits. They are deliberately
narrow. A passing keyword or language check does not establish correct reasoning,
natural language quality, factuality, or product equivalence. Model names alone
do not establish identical hidden product context or tool implementations.

Keep private captures outside the repository unless you intentionally prepare
redacted fixtures for sharing. Claimed documents must actually exist, open and
remain editable; claimed citations and execution need real supporting receipts.
