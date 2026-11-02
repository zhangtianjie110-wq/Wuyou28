from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QLabel

from strategy_lab.statistics_result_page import StrategyLabStatisticsResultPage


class _MustNotReadAdapter:
    def load(self, *args, **kwargs):
        raise AssertionError("unavailable historical result must not load unrelated live statistics")


def test_unavailable_history_result_does_not_show_unrelated_statistics():
    app = QApplication.instance() or QApplication([])
    page = StrategyLabStatisticsResultPage(
        data_adapter=_MustNotReadAdapter(),
        defer_initial_refresh=True,
    )
    try:
        page.set_unavailable_result(
            "该历史记录没有可用的单次回测结果，未使用其他实验数据代替。"
        )
        assert page.action_hint.text() == "该历史记录没有可用的单次回测结果，未使用其他实验数据代替。"
        subtitle = page.summary_card.layout_body.itemAt(1).widget()
        assert "结果不可用" in subtitle.text()
        assert all(
            label.text() == "—"
            for stat in page.stat_cards.values()
            for label in stat.findChildren(QLabel, "StatNumber")
        )
        assert not page.detail_button.isEnabled()
        # Switching to a valid result clears the unavailable state.
        page.set_persisted_result(
            {
                "candidate": {
                    "condition_id": "COND-1",
                    "condition_name": "测试条件",
                    "overall_result": {
                        "valid_samples": 2,
                        "hit_count": 1,
                        "hit_rate": 50.0,
                        "max_consecutive_hits": 1,
                        "max_consecutive_misses": 1,
                        "details": [{"prediction": "小单"}],
                    },
                    "experiment": {"experiment_id": "EXP-1"},
                },
                "experiment": {"experiment_id": "EXP-1"},
            },
            {"result_summary": {"period": "最近20期", "sample_count": 2}},
        )
        assert page.detail_button.isEnabled()
        assert "历史回测" in subtitle.text()
        assert page.action_hint.text().find("小单") >= 0
    finally:
        page.close()
        page.deleteLater()
        app.processEvents()
