import unittest
from data_analysis import analyze_csv, linear_trend, DataError
class DataTests(unittest.TestCase):
    def test_csv(self):
        result=analyze_csv("Name,Value\nA,10\nB,20\nC,\nD,no")
        self.assertEqual(result["columns"][1]["mean"],15)
        self.assertEqual(result["columns"][1]["missing_count"],1)
        self.assertEqual(result["columns"][1]["nonnumeric_count"],1)
        with self.assertRaises(DataError):analyze_csv("a,b\n1")
    def test_regression(self):
        self.assertAlmostEqual(linear_trend([1,2,3],[3,5,7],[4])["predictions"][0]["estimate"],9)
        with self.assertRaises(DataError):linear_trend([1,1],[2,3],[4])
        with self.assertRaises(DataError):linear_trend([True,2],[2,3],[4])
