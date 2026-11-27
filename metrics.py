"""Definitions used by later dashboard views."""

import pandas as pd

STAGES = {
    "sessions": "LPセッション数",
    "form_start": "GA4フォーム遷移イベント数",
    "application_submit": "GA4本申込イベント数",
}


def conversion_rate(numerator: pd.Series, denominator: pd.Series, *,
                    from_stage: str = "sessions", to_stage: str = "form_start",
                    definition: bool = False) -> float | str | None:
    """Sum the selected stage counts first, then divide; NaN rows are omitted."""
    if from_stage not in STAGES or to_stage not in STAGES:
        raise ValueError("Unknown funnel stage")
    if definition:
        return f"{STAGES[to_stage]}の合計 ÷ {STAGES[from_stage]}の合計"
    return _ratio(numerator, denominator)


def target_achievement(applications: pd.Series, target_applications: pd.Series,
                       *, definition: bool = False) -> float | str | None:
    """For one term_id, divide in-recruitment applications by its target.

    Caller filters to recruitment_start..recruitment_end and supplies the term
    target once. NaN counts are omitted; a zero or entirely missing denominator
    makes the rate undefined.
    """
    if definition:
        return "募集期間内の申込実数の合計 ÷ term_id単位の目標申込数"
    return _ratio(applications, target_applications)


def _ratio(numerator: pd.Series, denominator: pd.Series) -> float | None:
    for values in (numerator, denominator):
        if not isinstance(values, pd.Series):
            raise TypeError("Counts must be pandas Series")
        if values.dropna().lt(0).any():
            raise ValueError("Counts must be nonnegative")
    if numerator.notna().sum() == 0 or denominator.notna().sum() == 0:
        return None
    total = denominator.sum(skipna=True)
    return float(numerator.sum(skipna=True) / total) if total else None
