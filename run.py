"""SDS構造化PoC の実行入口。

  uv run python run.py prepare                         サンプル取得、PDF化、正解データ作成、テキスト抽出（Claude不要）
  uv run python run.py extract [--backend B] [--run X]  Claude で抽出
        --backend api          Claude API（ANTHROPIC_API_KEY が必要）
        --backend claude-code  Claude Code のヘッドレス実行（Claude Code のログインを使う）
  uv run python run.py report  [--run X]               検証・正解との比較・エラー注入・HTMLレポート（Claude不要）
  uv run python run.py all                             上の3つを順に実行
"""
import argparse
import subprocess
import sys

NO_ARGS = ["src.fetch_samples", "src.render_pdf", "src.make_gold", "src.pdf_text"]
STEPS = {
    "prepare": NO_ARGS,
    "extract": ["src.extract"],
    "report": ["src.validate", "src.evaluate", "src.report"],
}


def main() -> None:
    ap = argparse.ArgumentParser(usage=__doc__)
    ap.add_argument("command", choices=[*STEPS, "all"])
    ap.add_argument("--run", default="run1")
    ap.add_argument("--backend", default="api", choices=["api", "claude-code"])
    args = ap.parse_args()
    for name in (list(STEPS) if args.command == "all" else [args.command]):
        for mod in STEPS[name]:
            print(f"== {mod}")
            extra = [] if mod in NO_ARGS else ["--run", args.run]
            if mod == "src.extract":
                extra += ["--backend", args.backend]
            subprocess.run([sys.executable, "-m", mod, *extra], check=True)


if __name__ == "__main__":
    main()
