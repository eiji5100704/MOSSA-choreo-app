# デプロイ手順（Streamlit Community Cloud・無料）

Streamlitの無料枠は「公開リポジトリ」しか読めないため、次の構成でデプロイします。

- **公開リポジトリ**（このコード）→ Streamlitがデプロイ
- **非公開リポジトリ**（PDF）→ アプリが起動時にトークンで読み込む
- **トークン** → Streamlitの Secrets（暗号化）に保存。コードには載せない

---

## 全体像

```
公開リポジトリ(code) ──Streamlitがデプロイ──▶ アプリ
                                              │ 起動時にトークンで
非公開リポジトリ(PDF) ◀──────────────────┘ PDFを取得
```

---

## ステップ1：PDF用の非公開リポジトリ（すでに作成済み）

`eiji5100704/MOSSA-choreo-sheet-app`（プライベート）に `master_pdfs/` が入っています。
これはそのまま「PDFの保管庫」として使います。**変更不要。**

## ステップ2：コード用の公開リポジトリを作る（GitHub Desktop）

1. GitHub Desktop → `File` → `Add Local Repository…` → このフォルダ
   `/Users/Eiji/choreo-app-public` を追加
   （まだGit管理でなければ `create a repository` のリンクが出るので押す）
2. 最初のコミット（Summaryに「初版」などと入れて `Commit to main`）
3. `Publish repository` を押す
   - Name: `MOSSA-choreo-app`（任意）
   - **`Keep this code private` のチェックは外す**（＝公開。PDFは入っていないのでOK）
   - `Publish Repository`

> このフォルダには `.gitignore` で `*.pdf` と `master_pdfs/` を除外してあるので、
> 誤ってPDFが公開されることはありません。

## ステップ3：読み取り専用トークンを発行する

1. https://github.com/settings/personal-access-tokens/new を開く
   （GitHub → Settings → Developer settings → **Fine-grained tokens** → `Generate new token`）
2. 設定：
   - **Token name**: `streamlit-choreo`（任意）
   - **Expiration**: 1 year（お好みで）
   - **Repository access**: `Only select repositories` →
     **`MOSSA-choreo-sheet-app`（PDFの方）を選択**
   - **Permissions** → `Repository permissions` → **`Contents` を `Read-only`** にする
     （これだけでOK。他は触らない）
3. `Generate token` を押し、表示された **`github_pat_...` をコピー**（一度しか表示されません）

## ステップ4：Streamlitでデプロイ

1. https://share.streamlit.io/ → `Create app` → `Deploy a public app from GitHub`
2. 入力：
   - Repository: `eiji5100704/MOSSA-choreo-app`（ステップ2で作った公開リポジトリ）
   - Branch: `main`
   - Main file path: `app.py`
3. **`Advanced settings`** を開き、**Secrets** 欄に以下を貼り付け（tokenは自分の値に）：

   ```toml
   [github_pdfs]
   token = "github_pat_ここにステップ3のトークン"
   repo = "eiji5100704/MOSSA-choreo-sheet-app"
   branch = "main"
   ```

4. `Deploy!` を押す（初回はライブラリ導入で5〜10分）

## ステップ5：⚠️ 閲覧者を自分だけに制限（必須）

アプリ管理画面 `Settings` → `Sharing` → `Who can view this app` を
**`Only specific people`** にして自分のメールを追加。
これをしないとURLを知る人が誰でもコリオシートを作れてしまいます。

---

## 3ヶ月ごとの運用（PDF追加）

**公開リポジトリ（コード）は触りません。** PDFの非公開リポジトリだけ更新します。

1. Finderで `choreo-sheet-app/master_pdfs/GP/`（または `GF/`）に新しいPDFを入れる
2. GitHub Desktopで**そのPDFリポジトリ**を開き、`Commit to main` → `Push origin`
3. アプリを開いて **`🔄 再取得`** ボタンを押す（最新PDFを読み込み直し。再デプロイ不要）

---

## うまくいかないとき

- **「マスターPDFの取得に失敗」**: Secretsの token / repo / branch を確認。
  トークンの権限が `Contents: Read-only`、対象リポジトリがPDFの方になっているか。
- **`libGL.so.1` エラー**: `packages.txt` がリポジトリ直下にあるか（同梱済み）
- **トークン期限切れ**: ステップ3で再発行し、Streamlitの Settings → Secrets を更新
