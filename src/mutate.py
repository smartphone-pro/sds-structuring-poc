"""エラー注入テスト：抽出結果にわざと誤りを入れ、検証器が見つけられるかを測る。

AIが起こしやすい誤り（値の取り違え、根拠の創作、項目の取りこぼし）と、
SDS原文の不備（CAS番号の誤記など）を想定した10種類を用意している。
"""
from __future__ import annotations

import copy
import re
from typing import Callable

from .validate import CAS_RE, cas_ok, expected_pictograms, validate

Mutation = Callable[[dict], "tuple[str, str] | None"]  # 変更した場所（path）と期待する規則。対象がなければ None


def m_cas_digit(r):
    for i, c in enumerate(r["composition"]["components"]):
        cas = CAS_RE.findall(c["cas_number"] or "")
        if cas and cas_ok(cas[0]):
            wrong = cas[0][:-1] + str((int(cas[0][-1]) + 1) % 10)
            c["cas_number"] = c["cas_number"].replace(cas[0], wrong)
            return f"composition/components/{i}", "R3"
    return None


def m_drop_section(r):
    for s in r["sections"]:
        if s["number"] == 9 and s["present"]:
            s["present"] = False
            return "sections/9", "R1"
    return None


def m_fabricated_evidence(r):
    f = r["identification"]["product_name"]
    if not f["evidence"]:
        return None
    f["evidence"] = f["evidence"] + "（改訂版）"
    return "identification/product_name", "R6"


def m_value_not_in_evidence(r):
    f = r["transport"]["un_number"]
    if f["value"] and re.search(r"\d", f["value"]) and f["evidence"]:
        f["value"] = re.sub(r"\d", lambda m: str((int(m.group()) + 3) % 10), f["value"], count=1)
        return "transport/un_number", "R6"
    return None


def m_conc_out_of_range(r):
    for i, c in enumerate(r["composition"]["components"]):
        if c["conc_min"] is not None and c["conc_max"] is not None and c["conc_min"] < c["conc_max"]:
            c["conc_min"], c["conc_max"] = c["conc_max"], c["conc_min"]
            return f"composition/components/{i}", "R4"
    for i, c in enumerate(r["composition"]["components"]):
        if c["conc_min"] is not None:
            c["conc_min"] = c["conc_min"] * 10 + 100
            return f"composition/components/{i}", "R4"
    return None


def m_un_format(r):
    f = r["transport"]["un_number"]
    if not f["value"]:
        return None
    f["value"] = "UN12"
    return "transport/un_number", "R5"


def m_missing_product_name(r):
    r["identification"]["product_name"]["value"] = None
    r["identification"]["product_name"]["evidence"] = None
    return "identification/product_name", "R2"


def m_ghs_category(r):
    for i, g in enumerate(r["hazards"]["ghs_classifications"]):
        m = re.search(r"区分\s*(\d)", g["category"])
        if m:
            new = "3" if m.group(1) != "3" else "1"
            g["category"] = g["category"][: m.start(1)] + new + g["category"][m.end(1):]
            return f"hazards/ghs_classifications/{i}", "R6"
    return None


def m_pictogram_dropped(r):
    expected = set()
    for g in r["hazards"]["ghs_classifications"]:
        expected |= expected_pictograms(g["hazard_class"], g["category"])
    pics = r["hazards"]["pictograms"]
    for e in sorted(expected):
        hit = [p for p in pics if e in p]
        if hit:
            r["hazards"]["pictograms"] = [p for p in pics if p not in hit]
            return "hazards/pictograms", "R7"
    return None


def m_component_swapped(r):
    comps = r["composition"]["components"]
    if not comps:
        return None
    comps[0]["name"] = "ベンゼン" if "ベンゼン" not in comps[0]["name"] else "エタノール"
    return "composition/components/0", "R6"


MUTATIONS: dict[str, tuple[str, Mutation]] = {
    "cas_digit": ("CAS番号の1桁違い", m_cas_digit),
    "drop_section": ("項目（第9項）の取りこぼし", m_drop_section),
    "fabricated_evidence": ("原文にない根拠の創作", m_fabricated_evidence),
    "value_not_in_evidence": ("国連番号の数字違い", m_value_not_in_evidence),
    "conc_out_of_range": ("含有量の上下逆転・範囲外", m_conc_out_of_range),
    "un_format": ("国連番号の形式違い", m_un_format),
    "missing_product_name": ("製品名の欠落", m_missing_product_name),
    "ghs_category": ("GHS区分の数字違い", m_ghs_category),
    "pictogram_dropped": ("絵表示の取りこぼし", m_pictogram_dropped),
    "component_swapped": ("成分名の取り違え", m_component_swapped),
}


def _keys(findings, rule):
    return {(f["path"], f["message"]) for f in findings if f["rule"] == rule}


def run_mutations(result: dict, pages: list[str]) -> list[dict]:
    base = validate(result, pages)["findings"]
    rows = []
    for key, (label, fn) in MUTATIONS.items():
        r = copy.deepcopy(result)
        target = fn(r)
        if target is None:
            rows.append({"mutation": key, "label": label, "applicable": False, "detected": None})
            continue
        path, rule = target
        after = validate(r, pages)["findings"]
        new = _keys(after, rule) - _keys(base, rule)
        detected = any(p == path or p.startswith(path) or path.startswith(p) for p, _ in new)
        rows.append({"mutation": key, "label": label, "applicable": True, "detected": detected,
                     "rule": rule, "path": path})
    return rows
