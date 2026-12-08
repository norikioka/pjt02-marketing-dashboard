"""Load and validate four source CSVs without changing the originals."""

import csv
import os
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

DEFAULT_DATA_DIR = Path(__file__).resolve().parent / "../last/pjt02_data/pjt02_dummy_data"
# Threefold changes stand out from normal daily variation; seven days on either
# side give a local baseline that is resistant to one or two exceptional days.
CHANGE_RATIO = 3
CHANGE_WINDOW_DAYS = 7
MIN_BASELINE_DAYS = 3
# Small-count key events fluctuate sharply in ratio without a useful absolute
# change. Require ten events as well as the relative threshold for those fields.
MIN_KEY_EVENT_DELTA = 10

SCHEMAS = {
    "ga4_daily.csv": {
        "columns": ("date", "landingPage", "sessionDefaultChannelGroup", "sessions", "totalUsers", "newUsers", "engagedSessions", "keyEvents_form_start", "keyEvents_application_submit"),
        "dates": ("date",), "date_format": "%Y%m%d",
        "numbers": ("sessions", "totalUsers", "newUsers", "engagedSessions", "keyEvents_form_start", "keyEvents_application_submit"),
        "key": ("date", "landingPage", "sessionDefaultChannelGroup"),
        "series": ("landingPage", "sessionDefaultChannelGroup"),
        "change": ("sessions", "keyEvents_form_start", "keyEvents_application_submit"),
    },
    "ads_daily.csv": {
        "columns": ("date", "platform", "campaign_name", "course_id", "term_id", "impressions", "clicks", "cost_jpy", "platform_conversions"),
        "dates": ("date",), "date_format": "%Y-%m-%d",
        "numbers": ("impressions", "clicks", "cost_jpy", "platform_conversions"),
        "key": ("date", "platform", "campaign_name"),
        "series": ("platform", "campaign_name"), "change": ("cost_jpy",),
    },
    "applications_daily.csv": {
        "columns": ("date", "course_id", "term_id", "applications"),
        "dates": ("date",), "date_format": "%Y-%m-%d",
        "numbers": ("applications",),
        "key": ("date", "term_id"),
        "series": ("term_id",), "change": ("applications",),
    },
    "course_master.csv": {
        "columns": ("course_id", "course_name", "landing_page", "term_id", "term_name", "recruitment_start", "recruitment_end", "course_start", "target_applications", "ad_budget_jpy"),
        "dates": ("recruitment_start", "recruitment_end", "course_start"),
        "date_format": "%Y-%m-%d", "numbers": ("target_applications", "ad_budget_jpy"),
        "key": ("term_id",), "series": (), "change": None,
    },
}


@dataclass
class FileReport:
    name: str
    row_count: int
    errors: list[str]
    warnings: list[str]


def data_dir() -> Path:
    return Path(os.environ.get("PJT02_DATA_DIR", DEFAULT_DATA_DIR)).expanduser()


def _parse(name: str, raw: pd.DataFrame) -> tuple[pd.DataFrame, FileReport]:
    schema = SCHEMAS[name]
    frame = raw.copy()
    frame.columns = frame.columns.str.strip()
    errors: list[str] = []
    warnings: list[str] = []
    missing = sorted(set(schema["columns"]) - set(frame.columns))
    extra = sorted(set(frame.columns) - set(schema["columns"]))
    if missing:
        errors.append("必須列の欠落: " + ", ".join(missing))
    if extra:
        warnings.append("未定義列: " + ", ".join(extra))
    if frame.columns.has_duplicates:
        errors.append("列名重複")
    if missing or frame.columns.has_duplicates:
        return frame, FileReport(name, len(frame), errors, warnings)

    for col in schema["columns"]:
        values = frame[col].astype("string")
        empty = values.isna() | values.str.strip().eq("")
        if empty.any():
            errors.append(f"{col}: 空欄 {int(empty.sum())}件")
        if col not in schema["dates"] and col not in schema["numbers"]:
            spaces = values.ne(values.str.strip()).fillna(False)
            if spaces.any():
                warnings.append(f"{col}: キー値の前後空白 {int(spaces.sum())}件")
        frame[col] = values

    for col in schema["dates"]:
        values = frame[col].fillna("")
        fmt = schema["date_format"]
        expected_length = 8 if fmt == "%Y%m%d" else 10
        parsed = pd.to_datetime(values, format=fmt, errors="coerce", exact=True)
        bad = parsed.isna() | values.str.len().ne(expected_length)
        if bad.any():
            errors.append(f"{col}: 日付形式不正 {int(bad.sum())}件（{fmt}）")
        frame[col] = parsed.where(~bad)

    for col in schema["numbers"]:
        values = frame[col].fillna("")
        bad = ~values.str.fullmatch(r"[0-9]+")
        if bad.any():
            errors.append(f"{col}: 非負整数でない値 {int(bad.sum())}件")
        frame[col] = pd.to_numeric(values.where(~bad), errors="coerce").astype("Int64")

    duplicated = int(frame.duplicated(list(schema["key"]), keep=False).sum())
    if duplicated:
        errors.append(f"キー重複: {duplicated}行")
    return frame, FileReport(name, len(frame), errors, warnings)


def validate_frame(name: str, frame: pd.DataFrame) -> FileReport:
    """Validate a supplied raw frame; cross-file checks need load_and_validate."""
    return _parse(name, frame)[1]


def _warn_rows(report: FileReport, frame: pd.DataFrame, bad: pd.Series, label: str) -> None:
    for index in frame.index[bad.fillna(False)]:
        report.warnings.append(f"{label}: 行{index + 2}")


def _cross_checks(frames: dict[str, pd.DataFrame], reports: dict[str, FileReport]) -> None:
    if "course_master.csv" not in frames:
        return
    master = frames["course_master.csv"]
    required = set(SCHEMAS["course_master.csv"]["columns"])
    if not required.issubset(master.columns):
        return
    mr = reports["course_master.csv"]
    _warn_rows(mr, master, (master.recruitment_start > master.recruitment_end) | (master.recruitment_end > master.course_start), "募集日付の順序違反")
    courses = set(master.course_id.dropna())
    terms = set(master.term_id.dropna())
    pages = set(master.landing_page.dropna())
    term_master = master.drop_duplicates("term_id").set_index("term_id")
    for name, frame in frames.items():
        if name == "course_master.csv" or not set(SCHEMAS[name]["columns"]).issubset(frame.columns):
            continue
        report = reports[name]
        if "course_id" in frame:
            _warn_rows(report, frame, ~frame.course_id.isin(courses), "masterにないcourse_id")
        if "term_id" in frame:
            _warn_rows(report, frame, ~frame.term_id.isin(terms), "masterにないterm_id")
            known = frame.term_id.isin(terms)
            if "course_id" in frame:
                mapped = frame.term_id.map(term_master.course_id)
                _warn_rows(report, frame, known & frame.course_id.ne(mapped), "term_idとcourse_idの不一致")
            starts = frame.term_id.map(term_master.recruitment_start)
            ends = frame.term_id.map(term_master.recruitment_end)
            active = known & frame.date.ge(starts) & frame.date.le(ends)
            if name == "applications_daily.csv":
                _warn_rows(report, frame, known & ~active & frame.date.notna(), "募集期間外の申込日")
        else:
            active = pd.Series(True, index=frame.index)
        if name == "ga4_daily.csv":
            _warn_rows(report, frame, ~frame.landingPage.isin(pages), "masterにないlandingPage")
            for left, right in (("engagedSessions", "sessions"), ("newUsers", "totalUsers"), ("keyEvents_application_submit", "keyEvents_form_start")):
                _warn_rows(report, frame, frame[left].gt(frame[right]), f"{left}>{right}")
        if name == "ads_daily.csv":
            _warn_rows(report, frame, ~pd.Series([str(c).startswith(str(t) + "_") for c, t in zip(frame.campaign_name, frame.term_id)], index=frame.index), "campaign_nameの先頭がterm_idと不一致")
            _warn_rows(report, frame, frame.clicks.gt(frame.impressions), "clicks>impressions")
        if name in ("ads_daily.csv", "applications_daily.csv"):
            frame["_active"] = active

    # GA4 key events are only compared while at least one term for the LP
    # recruits. Session traffic itself remains meaningful outside that period.
    if "ga4_daily.csv" in frames:
        ga = frames["ga4_daily.csv"]
        if set(SCHEMAS["ga4_daily.csv"]["columns"]).issubset(ga.columns):
            intervals = master[["landing_page", "recruitment_start", "recruitment_end"]].dropna()
            active = pd.Series(False, index=ga.index)
            for lp, start, end in intervals.itertuples(index=False, name=None):
                active |= ga.landingPage.eq(lp).fillna(False) & ga.date.ge(start).fillna(False) & ga.date.le(end).fillna(False)
            ga["_active"] = active.astype(bool)


def _missing_dates(frames: dict[str, pd.DataFrame], reports: dict[str, FileReport]) -> None:
    if "course_master.csv" not in frames:
        return
    master = frames["course_master.csv"]
    if not set(SCHEMAS["course_master.csv"]["columns"]).issubset(master.columns):
        return
    for name in ("ads_daily.csv", "applications_daily.csv"):
        if name not in frames:
            continue
        frame = frames[name]
        if not set(SCHEMAS[name]["columns"]).issubset(frame.columns) or frame.date.dropna().empty:
            continue
        last = frame.date.max()
        for row in master.itertuples(index=False):
            if pd.isna(row.recruitment_start) or pd.isna(row.recruitment_end):
                continue
            end = min(row.recruitment_end, last)
            if end < row.recruitment_start:
                continue
            subset = frame[frame.term_id.eq(row.term_id)]
            platforms = [None]
            if name == "ads_daily.csv":
                platforms += sorted(subset.platform.dropna().unique())
            for platform in platforms:
                part = subset[subset.platform.eq(platform)] if platform is not None else subset
                absent = pd.date_range(row.recruitment_start, end).difference(pd.DatetimeIndex(part.date.dropna()))
                for day in absent:
                    label = f"term_id={row.term_id}" + (f" platform={platform}" if platform is not None else "")
                    reports[name].warnings.append(f"日付欠け: {day.date()} {label}")
    if "ga4_daily.csv" in frames:
        ga = frames["ga4_daily.csv"]
        if set(SCHEMAS["ga4_daily.csv"]["columns"]).issubset(ga.columns) and not ga.date.dropna().empty:
            days = pd.date_range(ga.date.min(), ga.date.max())
            for lp in sorted(master.landing_page.dropna().unique()):
                present = pd.DatetimeIndex(ga.loc[ga.landingPage.eq(lp), "date"].dropna())
                for day in days.difference(present):
                    reports["ga4_daily.csv"].warnings.append(f"日付欠け: {day.date()} landingPage={lp}")


def _changes(frames: dict[str, pd.DataFrame], reports: dict[str, FileReport]) -> None:
    for name, frame in frames.items():
        schema = SCHEMAS[name]
        measures = schema["change"]
        if not measures or not set(schema["columns"]).issubset(frame.columns):
            continue
        # Any malformed numeric field makes this series/day unreliable.
        valid = frame.dropna(subset=["date", *schema["numbers"]]).copy()
        if "_active" in valid:
            valid = valid[valid["_active"]]
        if valid.empty:
            continue
        for keys, group in valid.groupby(list(schema["series"]), dropna=False):
            if not isinstance(keys, tuple):
                keys = (keys,)
            for measure in measures:
                # Duplicate rows must not become a fabricated sum.
                daily = group.groupby("date")[measure].agg(["sum", "count"])
                daily = daily[daily["count"] == 1]["sum"].sort_index()
                if daily.empty:
                    continue
                # Lay the series on a full calendar so each day's ±window
                # neighbours are fixed column offsets (NaN where no data).
                calendar = daily.reindex(pd.date_range(daily.index[0], daily.index[-1])).to_numpy(dtype=float)
                padded = np.pad(calendar, CHANGE_WINDOW_DAYS, constant_values=np.nan)
                offsets = range(-CHANGE_WINDOW_DAYS, CHANGE_WINDOW_DAYS + 1)
                windows = np.stack([padded[CHANGE_WINDOW_DAYS + k:CHANGE_WINDOW_DAYS + k + len(calendar)]
                                    for k in offsets if k != 0], axis=1)
                before = (~np.isnan(windows[:, :CHANGE_WINDOW_DAYS])).sum(axis=1)
                after = (~np.isnan(windows[:, CHANGE_WINDOW_DAYS:])).sum(axis=1)
                position = (daily.index - daily.index[0]).days
                for day, value, pos in zip(daily.index, daily.to_numpy(), position):
                    # A symmetric baseline avoids calling recruitment opening
                    # and closing days abrupt changes just because one side has
                    # no eligible observations.
                    if before[pos] < MIN_BASELINE_DAYS or after[pos] < MIN_BASELINE_DAYS:
                        continue
                    baseline = float(np.nanmedian(windows[pos]))
                    if baseline <= 0:
                        continue
                    if measure.startswith("keyEvents_") and abs(value - baseline) < MIN_KEY_EVENT_DELTA:
                        continue
                    if value >= baseline * CHANGE_RATIO or value * CHANGE_RATIO <= baseline:
                        label = " ".join(f"{col}={item}" for col, item in zip(schema["series"], keys))
                        reports[name].warnings.append(f"急変: {day.date()} {label} {measure}={value} 周辺中央値={baseline:g}")


def load_and_validate(directory: Path, settings_path: Path | None = None) -> tuple[dict[str, pd.DataFrame], list[FileReport]]:
    """Return typed DataFrames and reports, including checks across files."""
    frames: dict[str, pd.DataFrame] = {}
    reports: dict[str, FileReport] = {}
    for name in SCHEMAS:
        path = directory / name
        if not path.is_file():
            reports[name] = FileReport(name, 0, ["ファイルがありません"], [])
            continue
        try:
            with path.open(encoding="utf-8-sig", newline="") as source:
                reader = csv.reader(source)
                header = next(reader)
                malformed = sum(len(row) != len(header) for row in reader)
            if malformed:
                reports[name] = FileReport(name, 0, [f"列数がヘッダーと異なる行: {malformed}件"], [])
                continue
            raw = pd.read_csv(path, dtype="string", encoding="utf-8-sig", keep_default_na=False, index_col=False)
        except (OSError, UnicodeError, csv.Error, StopIteration, pd.errors.ParserError, pd.errors.EmptyDataError) as exc:
            reports[name] = FileReport(name, 0, [f"CSVを読めません: {type(exc).__name__}"], [])
            continue
        frames[name], reports[name] = _parse(name, raw)
    if settings_path is not None and "course_master.csv" in frames and not reports["course_master.csv"].errors:
        from master_settings import overlay_master
        try:
            frames["course_master.csv"] = overlay_master(frames["course_master.csv"], settings_path)
        except (OSError, sqlite3.DatabaseError, ValueError) as exc:
            reports["course_master.csv"].errors.append(f"管理設定を読めません: {exc}")
    _cross_checks(frames, reports)
    _missing_dates(frames, reports)
    _changes(frames, reports)
    return frames, list(reports.values())


def register_frames(connection: duckdb.DuckDBPyConnection, frames: dict[str, pd.DataFrame]) -> None:
    """Register validated frames for subsequent in-memory DuckDB queries."""
    for name, frame in frames.items():
        connection.register(name.removesuffix(".csv"), frame)


def row_counts(reports: list[FileReport]) -> pd.DataFrame:
    source = pd.DataFrame([{"ファイル": r.name, "件数": r.row_count} for r in reports])
    with closing(duckdb.connect(":memory:")) as connection:
        connection.register("source", source)
        return connection.execute('SELECT "ファイル", CAST(SUM("件数") AS BIGINT) AS "件数" FROM source GROUP BY "ファイル" ORDER BY "ファイル"').df()
