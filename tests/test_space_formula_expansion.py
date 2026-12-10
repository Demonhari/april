"""Bounded modern lookup, text and Excel-date preview semantics."""
import copy
import io
import unittest

from openpyxl import load_workbook
from artifacts import file_bytes, validate
from space_formula_preview import calculation_report


def book(expressions):
    return validate({"format": "xlsx", "title": "Expanded formulas", "sheets": [
        {"name": "Data", "rows": [["Alpha", 1, None], ["alpha", 2, ""], ["*", "001", True], ["Beta", 4, False]]},
        {"name": "Results", "rows": [[{"formula": formula} for formula in expressions]]}]})


class ExpandedFormulaTests(unittest.TestCase):
    def check(self, cases):
        original = book(list(cases))
        saved = copy.deepcopy(original)
        report = calculation_report(original)
        for row in report["cells"]:
            with self.subTest(formula=row["formula"]):
                self.assertEqual(row["status"], "calculated")
                self.assertEqual(row.get("value"), cases[row["formula"]])
        self.assertEqual(original, saved)
        return original

    def test_exact_lookup_reverse_duplicate_literal_wildcards_and_lazy_fallback(self):
        cases = {
            '=XLOOKUP("alpha",Data!A1:A4,Data!B1:B4)': 1,
            '=XLOOKUP("alpha",Data!A1:A4,Data!B1:B4,"missing",0,-1)': 2,
            '=XLOOKUP("*",Data!A1:A4,Data!B1:B4)': "001",
            '=XLOOKUP("missing",Data!A1:A4,Data!B1:B4,"No match")': "No match",
            '=XLOOKUP("Alpha",Data!A1:A4,Data!B1:B4,1/0)': 1,
            '=IFERROR(XLOOKUP("missing",Data!A1:A4,Data!B1:B4),99)': 99,
            '=XMATCH("ALPHA",Data!A1:A4)': 1,
            '=XMATCH("alpha",Data!A1:A4,0,-1)': 2,
            '=XMATCH("*",Data!A1:A4)': 3,
            '=IFERROR(XMATCH(1,Data!B1:B4),0)': 1,
            '=IFERROR(XMATCH("1",Data!B1:B4),0)': 0,
        }
        spec = self.check(cases)
        exported = load_workbook(io.BytesIO(file_bytes(spec)))
        self.assertEqual([cell.value for cell in exported["Results"][1]], list(cases))
        self.assertTrue(all(cell.data_type == "f" for cell in exported["Results"][1]))

    def test_text_functions_and_type_tests_preserve_literals_and_blank_distinctions(self):
        self.check({
            '=CONCAT(Data!A1:A2,"/",Data!B1:B2)': "Alphaalpha/12",
            '=TEXTJOIN("/",TRUE,Data!C1:C4)': "TRUE/FALSE",
            '=TEXTJOIN("/",FALSE,Data!C1:C4)': "//TRUE/FALSE",
            '=EXACT("Alpha","alpha")': False,
            '=FIND("ha","Alpha")': 4,
            '=FIND("a","banana",3)': 4,
            '=IFERROR(FIND("A","alpha"),0)': 0,
            '=SUBSTITUTE("a-a-a","a","x",2)': "a-x-a",
            '=SUBSTITUTE("a-a-a","a","x")': "x-x-x",
            '=SUBSTITUTE("a-a","","x")': "a-a",
            '=REPLACE("abcdef",2,3,"XYZ")': "aXYZef",
            '=REPLACE("abc",20,2,"Z")': "abcZ",
            '=COUNTBLANK(Data!C1:C4)': 2,
            '=ISBLANK(Data!C1)': True,
            '=ISBLANK(Data!C2)': False,
            '=ISNUMBER(Data!B1)': True,
            '=ISNUMBER(Data!C3)': False,
            '=ISTEXT(Data!B3)': True,
            '=ISLOGICAL(Data!C4)': True,
        })

    def test_1900_date_system_overflow_month_end_leap_compatibility_and_weekdays(self):
        self.check({
            '=DATE(2026,12,10)': 46366,
            '=DATE(2026,14,2)': 46420,
            '=DATE(2026,3,0)': 46081,
            '=DATE(126,1,1)': 46023,
            '=DATE(1900,2,29)': 60,
            '=DATE(1900,3,0)': 60,
            '=YEAR(60)': 1900,
            '=MONTH(60)': 2,
            '=DAY(60)': 29,
            '=DAY(0)': 0,
            '=EOMONTH(DATE(2024,1,15),1)': 45351,
            '=EOMONTH(DATE(1900,1,1),1)': 60,
            '=YEAR(DATE(2026,12,10)+0.75)': 2026,
            '=WEEKDAY(DATE(2026,12,10))': 5,
            '=WEEKDAY(DATE(2026,12,10),2)': 4,
            '=WEEKDAY(DATE(2026,12,10),3)': 3,
            '=WEEKDAY(DATE(2026,12,10),14)': 1,
            '=DAYS(DATE(2026,12,10),DATE(2026,12,1))': 9,
            '=DAYS(100.75,100.25)': .5,
            '=IFERROR(DATE(10000,1,1),"invalid")': "invalid",
        })

    def test_unsupported_modes_locale_dates_shapes_and_budgets_stay_visible(self):
        cases = ['=IFERROR(XMATCH("A",Data!A1:A4,1),0)',
                 '=IFERROR(XLOOKUP("A",Data!A1:A4,Data!B1:B4,"fallback",2),0)',
                 '=IFERROR(XLOOKUP("A",Data!A1:A4,Data!B1:C4,"fallback"),0)',
                 '=IFERROR(YEAR("12/10/2026"),0)']
        report = calculation_report(book(cases))
        self.assertTrue(all(row["status"] == "unavailable" and row["reason"] == "unsupported_expression" for row in report["cells"]))
        report = calculation_report(book(['=IFERROR(XMATCH("Alpha",Data!A1:A4),0)']), reference_budget=1)
        self.assertEqual(report["cells"][0]["reason"], "reference_limit")
