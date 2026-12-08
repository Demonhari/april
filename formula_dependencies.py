"""Bounded internal workbook dependency graphs; no formula evaluation or I/O."""
from bisect import bisect_left, bisect_right
from collections import defaultdict, deque
import re

from openpyxl.formula import Tokenizer
from openpyxl.utils.cell import range_boundaries

MAX_EDGES = 100000
MAX_RANGE_SCANS = 1000000
_ADDRESS = re.compile(r"\$?[A-Z]{1,3}\$?[1-9][0-9]{0,5}(?::\$?[A-Z]{1,3}\$?[1-9][0-9]{0,5})?")


class FormulaDependencyError(ValueError):
    def __init__(self, code):
        self.code = code
        super().__init__({
            "invalid_reference": "Use bounded references to cells in this workbook.",
            "dependency_limit": "Workbook formulas exceed the bounded dependency analysis limit.",
            "circular_dependency": "Circular formula references are not supported.",
        }[code])


def reference_bounds(reference, sheet):
    if not isinstance(reference, str) or any(char in reference for char in ("[", "]", "|", "\x00")):
        raise FormulaDependencyError("invalid_reference")
    target, address = reference.split("!", 1) if "!" in reference else (sheet, reference)
    if target.startswith("'") and target.endswith("'"):
        target = target[1:-1]
    if not _ADDRESS.fullmatch(address):
        raise FormulaDependencyError("invalid_reference")
    c1, r1, c2, r2 = range_boundaries(address)
    if r2 < r1 or c2 < c1:
        raise FormulaDependencyError("invalid_reference")
    return target, r1, c1, r2, c2


def formula_graph(sheets, *, max_edges=MAX_EDGES, max_scans=MAX_RANGE_SCANS):
    """Topologically order formula cells, reporting cycles and their dependents.

    Only formula cells become graph edges. Large constant-only ranges do not
    expand into hundreds of thousands of graph nodes. A separate scan budget
    bounds intersecting many ranges with rows that contain formulas.
    """
    formulas, dimensions = {}, {}
    by_row = defaultdict(lambda: defaultdict(list))
    for sheet in sheets:
        name, rows = sheet["name"], sheet["rows"]
        dimensions[name] = (len(rows), len(rows[0]) if rows else 0)
        for row_number, row in enumerate(rows, 1):
            for column, cell in enumerate(row, 1):
                if isinstance(cell, dict) and "formula" in cell:
                    key = (name, row_number, column)
                    formulas[key] = cell["formula"]
                    by_row[name][row_number].append(column)
    row_numbers = {name: sorted(rows) for name, rows in by_row.items()}
    dependencies, dependents = {}, defaultdict(list)
    edges, scans = 0, 0
    for key, formula in formulas.items():
        if not isinstance(formula, str) or not formula.startswith("=") or len(formula) > 500:
            raise FormulaDependencyError("invalid_reference")
        try:
            tokens = Tokenizer(formula).items
        except Exception:
            raise FormulaDependencyError("invalid_reference") from None
        if len(tokens) > 240:
            raise FormulaDependencyError("dependency_limit")
        own_dependencies = set()
        for token in tokens:
            if (token.type, token.subtype) != ("OPERAND", "RANGE"):
                continue
            target, r1, c1, r2, c2 = reference_bounds(token.value, key[0])
            height, width = dimensions.get(target, (0, 0))
            if r2 > height or c2 > width:
                raise FormulaDependencyError("invalid_reference")
            candidates = row_numbers.get(target, ())
            first, last = bisect_left(candidates, r1), bisect_right(candidates, r2)
            scans += last - first + 1
            if scans > max_scans:
                raise FormulaDependencyError("dependency_limit")
            for row_number in candidates[first:last]:
                columns = by_row[target][row_number]
                left, right = bisect_left(columns, c1), bisect_right(columns, c2)
                # Charge repeated references too, so duplicates cannot bypass
                # the bounded traversal even though graph edges are unique.
                edges += right - left
                if edges > max_edges:
                    raise FormulaDependencyError("dependency_limit")
                own_dependencies.update((target, row_number, column) for column in columns[left:right])
        dependencies[key] = own_dependencies
        for dependency in own_dependencies:
            dependents[dependency].append(key)
    pending = {key: len(values) for key, values in dependencies.items()}
    ready = deque(key for key in formulas if not pending[key])
    order = []
    while ready:
        key = ready.popleft()
        order.append(key)
        for dependent in dependents.get(key, ()):
            pending[dependent] -= 1
            if not pending[dependent]:
                ready.append(dependent)
    return {"formulas": formulas, "order": order,
            "blocked": [key for key in formulas if pending[key]],
            "dependencies": dependencies, "edges_examined": edges, "range_scans": scans}


def validate_acyclic(sheets):
    graph = formula_graph(sheets)
    if graph["blocked"]:
        raise FormulaDependencyError("circular_dependency")
