"""Bounded typed preview of validated, typed Space workbook formulas.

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
    """A construct which this bounded preview does not implement."""


class FormulaError(Unavailable):
    """A supported expression with an Excel-like value/arithmetic error.

    IFERROR may handle these errors, but never unsupported expressions, failed
    dependencies or reference limits. This keeps partial previews explicit.
    """


class RangeValues(list):
    def __init__(self, values, shape):
        super().__init__(values)
        self.shape = shape


def scalar(value):
    if isinstance(value, list):
        if len(value) != 1:
            raise FormulaError()
        return value[0]
    return value


def number(value):
    value = scalar(value)
    if value is None:
        return 0.0
    if type(value) not in (int, float, bool) or not math.isfinite(value):
        raise FormulaError()
    return float(value)


def finite(value):
    if not math.isfinite(value) or abs(value) > 1e100:
        raise FormulaError()
    return value


def truth(value):
    value = scalar(value)
    if value is None:
        return False
    if type(value) not in (bool, int, float):
        raise FormulaError()
    return bool(value)


def compare(left, right, operator):
    left, right = scalar(left), scalar(right)
    # Blank references compare with zero or the empty string, depending on the
    # other operand. Numeric-looking strings are never converted to numbers.
    if left is None:
        left = "" if isinstance(right, str) else False if type(right) is bool else 0
    if right is None:
        right = "" if isinstance(left, str) else False if type(left) is bool else 0
    numeric = type(left) in (int, float) and type(right) in (int, float)
    same = type(left) is type(right) or numeric
    if not same:
        if operator in ("=", "<>"):
            return operator == "<>"
        raise FormulaError()
    if isinstance(left, str):
        left, right = left.casefold(), right.casefold()
    return {"=": lambda: left == right, "<>": lambda: left != right,
            "<": lambda: left < right, ">": lambda: left > right,
            "<=": lambda: left <= right, ">=": lambda: left >= right}[operator]()


def exact_match(needle, value):
    # Excel's "exact" lookup mode still interprets wildcard strings. Avoid
    # silently treating a pattern as literal text in this smaller evaluator.
    if isinstance(needle, str) and any(c in needle for c in "*?~"):
        raise Unavailable()
    return compare(needle, value, "=")


def criterion(value):
    import re
    value = scalar(value)
    operator = "="
    if isinstance(value, str):
        if any(c in value for c in "*?~"):
            raise Unavailable()
        match = re.match(r"^(<=|>=|<>|=|<|>)(.*)$", value, re.DOTALL)
        if match:
            operator, value = match.groups()
        if re.fullmatch(r"[+-]?(?:[0-9]+(?:[.][0-9]*)?|[.][0-9]+)(?:[eE][+-]?[0-9]+)?", value):
            value = finite(float(value))
    def matches(candidate):
        try:
            return compare(candidate, value, operator)
        except FormulaError:
            # Ordering criteria select only comparable typed values.
            return False
    return matches


class Expression:
    """Parse data into a small expression tree; never eval formula text.

    Parsing and evaluation are separate so IF evaluates only its chosen branch.
    Tokens, workbook references and results all retain their existing bounds.
    """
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
        tree = self.expr()
        if self.peek() is not None:
            raise Unavailable()
        result = scalar(self.evaluate(tree))
        if result is None:
            return 0.0
        if type(result) is bool:
            return result
        if isinstance(result, str) and len(result) <= 2000:
            return result
        if type(result) in (int, float):
            return finite(result)
        raise FormulaError()

    def expr(self, minimum=0):
        token = self.take()
        if token.type == "OPERATOR-PREFIX" and token.value in ("+", "-"):
            value = ("unary", token.value, self.expr(6))
        elif token.type == "PAREN" and token.subtype == "OPEN":
            value = self.expr()
            self.consume("PAREN", "CLOSE")
        elif token.type == "OPERAND" and token.subtype == "NUMBER":
            value = ("literal", finite(float(token.value)))
        elif token.type == "OPERAND" and token.subtype == "TEXT":
            value = ("literal", token.value[1:-1].replace('""', '"'))
        elif token.type == "OPERAND" and token.subtype == "LOGICAL":
            value = ("literal", token.value.upper() == "TRUE")
        elif token.type == "OPERAND" and token.subtype == "RANGE":
            value = ("reference", token.value)
        elif token.type == "FUNC" and token.subtype == "OPEN":
            args = [self.expr()]
            while self.peek() and self.peek().type == "SEP":
                self.consume("SEP", "ARG")
                args.append(self.expr())
            self.consume("FUNC", "CLOSE")
            value = ("call", token.value[:-1].upper(), args)
        else:
            raise Unavailable()
        while self.peek():
            token = self.peek()
            if token.type == "OPERATOR-POSTFIX" and token.value == "%":
                self.take()
                value = ("percent", value)
                continue
            if token.type != "OPERATOR-INFIX":
                break
            precedence = {"=": 1, "<>": 1, "<": 1, ">": 1, "<=": 1, ">=": 1,
                          "&": 2, "+": 3, "-": 3, "*": 4, "/": 4, "^": 5}.get(token.value)
            if precedence is None or precedence < minimum:
                break
            self.take()
            value = ("binary", token.value, value, self.expr(precedence + 1))
        return value

    def evaluate(self, node):
        try:
            return self._evaluate(node)
        except ValueError as exc:
            if isinstance(exc, Unavailable):
                raise
            # math/statistics domain errors have ValueError rather than
            # ArithmeticError as their Python base; IFERROR may handle them.
            raise FormulaError() from None

    def _evaluate(self, node):
        kind = node[0]
        if kind == "literal":
            return node[1]
        if kind == "reference":
            return self.resolve(node[1])
        if kind == "unary":
            value = number(self.evaluate(node[2]))
            return value if node[1] == "+" else -value
        if kind == "percent":
            return finite(number(self.evaluate(node[1])) / 100)
        if kind == "binary":
            op = node[1]
            left, right = self.evaluate(node[2]), self.evaluate(node[3])
            if op in ("=", "<>", "<", ">", "<=", ">="):
                return compare(left, right, op)
            if op == "&":
                return self.text(left) + self.text(right)
            left, right = number(left), number(right)
            return finite({"+": lambda: left + right, "-": lambda: left - right,
                           "*": lambda: left * right, "/": lambda: left / right,
                           "^": lambda: math.pow(left, right)}[op]())
        name, nodes = node[1], node[2]
        self.check_function(name, len(nodes))
        if name == "IF" and len(nodes) in (2, 3):
            selected = 1 if truth(self.evaluate(nodes[0])) else 2
            return self.evaluate(nodes[selected]) if selected < len(nodes) else False
        if name == "IFERROR" and len(nodes) == 2:
            try:
                return self.evaluate(nodes[0])
            except (FormulaError, ArithmeticError):
                return self.evaluate(nodes[1])
        if name == "XLOOKUP":
            # Evaluate a missing-value fallback only if the exact lookup fails.
            # Unsupported modes/references are never hidden by that fallback.
            args = [self.evaluate(arg) if index != 3 else None for index, arg in enumerate(nodes)]
            index = self.modern_match(args[0], args[1], args[4] if len(args) > 4 else 0, args[5] if len(args) > 5 else 1)
            returns = args[2]
            if not isinstance(returns, RangeValues) or returns.shape != args[1].shape:
                raise Unavailable()
            if index is None:
                if len(nodes) > 3:
                    return self.evaluate(nodes[3])
                raise FormulaError()
            return returns[index]
        return self.function(name, [self.evaluate(arg) for arg in nodes])

    @staticmethod
    def check_function(name, count):
        many = {"SUM", "AVERAGE", "MIN", "MAX", "COUNT", "COUNTA", "PRODUCT", "MEDIAN", "AND", "OR", "CONCATENATE", "CONCAT", "SUMPRODUCT", "STDEV.S", "STDEV.P", "VAR.S", "VAR.P"}
        arities = {"CORREL": {2}, "RSQ": {2}, "SLOPE": {2}, "INTERCEPT": {2}, "FORECAST": {3}, "FORECAST.LINEAR": {3},
                   "PMT": {3,4,5}, "FV": {3,4,5}, "PV": {3,4,5}, "IF": {2, 3}, "IFERROR": {2}, "NOT": {1}, "ABS": {1}, "SQRT": {1}, "INT": {1}, "SIGN": {1},
                   "POWER": {2}, "MOD": {2}, "LARGE": {2}, "SMALL": {2}, "PERCENTILE": {2}, "ROUND": {2}, "ROUNDUP": {2}, "ROUNDDOWN": {2}, "TRUNC": {1, 2},
                   "LEN": {1}, "LEFT": {1, 2}, "RIGHT": {1, 2}, "MID": {3}, "LOWER": {1}, "UPPER": {1}, "TRIM": {1},
                   "VLOOKUP": {4}, "HLOOKUP": {4}, "INDEX": {2, 3}, "MATCH": {3}, "COUNTIF": {2}, "SUMIF": {2, 3}, "AVERAGEIF": {2, 3},
                   "XLOOKUP": {3, 4, 5, 6}, "XMATCH": {2, 3, 4}, "EXACT": {2}, "FIND": {2, 3}, "SUBSTITUTE": {3, 4}, "REPLACE": {4},
                   "COUNTBLANK": {1}, "ISBLANK": {1}, "ISNUMBER": {1}, "ISTEXT": {1}, "ISLOGICAL": {1},
                   "DATE": {3}, "YEAR": {1}, "MONTH": {1}, "DAY": {1}, "EOMONTH": {2}, "WEEKDAY": {1, 2}, "DAYS": {2}}
        valid = (name in many and count >= 1 or count in arities.get(name, set())
                 or name == "COUNTIFS" and count >= 2 and count % 2 == 0
                 or name == "TEXTJOIN" and count >= 3
                 or name in {"SUMIFS", "AVERAGEIFS"} and count >= 3 and count % 2 == 1)
        if not valid:
            raise Unavailable()

    @staticmethod
    def text(value):
        value = scalar(value)
        if value is None:
            return ""
        if type(value) is bool:
            return "TRUE" if value else "FALSE"
        if type(value) in (int, float):
            return format(finite(value), ".15g")
        if isinstance(value, str):
            return value
        raise FormulaError()

    @staticmethod
    def integer(value, low, high):
        value = number(value)
        if not value.is_integer() or not low <= value <= high:
            raise FormulaError()
        return int(value)

    def function(self, name, args):
        if name in {"CORREL", "SLOPE", "RSQ", "INTERCEPT", "FORECAST", "FORECAST.LINEAR"}:
            ys, xs = args[-2:]
            if not isinstance(xs, RangeValues) or not isinstance(ys, RangeValues) or xs.shape != ys.shape:
                raise FormulaError()
            pairs = [(x, y) for x, y in zip(xs, ys) if type(x) in (int, float) and type(y) in (int, float)]
            result = paired_statistics(pairs)
            if name in {"FORECAST", "FORECAST.LINEAR"}:
                return finite(result["intercept"] + result["slope"] * number(args[0]))
            value = result[name.lower()]
            if value is None:
                raise FormulaError()
            return value
        if name in {"PMT","FV","PV"}:
            rate, periods, amount = map(number, args[:3])
            other = number(args[3]) if len(args)>3 else 0
            due = self.integer(args[4],0,1) if len(args)>4 else 0
            if not -1 < rate <= 100 or not 0 < periods <= 12000:
                raise FormulaError()
            exponent = periods*math.log1p(rate)
            if abs(exponent)>225:
                raise FormulaError()
            growth = math.exp(exponent)
            factor = (math.expm1(exponent)/rate if rate else periods)*(1+rate*due)
            if not factor:
                raise FormulaError()
            if name == "PMT":
                return finite(-(amount*growth+other)/factor)
            if name == "PV":
                return finite(-(amount*factor+other)/growth)
            return finite(-(other*growth+amount*factor))
        if name in {"AND", "OR", "NOT"}:
            if name == "NOT":
                if len(args) != 1:
                    raise Unavailable()
                return not truth(args[0])
            tests = []
            for arg in args:
                if isinstance(arg, list):
                    tests.extend(truth(v) for v in arg if type(v) in (bool, int, float))
                else:
                    tests.append(truth(arg))
            if not tests:
                raise FormulaError()
            return all(tests) if name == "AND" else any(tests)
        if name == "COUNTA":
            return sum(v is not None for arg in args for v in (arg if isinstance(arg, list) else [arg]))
        if name == "COUNTBLANK":
            return sum(v is None or v == "" for v in (args[0] if isinstance(args[0], list) else [args[0]]))
        if name in {"ISBLANK", "ISNUMBER", "ISTEXT", "ISLOGICAL"}:
            value = scalar(args[0])
            return {"ISBLANK": value is None, "ISNUMBER": type(value) in (int, float), "ISTEXT": isinstance(value, str), "ISLOGICAL": type(value) is bool}[name]
        if name in {"DATE", "YEAR", "MONTH", "DAY", "EOMONTH", "WEEKDAY", "DAYS"}:
            from space_formula_dates import date_function
            return date_function(name, args)
        if name == "XMATCH":
            index = self.modern_match(args[0], args[1], args[2] if len(args) > 2 else 0, args[3] if len(args) > 3 else 1)
            if index is None:
                raise FormulaError()
            return index + 1
        if name in {"VLOOKUP", "HLOOKUP", "INDEX", "MATCH"}:
            return self.lookup(name, args)
        if name in {"COUNTIF", "SUMIF", "AVERAGEIF", "COUNTIFS", "SUMIFS", "AVERAGEIFS"}:
            return self.conditional(name, args)
        if name in {"LEN", "LEFT", "RIGHT", "MID", "LOWER", "UPPER", "TRIM", "CONCATENATE", "CONCAT", "TEXTJOIN", "EXACT", "FIND", "SUBSTITUTE", "REPLACE"}:
            return self.string_function(name, args)
        if name in {"LARGE", "SMALL", "PERCENTILE"}:
            if not isinstance(args[0], RangeValues):
                raise Unavailable()
            values = sorted(number(v) for v in args[0] if type(v) in (int, float))
            if not values:
                raise FormulaError()
            if name == "PERCENTILE":
                fraction = number(args[1])
                if not 0 <= fraction <= 1:
                    raise FormulaError()
                index = fraction * (len(values) - 1)
                low = math.floor(index)
                high = math.ceil(index)
                return finite(values[low] + (values[high] - values[low]) * (index - low))
            rank = self.integer(args[1], 1, len(values))
            return values[rank - 1] if name == "SMALL" else values[-rank]
        supported = {"SUM", "AVERAGE", "MIN", "MAX", "COUNT", "ABS", "MEDIAN", "SQRT", "INT", "SIGN", "POWER", "ROUND", "ROUNDUP", "ROUNDDOWN", "PRODUCT", "STDEV.S", "STDEV.P", "VAR.S", "VAR.P", "SUMPRODUCT", "MOD", "TRUNC"}
        if name not in supported:
            raise Unavailable()
        values = []
        for arg in args:
            if isinstance(arg, list):
                values.extend(number(v) for v in arg if type(v) in (int, float))
            else:
                values.append(number(arg))
        if name == "SUM":
            value = math.fsum(values)
        elif name == "PRODUCT":
            value = math.prod(values) if values else 0
        elif name in {"STDEV.S", "STDEV.P", "VAR.S", "VAR.P"} and len(values) >= (2 if name.endswith(".S") else 1):
            value = {"STDEV.S": statistics.stdev, "STDEV.P": statistics.pstdev,
                     "VAR.S": statistics.variance, "VAR.P": statistics.pvariance}[name](values)
        elif name == "SUMPRODUCT" and all(isinstance(arg, RangeValues) for arg in args):
            if not args[0] or len({arg.shape for arg in args}) != 1:
                raise FormulaError()
            value = math.fsum(math.prod(number(v) if type(v) in (int, float) else 0.0 for v in row) for row in zip(*args))
        elif name == "MOD" and len(args) == 2:
            value = number(args[0]) % number(args[1])
        elif name in {"ROUND", "ROUNDUP", "ROUNDDOWN", "TRUNC"} and len(args) in ((1, 2) if name == "TRUNC" else (2,)):
            from decimal import ROUND_DOWN, ROUND_UP, localcontext
            digits = self.integer(args[1], -15, 15) if len(args) == 2 else 0
            # Decimal's default precision is too short for the accepted 1e100
            # input range. Keep bounded precision high enough for these values.
            with localcontext() as context:
                context.prec = 120
                value = float(Decimal(str(number(args[0]))).quantize(Decimal(1).scaleb(-digits),
                              rounding=ROUND_HALF_UP if name == "ROUND" else ROUND_UP if name == "ROUNDUP" else ROUND_DOWN))
        elif name == "COUNT":
            value = len(values)
        elif name == "AVERAGE" and values:
            value = math.fsum(v / len(values) for v in values)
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
            value = (number(args[0]) > 0) - (number(args[0]) < 0)
        elif name == "POWER" and len(args) == 2:
            value = math.pow(number(args[0]), number(args[1]))
        else:
            raise Unavailable()
        return finite(value)

    def modern_match(self, needle, values, mode=0, direction=1):
        if not isinstance(values, RangeValues) or min(values.shape) != 1:
            raise Unavailable()
        if scalar(mode) != 0 or scalar(direction) not in (1, -1):
            raise Unavailable()
        needle = scalar(needle)
        indices = range(len(values)) if scalar(direction) == 1 else range(len(values) - 1, -1, -1)
        # In XLOOKUP/XMATCH mode zero, wildcard characters are literal text.
        return next((index for index in indices if compare(needle, values[index], "=")), None)

    def lookup(self, name, args):
        if name == "INDEX" and len(args) in (2, 3) and isinstance(args[0], RangeValues):
            values = args[0]
            height, width = values.shape
            if len(args) == 2:
                if height != 1 and width != 1:
                    raise Unavailable()
                return values[self.integer(args[1], 1, len(values)) - 1]
            row, column = self.integer(args[1], 1, height), self.integer(args[2], 1, width)
            return values[(row - 1) * width + column - 1]
        if name == "MATCH" and len(args) == 3 and isinstance(args[1], RangeValues):
            if scalar(args[2]) not in (0, False) or min(args[1].shape) != 1:
                raise Unavailable()
            needle = scalar(args[0])
            for index, value in enumerate(args[1], 1):
                if exact_match(needle, value):
                    return index
            raise FormulaError()
        if name in {"VLOOKUP", "HLOOKUP"} and len(args) == 4 and isinstance(args[1], RangeValues):
            if scalar(args[3]) not in (0, False):
                raise Unavailable()
            needle, values = scalar(args[0]), args[1]
            height, width = values.shape
            offset = self.integer(args[2], 1, width if name == "VLOOKUP" else height) - 1
            for index in range(height if name == "VLOOKUP" else width):
                location = index * width if name == "VLOOKUP" else index
                if exact_match(needle, values[location]):
                    return values[location + offset if name == "VLOOKUP" else offset * width + index]
            raise FormulaError()
        raise Unavailable()

    def conditional(self, name, args):
        if name in {"COUNTIF", "SUMIF", "AVERAGEIF"}:
            if len(args) not in ((2,) if name == "COUNTIF" else (2, 3)):
                raise Unavailable()
            pairs = args[:2]
            measure = args[2] if len(args) == 3 else args[0]
        else:
            pairs = args if name == "COUNTIFS" else args[1:]
            measure = args[0]
            if not pairs or len(pairs) % 2:
                raise Unavailable()
        ranges = pairs[::2]
        if not isinstance(measure, RangeValues) or not all(isinstance(r, RangeValues) and r.shape == measure.shape for r in ranges):
            raise Unavailable()
        predicates = [criterion(c) for c in pairs[1::2]]
        matches = [index for index in range(len(measure)) if all(test(r[index]) for r, test in zip(ranges, predicates))]
        if name.startswith("COUNT"):
            return len(matches)
        values = [number(measure[index]) for index in matches if type(measure[index]) in (int, float)]
        if name.startswith("SUM"):
            return finite(math.fsum(values))
        if not values:
            raise FormulaError()
        return finite(math.fsum(v / len(values) for v in values))

    def string_function(self, name, args):
        if name in {"CONCAT", "TEXTJOIN"}:
            pieces = [self.text(v) for arg in (args[2:] if name == "TEXTJOIN" else args) for v in (arg if isinstance(arg, list) else [arg])]
            separator = self.text(args[0]) if name == "TEXTJOIN" else ""
            if name == "TEXTJOIN" and truth(args[1]):
                pieces = [v for v in pieces if v != ""]
            if sum(map(len, pieces)) + len(separator) * max(0, len(pieces) - 1) > 2000:
                raise FormulaError()
            value = separator.join(pieces)
        elif name == "EXACT":
            return self.text(args[0]) == self.text(args[1])
        elif name == "FIND":
            needle, text = self.text(args[0]), self.text(args[1])
            start = self.integer(args[2], 1, len(text) + 1) if len(args) == 3 else 1
            index = text.find(needle, start - 1)
            if index < 0:
                raise FormulaError()
            return index + 1
        elif name == "SUBSTITUTE":
            text, old, new = [self.text(arg) for arg in args[:3]]
            occurrence = self.integer(args[3], 1, 100000) if len(args) == 4 else None
            if not old:
                value = text
            elif occurrence is None:
                if len(text) + text.count(old) * (len(new) - len(old)) > 2000:
                    raise FormulaError()
                value = text.replace(old, new)
            else:
                pieces = text.split(old)
                value = old.join(pieces[:occurrence]) + new + old.join(pieces[occurrence:]) if len(pieces) > occurrence else text
        elif name == "REPLACE":
            text, replacement = self.text(args[0]), self.text(args[3])
            start, count = self.integer(args[1], 1, 100000), self.integer(args[2], 0, 100000)
            value = text[:start - 1] + replacement + text[start - 1 + count:]
        elif name == "CONCATENATE":
            value = "".join(self.text(arg) for arg in args)
        elif name in {"LEN", "LOWER", "UPPER", "TRIM"} and len(args) == 1:
            value = self.text(args[0])
            if name == "LEN":
                return len(value)
            value = value.lower() if name == "LOWER" else value.upper() if name == "UPPER" else " ".join(part for part in value.split(" ") if part)
        elif name in {"LEFT", "RIGHT"} and len(args) in (1, 2):
            value = self.text(args[0])
            count = self.integer(args[1], 0, 2000) if len(args) == 2 else 1
            value = value[:count] if name == "LEFT" else value[-count:] if count else ""
        elif name == "MID" and len(args) == 3:
            value = self.text(args[0])
            start, count = self.integer(args[1], 1, 2001), self.integer(args[2], 0, 2000)
            value = value[start - 1:start - 1 + count]
        else:
            raise Unavailable()
        if len(value) > 2000:
            raise FormulaError()
        return value


def calculation_report(spec, *, reference_budget=100000):
    """Compute a bounded typed subset in dependency order, without saving.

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
        except (ArithmeticError, RecursionError, FormulaError):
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
                    label = (("TRUE" if values[key] else "FALSE") if type(values[key]) is bool else values[key] if isinstance(values[key], str) else format(values[key], ".12g")) if outcome["status"] == "calculated" else "Not calculated locally" + notes.get(outcome["reason"], "")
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
            "note": "Bounded typed preview in dependency order; exported formulas are unchanged."}


def paired_statistics(pairs):
    """Least squares using paired numeric observations with a free intercept."""
    if len(pairs) < 2:
        raise FormulaError()
    xs, ys = zip(*pairs)
    if min(xs) == max(xs):
        raise FormulaError()
    xbar, ybar = statistics.fmean(xs), statistics.fmean(ys)
    xx = math.fsum((x-xbar)**2 for x in xs)
    yy = math.fsum((y-ybar)**2 for y in ys) if min(ys) != max(ys) else 0.0
    if not xx:
        raise FormulaError()
    xy = math.fsum((x-xbar)*(y-ybar) for x,y in pairs) if yy else 0.0
    slope = finite(xy/xx)
    correlation = max(-1.0, min(1.0, finite(xy/math.sqrt(xx)/math.sqrt(yy)))) if yy else None
    return {"slope": slope, "intercept": finite(ybar-slope*xbar),
            "correl": correlation, "rsq": correlation**2 if yy else None}


def analyze_columns(spec, sheet_index, x, y, first_row):
    """Summarize exact numeric pairs locally. Never use formatted preview text as data."""
    from chat import ChatError
    sheets = spec.get("sheets", [{"name": "Data", "rows": spec.get("rows", [])}])
    if not all(type(n) is int for n in (x, y, sheet_index, first_row)) or not 0 <= sheet_index < len(sheets):
        raise ChatError("Select a worksheet and two numeric columns.")
    sheet = sheets[sheet_index]
    rows = sheet["rows"]
    if (not rows or x == y or not 0 <= min(x, y) <= max(x, y) < len(rows[0])
            or not 1 <= first_row <= len(rows)):
        raise ChatError("Select two different columns and a valid starting row.")
    computed = {(c["row"], c["column"]):c for c in calculation_report(spec)["cells"]
                if c["sheet"] == sheet["name"]}
    pairs = []
    for i, row in enumerate(rows[first_row-1:], first_row):
        pair = []
        for index in (x, y):
            cell = row[index]
            if isinstance(cell, dict) and "formula" in cell:
                result = computed.get((i, index+1), {})
                if result.get("status") != "calculated":
                    raise ChatError("A selected formula on row "+str(i)+" cannot be calculated locally.")
                cell = result["value"]
            elif isinstance(cell, dict):
                cell = cell.get("value")
            pair.append(cell)
        if all(type(v) in (float, int) for v in pair):
            pairs.append(pair)
    try:
        stats = paired_statistics(pairs)
    except (ArithmeticError, FormulaError):
        raise ChatError("Use at least two numeric pairs with distinct X values in the supported range.") from None
    return {**stats, "count": len(pairs), "excluded": len(rows)-first_row+1-len(pairs),
            "points": pairs, "local_only": True}


def calculated_rows(spec):
    """Return preview-only copies; caller must pass a validated Space workbook."""
    return calculation_report(spec)["sheets"]
