# PJT02 マーケ数値管理 App

講座の最終課題向けローカル試作です。現段階では4種CSVの取り込みと検証結果の確認まで実装しています。

## 最終課題での取り組み

### ① 取り組んだ内容

未記入（最終提出時に更新）

### ② 機能

未記入（最終提出時に更新）

### ③ 起動手順とデータ更新手順

未記入（最終提出時に更新）

### ④ 使用データ

未記入（最終提出時に更新）

### ⑤ 特に評価してほしいポイント

未記入（最終提出時に更新）

## 現段階の実行手順

Python 3.12 と `uv` が必要です。CSVはリポジトリに含めず、提供データを別のディレクトリに置きます。

```bash
cd pjt02-marketing-dashboard
uv sync --python 3.12
uv run streamlit run app.py
uv run pytest -q
```

既定のデータ場所は `../last/pjt02_data/pjt02_dummy_data` です。別の場所を使う場合は、起動前に `PJT02_DATA_DIR` に4種のCSVがあるディレクトリを指定します。更新時は同じ名前のCSVをそのディレクトリで置き換え、画面を再読み込みします。元ファイルを変更せず、アプリは毎回CSVを読み直します。

## 検査の定義

- 4ファイルの必須列、空欄、非負整数、日付形式、自然キー重複をエラーとして表示します。GA4の日付だけ `YYYYMMDD`、他は `YYYY-MM-DD` です。
- 日次合計が前回の正の値の3倍以上または3分の1以下になった日を「急変」として警告します。閾値は初期の確認用であり、異常と断定するものではありません。ゼロの日は比較基準から除外します。
- DuckDBは件数表示の集計にメモリ内で使います。CSVもDBもこのリポジトリには保存しません。
- CVR関数は「GA4フォーム遷移イベント数 ÷ LPセッション数」、目標達成率関数は「申込システムの本申込数 ÷ 募集回の目標申込数」です。分母0の場合は未定義（`None`）です。関数は画面の指標表示にはまだ使っていません。

## ライセンスと出典

このリポジトリのコードは [Apache License 2.0](LICENSE) です。依存ライブラリの公式ライセンス本文を2026-11-27に確認しました。

| 直接依存 | ライセンス | 公式の本文 |
|---|---|---|
| Streamlit | Apache-2.0 | [LICENSE](https://github.com/streamlit/streamlit/blob/develop/LICENSE) |
| DuckDB | MIT | [LICENSE](https://github.com/duckdb/duckdb/blob/main/LICENSE) |
| pandas | BSD-3-Clause | [LICENSE](https://github.com/pandas-dev/pandas/blob/main/LICENSE) |
| pytest（開発用） | MIT | [LICENSE](https://github.com/pytest-dev/pytest/blob/main/LICENSE) |

いずれもApache-2.0コードから利用できます。再配布時には各依存の著作権表示、ライセンス本文、該当するNOTICEを配布形態に応じて残します。間接依存と同梱バイナリのライセンス、実際の配布物は公開・納品前に固定版で再点検します。現在の利用はローカル開発で、最終提出時は公開リポジトリが想定されています。データの公開可否は未確認のためCSVを含めません。

データ項目の定義は講座提供の `last/pjt02_data/pjt02_dummy_data/README.md`、要件はPJT02発注書 v1.0（2026-11-23）を参照しました。両資料とCSV本体は本リポジトリに含めません。
