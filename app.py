"""コリオシート自動抽出アプリ

セットリストのスクリーンショット画像から曲目を読み取り（ローカルOCR・API不要）、
マスターPDF群から該当するコリオシートを検索して、曲順どおりの1つのPDFに結合する。
"""
import io
import os
from datetime import date

import fitz  # PyMuPDF
import streamlit as st

import master_data
from pdf_index import build_index, TrackEntry
from matcher import match_setlist

PROGRAMS = {"Group Power (GP)": "GP", "Group Fight (GF)": "GF"}

st.set_page_config(page_title="コリオシート自動抽出", page_icon="🎵", layout="centered")


# ---------- キャッシュ ----------
@st.cache_resource(show_spinner="マスターPDFを準備中…")
def get_master_dir() -> str:
    return master_data.resolve_master_dir(st.secrets)


@st.cache_resource(show_spinner="マスターPDFを読み込み中…")
def load_index(prog: str):
    d = os.path.join(get_master_dir(), prog)
    if not os.path.isdir(d):
        return []
    return build_index(d)


@st.cache_resource
def open_doc(path: str):
    return fitz.open(path)


@st.cache_data(max_entries=200, show_spinner=False)
def render_page_png(path: str, page: int, zoom: float = 0.75) -> bytes:
    doc = open_doc(path)
    pix = doc[page].get_pixmap(matrix=fitz.Matrix(zoom, zoom))
    return pix.tobytes("png")


@st.cache_resource(show_spinner="OCRエンジンを初期化中…（初回のみ）")
def get_ocr_module():
    import ocr
    ocr._get_engine()
    return ocr


# ---------- UI ----------
st.title("🎵 コリオシート自動抽出")
st.caption("セットリストのスクショをアップロードすると、該当するコリオシートを曲順に1つのPDFにまとめます。")

prog_label = st.radio("プログラムを選択", list(PROGRAMS.keys()), horizontal=True)
prog = PROGRAMS[prog_label]

try:
    index = load_index(prog)
except Exception as e:
    st.error(f"マスターPDFの取得に失敗しました: {e}")
    st.stop()

if not index:
    st.error(f"{prog} のマスターPDFが見つかりません。PDFリポジトリの master_pdfs/{prog}/ を確認してください。")
    st.stop()

col_info, col_refresh = st.columns([3, 1])
col_info.caption(f"📚 マスターデータ: {len(set(e.file for e in index))}ファイル / {len(index)}トラック")
if col_refresh.button("🔄 再取得", help="PDFリポジトリを更新したあとに押すと最新のマスターPDFを読み込み直します"):
    get_master_dir.clear()
    load_index.clear()
    st.rerun()

uploaded = st.file_uploader(
    "セットリストのスクリーンショット（複数枚可・重複OK）",
    type=["png", "jpg", "jpeg", "webp"],
    accept_multiple_files=True,
)

# プログラムや画像を変えたら解析結果をリセット
state_key = (prog, tuple(f.name for f in uploaded) if uploaded else ())
if st.session_state.get("analyzed_for") != state_key:
    st.session_state.pop("results", None)

if uploaded and st.button("📷 画像を解析する", type="primary", use_container_width=True):
    ocr_mod = get_ocr_module()
    per_image = []
    prog_bar = st.progress(0.0, text="OCR解析中…")
    for n, f in enumerate(uploaded):
        per_image.append(ocr_mod.parse_screenshot(f.getvalue()))
        prog_bar.progress((n + 1) / len(uploaded), text=f"OCR解析中… {n + 1}/{len(uploaded)}枚")
    prog_bar.empty()
    setlist = ocr_mod.merge_setlists(per_image)
    if not setlist:
        st.error("画像からトラックを検出できませんでした。プレイリスト画面のスクリーンショットか確認してください。")
    else:
        st.session_state["results"] = match_setlist(setlist, index, top_n=10)
        st.session_state["analyzed_for"] = state_key

results = st.session_state.get("results")

if results:
    n_ok = sum(r.confident for r in results)
    st.success(f"✅ {len(results)}曲を検出（自動判定OK: {n_ok}曲 / 要確認: {len(results) - n_ok}曲）")

    # トラック番号の欠番チェック（画像の境目で写し漏れた曲を検知）
    nums = sorted(r.item.track_no for r in results if r.item.track_no is not None)
    if nums:
        missing = [n for n in range(nums[0], nums[-1] + 1) if n not in nums]
        if missing:
            st.warning(
                f"⚠️ トラック番号 {', '.join(map(str, missing))} が見つかりません。"
                "画像の境目で写り切れていない可能性があります。"
                "その曲が完全に写ったスクショを追加してもう一度解析するか、"
                "下の「🔍 手動で選ぶ」で追加してください。"
            )
    st.markdown("#### マッチング結果の確認・修正")
    st.caption("⚠️ の曲は候補が僅差か低スコアです。プレビューを見て正しいページを選んでください。")

    all_files = sorted(set(e.path for e in index))
    final_picks = []  # (含めるか, path, page, 表示名)

    for i, r in enumerate(results):
        it = r.item
        icon = "✅" if r.confident else "⚠️"
        header = f"{icon} {it.track_no or '?'}. {it.title or '(曲名不明)'}"
        with st.container(border=True):
            st.markdown(f"**{header}**")
            meta = " / ".join(x for x in [it.track_label, it.artist, it.duration_str] if x and x != "?")
            if meta:
                st.caption(f"読み取り: {meta}")

            options = [c.display for c in r.candidates] + ["🔍 手動で選ぶ（全ファイル・全ページ）"]
            sel = st.selectbox("割り当てるコリオシート", options, index=0,
                               key=f"sel_{prog}_{i}", label_visibility="collapsed")

            if sel.startswith("🔍"):
                fpath = st.selectbox("PDFファイル", all_files,
                                     format_func=os.path.basename, key=f"mf_{prog}_{i}")
                doc = open_doc(fpath)
                pnum = st.number_input(f"ページ番号 (1〜{len(doc)})", min_value=1,
                                       max_value=len(doc), value=1, key=f"mp_{prog}_{i}")
                path, page = fpath, int(pnum) - 1
                disp = f"{os.path.basename(fpath)} p.{pnum}"
            else:
                entry: TrackEntry = r.candidates[options.index(sel)]
                path, page, disp = entry.path, entry.page, entry.display

            include = st.checkbox("この曲をPDFに含める", value=True, key=f"inc_{prog}_{i}")
            with st.expander("👁 プレビューを見る", expanded=not r.confident):
                try:
                    st.image(render_page_png(path, page), use_container_width=True)
                except Exception as e:
                    st.error(f"プレビュー失敗: {e}")

            final_picks.append((include, path, page, disp))

    st.markdown("---")
    included = [(p, pg, d) for inc, p, pg, d in final_picks if inc]
    st.markdown(f"**結合内容: {len(included)}ページ**")
    for k, (_, _, d) in enumerate(included, 1):
        st.caption(f"{k}. {d}")

    if included and st.button("📄 PDFを作成する", type="primary", use_container_width=True):
        with st.spinner("結合中…"):
            out = fitz.open()
            for path, page, _ in included:
                out.insert_pdf(open_doc(path), from_page=page, to_page=page)
            buf = io.BytesIO()
            out.save(buf)
            out.close()
        st.download_button(
            f"⬇️ ダウンロード（{prog} {len(included)}曲）",
            data=buf.getvalue(),
            file_name=f"choreo_{prog}_{date.today():%Y%m%d}.pdf",
            mime="application/pdf",
            use_container_width=True,
        )
elif not uploaded:
    st.info("⬆️ まずはスクリーンショットをアップロードしてください。スクロールしながら撮った複数枚（曲の重複あり）でも、自動で1つのセットリストに統合します。")
