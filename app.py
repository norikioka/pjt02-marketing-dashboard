"""PJT02 local marketing dashboard."""

from pathlib import Path
from contextlib import contextmanager
import json
import logging

import pandas as pd
import streamlit as st

from data import data_dir, load_and_validate, row_counts
from master_settings import DB_PATH, save_term
from metrics import (channel_decline_table, channel_timeseries, cpa_by_week, funnel_table,
                     latest_data_date, previous_comparison, progress_table)
from settings import PREVIOUS_TERM_BY_TERM
from insight import MODELS, build_facts, focus_channel, summarize, verify

st.set_page_config(page_title="PJT02 マーケ数値管理", layout="wide")
st.title("PJT02 マーケ数値管理")


@contextmanager
def safe_tab(tab, label):
    with tab:
        try:
            yield
        except Exception as exc:
            logging.exception("%sを表示できません", label)
            st.error(f"{label}を表示できません: {exc}")
            st.exception(exc)


@st.cache_data
def read_data(directory: str):
    return load_and_validate(Path(directory), DB_PATH)


frames, reports = read_data(str(data_dir()))
tabs = st.tabs(["チャネル別時系列", "ファネル", "目標進捗", "前回比較", "チャネル悪化", "取り込み状況", "管理画面", "AI要約"])
with safe_tab(tabs[5], "取り込み状況"):
    if st.button("データを再読み込み"):
        read_data.clear()
        st.rerun()
    st.dataframe(row_counts(reports), hide_index=True, width="stretch", placeholder="—")
    for report in reports:
        st.subheader(report.name)
        for issue in report.errors:
            st.error(issue)
        if not report.errors:
            st.success("列・値・日付・重複の検証を通過")
        if report.warnings:
            st.warning(f"警告 {len(report.warnings):,}件（先頭50件を表示）")
            st.dataframe(pd.DataFrame({"警告": report.warnings[:50]}), hide_index=True,
                         width="stretch", placeholder="—")
    warnings = pd.DataFrame([{"ファイル": report.name, "警告": warning}
                             for report in reports for warning in report.warnings])
    if not warnings.empty:
        st.download_button("警告全件をCSVでダウンロード",
                           warnings.to_csv(index=False).encode("utf-8-sig"),
                           file_name="import_warnings.csv", mime="text/csv")

if any(report.errors for report in reports):
    st.error("データのエラーを修正するとダッシュボードを表示できます。")
    st.stop()

master = frames["course_master.csv"]
as_of = latest_data_date(frames)
st.caption(f"基準日: データ最終日 {as_of.date()}")

with safe_tab(tabs[0], "チャネル別時系列"):
    course = st.selectbox("講座（LP）", master.course_name.unique())
    terms = master[master.course_name.eq(course)]
    term_id = st.selectbox("募集回", terms.term_id.tolist())
    term = master[master.term_id.eq(term_id)].iloc[0]
    ga = frames["ga4_daily.csv"]
    channels = sorted(ga.loc[ga.landingPage.eq(term.landing_page),
                             "sessionDefaultChannelGroup"].unique())
    chosen = st.multiselect("チャネル", channels, default=channels)
    minimum, maximum = ga.date.min().date(), as_of.date()
    period = st.date_input("期間", (max(minimum, term.recruitment_start.date()),
                                    min(maximum, term.recruitment_end.date())),
                           min_value=minimum, max_value=maximum)
    frequency = st.radio("集計単位", ["日次", "週次"], horizontal=True)
    if len(period) == 2 and chosen:
        series = channel_timeseries(frames, term, chosen, pd.Timestamp(period[0]),
                                    pd.Timestamp(period[1]), frequency)
        for measure in ("LP到達", "CVR①", "CVR②"):
            st.subheader(measure)
            st.line_chart(series.pivot(index="日付", columns="チャネル", values=measure))
        shown = series.copy()
        shown["日付"] = shown["日付"].dt.date
        for col in ("CVR①", "CVR②"):
            shown[col] = shown[col].map(lambda v: f"{v:.2%}" if pd.notna(v) else "—")
        for col in ("LP到達", "募集期間内セッション数"):
            shown[col] = shown[col].map(lambda v: f"{v:,.0f}" if pd.notna(v) else "—")
        st.dataframe(shown, hide_index=True, width="stretch", placeholder="—")
    st.subheader("広告CPA（週次）")
    cpa = cpa_by_week(frames, term, as_of)
    cpa = cpa[cpa["区分"].isin(chosen)]
    if len(period) == 2:
        week_start = pd.Timestamp(period[0]).to_period("W-SUN").start_time
        week_end = pd.Timestamp(period[1]).to_period("W-SUN").start_time
        cpa = cpa[cpa["週"].between(week_start, week_end)]
    cpa = cpa.copy()
    if not cpa.empty:
        cpa["週"] = cpa["週"].dt.date
        for col in ("推定CPA", "媒体CPA（参考）"):
            cpa[col] = cpa[col].map(lambda v: f"{v:,.0f}円" if pd.notna(v) else "—")
    st.dataframe(cpa, hide_index=True, width="stretch", placeholder="—")
    st.caption("LP到達＝LPを訪れた数（時系列は募集期間外も表示）。CVR①＝申込ボタンを押した数 ÷ "
               "LPを訪れた数（募集期間内）。CVR②＝本申込ボタンを押した数 ÷ "
               "申込ボタンを押した数（募集期間内）。割合はいずれも合計件数から計算します。"
               "本申込ボタンの計測値は申込実数と異なります。")
    st.caption("推定CPA＝広告費 ÷（該当チャネルで計測した本申込数 ÷ 募集回全体の捕捉率）。"
               "捕捉率＝計測した本申込数 ÷ 申込実数。検索広告はGoogle広告、"
               "SNS広告はMeta広告とX広告です。チャネル内の比率が正しく、計測総数だけ不足すると仮定します。"
               "媒体CPA（参考）＝広告費 ÷ 媒体側の成果件数。媒体ごとに計測方法が異なります。")

with safe_tab(tabs[1], "ファネル"):
    funnel_term_id = st.selectbox("ファネルの募集回", master.term_id.tolist())
    funnel_term = master[master.term_id.eq(funnel_term_id)].iloc[0]
    funnel, actual = funnel_table(frames, funnel_term, as_of)
    shown = funnel.copy()
    for col in ("LP到達", "申込ボタン（GA4）", "本申込（GA4）"):
        shown[col] = shown[col].map(lambda v: f"{v:,.0f}")
    for col in ("CVR①", "CVR②"):
        shown[col] = shown[col].map(lambda v: f"{v:.2%}" if pd.notna(v) else "—")
    st.dataframe(shown, hide_index=True, width="stretch", placeholder="—")
    st.metric("本申込（申込実績CSVの実数・募集回全体）", f"{actual:,}")
    st.caption("LP到達は募集期間内かつ基準日までのセッション数。申込ボタン率（CVR①）は同じ行の申込ボタン数÷LP到達、申込完了率（CVR②）は同じ行のGA4本申込数÷申込ボタン数。どちらも合計÷合計で計算します。GA4の本申込は実数より少ない計測値です。実数はチャネル別に割り当てられません。")

with safe_tab(tabs[2], "目標進捗"):
    progress = progress_table(frames, as_of)
    styled = progress.style.map(
        lambda v: "background-color: #f8c6c6" if v == "赤" else
                  "background-color: #fff0b3" if v == "黄" else
                  "background-color: #e3f3e7" if v == "順調" else "",
        subset=["判定"]).format({"目標": "{:,.0f}", "実数": "{:,.0f}", "差": "{:,.0f}",
                                "着地予測": "{:,.0f}", "目標比": "{:.1%}",
                                "達成率": "{:.1%}", "経過割合": "{:.1%}",
                                "期待達成率": "{:.1%}", "ペース比": "{:.2f}",
                                "予算消化ペース": "{:.2f}"}, na_rep="—")
    st.dataframe(styled, hide_index=True, width="stretch", placeholder="—")
    st.caption("実数＝募集期間内の申込実績。達成率＝実数÷目標。差＝実数−目標。経過割合＝経過日数÷募集日数。"
               "期待達成率＝前回の累積申込シェア（前回なしは設定した春期2回の平均）。"
               "ペース比＝達成率÷期待達成率。開始7日間は判定せず、0.8未満は赤、0.9未満は黄。"
               "予算消化ペース＝（広告費累計÷広告予算）÷経過割合。0.9未満は使い残し、1.1超は使いすぎ。")
    st.caption("着地予測＝現在の実数÷期待達成率、目標比＝着地予測÷目標。開始7日間と基準回は表示せず、終了回は最終実数を表示します。")

with safe_tab(tabs[3], "前回比較"):
    comparable = [item for item in PREVIOUS_TERM_BY_TERM if item in master.term_id.values]
    if comparable:
        selected = st.selectbox("比較する募集回", comparable)
        comparison = previous_comparison(frames, selected, as_of)
        for measure in ("累積件数", "達成率"):
            st.subheader(measure)
            st.line_chart(comparison, x="経過割合", y=measure, color="募集回")
        shown = comparison.copy()
        shown["経過割合"] = shown["経過割合"].map(lambda v: f"{v:.1%}")
        shown["達成率"] = shown["達成率"].map(lambda v: f"{v:.1%}" if pd.notna(v) else "—")
        shown["累積件数"] = shown["累積件数"].map(lambda v: f"{v:,.0f}" if pd.notna(v) else "—")
        st.dataframe(shown, hide_index=True, width="stretch", placeholder="—")
        st.caption("横軸は各募集回の経過日数÷募集日数。達成率は各回の目標に対する累積実数です。")
    else:
        st.info("前回を設定した募集回はありません。")

with safe_tab(tabs[4], "チャネル悪化"):
    decline = channel_decline_table(frames, as_of)
    styled = decline.style.map(
        lambda v: "background-color: #f8c6c6" if v == "悪化" else "",
        subset=["判定"]).format({"直近7日セッション": "{:,.0f}",
                                "CVR①前週比": "{:.2f}"}, na_rep="—")
    st.dataframe(styled, hide_index=True, width="stretch", placeholder="—")
    st.caption("チャネル悪化＝募集期間内の直近7日 CVR① ÷ その前の7日 CVR①。"
               "直近7日セッションが300未満、募集開始14日未満、または分母が0なら判定なし。"
               "前週比0.7未満を悪化と判定します。")

with safe_tab(tabs[6], "管理画面"):
    st.caption("講座・募集回の設定は app_settings.db に保存します。配布CSVは変更しません。")
    edit_id = st.selectbox("編集する募集回", ["新規追加", *master.term_id.tolist()])
    current = master[master.term_id.eq(edit_id)]
    existing = current.iloc[0] if not current.empty else None
    def initial(field, fallback=""):
        return str(existing[field]) if existing is not None else fallback
    with st.form("course_settings"):
        course_id = st.text_input("講座ID", initial("course_id"))
        course_name = st.text_input("講座名", initial("course_name"))
        landing_page = st.text_input("LP", initial("landing_page"))
        term_id_input = st.text_input("募集回ID", initial("term_id"), disabled=existing is not None)
        term_name = st.text_input("募集回名", initial("term_name"))
        start = st.date_input("募集開始日", existing.recruitment_start.date() if existing is not None else "today")
        end = st.date_input("募集終了日", existing.recruitment_end.date() if existing is not None else "today")
        course_start = st.date_input("開講日", existing.course_start.date() if existing is not None else "today")
        target = st.number_input("目標申込数", min_value=0, step=1,
                                 value=int(existing.target_applications) if existing is not None else 1)
        budget = st.number_input("広告予算（円）", min_value=0, step=1,
                                 value=int(existing.ad_budget_jpy) if existing is not None else 0)
        submitted = st.form_submit_button("保存")
    if submitted:
        values = dict(course_id=course_id, course_name=course_name, landing_page=landing_page,
                      term_id=term_id_input, term_name=term_name, recruitment_start=start,
                      recruitment_end=end, course_start=course_start,
                      target_applications=target, ad_budget_jpy=budget)
        try:
            save_term(values, master, DB_PATH)
        except ValueError as exc:
            st.error(str(exc))
        else:
            read_data.clear()
            st.success("保存しました。画面を再読み込みします。")
            st.rerun()

with safe_tab(tabs[7], "AI要約"):
    st.caption("選んだ募集回の計算済みの数値だけを Amazon Bedrock（講座の AWS 環境の Nova Micro／Lite）に渡し、"
               "文章にまとめます。判定（ペース・チャネル悪化・注力チャネル）はルールで先に決め、AIには判定させません。"
               "ボタンを押したときだけ呼び出します。")
    ai_term = st.selectbox("要約する募集回", master.term_id.tolist(), key="ai_term")
    # Default per the pre-registered rule: Micro missed the number-match target (2026-12-08 eval), so Lite.
    ai_model = st.radio("モデル", list(MODELS), index=list(MODELS).index("Nova Lite"), horizontal=True, key="ai_model")
    facts = build_facts(frames, as_of, ai_term)
    focus = focus_channel(facts)
    st.write(f"ルールで決めた注力すべきチャネル：**{focus}**")
    key = (ai_term, str(as_of.date()), ai_model, json.dumps(facts, ensure_ascii=False, sort_keys=True))
    cache = st.session_state.setdefault("ai_summaries", {})
    if st.button("要約を作る"):
        try:
            cache[key] = summarize(facts, MODELS[ai_model])
        except Exception as exc:  # missing boto3, credentials, or Bedrock errors
            # Details (may include account IDs / ARNs) go to the log, not the screen.
            logging.exception("AI要約の呼び出しに失敗")
            st.error(f"要約を作れませんでした（{type(exc).__name__}）。AWS へのログインと Bedrock の利用権限を確認してください。")
    if key in cache:
        result = cache[key]
        check = verify(result["text"], facts, result["focus"])
        if not check["unmatched_numbers"] and check["focus_ok"]:
            st.success(f"照合OK：要約中の数値 {check['numbers_found']} 個がすべて入力の数値と一致し、注力チャネルもルールと一致しました。")
        else:
            problems = []
            if check["unmatched_numbers"]:
                problems.append("入力にない数値：" + "、".join(check["unmatched_numbers"]))
            if not check["focus_ok"]:
                problems.append(f"注力チャネルがルール（{result['focus']}）と一致しません")
            st.warning("照合で食い違いがあります。下の要約をそのまま使わないでください。\n\n" + "\n\n".join(problems))
        st.text(result["text"])
        st.caption(f"モデル {result['model_id']}／入力 {result['input_tokens']} トークン・出力 {result['output_tokens']} トークン／{result['latency_s']:.1f} 秒")
    with st.expander("AIに渡した数値（JSON）"):
        st.json(facts)
