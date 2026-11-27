import pytest

from metrics import conversion_rate, target_achievement


def test_conversion_rate_uses_ga4_form_starts_and_sessions():
    assert conversion_rate(25, 100) == 0.25
    assert conversion_rate(0, 0) is None


def test_target_achievement_uses_application_system_actuals():
    assert target_achievement(75, 100) == 0.75
    assert target_achievement(0, 0) is None


@pytest.mark.parametrize("function,values", [(conversion_rate, (-1, 10)), (target_achievement, (1, -1))])
def test_negative_inputs_are_rejected(function, values):
    with pytest.raises(ValueError):
        function(*values)
