"""Definitions used by later dashboard views."""

from math import ceil, isclose

import pandas as pd

from settings import (BASELINE_TERM_IDS, BUDGET_HIGH, BUDGET_LOW,
                      CHANNEL_DECLINE, MIN_CHANNEL_SESSIONS,
                      NO_PACE_JUDGMENT_DAYS, PACE_RED, PACE_YELLOW,
                      PREVIOUS_TERM_BY_TERM)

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


def validate_settings(master: pd.DataFrame, previous: dict[str, str] = PREVIOUS_TERM_BY_TERM,
                      baseline: tuple[str, ...] = BASELINE_TERM_IDS) -> None:
    """Keep the separate relationship settings consistent with the supplied master."""
    terms = master.set_index("term_id")
    if not baseline or any(term not in terms.index for term in baseline):
        raise ValueError("平均曲線の元になる募集回がマスタにありません")
    for _, group in master.sort_values("recruitment_start").groupby("landing_page"):
        if (group.recruitment_start.iloc[1:].reset_index(drop=True) <=
                group.recruitment_end.iloc[:-1].reset_index(drop=True)).any():
            raise ValueError("同じLPの募集期間が重なっています")
    for term, prior in previous.items():
        if term not in terms.index or prior not in terms.index:
            raise ValueError(f"前回関係の募集回がマスタにありません: {term}")
        if (terms.loc[term, "course_id"] != terms.loc[prior, "course_id"] or
                terms.loc[prior, "recruitment_end"] >= terms.loc[term, "recruitment_start"]):
            raise ValueError(f"前回関係が講座・募集日に合いません: {term}")


def latest_data_date(frames: dict[str, pd.DataFrame]) -> pd.Timestamp:
    return max(frames[name].date.max() for name in
               ("ga4_daily.csv", "ads_daily.csv", "applications_daily.csv"))


def _term_ga(frames: dict[str, pd.DataFrame], term: pd.Series) -> pd.DataFrame:
    ga = frames["ga4_daily.csv"]
    return ga[ga.landingPage.eq(term.landing_page)].copy()


def _active(frame: pd.DataFrame, term: pd.Series, as_of: pd.Timestamp) -> pd.DataFrame:
    return frame[frame.date.between(term.recruitment_start, min(term.recruitment_end, as_of))]


def _division(numerator: float | None, denominator: float | None) -> float | None:
    return float(numerator / denominator) if numerator is not None and denominator else None


def channel_timeseries(frames: dict[str, pd.DataFrame], term: pd.Series,
                       channels: list[str], start: pd.Timestamp, end: pd.Timestamp,
                       frequency: str) -> pd.DataFrame:
    """Aggregate counts before CVR division; sessions include days outside recruitment."""
    if frequency not in ("日次", "週次"):
        raise ValueError("frequency must be 日次 or 週次")
    ga = _term_ga(frames, term)
    ga = ga[ga.date.between(start, end) & ga.sessionDefaultChannelGroup.isin(channels)].copy()
    ga["period"] = ga.date if frequency == "日次" else ga.date.dt.to_period("W-SUN").dt.start_time
    ga["active"] = ga.date.between(term.recruitment_start, term.recruitment_end)
    ga["form"] = ga.keyEvents_form_start.where(ga.active, 0)
    ga["submit"] = ga.keyEvents_application_submit.where(ga.active, 0)
    ga["active_sessions"] = ga.sessions.where(ga.active, 0)
    grouped = ga.groupby(["period", "sessionDefaultChannelGroup"], as_index=False)[
        ["sessions", "active_sessions", "form", "submit"]].sum()
    grouped["CVR①"] = grouped.apply(lambda r: _division(r.form, r.active_sessions), axis=1)
    grouped["CVR②"] = grouped.apply(lambda r: _division(r.submit, r.form), axis=1)
    return grouped.rename(columns={"period": "日付", "sessionDefaultChannelGroup": "チャネル",
                                   "sessions": "LP到達", "active_sessions": "募集期間内セッション数"})[
                                       ["日付", "チャネル", "LP到達", "募集期間内セッション数", "CVR①", "CVR②"]]


def funnel_table(frames: dict[str, pd.DataFrame], term: pd.Series,
                 as_of: pd.Timestamp) -> tuple[pd.DataFrame, int]:
    """Show GA4 stages by channel and actual applications for the whole term."""
    ga = _term_ga(frames, term)
    ga = ga[ga.date.le(as_of)].copy()
    active = ga.date.between(term.recruitment_start, term.recruitment_end)
    ga["active_sessions"] = ga.sessions.where(active, 0)
    ga["forms"] = ga.keyEvents_form_start.where(active, 0)
    ga["submits"] = ga.keyEvents_application_submit.where(active, 0)
    grouped = ga.groupby("sessionDefaultChannelGroup", as_index=False)[
        ["sessions", "active_sessions", "forms", "submits"]].sum()
    grouped["CVR①"] = grouped.apply(lambda row: _division(row.forms, row.active_sessions), axis=1)
    grouped["CVR②"] = grouped.apply(lambda row: _division(row.submits, row.forms), axis=1)
    table = grouped.rename(columns={"sessionDefaultChannelGroup": "チャネル",
                                    "sessions": "LP到達", "forms": "申込ボタン（GA4）",
                                    "submits": "本申込（GA4）"})[
        ["チャネル", "LP到達", "申込ボタン（GA4）", "本申込（GA4）", "CVR①", "CVR②"]]
    apps = frames["applications_daily.csv"]
    actual = int(apps.loc[apps.term_id.eq(term.term_id) &
                          apps.date.between(term.recruitment_start,
                                            min(term.recruitment_end, as_of)), "applications"].sum())
    return table, actual


def ad_missing_days(frames: dict[str, pd.DataFrame], term: pd.Series,
                    as_of: pd.Timestamp, start: pd.Timestamp | None = None,
                    platforms: set[str] | None = None) -> bool:
    ads = frames["ads_daily.csv"]
    ads = ads[ads.term_id.eq(term.term_id)]
    end = min(as_of, term.recruitment_end)
    if end < term.recruitment_start:
        return False
    dates = pd.date_range(max(term.recruitment_start, start) if start is not None else
                          term.recruitment_start, end)
    if platforms is None:
        platforms = set(ads.platform.dropna().unique())
    if not platforms:
        return True
    return any(len(dates.difference(pd.DatetimeIndex(ads.loc[ads.platform.eq(p), "date"]))) > 0
               for p in platforms)


def cpa_by_week(frames: dict[str, pd.DataFrame], term: pd.Series,
                as_of: pd.Timestamp) -> pd.DataFrame:
    """Use a term-wide GA4 capture rate for each paid channel's weekly estimate."""
    ga = _active(_term_ga(frames, term), term, as_of)
    apps = _active(frames["applications_daily.csv"].loc[
        frames["applications_daily.csv"].term_id.eq(term.term_id)], term, as_of)
    capture = _division(ga.keyEvents_application_submit.sum(), apps.applications.sum())
    ads = _active(frames["ads_daily.csv"].loc[
        frames["ads_daily.csv"].term_id.eq(term.term_id)].copy(), term, as_of)
    ga = ga[ga.sessionDefaultChannelGroup.isin(["Paid Search", "Paid Social"])].copy()
    ga["区分"] = ga.sessionDefaultChannelGroup
    ads["区分"] = ads.platform.map({"Google広告": "Paid Search", "Meta広告": "Paid Social",
                                     "X広告": "Paid Social"})
    ga["週"] = ga.date.dt.to_period("W-SUN").dt.start_time
    ads["週"] = ads.date.dt.to_period("W-SUN").dt.start_time
    submits = ga.groupby(["週", "区分"]).keyEvents_application_submit.sum()
    costs = ads.groupby(["週", "区分"])[["cost_jpy", "platform_conversions"]].sum()
    platforms_by_channel = {channel: set(group.platform.dropna())
                            for channel, group in ads.groupby("区分")}
    rows = []
    for (week, channel), item in costs.iterrows():
        observed = submits.get((week, channel), 0)
        estimated = _division(item.cost_jpy, observed / capture) if capture else None
        week_end = min(week + pd.Timedelta(days=6), as_of)
        missing = ad_missing_days(frames, term, week_end,
                                  max(week, term.recruitment_start),
                                  platforms_by_channel[channel])
        rows.append({"週": week, "区分": channel, "推定CPA": estimated,
                     "媒体CPA（参考）": _division(item.cost_jpy, item.platform_conversions),
                     "広告データ": "欠けあり" if missing else "揃い"})
    return pd.DataFrame(rows, columns=["週", "区分", "推定CPA", "媒体CPA（参考）", "広告データ"])


def cumulative_share_curve(apps: pd.DataFrame, term: pd.Series,
                           as_of: pd.Timestamp) -> list[tuple[float, float]]:
    """Return a complete recruitment curve only after the term has ended."""
    if as_of < term.recruitment_end:
        return []
    days = pd.date_range(term.recruitment_start, term.recruitment_end)
    if len(days) == 0:
        return [(0.0, 0.0)]
    observed = apps[apps.term_id.eq(term.term_id) &
                    apps.date.between(term.recruitment_start, term.recruitment_end)]
    counts = observed.groupby("date").applications.sum().reindex(days, fill_value=0)
    total = counts.sum()
    points = [(0.0, 0.0)]
    if total:
        points += [((i + 1) / len(days), float(counts.iloc[:i + 1].sum() / total))
                   for i in range(len(days))]
    return points


def curve_value(curve: list[tuple[float, float]], elapsed: float) -> float | None:
    if not curve or elapsed > curve[-1][0] or elapsed < 0:
        return None
    for index in range(1, len(curve)):
        right_x, right_y = curve[index]
        if elapsed <= right_x:
            left_x, left_y = curve[index - 1]
            return left_y + (right_y - left_y) * (elapsed - left_x) / (right_x - left_x)
    return curve[-1][1]


def progress_table(frames: dict[str, pd.DataFrame], as_of: pd.Timestamp,
                   previous: dict[str, str] = PREVIOUS_TERM_BY_TERM,
                   baseline: tuple[str, ...] = BASELINE_TERM_IDS) -> pd.DataFrame:
    master = frames["course_master.csv"]
    validate_settings(master, previous, baseline)
    by_id = master.set_index("term_id", drop=False)
    apps = frames["applications_daily.csv"]
    ads = frames["ads_daily.csv"]
    curves = {term_id: cumulative_share_curve(apps, by_id.loc[term_id], as_of)
              for term_id in set(previous.values()) | set(baseline)}
    rows = []
    for term in master.itertuples(index=False):
        end = min(as_of, term.recruitment_end)
        total_days = (term.recruitment_end - term.recruitment_start).days + 1
        elapsed_days = min(total_days, max(0, (end - term.recruitment_start).days + 1))
        elapsed = elapsed_days / total_days
        actual = int(apps.loc[apps.term_id.eq(term.term_id) &
                              apps.date.between(term.recruitment_start, end), "applications"].sum())
        achievement = _division(actual, term.target_applications)
        source = [previous[term.term_id]] if term.term_id in previous else list(baseline)
        shares = [curve_value(curves[item], elapsed) for item in source]
        expected = sum(shares) / len(shares) if all(v is not None for v in shares) else None
        ended = as_of >= term.recruitment_end
        pace = _division(achievement, expected) if expected and not ended else None
        forecast = (None if term.term_id in baseline else actual if ended else
                    None if elapsed_days <= NO_PACE_JUDGMENT_DAYS else _division(actual, expected))
        forecast_ratio = _division(forecast, term.target_applications)
        if term.term_id in baseline:
            judgment = "基準回"
        elif ended:
            judgment = "終了・達成" if achievement is not None and achievement >= 1 else "終了・未達"
        elif elapsed_days <= NO_PACE_JUDGMENT_DAYS or pace is None:
            judgment = "判定なし"
        elif pace < PACE_RED and not isclose(pace, PACE_RED, rel_tol=0, abs_tol=1e-12):
            judgment = "赤"
        elif pace < PACE_YELLOW and not isclose(pace, PACE_YELLOW, rel_tol=0, abs_tol=1e-12):
            judgment = "黄"
        else:
            judgment = "順調"
        cost = ads.loc[ads.term_id.eq(term.term_id) &
                       ads.date.between(term.recruitment_start, end), "cost_jpy"].sum()
        budget_pace = _division(_division(cost, term.ad_budget_jpy), elapsed) if elapsed else None
        budget_status = ("終了" if ended else "判定なし" if budget_pace is None else
                         "使いすぎ" if budget_pace > BUDGET_HIGH else
                         "使い残し" if budget_pace < BUDGET_LOW else "適正")
        rows.append({"募集回": term.term_id, "講座": term.course_name,
                     "目標": term.target_applications, "実数": actual,
                     "差": actual - term.target_applications, "達成率": achievement,
                     "着地予測": forecast, "目標比": forecast_ratio,
                     "経過割合": elapsed, "期待達成率": expected, "ペース比": pace,
                     "判定": judgment, "予算消化ペース": budget_pace,
                     "予算判定": budget_status,
                     "広告データ": "欠けあり" if ad_missing_days(frames, pd.Series(term._asdict()), as_of) else "揃い"})
    return pd.DataFrame(rows)


def backtest_forecast(term_id: str, checkpoints: tuple[float, ...] = (0.25, 0.5, 0.75),
                      frames: dict[str, pd.DataFrame] | None = None,
                      previous: dict[str, str] = PREVIOUS_TERM_BY_TERM,
                      baseline: tuple[str, ...] = BASELINE_TERM_IDS) -> pd.DataFrame:
    """Compare fixed-curve forecasts at elapsed checkpoints with final actuals."""
    if frames is None:
        from data import data_dir, load_and_validate
        frames, reports = load_and_validate(data_dir())
        if any(report.errors for report in reports):
            raise ValueError("データの取り込みにエラーがあります")
    master = frames["course_master.csv"].set_index("term_id")
    if term_id not in master.index:
        raise ValueError(f"募集回がありません: {term_id}")
    if term_id in baseline:
        raise ValueError("基準回は着地予測の検証対象外です")
    term = master.loc[term_id]
    duration = (term.recruitment_end - term.recruitment_start).days + 1
    apps = frames["applications_daily.csv"]
    final = int(apps.loc[apps.term_id.eq(term_id) &
                         apps.date.between(term.recruitment_start, term.recruitment_end),
                         "applications"].sum())
    rows = []
    for checkpoint in checkpoints:
        if not 0 < checkpoint < 1:
            raise ValueError("経過割合は0より大きく1より小さい値にしてください")
        elapsed_days = ceil(duration * checkpoint)
        as_of = term.recruitment_start + pd.Timedelta(days=elapsed_days - 1)
        row = progress_table(frames, as_of, previous, baseline).set_index("募集回").loc[term_id]
        forecast = row["着地予測"]
        rows.append({"募集回": term_id, "経過時点": checkpoint, "基準日": as_of.date(),
                     "着地予測": forecast, "最終実数": final,
                     "誤差率": _division(forecast - final, final) if pd.notna(forecast) else None})
    return pd.DataFrame(rows)


def backtest_first_red(term_id: str, frames: dict[str, pd.DataFrame] | None = None,
                       previous: dict[str, str] = PREVIOUS_TERM_BY_TERM,
                       baseline: tuple[str, ...] = BASELINE_TERM_IDS) -> dict[str, object]:
    """Find the first yellow and red dates using only data available on each day."""
    if frames is None:
        from data import data_dir, load_and_validate
        frames, reports = load_and_validate(data_dir())
        if any(report.errors for report in reports):
            raise ValueError("データの取り込みにエラーがあります")
    master = frames["course_master.csv"].set_index("term_id")
    if term_id not in master.index:
        raise ValueError(f"募集回がありません: {term_id}")
    term = master.loc[term_id]
    found = {"黄": None, "赤": None}
    for day in pd.date_range(term.recruitment_start, term.recruitment_end):
        judgment = progress_table(frames, day, previous, baseline).set_index("募集回").loc[term_id, "判定"]
        if judgment in found and found[judgment] is None:
            found[judgment] = day.date()
    return {"募集回": term_id, "初黄日": found["黄"], "初黄から締切までの日数":
            (term.recruitment_end.date() - found["黄"]).days if found["黄"] else None,
            "初赤日": found["赤"], "初赤から締切までの日数":
            (term.recruitment_end.date() - found["赤"]).days if found["赤"] else None}


def previous_comparison(frames: dict[str, pd.DataFrame], term_id: str,
                        as_of: pd.Timestamp,
                        previous: dict[str, str] = PREVIOUS_TERM_BY_TERM) -> pd.DataFrame:
    if term_id not in previous:
        return pd.DataFrame(columns=["経過割合", "募集回", "累積件数", "達成率"])
    master = frames["course_master.csv"].set_index("term_id", drop=False)
    apps = frames["applications_daily.csv"]
    rows = []
    for selected in (term_id, previous[term_id]):
        term = master.loc[selected]
        days = pd.date_range(term.recruitment_start, term.recruitment_end)
        counts = apps.loc[apps.term_id.eq(selected) & apps.date.le(as_of)].groupby("date").applications.sum().reindex(days, fill_value=0)
        last = min(len(days), max(0, (as_of - term.recruitment_start).days + 1))
        for i in range(last):
            count = int(counts.iloc[:i + 1].sum())
            rows.append({"経過割合": (i + 1) / len(days), "募集回": selected,
                         "累積件数": count, "達成率": _division(count, term.target_applications)})
    return pd.DataFrame(rows)


def channel_decline_table(frames: dict[str, pd.DataFrame], as_of: pd.Timestamp) -> pd.DataFrame:
    rows = []
    for term in frames["course_master.csv"].itertuples(index=False):
        if as_of >= term.recruitment_end:
            continue
        end = min(as_of, term.recruitment_end)
        ga = frames["ga4_daily.csv"]
        ga = ga[ga.landingPage.eq(term.landing_page) &
                ga.date.between(term.recruitment_start, end)]
        for channel, group in ga.groupby("sessionDefaultChannelGroup"):
            recent = group[group.date.between(end - pd.Timedelta(days=6), end)]
            prior = group[group.date.between(end - pd.Timedelta(days=13), end - pd.Timedelta(days=7))]
            recent_sessions = int(recent.sessions.sum())
            recent_rate = _division(recent.keyEvents_form_start.sum(), recent_sessions)
            prior_rate = _division(prior.keyEvents_form_start.sum(), prior.sessions.sum())
            ratio = _division(recent_rate, prior_rate) if recent_rate is not None and prior_rate else None
            eligible = ((end - term.recruitment_start).days >= 13 and
                        recent_sessions >= MIN_CHANNEL_SESSIONS and ratio is not None)
            rows.append({"募集回": term.term_id, "チャネル": channel,
                         "直近7日セッション": recent_sessions, "CVR①前週比": ratio,
                         "判定": "悪化" if eligible and ratio < CHANNEL_DECLINE else
                         "通常" if eligible else "判定なし"})
    return pd.DataFrame(rows, columns=["募集回", "チャネル", "直近7日セッション",
                                       "CVR①前週比", "判定"])
