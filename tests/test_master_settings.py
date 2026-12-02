from pathlib import Path

import pandas as pd
import pytest

from master_settings import overlay_master, save_term


@pytest.fixture
def master():
    rows = []
    for course in ("A", "B"):
        for suffix, month in (("S", 1), ("A", 2)):
            rows.append(dict(course_id=course, course_name=f"講座{course}", landing_page=f"/{course.lower()}/",
                             term_id=f"{course}-2026{suffix}", term_name=suffix,
                             recruitment_start=pd.Timestamp(2026, month, 1),
                             recruitment_end=pd.Timestamp(2026, month, 10),
                             course_start=pd.Timestamp(2026, month, 11),
                             target_applications=100, ad_budget_jpy=1000))
    return pd.DataFrame(rows)


def test_add_and_override_without_touching_csv_master(tmp_path: Path, master):
    db = tmp_path / "app_settings.db"
    new = master.iloc[0].to_dict() | dict(term_id="A-2026X", term_name="追加",
                                          recruitment_start=pd.Timestamp("2026-03-01"),
                                          recruitment_end=pd.Timestamp("2026-03-10"),
                                          course_start=pd.Timestamp("2026-03-11"),
                                          target_applications=200)
    save_term(new, master, db)
    assert len(overlay_master(master, db)) == 5
    changed = master.iloc[0].to_dict() | dict(target_applications=150, ad_budget_jpy=2000)
    save_term(changed, master, db)
    combined = overlay_master(master, db).set_index("term_id")
    assert combined.loc["A-2026S", "target_applications"] == 150
    assert combined.loc["A-2026S", "ad_budget_jpy"] == 2000
    assert master.iloc[0].target_applications == 100


@pytest.mark.parametrize("changes,message", [
    ({"recruitment_start": "2026-01-10", "recruitment_end": "2026-01-01"}, "募集終了日"),
    ({"target_applications": 0}, "目標申込数"),
    ({"term_id": "A-2026X", "recruitment_start": "2026-01-10"}, "募集期間が重なる"),
    ({"course_start": "2026-01-10"}, "開講日は募集終了日より後"),
])
def test_invalid_settings_are_rejected_before_database_write(tmp_path, master, changes, message):
    db = tmp_path / "app_settings.db"
    row = master.iloc[0].to_dict() | changes
    with pytest.raises(ValueError, match=message):
        save_term(row, master, db)
    assert not db.exists()


def test_previous_relationship_rejects_course_change_before_write(tmp_path, master):
    db = tmp_path / "app_settings.db"
    changed = master.iloc[0].to_dict() | {"course_id": "C", "course_name": "講座C", "landing_page": "/c/"}
    with pytest.raises(ValueError, match="前回関係"):
        save_term(changed, master, db)
    assert not db.exists()
