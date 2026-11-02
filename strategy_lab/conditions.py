from __future__ import annotations

from itertools import combinations, product
from typing import Any, Callable, Iterable

from app.constants import COMBINATIONS

from .models import StrategyCondition
from .rules import (
    DUAL_COMBINATION,
    SIZE_PARITY,
    STRATEGY_HIT_RULE_VERSION,
    normalize_condition_type,
)
from .services import ConditionIdSource
from .condition_retention import semantic_signature


COMBINATION_CODES = {
    "BD": "大双",
    "BS": "大单",
    "SD": "小双",
    "SS": "小单",
}
# VIP history stores four-group counts out of 100.  Keep every generated
# parameter inside the observed domain, but enumerate the actual V2 range
# dimensions instead of a five-row seed grid.  The old grid could produce
# only a few hundred unique conditions; these axes provide a deterministic
# space well above ten thousand candidates while preserving the same trigger
# and prediction rules.
MINIMUM_RANGES = tuple(
    (minimum, maximum)
    for minimum in range(8, 26)
    for maximum in range(minimum, 26)
)
LOWEST_DIFFERENCES = tuple(range(0, 17))
SPREAD_LIMITS = tuple(range(4, 41, 2))
RANK_RELATIONS: tuple[tuple[str, ...] | None, ...] = (
    None,
    ("大单<大双",),
    ("小单<小双",),
    ("大双<小单",),
)
# A generation request is still bounded so an accidental value cannot create
# an unbounded database or GUI task.  The page exposes smaller presets, while
# 10,000 is available for an intentional large scan.
MAX_CANDIDATES = 10_000


def behavior_parameter_grid(records):
    """Collapse equal trigger masks using the canonical predicate per axis.

    Range intersections are associative: retaining one representative of each
    partial mask preserves every distinct final mask, without scanning millions
    of parameter-only variants. Accepted rules still receive a full backtest.
    """
    from app.auto_backtest import convert_prediction, evaluate_condition_trigger, prepare_backtest_records
    from .evaluator import StrategyEvaluator
    sources = prepare_backtest_records(records, "VIP")
    allowed = {str(row["issue_no"]) for row in sources[-100:]}
    targets = StrategyEvaluator.target_records(sources)
    selected = [row for row in targets if str(row["issue_no"]) in allowed or row.get("status") == "待开奖"]
    rows = [convert_prediction(row) for row in selected]
    if not rows:
        return []
    axes = [
        [(value, {"min_value_min": value[0], "min_value_max": value[1]})
         for value in sorted(MINIMUM_RANGES, key=lambda value: (value[0]-value[1], value))],
        [(value, {"lowest_two_diff_min": 0, "lowest_two_diff_max": value}) for value in reversed(LOWEST_DIFFERENCES)],
        [(value, {"max_min_diff_min": 0, "max_min_diff_max": value}) for value in reversed(SPREAD_LIMITS)],
        [(value, {"allow_tie": value}) for value in (False, True)],
        [(value, {"rank_relations": value}) for value in RANK_RELATIONS],
    ]
    masks = {(1 << len(rows))-1: ()}
    for axis in axes:
        variants = {}
        for value, params in axis:
            mask = sum(1 << index for index, row in enumerate(rows)
                       if evaluate_condition_trigger(row, params).passed)
            if mask:
                variants.setdefault(mask, value)
        next_masks = {}
        for left, prefix in masks.items():
            for right, value in variants.items():
                mask = left & right
                if mask and mask not in next_masks:
                    next_masks[mask] = (*prefix, value)
        masks = next_masks
    settled = sum(1 << index for index, row in enumerate(selected) if row.get("status") != "待开奖")
    return [values for mask, values in masks.items() if mask & settled]


class StrategyConditionGenerator:
    """Generate a deterministic, bounded set accepted by ``auto_backtest``."""

    def __init__(self, default_limit: int = MAX_CANDIDATES):
        self.default_limit = self._limit(default_limit)

    @staticmethod
    def _limit(value: int) -> int:
        return max(1, min(int(value), MAX_CANDIDATES))

    def generate(
        self,
        limit: int | None = None,
        *,
        specified_pairs: Iterable[tuple[str, str]] | None = None,
        condition_type: str | None = None,
        exclude_signatures: Iterable[str] = (),
        exclude_ids: Iterable[str] = (),
        accept_candidate: Callable[[StrategyCondition], bool] | None = None,
        parameter_grid: Iterable[tuple] | None = None,
        ranked_predictions: bool = False,
    ) -> list[StrategyCondition]:
        cap = self._limit(self.default_limit if limit is None else limit)
        normalized_type = normalize_condition_type(condition_type) or DUAL_COMBINATION
        ranked_predictions = bool(ranked_predictions and normalized_type in (DUAL_COMBINATION, SIZE_PARITY))
        pairs = self._normalize_pairs(specified_pairs, formal_only=True)
        families: list[tuple[str, dict[str, Any]]] = [
            ("最低两个组合", {"min_groups": 2}),
            ("最低+第二低", {"min_groups": 2}),
        ]
        if normalized_type != SIZE_PARITY:
            families.extend(("指定双组合", {"selected_groups": list(pair)}) for pair in pairs)
        if ranked_predictions and normalized_type in (DUAL_COMBINATION, SIZE_PARITY):
            families = [
                (f"第{rank}低组合·{'大小' if axis == 'size' else '单双'}方向",
                 {"prediction_rank": rank, "prediction_axis": axis})
                for rank in range(1, 5) for axis in ("size", "parity")
            ] if normalized_type == SIZE_PARITY else [
                (f"第{rank}低组合所属双组合", {"prediction_rank": rank}) for rank in range(1, 5)
            ]

        generated: list[StrategyCondition] = []
        seen: set[str] = set(exclude_signatures)
        blocked_ids = set(exclude_ids)
        self.last_scan = {"duplicates": 0, "retired": 0, "zero_participation": 0}

        def add_candidate(
            family: str,
            selection: dict[str, Any],
            minimum: tuple[int, int],
            difference: int,
            spread: int,
            allow_tie: bool,
            relation: tuple[str, ...] | None,
            history: dict[str, Any] | None = None,
        ) -> bool:
            params: dict[str, Any] = {
                **selection,
                "condition_family": family,
                "min_value_min": minimum[0],
                "min_value_max": minimum[1],
                "lowest_two_diff_min": 0,
                "lowest_two_diff_max": difference,
                "max_min_diff_min": 0,
                "max_min_diff_max": spread,
                "allow_tie": allow_tie,
                "continuous_state": "any",
                "continuous_min": 0,
                "interval_min": 0,
                "interval_max": None,
            }
            if normalized_type:
                params["condition_type"] = normalized_type
                params["rule_version"] = STRATEGY_HIT_RULE_VERSION
            params.update(history or {})
            if relation:
                params["rank_relations"] = list(relation)
            # Family is a display label, not a trigger or prediction input.
            # Keep persisted identity unchanged, deduplicate new semantics only.
            key = semantic_signature(params)
            if key in seen:
                self.last_scan["duplicates"] += 1
                return False
            seen.add(key)
            label = self._label(family, selection, minimum, difference, spread, allow_tie)
            candidate = StrategyCondition(ConditionIdSource.from_params(params), label, params)
            if candidate.condition_id in blocked_ids:
                self.last_scan["retired"] += 1
                return False
            if accept_candidate is not None and not accept_candidate(candidate):
                self.last_scan["zero_participation"] += 1
                return False
            generated.append(candidate)
            return len(generated) >= cap

        # VIP100 stores four group counts across a 100-algorithm batch.  A
        # baseline candidate must cover that observed 20-30 count domain;
        # the bounded grid below remains useful for narrower scans.
        baseline_families = families if ranked_predictions else [("全量基线", {"min_groups": 2})]
        for family, selection in baseline_families:
            if add_candidate(family, selection, (0, 100), 100, 100, True, None):
                return generated

        # Reserve one slot for every requested selection family before filling
        # the parameter grid, so a bounded scan still covers explicit pairs.
        for family, selection in families:
            if add_candidate(
                family,
                selection,
                MINIMUM_RANGES[0],
                # Excluding ties with a zero difference rejects every row
                # whose two lowest groups are equal.  Seed the batch with a
                # non-tied variant; the full grid below still includes 0.
                LOWEST_DIFFERENCES[1],
                SPREAD_LIMITS[0],
                False,
                None,
            ):
                return generated
        for history in (
            {"continuous_state": "hit", "continuous_min": 1},
            {"continuous_state": "miss", "continuous_min": 1},
            {"interval_min": 2, "interval_max": 5},
            {"continuous_state": "miss", "continuous_min": 2, "interval_min": 2},
        ):
            if add_candidate(
                families[0][0],
                families[0][1],
                MINIMUM_RANGES[0],
                LOWEST_DIFFERENCES[1],
                SPREAD_LIMITS[1],
                False,
                None,
                history,
            ):
                return generated
        # When screening against real history, visit broad ranges first. The
        # quota counts accepted new rules, so rejected candidates do not use a
        # slot. The unfiltered public generator retains its original order.
        minimums = (sorted(MINIMUM_RANGES, key=lambda value: (value[0] - value[1], value))
                    if accept_candidate else MINIMUM_RANGES)
        differences = tuple(reversed(LOWEST_DIFFERENCES)) if accept_candidate else LOWEST_DIFFERENCES
        spreads = tuple(reversed(SPREAD_LIMITS)) if accept_candidate else SPREAD_LIMITS
        if ranked_predictions:
            grid = parameter_grid if parameter_grid is not None else product(
                minimums, differences, spreads, (False, True), RANK_RELATIONS)
            variants = ((family, *values) for values in grid for family in families)
        else:
            variants = ((family, *values) for family, values in product(families, parameter_grid)) if parameter_grid is not None else product(
                families, minimums, differences, spreads, (False, True), RANK_RELATIONS)
        for (family, selection), minimum, difference, spread, allow_tie, relation in variants:
            if add_candidate(family, selection, minimum, difference, spread, allow_tie, relation):
                break
        return generated

    @staticmethod
    def _normalize_pairs(
        specified_pairs: Iterable[tuple[str, str]] | None,
        *,
        formal_only: bool = False,
    ) -> tuple[tuple[str, str], ...]:
        raw_pairs = specified_pairs
        if raw_pairs is None:
            raw_pairs = (
                (("SS", "BD"), ("SD", "BS"))
                if formal_only
                else combinations(COMBINATION_CODES, 2)
            )
        normalized: list[tuple[str, str]] = []
        for raw_left, raw_right in raw_pairs:
            left = COMBINATION_CODES.get(str(raw_left), str(raw_left))
            right = COMBINATION_CODES.get(str(raw_right), str(raw_right))
            if left not in COMBINATIONS or right not in COMBINATIONS or left == right:
                raise ValueError(f"无效双组合：{raw_left}/{raw_right}")
            pair = (left, right)
            if formal_only and frozenset(pair) not in {
                frozenset(("小单", "大双")),
                frozenset(("小双", "大单")),
            }:
                raise ValueError(f"双组合仅允许50%覆盖集合：{raw_left}/{raw_right}")
            if pair not in normalized and tuple(reversed(pair)) not in normalized:
                normalized.append(pair)
        if not normalized:
            raise ValueError("至少需要一个有效双组合")
        return tuple(normalized)

    @staticmethod
    def _label(
        family: str,
        selection: dict[str, Any],
        minimum: tuple[int, int],
        difference: int,
        spread: int,
        allow_tie: bool,
    ) -> str:
        pair = selection.get("selected_groups")
        target = "/".join(pair) if pair else family
        tie = "允许并列" if allow_tie else "排除并列"
        return f"{target} · 最小{minimum[0]}-{minimum[1]} · 差≤{difference} · 极差≤{spread} · {tie}"


__all__ = ["COMBINATION_CODES", "MAX_CANDIDATES", "StrategyConditionGenerator"]
