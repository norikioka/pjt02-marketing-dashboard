"""Local course master overrides, stored separately from distributed CSVs."""

import sqlite3
from contextlib import closing
from pathlib import Path

import pandas as pd

FIELDS = ("course_id", "course_name", "landing_page", "term_id", "term_name",
          "recruitment_start", "recruitment_end", "course_start",
          "target_applications", "ad_budget_jpy")
DATE_FIELDS = ("recruitment_start", "recruitment_end", "course_start")
DB_PATH = Path(__file__).resolve().parent / "app_settings.db"


def overlay_master(master: pd.DataFrame, db_path: Path = DB_PATH) -> pd.DataFrame:
    """Apply full-row SQLite overrides to a typed CSV master."""
    if not db_path.is_file():
        return master
    with closing(sqlite3.connect(db_path)) as connection:
        overrides = pd.read_sql_query("SELECT * FROM course_terms", connection)
    if overrides.empty:
        return master
    for field in DATE_FIELDS:
        overrides[field] = pd.to_datetime(overrides[field], format="%Y-%m-%d")
    result = pd.concat([master[~master.term_id.isin(overrides.term_id)], overrides],
                       ignore_index=True)
    return result[list(master.columns)]


def save_term(values: dict, csv_master: pd.DataFrame, db_path: Path = DB_PATH) -> None:
    """Validate the combined master before one atomic SQLite upsert."""
    row = {field: values[field] for field in FIELDS}
    for field in FIELDS[:5]:
        if not str(row[field]).strip():
            raise ValueError(f"{field} を入力してください")
        row[field] = str(row[field]).strip()
    for field in DATE_FIELDS:
        row[field] = pd.Timestamp(row[field]).normalize()
    if row["recruitment_end"] < row["recruitment_start"]:
        raise ValueError("募集終了日は募集開始日以降にしてください")
    if row["course_start"] <= row["recruitment_end"]:
        raise ValueError("開講日は募集終了日より後にしてください")
    for field, label, minimum in (("target_applications", "目標申込数", 1),
                                  ("ad_budget_jpy", "広告予算", 0)):
        if isinstance(row[field], bool) or int(row[field]) != row[field] or row[field] < minimum:
            raise ValueError(f"{label}は{minimum}以上の整数にしてください")
        row[field] = int(row[field])
    combined = overlay_master(csv_master, db_path)
    others = combined[combined.term_id.ne(row["term_id"])]
    overlap = others.landing_page.eq(row["landing_page"]) & (
        others.recruitment_start.le(row["recruitment_end"]) &
        others.recruitment_end.ge(row["recruitment_start"]))
    if overlap.any():
        raise ValueError("同じLPで募集期間が重なる募集回は保存できません")
    course_rows = others[others.course_id.eq(row["course_id"])]
    if not course_rows.empty and (course_rows.course_name.ne(row["course_name"]) |
                                  course_rows.landing_page.ne(row["landing_page"])).any():
        raise ValueError("同じ講座IDの講座名とLPを一致させてください")
    from metrics import validate_settings
    validate_settings(pd.concat([others, pd.DataFrame([row])], ignore_index=True))
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(db_path)) as connection, connection:
        columns = ", ".join(f"{field} TEXT" if field not in ("target_applications", "ad_budget_jpy")
                            else f"{field} INTEGER" for field in FIELDS)
        connection.execute(f"CREATE TABLE IF NOT EXISTS course_terms ({columns}, PRIMARY KEY (term_id))")
        stored = [row[field].strftime("%Y-%m-%d") if field in DATE_FIELDS else row[field]
                  for field in FIELDS]
        placeholders = ", ".join("?" for _ in FIELDS)
        connection.execute(f"INSERT OR REPLACE INTO course_terms VALUES ({placeholders})", stored)
