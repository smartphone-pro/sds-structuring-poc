"""SDSのHTMLを、実務で受け取るPDFに近い形に変換する。

モデルSDS：サイトの見出しやボタンを除き、本文の表だけを残す。絵表示の画像は代替テキストに置き換える。
自作の架空SDS：そのまま印刷する。
変換にはローカルの Chrome のヘッドレス印刷を使う（外部サービスには送らない）。
"""
from __future__ import annotations

import os
import subprocess
import tempfile
from pathlib import Path

from bs4 import BeautifulSoup

from .common import PDF, RAW, SYNTH, load_sources

CHROME = os.environ.get(
    "CHROME_PATH", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
)

PRINT_CSS = """
@page { size: A4; margin: 14mm 12mm; }
body { font-family: "Hiragino Sans", "Yu Gothic", sans-serif; font-size: 9pt; color: #111; }
table { width: 100%; border-collapse: collapse; margin: 0 0 4mm; }
td, th { border: 1px solid #999; padding: 2px 4px; vertical-align: top; }
.doc-title { font-size: 15pt; font-weight: bold; text-align: center; margin: 0 0 2mm; }
.doc-note { font-size: 8pt; color: #444; text-align: right; }
"""


def clean_model_sds(raw_html: bytes) -> str:
    soup = BeautifulSoup(raw_html.decode("cp932", errors="replace"), "html.parser")
    sheet = soup.find(id="gmsds_sheet2") or soup.body
    for tag in sheet.find_all(["script", "style", "input", "form", "noscript"]):
        tag.decompose()
    for img in sheet.find_all("img"):
        alt = (img.get("alt") or "").strip()
        img.replace_with(f"［絵表示：{alt}］" if alt and alt != "構造式" else "")
    for a in sheet.find_all("a"):
        a.unwrap()
    for tag in sheet.find_all(True):
        for attr in ("style", "class", "id", "width", "bgcolor"):
            tag.attrs.pop(attr, None)
    return (
        "<!DOCTYPE html><html lang='ja'><head><meta charset='utf-8'>"
        f"<style>{PRINT_CSS}</style></head><body>{sheet.decode_contents()}</body></html>"
    )


def print_pdf(html: str, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", suffix=".html", delete=False, encoding="utf-8") as f:
        f.write(html)
        tmp = f.name
    try:
        subprocess.run(
            [CHROME, "--headless=new", "--disable-gpu", "--no-pdf-header-footer",
             f"--print-to-pdf={dest}", f"file://{tmp}"],
            check=True, capture_output=True, timeout=120,
        )
    finally:
        os.unlink(tmp)


def main() -> None:
    for row in load_sources():
        sid = row["id"]
        dest = PDF / f"{sid}.pdf"
        if row["URL"].startswith("http"):
            src = RAW / f"{sid}.html"
            if not src.exists():
                print(f"missing {sid}: 先に fetch を実行してください")
                continue
            html = clean_model_sds(src.read_bytes())
        else:
            html = (SYNTH / f"{sid}.html").read_text(encoding="utf-8")
        print_pdf(html, dest)
        print(f"pdf   {sid} -> {dest.relative_to(PDF.parent.parent)}")


if __name__ == "__main__":
    main()
