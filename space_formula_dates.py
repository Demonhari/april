"""Numeric Excel 1900-system date previews, without locale/timezone guessing.

Workbook exports use openpyxl's 1900 system. Preserve Excel's historical serial
60 (1900-02-29) rather than silently changing formulas around that date. Dates
supplied as text, 1904 workbooks and volatile TODAY/NOW are not evaluated here.
"""
import calendar
from datetime import date, timedelta
import math

from space_formula_preview import FormulaError, Unavailable, number, scalar

EPOCH = date(1899, 12, 31)
MAX_SERIAL = 2958465


def _serial(value):
    if isinstance(scalar(value), str):
        # Parsing text dates depends on workbook locale; don't hide unsupported
        # parsing as a calculation error which IFERROR could replace with zero.
        raise Unavailable()
    value = number(value)
    if not 0 <= value < MAX_SERIAL + 1:
        raise FormulaError()
    return value


def _to_serial(value):
    return (value - EPOCH).days + (value >= date(1900, 3, 1))


def _parts(serial):
    serial = math.trunc(serial)
    if serial == 0:
        return 1900, 1, 0
    if serial == 60:
        return 1900, 2, 29
    value = EPOCH + timedelta(days=serial - (serial > 60))
    return value.year, value.month, value.day


def date_function(name, args):
    if name == "DATE":
        year, month, day = (math.trunc(number(arg)) for arg in args)
        if not 0 <= year <= 9999 or abs(month) > 120000 or abs(day) > 3660000:
            raise FormulaError()
        if year < 1900:
            year += 1900
        year, month_zero = divmod(year * 12 + month - 1, 12)
        if not 1 <= year <= 9999:
            raise FormulaError()
        result = _to_serial(date(year, month_zero + 1, 1)) + day - 1
        if not 0 <= result <= MAX_SERIAL:
            raise FormulaError()
        return result
    if name == "DAYS":
        return _serial(args[0]) - _serial(args[1])
    serial = _serial(args[0])
    year, month, day = _parts(serial)
    if name in {"YEAR", "MONTH", "DAY"}:
        return {"YEAR": year, "MONTH": month, "DAY": day}[name]
    if name == "EOMONTH":
        offset = math.trunc(number(args[1]))
        year, month_zero = divmod(year * 12 + month - 1 + offset, 12)
        if not 1900 <= year <= 9999:
            raise FormulaError()
        month = month_zero + 1
        return 60 if (year, month) == (1900, 2) else _to_serial(date(year, month, calendar.monthrange(year, month)[1]))
    if name == "WEEKDAY":
        mode = number(args[1]) if len(args) == 2 else 1.0
        if not mode.is_integer() or mode not in {1, 2, 3, 11, 12, 13, 14, 15, 16, 17}:
            raise FormulaError()
        monday = (math.trunc(serial) - 2) % 7
        if mode == 3:
            return monday
        start = 6 if mode in {1, 17} else 0 if mode in {2, 11} else int(mode) - 11
        return (monday - start) % 7 + 1
    raise Unavailable()
