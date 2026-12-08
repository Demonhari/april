"""Bounded numerical preview of validated, typed Space workbook formulas.

This is deliberately not an Excel engine. Unsupported syntax and results are
reported rather than guessed. Never execute formula text or follow references
outside the already validated workbook.
"""
import math
from decimal import Decimal, ROUND_HALF_UP
import statistics
from openpyxl.formula import Tokenizer
from formula_dependencies import formula_graph, reference_bounds, FormulaDependencyError


class Unavailable(ValueError):
    pass


class RangeValues(list):
    def __init__(self, values, shape):
        super().__init__(values)
        self.shape = shape


def number(value):
    if isinstance(value, list):
        if len(value) != 1:
            raise Unavailable()
        value = value[0]
    if value is None:
        return 0.0
    if type(value) not in (int, float) or not math.isfinite(value):
        raise Unavailable()
    return float(value)


def finite(value):
    if not math.isfinite(value) or abs(value) > 1e100:
        raise Unavailable()
    return value


class Expression:
    def __init__(self, formula, resolve):
        self.tokens = [t for t in Tokenizer(formula).items if t.type != "WHITE-SPACE"]
        if not 1 <= len(self.tokens) <= 120:
            raise Unavailable()
        self.index = 0
        self.resolve = resolve

    def peek(self):
        return self.tokens[self.index] if self.index < len(self.tokens) else None

    def take(self):
        token = self.peek()
        if token is None:
            raise Unavailable()
        self.index += 1
        return token

    def consume(self, kind, subtype):
        token = self.take()
        if (token.type, token.subtype) != (kind, subtype):
            raise Unavailable()

    def calculate(self):
        result = number(self.expr())
        if self.peek() is not None:
            raise Unavailable()
        return finite(result)

    def expr(self, minimum=0):
        token = self.take()
        if token.type == "OPERATOR-PREFIX" and token.value in ("+", "-"):
            value = number(self.expr(3))
            value = value if token.value == "+" else -value
        elif token.type == "PAREN" and token.subtype == "OPEN":
            value = self.expr()
            self.consume("PAREN", "CLOSE")
        elif token.type == "OPERAND" and token.subtype == "NUMBER":
            value = finite(float(token.value))
        elif token.type == "OPERAND" and token.subtype == "RANGE":
            value = self.resolve(token.value)
        elif token.type == "FUNC" and token.subtype == "OPEN":
            name = token.value[:-1].upper()
            if name not in {"SUM", "AVERAGE", "MIN", "MAX", "COUNT", "ABS", "MEDIAN", "SQRT", "INT", "SIGN", "POWER", "ROUND", "PRODUCT", "STDEV.S", "STDEV.P", "VAR.S", "VAR.P", "SUMPRODUCT", "MOD", "TRUNC"}:
                raise Unavailable()
            args = [self.expr()]
            while self.peek() and self.peek().type == "SEP":
                self.consume("SEP", "ARG")
                args.append(self.expr())
            self.consume("FUNC", "CLOSE")
            values = []
            for arg in args:
                if isinstance(arg, list):
                    values.extend(number(v) for v in arg if type(v) in (int, float))
                else:
                    values.append(number(arg))
            if name == "SUM":
                value = sum(values)
            elif name == "PRODUCT":
                value = math.prod(values) if values else 0
            elif name in {"STDEV.S","STDEV.P","VAR.S","VAR.P"} and len(values) >= (2 if name.endswith(".S") else 1):
                fn = {"STDEV.S":statistics.stdev,"STDEV.P":statistics.pstdev,
                      "VAR.S":statistics.variance,"VAR.P":statistics.pvariance}[name]
                value = fn(values)
            elif name == "SUMPRODUCT" and all(isinstance(arg,list) for arg in args):
                if not args[0] or not all(isinstance(arg, RangeValues) for arg in args) or len({arg.shape for arg in args}) != 1:
                    raise Unavailable()
                # Excel treats nonnumeric range entries as zero. The preview
                # never evaluates text or changes the saved cells.
                value = math.fsum(math.prod(number(v) if type(v) in (int,float) else 0.0 for v in row) for row in zip(*args))
            elif name == "MOD" and len(args) == 2:
                value = number(args[0]) % number(args[1])
            elif name == "TRUNC" and len(args) in (1,2):
                digits = number(args[1]) if len(args)==2 else 0.0
                if not digits.is_integer() or not -15 <= digits <= 15:
                    raise Unavailable()
                from decimal import ROUND_DOWN
                value = float(Decimal(str(number(args[0]))).quantize(
                    Decimal(1).scaleb(-int(digits)),rounding=ROUND_DOWN))
            elif name == "COUNT":
                value = len(values)
            elif name == "AVERAGE" and values:
                value = sum(values) / len(values)
            elif name == "MIN":
                value = min(values, default=0)
            elif name == "MAX":
                value = max(values, default=0)
            elif name == "ABS" and len(args) == 1:
                value = abs(number(args[0]))
            elif name == "MEDIAN" and values:
                value = statistics.median(values)
            elif name == "SQRT" and len(args) == 1:
                value = math.sqrt(number(args[0]))
            elif name == "INT" and len(args) == 1:
                value = math.floor(number(args[0]))
            elif name == "SIGN" and len(args) == 1:
                scalar = number(args[0])
                value = (scalar > 0) - (scalar < 0)
            elif name == "POWER" and len(args) == 2:
                value = math.pow(number(args[0]), number(args[1]))
            elif name == "ROUND" and len(args) == 2:
                digits = number(args[1])
                if not digits.is_integer() or not -15 <= digits <= 15:
                    raise Unavailable()
                value = float(Decimal(str(number(args[0]))).quantize(
                    Decimal(1).scaleb(-int(digits)), rounding=ROUND_HALF_UP))
            else:
                raise Unavailable()
            value = finite(value)
        else:
            raise Unavailable()
        while self.peek():
            token = self.peek()
            if token.type == "OPERATOR-POSTFIX" and token.value == "%":
                self.take()
                value = finite(number(value) / 100)
                continue
            if token.type != "OPERATOR-INFIX":
                break
            precedence = {"+": 1, "-": 1, "*": 2, "/": 2}.get(token.value)
            if precedence is None or precedence < minimum:
                break
            self.take()
            left, right = number(value), number(self.expr(precedence + 1))
            if token.value == "+":
                value = left + right
            elif token.value == "-":
                value = left - right
            elif token.value == "*":
                value = left * right
            else:
                value = left / right
            value = finite(value)
        return value


def calculation_report(spec, *, reference_budget=100000):
    """Compute a bounded numeric subset in dependency order, without saving.

    Values are memoized once per formula, independent of worksheet/cell order.
    Cycles, unsupported formulas, failed dependencies and exhausted budgets are
    explicit outcomes. They never become numeric zero or a saved cached value.
    The exported formula expression remains the original validated expression.
    """
    if type(reference_budget) is not int or not 1 <= reference_budget <= 100000:
        raise ValueError("Use a reference budget between one and 100,000 cells.")
    sheets = spec.get("sheets", [{"name": "Data", "rows": spec.get("rows", [])}])
    values, formulas, outcomes, rendered = {}, {}, {}, []
    unavailable = object()
    for sheet in sheets:
        for r, row in enumerate(sheet["rows"], 1):
            for c, cell in enumerate(row, 1):
                key = (sheet["name"], r, c)
                if isinstance(cell, dict) and "formula" in cell:
                    formulas[key] = cell["formula"]
                else:
                    values[key] = cell.get("value") if isinstance(cell, dict) else cell
    budget = reference_budget
    graph_error = None
    try:
        graph = formula_graph(sheets)
    except FormulaDependencyError as exc:
        graph_error = exc.code
        graph = {"order": [], "blocked": list(formulas), "edges_examined": 0, "range_scans": 0}
    for key in graph["blocked"]:
        values[key] = unavailable
        outcomes[key] = {"status": "unavailable", "reason": graph_error or "circular_dependency"}
    for key in graph["order"]:
        reason = "unsupported_expression"

        def resolve(ref):
            nonlocal budget, reason
            target, r1, c1, r2, c2 = reference_bounds(ref, key[0])
            count = (r2 - r1 + 1) * (c2 - c1 + 1)
            if count < 1 or count > budget:
                reason = "reference_limit"
                raise Unavailable()
            budget -= count
            result = [values[(target, ri, ci)] for ri in range(r1, r2 + 1) for ci in range(c1, c2 + 1)]
            if any(v is unavailable for v in result):
                reason = "dependency_unavailable"
                raise Unavailable()
            return RangeValues(result, (r2 - r1 + 1, c2 - c1 + 1))

        try:
            value = Expression(formulas[key], resolve).calculate()
            outcomes[key] = {"status": "calculated", "value": value}
        except (ArithmeticError, RecursionError):
            value = unavailable
            outcomes[key] = {"status": "unavailable", "reason": "invalid_result"}
        except (ValueError, TypeError, KeyError):
            value = unavailable
            outcomes[key] = {"status": "unavailable", "reason": reason}
        values[key] = value
    notes = {"circular_dependency": " (circular dependency)",
             "reference_limit": " (reference limit)", "dependency_limit": " (dependency limit)"}
    cells = []
    for sheet in sheets:
        output_rows = []
        for r, row in enumerate(sheet["rows"], 1):
            output = []
            for c, cell in enumerate(row, 1):
                key = (sheet["name"], r, c)
                if key in formulas:
                    outcome = outcomes[key]
                    label = format(values[key], ".12g") if outcome["status"] == "calculated" else "Not calculated locally" + notes.get(outcome["reason"], "")
                    output.append(formulas[key] + " → " + label)
                    cells.append({"sheet": key[0], "row": r, "column": c, "formula": formulas[key], **outcome})
                else:
                    output.append(dict(cell) if isinstance(cell, dict) else cell)
            output_rows.append(output)
        rendered.append({"name": sheet["name"], "rows": output_rows})
    calculated = sum(cell["status"] == "calculated" for cell in cells)
    return {"sheets": rendered, "cells": cells, "formula_count": len(formulas), "calculated": calculated,
            "unavailable": len(formulas) - calculated, "references_used": reference_budget - budget,
            "reference_limit": reference_budget, "dependency_edges_examined": graph["edges_examined"],
            "local_only": True, "saved_values_changed": False,
            "note": "Bounded numeric preview in dependency order; exported formulas are unchanged."}


def calculated_rows(spec):
    """Return preview-only copies; caller must pass a validated Space workbook."""
    return calculation_report(spec)["sheets"]
