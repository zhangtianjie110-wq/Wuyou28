"""Packaged Strategy Lab acceptance using only isolated temporary data."""

from __future__ import annotations

import json
import logging
import os
import tempfile
from pathlib import Path


def _emit(lines: list[str], line: str) -> None:
    lines.append(line)
    try:
        print(line, flush=True)
    except OSError:
        pass


def _values(table, column: int) -> list[str]:
    return [table.item(row, column).text() for row in range(table.rowCount())]


def run() -> int:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    os.environ["WUYOU28_TEST_MODE"] = "1"
    from PySide6.QtCore import QCoreApplication, QEvent, QThreadPool, Qt
    from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QTableWidgetItem
    import shiboken6

    from app.database import Database
    from app.ui.main_window import MainWindow
    from app.ui.ui_diy import UIConfigManager
    from strategy_lab.condition_generator_page import StrategyLabConditionGeneratorPage
    from strategy_lab.conditions import StrategyConditionGenerator
    from strategy_lab.phase1_page import StrategyLabPhase1Page
    from strategy_lab.rules import (
        DUAL_COMBINATION,
        SIZE_PARITY,
        prediction_options,
        validate_prediction,
        predict_for_row,
    )

    lines: list[str] = []
    report: dict[str, object] = {"status": "FAIL"}
    application = QApplication.instance()
    owns_application = application is None
    window = home = page = None
    try:
        logging.disable(logging.CRITICAL)
        application = application or QApplication([])
        root = Path(os.environ["WUYOU28_DEV_HOME"])
        root.mkdir(parents=True, exist_ok=True)
        window = MainWindow(
            Database(root / "acceptance.db"),
            ui_only=True,
            ui_config=UIConfigManager(root / "ui"),
            app_mode="DEV",
        )
        title = getattr(window, "strategy_lab_group_title", None)
        title_removed = title is None or title.isHidden()
        title_button = any(
            button.text().strip() == "策略实验室" and not button.isHidden()
            for button in window.findChildren(QPushButton, "NavButton")
        )
        nav_labels = [button.text().strip() for button in window.strategy_lab_nav_buttons]
        expected_nav = ["条件生成", "条件预测"]
        entries_promoted = all(
            button.objectName() == "NavButton"
            for button in window.strategy_lab_nav_buttons
        )
        if not title_removed or title_button or nav_labels != expected_nav or not entries_promoted:
            raise AssertionError("Strategy Lab navigation contract mismatch")
        _emit(lines, "LAB_GROUP_TITLE_REMOVED = YES")
        _emit(lines, "LAB_NAVIGABLE_ENTRY_COUNT = 2")
        _emit(lines, "LAB_ENTRIES_PROMOTED_TO_PRIMARY = YES")

        if prediction_options(SIZE_PARITY) != ("大", "小", "单", "双"):
            raise AssertionError("SIZE_PARITY domain mismatch")
        if prediction_options(DUAL_COMBINATION) != ("小单+大双", "小双+大单"):
            raise AssertionError("DUAL_COMBINATION domain mismatch")
        if any(
            validate_prediction(DUAL_COMBINATION, value)
            for value in ("大单", "大双", "小单", "小双")
        ):
            raise AssertionError("single four-combination accepted as dual prediction")
        _emit(lines, "SIZE_PARITY_GENERATOR_DOMAIN = PASS")
        _emit(lines, "DUAL_COMBO_GENERATOR_DOMAIN = PASS")

        from app.auto_backtest import convert_prediction
        for kind in (SIZE_PARITY, DUAL_COMBINATION):
            directional = StrategyConditionGenerator().generate(
                8 if kind == SIZE_PARITY else 4, condition_type=kind, ranked_predictions=True)
            seen_directions = {c.condition_id: set() for c in directional}
            counts = [10, 20, 30, 40]
            for offset in range(4):
                row = convert_prediction(dict(zip(
                    ("big_single", "big_double", "small_single", "small_double"),
                    counts[offset:] + counts[:offset])))
                outputs = {c.condition_id: predict_for_row(kind, row, c.params) for c in directional}
                if set(outputs.values()) != set(prediction_options(kind)):
                    raise AssertionError("same-issue condition directions remain collapsed")
                for cid, prediction in outputs.items():
                    seen_directions[cid].add(prediction)
            if not all(len(values) > 1 for values in seen_directions.values()):
                raise AssertionError("a directional condition was fixed to one prediction")
        _emit(lines, "DIVERSE_DYNAMIC_CONDITION_DIRECTIONS = PASS")

        home = StrategyLabPhase1Page(database=None)
        visible_predictions = []
        for row in range(home.condition_table.rowCount()):
            host = home.condition_table.cellWidget(row, 7)
            if host is not None:
                visible_predictions.extend(
                    label.text().strip()
                    for label in host.findChildren(QLabel, "StrategyLabPredictionTag")
                )
        legal_predictions = set(prediction_options(SIZE_PARITY)) | set(
            prediction_options(DUAL_COMBINATION)
        )
        if visible_predictions and any(value not in legal_predictions for value in visible_predictions):
            raise AssertionError(f"page prediction display mismatch: {visible_predictions}")
        if visible_predictions:
            _emit(lines, "POPULATED_STATE = PASS")
            _emit(lines, "NEXT_PREDICTION_DISPLAY = PASS")
        else:
            if home.condition_table.rowCount() != 0:
                raise AssertionError("empty page must contain no condition rows")
            _emit(lines, "EMPTY_STATE = PASS")
            generated = StrategyConditionGenerator().generate(2)
            if not generated or any(
                item.params.get("condition_type") != "DUAL_COMBINATION"
                or int(item.params.get("rule_version") or 0) != 2
                or (
                    item.params.get("selected_groups") is not None
                    and not validate_prediction(DUAL_COMBINATION, item.params.get("selected_groups"))
                )
                for item in generated
            ):
                raise AssertionError("real generator did not produce legal populated conditions")
            _emit(lines, "POPULATED_STATE = PASS")

        page = StrategyLabConditionGeneratorPage()
        table = page.candidate_table
        controller = page.candidate_sort
        headers = {
            1: "INSTALLED_SORT_PARTICIPATION",
            2: "INSTALLED_SORT_HITS",
            3: "INSTALLED_SORT_ERRORS",
            4: "INSTALLED_SORT_ACCURACY",
            5: "INSTALLED_SORT_MAX_WIN",
            6: "INSTALLED_SORT_MAX_LOSS",
        }

        def populate() -> None:
            controller.begin_refresh()
            table.clearContents()
            table.setRowCount(4)
            raw = (9, 100, None, 20)
            for row, number in enumerate(raw):
                table.setItem(row, 0, QTableWidgetItem(f"T-{row}"))
                for column in range(1, table.columnCount()):
                    value = "—" if number is None else (f"{number}%" if column == 4 else str(number))
                    table.setItem(row, column, QTableWidgetItem(value))
            controller.complete_refresh()

        populate()
        for column, label in headers.items():
            table.horizontalHeader().sectionClicked.emit(column)
            descending = _values(table, column)
            if descending != (["100%", "20%", "9%", "—"] if column == 4 else ["100", "20", "9", "—"]):
                raise AssertionError(f"{label} DESC mismatch: {descending}")
            if column == 4:
                _emit(lines, "INSTALLED_SORT_ACCURACY_DESC = PASS")
            table.horizontalHeader().sectionClicked.emit(column)
            ascending = _values(table, column)
            if ascending != (["9%", "20%", "100%", "—"] if column == 4 else ["9", "20", "100", "—"]):
                raise AssertionError(f"{label} ASC mismatch: {ascending}")
            _emit(lines, f"{label} = PASS")
            if column == 4:
                _emit(lines, "INSTALLED_SORT_ACCURACY_ASC = PASS")

        table.horizontalHeader().sectionClicked.emit(4)
        populate()
        if _values(table, 4) != ["100%", "20%", "9%", "—"]:
            raise AssertionError("sort state not preserved after refresh")
        header = table.horizontalHeader()
        if not header.isSortIndicatorShown() or header.sortIndicatorSection() != 4:
            raise AssertionError("sort indicator missing")
        _emit(lines, "INSTALLED_SORT_NULL_LAST = PASS")
        _emit(lines, "INSTALLED_SORT_INDICATOR = PASS")
        _emit(lines, "INSTALLED_SORT_STATE_PRESERVED = PASS")
        _emit(lines, "INSTALLED_SORTING = PASS")

        report = {"status": "PASS", "checks": lines}
        return_code = 0
    except Exception as exc:
        _emit(lines, f"STRATEGY_LAB_ACCEPTANCE = FAIL: {type(exc).__name__}: {exc}")
        report = {"status": "FAIL", "checks": lines, "error": f"{type(exc).__name__}: {exc}"}
        return_code = 79
    # Qt must destroy its widgets and deliver destroyed signals while Python
    # and PySide's dynamic metaobjects are alive. os._exit on Windows enters
    # DLL detach with retained widgets; Qt then drains deferred deletes and
    # invokes torn-down PySide state (native bad_array_new_length/FAST_FAIL 7).
    try:
        for widget in (page, home, window):
            if widget is not None and shiboken6.isValid(widget):
                widget.close()
        from app.ui.home_page import _HOME_DATA_POOL, _HOME_SYNC_POOL
        for pool in (_HOME_DATA_POOL, _HOME_SYNC_POOL, QThreadPool.globalInstance()):
            if not pool.waitForDone(5000):
                raise RuntimeError("acceptance worker did not finish before Qt teardown")
        for widget in (page, home, window):
            if widget is not None and shiboken6.isValid(widget):
                shiboken6.delete(widget)
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        if application is not None and owns_application:
            application.shutdown()
        _emit(lines, "QT_CLEAN_SHUTDOWN = PASS")
    except Exception as exc:
        _emit(lines, f"QT_CLEAN_SHUTDOWN = FAIL: {type(exc).__name__}: {exc}")
        report = {"status": "FAIL", "checks": lines, "error": f"{type(exc).__name__}: {exc}"}
        return_code = 79
    target = Path(tempfile.gettempdir()) / "Wuyou28_StrategyLab_Acceptance.json"
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return return_code


__all__ = ["run"]
