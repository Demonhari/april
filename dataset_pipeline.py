"""Reproducible bounded data transformations without arbitrary code execution."""
import hashlib
import itertools
import json
import math
from data_analysis import DataError

MAX_STEPS = 6
MAX_OUTPUT_BYTES = 32 * 1024 * 1024


def _columns(value, available):
    if (not isinstance(value,list) or not value or
            any(not isinstance(item,str) or item not in available for item in value)
            or len(set(value)) != len(value)):
        raise DataError("Choose distinct existing columns for each transformation.")
    return tuple(available.index(item) for item in value)


def _serialized(rows, columns):
    digest = hashlib.sha256()
    size = 0
    for record in itertools.chain((columns,),rows):
        data = (json.dumps(record, ensure_ascii=False, separators=(",",":"), allow_nan=False)+"\n").encode("utf-8")
        size += len(data)
        if size > MAX_OUTPUT_BYTES:
            raise DataError("The derived snapshot exceeds 32 MiB. Reduce columns or rows.")
        digest.update(data)
    return size,digest.hexdigest()


def _cell(value):
    if not isinstance(value,str) or len(value)>1000:
        raise DataError("Use literal text of at most 1,000 characters.")
    return value


def _bounded_rows(rows, width):
    result=[]
    total=0
    for row in rows:
        if len(row)!=width or len(result)>=100_000 or (len(result)+1)*width>1_000_000:
            raise DataError("The derived snapshot exceeds the cell or row budget.")
        if any(not isinstance(value,str) or len(value)>32768 for value in row):
            raise DataError("A derived cell exceeds the supported text length.")
        total += len(json.dumps(row,ensure_ascii=False,separators=(",",":")).encode("utf-8"))+1
        if total>MAX_OUTPUT_BYTES:
            raise DataError("The derived snapshot exceeds 32 MiB.")
        result.append(row)
    return tuple(result)


def run_pipeline(dataset, spec):
    from dataset_analysis import Dataset, analyze, number, _filter
    if (not isinstance(spec,dict) or set(spec)!={"operation","steps","query"}
            or spec["operation"]!="pipeline" or not isinstance(spec["steps"],list)
            or not 1<=len(spec["steps"])<=MAX_STEPS
            or not isinstance(spec["query"],dict) or spec["query"].get("operation")=="pipeline"):
        raise DataError("Use 1–6 pipeline steps and one final non-pipeline dataset query.")
    columns,rows=tuple(dataset.columns),dataset.rows
    receipts=[]
    for step in spec["steps"]:
        if not isinstance(step,dict):
            raise DataError("Each transformation needs a supported operation.")
        kind=step.get("op")
        before=len(rows)
        invalid=0
        if kind=="filter" and set(step)=={"op","filters"}:
            rows=_filter(Dataset("derived","Derived",dataset.sha256,0,columns,rows),step["filters"])
        elif kind=="select" and set(step)=={"op","columns"}:
            indices=_columns(step["columns"],columns)
            columns=tuple(columns[i] for i in indices)
            rows=_bounded_rows((tuple(row[i] for i in indices) for row in rows),len(columns))
        elif kind=="drop_duplicates" and set(step)=={"op","columns"}:
            indices=_columns(step["columns"],columns)
            seen=set()
            kept=[]
            for row in rows:
                key=tuple(row[i] for i in indices)
                if key not in seen:
                    seen.add(key)
                    kept.append(row)
            rows=tuple(kept)
        elif kind in ("trim","fill_missing") and set(step)==({"op","column"} if kind=="trim" else {"op","column","value"}):
            index=_columns([step["column"]],columns)[0]
            fill=_cell(step["value"]) if kind=="fill_missing" else None
            rows=_bounded_rows((row[:index]+((row[index].strip() if kind=="trim" else row[index] if row[index].strip() else fill),)+row[index+1:]
                                for row in rows),len(columns))
        elif kind=="derive" and set(step)=={"op","name","left","operator","right"}:
            name,operator=step["name"],step["operator"]
            if (not isinstance(name,str) or not name.strip() or len(name)>100 or name in columns
                    or len(columns)>=100 or operator not in ("add","subtract","multiply","divide")):
                raise DataError("Choose a new distinct column and a supported arithmetic operator.")
            left=_columns([step["left"]],columns)[0]
            right=step["right"]
            if not isinstance(right,dict) or set(right) not in ({"column"},{"number"}):
                raise DataError("Use a right-hand column or a finite numeric constant.")
            ri=None
            constant=None
            if "column" in right:
                ri=_columns([right["column"]],columns)[0]
            else:
                if type(right["number"]) not in (int,float) or (constant:=number(right["number"])) is None:
                    raise DataError("Use a finite numeric constant.")
            def derived():
                nonlocal invalid
                for row in rows:
                    a,b=number(row[left]),number(row[ri]) if ri is not None else constant
                    result=None
                    if a is not None and b is not None:
                        if operator=="add":result=a+b
                        elif operator=="subtract":result=a-b
                        elif operator=="multiply":result=a*b
                        elif b!=0:result=a/b
                    if result is None or not math.isfinite(result) or abs(result)>1e100:
                        invalid+=1
                        value=""
                    else:
                        value=format(result,".17g")
                    yield row+(value,)
            rows=_bounded_rows(derived(),len(columns)+1)
            columns=columns+(name,)
        else:
            raise DataError("Unsupported transformation or unexpected fields.")
        receipts.append({"op":kind,"input_rows":before,"output_rows":len(rows),
                         "output_columns":len(columns),"invalid_derived_values":invalid})
    size,digest=_serialized(rows,columns)
    derived=Dataset("derived",dataset.name+" · derived",digest,size,columns,rows,
                    note="Derived local data; no code execution or source mutation. Invalid arithmetic yields blank cells.")
    result=analyze(derived,spec["query"])
    return {"operation":"pipeline","dataset":derived.metadata(),
            "source":dataset.metadata(),"source_sha256":dataset.sha256,"derived_sha256":digest,
            "steps":receipts,"recipe":spec,"analysis":result,
            "matched_rows":result["matched_rows"],"total_rows":result["total_rows"],
            "next_offset":result.get("next_offset"),"coverage":result["coverage"],
            "note":"Reproducible ordered transformations over the selected snapshot. Hash identifies canonical derived rows, not an exported file."}
