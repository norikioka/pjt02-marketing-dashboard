from pathlib import Path

import duckdb
import pandas as pd

from data import SCHEMAS, load_and_validate, register_frames, row_counts, validate_frame


def fixture_frames(days=20):
    dates = pd.date_range("2025-01-01", periods=days)
    master = pd.DataFrame([{
        "course_id": "C1", "course_name": "Course", "landing_page": "/one/",
        "term_id": "T1", "term_name": "Term",
        "recruitment_start": dates[3].strftime("%Y-%m-%d"),
        "recruitment_end": dates[-4].strftime("%Y-%m-%d"),
        "course_start": (dates[-1] + pd.Timedelta(days=1)).strftime("%Y-%m-%d"),
        "target_applications": "100", "ad_budget_jpy": "1000",
    }])
    ga = pd.DataFrame([{
        "date": d.strftime("%Y%m%d"), "landingPage": "/one/",
        "sessionDefaultChannelGroup": channel, "sessions": "100",
        "totalUsers": "90", "newUsers": "70", "engagedSessions": "60",
        "keyEvents_form_start": "10" if 3 <= i < days - 3 else "0",
        "keyEvents_application_submit": "5" if 3 <= i < days - 3 else "0",
    } for i, d in enumerate(dates) for channel in ("Organic", "Paid")])
    ads = pd.DataFrame([{
        "date": d.strftime("%Y-%m-%d"), "platform": platform,
        "campaign_name": "T1_search", "course_id": "C1", "term_id": "T1",
        "impressions": "1000", "clicks": "100", "cost_jpy": "100",
        "platform_conversions": "5",
    } for d in dates[3:-3] for platform in ("Google", "Meta")])
    apps = pd.DataFrame([{
        "date": d.strftime("%Y-%m-%d"), "course_id": "C1",
        "term_id": "T1", "applications": "10",
    } for d in dates[3:-3]])
    return {
        "ga4_daily.csv": ga, "ads_daily.csv": ads,
        "applications_daily.csv": apps, "course_master.csv": master,
    }


def write_frames(path: Path, frames, *, bom=False):
    for name, frame in frames.items():
        frame.to_csv(path / name, index=False, encoding="utf-8-sig" if bom else "utf-8")


def run(tmp_path, frames):
    write_frames(tmp_path, frames)
    typed, reports = load_and_validate(tmp_path)
    return typed, {r.name: r for r in reports}


def test_load_types_counts_and_duckdb(tmp_path):
    typed, reports = run(tmp_path, fixture_frames())
    assert all(not r.errors for r in reports.values())
    assert all(not r.warnings for r in reports.values())
    assert pd.api.types.is_datetime64_any_dtype(typed["ga4_daily.csv"].date)
    assert str(typed["ads_daily.csv"].cost_jpy.dtype) == "Int64"
    assert dict(row_counts(list(reports.values())).itertuples(index=False, name=None)) == {
        n: len(f) for n, f in typed.items()
    }
    with duckdb.connect(":memory:") as con:
        register_frames(con, typed)
        assert con.execute("select count(*) from ads_daily").fetchone()[0] == len(typed["ads_daily.csv"])


def test_load_and_validate_overlays_settings_database(tmp_path):
    from master_settings import FIELDS
    from contextlib import closing
    import sqlite3

    frames = fixture_frames()
    write_frames(tmp_path, frames)
    db = tmp_path / "settings.db"
    values = frames["course_master.csv"].iloc[0].to_dict() | {"target_applications": 250}
    with closing(sqlite3.connect(db)) as connection, connection:
        connection.execute("CREATE TABLE course_terms (" + ", ".join(
            f"{field} {'INTEGER' if field in ('target_applications', 'ad_budget_jpy') else 'TEXT'}"
            for field in FIELDS) + ", PRIMARY KEY (term_id))")
        connection.execute("INSERT INTO course_terms VALUES (" + ", ".join("?" for _ in FIELDS) + ")",
                           [values[field] for field in FIELDS])
    loaded, reports = load_and_validate(tmp_path, db)
    assert not any(report.errors for report in reports)
    assert loaded["course_master.csv"].iloc[0].target_applications == 250
    assert frames["course_master.csv"].iloc[0].target_applications == "100"


def test_missing_file_column_and_ragged_csv(tmp_path):
    _, reports = load_and_validate(tmp_path)
    assert all(r.errors for r in reports)
    frame = fixture_frames()["ga4_daily.csv"].drop(columns="sessions")
    assert any("sessions" in e for e in validate_frame("ga4_daily.csv", frame).errors)
    (tmp_path / "ads_daily.csv").write_text("date,platform\n2025-01-01,Google,extra\n")
    _, reports = load_and_validate(tmp_path)
    assert any("列数" in e for r in reports if r.name == "ads_daily.csv" for e in r.errors)


def test_whole_missing_day_and_platform(tmp_path):
    frames = fixture_frames()
    lost = frames["ads_daily.csv"].date.iloc[6]
    frames["ads_daily.csv"] = frames["ads_daily.csv"].query("date != @lost")
    _, reports = run(tmp_path, frames)
    warnings = reports["ads_daily.csv"].warnings
    assert sum("日付欠け" in w and lost in w for w in warnings) == 3


def test_application_and_ga4_lp_missing_dates(tmp_path):
    frames = fixture_frames()
    application_day = frames["applications_daily.csv"].date.iloc[6]
    ga_day = frames["ga4_daily.csv"].date.iloc[12]
    frames["applications_daily.csv"] = frames["applications_daily.csv"].query("date != @application_day")
    frames["ga4_daily.csv"] = frames["ga4_daily.csv"].query("date != @ga_day")
    _, reports = run(tmp_path, frames)
    assert any("日付欠け" in w and application_day in w for w in reports["applications_daily.csv"].warnings)
    formatted = f"{ga_day[:4]}-{ga_day[4:6]}-{ga_day[6:]}"
    assert any("日付欠け" in w and formatted in w for w in reports["ga4_daily.csv"].warnings)


def test_single_series_spike_without_boundary_false_positives(tmp_path):
    frames = fixture_frames(30)
    day = frames["ga4_daily.csv"].date.iloc[24]
    mask = (frames["ga4_daily.csv"].date == day) & (frames["ga4_daily.csv"].sessionDefaultChannelGroup == "Organic")
    frames["ga4_daily.csv"].loc[mask, "sessions"] = "500"
    _, reports = run(tmp_path, frames)
    spikes = [w for w in reports["ga4_daily.csv"].warnings if "急変" in w]
    assert len(spikes) == 1
    assert day[:4] + "-" + day[4:6] + "-" + day[6:] in spikes[0]
    assert "Organic" in spikes[0]
    assert not any("急変" in w for n, r in reports.items() if n != "ga4_daily.csv" for w in r.warnings)


def test_inconsistent_files_and_row_relations(tmp_path):
    frames = fixture_frames()
    frames["ads_daily.csv"].loc[0, ["course_id", "term_id", "campaign_name", "clicks"]] = ["unknown", "bad", "wrong", "2000"]
    frames["applications_daily.csv"].loc[0, "date"] = "2024-12-31"
    frames["ga4_daily.csv"].loc[0, ["landingPage", "newUsers", "engagedSessions", "keyEvents_application_submit"]] = ["/bad/", "999", "999", "99"]
    frames["course_master.csv"].loc[0, "course_start"] = "2024-12-01"
    _, reports = run(tmp_path, frames)
    all_warnings = " ".join(w for r in reports.values() for w in r.warnings)
    for expected in ("masterにないcourse_id", "masterにないterm_id", "campaign_name", "clicks>impressions",
                     "募集期間外の申込日", "masterにないlandingPage", "newUsers>totalUsers",
                     "engagedSessions>sessions", "keyEvents_application_submit>keyEvents_form_start",
                     "募集日付の順序違反"):
        assert expected in all_warnings


def test_bom_columns_spaces_and_short_date(tmp_path):
    frames = fixture_frames()
    frames["ga4_daily.csv"] = frames["ga4_daily.csv"].rename(columns={"sessions": " sessions "})
    frames["ga4_daily.csv"].loc[0, "landingPage"] = " /one/ "
    frames["ga4_daily.csv"].loc[0, "date"] = "2025011"
    write_frames(tmp_path, frames, bom=True)
    typed, reports = load_and_validate(tmp_path)
    ga = next(r for r in reports if r.name == "ga4_daily.csv")
    assert "sessions" in typed["ga4_daily.csv"]
    assert any("キー値の前後空白" in w for w in ga.warnings)
    assert any("日付形式不正" in e for e in ga.errors)


def test_nan_does_not_create_false_spike(tmp_path):
    frames = fixture_frames(30)
    ga = frames["ga4_daily.csv"]
    mask = (ga.date == ga.date.iloc[24]) & ga.sessionDefaultChannelGroup.eq("Organic")
    ga.loc[mask, "sessions"] = "500"
    ga.loc[mask, "totalUsers"] = "oops"
    _, reports = run(tmp_path, frames)
    assert any("非負整数でない" in e for e in reports["ga4_daily.csv"].errors)
    assert not any("急変" in w for w in reports["ga4_daily.csv"].warnings)


def test_key_events_ignore_closed_period_and_detect_active_spike(tmp_path):
    frames = fixture_frames(30)
    ga = frames["ga4_daily.csv"]
    outside = ga.date.iloc[0]
    inside = ga.date.iloc[24]
    ga.loc[ga.date.eq(outside) & ga.sessionDefaultChannelGroup.eq("Organic"), "keyEvents_form_start"] = "100"
    ga.loc[ga.date.eq(inside) & ga.sessionDefaultChannelGroup.eq("Organic"), "keyEvents_form_start"] = "100"
    _, reports = run(tmp_path, frames)
    spikes = [w for w in reports["ga4_daily.csv"].warnings if "急変" in w]
    assert len(spikes) == 1
    assert "keyEvents_form_start" in spikes[0]
    assert outside not in spikes[0]


def test_duplicate_and_full_width_digits():
    frame = fixture_frames()["applications_daily.csv"]
    duplicated = pd.concat([frame, frame.iloc[[0]]], ignore_index=True)
    assert any("キー重複" in e for e in validate_frame("applications_daily.csv", duplicated).errors)
    frame.loc[0, "applications"] = "１００"
    assert any("非負整数でない" in e for e in validate_frame("applications_daily.csv", frame).errors)
