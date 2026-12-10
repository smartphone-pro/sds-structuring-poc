"""data/sources.csv のモデルSDSを取得する（原本はリポジトリに含めない）。"""
from __future__ import annotations

import time
import urllib.request

from .common import RAW, load_sources


def main() -> None:
    RAW.mkdir(parents=True, exist_ok=True)
    for row in load_sources():
        if not row["URL"].startswith("http"):
            continue
        dest = RAW / f"{row['id']}.html"
        if dest.exists():
            print(f"skip  {row['id']}（取得済み）")
            continue
        req = urllib.request.Request(row["URL"], headers={"User-Agent": "sds-poc/0.1"})
        with urllib.request.urlopen(req, timeout=30) as r:
            body = r.read()
        dest.write_bytes(body)
        print(f"saved {row['id']} {len(body)} bytes")
        time.sleep(1)  # 公開サイトに負荷をかけない


if __name__ == "__main__":
    main()
