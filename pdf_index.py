"""マスターPDF群を走査し、コリオシート（1曲1ページ）のインデックスを構築する。

PDFフォーマットは3世代ある（実PDF調査済み）:
  - 新フォーマット (2025年〜): 見出し "1 warm-up"（小文字）→ 曲名（小文字・複数行あり）→ "Artist 5:26"
  - 旧フォーマットA (2023-24): "Artist 5:27" → 曲名（大文字）。見出しは "Legs" + 番号が別行。
  - 旧フォーマットB (OCT22): "LEGS" 等の見出しと番号が別行、曲名テキストが無いページもある。
いずれも各ページに リリースタグ (JAN26等) と曲長 (m:ss) が含まれる。
"""
import os
import re
import unicodedata
from dataclasses import dataclass, field
from typing import List, Optional

import fitz  # PyMuPDF

RELEASE_RE = re.compile(r"\b(JAN|APR|JUL|OCT)\s?(\d{2})\b", re.IGNORECASE)
# 例: "Escape the Fate 5:26"
ARTIST_DURATION_RE = re.compile(r"^(?P<artist>.{2,80}?)\s+(?P<min>\d{1,2}):(?P<sec>\d{2})\s*$")
# 例: "1 warm-up" / "3 alt muay thai 1" / "9 7 alt cool down"
TRACK_HEADER_RE = re.compile(
    r"^(?P<nums>\d{1,2}(?:\s+\d{1,2})?)\s+(?P<label>(?:alt|bonus)?\s*[a-z][a-z0-9&\-' ]*)$",
    re.IGNORECASE,
)
JP_RE = re.compile(r"[぀-ヿ一-鿿]")

# トラック名の既知語彙（GP + GF、normalize() 済みの形で保持）。見出し検出に使う。
_VOCAB_RAW = {
    "warm-up", "warm up", "legs", "chest", "back & legs", "triceps", "biceps",
    "more legs", "shoulders", "core", "recovery", "arms", "stretches",
    "box", "muay thai", "muay thai 1", "muay thai 2", "kicks", "mma",
    "mma 1", "mma 2", "mixed martial arts 1", "mixed martial arts 2",
    "super box", "conditioning", "cool down", "cool-down",
    "combat", "finale",
}
STOP_WORDS = {"landmarks", "movement", "movements", "coach", "option", "fyi",
              "tt", "note", "or", "b", "c", "r", "s", "c r", "inst"}
STOP_PREFIXES = ("the music", "the track", "release theme", "coach ", "option ",
                 "fyi ", "tt ", "provided by", "weight factor")


def normalize(s: str) -> str:
    """曲名・アーティスト名の比較用正規化。"""
    s = unicodedata.normalize("NFKC", s or "").lower()
    s = s.replace("’", "'").replace("‘", "'")
    s = re.sub(r"\(inst\.?\)", " inst ", s)  # (inst) は識別に有用なので残す
    s = re.sub(r"[^a-z0-9 ]+", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


TRACK_VOCAB = {normalize(v) for v in _VOCAB_RAW}


def _vocab_label(line: str) -> Optional[str]:
    """行がトラック名語彙（ALT/BONUS接頭辞つき含む）ならラベルを返す。"""
    n = normalize(line)
    stripped = re.sub(r"^(alt|bonus)\s+", "", n)
    if n in TRACK_VOCAB or stripped in TRACK_VOCAB:
        return line.strip()
    return None


def _looks_like_title_fragment(line: str) -> bool:
    low = line.strip().lower()
    if not line or JP_RE.search(line) or len(line) > 65:
        return False
    if low in STOP_WORDS or low.startswith(STOP_PREFIXES):
        return False
    if "©" in line or "mossa" in low or "rights reserved" in low:
        return False
    if RELEASE_RE.match(line):  # "JAN26" / "OCT25 (No Peak)" 等のヘッダー行
        return False
    if TRACK_HEADER_RE.match(line) or _vocab_label(line):
        return False
    if len(line.strip()) < 2:  # 壊れた©行の断片 "d" 等
        return False
    if re.fullmatch(r"[\d\s:./©®™-]+", line) and not re.fullmatch(r"\d{4}", line.strip()):
        return False  # 番号・カウント行は除外（ただし "2004" のような4桁の曲名は許可）
    if not re.search(r"[a-zA-Z0-9]", line):
        return False
    return True


def _is_caps_title(line: str) -> bool:
    """旧フォーマットA: アーティスト行直後の大文字曲名か。"""
    if JP_RE.search(line) or len(line) > 65:
        return False
    alpha = [c for c in line if c.isalpha()]
    if len(alpha) < 3:
        return False
    upper_ratio = sum(c.isupper() for c in alpha) / len(alpha)
    if upper_ratio < 0.8:
        return False
    low = line.strip().lower()
    if low in STOP_WORDS or _vocab_label(line) or low.startswith(STOP_PREFIXES):
        return False
    return True


@dataclass
class TrackEntry:
    file: str            # PDFファイル名
    path: str            # フルパス
    page: int            # 0始まりページ番号
    release: str         # "JAN26" など（不明時 ""）
    header: str          # "1 warm-up" など（原文、無い場合 ""）
    track_label: str     # "warm-up" など（見出しから番号/alt/bonusを除いた部分）
    is_alt: bool
    is_bonus: bool
    title: str           # 曲名（原文、抽出できない場合 ""）
    artist: str          # アーティスト（原文）
    duration_sec: Optional[int]
    norm_title: str = field(default="")
    norm_artist: str = field(default="")

    def __post_init__(self):
        self.norm_title = normalize(self.title)
        self.norm_artist = normalize(self.artist)

    @property
    def duration_str(self) -> str:
        if self.duration_sec is None:
            return "?"
        return f"{self.duration_sec // 60}:{self.duration_sec % 60:02d}"

    @property
    def display(self) -> str:
        """selectbox 等に表示する人間可読ラベル。"""
        tags = []
        if self.is_alt:
            tags.append("ALT")
        if self.is_bonus:
            tags.append("BONUS")
        tag = f" [{'/'.join(tags)}]" if tags else ""
        head = self.header or self.track_label or "?"
        title = self.title or "(曲名なし)"
        return (f"{self.release or '?'}{tag} {head} | {title} "
                f"({self.duration_str}) — {self.file} p.{self.page + 1}")


def _find_artist_duration(lines: List[str]):
    """アーティスト+曲長の行を探す。(index, artist, duration_sec) を返す。"""
    for i, line in enumerate(lines):
        m = ARTIST_DURATION_RE.match(line)
        if not m:
            continue
        artist = m.group("artist").strip()
        if JP_RE.search(artist) or "©" in artist or "mossa" in artist.lower():
            continue
        if re.fullmatch(r"[\d\s:./-]+", artist):
            continue
        low = artist.lower()
        if low.startswith(STOP_PREFIXES) or low in STOP_WORDS:
            continue
        return i, artist, int(m.group("min")) * 60 + int(m.group("sec"))
    return None, "", None


def _extract_title(lines: List[str], idx: int) -> str:
    """曲名を抽出する。新フォーマットはアーティスト行の上、旧Aは直下の大文字行。"""
    # 旧フォーマットA: 直後の大文字行
    if idx + 1 < len(lines) and _is_caps_title(lines[idx + 1]):
        return lines[idx + 1].strip()
    # 新フォーマット: 上方向に曲名断片を収集（最大3行、"or" はスキップ）
    frags: List[str] = []
    j = idx - 1
    while j >= 0 and len(frags) < 3:
        line = lines[j].strip()
        if line.lower() == "or":
            j -= 1
            continue
        if _looks_like_title_fragment(line):
            frags.insert(0, line)
            j -= 1
            continue
        break
    if frags:
        return " ".join(frags).strip()
    # フォールバック: 直後の行（数字だけの曲名 "2003" など大文字判定に掛からないケース）
    if idx + 1 < len(lines):
        nxt = lines[idx + 1].strip()
        low = nxt.lower()
        if (nxt and not JP_RE.search(nxt) and len(nxt) <= 65
                and low not in STOP_WORDS and not low.startswith(STOP_PREFIXES)
                and not _vocab_label(nxt) and "©" not in nxt
                and re.search(r"[a-zA-Z0-9]", nxt)):
            return nxt
    # 最終フォールバック: ページ先頭付近の大文字曲名行（旧フォーマットの変則配置）
    for k in range(min(8, idx)):
        if _is_caps_title(lines[k]):
            return lines[k].strip()
    return ""


def _find_header(lines: List[str], limit: int = 30):
    """トラック見出しを探す。(header, label, is_alt, is_bonus) を返す。"""
    scan = lines[:limit]
    # 新フォーマット: "1 warm-up" 形式（数字+小文字ラベルが同一行）
    for line in scan:
        m = TRACK_HEADER_RE.match(line.strip())
        if m:
            label = m.group("label").strip()
            if normalize(re.sub(r"^(alt|bonus)\s+", "", label, flags=re.IGNORECASE)) in TRACK_VOCAB:
                low = label.lower()
                return (line.strip(), re.sub(r"^(alt|bonus)\s+", "", label, flags=re.IGNORECASE),
                        low.startswith("alt"), low.startswith("bonus"))
    # 旧フォーマット: 語彙行（"Legs" / "Bonus MORE LEGS"）+ 隣接する番号行
    for i, line in enumerate(scan):
        label_line = _vocab_label(line)
        if not label_line or len(line) > 30:
            continue
        num = ""
        for k in (i - 1, i + 1):
            if 0 <= k < len(scan) and re.fullmatch(r"\d{1,2}", scan[k].strip()):
                num = scan[k].strip()
                break
        low = normalize(label_line)
        is_alt = low.startswith("alt ")
        is_bonus = low.startswith("bonus ")
        label = re.sub(r"^(alt|bonus)\s+", "", label_line, flags=re.IGNORECASE)
        header = f"{num} {label_line}".strip()
        return header, label, is_alt, is_bonus
    return "", "", False, False


def _extract_page_entry(path: str, page_no: int, lines: List[str]) -> Optional[TrackEntry]:
    """1ページ分の行テキストからトラック情報を抽出する。トラックページでなければ None。"""
    head_text = " ".join(lines[:12]).lower()
    if "key:" in " ".join(lines[:6]).lower() or "performed by" in head_text:
        return None

    release = ""
    m = RELEASE_RE.search(" ".join(lines[:4]))
    if m:
        release = (m.group(1) + m.group(2)).upper()

    idx, artist, duration = _find_artist_duration(lines)
    if idx is None:
        return None

    title = _extract_title(lines, idx)
    header, track_label, is_alt, is_bonus = _find_header(lines)
    if not title and not header:
        return None  # トラックページと判断できない

    # 見出しに現れない ALT/BONUS 表記の保険（曲名側に含まれるケースはない想定だが念のため）
    if not (is_alt or is_bonus) and header:
        low = header.lower()
        is_alt = is_alt or bool(re.search(r"\balt\b", low))
        is_bonus = is_bonus or "bonus" in low

    return TrackEntry(
        file=os.path.basename(path), path=path, page=page_no,
        release=release, header=header, track_label=track_label,
        is_alt=is_alt, is_bonus=is_bonus,
        title=title, artist=artist, duration_sec=duration,
    )


def build_index(pdf_dir: str) -> List[TrackEntry]:
    """ディレクトリ内の全PDFを走査してトラックインデックスを構築する。"""
    entries: List[TrackEntry] = []
    for name in sorted(os.listdir(pdf_dir)):
        if not name.lower().endswith(".pdf"):
            continue
        path = os.path.join(pdf_dir, name)
        try:
            doc = fitz.open(path)
        except Exception:
            continue
        for page_no in range(len(doc)):
            text = doc[page_no].get_text()
            lines = [l.strip() for l in text.split("\n") if l.strip()]
            if not lines:
                continue
            entry = _extract_page_entry(path, page_no, lines)
            if entry:
                entries.append(entry)
        doc.close()
    return entries


if __name__ == "__main__":
    import sys
    base = sys.argv[1] if len(sys.argv) > 1 else "master_pdfs"
    for prog in ("GP", "GF"):
        d = os.path.join(base, prog)
        if not os.path.isdir(d):
            continue
        idx = build_index(d)
        print(f"\n######## {prog}: {len(idx)} tracks ########")
        cur = None
        for e in idx:
            if e.file != cur:
                cur = e.file
                print(f"\n--- {e.file} ---")
            print(f"  p{e.page+1:>3} | {e.release:<5} | {e.header or '(no header)':<24} | "
                  f"{(e.title or '(no title)'):<48} | {e.artist:<42} | {e.duration_str}"
                  f"{' ALT' if e.is_alt else ''}{' BONUS' if e.is_bonus else ''}")
