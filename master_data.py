"""マスターPDFの取得元を解決する。

- ローカル（開発時）: リポジトリ同梱の master_pdfs/ をそのまま使う。
- Streamlit Cloud（本番）: master_pdfs/ が無いので、非公開GitHubリポジトリから
  トークン認証でtarballをダウンロードして展開する。PDFは公開リポジトリに置かず、
  秘密情報（トークン）は st.secrets 経由でのみ渡す。
"""
import io
import os
import shutil
import tarfile
import tempfile
import urllib.request

LOCAL_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "master_pdfs")
CACHE_DIR = os.path.join(tempfile.gettempdir(), "mossa_master_pdfs")


def has_local_pdfs() -> bool:
    for prog in ("GP", "GF"):
        d = os.path.join(LOCAL_DIR, prog)
        if os.path.isdir(d) and any(f.lower().endswith(".pdf") for f in os.listdir(d)):
            return True
    return False


def _extract_master_pdfs(tarball_bytes: bytes, dest: str) -> int:
    """tarballバイト列から master_pdfs/ 配下のPDFだけを dest に展開。展開数を返す。"""
    shutil.rmtree(dest, ignore_errors=True)
    os.makedirs(dest, exist_ok=True)
    count = 0
    with tarfile.open(fileobj=io.BytesIO(tarball_bytes), mode="r:gz") as tar:
        for m in tar.getmembers():
            if not m.isfile():
                continue
            # メンバー名は "<owner>-<repo>-<sha>/master_pdfs/GP/foo.pdf" 形式
            parts = m.name.split("/", 1)
            if len(parts) < 2:
                continue
            rel = parts[1]
            if not rel.startswith("master_pdfs/") or not rel.lower().endswith(".pdf"):
                continue
            sub = rel[len("master_pdfs/"):]  # "GP/foo.pdf"
            # パストラバーサル対策
            out = os.path.normpath(os.path.join(dest, sub))
            if not out.startswith(os.path.abspath(dest) + os.sep) and not out.startswith(dest + os.sep):
                continue
            os.makedirs(os.path.dirname(out), exist_ok=True)
            src = tar.extractfile(m)
            if src is not None:
                with open(out, "wb") as w:
                    w.write(src.read())
                count += 1
    return count


def download_private_pdfs(token: str, repo: str, branch: str = "main") -> str:
    """非公開リポジトリのtarballを取得し master_pdfs/ 配下だけを展開。展開先を返す。"""
    url = f"https://api.github.com/repos/{repo}/tarball/{branch}"
    req = urllib.request.Request(url, headers={
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "User-Agent": "choreo-sheet-app",
    })
    with urllib.request.urlopen(req, timeout=180) as resp:
        data = resp.read()
    count = _extract_master_pdfs(data, CACHE_DIR)
    if count == 0:
        raise RuntimeError(
            "非公開リポジトリから master_pdfs/ 配下のPDFが見つかりませんでした。"
            "Secretsの repo / branch とリポジトリ構成を確認してください。"
        )
    return CACHE_DIR


def resolve_master_dir(secrets) -> str:
    """使用するマスターPDFのベースディレクトリを返す（GP/ GF/ を含む）。"""
    if has_local_pdfs():
        return LOCAL_DIR
    if "github_pdfs" not in secrets:
        raise RuntimeError(
            "マスターPDFがローカルに無く、Secretsに [github_pdfs] も設定されていません。"
            "Streamlitの Settings → Secrets にトークン等を設定してください。"
        )
    cfg = secrets["github_pdfs"]
    return download_private_pdfs(cfg["token"], cfg["repo"], cfg.get("branch", "main"))
