# コリオシート自動抽出アプリ

セットリストのスクリーンショット画像から曲目を読み取り（ローカルOCR・API不要）、
マスターPDF群から該当するコリオシートを検索して、曲順どおりの1つのPDFに結合するStreamlitアプリです。

- **対象**: Group Power (GP) / Group Fight (GF)
- **画像解析**: RapidOCR（完全ローカル・無料・APIキー不要）
- **PDF処理**: PyMuPDF

## リポジトリ構成（2つに分離）

著作物であるPDFを公開しないため、リポジトリを2つに分けています。

| リポジトリ | 公開範囲 | 中身 |
|---|---|---|
| **これ（コード）** | 公開 | Pythonコードのみ。PDFは含まない |
| **PDFリポジトリ** | 非公開 | `master_pdfs/GP/`, `master_pdfs/GF/` のPDF群 |

アプリは起動時、Streamlit Secrets に設定されたトークンで**非公開リポジトリからPDFを取得**します。
PDFはこの公開リポジトリには一切置きません（`.gitignore` で除外）。

## デプロイ

`DEPLOY.md` を参照してください。

## ローカルでの起動（開発用）

ローカルに `master_pdfs/GP/`・`master_pdfs/GF/` を置いた場合は、それを直接使います
（Secrets不要）。

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/streamlit run app.py
```

## ファイル

```
app.py            Streamlit本体（UIフロー）
master_data.py    マスターPDFの取得（ローカル or 非公開リポジトリからDL）
pdf_index.py      マスターPDFを走査してトラックインデックスを構築
matcher.py        曲名・曲長でコリオシートを照合（ALT/BONUS判別込み）
ocr.py            スクショOCR → セットリスト構造化・重複排除
requirements.txt  Python依存
packages.txt      Streamlit Cloud用システムパッケージ（OCRのlibGL等）
```
