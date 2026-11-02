"""Shared lifecycle/status presentation for Strategy Lab projections."""
from __future__ import annotations
from typing import Any

STATUS_LABELS = {
    "RUNNING": "运行中", "PASS": "已完成", "COMPLETED": "已完成",
    "PENDING": "待验证", "NEW": "待验证", "FAILED": "失败",
    "FAIL": "失败", "FROZEN": "已冻结", "CANCELLED": "失败",
    "运行中": "运行中", "已完成": "已完成", "完成": "已完成",
    "待验证": "待验证", "失败": "失败", "已冻结": "已冻结",
    "已取消": "失败", "取消": "失败",
}

def display_status(value: Any, *, has_observations: bool = False) -> str:
    code = str(value or "").strip().upper()
    if code in STATUS_LABELS:
        return STATUS_LABELS[code]
    return "已完成" if has_observations else "待验证"

__all__ = ["STATUS_LABELS", "display_status"]
