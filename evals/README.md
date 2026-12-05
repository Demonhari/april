# Response checks and captured comparisons

APRIL 2.4 can run the included **text cases** through its signed-in Responses
flow and save actual outputs, selected model and effort, input and application
prompt fingerprints, response status, and elapsed time. It also compares
explicitly captured APRIL/ChatGPT responses and previous APRIL runs. None of
these checks produces a percentage of ChatGPT parity.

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
   appear beside the actual response. Add your assessment of factuality,
   usefulness, clarity and adherence to the stated requirements.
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

## Capture a matched APRIL/ChatGPT comparison

1. Run `python scripts/evaluate_responses.py --list` to inspect all ten cases and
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
