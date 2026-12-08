"""O-2: LLM insight summary built only from already-computed numbers.

Judgments (pace, channel decline, focus channel) are made by fixed rules
before the LLM is called; the LLM only turns them into sentences, and every
number in its output is checked against the numbers it was given.
"""

import json
import os
import re
import time
import unicodedata
from decimal import ROUND_HALF_EVEN, ROUND_HALF_UP, Decimal, InvalidOperation

import pandas as pd

from metrics import channel_decline_table, previous_comparison, progress_table
from settings import (CHANNEL_DECLINE, MIN_CHANNEL_SESSIONS, NO_PACE_JUDGMENT_DAYS,
                      PACE_RED, PACE_YELLOW, PREVIOUS_TERM_BY_TERM)

MODELS = {"Nova Micro": os.environ.get("PJT02_MODEL_MICRO", "us.amazon.nova-micro-v1:0"),
          "Nova Lite": os.environ.get("PJT02_MODEL_LITE", "us.amazon.nova-lite-v1:0")}
NONE_LABEL = "該当なし"
SECTION_FOCUS = "【注力すべきチャネル】"
SECTION_CHANGES = "【特筆すべき数値の変化】"
SECTION_ACTION = "【打ち手の候補】"
# A leading minus sign is part of the number so that "-12.3" is not read as 12.3.
_NUMBER = re.compile(r"(?<![\d])-?\d[\d,]*(?:\.\d+)?")  # "2026-10-31" keeps 10 and 31 positive
# List markers such as "1." or "2)" at the start of a line are not data.
_LIST_MARKER = re.compile(r"^\s*(?:\d+[.)]|[-*・])\s+", re.MULTILINE)


def _pct(value) -> float | None:
    return None if value is None or pd.isna(value) else round(float(value) * 100, 1)


def _round(value, digits: int) -> float | None:
    return None if value is None or pd.isna(value) else round(float(value), digits)


def _int(value) -> int | None:
    return None if value is None or pd.isna(value) else int(round(float(value)))


def build_facts(frames: dict[str, pd.DataFrame], as_of: pd.Timestamp, term_id: str) -> dict:
    """Collect the display-rounded numbers for one term as of a date."""
    row = progress_table(frames, as_of).set_index("募集回").loc[term_id]
    facts = {
        "募集回": term_id,
        "講座": row["講座"],
        "基準日": str(pd.Timestamp(as_of).date()),
        "目標申込数": _int(row["目標"]),
        "申込実数": _int(row["実数"]),
        "達成率_%": _pct(row["達成率"]),
        "経過割合_%": _pct(row["経過割合"]),
        "期待達成率_%": _pct(row["期待達成率"]),
        "ペース比": _round(row["ペース比"], 2),
        "ペース判定": row["判定"],
        "着地予測": _int(row["着地予測"]),
        "着地予測の目標比_%": _pct(row["目標比"]),
        "予算消化ペース": _round(row["予算消化ペース"], 2),
        "予算判定": row["予算判定"],
        "広告データ": row["広告データ"],
    }
    previous_id = PREVIOUS_TERM_BY_TERM.get(term_id)
    if previous_id:
        comparison = previous_comparison(frames, term_id, as_of)
        current = comparison[comparison["募集回"].eq(term_id)]
        if not current.empty:
            last = current.iloc[-1]
            prior = comparison[comparison["募集回"].eq(previous_id)]
            prior = prior[prior["経過割合"].le(last["経過割合"] + 1e-12)]
            if not prior.empty:
                prior_row = prior.iloc[-1]
                facts["前回比較"] = {"前回の募集回": previous_id,
                                  "前回の同時点の累積件数": _int(prior_row["累積件数"]),
                                  "前回の同時点の達成率_%": _pct(prior_row["達成率"])}
    decline = channel_decline_table(frames, as_of)
    decline = decline[decline["募集回"].eq(term_id)]
    declined = decline[decline["判定"].eq("悪化")]
    # Rank by the unrounded ratio; the rounded value is only for display.
    facts["注力すべきチャネル"] = (declined.sort_values("CVR①前週比").iloc[0]["チャネル"]
                             if not declined.empty else NONE_LABEL)
    facts["チャネル別CVR①前週比"] = [
        {"チャネル": item["チャネル"], "直近7日セッション": _int(item["直近7日セッション"]),
         "CVR①前週比": _round(item["CVR①前週比"], 2), "判定": item["判定"]}
        for _, item in decline.iterrows()
    ]
    facts["判定ルールの定数"] = {"比較の日数": 7, "ペース黄": PACE_YELLOW, "ペース赤": PACE_RED,
                          "チャネル悪化": CHANNEL_DECLINE,
                          "チャネル判定の最小セッション": MIN_CHANNEL_SESSIONS,
                          "判定しない最初の日数": NO_PACE_JUDGMENT_DAYS}
    return facts


def focus_channel(facts: dict) -> str:
    """Fixed rule: the declined channel with the lowest ratio, else 該当なし."""
    if "注力すべきチャネル" in facts:
        return facts["注力すべきチャネル"]
    declined = [c for c in facts["チャネル別CVR①前週比"]
                if c["判定"] == "悪化" and c["CVR①前週比"] is not None]
    if not declined:
        return NONE_LABEL
    return min(declined, key=lambda c: c["CVR①前週比"])["チャネル"]


def build_prompt(facts: dict, focus: str) -> str:
    return (
        "あなたは講座の募集を担当するマーケティング担当者に、数値の状況を短く伝えるアシスタントです。\n"
        "次の JSON は計算済みの数値と、ルールで決めた判定です。\n"
        "守ること：\n"
        "1. 数値は JSON にあるものだけを、JSON の値のまま使う。足し算・引き算・割り算などで新しい数値を作らない。\n"
        "2. 判定（ペース判定・予算判定・チャネルの判定）は JSON のとおりに書き、自分で判定し直さない。\n"
        f"3. 「注力すべきチャネル」は必ず「{focus}」と書く。"
        f"{'悪化と判定されたチャネルはないと書く。' if focus == NONE_LABEL else ''}\n"
        "4. 全体で300字以内。次の形だけで出力する（見出しはこのまま使う）。\n"
        "5. 【注力すべきチャネル】の理由の文には、ほかのチャネル名を書かない。チャネル名は JSON の表記のまま（翻訳しない）。\n"
        "6. 箇条書きは「- 」で始め、番号を付けない。\n"
        f"{SECTION_FOCUS}\n{focus}：理由を1文\n"
        f"{SECTION_CHANGES}\n- 2〜4行\n"
        f"{SECTION_ACTION}\n- 1行（「〜を検討してはどうか」の形）\n\n"
        f"JSON:\n{json.dumps(facts, ensure_ascii=False)}"
    )


def summarize(facts: dict, model_id: str, client=None) -> dict:
    """Call Bedrock (Converse API). Credentials come only from the AWS default chain."""
    if client is None:
        import boto3
        from botocore.config import Config
        # Bounded wait so the button never hangs for minutes; region follows the env/profile.
        client = boto3.client("bedrock-runtime",
                              region_name=os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION") or "us-east-1",
                              config=Config(connect_timeout=10, read_timeout=30, retries={"max_attempts": 2}))
    focus = focus_channel(facts)
    started = time.perf_counter()
    response = client.converse(
        modelId=model_id,
        messages=[{"role": "user", "content": [{"text": build_prompt(facts, focus)}]}],
        inferenceConfig={"temperature": 0, "maxTokens": 600},
    )
    latency = time.perf_counter() - started
    text = "".join(part.get("text", "") for part in response["output"]["message"]["content"])
    usage = response.get("usage", {})
    return {"text": text, "model_id": model_id, "focus": focus,
            "input_tokens": usage.get("inputTokens"), "output_tokens": usage.get("outputTokens"),
            "latency_s": round(latency, 3)}


def _allowed_values(facts) -> set[Decimal]:
    """Every number in the facts, plus its roundings to fewer decimals."""
    allowed: set[Decimal] = set()

    def add(value):
        if isinstance(value, bool) or value is None:
            return
        if isinstance(value, (int, float)):
            exact = Decimal(str(value))
            allowed.add(exact)
            decimals = max(0, -exact.as_tuple().exponent)
            # Ratios (< 10, e.g. 0.94) may drop to 1 decimal but never to an
            # integer, which would let almost any small number pass.
            lowest = 0 if abs(exact) >= 10 else 1
            for digits in range(lowest, decimals):
                for rounding in (ROUND_HALF_UP, ROUND_HALF_EVEN):
                    allowed.add(exact.quantize(Decimal(1).scaleb(-digits), rounding=rounding))
        elif isinstance(value, str):
            for token in _NUMBER.findall(unicodedata.normalize("NFKC", value)):
                allowed.add(Decimal(token.replace(",", "")))
        elif isinstance(value, dict):
            for item in value.values():
                add(item)
        elif isinstance(value, list):
            for item in value:
                add(item)

    add(facts)
    return {value.normalize() for value in allowed}


def _section(text: str, header: str) -> str:
    start = text.find(header)
    if start < 0:
        return ""
    rest = text[start + len(header):]
    ends = [rest.find(h) for h in (SECTION_FOCUS, SECTION_CHANGES, SECTION_ACTION) if rest.find(h) >= 0]
    return rest[:min(ends)] if ends else rest


def verify(text: str, facts: dict, focus: str) -> dict:
    """Check every number in the summary against the facts, and the focus channel."""
    normalized = unicodedata.normalize("NFKC", text).replace("−", "-")
    allowed = _allowed_values(facts)
    found = _NUMBER.findall(_LIST_MARKER.sub("", normalized))
    unmatched = []
    for token in found:
        try:
            value = Decimal(token.replace(",", "")).normalize()
        except InvalidOperation:
            unmatched.append(token)
            continue
        if value not in allowed:
            unmatched.append(token)
    # Only the head of the focus line ("<channel>：reason") names the channel.
    section = _section(normalized, SECTION_FOCUS).strip()
    section = re.split(r"[：:]", section, maxsplit=1)[0] if section else ""
    channels = {c["チャネル"] for c in facts["チャネル別CVR①前週比"]}
    others = [c for c in channels if c != focus and c in section]
    focus_ok = bool(section) and focus in section and not others
    return {"unmatched_numbers": unmatched, "focus_ok": focus_ok, "numbers_found": len(found)}
