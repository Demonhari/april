#!/usr/bin/env python3
"""Evaluate saved response captures only; no credentials, network or inference."""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from response_evaluation import (cases, capture_template, checklist_row, desktop_cases,
                                 evaluate, read_records, compare_baseline, markdown_report)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--cases", help="Optional local case JSON")
    selection.add_argument("--desktop", action="store_true", help="Use the 94 built-in non-voice cases only")
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--list", action="store_true", help="Print prompts, history and human review criteria")
    action.add_argument("--template", action="store_true", help="Print empty JSONL capture rows to fill explicitly")
    action.add_argument("--input", help="Read captured APRIL/ChatGPT response JSONL")
    parser.add_argument("--baseline", help="Compare with an earlier captured JSONL under matching settings")
    parser.add_argument("--format", choices=("json", "markdown"), default="json", help="Report format")
    parser.add_argument("--fail-on-regression", action="store_true", help="Exit 1 when a comparable baseline check regresses")
    parser.add_argument("--fail-on-checks", action="store_true", help="Exit 1 when a complete capture fails a mechanical check")
    parser.add_argument("--require-complete", action="store_true", help="Exit 1 if either surface is missing a complete capture for any case")
    parser.add_argument("--require-reviewed", action="store_true",
                        help="Exit 1 unless every pair matches, has evidence and passes checks and human review")
    parser.add_argument("--output", help="Explicit report destination; otherwise stdout")
    args = parser.parse_args()
    if (args.baseline or args.fail_on_checks or args.fail_on_regression or args.require_complete
            or args.require_reviewed or args.format != "json") and not args.input:
        parser.error("Report options require --input.")
    if args.fail_on_regression and not args.baseline:
        parser.error("--fail-on-regression requires --baseline.")
    try:
        rows, report = desktop_cases() if args.desktop else cases(args.cases), None
        if args.list:
            output = json.dumps(rows, ensure_ascii=False, indent=2)
        elif args.template:
            entries = capture_template(rows)
            if args.desktop:
                catalog = {case["id"]: case for case in rows}
                entries = [checklist_row(catalog[row["case_id"]], row) for row in entries]
            output = "\n".join(json.dumps(row, ensure_ascii=False) for row in entries)
        else:
            records = read_records(args.input)
            report = compare_baseline(rows, records, read_records(args.baseline)) if args.baseline else evaluate(rows, records)
            output = markdown_report(report) if args.format == "markdown" else json.dumps(report, ensure_ascii=False, indent=2)
        if args.output:
            with Path(args.output).open("x", encoding="utf-8") as handle:
                handle.write(output.rstrip() + "\n")
        else:
            print(output)
        if report and ((args.fail_on_regression and report.get("baseline", {}).get("regressions")) or
                       (args.fail_on_checks and report["summary"]["failed_checks"]) or
                       (args.require_reviewed and report["summary"]["reviewed_case_pairs"] != len(rows)) or
                       (args.require_complete and report["summary"]["complete_captures"] != len(rows) * 2)):
            return 1
        return 0
    except (OSError, ValueError) as exc:
        print("Evaluation could not complete: " + str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
