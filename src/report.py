"""検証結果を1枚のHTML（サーバ不要）にまとめる。

モデルSDSの原文は利用条件に配慮してレポートに含めない（根拠の短い引用と出典URLのみ）。
架空SDSは原文を含め、根拠の位置をハイライトできるようにする。
"""
from __future__ import annotations

import argparse
import json

from .common import OUT, load_sources, read_json
from .pdf_text import load_pages

TEMPLATE = r"""<!DOCTYPE html>
<html lang="ja">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>SDS構造化PoC 検証レポート</title>
<style>
:root { --ink:#1f2933; --sub:#52606d; --line:#d9e2ec; --bg:#f7f9fb; --accent:#0f5c4d; --ng:#b42318; --ck:#9a6700; --ok:#0f7b3e; }
* { box-sizing:border-box; }
body { margin:0; font-family:"Hiragino Sans","Yu Gothic","Noto Sans JP",sans-serif; color:var(--ink); background:var(--bg); font-size:13px; line-height:1.55; }
header { background:#fff; border-bottom:1px solid var(--line); padding:14px 22px; }
h1 { margin:0; font-size:19px; color:#0f3d35; }
.meta { color:var(--sub); font-size:12px; margin-top:2px; }
main { padding:16px 22px 40px; max-width:1500px; margin:0 auto; }
.kpis { display:grid; grid-template-columns:repeat(auto-fit,minmax(170px,1fr)); gap:12px; margin-bottom:14px; }
.kpi { background:#fff; border:1px solid var(--line); border-radius:8px; padding:10px 14px; }
.kpi .v { font-size:22px; font-weight:700; color:#0f3d35; }
.kpi .l { color:var(--sub); font-size:12px; }
.grid2 { display:grid; grid-template-columns:1.2fr 1fr; gap:14px; margin-bottom:14px; }
.card { background:#fff; border:1px solid var(--line); border-radius:8px; padding:12px 14px; }
.card h2 { font-size:14px; margin:0 0 8px; color:#0f3d35; }
table { width:100%; border-collapse:collapse; }
th, td { border-bottom:1px solid var(--line); padding:5px 6px; text-align:left; vertical-align:top; }
th { color:var(--sub); font-weight:600; font-size:12px; background:#fafbfc; }
td.num { text-align:right; font-variant-numeric:tabular-nums; white-space:nowrap; }
.bar { height:6px; background:#e4e7eb; border-radius:3px; overflow:hidden; margin-top:3px; }
.bar i { display:block; height:100%; background:var(--accent); }
.explorer { display:grid; grid-template-columns:230px 1fr 1fr; gap:14px; align-items:start; }
.docs { background:#fff; border:1px solid var(--line); border-radius:8px; overflow:hidden; position:sticky; top:10px; }
.doc { padding:8px 12px; border-bottom:1px solid var(--line); cursor:pointer; }
.doc:hover { background:#f0f4f8; } .doc.sel { background:#e6f2ee; border-left:3px solid var(--accent); }
.doc .n { font-weight:600; } .doc .s { font-size:11px; color:var(--sub); }
.badge { display:inline-block; border-radius:10px; padding:0 7px; font-size:11px; font-weight:600; margin-left:3px; }
.b-NG { background:#fdecea; color:var(--ng); } .b-CK { background:#fff4dc; color:var(--ck); } .b-OK { background:#e7f6ec; color:var(--ok); }
.detail h3 { font-size:13px; margin:14px 0 6px; color:#0f3d35; }
.detail h3:first-child { margin-top:0; }
tr.pick { cursor:pointer; } tr.pick:hover { background:#f0f4f8; } tr.cur { background:#e6f2ee; }
.ev { color:var(--sub); font-size:12px; }
.finding { padding:4px 0; border-bottom:1px dashed var(--line); }
.src { background:#fff; border:1px solid var(--line); border-radius:8px; padding:10px 12px; position:sticky; top:10px; max-height:92vh; overflow:auto; }
.src pre { white-space:pre-wrap; font-family:inherit; font-size:12px; margin:0; }
.src mark { background:#ffe58f; padding:0 1px; }
.pg { color:#9aa5b1; font-size:11px; display:block; margin:8px 0 2px; border-top:1px solid var(--line); padding-top:4px; }
.note { color:var(--sub); font-size:12px; }
.diff b { font-weight:600; }
header { position:relative; }
.author { position:absolute; right:22px; top:16px; color:var(--sub); font-size:12px; }
.mark { position:fixed; right:12px; bottom:8px; color:#9aa5b1; font-size:11px; pointer-events:none; z-index:10; }
</style>
</head>
<body>
<header>
  <h1>SDS構造化PoC 検証レポート</h1>
  <div class="meta" id="meta"></div>
</header>
<div id="authorMark"></div>
<main>
  <div class="kpis" id="kpis"></div>
  <div class="grid2">
    <div class="card"><h2>正解データとの一致（項目別）</h2><table id="acc"></table>
      <p class="note">正解データは、モデルSDSのHTMLの表構造から機械的に作成（架空SDSは作成者が記入）。一致率は本PoCの10件での実測値です。</p></div>
    <div class="card"><h2>エラー注入テスト（検証器が誤りを見つけられるか）</h2><table id="mut"></table>
      <p class="note">抽出結果にわざと誤りを1つずつ入れ、検証器が該当箇所を指摘できた割合です。</p></div>
  </div>
  <div class="explorer">
    <div class="docs" id="docs"></div>
    <div class="card detail" id="detail"></div>
    <div class="src" id="src"></div>
  </div>
</main>
<script id="data" type="application/json">__DATA__</script>
<script>
const D = JSON.parse(document.getElementById('data').textContent);
const esc = s => String(s ?? '').replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const pct = (a,b) => b ? Math.round(a*1000/b)/10 + '%' : '-';
const S = D.summary, A = S.accuracy;
// 作成者の表示は --author を指定したときだけ（公開リポジトリには名前を入れない）
if (D.author) {
  const ym = S.generated_at.slice(0,7).split('-');
  document.querySelector('header').insertAdjacentHTML('beforeend', `<div class="author">作成：${esc(D.author)}</div>`);
  document.getElementById('authorMark').outerHTML =
    `<div class="mark">SDS構造化PoC／作成：${esc(D.author)}／${ym[0]}年${Number(ym[1])}月</div>`;
}
// claude-opus-5-5 → Claude Opus 5.5
const modelName = m => m.replace(/^claude-([a-z]+)-(\d+)-(\d+)$/, (_, f, a, b) => `Claude ${f[0].toUpperCase()}${f.slice(1)} ${a}.${b}`);

document.getElementById('meta').textContent =
  `抽出モデル ${modelName(D.model)}／対象 ${S.documents}件（モデルSDS ${D.counts.model}件、架空SDS ${D.counts.synthetic}件）／作成 ${S.generated_at.slice(0,10)}`;

let evT=0, evF=0, ng=0, ck=0;
for (const v of Object.values(S.validation)) { evT+=v.evidence_total; evF+=v.evidence_found; ng+=v.NG; ck+=v['要確認']; }
let mT=0, mD=0; for (const m of Object.values(S.mutation)) { mT+=m.n; mD+=m.detected; }
const kp = [
  [pct(evF,evT), `根拠の引用が原文と一致（${evF}/${evT}）`],
  [pct(mD,mT), `エラー注入の検出（${mD}/${mT}）`],
  [ng, '検証器の判定 NG（人の修正が必要）'],
  [ck, '検証器の判定 要確認（人が原文と照合）'],
];
if (S.stability && Object.keys(S.stability).length) {
  let sU=0, sF=0, sN=0, runs=0;
  for (const v of Object.values(S.stability)) { if (!v) continue; sU+=v.unchanged; sF+=v.fields; sN+=v.notation_changed.length; runs=v.runs; }
  kp.push([pct(sU,sF), `${runs}回実行で主要項目の値が同じ（${sU}/${sF}、表記の揺れ ${sN}件）`]);
}
document.getElementById('kpis').innerHTML = kp.map(([v,l]) => `<div class="kpi"><div class="v">${v}</div><div class="l">${esc(l)}</div></div>`).join('');

const accRows = [
  ['製品名', A.product_name], ['注意喚起語', A.signal_word], ['国連番号', A.un_number], ['引火点', A.flash_point],
  ['16項目の有無', A.sections], ['含有量（数値）', A.concentration],
];
let h = '<tr><th>項目</th><th class="num">一致</th><th style="width:34%">一致率</th></tr>';
for (const [l,a] of accRows) h += `<tr><td>${l}</td><td class="num">${a.ok}/${a.n}</td><td>${pct(a.ok,a.n)}<div class="bar"><i style="width:${a.n?a.ok*100/a.n:0}%"></i></div></td></tr>`;
for (const [l,k] of [['CAS番号','cas'],['GHS分類（分類×区分）','ghs'],['適用法令（法令名）','regulations']]) {
  const a = A[k];
  h += `<tr><td>${l}</td><td class="num">${a.tp}/${a.gold}</td><td>再現率 ${pct(a.tp,a.gold)}／適合率 ${pct(a.tp,a.pred)}<div class="bar"><i style="width:${a.gold?a.tp*100/a.gold:0}%"></i></div></td></tr>`;
}
document.getElementById('acc').innerHTML = h;

h = '<tr><th>注入した誤り</th><th class="num">検出</th><th style="width:30%">検出率</th></tr>';
for (const m of Object.values(S.mutation)) h += `<tr><td>${esc(m.label)}</td><td class="num">${m.detected}/${m.n}</td><td>${pct(m.detected,m.n)}<div class="bar"><i style="width:${m.n?m.detected*100/m.n:0}%"></i></div></td></tr>`;
document.getElementById('mut').innerHTML = h;

function level(findings, path) {
  const fs = findings.filter(f => f.path === path || f.path.startsWith(path + '/'));
  if (fs.some(f => f.level === 'NG')) return 'NG';
  if (fs.length) return '要確認';
  return 'OK';
}
const badge = lv => `<span class="badge b-${lv==='NG'?'NG':lv==='OK'?'OK':'CK'}">${lv}</span>`;

function docList(sel) {
  document.getElementById('docs').innerHTML = D.docs.map(d => {
    const v = S.validation[d.id];
    return `<div class="doc ${d.id===sel?'sel':''}" data-id="${d.id}"><div class="n">${esc(d.name)}</div>
      <div class="s">${esc(d.kind)} ${v.NG?`<span class="badge b-NG">NG ${v.NG}</span>`:''}${v['要確認']?`<span class="badge b-CK">要確認 ${v['要確認']}</span>`:''}${!v.NG&&!v['要確認']?'<span class="badge b-OK">OK</span>':''}</div></div>`;
  }).join('');
  document.querySelectorAll('.doc').forEach(e => e.onclick = () => show(e.dataset.id));
}

function nfkc(s) { return s.normalize('NFKC'); }
function highlight(text, ev) {
  if (!ev) return null;
  const map = [], chars = [];
  for (let i = 0; i < text.length; i++) { const c = nfkc(text[i]); if (/\s/.test(c)) continue; for (const x of c) { chars.push(x); map.push(i); } }
  const hay = chars.join(''), needle = nfkc(ev).replace(/\s+/g, '');
  const k = hay.indexOf(needle);
  if (k < 0) return null;
  return [map[k], map[k + needle.length - 1] + 1];
}

function showSource(d, ev, page) {
  const box = document.getElementById('src');
  if (!d.pages) {
    box.innerHTML = `<h3 style="margin:0 0 6px;font-size:13px">原文</h3><p class="note">モデルSDSの原文は、利用条件に配慮して本レポートに含めていません。出典で確認できます。<br><a href="${esc(d.url)}" target="_blank" rel="noopener">${esc(d.url)}</a></p>` +
      (ev ? `<p><b>根拠の引用</b>（${page ?? '-'}ページ）<br>${esc(ev)}</p>` : '');
    return;
  }
  let out = '', hit = null;
  d.pages.forEach((t, i) => {
    let body = esc(t);
    if (ev && !hit) { const r = highlight(t, ev); if (r) { hit = i; body = esc(t.slice(0,r[0])) + '<mark id="hl">' + esc(t.slice(r[0],r[1])) + '</mark>' + esc(t.slice(r[1])); } }
    out += `<span class="pg">${i+1}ページ</span>${body}`;
  });
  box.innerHTML = `<h3 style="margin:0 0 6px;font-size:13px">原文（PDFから取り出したテキスト）</h3><pre>${out}</pre>` +
    (ev && hit === null ? `<p class="note" style="color:var(--ck)">この根拠の引用は原文に見つかりません。</p>` : '');
  const m = document.getElementById('hl'); if (m) m.scrollIntoView({block:'center'});
}

function show(id) {
  docList(id);
  const d = D.docs.find(x => x.id === id), r = d.result, F = d.findings, P = S.per_doc[id];
  const rows = [];
  const fld = (label, path, f) => rows.push({label, path, value: f.value, ev: f.evidence, page: f.page});
  fld('製品名', 'identification/product_name', r.identification.product_name);
  fld('供給者', 'identification/supplier', r.identification.supplier);
  fld('注意喚起語', 'hazards/signal_word', r.hazards.signal_word);
  fld('単一・混合物', 'composition/substance_or_mixture', r.composition.substance_or_mixture);
  fld('物理状態', 'properties/physical_state', r.properties.physical_state);
  fld('引火点', 'properties/flash_point', r.properties.flash_point);
  fld('国連番号', 'transport/un_number', r.transport.un_number);
  fld('国連分類', 'transport/un_class', r.transport.un_class);
  r.composition.components.forEach((c,i) => rows.push({label:'成分', path:`composition/components/${i}`,
    value:`${c.name}／CAS ${c.cas_number ?? 'なし'}／${c.concentration_text ?? '-'}`, ev:c.evidence, page:c.page}));
  r.hazards.ghs_classifications.forEach((g,i) => rows.push({label:'GHS分類', path:`hazards/ghs_classifications/${i}`, value:`${g.hazard_class} ${g.category}`, ev:g.evidence, page:g.page}));
  rows.push({label:'絵表示', path:'hazards/pictograms', value: r.hazards.pictograms.join('、') || 'なし', ev:null, page:null});
  r.regulations.forEach((x,i) => rows.push({label:'適用法令', path:`regulations/${i}`, value:`${x.law}：${x.category}${x.applicable?'':'（該当しない）'}`, ev:x.evidence, page:x.page}));

  let t = `<h3>抽出結果と判定（行を押すと根拠を表示）</h3><table><tr><th style="width:68px">項目</th><th>値</th><th style="width:58px">判定</th><th style="width:32px">頁</th></tr>`;
  rows.forEach((x,i) => { t += `<tr class="pick" data-i="${i}"><td>${x.label}</td><td>${esc(x.value ?? '記載なし')}<div class="ev">${esc(x.ev ?? '')}</div></td><td>${badge(level(F, x.path))}</td><td>${x.page ?? ''}</td></tr>`; });
  t += '</table>';

  const miss = r.sections.filter(s => !s.present).map(s => `第${s.number}項`);
  t += `<h3>16項目の有無</h3><p>${miss.length ? '見つからない項目：' + miss.join('、') : '16項目すべてあり'}</p>`;
  t += `<h3>検証器の指摘（${F.length}件）</h3>` + (F.length ? F.map(f => `<div class="finding">${badge(f.level)} <b>${f.rule}</b> ${esc(f.message)} <span class="ev">${esc(f.path)}</span></div>`).join('') : '<p>指摘なし</p>');

  const diff = (label, x) => (x.missing.length || x.extra.length) ? `<div class="finding"><b>${label}</b> 取りこぼし：${esc(x.missing.join('、') || 'なし')}／余分：${esc(x.extra.join('、') || 'なし')}</div>` : '';
  const dd = diff('CAS番号', P.cas) + diff('GHS分類', P.ghs) + diff('適用法令', P.regulations);
  const sc = [['製品名',P.product_name],['注意喚起語',P.signal_word],['国連番号',P.un_number],['引火点',P.flash_point]].filter(x=>!x[1]).map(x=>x[0]);
  t += `<h3>正解データとの差</h3><div class="diff">${dd}${sc.length?`<div class="finding"><b>不一致の項目</b> ${sc.join('、')}</div>`:''}${P.concentration.ok<P.concentration.n?`<div class="finding"><b>含有量</b> ${P.concentration.ok}/${P.concentration.n} 件一致</div>`:''}${!dd&&!sc.length&&P.concentration.ok===P.concentration.n?'<p>差なし</p>':''}</div>`;
  if (d.note) t += `<p class="note">${esc(d.note)}</p>`;

  const det = document.getElementById('detail'); det.innerHTML = t;
  det.querySelectorAll('tr.pick').forEach(tr => tr.onclick = () => {
    det.querySelectorAll('tr.cur').forEach(x => x.classList.remove('cur')); tr.classList.add('cur');
    const x = rows[+tr.dataset.i]; showSource(d, x.ev, x.page);
  });
  showSource(d, null, null);
}
show(D.docs[0].id);
</script>
</body>
</html>
"""


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", default="run1")
    ap.add_argument("--author", default=None, help="レポートに表示する作成者名（省略時は表示しない）")
    args = ap.parse_args()
    ev_dir = OUT / "eval" / args.run
    summary = read_json(ev_dir / "summary.json")
    checks = read_json(ev_dir / "validation.json")
    docs, model, backend, counts = [], "", "api", {"model": 0, "synthetic": 0}
    for row in load_sources():
        sid = row["id"]
        if sid not in summary["per_doc"]:
            continue
        rec = read_json(OUT / "extract" / args.run / f"{sid}.json")
        model = rec["model"]
        backend = rec.get("backend", "api")
        synthetic = not row["URL"].startswith("http")
        counts["synthetic" if synthetic else "model"] += 1
        gold_note = None
        if synthetic:
            g = read_json(OUT.parent / "data" / "gold" / f"{sid}.json")
            gold_note = g.get("_note")
        docs.append({
            "id": sid,
            "name": row["物質名"] + ("（架空）" if synthetic else ""),
            "kind": "架空SDS" if synthetic else "モデルSDS",
            "url": row["URL"],
            "result": rec["result"],
            "findings": checks[sid]["findings"],
            "pages": load_pages(sid) if synthetic else None,
            "note": gold_note,
        })
    data = {"summary": summary, "docs": docs, "model": model, "backend": backend, "counts": counts, "author": args.author}
    payload = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    out = OUT / "report.html" if args.run != "fixture" else OUT / "report_fixture.html"
    out.write_text(TEMPLATE.replace("__DATA__", payload), encoding="utf-8")
    print(f"report -> {out}")


if __name__ == "__main__":
    main()
