"""抽出結果の品質チェック（AIの出力をそのまま信用しないための検証器）。

判定は3段階。
  NG     : 明らかな誤り・欠落。人の修正が必要
  要確認 : 誤りの可能性がある。人が原文と見比べて確認する
  OK     : 機械的なチェックをすべて通過

規則（README の品質基準と同じ番号）
  R1 16項目の有無
  R2 必須項目の欠落
  R3 CAS番号の形式とチェックディジット
  R4 含有量の範囲（0〜100%、下限≦上限、下限の合計≦100%）
  R5 国連番号の形式
  R6 根拠の照合（根拠が原文にあるか、値が根拠の中にあるか、ページ番号が合うか）
  R7 GHS分類と絵表示の整合（GHSの一般則による目安）
"""
from __future__ import annotations

import argparse
import re

import jsonschema

from .common import OUT, SCHEMA_PATH, fix_chars, norm, norm_loose, read_json, sample_ids, write_json
from .pdf_text import load_pages

NG, CHECK = "NG", "要確認"
CAS_RE = re.compile(r"\d{2,7}-\d{2}-\d")
CAT_RE = re.compile(r"区分\s*(\d)\s*([AB])?")


def cas_ok(cas: str) -> bool:
    digits = cas.replace("-", "")
    body, check = digits[:-1], int(digits[-1])
    return sum(int(d) * (i + 1) for i, d in enumerate(reversed(body))) % 10 == check


def expected_pictograms(hazard_class: str, category: str) -> set[str]:
    """区分から期待される絵表示（取り違えが起きやすい主要なものだけを見る）。"""
    c = norm(hazard_class)
    cats = {m.group(1) for m in CAT_RE.finditer(norm(category))}
    exp: set[str] = set()
    if re.search(r"引火性|可燃性|自然発火|自己発熱|水反応|自己反応", c):
        exp.add("炎")
    if "金属腐食" in c or (("皮膚腐食" in c or "皮膚刺激" in c) and "1" in cats) or ("眼" in c and "1" in cats):
        exp.add("腐食性")
    if "急性毒性" in c and cats & {"1", "2", "3"}:
        exp.add("どくろ")
    if re.search(r"呼吸器感作|変異原|発がん|生殖毒性|吸引性", c) or ("特定標的臓器" in c and cats & {"1", "2"}):
        exp.add("健康有害性")
    if "水生環境" in c and (("急性" in c or "短期" in c) and "1" in cats or ("長期" in c or "慢性" in c) and cats & {"1", "2"}):
        exp.add("環境")
    return exp


_WORD_CHAR = r"[ァ-ヶーｦ-ﾟA-Za-z0-9\-]"


def name_as_word(name: str, evidence: str) -> bool:
    """成分名が、根拠の中で独立した語として現れるか（前後がカタカナ・英数字・ハイフンでない）。
    PDFの改行は空白とみなす。括弧内の補足（英名など）は省いて照合する。"""
    core = re.sub(r"[（(][^）)]*[）)]", "", fix_chars(name)).strip()
    core = re.sub(r"\s+", "", core)
    if not core:
        return True
    text = fix_chars(evidence)
    pattern = r"\s*".join(map(re.escape, core))
    for m in re.finditer(pattern, text):
        before = text[m.start() - 1] if m.start() > 0 else " "
        after = text[m.end()] if m.end() < len(text) else " "
        if not re.match(_WORD_CHAR, before) and not re.match(_WORD_CHAR, after):
            return True
    return False


def contains_split(hay: str, needle: str, min_len: int = 8) -> bool:
    """needle が hay の中にあるか。2段組みのPDFでは隣の列の文字が途中に1か所はさまるため、
    8文字以上の値に限り「前半…（はさまり）…後半」の形も一致とみなす。前半・後半はそれぞれ2文字以上。"""
    if needle in hay:
        return True
    if len(needle) < min_len:
        return False
    for k in range(2, len(needle) - 1):
        i = hay.find(needle[:k])
        if i >= 0 and hay.find(needle[k:], i + k) >= 0:
            return True
    return False


def find_quote(text_n: str, evidence: str) -> int:
    """根拠の引用を原文（正規化済み）から探し、位置を返す（なければ -1）。
    2段組みのPDFでは、改行の位置に隣の列の文字がはさまる。引用がその部分を除いてつないでいる場合に限り、
    引用の改行で前後に分け、前半の直後40文字以内に後半があれば一致とみなす（前後とも8文字以上）。"""
    ev = norm(evidence)
    i = text_n.find(ev)
    if i >= 0:
        return i
    lines = fix_chars(evidence).split("\n")
    for k in range(1, len(lines)):
        pre, post = norm("".join(lines[:k])), norm("".join(lines[k:]))
        if len(pre) < 8 or len(post) < 8:
            continue
        start = text_n.find(pre)
        while start >= 0:
            end = start + len(pre)
            if text_n.find(post, end, end + 40 + len(post)) >= 0:
                return start
            start = text_n.find(pre, start + 1)
    return -1


class Checker:
    def __init__(self, result: dict, pages: list[str]):
        self.r = result
        self.pages_n = [norm(p) for p in pages]
        self.all_n = "".join(self.pages_n)
        self.findings: list[dict] = []
        self.evidence_total = 0
        self.evidence_found = 0

    def add(self, rule: str, level: str, path: str, message: str) -> None:
        self.findings.append({"rule": rule, "level": level, "path": path, "message": message})

    # R6 根拠の照合
    def ground(self, path: str, evidence: str | None, page: int | None, values: list[str | None],
               label: str | None = None, label_scope: str = "near") -> None:
        """values は根拠の引用の中に必ずあるべき値（数字・区分・成分名など）。
        label は表の見出し語（法令名・GHS分類名）。表では見出し語が別の行・別のセルにあるため、
        引用の直前（near：60文字以内）または同じ項の中（section15：第15項の先頭から引用まで）にあれば一致とみなす。
        括弧内の補足（単回ばく露 など）は見出し語の照合では除く。"""
        if not evidence:
            if any(values):
                self.add("R6", CHECK, path, "値があるのに根拠の引用がない")
            return
        self.evidence_total += 1
        ev = norm(evidence)
        idx = find_quote(self.all_n, evidence)
        if idx < 0:
            self.add("R6", CHECK, path, "根拠の引用が原文に見つからない（言い換え・創作の可能性）")
            return
        self.evidence_found += 1
        if page and 1 <= page <= len(self.pages_n) and find_quote(self.pages_n[page - 1], evidence) < 0:
            # ページをまたぐ引用は、前後のページを連結して確認する
            joined = "".join(self.pages_n[max(0, page - 2): page + 1])
            if find_quote(joined, evidence) < 0:
                self.add("R6", CHECK, path, f"根拠はあるが {page} ページではない")
        for v in values:
            if v and not contains_split(ev, norm(v)):
                self.add("R6", CHECK, path, f"値「{v}」が根拠の引用の中にない")
        if label:
            if label_scope == "section15":
                start = self.all_n.rfind("適用法令", 0, idx)  # 第15項の見出し
                region = self.all_n[max(0, start): idx + len(ev)]
            else:
                region = self.all_n[max(0, idx - 60): idx + len(ev)]
            if not contains_split(norm_loose(region), norm_loose(label)):
                self.add("R6", CHECK, path, f"見出し「{label}」が根拠の近くにない")

    def field(self, path: str, f: dict) -> None:
        self.ground(path, f.get("evidence"), f.get("page"), [f.get("value")])

    def run(self) -> dict:
        r = self.r
        # R0 スキーマ
        try:
            jsonschema.validate(r, read_json(SCHEMA_PATH))
        except jsonschema.ValidationError as e:
            self.add("R0", NG, "/".join(map(str, e.absolute_path)), f"スキーマ違反: {e.message[:80]}")

        # R1 16項目
        present = {s["number"] for s in r.get("sections", []) if s.get("present")}
        for n in range(1, 17):
            if n not in present:
                self.add("R1", NG, f"sections/{n}", f"第{n}項が文書にない")

        # R2 必須項目
        ident, haz, comp = r["identification"], r["hazards"], r["composition"]
        if not ident["product_name"]["value"]:
            self.add("R2", NG, "identification/product_name", "製品名がない")
        if not comp["components"]:
            self.add("R2", NG, "composition/components", "成分が1つもない")
        if not haz["ghs_classifications"]:
            self.add("R2", CHECK, "hazards/ghs_classifications", "GHS分類が空（分類対象外の製品か確認）")
        elif not haz["signal_word"]["value"]:
            self.add("R2", CHECK, "hazards/signal_word", "GHS分類があるのに注意喚起語がない")
        if not r["regulations"]:
            self.add("R2", CHECK, "regulations", "適用法令が空")

        # 各項目の根拠
        for key in ("product_name", "supplier", "recommended_use"):
            self.field(f"identification/{key}", ident[key])
        self.field("hazards/signal_word", haz["signal_word"])
        self.field("composition/substance_or_mixture", comp["substance_or_mixture"])
        for key in ("physical_state", "flash_point"):
            self.field(f"properties/{key}", r["properties"][key])
        for key in ("un_number", "un_class", "packing_group"):
            self.field(f"transport/{key}", r["transport"][key])
        for i, g in enumerate(haz["ghs_classifications"]):
            cat = CAT_RE.search(norm(g["category"]))
            self.ground(f"hazards/ghs_classifications/{i}", g["evidence"], g["page"],
                        [cat.group(0) if cat else g["category"]], label=g["hazard_class"])
        for i, law in enumerate(r["regulations"]):
            self.ground(f"regulations/{i}", law["evidence"], law["page"], [], label=law["law"], label_scope="section15")
        for i, s in enumerate(r.get("other_sections", [])):
            self.ground(f"other_sections/{i}", s.get("evidence"), s.get("page"), [])

        # R3 CAS番号 と R4 含有量
        mins = []
        for i, c in enumerate(comp["components"]):
            path = f"composition/components/{i}"
            cas_found = CAS_RE.findall(norm(c["cas_number"] or ""))
            self.ground(path, c["evidence"], c["page"], [c["name"]] + cas_found)
            if c["evidence"] and c["name"] and norm(c["name"]) in norm(c["evidence"]) \
                    and not name_as_word(c["name"], c["evidence"]):
                # 「ベンゼン」が「メチルベンゼン」の一部として見つかる、のような一致は認めない
                self.add("R6", CHECK, path, f"成分名「{c['name']}」が根拠の中で別の語の一部としてしか現れない")
            if c["cas_number"] is None:
                self.add("R3", CHECK, path, f"{c['name']}: CAS番号がない（営業秘密などの理由か確認）")
            elif not cas_found:
                self.add("R3", NG, path, f"{c['name']}: CAS番号の形式が不正「{c['cas_number']}」")
            for cas in cas_found:
                if not cas_ok(cas):
                    self.add("R3", NG, path, f"{c['name']}: CAS番号 {cas} のチェックディジットが合わない（原文の誤記の可能性）")
            lo, hi = c["conc_min"], c["conc_max"]
            for v in (lo, hi):
                if v is not None and not 0 <= v <= 100:
                    self.add("R4", NG, path, f"{c['name']}: 含有量 {v}% が0〜100%の範囲外")
            if lo is not None and hi is not None and lo > hi:
                self.add("R4", NG, path, f"{c['name']}: 含有量の下限 {lo}% が上限 {hi}% を超えている")
            if lo is None and hi is None and re.search(r"\d", c["concentration_text"] or ""):
                self.add("R4", CHECK, path, f"{c['name']}: 含有量の表記「{c['concentration_text']}」を数値にできていない")
            if lo is not None:
                mins.append(lo)
        if sum(mins) > 100.5:
            self.add("R4", NG, "composition/components", f"含有量の下限の合計が {sum(mins):g}% で100%を超える")

        # R5 国連番号
        un = r["transport"]["un_number"]["value"]
        if un:
            nums = re.findall(r"(?<!\d)\d{4}(?!\d)", norm(un))
            if not nums or re.sub(r"\D", "", norm(un)) == "" or (len(nums) == 1 and len(re.sub(r"\D", "", norm(un))) != 4):
                self.add("R5", NG, "transport/un_number", f"国連番号「{un}」が4桁の数字ではない")
            elif len(set(nums)) > 1:
                self.add("R5", CHECK, "transport/un_number", f"国連番号が複数ある（{'、'.join(dict.fromkeys(nums))}）。濃度などの条件で異なるため、製品に当てはまるものを確認")

        # R7 GHS分類と絵表示
        pics = {norm(p) for p in haz["pictograms"]}
        if haz["ghs_classifications"] and not pics:
            self.add("R7", CHECK, "hazards/pictograms", "GHS分類があるのに絵表示が取り出されていない")
        elif pics:
            expected = set()
            for g in haz["ghs_classifications"]:
                expected |= expected_pictograms(g["hazard_class"], g["category"])
            for e in sorted(expected):
                if not any(e in p for p in pics):
                    self.add("R7", CHECK, "hazards/pictograms", f"分類から「{e}」の絵表示が想定されるが、記載がない")

        counts = {NG: 0, CHECK: 0}
        for f in self.findings:
            counts[f["level"]] += 1
        return {
            "findings": self.findings,
            "summary": {
                "NG": counts[NG], "要確認": counts[CHECK],
                "evidence_total": self.evidence_total, "evidence_found": self.evidence_found,
            },
        }


def validate(result: dict, pages: list[str]) -> dict:
    return Checker(result, pages).run()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", default="run1")
    args = ap.parse_args()
    for sid in sample_ids():
        src = OUT / "extract" / args.run / f"{sid}.json"
        if not src.exists():
            continue
        v = validate(read_json(src)["result"], load_pages(sid))
        write_json(OUT / "validate" / args.run / f"{sid}.json", v)
        s = v["summary"]
        print(f"check {sid}: NG={s['NG']} 要確認={s['要確認']} 根拠一致={s['evidence_found']}/{s['evidence_total']}")


if __name__ == "__main__":
    main()
