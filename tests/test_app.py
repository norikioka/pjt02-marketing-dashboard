"""Streamlit smoke tests using only temporary synthetic data."""

import sqlite3
from contextlib import closing
from pathlib import Path

import pandas as pd
from streamlit.testing.v1 import AppTest

import master_settings
from master_settings import FIELDS


def _write_data(directory: Path) -> dict[str, pd.DataFrame]:
    days = pd.date_range("2026-01-01", periods=20)
    master = pd.DataFrame([
        dict(course_id=course, course_name=course, landing_page=f"/{course.lower()}/",
             term_id=f"{course}-2026{suffix}", term_name=suffix,
             recruitment_start=days[start].date(), recruitment_end=days[end].date(),
             course_start=days[end + 1].date(), target_applications=100,
             ad_budget_jpy=1000)
        for course in ("A", "B")
        for suffix, start, end in (("S", 0, 9), ("A", 10, 18))
    ])
    ga = pd.DataFrame([
        dict(date=day.strftime("%Y%m%d"), landingPage=f"/{course.lower()}/",
             sessionDefaultChannelGroup="Paid Search", sessions=100, totalUsers=90,
             newUsers=80, engagedSessions=70, keyEvents_form_start=20,
             keyEvents_application_submit=10)
        for course in ("A", "B") for day in days
    ])
    ads = pd.DataFrame([
        dict(date=day.date(), platform="Google広告", campaign_name=f"{term}_search",
             course_id=course, term_id=term, impressions=1000, clicks=100,
             cost_jpy=100, platform_conversions=5)
        for course in ("A", "B") for suffix, start, end in (("S", 0, 9), ("A", 10, 18))
        for term in [f"{course}-2026{suffix}"] for day in days[start:end + 1]
    ])
    apps = pd.DataFrame([
        dict(date=day.date(), course_id=course, term_id=term, applications=10)
        for course in ("A", "B") for suffix, start, end in (("S", 0, 9), ("A", 10, 18))
        for term in [f"{course}-2026{suffix}"] for day in days[start:end + 1]
    ])
    frames = {"course_master.csv": master, "ga4_daily.csv": ga,
              "ads_daily.csv": ads, "applications_daily.csv": apps}
    for name, frame in frames.items():
        frame.to_csv(directory / name, index=False)
    return frames


def _run_app(monkeypatch, directory: Path):
    monkeypatch.setenv("PJT02_DATA_DIR", str(directory))
    monkeypatch.setattr(master_settings, "DB_PATH", directory / "app_settings.db")
    return AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py")).run()


def test_all_tabs_render_with_synthetic_data(tmp_path, monkeypatch):
    _write_data(tmp_path)
    app = _run_app(monkeypatch, tmp_path)
    assert len(app.tabs) == 8
    assert all(tab.children for tab in app.tabs)
    assert not app.exception
    assert not app.error


def test_broken_previous_relationship_is_shown_without_uncaught_exception(tmp_path, monkeypatch):
    master = _write_data(tmp_path)["course_master.csv"]
    broken = master[master.term_id.eq("A-2026A")].iloc[0].to_dict()
    broken["course_id"] = "C"
    broken["course_name"] = "C"
    broken["landing_page"] = "/c/"
    db = tmp_path / "app_settings.db"
    with closing(sqlite3.connect(db)) as connection, connection:
        columns = ", ".join(f"{field} {'INTEGER' if field in ('target_applications', 'ad_budget_jpy') else 'TEXT'}"
                            for field in FIELDS)
        connection.execute(f"CREATE TABLE course_terms ({columns}, PRIMARY KEY (term_id))")
        connection.execute(f"INSERT INTO course_terms VALUES ({', '.join('?' for _ in FIELDS)})",
                           [str(broken[field]) if field in ("recruitment_start", "recruitment_end", "course_start")
                            else broken[field] for field in FIELDS])
    app = _run_app(monkeypatch, tmp_path)
    assert len(app.tabs) == 8
    assert all(tab.children for tab in app.tabs)
    # 目標進捗 and AI要約 both depend on the previous-term settings; each shows it inside its tab.
    assert len(app.exception) == 2
    assert "前回関係" in app.exception[0].message
    assert any("前回関係" in element.value for element in app.error)


def test_ai_summary_tab_calls_llm_only_on_button_and_shows_check(tmp_path, monkeypatch):
    import insight
    calls = []

    def fake(facts, model_id, client=None):
        calls.append(model_id)
        return {"text": "【注力すべきチャネル】\n該当なし：なし\n【特筆すべき数値の変化】\n- 残りは999件",
                "model_id": model_id, "focus": insight.focus_channel(facts),
                "input_tokens": 10, "output_tokens": 5, "latency_s": 0.1}

    monkeypatch.setattr(insight, "summarize", fake)
    _write_data(tmp_path)
    app = _run_app(monkeypatch, tmp_path)
    assert calls == []
    app.button[-1].click().run()
    assert len(calls) == 1
    assert any("999" in w.value for w in app.warning)
