"""セットリストのスクリーンショット画像をOCRし、SetlistItem のリストに構造化する。

音楽再生アプリの画面構造（実機スクリーンショット調査済み）:
  - 各トラックは3行構成: トラック名行 / 「曲名 | アーティスト」行 / 「04:14 | 5.0MB」行
  - 左端にトラック番号（1〜）
  - トラック間に「BREAK TIME  00:00」行
  - ヘッダーに「10 Track | 46:26 | 57.5MB」等の合計行（除外対象）
複数枚の画像はスクロール撮影のため中間トラックが重複する → トラック番号で重複排除。
"""
import io
import re
from typing import List, Optional, Tuple

import numpy as np
from PIL import Image

from matcher import SetlistItem

# 「|」は OCR で「1」「I」「l」に誤認識され、前後の語と結合することもある。
# 例: "04:14 1 5.0MB" / "05:251 6.4MB" / "04:1415.2MB"
# → 境界(\b)は使わず「先頭側から最初の m:ss」を拾う。
DURATION_RE = re.compile(r"(\d{1,2}):(\d{2})")
SEPARATOR_SPLIT_RE = re.compile(r"\s+[|｜丨Il1!]\s+")  # 空白に挟まれた区切り文字

_ocr_engine = None


def _get_engine():
    global _ocr_engine
    if _ocr_engine is None:
        from rapidocr_onnxruntime import RapidOCR
        _ocr_engine = RapidOCR()
    return _ocr_engine


def _group_lines(results) -> List[dict]:
    """OCR結果（box, text, score）をY座標で行にグループ化する。"""
    items = []
    for box, text, score in results:
        xs = [p[0] for p in box]
        ys = [p[1] for p in box]
        items.append({
            "text": text.strip(), "x0": min(xs), "x1": max(xs),
            "yc": (min(ys) + max(ys)) / 2, "h": max(ys) - min(ys),
        })
    items.sort(key=lambda d: d["yc"])
    lines: List[dict] = []
    for it in items:
        placed = False
        for ln in lines:
            if abs(ln["yc"] - it["yc"]) < max(it["h"], ln["h"]) * 0.6:
                ln["parts"].append(it)
                ln["yc"] = (ln["yc"] + it["yc"]) / 2
                ln["h"] = max(ln["h"], it["h"])
                placed = True
                break
        if not placed:
            lines.append({"yc": it["yc"], "h": it["h"], "parts": [it]})
    for ln in lines:
        ln["parts"].sort(key=lambda d: d["x0"])
        ln["text"] = " ".join(p["text"] for p in ln["parts"])
        ln["x0"] = min(p["x0"] for p in ln["parts"])
    lines.sort(key=lambda d: d["yc"])
    return lines


def _is_noise(text: str) -> bool:
    low = text.lower().replace(" ", "")
    if "breaktime" in low or "track" in low:
        return True
    if re.search(r"収録|ミックス|music|video|download|mypage", low):
        return True
    return False


def _split_title_artist(line: dict) -> Tuple[str, str]:
    """「曲名 | アーティスト」行を分割する。縦棒が読めない場合はボックス間隔で分割。"""
    text = line["text"]
    m = SEPARATOR_SPLIT_RE.search(text)
    if m:
        return text[:m.start()].strip(), text[m.end():].strip()
    parts = line["parts"]
    if len(parts) >= 2:
        # 最大の水平ギャップで2分割
        gaps = [(parts[i + 1]["x0"] - parts[i]["x1"], i) for i in range(len(parts) - 1)]
        gap, i = max(gaps)
        if gap > line["h"]:  # 文字高さより広いギャップ=区切りとみなす
            left = " ".join(p["text"] for p in parts[:i + 1])
            right = " ".join(p["text"] for p in parts[i + 1:])
            return left.strip(" |｜丨"), right.strip(" |｜丨")
    return text.strip(), ""


def parse_screenshot(image_bytes: bytes) -> List[SetlistItem]:
    """1枚のスクリーンショットからトラックリストを抽出する。"""
    img = Image.open(io.BytesIO(image_bytes)).convert("RGB")
    # 高解像度すぎるとOCRが遅いので幅1100pxに正規化
    if img.width > 1100:
        img = img.resize((1100, int(img.height * 1100 / img.width)))
    engine = _get_engine()
    results, _ = engine(np.array(img))
    if not results:
        return []
    lines = _group_lines(results)
    width = img.width

    items: List[SetlistItem] = []
    for i, ln in enumerate(lines):
        text = ln["text"]
        if _is_noise(text):
            continue
        # アンカー: 「mm:ss ... MB」を含む曲長行（|の誤認識で数字が結合していても許容）
        m = DURATION_RE.search(text)
        if not (m and re.search(r"MB", text, re.IGNORECASE)):
            continue
        duration = int(m.group(1)) * 60 + int(m.group(2))

        # 直上の行 = 曲名|アーティスト、その上 = トラック名
        song_line = lines[i - 1] if i >= 1 and not _is_noise(lines[i - 1]["text"]) else None
        label_line = None
        if i >= 2 and song_line is not None:
            cand = lines[i - 2]
            if not _is_noise(cand["text"]) and not DURATION_RE.search(cand["text"]):
                label_line = cand
        if song_line is None:
            continue
        title, artist = _split_title_artist(song_line)

        # 曲名行の先頭にトラック番号が混入するケース（"2 Unbreakable I ..."）
        inline_no = None
        if re.fullmatch(r"\d{1,2}", title) and artist:
            # 番号だけが曲名側に分割された（"6 | FighterI Royal Deluxe"）
            inline_no = int(title)
            title, artist = artist, ""
        m_no = re.match(r"^(\d{1,2})\s+(.+)$", title)
        if m_no and int(m_no.group(1)) <= 30:
            inline_no = int(m_no.group(1))
            title = m_no.group(2)

        # トラック番号: このブロックのY範囲にある左端（画面幅12%以内）の1〜2桁数字
        track_no = None
        y_top = (label_line or song_line)["yc"] - ln["h"] * 2
        y_bot = ln["yc"] + ln["h"]
        for other in lines:
            if y_top <= other["yc"] <= y_bot:
                for p in other["parts"]:
                    if p["x1"] < width * 0.12 and re.fullmatch(r"\d{1,2}", p["text"]):
                        track_no = int(p["text"])
                        break
            if track_no is not None:
                break
        if track_no is None:
            track_no = inline_no

        label_text = label_line["text"] if label_line else ""
        # トラック名行の先頭にトラック番号が混ざるケース（"6 BICEPS ..."）はそのまま保持
        # （matcher 側で番号・括弧を除去して評価する）
        items.append(SetlistItem(
            track_no=track_no, track_label=label_text,
            title=title, artist=artist, duration_sec=duration,
        ))

    # 番号が読めなかったトラックを前後から補間（リストは画面上の並び順）
    for k, it in enumerate(items):
        if it.track_no is None:
            if k > 0 and items[k - 1].track_no is not None:
                it.track_no = items[k - 1].track_no + 1
            elif k + 1 < len(items) and items[k + 1].track_no is not None:
                it.track_no = items[k + 1].track_no - 1
    return items


def _same_track(a: SetlistItem, b: SetlistItem) -> bool:
    """曲長が近く曲名が高一致なら同一トラックとみなす（番号OCR漏れの重複吸収用）。"""
    from rapidfuzz import fuzz
    from pdf_index import normalize
    if a.duration_sec is not None and b.duration_sec is not None:
        if abs(a.duration_sec - b.duration_sec) > 3:
            return False  # 曲長が違えば別トラック（INST版と通常版の取り違え防止）
    # 曲名+アーティストをまとめて比較（OCRが「|」を読めず語が結合しても拾えるよう
    # token_set と partial の大きい方を採用）
    sa = normalize(f"{a.title} {a.artist}")
    sb = normalize(f"{b.title} {b.artist}")
    if not sa or not sb:
        return False
    return max(fuzz.token_set_ratio(sa, sb), fuzz.partial_ratio(sa, sb)) >= 80


def merge_setlists(per_image: List[List[SetlistItem]]) -> List[SetlistItem]:
    """複数画像の解析結果を統合し、重複排除して曲順に並べる。

    重複判定は (1)トラック番号一致 (2)曲名+曲長の一致 の二段構え。
    スクロール撮影で片方の画像だけ左端の番号が写らなくても、曲名・曲長で
    同一トラックとして統合する。
    """
    merged: List[SetlistItem] = []
    for image_items in per_image:
        for it in image_items:
            match = None
            if it.track_no is not None:
                match = next((m for m in merged if m.track_no == it.track_no), None)
            if match is None:
                match = next((m for m in merged if _same_track(m, it)), None)
            if match is None:
                merged.append(it)
                continue
            # 既存トラックに情報を補完（より完全に写っている方を採用）
            if match.track_no is None and it.track_no is not None:
                match.track_no = it.track_no
            if len(it.title) > len(match.title):
                match.title = it.title
            if len(it.artist) > len(match.artist):
                match.artist = it.artist
            if len(it.track_label) > len(match.track_label):
                match.track_label = it.track_label
    merged.sort(key=lambda x: x.track_no if x.track_no is not None else 999)
    return merged
