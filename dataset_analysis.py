"""Immutable, explicitly selected local datasets and bounded analytical queries.

The model receives opaque snapshot IDs and query results, never paths or a SQL/
Python execution surface. Calculations use all matching rows, with explicit
coverage when result rows are paginated or grouped output is truncated.
"""
from collections import Counter
from dataclasses import dataclass
import csv
import hashlib
import io
import json
import math
import os
from pathlib import Path
import stat
import statistics
import threading
import uuid
import zipfile

from data_analysis import DataError
from local_tools import _function

MAX_BYTES = 32 * 1024 * 1024
MAX_ROWS = 100_000
MAX_COLUMNS = 100
MAX_CELLS = 1_000_000
MAX_DATASETS = 3


def number(value):
    if isinstance(value, bool):
        return None
    try:
        result = float(value)
        return result if math.isfinite(result) and abs(result) <= 1e100 else None
    except (ValueError, TypeError, OverflowError):
        return None


@dataclass(frozen=True)
class Dataset:
    id: str
    name: str
    sha256: str
    byte_count: int
    columns: tuple
    rows: tuple
    sheet: str = ""
    sheets: tuple = ()
    note: str = ""

    def metadata(self):
        return {"id": self.id, "name": self.name, "sha256": self.sha256,
                "bytes": self.byte_count, "row_count": len(self.rows),
                "columns": list(self.columns), "sheet": self.sheet,
                "sheets": list(self.sheets), "note": self.note}


def _selected_bytes(path):
    path = Path(path)
    # Open once, reject symlinks and special files, then bound the actual bytes.
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
        with os.fdopen(fd, "rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise DataError("Choose a regular CSV, TSV or XLSX file.")
            data = stream.read(MAX_BYTES + 1)
    except OSError:
        raise DataError("The selected dataset could not be read. Choose the file again.") from None
    if len(data) > MAX_BYTES:
        raise DataError("Choose a dataset no larger than 32 MiB.")
    return data


def load_dataset(path, sheet=""):
    path = Path(path)
    if not isinstance(sheet, str) or len(sheet) > 100:
        raise DataError("Choose an available worksheet.")
    if path.suffix.lower() not in {".csv", ".tsv", ".xlsx"}:
        raise DataError("Choose a CSV, TSV or XLSX file.")
    data = _selected_bytes(path)
    workbook = None
    sheets = ()
    note = "Complete immutable snapshot. No formulas or code are executed."
    try:
        if path.suffix.lower() == ".xlsx":
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                entries = archive.infolist()
                if (len(entries) > 2000 or sum(item.file_size for item in entries) > 128 * 1024 * 1024
                        or any(item.flag_bits & 1 for item in entries)):
                    raise DataError("This workbook exceeds the supported expanded size or is encrypted.")
                for entry in entries:
                    if entry.filename.endswith((".xml", ".rels")):
                        document = archive.read(entry)
                        if b"\x00" in document or b"<!DOCTYPE" in document.upper() or b"<!ENTITY" in document.upper():
                            raise DataError("Workbook XML must not contain DTDs, entity declarations or non-UTF-8 content.")
            from openpyxl import load_workbook
            workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True, keep_links=False)
            sheets = tuple(workbook.sheetnames[:100])
            if sheet and sheet not in sheets:
                raise DataError("That worksheet is not available.")
            worksheet = workbook[sheet] if sheet else workbook.worksheets[0]
            sheet = worksheet.title
            # Worksheet dimensions can be stale; count actual streamed cells.
            worksheet.reset_dimensions()
            source = worksheet.iter_rows(values_only=True)
            note = "Complete selected-worksheet snapshot. Formula cells use saved cached values; APRIL does not recalculate them. Missing caches count as missing. Other worksheets are excluded."
        else:
            if sheet:
                raise DataError("Worksheet selection applies only to XLSX files.")
            source = csv.reader(io.StringIO(data.decode("utf-8-sig")), delimiter="\t" if path.suffix.lower() == ".tsv" else ",", strict=True)
        raw_headers = next(source)
        columns = tuple(str(value).strip() if value is not None else "" for value in raw_headers)
        if (not 1 <= len(columns) <= MAX_COLUMNS or len(set(columns)) != len(columns)
                or any(not name or len(name) > 100 for name in columns)):
            raise DataError("Use 1–100 distinct, nonempty column headers, each at most 100 characters.")
        rows = []
        cell_count = 0
        for source_row, raw in enumerate(source, 1):
            # openpyxl materializes missing rows of a sparse worksheet. Count
            # those iterations before skipping empty rows so a tiny file with
            # a huge row index cannot make the parser scan an unbounded grid.
            if source_row > MAX_ROWS:
                raise DataError("Use at most 100,000 data rows, including blank rows, per dataset.")
            if not raw or all(value is None for value in raw):
                continue
            if len(raw) != len(columns):
                if workbook and len(raw) < len(columns):
                    raw = tuple(raw) + (None,) * (len(columns) - len(raw))
                else:
                    raise DataError("Every data row must have the same number of cells as the header.")
            row = tuple("" if value is None else str(value) for value in raw)
            if any(len(value) > 32_768 for value in row):
                raise DataError("Dataset cells must contain at most 32,768 characters.")
            cell_count += len(row)
            if len(rows) >= MAX_ROWS or cell_count > MAX_CELLS:
                raise DataError("Use at most 100,000 rows and 1,000,000 cells per dataset.")
            rows.append(row)
        return Dataset(uuid.uuid4().hex, path.name[:250], hashlib.sha256(data).hexdigest(),
                       len(data), columns, tuple(rows), sheet, sheets, note)
    except DataError:
        raise
    except (UnicodeError, csv.Error, StopIteration, ValueError, KeyError, zipfile.BadZipFile, OSError):
        raise DataError("The dataset could not be parsed. Use UTF-8 CSV/TSV or a valid XLSX workbook.") from None
    finally:
        if workbook is not None:
            workbook.close()


def _stats(values, total):
    nums = [value for value in (number(v) for v in values) if value is not None]
    missing = sum(not str(v).strip() for v in values)
    result = {"numeric_count": len(nums), "missing_count": missing,
              "nonnumeric_count": total - missing - len(nums)}
    if nums:
        q = statistics.quantiles(nums, n=4, method="inclusive") if len(nums) > 1 else [nums[0]] * 3
        result.update(sum=math.fsum(nums), mean=statistics.fmean(nums), median=statistics.median(nums),
                      min=min(nums), max=max(nums), q1=q[0], q3=q[2], population_stddev=statistics.pstdev(nums))
    return result


def _filter(dataset, filters):
    if not isinstance(filters, list) or len(filters) > 8:
        raise DataError("Use at most eight filters.")
    prepared = []
    for rule in filters:
        if not isinstance(rule, dict) or set(rule) != {"column", "operator", "value"}:
            raise DataError("Each filter needs a column, operator and value.")
        column, operation, value = rule["column"], rule["operator"], rule["value"]
        if (column not in dataset.columns or operation not in {"eq", "neq", "contains", "gt", "gte", "lt", "lte", "missing", "present"}
                or not isinstance(value, str) or len(value) > 1000):
            raise DataError("Invalid filter column, operator or value.")
        if operation in {"gt", "gte", "lt", "lte"} and number(value) is None:
            raise DataError("Ordered comparisons need a finite numeric value.")
        prepared.append((dataset.columns.index(column), operation, value))
    def matches(row):
        for index, operation, expected in prepared:
            value = row[index]
            if operation == "eq" and value != expected: return False
            if operation == "neq" and value == expected: return False
            if operation == "contains" and expected.casefold() not in value.casefold(): return False
            if operation == "missing" and value.strip(): return False
            if operation == "present" and not value.strip(): return False
            if operation in {"gt", "gte", "lt", "lte"}:
                actual, target = number(value), number(expected)
                if actual is None: return False
                if operation == "gt" and not actual > target: return False
                if operation == "gte" and not actual >= target: return False
                if operation == "lt" and not actual < target: return False
                if operation == "lte" and not actual <= target: return False
        return True
    return tuple(row for row in dataset.rows if matches(row)) if prepared else dataset.rows


def analyze(dataset, spec):
    if isinstance(spec,dict) and spec.get("operation")=="pipeline":
        from dataset_pipeline import run_pipeline
        return run_pipeline(dataset,spec)
    if not isinstance(spec, dict) or set(spec) - {"operation", "columns", "group_by", "filters", "offset", "limit", "bins", "order_by", "horizon"}:
        raise DataError("Invalid dataset query.")
    operation = spec.get("operation", "profile")
    if operation not in {"profile", "quality", "rows", "aggregate", "histogram", "correlation", "frequency", "regression", "outliers", "forecast"}:
        raise DataError("Choose profile, quality, rows, aggregate, histogram, correlation, frequency, regression, outliers or forecast.")
    if "horizon" in spec and operation != "forecast":
        raise DataError("Forecast horizon is only supported for the forecast operation.")
    columns = spec.get("columns", [])
    if (not isinstance(columns, list) or len(columns) > MAX_COLUMNS or len(set(map(str, columns))) != len(columns)
            or any(not isinstance(c, str) or c not in dataset.columns for c in columns)):
        raise DataError("Choose distinct columns from the selected dataset.")
    columns = columns or list(dataset.columns)
    groups = spec.get("group_by", [])
    if (not isinstance(groups, list) or len(groups) > 3 or len(set(map(str, groups))) != len(groups)
            or any(not isinstance(c, str) or c not in dataset.columns for c in groups)):
        raise DataError("Choose up to three distinct grouping columns.")
    offset, limit, bins = spec.get("offset", 0), spec.get("limit", 100), spec.get("bins", 10)
    if type(offset) is not int or not 0 <= offset <= MAX_ROWS or type(limit) is not int or not 1 <= limit <= 200:
        raise DataError("Use an offset from 0–100,000 and a page size from 1–200.")
    if type(bins) is not int or not 1 <= bins <= 50:
        raise DataError("Use 1–50 histogram bins.")
    rows = _filter(dataset, spec.get("filters", []))
    order = spec.get("order_by", [])
    if not isinstance(order, list) or len(order) > 3 or (order and operation != "rows"):
        raise DataError("Use up to three sorting rules with the rows operation.")
    seen_sort = set()
    for rule in order:
        if (not isinstance(rule, dict) or set(rule) != {"column", "direction", "type"}
                or not isinstance(rule["column"], str) or rule["column"] not in dataset.columns
                or rule["column"] in seen_sort or rule["direction"] not in ("asc", "desc")
                or rule["type"] not in ("text", "number")):
            raise DataError("Each sort needs a distinct column, direction asc/desc and type text/number.")
        seen_sort.add(rule["column"])
    # Stable passes implement multi-column sorting. Missing/non-numeric values
    # remain last in either direction; tied values keep source row order.
    for rule in reversed(order):
        index = dataset.columns.index(rule["column"])
        key = (lambda row, i=index: number(row[i])) if rule["type"] == "number" else (lambda row, i=index: row[i] if row[i].strip() else None)
        present, missing = [], []
        for row in rows:
            (missing if key(row) is None else present).append(row)
        rows = tuple(sorted(present, key=key, reverse=rule["direction"] == "desc") + missing)
    indices = [dataset.columns.index(column) for column in columns]
    result = {"dataset": dataset.metadata(), "operation": operation, "matched_rows": len(rows),
              "total_rows": len(dataset.rows), "filters": spec.get("filters", []),
              "coverage": "All matching rows are included in calculations. Missing and nonnumeric values are excluded from numeric statistics."}
    if operation == "rows":
        page, characters = [], 0
        for row in rows[offset:offset+limit]:
            values = [row[i] for i in indices]
            cost = len(json.dumps(values, ensure_ascii=False))
            if characters+cost > 100_000:
                if not page:
                    raise DataError("This row exceeds the output budget. Select fewer columns to browse it.")
                break
            page.append(values)
            characters += cost
        result.update(columns=columns, rows=page, order_by=order,
                      offset=offset, next_offset=offset+len(page) if offset+len(page) < len(rows) else None)
    elif operation == "profile":
        result["columns"] = [{"name": name, **_stats([row[i] for row in rows], len(rows))} for name, i in zip(columns, indices)]
    elif operation == "quality":
        output = []
        for name, index in zip(columns, indices):
            values = [row[index] for row in rows]
            present = [value for value in values if value.strip()]
            unique = set(present)
            numeric = sum(number(value) is not None for value in present)
            output.append({"name": name, "missing_count": len(rows)-len(present),
                "present_count": len(present), "distinct_present_count": len(unique),
                "duplicate_present_count": len(present)-len(unique), "numeric_count": numeric,
                "nonnumeric_count": len(present)-numeric,
                "mixed_numeric_text": bool(numeric and numeric != len(present)),
                "whitespace_count": sum(value != value.strip() for value in values),
                "unique_complete_key": len(present) == len(rows) == len(unique) and bool(rows)})
        projected = {tuple(row[i] for i in indices) for row in rows}
        result.update(columns=output, duplicate_rows=len(rows)-len(projected),
            note="Distinct and duplicate values use exact text, excluding blank values. Duplicate rows use the selected columns; no values are cleaned or coerced. A unique complete key describes this snapshot only.")
    elif operation == "aggregate":
        if len(columns) > 10:
            raise DataError("Choose at most ten value columns for aggregation.")
        buckets = {}
        group_indices = [dataset.columns.index(c) for c in groups]
        for row in rows:
            key = tuple(row[i] for i in group_indices)
            if key not in buckets:
                if len(buckets) >= 2000:
                    raise DataError("This query has more than 2,000 groups. Narrow its filters or group columns.")
                buckets[key] = []
            buckets[key].append(row)
        ordered = sorted(buckets.items(), key=lambda item: item[0])
        page, characters = [], 0
        for key, values in ordered[offset:offset+limit]:
            item = {"key": dict(zip(groups, key)), "rows": len(values),
                    "columns": [{"name": name, **_stats([row[i] for row in values], len(values))} for name, i in zip(columns, indices)]}
            cost = len(json.dumps(item, ensure_ascii=False))
            if characters+cost > 100_000:
                if not page:
                    raise DataError("This group exceeds the output budget. Choose fewer grouping/value columns.")
                break
            page.append(item)
            characters += cost
        result.update(group_by=groups, group_count=len(ordered), offset=offset,
                      next_offset=offset+len(page) if offset+len(page) < len(ordered) else None, groups=page)
    elif operation == "frequency":
        if len(columns) != 1 or groups:
            raise DataError("Choose exactly one frequency column without grouping.")
        counts = Counter(row[indices[0]] for row in rows if row[indices[0]].strip())
        present = sum(counts.values())
        ordered = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
        page, characters = [], 0
        for value, count in ordered[offset:offset+limit]:
            item = {"value": value, "count": count, "fraction_of_present": count / present}
            cost = len(json.dumps(item, ensure_ascii=False))
            if characters + cost > 100_000:
                if not page:
                    raise DataError("This frequency value exceeds the output budget.")
                break
            page.append(item)
            characters += cost
        result.update(column=columns[0], distinct_present_count=len(ordered), present_count=present,
                      missing_count=len(rows)-present, values=page, offset=offset,
                      next_offset=offset+len(page) if offset+len(page) < len(ordered) else None,
                      note="Frequency counts cover all filtered rows. Exact text values retain case and whitespace; blank values are counted separately. Fractions use all present values, not only the returned page.")
    elif operation == "outliers":
        if len(columns) != 1 or groups:
            raise DataError("Choose exactly one numeric column without grouping for outlier detection.")
        from dataset_advanced import iqr_outliers
        result.update(column=columns[0], **iqr_outliers(rows,indices[0],number,offset,limit))
    elif operation == "forecast":
        if len(columns) != 2 or groups:
            raise DataError("Choose exactly two numeric columns (regular x, then y) without grouping for trend projection.")
        from dataset_advanced import trend_forecast
        result.update(x=columns[0],y=columns[1], **trend_forecast(rows,indices,number,spec.get("horizon",5)))
    elif operation == "regression":
        if len(columns) != 2 or groups:
            raise DataError("Choose exactly two columns (x, then y) without grouping for linear regression.")
        paired = [(x, y) for row in rows if (x := number(row[indices[0]])) is not None
                  and (y := number(row[indices[1]])) is not None]
        slope = intercept = r_squared = None
        status = "insufficient paired observations"
        if len(paired) >= 2:
            xs, ys = zip(*paired)
            if min(xs) == max(xs):
                status = "constant x"
            else:
                try:
                    # Scale first to avoid squaring very large/small input values.
                    sx, sy = max(map(abs, xs)) or 1.0, max(map(abs, ys)) or 1.0
                    nx, ny = [x/sx for x in xs], [y/sy for y in ys]
                    fit = statistics.linear_regression(nx, ny)
                    proposed_slope = (fit.slope * sy) / sx
                    proposed_intercept = fit.intercept * sy
                    if math.isfinite(proposed_slope) and math.isfinite(proposed_intercept):
                        slope, intercept = proposed_slope, proposed_intercept
                        status = "fitted"
                        if min(ys) != max(ys):
                            try:
                                r_squared = min(1.0, max(0.0, statistics.correlation(nx, ny)**2))
                            except (statistics.StatisticsError, ArithmeticError):
                                pass
                    else:
                        status = "fit exceeds finite numeric range"
                except (statistics.StatisticsError, ArithmeticError, ValueError):
                    status = "fit could not be represented at floating-point precision"
        result.update(x=columns[0], y=columns[1], paired_rows=len(paired),
                      excluded_rows=len(rows)-len(paired), slope=slope, intercept=intercept,
                      r_squared=r_squared, fit_status=status,
                      note="Ordinary least-squares fit y = intercept + slope × x using all complete filtered pairs. R-squared is unavailable for a constant outcome. This is not a forecast, causal inference or proof of fit quality outside the observed data.")
    elif operation == "histogram":
        if len(columns) != 1:
            raise DataError("Choose exactly one histogram column.")
        nums = [n for n in (number(row[indices[0]]) for row in rows) if n is not None]
        output = []
        if nums:
            low, high = min(nums), max(nums)
            if low == high:
                output = [{"lower": low, "upper": high, "count": len(nums), "upper_inclusive": True}]
            else:
                width = (high-low)/bins
                if width == 0:
                    return {**result, "column":columns[0], "numeric_count":len(nums), "excluded_count":len(rows)-len(nums),
                            "bins":[{"lower":low,"upper":high,"count":len(nums),"upper_inclusive":True}],
                            "note":"Bins were combined because the requested width is below floating-point precision."}
                counts = [0] * bins
                for value in nums:
                    counts[min(bins-1, int((value-low)/width))] += 1
                output = [{"lower": low+i*width, "upper": high if i == bins-1 else low+(i+1)*width,
                           "count": count, "upper_inclusive": i == bins-1} for i, count in enumerate(counts)]
        result.update(column=columns[0], numeric_count=len(nums), excluded_count=len(rows)-len(nums), bins=output)
    else:
        if not 2 <= len(columns) <= 10:
            raise DataError("Choose 2–10 columns for pairwise Pearson correlations.")
        pairs = []
        for left in range(len(indices)):
            for right in range(left+1, len(indices)):
                paired = [(x, y) for row in rows if (x := number(row[indices[left]])) is not None and (y := number(row[indices[right]])) is not None]
                value = None
                if len(paired) > 1:
                    x, y = zip(*paired)
                    try:
                        # Scaling is correlation-invariant and keeps the
                        # product of sums of squares finite at our input bounds.
                        sx, sy = max(map(abs, x)) or 1, max(map(abs, y)) or 1
                        value = statistics.correlation([n/sx for n in x], [n/sy for n in y])
                    except statistics.StatisticsError: pass
                pairs.append({"left": columns[left], "right": columns[right], "paired_rows": len(paired), "correlation": value})
        result.update(pairs=pairs, note="Pairwise complete observations. A correlation does not establish causation; null means insufficient data or a constant series.")
    return result


class DatasetSession:
    def __init__(self):
        self._items = {}
        self._lock = threading.RLock()

    def add(self, owner, dataset):
        with self._lock:
            items = self._items.setdefault(owner, {})
            if len(items) >= MAX_DATASETS or sum(x.byte_count for x in items.values())+dataset.byte_count > 64*1024*1024:
                raise DataError("Keep at most three datasets, totaling 64 MiB, open at once. Close a dataset first.")
            items[dataset.id] = dataset
            return dataset.metadata()

    def list(self, owner):
        with self._lock:
            return [item.metadata() for item in self._items.get(owner, {}).values()]

    def snapshots(self, owner, ids):
        if not isinstance(ids, list) or len(ids) > MAX_DATASETS or any(not isinstance(x, str) for x in ids):
            raise DataError("Select at most three open datasets.")
        with self._lock:
            items = self._items.get(owner, {})
            if any(ident not in items for ident in ids):
                raise DataError("A selected dataset was closed. Select it again.")
            return {ident: items[ident] for ident in dict.fromkeys(ids)}

    def remove(self, owner, ident):
        with self._lock:
            return bool(self._items.get(owner, {}).pop(ident, None))

    def clear(self):
        with self._lock:
            self._items.clear()


DATASET_TOOLS = [{"type": "namespace", "name": "datasets", "description": "Query the immutable datasets explicitly selected for this turn. Full local calculations; only returned results go to the model. No filesystem paths, SQL, Python or writes.", "tools": [
    _function("list", "List the exact authorized dataset snapshots and their columns, worksheet and coverage.", {}),
    _function("analyze", "Analyze a selected snapshot. query_json object: operation profile|quality|rows|aggregate|histogram|correlation|frequency|regression|outliers|forecast; columns array; group_by array; filters [{column,operator eq|neq|contains|gt|gte|lt|lte|missing|present,value string}]; offset integer; limit 1..200; bins 1..50; forecast-only horizon 1..30; rows-only order_by [{column,direction asc|desc,type text|number}]. Quality reports missing, duplicate and mixed-type counts. Frequency reports exact categorical counts and paginated fractions for one column. Regression uses exactly two ordered numeric columns (x then y), no groups, and reports slope, intercept, R-squared and paired-row coverage. Outliers use one numeric column and paginated 1.5×IQR fences. Forecast uses ordered numeric columns x then y, at least three complete pairs and regular unique x spacing; projections are conditional, not verified future values. Calculations include all filtered rows, with explicit page cursors for result rows/groups. For a reproducible pipeline use operation=pipeline, steps array of 1–6 ordered transformations, query object with ordinary analyze query. Step schemas: op=filter with filters array; op=select or drop_duplicates with columns array; op=trim with column; op=fill_missing with column and value literal; op=derive with name, left column, operator add|subtract|multiply|divide, right object containing either column or finite number. Only selected data, no arbitrary code. Returns source and derived hashes and step receipts.", {"dataset_id": {"type": "string"}, "query_json": {"type": "string"}}),
    _function("join", "Join two snapshots selected for this turn, then analyze all joined rows locally. join_json: {left_on:[column],right_on:[column],how:inner|left|full,relationship:one_to_one|many_to_one|one_to_many|many_to_many,query:{...analyze query}}. Up to three exact text keys; blanks never match. Default many_to_one rejects duplicate right keys; many_to_many must be explicit and is bounded. Result columns are prefixed left. and right.; provenance and unmatched counts are included. No dataset is written or shared beyond the returned query result.", {"left_id": {"type": "string"}, "right_id": {"type": "string"}, "join_json": {"type": "string"}})
]}]


def dispatch_dataset(snapshots, call):
    try:
        name = str(call.get("name", "")).removeprefix("datasets.")
        raw = call.get("arguments", "")
        if not isinstance(raw, str) or len(raw) > 20_000:
            raise DataError("Invalid dataset arguments.")
        args = json.loads(raw)
        if name == "list" and args == {}:
            return {"datasets": [item.metadata() for item in snapshots.values()]}
        if name == "join" and isinstance(args, dict) and set(args) == {"left_id", "right_id", "join_json"}:
            if any(not isinstance(args[key], str) or args[key] not in snapshots for key in ("left_id", "right_id")):
                raise DataError("Both datasets must be selected for this turn.")
            if not isinstance(args["join_json"], str) or len(args["join_json"]) > 16_000:
                raise DataError("Invalid join query.")
            from dataset_join import analyze_join
            return analyze_join(snapshots[args["left_id"]], snapshots[args["right_id"]], json.loads(args["join_json"]))
        if name != "analyze" or not isinstance(args, dict) or set(args) != {"dataset_id", "query_json"}:
            raise DataError("Unknown dataset operation.")
        ident = args["dataset_id"]
        if not isinstance(ident, str) or ident not in snapshots:
            raise DataError("That dataset was not selected for this turn.")
        if not isinstance(args["query_json"], str) or len(args["query_json"]) > 16_000:
            raise DataError("Invalid dataset query.")
        return analyze(snapshots[ident], json.loads(args["query_json"]))
    except (DataError, ValueError, TypeError, OverflowError, RecursionError) as exc:
        return {"error": str(exc) if isinstance(exc, DataError) else "Invalid dataset query."}
