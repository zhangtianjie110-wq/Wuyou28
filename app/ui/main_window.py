from __future__ import annotations

import logging
import os
import tempfile
import time
from pathlib import Path

from PySide6.QtCore import (
    QCoreApplication,
    QEvent,
    QObject,
    QRunnable,
    QThread,
    QThreadPool,
    QSize,
    Qt,
    QTimer,
    Signal,
    Slot,
)
from PySide6.QtWidgets import (
    QButtonGroup,
    QDialog,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QApplication,
    QPushButton,
    QStackedWidget,
    QTableWidget,
    QStyle,
    QVBoxLayout,
    QWidget,
)

from ..backup import (
    RestorePreconditionError,
    create_backup_bundle,
    daily_backup_bundle,
)
from ..constants import (
    APP_MODE,
    APP_HOME,
    APP_NAME,
    APP_VERSION,
    BACKUP_DIR,
    CONFIG_DIR,
    DEV_MODE,
    STRATEGIES_DIR,
)
from ..data_health import DataHealthChecker
from ..database import Database
from ..diagnostics import export_diagnostics
from ..runtime_manager import RuntimeManager
from ..vip100_history_sync import HistorySyncCoordinator, HistorySyncError
from ..secure_store import (
    legacy_yu28_api_key_available,
    load_yu28_api_key,
    migrate_legacy_yu28_api_key,
)
from ..yu28_controller import YU28Controller
from .data_page import DataPage
from .data_center_page import DataCenterPage
from .data_analysis_page import DataAnalysisPage
from .history_page import HistoryPage
from .history_analysis_page import HistoryAnalysisPage
from .home_page import HomePage
from .hot_cold_page import HotColdPage
from .omission_page_v1 import OmissionPage
from .simulation_page import SimulationPage
from .statistics_page import StatisticsPage
from .settings_page import SettingsPage
from .strategy_page import StrategyPage
from .strategy_lab_page import StrategyLabPage
from .strategy_research_page import StrategyResearchPage
from strategy_lab.page import StrategyExperimentPage
from strategy_lab.phase1_page import StrategyLabPhase1Page
from strategy_lab.auto_page import StrategyAutoPage
from .trend_page import TrendPage
from .road_page import RoadPage
from .vip100_page import Vip100Page
from .yu28_tools_page import HistoryTrendPage, LongDragonStatsPage, LotteryStatsPage
from .formal_ui_diy import apply_formal_theme
from .ui_diy import UIConfigManager
from .widgets import apply_page_container, install_downward_combo_popup_policy

_ACTIVE_STARTUP_TASKS = set()


class _OrphanWindowGuard(QObject):
    """Prevent parentless compatibility widgets from becoming blank windows.

    A few legacy/lazy pages create a widget before the table or stack reparents
    it.  During a fast navigation event Qt can process that widget's Show event
    first, exposing a tiny native window.  The widget is safe to hide until the
    owning page adopts it; real dialogs in this application are parented to a
    page/window and are therefore unaffected.
    """

    def __init__(self, owner: "MainWindow"):
        super().__init__(owner)
        self.owner = owner

    def eventFilter(self, watched, event) -> bool:
        if event.type() != QEvent.Type.Show:
            return False
        if not isinstance(watched, QWidget) or watched is self.owner:
            return False
        try:
            if (
                watched.isWindow()
                and watched.parent() is None
                and watched.windowType()
                not in {
                    Qt.WindowType.Popup,
                    Qt.WindowType.ToolTip,
                    Qt.WindowType.Tool,
                    Qt.WindowType.SplashScreen,
                }
            ):
                watched.hide()
                self.owner._logger.debug(
                    "suppressed parentless transient window class=%s object=%s",
                    type(watched).__name__,
                    watched.objectName(),
                )
                return True
        except RuntimeError:
            return False
        return False


class _LazyPage(QWidget):
    """A stack placeholder that creates its real page on first use."""

    data_changed = Signal()
    settings_changed = Signal()
    interface_settings_requested = Signal()
    route_changed = Signal(str)

    def __init__(self, factory, parent=None):
        super().__init__(parent)
        self._factory = factory
        self._page = None
        self._body = QVBoxLayout(self)
        self._body.setContentsMargins(0, 0, 0, 0)
        self._body.setSpacing(0)

    def ensure_loaded(self):
        if self._page is None:
            self._page = self._factory(self)
            if self._page.parentWidget() is not self:
                self._page.setParent(self)
            apply_page_container(self._page)
            self._body.addWidget(self._page)
            for signal_name in (
                "data_changed",
                "settings_changed",
                "interface_settings_requested",
                "route_changed",
            ):
                source = getattr(self._page, signal_name, None)
                target = getattr(self, signal_name, None)
                if source is not None and target is not None:
                    source.connect(target)
        return self._page

    def refresh(self, *args, **kwargs):
        was_loaded = self._page is not None
        page = self.ensure_loaded()
        # Page constructors populate their initial state. Avoid immediately
        # repeating the same database and layout work on first navigation.
        if not was_loaded and not kwargs.get("force"):
            return None
        if getattr(page, "_defer_initial_refresh", False) and not kwargs.get("force"):
            return None
        callback = getattr(page, "refresh", None)
        return callback(*args, **kwargs) if callable(callback) else None

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        return getattr(self.ensure_loaded(), name)


class _StartupTaskSignals(QObject):
    finished = Signal(object)


class _StartupChecksTask(QRunnable):
    """Run startup maintenance without touching Qt widgets."""

    def __init__(
        self,
        database_path,
        backup_dir,
        config_dir=CONFIG_DIR,
        strategy_db_path=None,
        strategies_dir=STRATEGIES_DIR,
    ):
        super().__init__()
        self.setAutoDelete(False)
        self.database_path = database_path
        self.backup_dir = backup_dir
        self.config_dir = config_dir
        self.strategy_db_path = strategy_db_path
        self.strategies_dir = strategies_dir
        self.signals = _StartupTaskSignals()

    def run(self) -> None:
        result = {
            "backup": None,
            "backup_error": None,
        }
        try:
            result["backup"] = daily_backup_bundle(
                self.database_path,
                self.backup_dir,
                config_dir=self.config_dir,
                strategy_db_path=self.strategy_db_path,
                strategies_dir=self.strategies_dir,
            )
        except Exception as exc:
            result["backup_error"] = f"{type(exc).__name__}: {exc}"
        try:
            self.signals.finished.emit(result)
        except RuntimeError:
            return


class _RuntimeStatusTaskSignals(QObject):
    finished = Signal(object)


class _RuntimeStatusTask(QRunnable):
    """Read-only runtime health snapshot outside the GUI thread."""

    def __init__(self, gateway, request_id: int, generation_id: int):
        super().__init__()
        self.gateway = gateway
        self.request_id = int(request_id)
        self.generation_id = int(generation_id)
        self.signals = _RuntimeStatusTaskSignals()

    def run(self) -> None:
        started = time.perf_counter()
        payload = {
            "request_id": self.request_id,
            "generation_id": self.generation_id,
            "started_at": started,
            "thread": QThread.currentThread().objectName() or "QThreadPool",
        }
        try:
            payload["draw"] = dict(self.gateway.draws.status() or {})
            payload["prediction"] = dict(self.gateway.vip100.status() or {})
            payload["error"] = None
        except Exception as exc:
            payload["draw"] = {}
            payload["prediction"] = {}
            payload["error"] = f"{type(exc).__name__}: {exc}"
        payload["finished_at"] = time.perf_counter()
        payload["duration_ms"] = (payload["finished_at"] - started) * 1000.0
        try:
            self.signals.finished.emit(payload)
        except RuntimeError:
            return


class _StrategyLabRecoverySignals(QObject):
    finished = Signal(object)


class _StrategyLabRecoveryTask(QRunnable):
    """Advance persisted Lab predictions after authoritative history sync."""

    def __init__(self, request_id: int):
        super().__init__()
        self.setAutoDelete(True)
        self.request_id = int(request_id)
        self.signals = _StrategyLabRecoverySignals()

    def run(self) -> None:
        payload = {"request_id": self.request_id}
        try:
            from strategy_lab.live_workflow import StrategyLabLiveWorkflow

            payload.update(
                status="SUCCESS",
                result=StrategyLabLiveWorkflow().recover_closed_loop(),
            )
        except Exception as exc:
            payload.update(
                status="FAILED",
                error=f"{type(exc).__name__}: {exc}",
            )
        try:
            self.signals.finished.emit(payload)
        except RuntimeError:
            return


class MainWindow(QMainWindow):
    prediction_ready = Signal(object)
    history_sync_completed = Signal(object)

    def __init__(
        self,
        database: Database,
        parent=None,
        ui_only: bool = False,
        ui_config=None,
        app_mode: str | None = None,
    ):
        super().__init__(parent)
        install_downward_combo_popup_policy(QApplication.instance())
        # Install before any lazy page is constructed so a transient orphan
        # cannot flash as a native blank window during the first navigation.
        self._orphan_window_guard = _OrphanWindowGuard(self)
        application = QApplication.instance()
        if application is not None:
            application.installEventFilter(self._orphan_window_guard)
        self.database = database
        # This existing preference controls startup work; changes apply on the
        # next launch, without interrupting an in-flight write or worker.
        self._auto_update_data = database.get_setting("auto_update_data", "1") == "1"
        self.ui_only = bool(ui_only)
        self.app_mode = str(app_mode or APP_MODE).strip().upper() or "RUNTIME"
        self.dev_mode = self.app_mode == "DEV" or DEV_MODE
        self.strategy_mode = self.app_mode == "STRATEGY"
        # Startup audit is intentionally explicit: it gives smoke tests and
        # deployment logs a stable record of services that must stay off in
        # strategy mode, without importing or deleting legacy modules.
        self.startup_audit = {
            "LE28_WINDOW_SCAN": 0,
            "LE28_UIA_START": 0,
            "LE28_OCR_START": 0,
            "LE28_COLLECTOR_START": 0,
            "CAPTURE_SERVICE_START": 0,
            "VIP_REALTIME_CAPTURE_START": 0,
            "YU28_REALTIME_START": 0,
        }
        self._logger = logging.getLogger(__name__)
        self._runtime_status_request_id = 0
        self._runtime_status_generation = 0
        self._runtime_status_running = False
        self._runtime_status_task = None
        self._runtime_status_profile: list[dict] = []
        self._history_sync_coordinator: HistorySyncCoordinator | None = None
        self._history_sync_future = None
        self._history_sync_last_result: dict = {"status": "NOT_STARTED"}
        self._strategy_lab_recovery_task = None
        self._strategy_lab_recovery_request_id = 0
        self._strategy_lab_recovery_pending = False
        self._closing = False
        self.history_sync_completed.connect(self._apply_history_sync_result)
        # Backstop for bursts from independent pages. Page-level guards still
        # coalesce their own work; this keeps the shared pool from consuming
        # every worker slot while the GUI is painting.
        pool = QThreadPool.globalInstance()
        cpu_count = os.cpu_count() or 4
        self._task_pool_limit = max(3, min(4, cpu_count - 1))
        if pool.maxThreadCount() > self._task_pool_limit:
            pool.setMaxThreadCount(self._task_pool_limit)
        self._table_density_cached: str | None = None
        self._strategy_route_pending: str | None = None
        self._strategy_route_timer: QTimer | None = None
        self._page_switch_pending: int | None = None
        self._page_switch_timer: QTimer | None = None
        self._user_navigation_started = False
        self._applying_saved_default_page = False
        self._gui_watchdog_timer: QTimer | None = None
        self._gui_watchdog_last = time.perf_counter()
        self._gui_watchdog_samples: list[float] = []
        if self.dev_mode or os.environ.get("WUYOU28_TEST_MODE") == "1":
            self._gui_watchdog_timer = QTimer(self)
            self._gui_watchdog_timer.setInterval(10)
            self._gui_watchdog_timer.timeout.connect(self._sample_gui_watchdog)
            self._gui_watchdog_timer.start()
        self.setWindowTitle(
            f"{APP_NAME} DEV 开发预览" if self.dev_mode else f"{APP_NAME} {APP_VERSION}"
        )
        self.resize(1440, 880)
        self.setMinimumSize(1180, 720)
        self.yu28_controller = YU28Controller(database, self)
        # DEV previews never start runtime services.  Avoid constructing the
        # manager as well: its production recovery/writer dependencies resolve
        # formal VIP100 paths during construction even when start() is never
        # called.
        self.runtime_manager = (
            None
            if self.dev_mode
            else RuntimeManager(self.yu28_controller, self._logger)
        )
        # One read-only gateway is shared by all lazily-created pages.
        from ..integration import IntegrationGateway, IntegrationPaths

        if self.dev_mode:
            # DEV previews never read the formal draw, VIP100, or strategy
            # locations; all facades point at the isolated preview root.
            dev_root = Path(
                os.environ.get(
                    "WUYOU28_DEV_HOME",
                    Path(tempfile.gettempdir()) / "Wuyou28-DEV",
                )
            ).resolve()
            dev_data = dev_root / "data"
            self.gateway = IntegrationGateway(
                IntegrationPaths(
                    draw_db=dev_data / "le28.db",
                    draw_raw_inputs=dev_root / "raw_inputs",
                    vip100_production=dev_root / "vip100_production_v2",
                    vip100_hash_status=dev_root / "hash_status.json",
                    strategy_db=dev_data / "strategy_research.sqlite3",
                    strategy_runtime_status=dev_root / "strategy_runtime_status.json",
                    vip100_replay_db=dev_data / "vip100_reconstructed_v1.sqlite3",
                )
            )
        else:
            self.gateway = IntegrationGateway()

        central = QWidget()
        layout = QHBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.setCentralWidget(central)

        sidebar = QFrame()
        self.sidebar = sidebar
        sidebar.setObjectName("Sidebar")
        sidebar.setFixedWidth(220)
        nav = QVBoxLayout(sidebar)
        nav.setContentsMargins(12, 16, 12, 14)
        nav.setSpacing(3)
        brand = QHBoxLayout()
        brand_icon = QFrame()
        brand_icon.setObjectName("BrandIcon")
        brand_icon.setFixedSize(46, 46)
        brand_icon.setVisible(False)
        brand_icon_layout = QVBoxLayout(brand_icon)
        brand_icon_layout.setContentsMargins(0, 0, 0, 0)
        number = QLabel("28")
        number.setObjectName("BrandNumber")
        number.setAlignment(Qt.AlignCenter)
        brand_icon_layout.addWidget(number)
        brand_text = QVBoxLayout()
        brand_text.setSpacing(2)
        logo = QLabel("无忧28")
        logo.setObjectName("AppTitle")
        logo.setStyleSheet("background: transparent;")
        subtitle = QLabel("无忧28工作台")
        subtitle.setObjectName("Muted")
        subtitle.setStyleSheet("background: transparent;")
        brand_text.addWidget(logo)
        brand_text.addWidget(subtitle)
        brand.addWidget(brand_icon)
        brand.addLayout(brand_text)
        brand.addStretch()
        nav.addLayout(brand)
        nav.addSpacing(14)

        self.stack = QStackedWidget()
        # Navigation changes are immediate, while page refreshes are
        # coalesced below. This prevents rapid clicks from starting multiple
        # expensive loads for pages the user has already left.
        self._page_switch_lock = False
        self._pending_page_refresh: int | None = None
        self._navigation_refreshed: set[int] = set()
        self._page_refresh_timer = QTimer(self)
        self._page_refresh_timer.setSingleShot(True)
        self._page_refresh_timer.setInterval(80)
        self._page_refresh_timer.timeout.connect(self._run_pending_page_refresh)
        self.home_page = HomePage(
            database,
            gateway=self.gateway,
            parent=self.stack,
            startup_lightweight=True,
        )
        self.data_page = _LazyPage(
            lambda parent: DataPage(database, parent=parent)
        )
        self.data_center_page = _LazyPage(
            lambda parent: DataCenterPage(self.gateway, parent=parent, startup_async=True)
        )
        self.history_page = _LazyPage(
            lambda parent: HistoryPage(
                database, parent, gateway=self.gateway, compact=True
            )
        )
        self.omission_page = _LazyPage(
            lambda parent: OmissionPage(
                self.gateway, parent=parent, defer_initial_refresh=True
            )
        )
        self.trend_page = _LazyPage(lambda parent: TrendPage(self.gateway, parent))
        self.road_page = _LazyPage(lambda parent: RoadPage(self.gateway, parent))
        self.data_analysis_page = _LazyPage(
            lambda parent: DataAnalysisPage(self.gateway, parent)
        )
        self.vip100_page = _LazyPage(lambda parent: Vip100Page(self.gateway, parent))
        self.hot_cold_page = _LazyPage(lambda parent: HotColdPage(self.gateway, parent))
        self.lottery_stats_page = _LazyPage(
            lambda parent: LotteryStatsPage(self.gateway, parent)
        )
        self.long_dragon_stats_page = _LazyPage(
            lambda parent: LongDragonStatsPage(self.gateway, parent)
        )
        self.history_trend_page = _LazyPage(
            lambda parent: HistoryTrendPage(self.gateway, parent)
        )
        self.strategy_research_page = _LazyPage(
            lambda parent: StrategyResearchPage(self.gateway, parent)
        )
        self.strategy_page = _LazyPage(lambda parent: StrategyPage(database, parent))
        self.strategy_lab_page = _LazyPage(
            lambda parent: StrategyLabPage(database, parent)
        )
        self.strategy_experiment_page = _LazyPage(
            lambda parent: (
                StrategyExperimentPage(database, parent=parent)
                if self.strategy_mode
                else StrategyLabPhase1Page(database, parent=parent)
            )
        )
        self.strategy_auto_page = _LazyPage(
            lambda parent: StrategyAutoPage(database.path, parent=parent)
        )
        self.simulation_page = _LazyPage(
            lambda parent: SimulationPage(database, parent)
        )
        self.history_analysis_page = _LazyPage(
            lambda parent: HistoryAnalysisPage(
                self.trend_page,
                self.omission_page,
                self.hot_cold_page,
                self.long_dragon_stats_page,
                parent,
            )
        )
        self.statistics_page = _LazyPage(
            lambda parent: StatisticsPage(database, parent)
        )
        self.settings_page = _LazyPage(
            lambda parent: SettingsPage(
                database,
                self.yu28_controller,
                gateway=self.gateway,
                parent=parent,
            )
        )
        # Configuration is mutable user state.  CONFIG_DIR points to the
        # per-user runtime directory for packaged builds and preserves the
        # checked-in UI defaults during development.
        self.ui_config = ui_config or UIConfigManager(CONFIG_DIR)
        visible_sections = [
            ("", [
                ("首页", "首页", self.home_page, QStyle.SP_DirHomeIcon),
                ("数据中心", "数据中心", self.data_center_page, QStyle.SP_DirOpenIcon),
            ]),
            ("策略中心", [
                ("VIP100", "VIP100", self.vip100_page, QStyle.SP_FileIcon),
                ("智能选法", "智能选法", self.strategy_lab_page, QStyle.SP_ComputerIcon),
                ("策略实验室", "策略实验室", self.strategy_experiment_page, QStyle.SP_FileDialogDetailedView),
                ("策略自动运行", "策略自动运行", self.strategy_auto_page, QStyle.SP_BrowserReload),
            ]),
            ("", [
                ("模拟测试", "模拟测试", self.simulation_page, QStyle.SP_DriveHDIcon),
            ]),
            ("历史数据", [
                ("开奖走势", "开奖走势", self.trend_page, QStyle.SP_FileDialogDetailedView),
                ("遗漏统计", "遗漏统计", self.omission_page, QStyle.SP_FileDialogDetailedView),
                ("冷热分析", "冷热分析", self.hot_cold_page, QStyle.SP_FileDialogDetailedView),
                ("长龙统计", "长龙统计", self.long_dragon_stats_page, QStyle.SP_FileDialogDetailedView),
            ]),
            ("", [
                ("设置", "设置", self.settings_page, QStyle.SP_FileDialogDetailedView),
            ]),
        ]
        self.page_indices: dict[str, int] = {}
        group = QButtonGroup(self)
        group.setExclusive(True)
        self.primary_nav_group = group
        self.nav_buttons: list[QPushButton] = []
        for section_index, (section_name, section_pages) in enumerate(visible_sections):
            if section_name:
                section_label = QLabel(section_name)
                section_label.setObjectName("NavSection")
                section_label.setVisible(False)
                nav.addWidget(section_label)
            elif section_index:
                separator = QFrame()
                separator.setFrameShape(QFrame.HLine)
                separator.setObjectName("NavSeparator")
                nav.addWidget(separator)
            for page_name, label, page, icon_kind in section_pages:
                index = self.stack.addWidget(page)
                self.page_indices[page_name] = index
                button = QPushButton(label)
                button.setObjectName("NavButton")
                button.setIcon(self.style().standardIcon(icon_kind))
                button.setIconSize(QSize(0, 0))
                button.setCheckable(True)
                button.clicked.connect(lambda checked=False, i=index: self._show_page(i))
                group.addButton(button, index)
                self.nav_buttons.append(button)
                nav.addWidget(button)
                button.setVisible(page_name == "首页")
                if page_name == "首页":
                    button.setChecked(True)

        # Legacy pages stay available to existing callers, but are hidden from
        # the final primary navigation. No page implementation is deleted.
        hidden_pages = {
            "策略研究": self.strategy_research_page,
            "策略配置": self.strategy_page,
            "开奖统计": self.lottery_stats_page,
            "历史走势": self.history_trend_page,
            "历史数据旧版": self.history_page,
            "数据管理": self.data_page,
            "露珠走势": self.road_page,
            "数据分析": self.data_analysis_page,
        }
        for name, page in hidden_pages.items():
            self.page_indices[name] = self.stack.addWidget(page)
        # Replace the legacy alias buttons with the final single-level menu.
        while nav.count() > 2:
            item = nav.takeAt(2)
            if item.widget():
                item.widget().hide()
                item.widget().deleteLater()
        self.nav_buttons = []
        final_navigation = (
            ("首页", "首页", QStyle.SP_DirHomeIcon),
            ("冷热图", "数据分析", QStyle.SP_FileDialogDetailedView),
            ("走势图", "开奖走势", QStyle.SP_FileDialogDetailedView),
            ("遗漏图", "遗漏统计", QStyle.SP_FileDialogDetailedView),
            ("策略实验室", "策略实验室", QStyle.SP_FileDialogDetailedView),
            ("设置", "设置", QStyle.SP_FileDialogDetailedView),
        )
        self.strategy_lab_group_title = None
        for position, (alias, target, icon_kind) in enumerate(final_navigation):
            target_index = self.page_indices[target]
            self.page_indices[alias] = target_index
            if alias == "策略实验室":
                continue
            button = QPushButton(alias)
            button.setObjectName("NavButton")
            button.setIcon(self.style().standardIcon(icon_kind))
            button.setIconSize(QSize(0, 0))
            button.setCheckable(True)
            button.clicked.connect(
                lambda checked=False, i=target_index: self._request_page_switch(i)
            )
            group.addButton(button)
            self.nav_buttons.append(button)
            nav.insertWidget(2 + position, button)
            button.setChecked(alias == "首页")
        self.strategy_lab_nav_buttons: list[QPushButton] = []
        self.strategy_lab_nav_group = QButtonGroup(self)
        self.strategy_lab_nav_group.setExclusive(True)
        self.strategy_lab_nav_routes: dict[str, QPushButton] = {}
        strategy_lab_routes = (
            ("条件生成", "home"),
            ("条件预测", "library"),
        )
        strategy_position = next(
            index for index, (alias, _target, _icon) in enumerate(final_navigation)
            if alias == "策略实验室"
        )
        insert_position = 2 + strategy_position
        for label, route in strategy_lab_routes:
            button = QPushButton(label)
            button.setObjectName("NavButton")
            button.setCursor(Qt.PointingHandCursor)
            button.setCheckable(True)
            button.clicked.connect(
                lambda _checked=False, destination=route: self._show_strategy_lab_route(destination)
            )
            self.strategy_lab_nav_group.addButton(button)
            self.strategy_lab_nav_routes[route] = button
            self.strategy_lab_nav_buttons.append(button)
            nav.insertWidget(insert_position, button)
            button.setVisible(True)
            insert_position += 1

        self.page_indices["遗漏分析"] = self.page_indices["遗漏统计"]
        nav.addStretch()
        connection = QLabel("●  数据层已连接")
        self.connection_label = connection
        connection.setObjectName("SuccessText")
        connection.setVisible(False)
        nav.addWidget(connection)
        if self.dev_mode:
            dev_badge = QLabel("● DEV · 隔离预览")
            dev_badge.setObjectName("DevModeBadge")
            dev_badge.setToolTip("开发预览：不会启动生产服务、更新检查或访问正式数据")
            nav.addWidget(dev_badge)
            self.dev_mode_label = dev_badge
        else:
            self.dev_mode_label = None
        version = QLabel(f"v{APP_VERSION}")
        self.version_label = version
        version.setObjectName("Muted")
        version.setAlignment(Qt.AlignLeft)
        version.setVisible(False)
        nav.addWidget(version)
        layout.addWidget(sidebar)
        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.setSpacing(0)
        topbar = QFrame()
        topbar.setObjectName("TopBar")
        topbar_layout = QHBoxLayout(topbar)
        topbar_layout.setContentsMargins(20, 10, 20, 10)
        topbar_layout.setSpacing(10)
        self.topbar_title = QLabel("无忧28")
        self.topbar_title.setObjectName("TopBarTitle")
        self.topbar_title.setStyleSheet("background: transparent;")
        self.topbar_page = QLabel("首页")
        self.topbar_page.setObjectName("TopBarPage")
        # The shared utility bar belongs to the homepage only; subpages keep
        # their own content title and do not repeat the page name here.
        self.topbar_page.setVisible(False)
        topbar_layout.addWidget(self.topbar_title)
        topbar_layout.addWidget(self.topbar_page)
        topbar_layout.addStretch()
        self.topbar_status = QLabel("实时运行状态")
        self.topbar_status.setObjectName("TopBarStatus")
        self.topbar_status.setVisible(False)
        topbar_layout.addWidget(self.topbar_status)
        self.topbar_refresh = QPushButton("更新")
        self.topbar_refresh.setObjectName("TopBarAction")
        self.topbar_refresh.setToolTip("刷新当前页面")
        self.topbar_refresh.clicked.connect(self._refresh_current_page)
        self.topbar_refresh.setVisible(False)
        topbar_layout.addWidget(self.topbar_refresh)
        self.topbar_more = QPushButton("更多")
        self.topbar_more.setObjectName("TopBarAction")
        self.topbar_more.setToolTip("更多页面操作")
        self.topbar_more.clicked.connect(lambda: self.statusBar().showMessage("当前页面使用正式只读数据", 3000))
        self.topbar_more.setVisible(False)
        topbar_layout.addWidget(self.topbar_more)

        self.runtime_status_cards: dict[str, tuple[QLabel, QLabel]] = {}
        for key, title, source in (
            ("draw", "开奖服务", "YU28实时开奖服务"),
            ("prediction", "预测服务", "VIP100LocalEngine v2"),
            ("database", "数据库", "连接 · 最近写入"),
        ):
            card, status_label, detail_label = self._runtime_status_card(title, source)
            self.runtime_status_cards[key] = (status_label, detail_label)
            topbar_layout.addWidget(card)
        content_layout.addWidget(topbar)
        self.topbar = topbar
        topbar.setVisible(True)
        content_layout.addWidget(self.stack, 1)
        layout.addWidget(content, 1)
        apply_formal_theme(self, self.ui_config)

        self.data_page.data_changed.connect(self.refresh_all)
        self.history_page.data_changed.connect(self.refresh_all)
        self.strategy_page.data_changed.connect(self.refresh_all)
        self.strategy_lab_page.data_changed.connect(self.refresh_all)
        self.strategy_experiment_page.data_changed.connect(self.refresh_all)
        self.strategy_experiment_page.route_changed.connect(
            self._sync_strategy_lab_route
        )
        self.strategy_auto_page.data_changed.connect(self.refresh_all)
        self.settings_page.settings_changed.connect(self._apply_user_preferences)
        self.settings_page.settings_changed.connect(self.home_page.refresh)
        self.yu28_controller.new_draw.connect(self._on_new_draw)
        self.yu28_controller.status_changed.connect(self._on_yu28_status)
        self.yu28_controller.sync_completed.connect(self._on_yu28_synced)
        self.prediction_ready.connect(self._on_prediction_ready)
        self.home_page.navigate_requested.connect(self.show_page_by_name)
        self.home_page.refresh_started.connect(
            lambda: self.statusBar().showMessage("正在刷新首页数据…")
        )
        self.home_page.refresh_completed.connect(
            lambda message: self.statusBar().showMessage(message, 5000)
        )
        self.home_page.refresh_failed.connect(
            lambda message: self.statusBar().showMessage(message, 8000)
        )
        self._apply_user_preferences(defer_table_density=True, apply_theme=False)
        QTimer.singleShot(0, self.home_page.refresh_lightweight)
        self._runtime_status_timer = QTimer(self)
        self._last_runtime_draw_issue = ""
        self._last_runtime_prediction_issue = ""
        self._runtime_status_timer.setInterval(5000)
        self._runtime_status_timer.timeout.connect(self._refresh_runtime_status)
        # UI-only previews/tests do not own live service state. Avoid creating
        # one polling worker per short-lived preview window; explicit callers
        # can still invoke _refresh_runtime_status for diagnostics.
        if not self.ui_only and not self.strategy_mode:
            self._runtime_status_timer.start()
            QTimer.singleShot(0, self._refresh_runtime_status)
        QTimer.singleShot(0, self._show_saved_default_page)
        if self.dev_mode:
            self.statusBar().showMessage(
                "DEV 开发预览 · 已隔离数据库、配置、日志和生产服务", 12000
            )
        elif not self.ui_only:
            # These scans can touch the database. Schedule them after the
            # first frame is shown so they cannot delay window creation.
            QTimer.singleShot(0, self._run_post_show_checks)
            if self.strategy_mode:
                self._logger.info(
                    "STRATEGY_MODE active; realtime capture services disabled "
                    "audit=%s",
                    self.startup_audit,
                )
                self.statusBar().showMessage("策略模式 · 仅读取历史数据", 8000)
            else:
                QTimer.singleShot(350, self._start_runtime_services)
        else:
            self.statusBar().showMessage("已连接正式数据读取层", 8000)
        # Compatibility panels kept for older callers may be constructed
        # without a parent because they are intentionally hidden.  Adopt
        # those orphan widgets before the event loop starts so Qt cannot
        # treat them as independent (blank) top-level windows.
        self._adopt_orphan_widgets()

    def _adopt_orphan_widgets(self) -> None:
        """Keep hidden compatibility widgets inside the sole main window."""
        application = QApplication.instance()
        if application is None:
            return
        adopted = 0
        for widget in application.topLevelWidgets():
            if widget is self or widget.parent() is not None:
                continue
            # Hidden legacy controls are often plain Qt widgets, so their
            # runtime module is ``PySide6.QtWidgets`` rather than our page
            # module.  Leaving them parentless lets Windows expose one as a
            # tiny blank top-level window during the first page switch.
            # Dialogs remain independent by design; popup widgets are only
            # adopted when they are truly orphaned (normal popups have a
            # control parent and are skipped above).
            if isinstance(widget, QDialog) or widget.windowType() in {
                Qt.WindowType.Popup,
                Qt.WindowType.ToolTip,
                Qt.WindowType.Tool,
                Qt.WindowType.SplashScreen,
            }:
                continue
            widget.setParent(self)
            widget.hide()
            adopted += 1
        if adopted:
            self._logger.debug("adopted %s orphan UI widgets", adopted)

    def _start_runtime_services(self) -> None:
        """Start the existing live draw controller in desktop runtime mode."""
        if self._closing or not self._auto_update_data or self.runtime_manager is None:
            return
        self._offer_legacy_credential_migration()
        # The prompt can run a nested event loop in which the window closes.
        if self._closing:
            return
        audit = self.runtime_manager.start()
        self.startup_audit.update(audit)
        self._logger.info("runtime services started app_mode=%s audit=%s", self.app_mode, audit)
        self._schedule_history_sync()

    def _history_sync(self) -> HistorySyncCoordinator | None:
        if self.dev_mode or self.ui_only or self.strategy_mode:
            return None
        if self._history_sync_coordinator is not None:
            return self._history_sync_coordinator
        try:
            from strategy_lab.vip100_history import resolve_history_database

            paths = self.gateway.paths
            history_path = resolve_history_database()
            self._history_sync_coordinator = HistorySyncCoordinator(
                history_path,
                paths.draw_db,
            )
        except (HistorySyncError, OSError, ValueError) as exc:
            self._history_sync_last_result = {
                "status": "FAILED",
                "last_error": f"{type(exc).__name__}: {exc}",
            }
            self._logger.error("VIP100 history coordinator unavailable: %s", exc)
            return None
        return self._history_sync_coordinator

    def _schedule_history_sync(self) -> None:
        # Wait for the draw catch-up watermark before copying/replaying the
        # large history DB. Rebuilding after every partial tail costs minutes
        # and competes with the requests that provide its missing input.
        if getattr(getattr(self, "yu28_controller", None), "busy", False):
            return
        coordinator = self._history_sync()
        if coordinator is None:
            return
        if self._history_sync_future is not None and not self._history_sync_future.done():
            coordinator.request_sync()
            return
        self._history_sync_future = coordinator.sync_async()
        self._history_sync_future.add_done_callback(self._history_sync_done)

    @Slot(object)
    def _on_yu28_synced(self, result: object) -> None:
        # A clean draw DB may still have an interrupted historical replay.
        # Changed draws already schedule this through the existing new_draw
        # handler; a no-op poll must also release the startup dependency.
        if self._closing:
            return
        initial = not getattr(self, "_initial_draw_sync_completed", False)
        self._initial_draw_sync_completed = True
        if initial and isinstance(result, dict) and not (result.get("inserted") or result.get("updated")):
            self._schedule_history_sync()

    def _history_sync_done(self, future) -> None:
        # concurrent.futures owns this callback independently of Qt. A stopped
        # coordinator can finish after the window and its signals are deleted.
        if self._closing:
            return
        try:
            result = future.result()
            payload = result.as_dict() if hasattr(result, "as_dict") else dict(result)
        except Exception as exc:
            payload = {"status": "FAILED", "last_error": f"{type(exc).__name__}: {exc}"}
        self._history_sync_last_result = payload
        self._logger.info("VIP100 history sync result=%s", payload)
        if not self._closing:
            try:
                self.history_sync_completed.emit(payload)
            except RuntimeError:
                if not self._closing:
                    raise

    @Slot(object)
    def _apply_history_sync_result(self, payload: object) -> None:
        """Reload the compact table as soon as a batch catch-up completes."""
        if self._closing:
            return
        result = dict(payload) if isinstance(payload, dict) else {}
        if str(result.get("status") or "") not in {"SUCCESS", "NOOP"}:
            return
        page = getattr(self.home_page, "home_history_page", None)
        refresh = getattr(page, "force_refresh", None) or getattr(page, "refresh", None)
        if callable(refresh):
            refresh()
        self._schedule_strategy_lab_recovery()

    def _schedule_strategy_lab_recovery(self) -> None:
        if self._closing:
            return
        if self._strategy_lab_recovery_task is not None:
            self._strategy_lab_recovery_pending = True
            return
        self._strategy_lab_recovery_request_id += 1
        task = _StrategyLabRecoveryTask(self._strategy_lab_recovery_request_id)
        self._strategy_lab_recovery_task = task
        task.signals.finished.connect(self._strategy_lab_recovery_finished)
        QThreadPool.globalInstance().start(task)

    @Slot(object)
    def _strategy_lab_recovery_finished(self, payload: object) -> None:
        result = dict(payload) if isinstance(payload, dict) else {}
        request_id = int(result.get("request_id") or -1)
        if request_id != self._strategy_lab_recovery_request_id:
            return
        self._strategy_lab_recovery_task = None
        if str(result.get("status") or "") == "SUCCESS":
            self._logger.info("Strategy Lab closed-loop recovery=%s", result.get("result"))
            if not self._closing:
                page = getattr(self.strategy_experiment_page, "_page", None)
                refresh_lab = getattr(page, "refresh_after_recovery", None) or getattr(page, "refresh", None)
                if callable(refresh_lab):
                    refresh_lab()
        else:
            self._logger.error("Strategy Lab closed-loop recovery failed: %s", result.get("error"))
        if self._strategy_lab_recovery_pending and not self._closing:
            self._strategy_lab_recovery_pending = False
            self._schedule_strategy_lab_recovery()

    def _offer_legacy_credential_migration(self) -> None:
        """Offer a one-time, non-destructive migration of the old credential."""
        try:
            if load_yu28_api_key() or not legacy_yu28_api_key_available():
                return
        except Exception as exc:
            self._logger.error("YU28 credential check failed: %s", type(exc).__name__)
            self.statusBar().showMessage("YU28 凭据检查失败，请检查 Windows 凭据管理器", 10000)
            return

        answer = QMessageBox.question(
            self,
            "迁移 YU28 凭据",
            "检测到旧版本保存的 YU28 API 凭据。是否安全迁移到当前版本？\n"
            "迁移不会显示密钥，也不会删除旧凭据。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if answer != QMessageBox.StandardButton.Yes:
            self._logger.info("YU28 legacy credential migration declined")
            self.statusBar().showMessage("YU28 凭据迁移已取消", 8000)
            return
        try:
            migrated = migrate_legacy_yu28_api_key()
        except Exception as exc:
            self._logger.error("YU28 credential migration failed: %s", type(exc).__name__)
            QMessageBox.critical(
                self,
                "迁移失败",
                "YU28 凭据迁移失败。旧凭据未被删除，请检查 Windows 凭据管理器。",
            )
            return
        if migrated:
            self._logger.info("YU28 legacy credential migration succeeded")
            self.statusBar().showMessage("YU28 凭据迁移成功，实时服务正在启动", 8000)

    def _show_page(self, index: int) -> None:
        if self._page_switch_lock:
            return
        if not self._applying_saved_default_page:
            self._user_navigation_started = True
        strategy_lab_index = self.page_indices.get("策略实验室")
        if index != strategy_lab_index:
            # Cancel a queued lab route if the user has already navigated away;
            # otherwise its delayed timer could pull the user back unexpectedly.
            route_timer = getattr(self, "_strategy_route_timer", None)
            if route_timer is not None:
                route_timer.stop()
            if hasattr(self, "_strategy_route_pending"):
                self._strategy_route_pending = None
            # Leaving the lab must also clear its child selection so the
            # sidebar never advertises a page that is no longer visible.
            self.strategy_lab_nav_group.setExclusive(False)
            for button in self.strategy_lab_nav_buttons:
                button.setChecked(False)
            self.strategy_lab_nav_group.setExclusive(True)
        self._page_switch_lock = True
        try:
            self.stack.setCurrentIndex(index)
            if hasattr(self, "topbar"):
                self.topbar.setVisible(index == self.page_indices.get("首页"))
            self._update_topbar(index)
            page = self.stack.currentWidget()
            # Lazy pages apply table density after their first refresh. Avoid
            # walking every table and top-level widget on every rapid switch;
            # that bookkeeping was measurable main-thread work during a page
            # navigation burst.
            if page is self.settings_page and self.ui_only:
                self._disable_ui_only_settings()
        finally:
            self._page_switch_lock = False
        # Only the final destination in a burst of clicks is refreshed.
        self._pending_page_refresh = index
        self._page_refresh_timer.start()

    def _request_page_switch(self, index: int) -> None:
        """Coalesce rapid primary-sidebar clicks to the newest destination."""
        if not self._applying_saved_default_page:
            self._user_navigation_started = True
        self._page_switch_pending = int(index)
        if self._page_switch_timer is None:
            self._page_switch_timer = QTimer(self)
            self._page_switch_timer.setSingleShot(True)
            self._page_switch_timer.timeout.connect(self._flush_page_switch)
        if not self._page_switch_timer.isActive():
            if self.stack.currentIndex() != index:
                self._show_page(index)
            self._page_switch_timer.start(0)

    def _flush_page_switch(self) -> None:
        index = self._page_switch_pending
        self._page_switch_pending = None
        if index is not None and self.stack.currentIndex() != index:
            self._show_page(index)

    def _run_pending_page_refresh(self) -> None:
        index = self._pending_page_refresh
        self._pending_page_refresh = None
        if index is None or self.stack.currentIndex() != index:
            return
        page = self.stack.currentWidget()
        # 首页数据 is loaded once in the background. Re-entering it only
        # changes the visible page; the toolbar refresh performs a forced read.
        if page is self.home_page:
            return
        # History must re-read committed yu28_draws on every re-entry. Other
        # pages keep the navigation de-duplication to avoid duplicate work.
        if index in self._navigation_refreshed and page is not self.history_page:
            return
        refresh = getattr(page, "refresh", None)
        if not callable(refresh):
            return
        try:
            refresh()
            self._navigation_refreshed.add(index)
            self._adopt_orphan_widgets()
            # Lazy pages create their child tables during refresh; apply the
            # user's density setting after those widgets actually exist.
            self._apply_table_density(page)
        except Exception as exc:
            logging.getLogger(__name__).exception(
                "page refresh failed index=%s: %s", index, exc
            )
            self.statusBar().showMessage("页面刷新失败，请稍后重试", 5000)

    @staticmethod
    def _runtime_status_card(title: str, source: str) -> tuple[QFrame, QLabel, QLabel]:
        card = QFrame()
        card.setObjectName("RuntimeStatusCard")
        card.setToolTip(f"{title}：{source}")
        card.setStyleSheet(
            "QFrame#RuntimeStatusCard { background: transparent; border: 0; "
            "border-radius: 0; }"
            "QLabel#RuntimeStatusTitle { background: transparent; color: #20354F; font-size: 11px; font-weight: 400; }"
            "QLabel#RuntimeStatusSource { background: transparent; color: #70839B; font-size: 10px; }"
            "QLabel#RuntimeStatusValue { background: transparent; color: #16834B; font-size: 11px; font-weight: 600; }"
        )
        layout = QVBoxLayout(card)
        layout.setContentsMargins(0, 4, 0, 4)
        layout.setSpacing(1)
        title_label = QLabel(title)
        title_label.setObjectName("RuntimeStatusTitle")
        source_label = QLabel(source)
        source_label.setObjectName("RuntimeStatusSource")
        status_label = QLabel("● 正在读取")
        status_label.setObjectName("RuntimeStatusValue")
        status_label.setProperty("runtime_state", "loading")
        detail_label = QLabel("")
        detail_label.setObjectName("RuntimeStatusSource")
        detail_label.setVisible(False)
        layout.addWidget(title_label)
        layout.addWidget(source_label)
        layout.addWidget(status_label)
        layout.addWidget(detail_label)
        card.setFixedWidth(154)
        card.setFixedHeight(52)
        return card, status_label, detail_label

    def _refresh_runtime_status(self) -> None:
        """Schedule one read-only runtime status read outside the GUI thread."""
        if self._closing or self._runtime_status_running:
            return
        self._runtime_status_request_id += 1
        self._runtime_status_generation += 1
        task = _RuntimeStatusTask(
            self.gateway,
            self._runtime_status_request_id,
            self._runtime_status_generation,
        )
        self._runtime_status_running = True
        self._runtime_status_task = task
        task.signals.finished.connect(self._on_runtime_status_finished)
        QThreadPool.globalInstance().start(task)

    @Slot(object)
    def _on_runtime_status_finished(self, payload: object) -> None:
        """Commit only the newest status snapshot on the GUI thread."""
        self._runtime_status_running = False
        self._runtime_status_task = None
        result = dict(payload) if isinstance(payload, dict) else {}
        self._runtime_status_profile.append(
            {
                key: result.get(key)
                for key in (
                    "request_id",
                    "generation_id",
                    "started_at",
                    "finished_at",
                    "duration_ms",
                    "thread",
                )
            }
        )
        self._runtime_status_profile = self._runtime_status_profile[-32:]
        if int(result.get("generation_id") or -1) != self._runtime_status_generation:
            self._logger.debug(
                "discarded stale runtime status request_id=%s generation_id=%s current_generation=%s",
                result.get("request_id"),
                result.get("generation_id"),
                self._runtime_status_generation,
            )
            return
        draw = dict(result.get("draw") or {})
        prediction = dict(result.get("prediction") or {})
        if result.get("error"):
            self._logger.warning("runtime status refresh failed: %s", result["error"])
            for key in self.runtime_status_cards:
                self._set_runtime_status(key, False, "状态不可用")
            return
        latest_issue = str(draw.get("latest_issue") or "")
        latest_prediction_issue = str(prediction.get("latest_issue") or "")
        previous_issue = self._last_runtime_draw_issue
        previous_prediction_issue = self._last_runtime_prediction_issue
        self._last_runtime_draw_issue = latest_issue
        self._last_runtime_prediction_issue = latest_prediction_issue
        if previous_issue and latest_issue and latest_issue != previous_issue:
            self._on_new_draw(
                {
                    "nbr": latest_issue,
                    "_stage4_timing": {"t2": time.perf_counter()},
                }
            )
        if (
            previous_prediction_issue
            and latest_prediction_issue
            and latest_prediction_issue != previous_prediction_issue
        ):
            self._on_prediction_ready(
                {
                    "status": "READY",
                    "target_issue": latest_prediction_issue,
                    "trace": {"t7": time.perf_counter()},
                }
            )
        database_ok = draw.get("database_status") == "ONLINE" and bool(draw.get("latest_issue"))
        self._set_runtime_status("draw", draw.get("status") == "ONLINE", f"最新 {draw.get('latest_issue') or '—'}")
        self._set_runtime_status(
            "prediction",
            prediction.get("status") == "RUNNING" and prediction.get("hash_status") == "HASH_OK",
            f"{prediction.get('latest_issue') or '—'} · {prediction.get('prediction_count') or 0}/100",
        )
        self._set_runtime_status(
            "database",
            database_ok,
            "最近开奖已写入" if database_ok else "连接或写入异常",
        )

    def _set_runtime_status(self, key: str, healthy: bool, detail: str) -> None:
        item = self.runtime_status_cards.get(key)
        if item is None:
            return
        label, detail_label = item
        label.setText("● 正常" if healthy else "● 异常")
        label.setStyleSheet(
            f"color: {'#16834B' if healthy else '#D14343'}; font-size: 11px; font-weight: 600;"
        )
        detail_label.setText(detail)

    @Slot(str, str)
    def _on_yu28_status(self, message: str, state: str) -> None:
        if self._closing:
            return
        self.statusBar().showMessage(message, 0 if state == "working" else 8000)
        if state == "working" and "补数" in message:
            item = self.runtime_status_cards.get("draw")
            if item is not None:
                label, detail_label = item
                label.setText("● 补数中")
                label.setStyleSheet("color: #2563EB; font-size: 11px; font-weight: 600;")
                detail_label.setText(message)

    @Slot(object)
    def _on_new_draw(self, payload: object) -> None:
        if self._closing:
            return
        issue = ""
        if isinstance(payload, dict):
            issue = str(payload.get("nbr") or payload.get("issue") or "")
        self._sync_draw_pages(issue, sync_predictions=False)
        if not getattr(self, "_auto_update_data", True):
            return
        self._schedule_history_sync()
        trigger = getattr(self.runtime_manager, "trigger_next_prediction", None)
        if callable(trigger):
            trigger(payload, callback=self._publish_prediction_result)
        else:
            self.home_page.start_prediction_sync(
                str(int(issue) + 1) if issue.isdigit() else None
            )

    def _publish_prediction_result(self, result: object) -> None:
        # RuntimeManager retains this Python callback independently of Qt and
        # its bounded shutdown wait may finish before the prediction thread.
        if self._closing:
            return
        try:
            self.prediction_ready.emit(result)
        except RuntimeError:
            if not self._closing:
                raise

    @Slot(object)
    def _on_prediction_ready(self, result: object) -> None:
        if self._closing or not getattr(self, "_auto_update_data", True):
            return
        payload = dict(result) if isinstance(result, dict) else {}
        target_issue = str(payload.get("target_issue") or "")
        trace = dict(payload.get("trace") or {})
        prediction = payload.get("prediction")
        prediction_status = str(
            (prediction.get("status") if isinstance(prediction, dict) else None)
            or payload.get("status")
            or ""
        ).upper()
        if prediction_status not in {"READY", "ALREADY_READY"}:
            self._logger.info(
                "prediction sync deferred target=%s status=%s",
                target_issue,
                prediction_status or "UNKNOWN",
            )
            return
        # The event is also the discovery signal.  Normal draws download only
        # the announced N+1 file; full inventory remains the recovery path.
        self.home_page.start_prediction_sync(
            target_issue if target_issue.isdigit() else None,
            trace=trace,
        )

    def _sync_draw_pages(self, issue: str = "", *, sync_predictions: bool = True) -> None:
        """Refresh only draw-backed views when the official issue advances."""
        if self._closing:
            return
        if issue:
            self._last_runtime_draw_issue = str(issue)
        # Keep the local prediction cache aligned with the production VPS
        # before reloading draw-backed pages.  The worker is single-flight, so
        # a burst of draw signals cannot create duplicate sync threads.
        start_sync = getattr(self.home_page, "start_prediction_sync", None)
        if sync_predictions and getattr(self, "_auto_update_data", True) and callable(start_sync):
            start_sync()
        self.home_page.refresh_from_source()
        omission = self.omission_page
        if isinstance(omission, _LazyPage):
            omission = omission._page
        if omission is not None:
            omission.invalidate_cache()
        current = self.stack.currentWidget()
        # Strategy Lab depends on the authoritative history/prediction sync.
        # Refreshing it here would briefly render the previous target issue
        # while the sync worker is still catching up. Its recovery callback
        # performs one coalesced refresh after the source is consistent.
        synchronized_pages = {
            self.data_analysis_page,
            self.trend_page,
            self.omission_page,
            self.history_page,
        }
        for page in synchronized_pages:
            index = self.stack.indexOf(page)
            if index >= 0:
                self._navigation_refreshed.discard(index)
        if current not in synchronized_pages:
            return
        current_index = self.stack.currentIndex()

        def refresh_current(callback) -> None:
            if self._closing:
                return
            try:
                callback()
            except Exception as exc:
                self._logger.exception(
                    "draw-backed page refresh failed index=%s: %s",
                    current_index,
                    exc,
                )
                self.statusBar().showMessage("开奖已更新，当前页面刷新失败", 5000)
            finally:
                self._navigation_refreshed.add(current_index)

        force_refresh = getattr(current, "force_refresh", None)
        if callable(force_refresh):
            QTimer.singleShot(0, self, lambda: refresh_current(force_refresh))
            return
        refresh = getattr(current, "refresh", None)
        if callable(refresh):
            QTimer.singleShot(0, self, lambda: refresh_current(refresh))

    def _update_topbar(self, index: int) -> None:
        for name, page_index in self.page_indices.items():
            if page_index == index:
                self.topbar_page.setText(name)
                return

    def _refresh_current_page(self) -> None:
        page = self.stack.currentWidget()
        index = self.stack.currentIndex()
        if page is self.home_page:
            try:
                started = self.home_page.request_manual_refresh()
                if not started and self.home_page._manual_refresh_pending:
                    self.statusBar().showMessage("首页数据正在刷新，请稍候", 3000)
            except Exception as exc:
                self._logger.exception("homepage refresh failed: %s", exc)
                self.statusBar().showMessage(
                    f"首页刷新失败：{type(exc).__name__}: {exc}", 6000
                )
            return
        force_refresh = getattr(page, "force_refresh", None)
        if callable(force_refresh):
            force_refresh()
            self._navigation_refreshed.add(index)
            return
        refresh = getattr(page, "refresh", None)
        if callable(refresh):
            refresh()
            self._navigation_refreshed.add(index)

    def refresh_all(self) -> None:
        # Hidden pages refresh on navigation.
        page = self.stack.currentWidget()
        index = self.stack.currentIndex()
        if page is self.home_page:
            # Data-changed signals may fire after edits in other pages. Never
            # make those signals perform synchronous full-database reads.
            self.home_page.refresh_from_source()
            return
        force_refresh = getattr(page, "force_refresh", None)
        if callable(force_refresh):
            force_refresh()
            self._navigation_refreshed.add(index)
            return
        refresh = getattr(page, "refresh", None)
        if callable(refresh):
            refresh()
            self._navigation_refreshed.add(index)

    def _show_saved_default_page(self) -> None:
        # This startup callback is deliberately deferred. Do not let it undo a
        # page the user selected while the main window was becoming ready.
        if self._closing or self._user_navigation_started:
            return
        page = self.database.get_setting("default_page", "首页")
        self._applying_saved_default_page = True
        try:
            self.show_page_by_name(page if page in self.page_indices else "首页")
        finally:
            self._applying_saved_default_page = False

    def _apply_user_preferences(
        self, *, defer_table_density: bool = False, apply_theme: bool = True
    ) -> None:
        from ..user_preferences import apply_log_level, set_windows_autostart
        import sys

        apply_log_level(self.database)
        enabled = self.database.get_setting("auto_start", "0") == "1"
        if (not self.dev_mode and not self.ui_only and getattr(sys, "frozen", False)
                and getattr(self, "_applied_autostart", None) != enabled):
            try:
                set_windows_autostart(enabled)
                self._applied_autostart = enabled
            except OSError as exc:
                self._logger.warning("开机自启设置未生效：%s", exc)
                self.statusBar().showMessage(f"开机自启设置未生效：{exc}", 10000)
        self._table_density_cached = None
        # SettingsPage persists the user-facing theme choice in the shared
        # database. Mirror it into the existing UI theme manager so the
        # current window updates immediately and the next launch is consistent.
        selected_theme = self.database.get_setting("theme", "system")
        appearance_mode = "DARK" if selected_theme == "dark" else "LIGHT"
        if self.ui_config.theme.data.get("appearance_mode") != appearance_mode:
            self.ui_config.theme.data["appearance_mode"] = appearance_mode
            self.ui_config.theme.save()
        if apply_theme:
            apply_formal_theme(self, self.ui_config)
        self.statusBar().setVisible(
            self.database.get_setting("show_status_bar", "1") == "1"
        )
        if defer_table_density:
            QTimer.singleShot(0, self, lambda: self._apply_table_density(self))
        else:
            self._apply_table_density(self)

    def _sample_gui_watchdog(self) -> None:
        now = time.perf_counter()
        elapsed_ms = max(0.0, (now - self._gui_watchdog_last) * 1000.0)
        self._gui_watchdog_last = now
        # The timer interval itself is 10ms; the excess is the event-loop
        # delay. Keep a bounded in-memory sample for DEV/test diagnostics.
        self._gui_watchdog_samples.append(max(0.0, elapsed_ms - 10.0))
        self._gui_watchdog_samples = self._gui_watchdog_samples[-2048:]

    def gui_watchdog_snapshot(self) -> dict[str, float | int]:
        values = sorted(self._gui_watchdog_samples)
        if not values:
            return {"count": 0, "max_ms": 0.0, "p95_ms": 0.0, "over_250_ms": 0}
        p95_index = min(len(values) - 1, int(len(values) * 0.95))
        return {
            "count": len(values),
            "max_ms": round(values[-1], 3),
            "p95_ms": round(values[p95_index], 3),
            "over_250_ms": sum(value > 250.0 for value in values),
        }

    def _apply_table_density(self, root: QWidget) -> None:
        if self._closing:
            return
        if self._table_density_cached is None:
            self._table_density_cached = self.database.get_setting(
                "table_density", "standard"
            )
        density = self._table_density_cached
        row_height = {
            "compact": 34,
            "standard": int(self.ui_config.theme.data["sizes"]["table_row_height"]),
            "comfortable": 48,
        }.get(density, int(self.ui_config.theme.data["sizes"]["table_row_height"]))
        for table in root.findChildren(QTableWidget):
            table.verticalHeader().setDefaultSectionSize(row_height)

    def _disable_ui_only_settings(self) -> None:
        # Only the interface group is actionable in the independent frontend.
        for section in self.settings_page.findChildren(QGroupBox):
            if section.title() != "界面设置":
                section.setEnabled(False)
        for button in self.settings_page.findChildren(QPushButton):
            if button.text() == "保存设置":
                button.setEnabled(False)

    def _run_post_show_checks(self) -> None:
        if self._closing:
            return
        task = _StartupChecksTask(
            self.database.path,
            BACKUP_DIR,
            CONFIG_DIR,
            getattr(self.gateway.paths, "strategy_db", None),
            STRATEGIES_DIR,
        )
        self._startup_checks_task = task
        _ACTIVE_STARTUP_TASKS.add(task)
        task.signals.finished.connect(self._on_post_show_checks_finished)
        task.signals.finished.connect(
            lambda _value, item=task: _ACTIVE_STARTUP_TASKS.discard(item)
        )
        QThreadPool.globalInstance().start(task)

    @Slot(object)
    def _on_post_show_checks_finished(self, result: dict) -> None:
        if self._closing:
            return
        backup = result.get("backup")
        backup_error = result.get("backup_error")
        if backup:
            self.statusBar().showMessage(f"今日数据库已自动备份：{backup.name}", 7000)
        elif backup_error:
            self.statusBar().showMessage(f"自动备份失败：{backup_error}", 9000)

    def show_page_by_name(self, name: str) -> None:
        if not self._applying_saved_default_page:
            self._user_navigation_started = True
        if name == "策略实验室":
            self._show_strategy_lab_route("home")
            return
        strategy_routes = {
            "条件生成": "home",
            "条件预测": "library",
            "主页": "home",
            "自动生成条件": "generator",
            "回测中心": "home",
            "回测统计": "home",
            "统计结果": "statistics",
            "条件详情": "detail",
            "保存条件": "detail",
            "条件库": "library",
            # The removed Strategy Lab simulation route remains a safe legacy
            # alias so old saved navigation state cannot open a missing page.
            "模拟测试": "home",
        }
        if name in strategy_routes:
            self._show_strategy_lab_route(strategy_routes[name])
            return
        aliases = {
            "策略研究": "智能选法",
            "历史分析": "开奖走势",
            "开奖走势": "走势图",
            "遗漏分析": "遗漏图",
            "遗漏统计": "遗漏图",
            # Experimental pages are intentionally removed from the primary
            # navigation until they are reintroduced as a complete feature.
            "实验室": "首页",
            "实验历史": "首页",
            "条件对比": "首页",
            "策略实验室": "策略实验室",
            "数据分析": "冷热图",
            # The standalone history page was folded into 首页. Keep old
            # persisted links/callers from opening the hidden compatibility
            # widget as a separate page.
            "历史数据": "首页",
        }
        name = aliases.get(name, name)
        index = self.page_indices.get(name)
        if index is None:
            return
        self._show_page(index)
        for candidate in self.findChildren(QPushButton, "NavButton"):
            if candidate.text().strip().endswith(name):
                candidate.setChecked(True)
                break

    def _show_strategy_lab_route(self, target: str) -> None:
        """Open a strategy-lab subpage and keep sidebar selection in sync."""
        if self._closing:
            return
        if not self._applying_saved_default_page:
            self._user_navigation_started = True
        index = self.page_indices.get("策略实验室")
        if index is None:
            return
        # Strategy Lab is a grouped section rather than a primary button.
        # Clear the previous primary selection (for example 冷热图) and
        # highlight the actual selected child route instead.
        self.primary_nav_group.setExclusive(False)
        for button in self.nav_buttons:
            button.setChecked(False)
        self.primary_nav_group.setExclusive(True)
        # Build the real page before changing the visible stack. Showing the
        # lazy placeholder first made the first navigation display one page,
        # then visibly jump to the requested subpage after construction.
        page = self.strategy_experiment_page.ensure_loaded()
        self._strategy_route_pending = None
        if self._strategy_route_timer is not None:
            self._strategy_route_timer.stop()
        if self.stack.currentIndex() != index:
            self._show_page(index)
        route = getattr(page, "_route_workflow", None)
        if callable(route):
            route(str(target))
        self._sync_strategy_lab_route(str(target))

    def _flush_strategy_lab_route(self) -> None:
        if self._closing:
            return
        target = self._strategy_route_pending
        self._strategy_route_pending = None
        if not target:
            return
        page = self.strategy_experiment_page.ensure_loaded()
        route = getattr(page, "_route_workflow", None)
        if callable(route):
            route(target)
        self._sync_strategy_lab_route(str(target))

    @Slot(str)
    def _sync_strategy_lab_route(self, target: str) -> None:
        """Match the selected lab menu to the subpage that is actually shown."""
        if self.stack.currentWidget() is not self.strategy_experiment_page:
            return
        button = self.strategy_lab_nav_routes.get(str(target))
        if button is None:
            return
        button.setChecked(True)

    def _run_daily_backup(self) -> None:
        try:
            path = create_backup_bundle(
                self.database.path,
                BACKUP_DIR,
                config_dir=CONFIG_DIR,
                strategy_db_path=getattr(self.gateway.paths, "strategy_db", None),
                strategies_dir=STRATEGIES_DIR,
            )
            if path:
                self.statusBar().showMessage(f"数据备份已创建：{path.name}", 7000)
            else:
                self.statusBar().showMessage("数据已备份", 4000)
        except Exception as exc:
            self.statusBar().showMessage(f"自动备份失败：{exc}", 9000)

    def create_backup(self):
        """Create a manual complete backup without adding a UI entry."""
        return create_backup_bundle(
            self.database.path,
            BACKUP_DIR,
            config_dir=CONFIG_DIR,
            strategy_db_path=getattr(self.gateway.paths, "strategy_db", None),
            strategies_dir=STRATEGIES_DIR,
        )

    def restore_backup(self, bundle_path):
        """Refuse unsafe in-process restore; recovery must run offline."""
        del bundle_path
        raise RestorePreconditionError(
            "桌面程序运行期间禁止多文件恢复；请退出无忧28后使用离线恢复流程"
        )

    def data_health_snapshot(self) -> dict:
        """Return a read-only health snapshot for diagnostics and future UI."""
        return DataHealthChecker(self.database.path).check()

    def export_diagnostic_bundle(self, destination_dir=None):
        """Export redacted runtime metadata without copying user databases."""
        return export_diagnostics(
            destination_dir or (APP_HOME / "diagnostics"),
            gateway=self.gateway,
            database_path=self.database.path,
        )

    def closeEvent(self, event) -> None:
        self._closing = True
        # Closing a parent QWidget hides its children; it does not deliver
        # closeEvent to HomePage. Invalidate its queued startup reads explicitly.
        self.home_page.close()
        self._strategy_route_pending = None
        if self._strategy_route_timer is not None:
            self._strategy_route_timer.stop()
        self._strategy_lab_recovery_pending = False
        self._page_refresh_timer.stop()
        if self._page_switch_timer is not None:
            self._page_switch_timer.stop()
        if self._gui_watchdog_timer is not None:
            self._gui_watchdog_timer.stop()
        self._pending_page_refresh = None
        self._runtime_status_timer.stop()
        self._runtime_status_generation += 1
        strategy_page = getattr(self.strategy_experiment_page, "_page", None)
        shutdown_strategy_tasks = getattr(
            strategy_page, "shutdown_background_tasks", None
        )
        if callable(shutdown_strategy_tasks):
            shutdown_strategy_tasks()
        coordinator = self._history_sync_coordinator
        if coordinator is not None:
            coordinator.shutdown(wait=False)
        if self.runtime_manager is not None:
            self.runtime_manager.stop()
        application = QApplication.instance()
        if application is not None:
            application.removeEventFilter(self._orphan_window_guard)
        super().closeEvent(event)
