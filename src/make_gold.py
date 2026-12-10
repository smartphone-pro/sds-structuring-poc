"""モデルSDSのHTMLの表構造から、比較用の正解データ（gold）を機械的に作る。

LLMは使わない。表の見出しラベルで値を取り出すだけの決定的な処理にする。
自作の架空SDSの正解は data/synthetic/<id>.gold.json に手で書いてあり、それをコピーする。
"""
from __future__ import annotations

import re
import shutil
import unicodedata

from bs4 import BeautifulSoup

from .common import GOLD, NEGATIVE_VALUES, RAW, SYNTH, load_sources, write_json

FULLWIDTH_DIGITS = str.maketrans("０１２３４５６７８９", "0123456789")
CATEGORY_RE = re.compile(r"区分\s*[0-9０-９A-Za-zＡ-Ｚ]")
CAS_RE = re.compile(r"\b\d{2,7}-\d{2}-\d\b")


def cell_texts(tr) -> list[str]:
    return [c.get_text(" ", strip=True) for c in tr.find_all(["td", "th"])]


def section_tables(soup) -> dict[int, list[list[str]]]:
    """各表の1行目の「１．…」から項番号を読み、項番号→行のリストにする。"""
    out: dict[int, list[list[str]]] = {}
    current = None
    for table in soup.find_all("table"):
        rows = [cell_texts(tr) for tr in table.find_all("tr")]
        if not rows or not rows[0]:
            continue
        head = rows[0][0].translate(FULLWIDTH_DIGITS)
        m = re.match(r"^\s*(\d{1,2})\s*[．.]", head)
        if m:
            current = int(m.group(1))
            out.setdefault(current, []).extend(rows[1:])
        elif current is not None:
            # 見出しのない表は直前の項の続き（古い書式のモデルSDS）
            out[current].extend(rows)
    return out


def labeled(rows: list[list[str]]) -> list[tuple[str, str]]:
    """（ラベル, 値）の組。ラベルが空の行は直前のラベルの続きとして扱う。"""
    pairs: list[tuple[str, str]] = []
    last = ""
    for r in rows:
        if len(r) < 2:
            continue
        label = r[0].strip()
        value = " ".join(x for x in r[1:] if x).strip()
        if label:
            last = label
        if value:
            pairs.append((last, value))
    return pairs


def first(pairs, *keys) -> str | None:
    for label, value in pairs:
        nl = unicodedata.normalize("NFKC", label)
        if any(k in nl for k in keys):
            return value
    return None


def ghs_from_rows(rows: list[list[str]]) -> list[dict]:
    """「分類名 | 区分」の行を取り出す。区分外・分類できない等は含めない。"""
    out = []
    for r in rows:
        cells = [c for c in r]
        if len(cells) < 3:
            continue
        cls, cat = cells[-2].strip(), cells[-1].strip()
        if not cls or not CATEGORY_RE.search(cat):
            continue
        out.append({"hazard_class": cls, "category": cat})
    return out


def regulations(rows: list[list[str]]) -> list[dict]:
    out = []
    for label, value in labeled(rows):
        nl = unicodedata.normalize("NFKC", label)
        if len(nl) > 30 or "最新情報" in value and not label:
            continue
        if any(v in value for v in NEGATIVE_VALUES) and len(value) < 12:
            continue
        if not any(nl.endswith(s) for s in ("法", "法)", "法）", "規則", "条例")) and "法" not in nl:
            continue
        out.append({"law": label, "category": value})
    # 同じ法令は1つにまとめる
    merged: dict[str, dict] = {}
    for r in out:
        merged.setdefault(r["law"], {"law": r["law"], "category": ""})
        merged[r["law"]]["category"] = (merged[r["law"]]["category"] + " " + r["category"]).strip()
    return list(merged.values())


def gold_from_model_sds(raw: bytes) -> dict:
    soup = BeautifulSoup(raw.decode("cp932", errors="replace"), "html.parser")
    sec = section_tables(soup)
    s1, s3, s9, s14 = (labeled(sec.get(n, [])) for n in (1, 3, 9, 14))
    s2_pairs = labeled(sec.get(2, []))
    return {
        "sections_present": sorted(sec.keys()),
        "product_name": first(s1, "化学品の名称", "化学品等の名称", "化学物質等の名称", "製品名"),
        "signal_word": first(s2_pairs, "注意喚起語"),
        "ghs_classifications": ghs_from_rows(sec.get(2, [])),
        "components": [{
            "name": first(s3, "化学名", "一般名"),
            "cas_number": first(s3, "CAS"),
            "cas_numbers": CAS_RE.findall(unicodedata.normalize("NFKC", first(s3, "CAS") or "")),
            "concentration_text": first(s3, "濃度", "含有量"),
            "kashinho_no": first(s3, "化審法"),
            "anei_no": first(s3, "安衛法"),
        }],
        "flash_point": first(s9, "引火点"),
        "un_number": "、".join(v for l, v in s14 if "国連番号" in unicodedata.normalize("NFKC", l) or "UN番号" in l) or None,
        "regulations": regulations(sec.get(15, [])),
    }


def main() -> None:
    GOLD.mkdir(parents=True, exist_ok=True)
    for row in load_sources():
        sid = row["id"]
        dest = GOLD / f"{sid}.json"
        if row["URL"].startswith("http"):
            write_json(dest, gold_from_model_sds((RAW / f"{sid}.html").read_bytes()))
        else:
            shutil.copy(SYNTH / f"{sid}.gold.json", dest)
        print(f"gold  {sid}")


if __name__ == "__main__":
    main()
