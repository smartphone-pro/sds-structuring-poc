"""PDFのテキストを Claude に渡し、16項目をJSONスキーマどおりに取り出す。

実行方法は2つ。指示文・JSONスキーマ・モデルは共通。
  --backend api          Claude API（Anthropic SDK）。キーは環境変数 ANTHROPIC_API_KEY から読む
  --backend claude-code  Claude Code のヘッドレス実行（claude -p）。Claude Code のログインを使う
どちらもコードやファイルにキーを書かない。
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

import anthropic

from .common import OUT, SCHEMA_PATH, read_json, sample_ids, write_json
from .pdf_text import as_marked_text, load_pages

MODEL = "claude-opus-5-5"
PROMPT_VERSION = "v2"  # v1: 初版 / v2: 根拠の範囲（改行・表の行またぎ）、複数のCAS番号・国連番号の扱いを追記

SYSTEM_PROMPT = """あなたは化学品の安全データシート（SDS）から情報を取り出す担当です。
入力は PDF から取り出したテキストで、ページの境目に <<<PAGE n>>> の目印があります。
JIS Z 7253 の16項目に沿って、指定のJSONスキーマで出力してください。

守ること
1. 文書に書かれていることだけを取り出す。推測や一般知識で補わない。記載がなければ null にする。
2. 文書の誤りを直さない。CAS番号や数値が誤っていそうでも、原文どおりに写す（誤りの検出は別の工程で行う）。
3. evidence には、値の根拠となる原文の連続した一部を、一字一句そのまま写す。要約・言い換え・語順の入れ替えをしない。表の1行分程度の短さにし、値そのものを含める。
4. page には evidence があるページ番号を入れる。
5. GHS分類は、区分が付いているものだけを入れる。「区分外」「分類できない」「分類対象外」「分類実施中」は入れない。1つの分類に複数の区分があるときは、category に原文どおりまとめて書く。
6. 含有量は concentration_text に原文表記を入れ、conc_min・conc_max に%の数値を入れる。「99%以上」は下限のみ、「残部」「情報なし」は両方 null。
7. 第15項の法令は、該当しないと書かれたものも含めてすべて入れ、applicable で区別する。
8. sections は第1項から第16項まで必ず16件にする。文書にない項目は present を false にする。
9. evidence は値の全体を含む範囲にする。PDFの改行や表の折り返しで値が途切れていても、途中で切らずに続けて引用する。
10. 成分の evidence は、成分名からCAS番号まで（近くにあれば含有量も）を含む範囲を引用する。表で行が分かれているときは、間の行も含めて続けて引用してよい。
11. CAS番号の欄に複数の番号（異性体など）があれば、cas_number に原文どおりすべて入れる。
12. 国連番号や国連分類が条件ごとに複数あるときは、value にすべて書き、evidence はそれらが並ぶ範囲を引用する。
"""


def build_messages(sid: str) -> list[dict]:
    text = as_marked_text(load_pages(sid))
    return [{
        "role": "user",
        "content": f"次のSDSから情報を取り出してください。\n\n<document id=\"{sid}\">\n{text}\n</document>",
    }]


def user_prompt(sid: str) -> str:
    return build_messages(sid)[0]["content"]


def find_claude_cli() -> str:
    path = os.environ.get("CLAUDE_CLI") or shutil.which("claude")
    if path:
        return path
    app = Path.home() / "Library/Application Support/Claude/claude-code-fixed"
    for cand in sorted(app.glob("*/claude.app/Contents/MacOS/claude")):
        return str(cand)
    raise SystemExit("claude コマンドが見つかりません。環境変数 CLAUDE_CLI にパスを指定してください。")


def extract_one_claude_code(sid: str, effort: str) -> dict:
    """Claude Code を道具なし・MCPなし・空のフォルダで動かし、JSONスキーマ指定の出力だけを受け取る。"""
    schema = read_json(SCHEMA_PATH)
    cmd = [
        find_claude_cli(), "-p",
        "--output-format", "json",
        "--model", MODEL,
        "--effort", effort,
        "--tools", "",
        "--strict-mcp-config",
        "--no-session-persistence",
        "--system-prompt", SYSTEM_PROMPT,
        "--json-schema", json.dumps(schema, ensure_ascii=False),
    ]
    env = {k: v for k, v in os.environ.items() if k != "ANTHROPIC_API_KEY"}  # Claude Code のログインを使う
    started = time.time()
    with tempfile.TemporaryDirectory() as empty:  # プロジェクトの設定やメモを読み込ませない
        proc = subprocess.run(cmd, input=user_prompt(sid), capture_output=True, text=True,
                              cwd=empty, env=env, timeout=1800)
    try:
        out = json.loads(proc.stdout)
    except json.JSONDecodeError:
        raise RuntimeError(f"{sid}: claude の出力を読めません（終了コード {proc.returncode}）: {proc.stderr[-300:]}")
    if out.get("is_error") or out.get("subtype") != "success" or out.get("structured_output") is None:
        raise RuntimeError(f"{sid}: 抽出に失敗しました（{out.get('subtype')}）: {str(out.get('result'))[:300]}")
    usage = out.get("usage", {})
    return {
        "id": sid,
        "backend": "claude-code",
        "prompt_version": PROMPT_VERSION,
        "model": next(iter(out.get("modelUsage", {})), MODEL),
        "effort": effort,
        "extracted_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "elapsed_sec": round(time.time() - started, 1),
        "usage": {
            "input_tokens": usage.get("input_tokens", 0) + usage.get("cache_creation_input_tokens", 0)
                            + usage.get("cache_read_input_tokens", 0),
            "output_tokens": usage.get("output_tokens", 0),
            "num_turns": out.get("num_turns"),
        },
        "result": out["structured_output"],
    }


def extract_one(client: anthropic.Anthropic, sid: str, effort: str) -> dict:
    schema = read_json(SCHEMA_PATH)
    started = time.time()
    with client.beta.messages.stream(
        model=MODEL,
        max_tokens=64000,
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",  # 安全側の判定で断られた場合はAPI側で別モデルに切り替える
        system=[{"type": "text", "text": SYSTEM_PROMPT, "cache_control": {"type": "ephemeral"}}],
        output_config={
            "effort": effort,
            "format": {"type": "json_schema", "schema": schema},
        },
        messages=build_messages(sid),
    ) as stream:
        message = stream.get_final_message()

    if message.stop_reason == "refusal":
        raise RuntimeError(f"{sid}: 応答が拒否されました（{message.stop_details}）")
    if message.stop_reason == "max_tokens":
        raise RuntimeError(f"{sid}: 出力が上限で途切れました")

    text = next(b.text for b in message.content if b.type == "text")
    return {
        "id": sid,
        "backend": "api",
        "prompt_version": PROMPT_VERSION,
        "model": message.model,
        "effort": effort,
        "extracted_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "elapsed_sec": round(time.time() - started, 1),
        "usage": {
            "input_tokens": message.usage.input_tokens,
            "output_tokens": message.usage.output_tokens,
            "cache_read_input_tokens": message.usage.cache_read_input_tokens,
        },
        "result": json.loads(text),
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("ids", nargs="*", help="対象のSDS（省略時はすべて）")
    ap.add_argument("--effort", default="high", choices=["low", "medium", "high", "xhigh", "max"])
    ap.add_argument("--run", default="run1", help="出力先の名前（再現性の確認で複数回実行するとき）")
    ap.add_argument("--force", action="store_true", help="既存の結果があっても実行する")
    ap.add_argument("--backend", default=os.environ.get("SDS_BACKEND", "api"), choices=["api", "claude-code"])
    args = ap.parse_args()

    client = None
    if args.backend == "api":
        try:
            client = anthropic.Anthropic()  # ANTHROPIC_API_KEY か ant auth login の認証情報を使う
        except TypeError:
            client = None
    for sid in args.ids or sample_ids():
        dest = OUT / "extract" / args.run / f"{sid}.json"
        if dest.exists() and not args.force:
            print(f"skip  {sid}（{dest.relative_to(OUT)} あり）")
            continue
        try:
            if args.backend == "claude-code":
                rec = extract_one_claude_code(sid, args.effort)
            elif client is None:
                raise SystemExit("API の認証情報がありません。ANTHROPIC_API_KEY を設定するか、--backend claude-code を使ってください。")
            else:
                rec = extract_one(client, sid, args.effort)
        except anthropic.APIConnectionError as e:
            print(f"error {sid}: 接続できません（{e}）")
            continue
        except (anthropic.AuthenticationError, TypeError) as e:
            if isinstance(e, TypeError) and "authentication" not in str(e):
                raise
            raise SystemExit("API の認証情報がありません。ANTHROPIC_API_KEY を設定してください（ant auth login でも可）。")
        except anthropic.APIStatusError as e:
            print(f"error {sid}: API {e.status_code} {e.message}")
            continue
        except (RuntimeError, subprocess.TimeoutExpired) as e:
            print(f"error {e}")
            continue
        write_json(dest, rec)
        u = rec["usage"]
        print(f"done  {sid}: {rec['elapsed_sec']}s in={u['input_tokens']} out={u['output_tokens']}")


if __name__ == "__main__":
    main()
