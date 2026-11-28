"""Independent hand calculations on small synthetic recruitment periods."""

import pandas as pd
import pytest

from metrics import (channel_decline_table, channel_timeseries, cpa_by_week,
                     latest_data_date, previous_comparison, progress_table,
                     validate_settings)


def sample_frames():
    days = pd.date_range("2025-01-01", periods=20)
    master = pd.DataFrame([
        {"course_id": "one", "course_name": "One", "landing_page": "/one/",
         "term_id": term, "recruitment_start": days[start],
         "recruitment_end": days[end], "target_applications": target,
         "ad_budget_jpy": 1000}
        for term, start, end, target in (("spring", 0, 9, 100), ("autumn", 10, 19, 200))
    ])
    apps = pd.DataFrame([
        {"date": day, "term_id": "spring" if i < 10 else "autumn",
         "applications": 10 if i < 10 else 20}
        for i, day in enumerate(days)
    ])
    ga = pd.DataFrame([
        {"date": day, "landingPage": "/one/", "sessionDefaultChannelGroup": channel,
         "sessions": sessions, "keyEvents_form_start": forms,
         "keyEvents_application_submit": submits}
        for i, day in enumerate(days)
        for channel, sessions, forms, submits in (
            ("Paid Search", 100, 20 if i < 17 else 10, 10),
            ("Paid Social", 50, 5, 2),
        )
    ])
    ads = pd.DataFrame([
        {"date": day, "term_id": "spring" if i < 10 else "autumn",
         "platform": platform, "cost_jpy": cost, "platform_conversions": conversions}
        for i, day in enumerate(days)
        for platform, cost, conversions in (
            ("Google広告", 100, 5), ("Meta広告", 30, 3), ("X広告", 20, 2))
    ])
    return {"course_master.csv": master, "applications_daily.csv": apps,
            "ga4_daily.csv": ga, "ads_daily.csv": ads}


def test_progress_curve_and_comparison_are_independent_of_targets():
    frames = sample_frames()
    as_of = pd.Timestamp("2025-01-14")  # Autumn day 4.
    table = progress_table(frames, as_of, {"autumn": "spring"}, ("spring",))
    autumn = table.set_index("募集回").loc["autumn"]
    assert autumn["実数"] == 80
    assert autumn["達成率"] == pytest.approx(80 / 200)
    assert autumn["経過割合"] == pytest.approx(4 / 10)
    assert autumn["期待達成率"] == pytest.approx(40 / 100)
    assert autumn["ペース比"] == pytest.approx(1)
    assert autumn["判定"] == "判定なし"
    assert autumn["予算消化ペース"] == pytest.approx((4 * 150 / 1000) / .4)
    comparison = previous_comparison(frames, "autumn", as_of, {"autumn": "spring"})
    same_day = comparison[comparison["経過割合"].eq(.4)].set_index("募集回")
    assert same_day.loc["spring", "累積件数"] == 40
    assert same_day.loc["autumn", "累積件数"] == 80
    assert same_day.loc["spring", "達成率"] == same_day.loc["autumn", "達成率"] == .4


def test_channel_rates_use_totals_and_cpa_uses_term_capture_rate():
    frames = sample_frames()
    term = frames["course_master.csv"].iloc[1]
    as_of = pd.Timestamp("2025-01-20")
    result = channel_timeseries(frames, term, ["Paid Search"],
                                pd.Timestamp("2025-01-17"), as_of, "週次")
    # The selected Jan 17–19 has 20+10+10 form starts and 300 sessions.
    week = result[result["日付"].eq(pd.Timestamp("2025-01-13"))].iloc[0]
    assert week["LP到達"] == 300
    assert week["CVR①"] == pytest.approx(40 / 300)
    assert week["CVR②"] == pytest.approx(30 / 40)
    cpa = cpa_by_week(frames, term, as_of)
    last = cpa[(cpa["週"].eq(pd.Timestamp("2025-01-20"))) &
               (cpa["区分"].eq("Paid Social"))].iloc[0]
    # Term capture: (10+2)*10 / 200 = 0.6; one-day social ad cost is 50.
    assert last["推定CPA"] == pytest.approx(50 / (2 / .6))
    assert last["媒体CPA（参考）"] == pytest.approx(50 / 5)


def test_missing_ad_day_and_channel_decline_thresholds():
    frames = sample_frames()
    frames["ads_daily.csv"] = frames["ads_daily.csv"][
        ~((frames["ads_daily.csv"].date.eq(pd.Timestamp("2025-01-15"))) &
          frames["ads_daily.csv"].platform.eq("Meta広告"))]
    as_of = pd.Timestamp("2025-01-20")
    table = progress_table(frames, as_of, {"autumn": "spring"}, ("spring",))
    assert table.set_index("募集回").loc["autumn", "広告データ"] == "欠けあり"
    assert set(cpa_by_week(frames, frames["course_master.csv"].iloc[1], as_of)["広告データ"]) == {"欠けあり"}
    decline = channel_decline_table(frames, as_of)
    assert set(decline["判定"]).issubset({"通常", "悪化", "判定なし"})


def test_settings_reject_cross_course_previous():
    frames = sample_frames()
    frames["course_master.csv"].loc[1, "course_id"] = "two"
    with pytest.raises(ValueError, match="前回関係"):
        validate_settings(frames["course_master.csv"], {"autumn": "spring"}, ("spring",))


def test_channel_decline_uses_two_seven_day_totals_and_session_floor():
    frames = sample_frames()
    master = frames["course_master.csv"].iloc[[0]].copy()
    master.loc[:, "recruitment_end"] = pd.Timestamp("2025-01-20")
    frames["course_master.csv"] = master
    ga = frames["ga4_daily.csv"]
    ga = ga[ga.sessionDefaultChannelGroup.eq("Paid Search")].copy()
    ga.loc[ga.date.ge(pd.Timestamp("2025-01-14")), "keyEvents_form_start"] = 5
    frames["ga4_daily.csv"] = ga
    result = channel_decline_table(frames, pd.Timestamp("2025-01-20")).iloc[0]
    assert result["直近7日セッション"] == 700
    assert result["CVR①前週比"] == pytest.approx(.25)
    assert result["判定"] == "悪化"
    frames["ga4_daily.csv"]["sessions"] = 20
    result = channel_decline_table(frames, pd.Timestamp("2025-01-20")).iloc[0]
    assert result["判定"] == "判定なし"


def test_zero_target_and_budget_are_undefined_without_crashing():
    frames = sample_frames()
    frames["course_master.csv"].loc[1, ["target_applications", "ad_budget_jpy"]] = [0, 0]
    row = progress_table(frames, pd.Timestamp("2025-01-20"),
                         {"autumn": "spring"}, ("spring",)).set_index("募集回").loc["autumn"]
    assert row["達成率"] is None or pd.isna(row["達成率"])
    assert row["予算消化ペース"] is None or pd.isna(row["予算消化ペース"])
    assert row["判定"] == "判定なし"


def test_pace_red_threshold_applies_after_seven_days():
    frames = sample_frames()
    autumn = frames["applications_daily.csv"].term_id.eq("autumn")
    frames["applications_daily.csv"].loc[autumn, "applications"] = 10
    row = progress_table(frames, pd.Timestamp("2025-01-18"),
                         {"autumn": "spring"}, ("spring",)).set_index("募集回").loc["autumn"]
    # Eight days: 80/200 achievement against 80/100 expected share.
    assert row["ペース比"] == pytest.approx(.5)
    assert row["判定"] == "赤"


def test_latest_date_and_missing_ads_do_not_hide_trailing_day():
    frames = sample_frames()
    frames["ads_daily.csv"] = frames["ads_daily.csv"][
        frames["ads_daily.csv"].date.lt(pd.Timestamp("2025-01-20"))]
    as_of = latest_data_date(frames)
    assert as_of == pd.Timestamp("2025-01-20")
    row = progress_table(frames, as_of, {"autumn": "spring"}, ("spring",))
    assert row.set_index("募集回").loc["autumn", "実数"] == 200
    assert row.set_index("募集回").loc["autumn", "広告データ"] == "欠けあり"


def test_average_of_two_nonlinear_baseline_curves():
    frames = sample_frames()
    apps = frames["applications_daily.csv"]
    apps.loc[apps.term_id.eq("spring"), "applications"] = [5] * 5 + [15] * 5
    apps.loc[apps.term_id.eq("autumn"), "applications"] = [30] * 5 + [10] * 5
    frames["course_master.csv"].loc[1, "recruitment_end"] = pd.Timestamp("2025-01-18")
    apps = apps[~(apps.term_id.eq("autumn") &
                  apps.date.gt(pd.Timestamp("2025-01-18")))].copy()
    new_term = frames["course_master.csv"].iloc[[0]].copy()
    new_term.loc[:, "course_id"] = "two"
    new_term.loc[:, "term_id"] = "new"
    new_term.loc[:, "landing_page"] = "/two/"
    new_term.loc[:, "recruitment_start"] = pd.Timestamp("2025-01-21")
    new_term.loc[:, "recruitment_end"] = pd.Timestamp("2025-01-28")
    frames["course_master.csv"] = pd.concat([frames["course_master.csv"], new_term],
                                             ignore_index=True)
    frames["applications_daily.csv"] = pd.concat([
        apps, pd.DataFrame({"date": pd.to_datetime(["2025-01-21", "2025-01-22", "2025-01-23"]),
                            "term_id": ["new"] * 3, "applications": [10] * 3})
    ], ignore_index=True)
    row = progress_table(frames, pd.Timestamp("2025-01-23"), {},
                         ("spring", "autumn")).set_index("募集回").loc["new"]
    # At 3/8 elapsed, Spring interpolates between days 3 and 4;
    # Autumn is exactly day 3 of 8.
    expected = ((15 + .75 * 5) / 100 + 90 / 180) / 2
    assert row["期待達成率"] == pytest.approx(expected)
    assert row["ペース比"] == pytest.approx((30 / 100) / expected)
