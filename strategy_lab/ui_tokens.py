"""Shared geometry tokens for the Strategy Lab desktop views."""
# Strategy subpages live inside the already-inset Strategy Lab workspace.
# Their own outer margin must stay zero so every card/table edge follows the
# same page boundary instead of being indented a second time.
PAGE_MARGIN = 0
PAGE_TOP = 0
PAGE_BOTTOM = 0
CARD_PADDING = 16
CARD_SPACING = 12
CONTROL_HEIGHT = 36
BUTTON_HEIGHT = 36
COMBO_HEIGHT = 36
INPUT_HEIGHT = 36
TABLE_HEADER_HEIGHT = 34
TABLE_ROW_HEIGHT = 44
BADGE_HEIGHT = 30
BADGE_PADDING = 8

_MISSING = {"", "None", "null", "样本不足", "暂无样本", "无有效样本", "暂无统计", "没有数据", "无数据"}


def _number(value: object, default: int = 0) -> int:
    try:
        if value is None or str(value).strip() in _MISSING:
            return default
        return max(0, int(float(value)))
    except (TypeError, ValueError):
        return default


def format_participation(value: object) -> str:
    """Format the canonical participation count as an integer."""
    return str(_number(value))


def format_hit(value: object) -> str:
    return str(_number(value))


def format_miss(value: object) -> str:
    return str(_number(value))


def _participation_from(value: object, participation: object | None) -> int:
    if participation is not None:
        return _number(participation)
    return _number(value)


def format_accuracy(value: object, participation: object | None = None) -> str:
    runs = _number(participation) if participation is not None else None
    if runs == 0 or (runs is None and (value is None or str(value).strip() in _MISSING)):
        return "—"
    try:
        raw = float(str(value).rstrip("%"))
    except (TypeError, ValueError):
        return "—"
    return f"{raw:.1f}%"


def format_win_streak(value: object, participation: object | None = None) -> str:
    return "—" if _participation_from(value, participation) == 0 else str(_number(value))


def format_loss_streak(value: object, participation: object | None = None) -> str:
    return "—" if _participation_from(value, participation) == 0 else str(_number(value))


def display_metric(value: object, *, prediction: bool = False) -> str:
    """Compatibility formatter for non-stat labels.

    New statistics code should use the typed format_* functions above.  This
    fallback intentionally never emits the old long sample-status strings.
    """
    if value is None or str(value).strip() in _MISSING:
        return "待预测" if prediction else "—"
    return str(value)

__all__ = [
    "PAGE_MARGIN", "PAGE_TOP", "PAGE_BOTTOM", "CARD_PADDING", "CARD_SPACING",
    "CONTROL_HEIGHT", "BUTTON_HEIGHT", "COMBO_HEIGHT", "INPUT_HEIGHT",
    "TABLE_HEADER_HEIGHT", "TABLE_ROW_HEIGHT", "BADGE_HEIGHT", "BADGE_PADDING",
    "display_metric", "format_participation", "format_hit", "format_miss",
    "format_accuracy", "format_win_streak", "format_loss_streak",
]
