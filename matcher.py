"""OCRで読み取ったセットリストの各曲を、PDFインデックスの候補ページに割り当てる。"""
import re
from dataclasses import dataclass, field
from typing import List, Optional

from rapidfuzz import fuzz

from pdf_index import TrackEntry, normalize, RELEASE_RE


@dataclass
class SetlistItem:
    """スクリーンショットから読み取った1曲分の情報。"""
    track_no: Optional[int] = None   # 左端のトラック番号（重複排除キー）
    track_label: str = ""            # "CHEST" / "BONUS MORE LEGS" / "[P:30-1/45-1] (JAN26)" 等
    title: str = ""                  # "Bloom"
    artist: str = ""                 # "Cheat Codes & Train"
    duration_sec: Optional[int] = None

    @property
    def wants_alt(self) -> bool:
        return bool(re.search(r"\balt\b", self.track_label, re.IGNORECASE))

    @property
    def wants_bonus(self) -> bool:
        return "bonus" in self.track_label.lower()

    @property
    def release_hint(self) -> str:
        m = RELEASE_RE.search(self.track_label)
        return (m.group(1) + m.group(2)).upper() if m else ""

    @property
    def duration_str(self) -> str:
        if self.duration_sec is None:
            return "?"
        return f"{self.duration_sec // 60}:{self.duration_sec % 60:02d}"


@dataclass
class MatchResult:
    item: SetlistItem
    candidates: List[TrackEntry] = field(default_factory=list)  # スコア降順
    scores: List[float] = field(default_factory=list)

    @property
    def best(self) -> Optional[TrackEntry]:
        return self.candidates[0] if self.candidates else None

    @property
    def confident(self) -> bool:
        """自動選択を信頼してよいか（閾値以上かつ2位と明確な差）。"""
        if not self.scores:
            return False
        if self.scores[0] < 70:
            return False
        if len(self.scores) > 1 and self.scores[0] - self.scores[1] < 5:
            return False
        return True


def _duration_score(a: Optional[int], b: Optional[int]) -> float:
    if a is None or b is None:
        return 50.0  # 不明時は中立
    diff = abs(a - b)
    if diff <= 2:
        return 100.0
    if diff <= 5:
        return 80.0
    if diff <= 10:
        return 40.0
    return 0.0


def score_entry(item: SetlistItem, entry: TrackEntry) -> float:
    """0-100 のスコア。曲名・曲長を主、アーティスト・トラック名・リリースを補助に。"""
    q_title = normalize(item.title)
    q_artist = normalize(item.artist)

    if q_title and entry.norm_title:
        title_s = fuzz.token_set_ratio(q_title, entry.norm_title)
    elif q_title and not entry.norm_title:
        # 曲名テキストのないPDF（OCT22等）: アーティストで代替評価
        title_s = fuzz.token_set_ratio(q_artist, entry.norm_artist) if q_artist else 0
    else:
        title_s = 0

    artist_s = fuzz.token_set_ratio(q_artist, entry.norm_artist) if q_artist and entry.norm_artist else 50
    dur_s = _duration_score(item.duration_sec, entry.duration_sec)

    label_q = normalize(re.sub(r"\[.*?\]|\(.*?\)", " ", item.track_label))
    label_q = re.sub(r"^\d+\s*", "", label_q).strip()
    if label_q and (entry.track_label or entry.header):
        target = normalize(f"{'alt ' if entry.is_alt else ''}{'bonus ' if entry.is_bonus else ''}{entry.track_label or entry.header}")
        label_s = fuzz.token_set_ratio(label_q, target)
    else:
        label_s = 50

    score = 0.45 * title_s + 0.15 * artist_s + 0.20 * dur_s + 0.10 * label_s

    # リリースタグ（スクショに (JAN26) 等が写っていた場合）
    rel = item.release_hint
    if rel:
        score += 5 if entry.release == rel else -5

    # ALT/BONUS の整合
    if item.wants_alt != entry.is_alt:
        score -= 8
    if item.wants_bonus != entry.is_bonus:
        score -= 8
    if item.wants_alt and entry.is_alt:
        score += 5
    if item.wants_bonus and entry.is_bonus:
        score += 5

    return max(0.0, min(100.0, score + 10))  # +10: 重み合計0.9のかさ上げ


def match_item(item: SetlistItem, index: List[TrackEntry], top_n: int = 5) -> MatchResult:
    scored = sorted(((score_entry(item, e), e) for e in index),
                    key=lambda t: t[0], reverse=True)[:top_n]
    return MatchResult(item=item,
                       candidates=[e for _, e in scored],
                       scores=[round(s, 1) for s, _ in scored])


def match_setlist(items: List[SetlistItem], index: List[TrackEntry], top_n: int = 5) -> List[MatchResult]:
    return [match_item(it, index, top_n) for it in items]


if __name__ == "__main__":
    # スクリーンショット2枚の実セットリスト（GP、5リリース混在）で検証
    from pdf_index import build_index
    idx = build_index("master_pdfs/GP")
    tests = [
        SetlistItem(1, "/ 60] [P:30-1 / 45-1] (JAN26)", "Bloom", "Cheat Codes & Train", 254),
        SetlistItem(2, "0] [P:30-2 / 45-2] (JAN26)", "Unbreakable", "Escape the Fate", 325),
        SetlistItem(3, "CHEST", "Energy", "CRMNL", 282),
        SetlistItem(4, "BACK & LEGS", "TATTOO", "Loreen", 332),
        SetlistItem(5, "TRICEPS", "Freak 54 (Freak Out)", "Pitbull & Nile Rodgers", None),
        SetlistItem(6, "6 BICEPS [O:60] (JAN26)", "Fighter", "Royal Deluxe", 258),
        SetlistItem(7, "BONUS MORE LEGS", "HOW YOU LOVE ME", "3LAU feat. Bright Lights", 289),
        SetlistItem(8, "8 SHOULDERS (JUL25) [60]", "GIMME BASS", "OUTSIDERS", 257),
        SetlistItem(9, "CORE", "WATCH ME", "Yes, Yes, No, Maybe", 278),
        SetlistItem(10, "RECOVERY", "HOLD MY HAND", "Lady Gaga", 257),
    ]
    expected = ["GP_Jan26.pdf p.2", "GP_Jan26.pdf p.3", "GP_Oct24.pdf p.9",
                "GP_Apr24.pdf p.9", "GP_Oct24.pdf p.11", "GP_Jan26.pdf p.7",
                "GP_JAN23.pdf p.17", "GP_Jul25.pdf p.15", "GP_Apr24.pdf p.14",
                "GP_APR23.pdf p.15"]
    ok = 0
    for it, exp in zip(tests, expected):
        r = match_item(it, idx)
        got = f"{r.best.file} p.{r.best.page + 1}"
        mark = "✓" if got == exp else "✗"
        ok += got == exp
        conf = "確信" if r.confident else "要確認"
        print(f"{mark} #{it.track_no:>2} {it.title:<22} → {r.best.display}  [score {r.scores[0]}, {conf}]")
        if got != exp:
            for s, c in zip(r.scores, r.candidates):
                print(f"      {s:>5} {c.display}")
    print(f"\n{ok}/{len(tests)} 正解")
