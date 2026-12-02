"""Generate reproducible 50-course, one-year CSVs outside this repository."""

import argparse
import csv
import math
import random
from datetime import date, timedelta
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT = (REPO / "../last/pjt02_synthetic_10x").resolve()
YEAR_START = date(2026, 1, 1)
YEAR_END = date(2026, 12, 31)


def write_csv(path: Path, columns: list[str], rows: list[dict]) -> None:
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)


def generate(output: Path) -> None:
    output = output.expanduser().resolve()
    if output == REPO or REPO in output.parents:
        raise ValueError("出力先にはリポジトリ外のディレクトリを指定してください")
    output.mkdir(parents=True, exist_ok=True)
    rng = random.Random(20261128)
    master, ga, ads, applications = [], [], [], []
    channels = ("Organic Search", "Paid Search", "Organic Social", "Paid Social",
                "Direct", "Referral", "Unassigned")
    platforms = ("Google広告", "Meta広告", "X広告")
    for number in range(50):
        course_id = "A" if number == 0 else "B" if number == 1 else f"C{number + 1:03d}"
        lp = f"/synthetic/{course_id.lower()}/"
        starts = ((date(2026, 2, 1), "S"), (date(2026, 8, 1), "A")) if number < 2 else (
            (date(2026, 3, 1) + timedelta(days=number % 120), "A"),)
        terms = []
        for start, suffix in starts:
            end = start + timedelta(days=89)
            term_id = f"{course_id}-2026{suffix}"
            terms.append((start, end, term_id))
            master.append(dict(course_id=course_id, course_name=f"合成講座{number + 1:02d}",
                               landing_page=lp, term_id=term_id, term_name=f"2026{suffix}",
                               recruitment_start=start.isoformat(), recruitment_end=end.isoformat(),
                               course_start=(end + timedelta(days=7)).isoformat(),
                               target_applications=rng.randint(300, 1200),
                               ad_budget_jpy=rng.randint(500000, 3000000)))
            for offset in range(90):
                day = start + timedelta(days=offset)
                wave = 1 + .35 * math.sin(math.pi * offset / 89) + .08 * math.sin(2 * math.pi * offset / 7)
                applications_count = max(0, round(12 * wave + rng.uniform(-1, 1)))
                applications.append(dict(date=day.isoformat(), course_id=course_id,
                                         term_id=term_id, applications=applications_count))
                for platform in platforms:
                    clicks = max(1, round(70 * wave + rng.uniform(-3, 3)))
                    ads.append(dict(date=day.isoformat(), platform=platform,
                                    campaign_name=f"{term_id}_{platform}", course_id=course_id,
                                    term_id=term_id, impressions=clicks * 15,
                                    clicks=clicks, cost_jpy=clicks * 100,
                                    platform_conversions=max(0, round(clicks * .08 + rng.uniform(-1, 1)))))
        for offset in range((YEAR_END - YEAR_START).days + 1):
            day = YEAR_START + timedelta(days=offset)
            active = any(start <= day <= end for start, end, _ in terms)
            for channel_index, channel in enumerate(channels):
                weekly = .08 * math.sin(2 * math.pi * offset / 7)
                term_wave = max((math.sin(math.pi * (day - start).days / 89)
                                 for start, end, _ in terms if start <= day <= end), default=0)
                sessions = max(1, round((95 + 12 * channel_index) *
                                        (1 + weekly + .35 * term_wave) + rng.uniform(-3, 3)))
                forms = max(0, round(sessions * .12 + rng.uniform(-1, 1))) if active else 0
                submits = max(0, round(forms * .65 + rng.uniform(-1, 1))) if active else 0
                users = round(sessions * .8)
                ga.append(dict(date=day.strftime("%Y%m%d"), landingPage=lp,
                               sessionDefaultChannelGroup=channel, sessions=sessions,
                               totalUsers=users, newUsers=round(users * .7),
                               engagedSessions=round(sessions * .6),
                               keyEvents_form_start=forms,
                               keyEvents_application_submit=submits))
    write_csv(output / "course_master.csv", ["course_id", "course_name", "landing_page", "term_id",
                                             "term_name", "recruitment_start", "recruitment_end",
                                             "course_start", "target_applications", "ad_budget_jpy"], master)
    write_csv(output / "ga4_daily.csv", ["date", "landingPage", "sessionDefaultChannelGroup",
                                         "sessions", "totalUsers", "newUsers", "engagedSessions",
                                         "keyEvents_form_start", "keyEvents_application_submit"], ga)
    write_csv(output / "ads_daily.csv", ["date", "platform", "campaign_name", "course_id", "term_id",
                                        "impressions", "clicks", "cost_jpy", "platform_conversions"], ads)
    write_csv(output / "applications_daily.csv", ["date", "course_id", "term_id", "applications"],
              applications)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", nargs="?", type=Path, default=DEFAULT_OUTPUT)
    generate(parser.parse_args().output)
