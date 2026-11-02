from __future__ import annotations

import unittest

from app.ui.omission_page import calculate_omission_matrix, omission_ratio_color


class _Draw:
    def __init__(self, issue: int, number: str):
        self.issue = str(issue)
        self.number = number


class OmissionMatrixTests(unittest.TestCase):
    def test_shape_events_use_real_digits(self):
        rows = [
            _Draw(1, "1+2+3=6"),
            _Draw(2, "3+2+1=6"),
            _Draw(3, "4+4+5=13"),
            _Draw(4, "7+7+7=21"),
        ]
        metrics, sample_count = calculate_omission_matrix(rows)
        self.assertEqual(4, sample_count)
        self.assertEqual(2, metrics["顺子"].actual_count)
        self.assertEqual(1, metrics["对子"].actual_count)
        self.assertEqual(1, metrics["豹子"].actual_count)

    def test_current_omission_color_boundaries(self):
        self.assertEqual("#263b59", omission_ratio_color(199, 100).name())
        self.assertEqual("#ea580c", omission_ratio_color(200, 100).name())
        self.assertEqual("#ea580c", omission_ratio_color(399, 100).name())
        self.assertEqual("#2f6fed", omission_ratio_color(400, 100).name())
        self.assertEqual("#2f6fed", omission_ratio_color(499, 100).name())
        self.assertEqual("#d64545", omission_ratio_color(500, 100).name())
        self.assertEqual("#d64545", omission_ratio_color(800, 100).name())

    def test_sum_tail_events_are_calculated_from_real_totals(self):
        rows = [
            _Draw(1, "9+9+0=18"),
            _Draw(2, "9+9+5=23"),
            _Draw(3, "0+1+9=10"),
            _Draw(4, "9+9+9=27"),
        ]
        metrics, sample_count = calculate_omission_matrix(rows)
        self.assertEqual(4, sample_count)
        self.assertEqual(1, metrics["8尾"].actual_count)
        self.assertEqual(3, metrics["8尾"].current_omission)
        self.assertEqual(1, metrics["3尾"].actual_count)
        self.assertEqual(2, metrics["3尾"].current_omission)
        self.assertEqual(1, metrics["0尾"].current_omission)
        self.assertEqual(0, metrics["7尾"].current_omission)


if __name__ == "__main__":
    unittest.main()
