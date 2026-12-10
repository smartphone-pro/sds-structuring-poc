"""共通の設定と文字列の正規化。"""
from __future__ import annotations

import csv
import json
import re
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
RAW = DATA / "raw"
PDF = DATA / "pdf"
TEXT = DATA / "text"
GOLD = DATA / "gold"
SYNTH = DATA / "synthetic"
OUT = ROOT / "out"
SCHEMA_PATH = ROOT / "schema" / "sds16.schema.json"

SECTION_TITLES = {
    1: "化学品及び会社情報",
    2: "危険有害性の要約",
    3: "組成及び成分情報",
    4: "応急措置",
    5: "火災時の措置",
    6: "漏出時の措置",
    7: "取扱い及び保管上の注意",
    8: "ばく露防止及び保護措置",
    9: "物理的及び化学的性質",
    10: "安定性及び反応性",
    11: "有害性情報",
    12: "環境影響情報",
    13: "廃棄上の注意",
    14: "輸送上の注意",
    15: "適用法令",
    16: "その他の情報",
}

NEGATIVE_VALUES = ("該当しない", "非該当", "該当なし", "対象外")

_DASHES = dict.fromkeys(map(ord, "‐‑‒–—―−ー－"), "-")

# NFKC でも直らない「CJK部首補助」の文字（PDFのフォント由来で混ざる）と波ダッシュをそろえる
_CJK_FIX = str.maketrans({
    "⻩": "黄", "⻑": "長", "⻝": "食", "⻄": "西", "⻘": "青", "⻭": "歯", "⻤": "鬼",
    "⻲": "亀", "⻆": "角", "⻨": "麦", "⻫": "斉", "⻯": "竜", "⻳": "亀", "⺟": "母",
    "⺠": "民", "⻖": "阝", "〜": "~", "～": "~", "〰": "~",
})


_HYPHENS = dict.fromkeys(map(ord, "‐‑‒–—―−"), "-")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def fix_chars(text: str) -> str:
    """表示用の文字の正規化（空白は残す）。
    PDFのテキストには、制御文字（\x01 など）・康熙部首・CJK部首補助・ハイフンの異体が混ざるため、ここでそろえる。"""
    t = _CONTROL.sub(" ", text)
    return unicodedata.normalize("NFKC", t).translate(_CJK_FIX).translate(_HYPHENS)


def norm(text: str | None) -> str:
    """比較用の正規化。全角半角をそろえ、空白をすべて除く。"""
    if not text:
        return ""
    t = fix_chars(text)
    t = re.sub(r"\s+", "", t)
    return t


def norm_loose(text: str | None) -> str:
    """法令名・分類名の比較用。括弧内の補足と記号を除く。"""
    t = norm(text)
    t = re.sub(r"[（(][^）)]*[）)]", "", t)
    t = t.translate(_DASHES)
    t = re.sub(r"[・、,。:：/／\-]", "", t)
    return t


def load_sources() -> list[dict]:
    with open(DATA / "sources.csv", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def sample_ids() -> list[str]:
    return [r["id"] for r in load_sources()]


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
