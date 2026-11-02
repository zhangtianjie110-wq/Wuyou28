"""Frozen VIP formula evaluator used by VIP100LocalEngine v1.

The supported grammar and calculation rules are deliberately limited to the
semantics validated before this module was created. This file has no network,
database, Le28, UI, or filesystem dependency.
"""
from dataclasses import dataclass
from datetime import datetime
import re


RULE_VERSION = "vip-fixed-v5-v1"
TOKEN = r"\[(?:[1-9]|1[0-9]|2[01])\]"
SEGMENT = TOKEN + r"(?:\+" + TOKEN + r")*"
GRAMMAR = re.compile(SEGMENT + r"(?:\|" + SEGMENT + r")+")


class InvalidFormula(ValueError):
    pass


class InvalidHistory(ValueError):
    pass


@dataclass(frozen=True)
class Evaluation:
    target_issue: int
    history_issues: tuple[int, ...]
    positions: tuple[int, ...]
    segment_operands: tuple[tuple[int, ...], ...]
    segment_sums: tuple[int, ...]
    segment_digits: tuple[int, ...]
    prediction: int
    rule_version: str = RULE_VERSION


def parse_formula(formula: str) -> tuple[tuple[int, ...], ...]:
    if not isinstance(formula, str):
        raise InvalidFormula("formula must be text")
    text = formula.strip()
    text = re.sub(r"\s*([+|])\s*", r"\1", text)
    if not GRAMMAR.fullmatch(text):
        raise InvalidFormula("only [1]..[21], +, | and at least two segments supported")
    return tuple(
        tuple(int(number) for number in re.findall(r"\[(\d+)\]", part))
        for part in text.split("|")
    )


def evaluate_formula(
    formula: str,
    target_issue: int,
    prior_history: list[dict],
    *,
    as_of: str | None = None,
) -> Evaluation:
    groups = parse_formula(formula)
    if isinstance(target_issue, bool) or not isinstance(target_issue, int):
        raise InvalidHistory("target_issue must be an integer")

    by_issue = {}
    for row in prior_history:
        try:
            issue = int(row["issue"])
        except (KeyError, ValueError, TypeError) as exc:
            raise InvalidHistory("invalid history issue") from exc
        if issue >= target_issue:
            raise InvalidHistory(f"future/current data rejected: {issue} >= {target_issue}")
        if issue in by_issue:
            raise InvalidHistory(f"duplicate history issue: {issue}")
        by_issue[issue] = row

    required = tuple(range(target_issue - 1, target_issue - 8, -1))
    missing = [issue for issue in required if issue not in by_issue]
    if missing:
        raise InvalidHistory(f"missing required history: {missing}")

    cutoff = datetime.fromisoformat(as_of) if as_of else None
    values = []
    for issue in required:
        row = by_issue[issue]
        match = re.fullmatch(r"([0-9])\+([0-9])\+([0-9])=([0-9]+)", str(row.get("number", "")))
        if not match:
            raise InvalidHistory(f"invalid raw three-digit result at {issue}")
        digits = tuple(map(int, match.groups()[:3]))
        if sum(digits) != int(match[4]):
            raise InvalidHistory(f"inconsistent raw result at {issue}")
        if cutoff is not None:
            try:
                created = datetime.fromisoformat(row["created_at"])
                drawn = datetime.fromisoformat(row["draw_time"])
                valid_time = drawn <= created <= cutoff
            except (KeyError, TypeError, ValueError) as exc:
                raise InvalidHistory(f"missing/incomparable timestamps at {issue}") from exc
            if not valid_time:
                raise InvalidHistory(f"history not available at cutoff: {issue}")
        values.extend(digits)

    operands = tuple(tuple(values[position - 1] for position in group) for group in groups)
    sums = tuple(sum(group) for group in operands)
    digits = tuple(total % 10 for total in sums)
    return Evaluation(
        target_issue,
        required,
        tuple(values),
        operands,
        sums,
        digits,
        sum(digits),
    )
