"""Load the four source CSVs and report import quality without changing them."""

from dataclasses import dataclass
from pathlib import Path
import csv
import os

import duckdb
import pandas as pd


DEFAULT_DATA_DIR = Path(__file__).resolve().parent / "../last/pjt02_data/pjt02_dummy_data"

SCHEMAS = {
    "ga4_daily.csv": {
        "columns": ("date", "landingPage", "sessionDefaultChannelGroup", "sessions", "totalUsers", "newUsers", "engagedSessions", "keyEvents_form_start", "keyEvents_application_submit"),
        "dates": ("date",),
        "numbers": ("sessions", "totalUsers", "newUsers", "engagedSessions", "keyEvents_form_start", "keyEvents_application_submit"),
        "key": ("date", "landingPage", "sessionDefaultChannelGroup"),
        "change": "sessions",
    },
    "ads_daily.csv": {
        "columns": ("date", "platform", "campaign_name", "course_id", "term_id", "impressions", "clicks", "cost_jpy", "platform_conversions"),
        "dates": ("date",),
        "numbers": ("impressions", "clicks", "cost_jpy", "platform_conversions"),
        "key": ("date", "platform", "campaign_name"),
        "change": "cost_jpy",
    },
    "applications_daily.csv": {
        "columns": ("date", "course_id", "term_id", "applications"),
        "dates": ("date",),
        "numbers": ("applications",),
        "key": ("date", "term_id"),
        "change": "applications",
    },
    "course_master.csv": {
        "columns": ("course_id", "course_name", "landing_page", "term_id", "term_name", "recruitment_start", "recruitment_end", "course_start", "target_applications", "ad_budget_jpy"),
        "dates": ("recruitment_start", "recruitment_end", "course_start"),
        "numbers": ("target_applications", "ad_budget_jpy"),
        "key": ("term_id",),
        "change": None,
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


def load_and_validate(directory: Path) -> list[FileReport]:
    reports = []
    for name, schema in SCHEMAS.items():
        path = directory / name
        if not path.is_file():
            reports.append(FileReport(name, 0, ["ファイルがありません"], []))
            continue
        try:
            with path.open(encoding="utf-8-sig", newline="") as source:
                reader = csv.reader(source)
                header = next(reader)
                malformed = sum(len(row) != len(header) for row in reader)
            if malformed:
                reports.append(FileReport(name, 0, [f"列数がヘッダーと異なる行: {malformed}件"], []))
                continue
            frame = pd.read_csv(path, dtype="string", encoding="utf-8-sig", keep_default_na=False, index_col=False)
        except (OSError, UnicodeError, csv.Error, StopIteration, pd.errors.ParserError, pd.errors.EmptyDataError) as exc:
            reports.append(FileReport(name, 0, [f"CSVを読めません: {type(exc).__name__}"], []))
            continue
        reports.append(validate_frame(name, frame))
    return reports


def validate_frame(name: str, frame: pd.DataFrame) -> FileReport:
    schema = SCHEMAS[name]
    errors: list[str] = []
    warnings: list[str] = []
    required = set(schema["columns"])
    missing_columns = sorted(required - set(frame.columns))
    extra_columns = sorted(set(frame.columns) - required)
    if missing_columns:
        errors.append("必須列の欠落: " + ", ".join(missing_columns))
    if extra_columns:
        warnings.append("未定義列: " + ", ".join(extra_columns))
    if missing_columns:
        return FileReport(name, len(frame), errors, warnings)

    for column in schema["columns"]:
        empty = frame[column].isna() | frame[column].str.strip().eq("")
        count = int(empty.sum())
        if count:
            errors.append(f"{column}: 空欄 {count}件")

    for column in schema["dates"]:
        fmt = "%Y%m%d" if name == "ga4_daily.csv" else "%Y-%m-%d"
        values = frame[column].fillna("")
        expected_length = 8 if name == "ga4_daily.csv" else 10
        parsed = pd.to_datetime(values, format=fmt, errors="coerce", exact=True)
        invalid = parsed.isna() | values.str.len().ne(expected_length)
        if int(invalid.sum()):
            errors.append(f"{column}: 日付形式不正 {int(invalid.sum())}件（{fmt}）")

    numeric = {}
    for column in schema["numbers"]:
        values = frame[column].fillna("")
        invalid = ~values.str.fullmatch(r"[0-9]+")
        if int(invalid.sum()):
            errors.append(f"{column}: 非負整数でない値 {int(invalid.sum())}件")
        numeric[column] = pd.to_numeric(values.where(~invalid), errors="coerce")

    duplicated = int(frame.duplicated(list(schema["key"]), keep=False).sum())
    if duplicated:
        errors.append(f"キー重複: {duplicated}行")

    # A simple signal: daily total at least 3x or at most 1/3 of
    # the previous positive day. A current zero is a drop, not a baseline.
    change_column = schema["change"]
    if change_column and not any("日付形式不正" in e for e in errors):
        daily = pd.DataFrame({"date": pd.to_datetime(frame["date"], format="%Y%m%d" if name == "ga4_daily.csv" else "%Y-%m-%d"), "value": numeric[change_column]})
        daily = daily.groupby("date", as_index=False)["value"].sum().sort_values("date")
        previous = daily["value"].where(daily["value"] > 0).ffill().shift(1)
        jumps = ((daily["value"] >= previous * 3) | (daily["value"] * 3 <= previous)) & previous.notna()
        if int(jumps.sum()):
            warnings.append(f"日次合計の急変: {int(jumps.sum())}日（前回の正の日の3倍以上／3分の1以下）")

    return FileReport(name, len(frame), errors, warnings)


def row_counts(reports: list[FileReport]) -> pd.DataFrame:
    """Use DuckDB for the import summary (no persistent database or CSV copy)."""
    source = pd.DataFrame([{"ファイル": r.name, "件数": r.row_count} for r in reports])
    with duckdb.connect(":memory:") as connection:
        return connection.execute('SELECT "ファイル", CAST(SUM("件数") AS BIGINT) AS "件数" FROM source GROUP BY "ファイル" ORDER BY "ファイル"').df()
