"""Evaluate O-2 summaries on the fixed input set (docs/要件定義_案.md, O-2 section).

Usage:
  uv run python scripts/eval_o2.py --dry-run
  AWS_PROFILE=... uv run python scripts/eval_o2.py --out /path/outside/repo/o2.jsonl
"""

import argparse
import json
import sys
from math import ceil
from pathlib import Path
from statistics import mean

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from data import data_dir, load_and_validate  # noqa: E402
from insight import MODELS, build_facts, focus_channel, summarize, verify  # noqa: E402
from master_settings import DB_PATH  # noqa: E402
from metrics import channel_decline_table, latest_data_date  # noqa: E402

TERMS = ("A-2026A", "B-2026A", "C-2026", "D-2026A", "E-2027S")
SHARES = (0.25, 0.5, 0.75)
# USD per 1M tokens (input, output), us-east-1 on-demand. Source: AWS Price List API.
# None = not yet verified; cost is then reported as 未確認 rather than guessed.
PRICES = {"Nova Lite": (0.06, 0.24), "Nova Micro": (0.035, 0.14)}  # verified 2026-12-07 (Lite) and 2026-12-08 (Micro)


def eval_inputs(frames):
    """(term, share, as_of) using the same as_of rule as backtest_forecast."""
    master = frames["course_master.csv"].set_index("term_id")
    last = latest_data_date(frames)
    items = []
    for term_id in TERMS:
        term = master.loc[term_id]
        duration = (term.recruitment_end - term.recruitment_start).days + 1
        for share in SHARES:
            as_of = term.recruitment_start + pd.Timedelta(days=ceil(duration * share) - 1)
            if as_of <= last:
                items.append((term_id, share, as_of))
    return items


def supplement_inputs(frames):
    """Every (term, day) where the fixed rule flags a declined channel."""
    master = frames["course_master.csv"]
    items = []
    for day in pd.date_range(master.recruitment_start.min(), latest_data_date(frames)):
        table = channel_decline_table(frames, day)
        for term_id in sorted(set(table.loc[table["判定"].eq("悪化"), "募集回"])):
            items.append((term_id, None, day))
    return items


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--models", nargs="+", default=list(MODELS), choices=list(MODELS))
    parser.add_argument("--out", type=Path)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--set", choices=("fixed", "supplement"), default="fixed",
                        help="fixed = the pre-registered 25/50/75%% inputs; supplement = days with a declined channel")
    args = parser.parse_args()
    if not args.dry_run and args.out is None:
        parser.error("--out is required unless --dry-run")
    if args.out and Path(__file__).resolve().parents[1] in args.out.resolve().parents:
        parser.error("--out must be outside the repository (results are derived from course data)")

    frames, reports = load_and_validate(data_dir(), DB_PATH)
    if any(report.errors for report in reports):
        raise SystemExit("データの取り込みにエラーがあります")
    source = eval_inputs(frames) if args.set == "fixed" else supplement_inputs(frames)
    inputs = [(t, s, a, build_facts(frames, a, t)) for t, s, a in source]
    if args.dry_run:
        for term_id, share, as_of, facts in inputs:
            size = len(json.dumps(facts, ensure_ascii=False))
            label = f"{share:.0%}" if share is not None else "-"
            print(f"{term_id} {label} {as_of.date()} focus={focus_channel(facts)} facts_chars={size}")
        print(f"inputs={len(inputs)}")
        return

    results = {name: [] for name in args.models}
    # "x": never append to (or overwrite) an earlier run's results.
    with args.out.open("x", encoding="utf-8") as out:
        for name in args.models:
            for term_id, share, as_of, facts in inputs:
                base = {"set": args.set, "model": name, "term": term_id, "share": share,
                        "as_of": str(as_of.date())}
                try:
                    result = summarize(facts, MODELS[name])
                except Exception as exc:  # record and continue; failures count as not passing
                    record = {**base, "error": type(exc).__name__}
                else:
                    check = verify(result["text"], facts, result["focus"])
                    record = {**base, **result, **check}
                out.write(json.dumps(record, ensure_ascii=False) + "\n")
                results[name].append(record)
                print(f"{name} {term_id} {as_of.date()} {record.get('error') or ''}"
                      f"unmatched={record.get('unmatched_numbers')} focus_ok={record.get('focus_ok')}", flush=True)
    print("\nmodel | n | 失敗 | 数値すべて一致 | 注力チャネル一致 | 入力tok | 出力tok | 費用USD | 平均秒")
    for name, rows in results.items():
        if not rows:
            continue
        ok = [r for r in rows if "error" not in r]
        clean = sum(not r["unmatched_numbers"] for r in ok) / len(rows)
        focus = sum(r["focus_ok"] for r in ok) / len(rows)
        tokens_in = sum(r["input_tokens"] or 0 for r in ok)
        tokens_out = sum(r["output_tokens"] or 0 for r in ok)
        price = PRICES.get(name)
        cost = f"{(tokens_in * price[0] + tokens_out * price[1]) / 1e6:.5f}" if price else "未確認"
        latency = f"{mean(r['latency_s'] for r in ok):.2f}" if ok else "-"
        print(f"{name} | {len(rows)} | {len(rows) - len(ok)} | {clean:.0%} | {focus:.0%} | "
              f"{tokens_in} | {tokens_out} | {cost} | {latency}")


if __name__ == "__main__":
    main()
