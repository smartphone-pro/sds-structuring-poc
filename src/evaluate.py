"""抽出結果を正解（gold）と比べ、項目ごとの一致率を出す。あわせて検証器とエラー注入の結果を集計する。"""
from __future__ import annotations

import argparse
import re
from datetime import datetime

from .common import GOLD, OUT, norm, norm_loose, read_json, sample_ids, write_json
from .mutate import MUTATIONS, run_mutations
from .pdf_text import load_pages
from .validate import CAS_RE, validate

NUM_RE = re.compile(r"\d+(?:\.\d+)?")
CAT_RE = re.compile(r"区分\s*(\d[AB]?)")


def class_key(text: str) -> str:
    """GHS分類名の比較用キー。記号と空白だけを除き、経路（吸入：蒸気など）は残す。"""
    return re.sub(r"[()（）・、,，/／:：\-]", "", norm(text)).replace("及び", "").replace("又は", "")


def ghs_pairs(items) -> set[tuple[str, str]]:
    out = set()
    for g in items:
        for cat in CAT_RE.findall(norm(g["category"])):
            out.add((class_key(g["hazard_class"]), cat))
    return out


def law_key(text: str) -> str:
    t = norm_loose(text)
    return {"化学物質排出把握管理促進法": "PRTR法", "化管法": "PRTR法"}.get(t, t)


def prf(gold: set, pred: set) -> dict:
    tp = len(gold & pred)
    return {"tp": tp, "gold": len(gold), "pred": len(pred),
            "missing": sorted(map(str, gold - pred)), "extra": sorted(map(str, pred - gold))}


def strip_refs(text: str | None) -> str:
    """正解データの値から文献の表記（「: HSDB(2014)」「(Merck (14th, 2006))」など）を除く。"""
    t = norm(text or "")
    t = re.split(r"[:：]", t)[0]
    prev = None
    while prev != t:  # 年を含む括弧を内側から除く
        prev = t
        t = re.sub(r"\([^()]*(?:19|20)\d{2}[^()]*\)", "", t)
    return t


def first_value(text: str | None) -> str | None:
    m = re.search(r"-?\d+(?:\.\d+)?", norm(text or ""))
    return f"{float(m.group()):g}" if m else None


def un_set(text: str | None) -> set[str]:
    return set(re.findall(r"(?<!\d)\d{4}(?!\d)", norm(text or "")))


def nums(text: str | None) -> set[str]:
    return {f"{float(n):g}" for n in NUM_RE.findall(norm(text or ""))}


def flash_match(gold: str | None, pred: str | None) -> bool:
    """引火点：主な数値（符号つき）で比べる。数値がなければ表記の包含で比べる。"""
    g, p = strip_refs(gold), strip_refs(pred)
    gv, pv = first_value(g), first_value(p)
    if gv or pv:
        return gv == pv
    return bool(p) and (p in g or g in p) if g else not p


def compare(gold: dict, r: dict) -> dict:
    comps = r["composition"]["components"]
    pred_cas = {c for comp in comps for c in CAS_RE.findall(norm(comp["cas_number"] or ""))}
    gold_cas = {c for comp in gold["components"] for c in comp.get("cas_numbers", [])}

    # 含有量：CAS番号（なければ成分名）で成分を対応づけ、数値の集合で比べる
    conc_ok = conc_n = 0
    for g in gold["components"]:
        match = None
        for p in comps:
            p_cas = set(CAS_RE.findall(norm(p["cas_number"] or "")))
            if (set(g.get("cas_numbers", [])) & p_cas) or (not g.get("cas_numbers") and norm(g["name"]) in norm(p["name"])):
                match = p
                break
        conc_n += 1
        if match is None:
            continue
        pred_nums = {f"{float(v):g}" for v in (match["conc_min"], match["conc_max"]) if v is not None}
        if pred_nums == nums(g["concentration_text"]):
            conc_ok += 1

    def scalar(gv, pv, numeric=False):
        if numeric:
            return nums(gv) == nums(pv) if nums(gv) or nums(pv) else norm(gv) in norm(pv) or norm(pv) in norm(gv)
        if not gv:
            return not pv
        return bool(pv) and (norm_loose(gv) in norm_loose(pv) or norm_loose(pv) in norm_loose(gv))

    pred_sections = {s["number"] for s in r["sections"] if s["present"]}
    return {
        "product_name": scalar(gold["product_name"], r["identification"]["product_name"]["value"]),
        "signal_word": scalar(gold["signal_word"], r["hazards"]["signal_word"]["value"]),
        "un_number": un_set(gold["un_number"]) == un_set(r["transport"]["un_number"]["value"]),
        "flash_point": flash_match(gold["flash_point"], r["properties"]["flash_point"]["value"]),
        "sections": len(set(range(1, 17)) - (set(gold["sections_present"]) ^ pred_sections)),
        "concentration": {"ok": conc_ok, "n": conc_n},
        "cas": prf(gold_cas, pred_cas),
        "ghs": prf(ghs_pairs(gold["ghs_classifications"]), ghs_pairs(r["hazards"]["ghs_classifications"])),
        "regulations": prf({law_key(x["law"]) for x in gold["regulations"]},
                           {law_key(x["law"]) for x in r["regulations"] if x["applicable"]}),
    }


def aggregate(per_doc: dict) -> dict:
    agg = {}
    for key in ("product_name", "signal_word", "un_number", "flash_point"):
        vals = [d[key] for d in per_doc.values()]
        agg[key] = {"ok": sum(vals), "n": len(vals)}
    agg["sections"] = {"ok": sum(d["sections"] for d in per_doc.values()), "n": 16 * len(per_doc)}
    agg["concentration"] = {"ok": sum(d["concentration"]["ok"] for d in per_doc.values()),
                            "n": sum(d["concentration"]["n"] for d in per_doc.values())}
    for key in ("cas", "ghs", "regulations"):
        tp = sum(d[key]["tp"] for d in per_doc.values())
        g = sum(d[key]["gold"] for d in per_doc.values())
        p = sum(d[key]["pred"] for d in per_doc.values())
        agg[key] = {"tp": tp, "gold": g, "pred": p,
                    "precision": tp / p if p else None, "recall": tp / g if g else None}
    return agg


def stability(runs: list[str], sid: str) -> dict | None:
    """同じ入力を複数回実行したときに、主要項目の値が変わらなかった割合。"""
    recs = [OUT / "extract" / run / f"{sid}.json" for run in runs]
    recs = [read_json(p)["result"] for p in recs if p.exists()]
    if len(recs) < 2:
        return None

    def sig(r, meaning: bool):
        """meaning=True は正解との比較と同じ基準（出典表記・区切り記号の違いは同じとみなす）。
        meaning=False は表記そのものを比べる。"""
        flash = r["properties"]["flash_point"]["value"]
        un = r["transport"]["un_number"]["value"]
        laws = [law_key(x["law"]) for x in r["regulations"] if x["applicable"]]
        return {
            "product_name": norm(r["identification"]["product_name"]["value"]),
            "signal_word": norm(r["hazards"]["signal_word"]["value"]),
            "un_number": tuple(sorted(un_set(un))) if meaning else norm(un),
            "flash_point": (first_value(strip_refs(flash)) or re.sub(r"[(（].*$", "", strip_refs(flash))) if meaning else norm(flash),
            "cas": tuple(sorted(c for x in r["composition"]["components"] for c in CAS_RE.findall(norm(x["cas_number"] or "")))),
            "conc": tuple(sorted(((x["conc_min"], x["conc_max"]) for x in r["composition"]["components"]), key=str)),
            "ghs": tuple(sorted(ghs_pairs(r["hazards"]["ghs_classifications"]))),
            "laws": tuple(sorted(set(laws))) if meaning else tuple(sorted(laws)),
            "sections": tuple(sorted(s["number"] for s in r["sections"] if s["present"])),
        }

    def diff(meaning: bool) -> list[str]:
        sigs = [sig(r, meaning) for r in recs]
        return [k for k in sigs[0] if not all(x[k] == sigs[0][k] for x in sigs[1:])]

    changed, notation = diff(True), diff(False)
    fields = len(sig(recs[0], True))
    return {"runs": len(recs), "fields": fields, "unchanged": fields - len(changed),
            "changed": changed, "notation_changed": [k for k in notation if k not in changed]}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", default="run1")
    ap.add_argument("--stability-runs", nargs="*", default=[], help="再現性の確認に使う実行名（例: run1 run2 run3）")
    args = ap.parse_args()

    per_doc, checks, mutations, stab = {}, {}, {}, {}
    for sid in sample_ids():
        src = OUT / "extract" / args.run / f"{sid}.json"
        if not src.exists():
            print(f"skip  {sid}（抽出結果なし）")
            continue
        r = read_json(src)["result"]
        pages = load_pages(sid)
        per_doc[sid] = compare(read_json(GOLD / f"{sid}.json"), r)
        checks[sid] = validate(r, pages)
        mutations[sid] = run_mutations(r, pages)
        if args.stability_runs:
            stab[sid] = stability(args.stability_runs, sid)

    mut_agg = {}
    for key, (label, _) in MUTATIONS.items():
        rows = [m for ms in mutations.values() for m in ms if m["mutation"] == key and m["applicable"]]
        mut_agg[key] = {"label": label, "n": len(rows), "detected": sum(1 for m in rows if m["detected"])}

    summary = {
        "run": args.run,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "documents": len(per_doc),
        "accuracy": aggregate(per_doc) if per_doc else {},
        "validation": {sid: v["summary"] for sid, v in checks.items()},
        "mutation": mut_agg,
        "stability": stab,
        "per_doc": per_doc,
    }
    write_json(OUT / "eval" / args.run / "summary.json", summary)
    write_json(OUT / "eval" / args.run / "validation.json", checks)
    write_json(OUT / "eval" / args.run / "mutations.json", mutations)

    a = summary["accuracy"]
    if a:
        print(f"documents={len(per_doc)}")
        for k in ("product_name", "signal_word", "un_number", "flash_point", "sections", "concentration"):
            print(f"  {k:14s} {a[k]['ok']}/{a[k]['n']}")
        for k in ("cas", "ghs", "regulations"):
            print(f"  {k:14s} precision={a[k]['precision']:.3f} recall={a[k]['recall']:.3f} ({a[k]['tp']}/{a[k]['gold']})")
        tot = sum(m["n"] for m in mut_agg.values())
        det = sum(m["detected"] for m in mut_agg.values())
        print(f"  mutation      detected {det}/{tot}")


if __name__ == "__main__":
    main()
