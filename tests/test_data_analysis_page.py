from __future__ import annotations

import os
import threading
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from app.ui.data_analysis_page import DataAnalysisPage


class BlockingDraws:
    def __init__(self):
        self.started = threading.Event()
        self.release = threading.Event()
        self.history_calls = 0

    @staticmethod
    def latest():
        return {"issue": "100", "number": "1+2+3=6"}

    def history(self, limit=500000):
        self.history_calls += 1
        self.started.set()
        self.release.wait(3)
        return [{"issue": "100", "number": "1+2+3=6"}]


class FakeGateway:
    def __init__(self):
        self.draws = BlockingDraws()


class DataAnalysisPageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_first_load_runs_off_gui_thread_and_reuses_unchanged_snapshot(self):
        gateway = FakeGateway()
        started = time.perf_counter()
        page = DataAnalysisPage(gateway)
        construction_ms = (time.perf_counter() - started) * 1000
        try:
            self.assertLess(
                construction_ms,
                120,
                f"page construction blocked for {construction_ms:.1f} ms",
            )
            self.assertTrue(gateway.draws.started.wait(1.0))
            self.assertIsNotNone(page._load_task)

            gateway.draws.release.set()
            deadline = time.monotonic() + 2.0
            while page._load_task is not None and time.monotonic() < deadline:
                self.app.processEvents()
                time.sleep(0.005)
            self.app.processEvents()

            self.assertIsNone(page._load_task)
            self.assertEqual(1, len(page.all_rows))
            self.assertEqual("1 次", page.heat_cells[6].value_label.text())
            self.assertEqual("0 期", page.sum_omission_cells[6].value_label.text())

            page.refresh()
            self.app.processEvents()
            self.assertEqual(1, gateway.draws.history_calls)
        finally:
            gateway.draws.release.set()
            page.close()
            self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
