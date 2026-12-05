#!/usr/bin/env python3
"""Evaluate saved response captures only; no credentials, network or inference."""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from response_evaluation import cases,capture_template,evaluate,read_records


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases",help="Optional local case JSON")
    action=parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--list",action="store_true",help="Print prompts, history and human review criteria")
    action.add_argument("--template",action="store_true",help="Print empty JSONL capture rows to fill explicitly")
    action.add_argument("--input",help="Read captured APRIL/ChatGPT response JSONL")
    parser.add_argument("--output",help="Explicit report destination; otherwise stdout")
    args=parser.parse_args()
    try:
        rows=cases(args.cases)
        if args.list:output=json.dumps(rows,ensure_ascii=False,indent=2)
        elif args.template:output="\n".join(json.dumps(row,ensure_ascii=False) for row in capture_template(rows))
        else:output=json.dumps(evaluate(rows,read_records(args.input)),ensure_ascii=False,indent=2)
        if args.output:
            # Explicit target only; refuse accidental overwrites of source data.
            with Path(args.output).open("x",encoding="utf-8") as handle:handle.write(output+"\n")
        else:print(output)
        return 0
    except (OSError,ValueError) as exc:
        print("Evaluation could not complete: "+str(exc),file=sys.stderr);return 2


if __name__=="__main__":raise SystemExit(main())
