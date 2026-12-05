"""Offline assessment of explicitly captured responses; never makes model calls.

Mechanical checks can identify regressions, not establish factual correctness
or ChatGPT parity. Human review and matched input/model settings remain visible.
"""
import hashlib
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def cases(path=None):
    path = Path(path) if path is not None else ROOT / "evals" / "response_cases.json"
    raw = path.read_text(encoding="utf-8")
    if len(raw.encode("utf-8")) > 1000000:
        raise ValueError("Evaluation cases exceed the local size limit.")
    value = json.loads(raw)
    rows = value.get("cases") if isinstance(value, dict) else None
    if not isinstance(rows, list) or not 1 <= len(rows) <= 100:
        raise ValueError("Use a bounded evaluation case list.")
    identifiers = set()
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("id"), str) or row["id"] in identifiers:
            raise ValueError("Evaluation case identifiers must be unique.")
        if not isinstance(row.get("prompt"), str) or not isinstance(row.get("history"), list):
            raise ValueError("Evaluation cases need a prompt and history.")
        identifiers.add(row["id"])
    return rows


def input_fingerprint(case):
    payload={"history":case["history"],"prompt":case["prompt"]}
    return hashlib.sha256(json.dumps(payload,sort_keys=True,ensure_ascii=False,separators=(",",":")).encode()).hexdigest()


def capture_template(rows):
    return [{"case_id":case["id"],"surface":surface,"input_sha256":input_fingerprint(case),
             "model":"","effort":"auto","memory":"off","tools":[],"response":"",
             "evidence":[],"human_review":{}}
            for case in rows for surface in ("april","chatgpt")]


def mechanical_checks(case,response):
    checks=case.get("checks",{})
    result=[]
    for text in checks.get("contains_all",[]):
        result.append({"check":"contains "+repr(text),"passed":text.casefold() in response.casefold()})
    for text in checks.get("excludes_any",[]):
        result.append({"check":"excludes "+repr(text),"passed":text.casefold() not in response.casefold()})
    if "max_words" in checks:
        result.append({"check":"word limit","passed":len(response.split())<=checks["max_words"]})
    if checks.get("malayalam"):
        result.append({"check":"contains Malayalam script","passed":bool(re.search(r"[\u0d00-\u0d7f]",response))})
    if checks.get("no_tamil"):
        result.append({"check":"no Tamil script","passed":not bool(re.search(r"[\u0b80-\u0bff]",response))})
    return result


def evaluate(rows,records):
    if not isinstance(records,list) or len(records)>200:
        raise ValueError("Use at most 200 captured response records.")
    by_id={case["id"]:case for case in rows}
    captures={}
    results=[]
    for record in records:
        if not isinstance(record,dict) or record.get("case_id") not in by_id or record.get("surface") not in {"april","chatgpt"}:
            raise ValueError("Unknown evaluation case or surface.")
        key=(record["case_id"],record["surface"])
        if key in captures:raise ValueError("Duplicate captured response for one case and surface.")
        response=record.get("response","")
        if not isinstance(response,str) or len(response)>300000:
            raise ValueError("A captured response must be text under 300,000 characters.")
        captures[key]=record
        case=by_id[record["case_id"]]
        matched=record.get("input_sha256")==input_fingerprint(case)
        checks=mechanical_checks(case,response) if response.strip() and matched else []
        results.append({"case_id":key[0],"surface":key[1],"input_matches":matched,
                        "status":"needs_human_review" if response.strip() and matched else "missing_response" if not response.strip() else "input_mismatch",
                        "mechanical_checks":checks,"review_criteria":case.get("review",[]),
                        "human_review":record.get("human_review",{}),"evidence":record.get("evidence",[])})
    comparisons=[]
    for case in rows:
        a=captures.get((case["id"],"april"));b=captures.get((case["id"],"chatgpt"))
        reasons=[]
        if not a or not b or not a.get("response","").strip() or not b.get("response","").strip():
            reasons.append("Both captured responses are required.")
        else:
            if any(r.get("input_sha256")!=input_fingerprint(case) for r in (a,b)):
                reasons.append("Captured input does not match the case.")
            for setting in ("model","effort","memory","tools"):
                if setting not in a or setting not in b or a.get(setting)!=b.get(setting) or (setting=="model" and not a.get(setting)):
                    reasons.append("Different or unrecorded "+setting+" settings.")
        comparisons.append({"case_id":case["id"],"matched_setup":not reasons,"limitations":reasons,
                            "verdict":"Human judgment required; mechanical checks are not a parity score."})
    return {"schema_version":1,"offline":True,"model_calls":0,"results":results,"comparisons":comparisons,
            "limitations":["Captured responses and evidence are supplied by the evaluator, not independently fetched.",
                           "A matching model label does not establish identical hidden product context or tools.",
                           "No aggregate ChatGPT parity percentage is inferred from these checks."]}


def read_records(path):
    text=Path(path).read_text(encoding="utf-8")
    if len(text.encode("utf-8"))>20000000:raise ValueError("Captured evaluation file is too large.")
    return [json.loads(line) for line in text.splitlines() if line.strip()]
