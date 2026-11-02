# Shared typography contract.  Widgets use object names below so the same
# hierarchy applies to every page, including lazily-created views.
from pathlib import Path

from PySide6.QtCore import QDir, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QComboBox, QProxyStyle, QStyle


_RESOURCE_ROOT = Path(__file__).resolve().parents[2] / "resources"
QDir.addSearchPath("wuyou28", str(_RESOURCE_ROOT))


class WuyouStyle(QProxyStyle):
    """Shared Fusion styling with the compact reference dropdown chevron."""

    def __init__(self):
        super().__init__("Fusion")

    def drawPrimitive(self, element, option, painter, widget=None):
        if element == QStyle.PE_IndicatorArrowDown and isinstance(widget, QComboBox):
            painter.save()
            painter.setRenderHint(QPainter.Antialiasing, True)
            pen = QPen(QColor("#5F7088"), 1.4, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
            painter.setPen(pen)
            center = option.rect.center()
            x, y = center.x(), center.y() - 1
            painter.drawLine(x - 4, y - 2, x, y + 2)
            painter.drawLine(x, y + 2, x + 4, y - 2)
            painter.restore()
            return
        super().drawPrimitive(element, option, painter, widget)


FONT_TEXT = '"Microsoft YaHei", "微软雅黑", "Segoe UI"'
# Kept as a compatibility alias for callers that import the old constant.
FONT_NUMBER = FONT_TEXT
Font_Title = 18
Font_Section = 16
Font_Card_Title = 13
Font_Number_Large = 32
Font_Number = 16
Font_Table_Header = 12
Font_Table_Content = 13
Font_Tip = 12


APP_STYLE = """
QMainWindow, QWidget { background: #F5F7FA; color: #1F2937; font-family: "Microsoft YaHei", "微软雅黑", "Segoe UI"; font-size: 13px; }
QStackedWidget { background: #FFFFFF; }
QFrame#Sidebar { background: #F3F6F9; border: 0; border-right: 1px solid #DCE5EE; }
QFrame#TopBar { background: #FFFFFF; border-bottom: 1px solid #E2E8F0; }
QLabel#TopBarTitle { color: #172033; font-size: 16px; font-weight: 700; }
QLabel#TopBarPage { color: #7D8799; font-size: 12px; }
QLabel#TopBarStatus { color: #16834B; background: #EAF8F1; border-radius: 10px; padding: 4px 9px; font-size: 12px; }
QPushButton#TopBarAction { background: #F5F8FC; color: #1266B5; border: 1px solid #D8E4F2; border-radius: 8px; padding: 6px 12px; min-height: 34px; font-size: 13px; }
QPushButton#TopBarAction:hover { background: #EAF3FF; }
QFrame#BrandIcon { background: #2688F5; border-radius: 13px; }
QLabel#BrandNumber { color: white; font-size: 22px; font-weight: 700; }
QLabel#AppTitle { font-size: 20px; font-weight: 700; color: #20354F; }
QLabel#HomeBrand { color: #172033; font-size: 18px; font-weight: 700; }
QLabel#HomePageLabel { color: #7D8799; font-size: 12px; padding-left: 8px; }
QLabel#PageTitle { font-size: 18px; font-weight: 650; color: #172033; }
QFrame#PageHeader { background: transparent; }
QLabel#PageHeaderTitle { font-size: 18px; font-weight: 700; color: #172033; }
QLabel#PageHeaderSubtitle { color: #7D8799; font-size: 12px; }
QLabel#PageHeaderMeta { color: #7D8799; font-size: 12px; }
QLabel#PageHeaderStatus { color: #16834B; background: #EAF8F1; border-radius: 10px; padding: 4px 9px; font-size: 12px; }
QLabel#PageHint, QLabel#Muted { color: #7D8799; }
QLabel#DevModeBadge { color: #9A5B00; background: #FFF4D6; border: 1px solid #F2D28B; border-radius: 6px; padding: 6px 8px; font-size: 12px; font-weight: 650; }
QLabel#UpdateTime { color: #7D8799; font-size: 12px; }
QLabel#SectionTitle { color: #20293A; font-size: 16px; font-weight: 700; }
QLabel#StatusOnline { color: #16A56A; background: #EAF8F1; border-radius: 12px; padding: 6px 11px; font-weight: 600; }
QPushButton#NavButton { border: 0; border-radius: 4px; padding: 8px 10px; min-height: 40px; text-align: left; color: #40566F; background: transparent; font-size: 13px; font-weight: 700; }
QPushButton#NavButton:hover { background: #F2F7FD; color: #1478E5; }
QPushButton#NavButton:checked { background: #DBEAFE; color: #2F6FED; font-weight: 700; border-left: 0; }
QLabel#NavGroupTitle { color: #40566F; padding: 10px 10px 4px 10px; min-height: 26px; font-size: 13px; font-weight: 700; }
QWidget#StrategyLabNavRow { background: transparent; }
QPushButton#NavExpandButton { background: #F4F6F8; color: #8996A5; border: 0; border-radius: 0 8px 8px 0; padding: 0; min-height: 40px; font-size: 16px; font-weight: 700; }
QPushButton#NavExpandButton:hover { background: #EAF1F8; color: #5B6B7D; }
QPushButton#NavExpandButton:checked { background: #EAF1F8; color: #58718B; }
QFrame#Card, QFrame#Panel { background: #FFFFFF; border: 1px solid #E2E8F0; border-radius: 10px; }
QFrame#SettingsSidebar { background: #F7F9FC; border: 1px solid #E2E8F0; border-radius: 10px; }
QPushButton#SettingsNavButton { background: transparent; color: #526176; border: 0; border-radius: 7px; padding: 8px 10px; text-align: left; font-weight: 550; }
QPushButton#SettingsNavButton:hover { background: #EAF3FF; color: #1478E5; }
QPushButton#SettingsNavButton:checked { background: #DCEEFF; color: #1266B5; font-weight: 650; }
QFrame#DrawBar { background: #FFFFFF; border: 1px solid #D9E4F0; border-radius: 10px; }
QWidget#HomePage { background: #FFFFFF; }
QFrame#FinalStatusBar { background: #F1F4F7; border: 1px solid #CFDBE6; border-radius: 4px; min-height: 42px; }
QLabel#FinalStatusToken { color: #20354F; font-size: 12px; }
QPushButton#FinalRefreshButton { background: transparent; color: #2F6FED; border: 0; padding: 4px 0; min-height: 24px; font-size: 12px; }
QLabel#FinalSectionLabel { color: #2F6FED; font-size: 12px; font-weight: 700; padding-top: 4px; }
QFrame#FinalDivider { color: #DCE5EE; background: #DCE5EE; max-height: 1px; }
QLabel#FinalMetricCaption, QLabel#FinalRecordsHint { color: #70839B; font-size: 12px; }
QLabel#FinalMetricValue { color: #20354F; font-size: 28px; font-weight: 700; }
QFrame#FinalRecentPanel { background: #FFFFFF; border: 1px solid #CFDBE6; border-radius: 4px; min-height: 68px; }
QLabel#FinalRecentTitle, QLabel#FinalRecordsTitle { color: #20354F; font-size: 16px; font-weight: 700; }
QLabel#FinalRecentMeta { color: #70839B; font-size: 12px; }
QPushButton#FinalPrimaryButton { background: #2F6FED; color: #FFFFFF; border: 0; border-radius: 4px; padding: 7px 13px; min-height: 30px; font-size: 13px; font-weight: 650; }
QPushButton#FinalPrimaryButton:hover { background: #1D4ED8; }
QTableWidget#FinalExperimentTable { background: #FFFFFF; border: 1px solid #CFDBE6; border-radius: 4px; gridline-color: transparent; font-size: 13px; }
QTableWidget#FinalExperimentTable::item { padding: 5px 8px; border-bottom: 1px solid #E7EDF3; }
QTableWidget#FinalExperimentTable::item:selected { background: #F8FAFC; color: #20354F; }
QTableWidget#FinalExperimentTable QHeaderView::section { background: #E5EDF5; color: #536B84; border: 0; border-bottom: 1px solid #DCE5EE; padding: 8px; font-size: 12px; font-weight: 600; }
QLabel#FinalFooterLabel { color: #70839B; font-size: 13px; }
QWidget#OmissionMetricCard { background: #FFFFFF; border: 1px solid #E2E8F0; border-radius: 8px; }
QLabel#OmissionMetricName { color: #526176; font-size: 13px; font-weight: 650; }
QLabel#OmissionSummary { color: #20354F; background: #F7F9FC; border: 1px solid #DCE5EE; border-radius: 8px; padding: 10px 12px; font-size: 13px; font-weight: 650; }
QLabel#OmissionNormal { color: #16834B; font-size: 13px; font-weight: 650; }
QLabel#OmissionLong { color: #C26A00; font-size: 13px; font-weight: 650; }
QLabel#OmissionExtreme { color: #B43B3B; font-size: 13px; font-weight: 650; }
QPushButton#FinalLinkButton { background: transparent; color: #2F6FED; border: 0; padding: 3px 0; min-height: 24px; font-size: 13px; font-weight: 650; }
QFrame#NextDrawPanel { background: #FFFFFF; border: 1px solid #D9E4F0; border-radius: 10px; }
QLabel#NextRealtime { color: #1266B5; background: #EAF3FF; border-radius: 9px; padding: 3px 8px; font-size: 13px; font-weight: 650; }
QLabel#NextCountdown { color: #172033; font-size: 32px; font-weight: 700; letter-spacing: 0px; }
QLabel#NextDrawTime { color: #7D8799; font-size: 12px; }
QFrame#VipStatusPanel { background: #FFFFFF; border: 1px solid #D9E4F0; border-radius: 10px; }
QLabel#VipPanelTitle { color: #172033; font-size: 13px; font-weight: 650; }
QLabel#VipPanelMeta { color: #7D8799; font-size: 12px; }
QLabel#VipPanelNumber { color: #344054; font-size: 16px; font-weight: 650; }
QLabel#VipCountValue { color: #1D5FA7; font-size: 32px; font-weight: 700; }
QLabel#VipCountTotal { color: #9AA4B4; font-size: 16px; }
QFrame#VipGroupCellBig, QFrame#VipGroupCellSmall { background: #FBFCFE; border: 1px solid #E2E8F0; border-radius: 2px; }
QLabel#VipGroupTitleBig { color: #D45757; font-size: 13px; }
QLabel#VipGroupValueBig { color: #C84747; font-size: 16px; font-weight: 650; }
QLabel#VipGroupTitleSmall { color: #3C77C6; font-size: 13px; }
QLabel#VipGroupValueSmall { color: #2868B6; font-size: 16px; font-weight: 650; }
QFrame#HomeMetric { background: #F8FAFD; border: 1px solid #E2E8F0; border-radius: 8px; }
QLabel#HomeMetricTitle { color: #7D8799; font-size: 13px; }
QLabel#HomeMetricValue { color: #172033; font-size: 16px; font-weight: 700; }
QPushButton#HomeQuickButton { background: #EAF3FF; color: #1266B5; border: 1px solid #CFE3FA; border-radius: 8px; padding: 11px 12px; font-weight: 650; }
QPushButton#HomeQuickButton:hover { background: #DCEEFF; border-color: #AFCFF0; }
QLabel#BarCaption { color: #7D8799; font-size: 12px; }
QLabel#DrawIssue { color: #172033; font-size: 16px; font-weight: 700; }
QLabel#DrawBall { background: #EAF3FF; color: #1266B5; border: 1px solid #CFE3FA; border-radius: 23px; font-size: 32px; font-weight: 700; }
QLabel#DrawEquals { color: #7D8799; font-size: 18px; }
QLabel#DrawTotal { color: #172033; font-size: 24px; font-weight: 700; }
QLabel#DrawTags { color: #344054; font-size: 13px; font-weight: 650; }
QLabel#NextIssue { color: #FFFFFF; font-size: 16px; font-weight: 650; }
QFrame#EngineStatusLine { background: #FFFFFF; border: 1px solid #E1E8F0; border-radius: 7px; }
QLabel#StatusToken { color: #526176; background: #F7F9FC; border-radius: 4px; padding: 3px 5px; font-size: 13px; }
QFrame#WorkPanel, QFrame#SummaryPanel { background: #FFFFFF; border: 1px solid #E1E7EF; border-radius: 8px; }
QLabel#SummaryCaption { color: #7D8799; font-size: 13px; }
QLabel#SummaryValue { color: #243247; font-size: 16px; font-weight: 650; }
QFrame#TrendMetricCard { background: #FFFFFF; border: 1px solid #E2E8F0; border-radius: 10px; }
QFrame#StrategyAnalysisCard, QFrame#StrategyFeaturedCard, QFrame#StrategyObserveCard, QFrame#StrategyDetailCard { background: #FFFFFF; border: 1px solid #DCE4EE; border-radius: 8px; }
QFrame#StrategyResultCard, QFrame#StrategyObserveItem { background: #FFFFFF; border: 1px solid #E2E8F0; border-radius: 7px; }
QLabel#StrategyCardTitle, QLabel#StrategySectionTitle { color: #20293A; font-size: 16px; font-weight: 700; }
QLabel#StrategyFeaturedTitle { color: #172033; font-size: 16px; font-weight: 700; }
QLabel#StrategyCardName { color: #243247; font-size: 13px; font-weight: 650; }
QLabel#StrategyRank { color: #1478E5; font-size: 14px; font-weight: 700; min-width: 48px; }
QFrame#StrategyMetric { background: #F8FAFD; border: 1px solid #E8EDF4; border-radius: 6px; }
QLabel#StrategyMetricTitle { color: #7D8799; font-size: 13px; }
QLabel#StrategyMetricValue { color: #172033; font-size: 16px; font-weight: 700; }
QLabel#StrategyStatusBadge { color: #1266B5; background: #EAF3FF; border-radius: 9px; padding: 4px 8px; font-size: 13px; font-weight: 650; }
QLabel#StrategyScore { color: #1478E5; font-size: 16px; font-weight: 700; }
QPushButton#PrimaryAction { background: #1E74D6; color: white; border-radius: 8px; padding: 8px 15px; min-height: 34px; font-size: 13px; font-weight: 650; }
QPushButton#PrimaryAction:hover { background: #155FB7; }
QLabel#TrendMetricTitle { color: #7D8799; font-size: 13px; }
QLabel#TrendMetricValue { color: #172033; font-size: 16px; font-weight: 700; }
QFrame#MetricBlue, QFrame#MetricGreen, QFrame#MetricOrange, QFrame#MetricPurple { background: #FFFFFF; border: 1px solid #E2E8F0; border-radius: 10px; }
QLabel#MetricIcon { font-size: 25px; font-weight: 650; }
QLabel#CardTitle { color: #667085; font-size: 13px; }
QLabel#CardValue { color: #172033; font-size: 16px; font-weight: 650; }
QLabel#BigNumber, QLabel#StatNumber { color: #172033; font-size: 16px; font-weight: 700; }
QLabel#StatusValue { color: #18A66A; font-size: 16px; font-weight: 600; }
QLabel#CardSubtitle { color: #8B95A7; font-size: 12px; }
QLabel#SuccessText { color: #16A56A; font-weight: 600; }
QLabel#WarningText { color: #E58019; font-weight: 600; }
QLabel#DangerText { color: #D84C4C; font-weight: 600; }
QLineEdit, QTextEdit, QComboBox, QSpinBox, QDoubleSpinBox { background: #FFFFFF; border: 1px solid #D9E1EC; border-radius: 8px; padding: 6px 9px; min-height: 22px; font-size: 13px; selection-background-color: #2F80ED; }
QLineEdit:focus, QTextEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus { border: 1px solid #2F80ED; }
/* Unified field chrome: preserve control dimensions while using the compact reference arrow. */
QLineEdit, QTextEdit, QComboBox, QSpinBox, QDoubleSpinBox { border-color: #CBD7E5; border-radius: 6px; }
QLineEdit:focus, QTextEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus { border-color: #8AA8C8; }
QComboBox::drop-down { subcontrol-origin: padding; subcontrol-position: top right; width: 24px; border: 0; }
QComboBox::down-arrow { image: url(wuyou28:icons/actions/chevron_down.svg); width: 12px; height: 8px; }
QPushButton { background: #1686F8; color: white; border: 0; border-radius: 8px; padding: 8px 14px; min-height: 34px; font-size: 13px; font-weight: 550; }
QPushButton:hover { background: #0878E8; }
QPushButton:pressed { background: #0869C9; }
QPushButton:disabled { background: #D7DEE9; color: #97A1B2; }
QPushButton[secondary="true"] { background: #EEF1F6; color: #465269; }
QPushButton[secondary="true"]:hover { background: #E3E8F0; }
QPushButton[danger="true"] { background: #FFF0F0; color: #C74343; }
QPushButton[accent="purple"] { background: #7C52EE; }
QPushButton[accent="green"] { background: #24B879; }
QPushButton[accent="orange"] { background: #FF8A34; }
QTableWidget { background: #FFFFFF; border: 1px solid #E2E8F0; border-radius: 7px; gridline-color: transparent; alternate-background-color: #FBFCFE; font-size: 13px; }
QTableWidget#DrawHistoryTable { border: 1px solid #D7E0EA; gridline-color: #D7E0EA; }
QTableWidget#DrawHistoryTable::item { border-right: 1px solid #E5EBF2; border-bottom: 1px solid #E5EBF2; padding: 4px 6px; }
QTableWidget#TrendSummaryTable, QTableWidget#DrawHistoryTable { background: #FFFFFF; border: 1px solid #DDE2EA; gridline-color: #E5E9EF; border-radius: 2px; }
QTableWidget#TrendSummaryTable { border-bottom: 0; border-radius: 2px 2px 0 0; }
QTableWidget#DrawHistoryTable { border-top: 0; border-radius: 0 0 2px 2px; }
QTableWidget#TrendSummaryTable::item, QTableWidget#DrawHistoryTable::item { color: #263B59; border-right: 1px solid #E5E9EF; border-bottom: 1px solid #E5E9EF; padding: 4px 6px; }
QTableWidget#TrendSummaryTable::item { background: #F5F7FA; }
QTableWidget#TrendSummaryTable::item:hover, QTableWidget#DrawHistoryTable::item:hover { background: #F8FAFD; }
QTableWidget#TrendSummaryTable::item:selected, QTableWidget#DrawHistoryTable::item:selected { background: #FFFFFF; color: #263B59; }
QTableWidget#TrendSummaryTable QHeaderView::section, QTableWidget#DrawHistoryTable QHeaderView::section { background: #F5F7FA; color: #263B59; border: 0; border-right: 1px solid #E5E9EF; border-bottom: 1px solid #DDE2EA; padding: 6px; font-size: 13px; font-weight: 650; }
QLabel#TrendRangeLabel { color: #7D8799; font-size: 12px; }
QComboBox#TrendRangeBox { min-height: 22px; padding: 2px 7px; border-radius: 4px; font-size: 12px; }
QPushButton#OmissionPeriodButton { background: transparent; color: #526176; border: 1px solid #DCE5EE; border-radius: 5px; padding: 5px 13px; min-height: 24px; font-size: 13px; font-weight: 550; }
QPushButton#OmissionPeriodButton:hover { background: #EFF6FF; color: #2F6FED; border-color: #BFD5F5; }
QPushButton#OmissionPeriodButton:checked { background: #DBEAFE; color: #1D4ED8; border-color: #9FC2F4; font-weight: 650; }
QTableWidget#OmissionMatrixTable { background: #FFFFFF; border: 1px solid #DDE2EA; gridline-color: #E5E9EF; border-radius: 2px; }
QTableWidget#OmissionMatrixTable::item { border-right: 1px solid #E5E9EF; border-bottom: 1px solid #E5E9EF; padding: 4px 6px; }
QTableWidget#OmissionMatrixTable QHeaderView::section { background: #F5F7FA; color: #263B59; border: 0; border-right: 1px solid #E5E9EF; border-bottom: 1px solid #DDE2EA; padding: 6px; font-size: 13px; font-weight: 650; }
QTableWidget#OmissionHistoryTable { background: #FFFFFF; border: 1px solid #DDE2EA; gridline-color: #E5E9EF; border-radius: 2px; }
QTableWidget#OmissionHistoryTable::item { border-right: 1px solid #E5E9EF; border-bottom: 1px solid #E5E9EF; padding: 3px 5px; }
QTableWidget#OmissionHistoryTable QHeaderView::section { background: #F5F7FA; color: #263B59; border: 0; border-right: 1px solid #E5E9EF; border-bottom: 1px solid #DDE2EA; padding: 5px 4px; font-size: 12px; font-weight: 650; }
QLabel#OmissionLegend1 { background: #FACC15; color: #263B59; border: 1px solid #EAB308; padding: 2px 7px; }
QLabel#OmissionLegend2 { background: #2F6FED; color: #FFFFFF; border: 1px solid #1D4ED8; padding: 2px 7px; }
QLabel#OmissionLegend3 { background: #D64545; color: #FFFFFF; border: 1px solid #B91C1C; padding: 2px 7px; }
QLabel#OmissionLegend4 { background: #7C3AED; color: #FFFFFF; border: 1px solid #6D28D9; padding: 2px 7px; }
QLabel#OmissionLegend5 { background: #F59E0B; color: #263B59; border: 1px solid #D97706; padding: 2px 7px; }
QLabel#OmissionLegend6 { background: #22A06B; color: #FFFFFF; border: 1px solid #16834B; padding: 2px 7px; }
QLabel#OmissionLegend7 { background: #7F1D1D; color: #FFFFFF; border: 1px solid #5B1111; padding: 2px 7px; }
QLabel#OmissionLegend8 { background: #111827; color: #FFFFFF; border: 1px solid #030712; padding: 2px 7px; }
QTableWidget::item { padding: 5px 8px; border-bottom: 1px solid #F0F2F6; font-size: 13px; }
QTableWidget[number_style="true"]::item { font-size: 13px; font-weight: 600; }
QTableWidget::item:selected { background: #E7F2FF; color: #24517A; }
QHeaderView::section { background: #F7F9FC; color: #667085; border: 0; border-bottom: 1px solid #E7EDF4; padding: 7px; font-size: 12px; font-weight: 600; }
QGroupBox { background: #FFFFFF; border: 1px solid #E2E8F0; border-radius: 10px; margin-top: 12px; padding: 14px 12px 12px 12px; font-size: 13px; font-weight: 600; }
QGroupBox::title { subcontrol-origin: margin; left: 14px; padding: 0 7px; }
QListWidget { background: #FFFFFF; border: 1px solid #E2E8F0; border-radius: 10px; outline: 0; padding: 5px; }
QListWidget::item { border-radius: 9px; padding: 10px; margin: 2px; }
QListWidget::item:selected { background: #E7F2FF; color: #166EC8; }
QScrollArea { border: 0; background: transparent; }
QTabWidget#HistoryAnalysisTabs::pane { border: 0; background: transparent; }
QTabBar::tab { background: #F5F8FC; color: #667085; border: 0; border-radius: 7px; padding: 8px 18px; margin-right: 5px; font-size: 13px; }
QTabBar::tab:selected { background: #DCEEFF; color: #1266B5; font-weight: 650; }
QStatusBar { background: #FFFFFF; color: #7D8799; }
QSplitter::handle { background: transparent; width: 8px; }
"""
