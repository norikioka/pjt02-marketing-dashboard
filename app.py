"""Minimal import status screen for the PJT02 prototype."""

from pathlib import Path

import streamlit as st

from data import data_dir, load_and_validate, row_counts


st.set_page_config(page_title="PJT02 データ取り込み", layout="wide")
st.title("PJT02 データ取り込み")
st.caption("4種のCSVの件数と検証結果。数値ダッシュボードは今後の実装対象です。")

@st.cache_data
def read_data(directory: str):
    return load_and_validate(Path(directory))


frames, reports = read_data(str(data_dir()))
st.dataframe(row_counts(reports), hide_index=True, width="stretch")
for report in reports:
    st.subheader(report.name)
    if report.errors:
        for issue in report.errors:
            st.error(issue)
    else:
        st.success("列・値・日付・重複の検証を通過")
    for issue in report.warnings:
        st.warning(issue)
