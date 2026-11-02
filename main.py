from __future__ import annotations

import os
import sys
import tempfile
import logging
from pathlib import Path

# Packaged resources are immutable. Dynamic imports from the bundled
# canonical evaluator must never create __pycache__ files beside the payload.
os.environ.setdefault("PYTHONDONTWRITEBYTECODE", "1")
sys.dont_write_bytecode = True

# Parse the command-line preview switch before importing app.constants, whose
# paths are intentionally selected at import time.
if "--dev" in sys.argv:
    os.environ.setdefault("WUYOU28_APP_MODE", "DEV")

if "--strategy-lab-acceptance" in sys.argv:
    os.environ["WUYOU28_APP_MODE"] = "DEV"
    os.environ["WUYOU28_TEST_MODE"] = "1"
    os.environ["WUYOU28_PACKAGED_SELF_TEST"] = "1"
    os.environ.setdefault(
        "WUYOU28_DEV_HOME",
        str(Path(tempfile.gettempdir()) / f"Wuyou28-StrategyLab-Acceptance-{os.getpid()}"),
    )

# Package verification must not import the complete Qt/UI tree.  Keeping this
# branch before the PySide imports makes frozen ``--self-test`` deterministic.
if "--self-test" in sys.argv:
    from app.deployment import configure_logging, prepare_runtime
    from app.package_self_test import run as _run_package_self_test

    prepare_runtime()
    configure_logging()
    raise SystemExit(_run_package_self_test())

if "--strategy-lab-acceptance" in sys.argv:
    from app.strategy_lab_acceptance import run as _run_strategy_lab_acceptance

    raise SystemExit(_run_strategy_lab_acceptance())

from PySide6.QtCore import QObject, QRunnable, QCoreApplication, QThreadPool, Qt, QTimer, Signal
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QMessageBox, QProgressDialog

from app.constants import APP_HOME, APP_MODE, APP_NAME, APP_VERSION, DEV_MODE
from app.database import Database
from app.single_instance import SingleInstance
from app.deployment import configure_logging, log_startup_failure, prepare_runtime, resource_path
from app.update_manager import UpdateInfo, UpdateManager
from app.ui.main_window import MainWindow
from app.ui.theme import APP_STYLE, WuyouStyle


_ACTIVE_UPDATE_TASKS = set()


class _UpdateCheckSignals(QObject):
    finished = Signal(object)


class _UpdateCheckTask(QRunnable):
    def __init__(self, manager: UpdateManager):
        super().__init__()
        self.setAutoDelete(False)
        self.manager = manager
        self.signals = _UpdateCheckSignals(QCoreApplication.instance())

    def run(self) -> None:
        self.signals.finished.emit(self.manager.check(suppress_failed=True))


class _UpdateDownloadSignals(QObject):
    progress = Signal(int, int)
    finished = Signal(object)
    failed = Signal(object)


class _UpdateDownloadTask(QRunnable):
    def __init__(self, manager: UpdateManager, info: UpdateInfo):
        super().__init__()
        self.setAutoDelete(False)
        self.manager = manager
        self.info = info
        self.signals = _UpdateDownloadSignals(QCoreApplication.instance())

    def run(self) -> None:
        try:
            staged = self.manager.download(
                self.info,
                progress=lambda downloaded, total: self.signals.progress.emit(
                    downloaded, total
                ),
            )
            self.signals.finished.emit(staged)
        except Exception as exc:
            self.signals.failed.emit(exc)


def _start_update_check(application: QApplication, window: MainWindow) -> None:
    # Developer previews never contact the formal update source.
    # Versioned installs delegate ordinary updates to Wuyou28Launcher.  The
    # environment marker is inherited only by the child runtime started by
    # that launcher, preventing a second EXE-replacement updater from racing
    # the atomic runtime switch.
    if (
        DEV_MODE
        or APP_MODE == "DEV"
        or os.environ.get("WUYOU28_LAUNCHER_MANAGED") == "1"
        or not getattr(sys, "frozen", False)
    ):
        return
    manager = UpdateManager(
        current_version=APP_VERSION,
        executable=sys.executable,
        local_version_path=resource_path("version.json"),
    )
    if not manager.manifest_url:
        return
    task = _UpdateCheckTask(manager)
    _ACTIVE_UPDATE_TASKS.add(task)

    def finish(info: UpdateInfo | None) -> None:
        _ACTIVE_UPDATE_TASKS.discard(task)
        if info is None:
            return
        message = (
            f"发现新版本：{info.latest_version}\n"
            f"当前版本：{info.current_version}\n"
            f"文件大小：{info.file_size or '未知'} bytes"
        )
        if info.release_notes:
            message += f"\n\n更新说明：\n{info.release_notes}"
        prompt = QMessageBox(window)
        prompt.setWindowTitle("发现新版本")
        prompt.setText(message + "\n\n是否立即更新？")
        yes_button = prompt.addButton("是", QMessageBox.ButtonRole.AcceptRole)
        prompt.addButton("否", QMessageBox.ButtonRole.RejectRole)
        prompt.exec()
        if prompt.clickedButton() is not yes_button:
            manager._log(f"PROMPT_DECLINED current={info.current_version} latest={info.latest_version}")
            return

        progress = QProgressDialog("正在下载更新…", "", 0, 100, window)
        progress.setWindowTitle("正在更新")
        progress.setMinimumDuration(0)
        progress.setAutoClose(False)
        progress.setAutoReset(False)
        progress.setCancelButton(None)
        progress.setModal(True)
        progress.show()
        download_task = _UpdateDownloadTask(manager, info)
        _ACTIVE_UPDATE_TASKS.add(download_task)

        def update_progress(downloaded: int, total: int) -> None:
            if total > 0:
                percent = min(100, int(downloaded * 100 / total))
                progress.setRange(0, 100)
                progress.setValue(percent)
                progress.setLabelText(
                    f"正在下载更新… {downloaded / 1024 / 1024:.1f} / "
                    f"{total / 1024 / 1024:.1f} MB"
                )
            else:
                progress.setRange(0, 0)
                progress.setLabelText("正在下载更新…")

        def download_failed(exc: Exception) -> None:
            _ACTIVE_UPDATE_TASKS.discard(download_task)
            progress.close()
            manager._log(
                f"UPDATE_FAILED current={info.current_version} latest={info.latest_version} "
                f"error={type(exc).__name__}: {exc}"
            )
            QMessageBox.critical(window, "更新失败", f"更新未完成，当前版本保持不变。\n{exc}")

        def download_finished(staged) -> None:
            _ACTIVE_UPDATE_TASKS.discard(download_task)
            try:
                manager.schedule_update(info, staged=staged)
            except Exception as exc:
                progress.close()
                manager._log(
                    f"UPDATE_FAILED current={info.current_version} latest={info.latest_version} "
                    f"error={type(exc).__name__}: {exc}"
                )
                QMessageBox.critical(window, "更新失败", f"更新未完成，当前版本保持不变。\n{exc}")
                return
            progress.setRange(0, 100)
            progress.setValue(100)
            progress.setLabelText("更新完成，正在重新启动…")
            def handoff_to_updater() -> None:
                # Close the top-level window before the helper replaces the
                # executable.  This releases timers, worker-owned resources,
                # and the single-instance socket deterministically.
                progress.close()
                window.close()
                application.quit()

            QTimer.singleShot(200, handoff_to_updater)

        download_task.signals.progress.connect(update_progress)
        download_task.signals.failed.connect(download_failed)
        download_task.signals.finished.connect(download_finished)
        QThreadPool.globalInstance().start(download_task)

    task.signals.finished.connect(finish)
    QThreadPool.globalInstance().start(task)


def self_test() -> int:
    path = Path(tempfile.gettempdir()) / "wuyou28_packaged_self_test.db"
    for suffix in ("", "-wal", "-shm"):
        candidate = Path(str(path) + suffix)
        if candidate.exists():
            candidate.unlink()
    try:
        database = Database(path)
        record_id = database.add_prediction(
            {
                "issue_no": "3485504",
                "source_type": "VIP",
                "plan_count": 100,
                "big_single": 25,
                "big_double": 25,
                "small_single": 25,
                "small_double": 25,
            }
        )
        database.save_yu28_draw(
            {
                "nbr": "3485503",
                "time": "2026-09-29 00:00:00",
                "number": "8+2+5=15",
                "combination": "大单",
                "countdown": "",
            }
        )
        if database.get_prediction(record_id) is None:
            raise RuntimeError("核心数据库自检未能读取预测记录")
        if database.find_yu28_draw("3485503") is None:
            raise RuntimeError("核心数据库自检未能读取 YU28 开奖记录")
        return 0
    finally:
        for suffix in ("", "-wal", "-shm"):
            candidate = Path(str(path) + suffix)
            if candidate.exists():
                candidate.unlink()


def run_strategy_auto_once() -> int:
    from strategy_lab.auto_runner import StrategyAutoRunner

    try:
        result = StrategyAutoRunner().run_now()
    except Exception:
        logging.getLogger(__name__).exception("策略自动实验失败")
        return 1
    logging.getLogger(__name__).info(
        "策略自动实验完成 run_id=%s candidates=%s pass=%s fail=%s",
        result.run_id,
        result.search_count,
        result.pass_count,
        result.fail_count,
    )
    return 0


def main() -> int:
    prepare_runtime()
    configure_logging()
    logging.getLogger(__name__).info("启动 %s %s", APP_NAME, APP_VERSION)
    if "--self-test" in sys.argv:
        return self_test()
    if "--strategy-auto-run" in sys.argv:
        return run_strategy_auto_once()
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    application = QApplication(sys.argv)
    application.setApplicationName(APP_NAME)
    application.setApplicationDisplayName(APP_NAME)
    instance_guard = SingleInstance(APP_NAME, application)
    if not instance_guard.acquire():
        if instance_guard.handoff_confirmed:
            from app.startup_receipt import confirm_handoff
            confirm_handoff()
            logging.getLogger(__name__).info('SINGLE_INSTANCE_HANDOFF confirmed')
            return 0
        logging.getLogger(__name__).error('SINGLE_INSTANCE_ACQUIRE_FAILED: no confirmed owner')
        return 1
    # Keep the guard alive for the entire Qt event loop.
    application._wuyou28_single_instance = instance_guard
    from app.constants import CONFIG_DIR, DATA_DIR
    from app.data_location import apply_pending_migration, cleanup_owned_temporaries
    # SingleInstance is held and no application DB/writer exists yet.
    ui_only = "--ui-only" in sys.argv or "--frontend" in sys.argv
    migrated = None if ui_only else apply_pending_migration(DATA_DIR, CONFIG_DIR)
    if migrated is not None:
        # Reload all import-time path constants in a fresh process. Old source
        # data remains intact; no page/service can start on a mixed directory.
        from PySide6.QtCore import QProcess
        instance_guard.release()
        args = sys.argv[1:] if getattr(sys, "frozen", False) else [str(Path(__file__).resolve()), *sys.argv[1:]]
        launched, _pid = QProcess.startDetached(sys.executable, args)
        if not launched:
            from app.data_location import rollback_activation
            rollback_activation(CONFIG_DIR, migrated)
            raise RuntimeError("数据已安全迁移，请重新启动；源目录与迁移清单均已保留")
        return 0
    icon = resource_path("app_icon.ico")
    if icon.exists():
        application.setWindowIcon(QIcon(str(icon)))
    application.setStyle(WuyouStyle())
    application.setStyleSheet(APP_STYLE)
    ui_only = "--ui-only" in sys.argv or "--frontend" in sys.argv
    if ui_only:
        # DEV previews must keep their writable UI-only database below the
        # isolated DEV_HOME accepted by the frozen-runtime path guard.
        # Non-DEV frontend mode retains its private temporary database.
        isolated_dir = (
            APP_HOME / "ui-only"
            if DEV_MODE
            else Path(tempfile.mkdtemp(prefix="wuyou28-ui-only-"))
        )
        database = Database(isolated_dir / "ui_only.db")
    else:
        database = Database()
        configured_days = database.get_setting("history_retention_days", "")
        if configured_days:
            try:
                cleanup_owned_temporaries(database.path.parent, configured_days)
            except (OSError, ValueError, TypeError):
                logging.getLogger(__name__).exception("临时文件保留设置无效；保留全部文件")

    window = MainWindow(
        database,
        ui_only=ui_only,
        app_mode=APP_MODE,
    )

    def activate_existing_window() -> None:
        window.showNormal()
        window.raise_()
        window.activateWindow()

    instance_guard.activation_requested.connect(activate_existing_window)
    if instance_guard.consume_pending_activation():
        QTimer.singleShot(0, activate_existing_window)
    if icon.exists():
        window.setWindowIcon(QIcon(str(icon)))
    screen = application.primaryScreen()
    if screen is not None:
        area = screen.availableGeometry()
        window.move(area.center() - window.rect().center())
    window.show()
    # Showing the main window once avoids the native-window recreation caused
    # by toggling WindowStaysOnTopHint after startup. That recreation could
    # briefly expose a small blank top-level window on slower machines.
    window.raise_()
    window.activateWindow()
    # Keep the startup path non-blocking. DEV mode has no update task at all.
    if not DEV_MODE:
        QTimer.singleShot(2500, lambda: _start_update_check(application, window))
    exit_code = application.exec()
    instance_guard.release()
    return exit_code


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        log_startup_failure(exc)
        raise
