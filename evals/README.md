# Compare captured responses

This optional harness evaluates responses you explicitly capture. It makes no
model calls, reads no credentials and does not contact ChatGPT or any provider.
It does not award an invented percentage of ChatGPT parity.

1. Run `python scripts/evaluate_responses.py --list` to inspect ten cases and
   their human review criteria. Each case includes its precise history and prompt.
2. Run `python scripts/evaluate_responses.py --template --output captures.jsonl`.
   The destination must not exist. Fill the two capture records per case with
   the actual responses, model, reasoning effort, memory mode, selected tools
   and supporting evidence from APRIL and ChatGPT. Use the same input history.
   Do not leave hidden memory or a different tool selection unrecorded.
3. Run `python scripts/evaluate_responses.py --input captures.jsonl --output review.json`.
   Read the mechanical failures, setup differences, and human review criteria.
4. Assess factuality, source support, adherence to constraints, usefulness,
   rendering, latency and actual artifact validity. Record observations in each
   capture's `human_review` object and repeat after a relevant change.

Inputs and responses can contain private information. Keep capture files outside
the repository unless you intentionally prepare redacted fixtures for sharing.
Tool evidence is supplied by the evaluator; this harness does not independently
verify source contents or claimed file creation. Passing formatting and keyword
checks does not establish correct reasoning, factuality, or product equivalence.
Model names alone do not establish identical product context or tools.

The included cases cover Malayalam corrections, concise answers, long-lived
requirements, source honesty, formatting, practical work, current documentation,
untrusted source instructions, editable documents and precise follow-up edits.
