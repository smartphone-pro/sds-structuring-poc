"""検証器の単体テスト。API を呼ばずに実行できる。

fixtures/MIX-B.extract.json は、架空SDS「MIX-B」を人が原文どおりに抽出した結果。
MIX-B には意図的な不備（第12項の欠落、CAS番号の誤記）があり、検証器はその2件だけを NG にするのが正しい。
"""
import copy
import json
from pathlib import Path

import pytest

from src.common import norm
from src.mutate import MUTATIONS, run_mutations
from src.pdf_text import load_pages
from src.validate import cas_ok, validate

FIX = json.loads((Path(__file__).parent / "fixtures" / "MIX-B.extract.json").read_text(encoding="utf-8"))
PAGES = load_pages("MIX-B")


def test_cas_check_digit():
    assert cas_ok("7732-18-5")
    assert cas_ok("108-88-3")
    assert not cas_ok("141-43-6")


def test_norm_handles_pdf_artifacts():
    assert norm("作成⽇ 2001") == norm("作成日2001")  # 康熙部首
    assert norm("微⻩色") == norm("微黄色")  # CJK部首補助
    assert norm("AL\x01-5") == norm("AL‐5")  # 制御文字とハイフンの異体


def test_fixture_flags_only_intended_defects():
    v = validate(FIX, PAGES)
    flags = {(f["rule"], f["level"], f["path"]) for f in v["findings"]}
    assert flags == {
        ("R1", "NG", "sections/12"),
        ("R3", "NG", "composition/components/1"),
    }
    assert v["summary"]["evidence_found"] == v["summary"]["evidence_total"]


@pytest.mark.parametrize("key", list(MUTATIONS))
def test_each_mutation_is_detected(key):
    rows = {r["mutation"]: r for r in run_mutations(copy.deepcopy(FIX), PAGES)}
    row = rows[key]
    if not row["applicable"]:
        pytest.skip("この文書には対象の項目がない")
    assert row["detected"], row


def test_component_name_must_be_a_whole_word():
    from src.validate import name_as_word
    assert name_as_word("トルエン", "化学名又は一般名 トルエン\n別名 1-メチルベンゼン")
    assert name_as_word("2-アミノエタノール", "2-アミノエタ\nノール(CAS 141-43-6)")
    # 別の物質名の一部としてしか現れない場合は一致とみなさない
    assert not name_as_word("ベンゼン", "別名 トルオール、1-メチルベンゼン")
    assert not name_as_word("ベンゼン", "別名 ジメチルベンゼン (Dimethylbenzene)")


def test_two_column_interleave_is_tolerated_only_for_long_values():
    from src.validate import contains_split
    assert contains_split("化学物質排出把握管理促特定第一種指定化学物質進法", "化学物質排出把握管理促進法")
    assert not contains_split("国連番号1294", "1295")
    assert not contains_split("区分2", "区分3")


def test_quote_may_skip_one_interleaved_fragment_at_a_line_break():
    from src.common import norm
    from src.validate import find_quote
    text = norm("魚類 (カダヤシ)の45日間NOEC (成\n害性 長期 長)(pH6.0)= 0.025 mg/L であることから")
    assert find_quote(text, "魚類 (カダヤシ)の45日間NOEC (成\n長)(pH6.0)= 0.025 mg/L") >= 0
    # 改行のない付け足し（創作）は一致としない
    assert find_quote(text, "魚類 (カダヤシ)の45日間NOEC（改訂版）") < 0
