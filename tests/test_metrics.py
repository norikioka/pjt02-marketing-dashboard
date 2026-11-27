import pandas as pd
import pytest

from metrics import conversion_rate, target_achievement


def test_conversion_rate_divides_totals_and_describes_stages():
    assert conversion_rate(pd.Series([1, 9]), pd.Series([2, 18])) == 0.5
    assert conversion_rate(pd.Series([1, 9]), pd.Series([2, 18]), from_stage="form_start",
                           to_stage="application_submit", definition=True).startswith("GA4本申込")
    assert conversion_rate(pd.Series([0]), pd.Series([0])) is None


def test_target_achievement_omits_nan_and_describes_term():
    assert target_achievement(pd.Series([25, None, 50]), pd.Series([100])) == 0.75
    assert "term_id" in target_achievement(pd.Series(dtype=float), pd.Series(dtype=float), definition=True)
    assert target_achievement(pd.Series([1]), pd.Series([None])) is None


@pytest.mark.parametrize("function", [conversion_rate, target_achievement])
def test_negative_inputs_rejected(function):
    with pytest.raises(ValueError):
        function(pd.Series([-1]), pd.Series([10]))
