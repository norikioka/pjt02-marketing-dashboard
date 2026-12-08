"""O-2 tests: fixed focus rule, number verification, Bedrock call shape (no network)."""

import json

import pandas as pd

import pytest

from data import data_dir, load_and_validate
from insight import NONE_LABEL, build_facts, build_prompt, focus_channel, summarize, verify
from metrics import latest_data_date, progress_table


def facts_with(channels):
    return {"募集回": "D-2026A", "基準日": "2026-10-31", "目標申込数": 9000, "申込実数": 3840,
            "達成率_%": 42.7, "ペース比": 0.7, "着地予測": 6325,
            "チャネル別CVR①前週比": [{"チャネル": n, "直近7日セッション": s, "CVR①前週比": r, "判定": j}
                                  for n, s, r, j in channels],
            "判定ルールの定数": {"比較の日数": 7, "チャネル悪化": 0.7}}


def test_focus_none_when_nothing_declined():
    facts = facts_with([("Direct", 800, 0.5, "判定なし"), ("Referral", 900, 1.1, "通常")])
    assert focus_channel(facts) == NONE_LABEL


def test_focus_single_and_lowest_of_two():
    assert focus_channel(facts_with([("Direct", 800, 0.6, "悪化"), ("Referral", 900, 1.1, "通常")])) == "Direct"
    two = facts_with([("Direct", 800, 0.65, "悪化"), ("Paid Search", 900, 0.4, "悪化")])
    assert focus_channel(two) == "Paid Search"


def test_focus_exactly_threshold_is_not_declined():
    # The judgment comes from channel_decline_table (ratio < 0.7); 0.7 is 通常 there.
    assert focus_channel(facts_with([("Direct", 800, 0.7, "通常")])) == NONE_LABEL


GOOD = ("【注力すべきチャネル】\n該当なし：悪化と判定されたチャネルはありません。\n"
        "【特筆すべき数値の変化】\n- 申込実数は3,840件で目標9,000件の42.7%。\n- ペース比は0.70で赤。\n"
        "- 着地予測は６３２５件。\n【打ち手の候補】\n- 直近7日の動きを見て広告の配分を検討してはどうか。")


def test_verify_accepts_rounding_commas_fullwidth():
    facts = facts_with([("Direct", 800, 1.1, "通常")])
    check = verify(GOOD, facts, NONE_LABEL)
    assert check["unmatched_numbers"] == [] and check["focus_ok"]
    assert verify("達成率は43%", facts, NONE_LABEL)["unmatched_numbers"] == []


def test_verify_catches_invented_number_and_derived_value():
    facts = facts_with([("Direct", 800, 1.1, "通常")])
    assert verify(GOOD + "\n残り5,160件。", facts, NONE_LABEL)["unmatched_numbers"] == ["5,160"]
    assert verify("達成率は42.8%", facts, NONE_LABEL)["unmatched_numbers"] == ["42.8"]


def test_verify_detects_wrong_focus():
    facts = facts_with([("Direct", 800, 0.6, "悪化"), ("Referral", 900, 1.1, "通常")])
    assert not verify(GOOD, facts, "Direct")["focus_ok"]
    wrong = GOOD.replace("該当なし：悪化と判定されたチャネルはありません。", "Direct と Referral：下がっています。")
    assert not verify(wrong, facts, "Direct")["focus_ok"]
    right = GOOD.replace("該当なし：悪化と判定されたチャネルはありません。", "Direct：CVR①前週比が0.6です。")
    assert verify(right, facts, "Direct")["focus_ok"]
    assert not verify("見出しなし Direct", facts, "Direct")["focus_ok"]


class FakeClient:
    def __init__(self):
        self.calls = []

    def converse(self, **kwargs):
        self.calls.append(kwargs)
        return {"output": {"message": {"content": [{"text": GOOD}]}},
                "usage": {"inputTokens": 900, "outputTokens": 150}}


def test_summarize_uses_converse_with_temperature_zero():
    client = FakeClient()
    facts = facts_with([("Direct", 800, 1.1, "通常")])
    result = summarize(facts, "us.amazon.nova-micro-v1:0", client=client)
    call = client.calls[0]
    assert call["modelId"] == "us.amazon.nova-micro-v1:0"
    assert call["inferenceConfig"]["temperature"] == 0
    assert "該当なし" in call["messages"][0]["content"][0]["text"]
    assert (result["input_tokens"], result["output_tokens"], result["focus"]) == (900, 150, NONE_LABEL)
    assert result["latency_s"] >= 0


def test_prompt_contains_only_given_facts_json():
    facts = facts_with([("Direct", 800, 0.6, "悪化")])
    prompt = build_prompt(facts, "Direct")
    assert json.dumps(facts, ensure_ascii=False) in prompt and "「Direct」" in prompt


def test_build_facts_matches_progress_table_on_distributed_data():
    directory = data_dir()
    if not (directory / "course_master.csv").exists():
        pytest.skip("配布データがありません")
    frames, reports = load_and_validate(directory)
    as_of = latest_data_date(frames)
    facts = build_facts(frames, as_of, "D-2026A")
    row = progress_table(frames, as_of).set_index("募集回").loc["D-2026A"]
    json.dumps(facts, ensure_ascii=False)
    assert facts["申込実数"] == row["実数"]
    assert facts["達成率_%"] == round(row["達成率"] * 100, 1)
    assert facts["ペース比"] == round(row["ペース比"], 2)
    assert facts["ペース判定"] == row["判定"]
    assert facts["着地予測"] == round(row["着地予測"])


def test_verify_list_markers_dates_signs_and_ratio_floor():
    facts = facts_with([("Direct", 800, 1.1, "通常")]) | {"前回の同時点の達成率_%": 28.5}
    assert verify("- 1件目ではなく\n2. 基準日2026-10-31", facts, NONE_LABEL)["unmatched_numbers"] == ["1"]
    assert verify("約29%と28%", facts, NONE_LABEL)["unmatched_numbers"] == []
    # 0.7 may be written 0.70 / 0.7 but not rounded up to the integer 1.
    assert verify("比は1", facts, NONE_LABEL)["unmatched_numbers"] == ["1"]
    assert verify("差は-42.7", facts, NONE_LABEL)["unmatched_numbers"] == ["-42.7"]


def test_focus_section_ignores_channel_names_in_reason():
    facts = facts_with([("Direct", 800, 1.1, "通常"), ("Referral", 900, 1.0, "通常")])
    text = "【注力すべきチャネル】\n該当なし：Direct も Referral も悪化していません。\n【特筆すべき数値の変化】\n- なし"
    assert verify(text, facts, NONE_LABEL)["focus_ok"]


def test_build_facts_previous_comparison_same_elapsed_share():
    directory = data_dir()
    if not (directory / "course_master.csv").exists():
        pytest.skip("配布データがありません")
    from metrics import previous_comparison
    frames, _ = load_and_validate(directory)
    as_of = frames["course_master.csv"].set_index("term_id").loc["A-2026A"].recruitment_start + pd.Timedelta(days=18)
    facts = build_facts(frames, as_of, "A-2026A")
    table = previous_comparison(frames, "A-2026A", as_of)
    share = table[table["募集回"].eq("A-2026A")]["経過割合"].iloc[-1]
    prior = table[table["募集回"].eq("A-2026S") & table["経過割合"].le(share + 1e-12)].iloc[-1]
    assert facts["前回比較"]["前回の同時点の累積件数"] == prior["累積件数"]
    assert facts["前回比較"]["前回の同時点の達成率_%"] == round(prior["達成率"] * 100, 1)


def test_eval_script_refuses_output_inside_repository():
    import subprocess
    import sys
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    done = subprocess.run([sys.executable, str(root / "scripts" / "eval_o2.py"), "--out", str(root / "x.jsonl")],
                          capture_output=True, text=True)
    assert done.returncode != 0 and "outside the repository" in done.stderr
    assert not (root / "x.jsonl").exists()
