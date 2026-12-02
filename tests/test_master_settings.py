from pathlib import Path

import pandas as pd
import pytest

from master_settings import overlay_master, save_term


@pytest.fixture
def master():
    return pd.DataFrame([dict(course_id="A", course_name="講座A", landing_page="/a/",
                              term_id="A-1", term_name="春", recruitment_start=pd.Timestamp("2026-01-01"),
                              recruitment_end=pd.Timestamp("2026-01-10"), course_start=pd.Timestamp("2026-01-11"),
                              target_applications=100, ad_budget_jpy=1000)])


def test_add_and_override_without_touching_csv_master(tmp_path: Path, master):
    db = tmp_path / "app_settings.db"
    new = master.iloc[0].to_dict() | dict(term_id="A-2", term_name="秋",
                                          recruitment_start=pd.Timestamp("2026-02-01"),
                                          recruitment_end=pd.Timestamp("2026-02-10"),
                                          course_start=pd.Timestamp("2026-02-11"),
                                          target_applications=200)
    save_term(new, master, db)
    assert len(overlay_master(master, db)) == 2
    changed = master.iloc[0].to_dict() | dict(target_applications=150, ad_budget_jpy=2000)
    save_term(changed, master, db)
    combined = overlay_master(master, db).set_index("term_id")
    assert combined.loc["A-1", "target_applications"] == 150
    assert combined.loc["A-1", "ad_budget_jpy"] == 2000
    assert master.iloc[0].target_applications == 100


@pytest.mark.parametrize("changes,message", [
    ({"recruitment_start": "2026-01-10", "recruitment_end": "2026-01-01"}, "募集終了日"),
    ({"target_applications": 0}, "目標申込数"),
    ({"term_id": "A-2", "recruitment_start": "2026-01-10"}, "募集期間が重なる"),
])
def test_invalid_settings_are_rejected_before_database_write(tmp_path, master, changes, message):
    db = tmp_path / "app_settings.db"
    row = master.iloc[0].to_dict() | changes
    with pytest.raises(ValueError, match=message):
        save_term(row, master, db)
    assert not db.exists()
