from __future__ import annotations

import hashlib
import json
from typing import Any


OPS = {"eq", "in", "between", "le", "ge"}


def canonical(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def condition_matches(condition: dict, row: dict) -> bool:
    if "all" in condition:
        children = condition["all"]
        if not isinstance(children, list) or not children:
            raise ValueError("combined condition requires children")
        return all(condition_matches(child, row) for child in children)
    field = condition.get("field")
    operation = condition.get("op")
    if not isinstance(field, str) or operation not in OPS or field not in row:
        raise ValueError("invalid strategy condition")
    observed = row[field]
    expected = condition.get("value")
    if operation == "eq":
        return observed == expected
    if operation == "in":
        return observed in expected
    if operation == "between":
        return expected[0] <= observed <= expected[1]
    if operation == "le":
        return observed <= expected
    return observed >= expected


def predicted_combinations(predictor: str, row: dict) -> list[str]:
    if predictor == "lowest_1":
        return [row["lowest_combination"]]
    if predictor == "lowest_2":
        return [row["lowest_combination"], row["second_lowest_combination"]]
    if predictor == "highest_1":
        return [row["highest_combination"]]
    if predictor == "highest_2":
        return [row["highest_combination"], row["second_highest_combination"]]
    raise ValueError(f"unknown predictor: {predictor}")


def strategy_hash(condition: dict, predictor: str) -> str:
    payload = {"condition": condition, "predictor": predictor, "schema": "strategy-v1"}
    return hashlib.sha256(canonical(payload).encode("utf-8")).hexdigest()


def strategy_identity(condition: dict, predictor: str) -> tuple[str, str]:
    value = strategy_hash(condition, predictor)
    return f"Strategy_{value[:12]}", value


def dynamic_intervals(values: list[float], *, max_intervals: int = 24) -> list[list[float]]:
    if not values:
        return []
    ordered = sorted(set(values))
    if len(ordered) == 1:
        return [[ordered[0], ordered[0]]]
    indexes = {
        0,
        len(ordered) - 1,
        round((len(ordered) - 1) * 0.25),
        round((len(ordered) - 1) * 0.50),
        round((len(ordered) - 1) * 0.75),
    }
    boundaries = [ordered[index] for index in sorted(indexes)]
    intervals = []
    for start_index, start in enumerate(boundaries):
        for end in boundaries[start_index:]:
            if start <= end:
                intervals.append([start, end])
    intervals.sort(key=lambda pair: (pair[1] - pair[0], pair[0], pair[1]))
    return intervals[:max_intervals]
