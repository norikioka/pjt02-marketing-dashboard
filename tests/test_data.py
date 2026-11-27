from pathlib import Path

import pandas as pd

from data import SCHEMAS, load_and_validate, row_counts, validate_frame


def sample(name: str) -> pd.DataFrame:
    values = {column: "x" for column in SCHEMAS[name]["columns"]}
    for column in SCHEMAS[name]["numbers"]:
        values[column] = "1"
    for column in SCHEMAS[name]["dates"]:
        values[column] = "20251101" if name == "ga4_daily.csv" else "2025-11-01"
    return pd.DataFrame([values])


def test_all_four_files_load_and_count(tmp_path: Path):
    for name in SCHEMAS:
        sample(name).to_csv(tmp_path / name, index=False)
    reports = load_and_validate(tmp_path)
    assert all(not report.errors for report in reports)
    assert dict(row_counts(reports).itertuples(index=False, name=None)) == {name: 1 for name in SCHEMAS}


def test_missing_file_and_column_are_reported(tmp_path: Path):
    reports = load_and_validate(tmp_path)
    assert len(reports) == 4
    assert all(report.errors for report in reports)
    frame = sample("ga4_daily.csv").drop(columns="sessions")
    assert "sessions" in validate_frame("ga4_daily.csv", frame).errors[0]


def test_bad_date_number_empty_and_duplicate_are_reported():
    frame = pd.concat([sample("ga4_daily.csv")] * 2, ignore_index=True)
    frame.loc[0, "date"] = "2025-11-01"  # GA4 requires YYYYMMDD.
    frame.loc[0, "sessions"] = "-1"
    frame.loc[0, "totalUsers"] = ""
    frame.loc[1, "landingPage"] = ""
    report = validate_frame("ga4_daily.csv", frame)
    assert any("日付形式不正" in issue for issue in report.errors)
    assert any("非負整数でない" in issue for issue in report.errors)
    assert any("空欄" in issue for issue in report.errors)
    duplicate = pd.concat([sample("ga4_daily.csv")] * 2, ignore_index=True)
    assert any("キー重複" in issue for issue in validate_frame("ga4_daily.csv", duplicate).errors)


def test_daily_spike_is_warning():
    frame = pd.concat([sample("applications_daily.csv")] * 2, ignore_index=True)
    frame.loc[1, "date"] = "2025-11-02"
    frame.loc[1, "applications"] = "4"
    report = validate_frame("applications_daily.csv", frame)
    assert not report.errors
    assert any("急変" in issue for issue in report.warnings)


def test_zero_day_is_reported_as_drop():
    frame = pd.concat([sample("applications_daily.csv")] * 2, ignore_index=True)
    frame.loc[1, "date"] = "2025-11-02"
    frame.loc[1, "applications"] = "0"
    assert any("急変" in issue for issue in validate_frame("applications_daily.csv", frame).warnings)


def test_full_width_digits_are_rejected():
    frame = sample("applications_daily.csv")
    frame.loc[0, "applications"] = "１００"
    assert any("非負整数でない" in issue for issue in validate_frame("applications_daily.csv", frame).errors)


def test_empty_and_ragged_csv_are_reported(tmp_path: Path):
    (tmp_path / "ga4_daily.csv").write_text("")
    (tmp_path / "ads_daily.csv").write_text("date,platform\n2025-11-01,Google,extra\n")
    reports = {report.name: report for report in load_and_validate(tmp_path)}
    assert reports["ga4_daily.csv"].errors
    assert any("列数" in issue for issue in reports["ads_daily.csv"].errors)
