"""PDFからページ番号つきでテキストを取り出す。"""
from __future__ import annotations

import logging
from pathlib import Path

import pdfplumber

from .common import PDF, TEXT, fix_chars, sample_ids

logging.getLogger("pdfminer").setLevel(logging.ERROR)


def extract_pages(pdf_path: Path) -> list[str]:
    pages = []
    with pdfplumber.open(pdf_path) as pdf:
        for page in pdf.pages:
            pages.append(page.extract_text(layout=False) or "")
    return pages


def as_marked_text(pages: list[str]) -> str:
    """LLMへ渡す形式。ページの境目に目印を入れて、根拠のページ番号を答えられるようにする。"""
    return "\n".join(f"<<<PAGE {i}>>>\n{t}" for i, t in enumerate(pages, start=1))


def load_pages(sid: str) -> list[str]:
    import json
    path = TEXT / f"{sid}.json"
    if not path.exists():
        pages = extract_pages(PDF / f"{sid}.pdf")
        TEXT.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(pages, ensure_ascii=False), encoding="utf-8")
    # PDF由来の康熙部首（⽇など）・CJK部首補助（⻩など）・全角英数字をそろえる
    return [fix_chars(p) for p in json.loads(path.read_text(encoding="utf-8"))]


def main() -> None:
    for sid in sample_ids():
        pages = load_pages(sid)
        print(f"text  {sid}: {len(pages)} pages, {sum(map(len, pages))} chars")


if __name__ == "__main__":
    main()
