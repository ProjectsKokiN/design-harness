#!/usr/bin/env python3
"""**統合検査の元ファイル（`ci/verify.sh.template`）を、作り物の案件で丸ごと回す**（2026-09-28）。

## なぜ要るか

元ファイルの段の判定と要約は**シェルで書かれていて、回す試験がありませんでした。**
「これから直す段」（#139・2026-09-24）は作り物で1回だけ確かめて入れましたが、
FlashEnglish が取り込んで次の 3 つが分かりました（2026-09-28）。

- 要約を最後の出口にだけ置いていたため、**途中で抜ける出口（quick）では出なかった**
- 予告を「名前が含まれるか」で見ていたため、**`テストの一部` と書くと `テスト` の段まで
  予告扱いになった**（予告した段は関門を通すので、書き間違いで本物の失敗が通る）
- 予告した名前に合う段が無いとき（ハーネスの中身の段は step を通らない）、**黙って空振りした**

PlantTalk の取り込み（同日）で、もう 1 つ分かりました。

- quick の出口は「まだ測れない段の宣言」を見ずに抜けていたため、**全体の検査なら宣言で
  覆われる段で、quick だけが 1 を返していた**（出口の扱いを finish にまとめた）

文科省の案件（2026-12-16〜17・#240・#225）で、さらに 2 つ分かりました。

- 原本の置き場が無い段が echo だけで終わり、**通った段と同じ表示・終了コード 0** だった
- 依存が無くて組み立てが落ち、**そこから先の 18 段が落ちた**（準備の問題かコードの問題か分からない）

そこで段の結果を**通過・不合格・未実施・中断**に分けて控えるようにしました（2026-12-23）。
ここでは決まった作り物（正常・実違反・準備不足・前提の段の失敗・時間切れ・呼ばれなかった段・
段が自分で言う未実施・準備だけ見る入口）で、**ログの見え方と終了コードの両方**を見ます。

## 何をするか

元ファイルの `{{ }}` を作り物の呼び出しに置き換え、**道具を全部、決めた終了コードを
返すだけの作り物にした**ハーネス（本物の submodule）の上で、そのまま回します。
道具の中身は見ません。**段の判定・要約・出口**を見ます。

作り物の道具は、環境変数 `STUB_RC`（`名前=コード;名前=コード`）で終了コードを決めます。
名前は道具のファイル名（拡張子なし）か、`{{ }}` を置き換えた段の名前（`テスト`・`静的解析`）です。

## 終了コード

    0  全部の場合で、判定と要約が期待どおりだった
    1  どれかが違った
    2  **確かめられなかった**（git が無い・元ファイルを読めない・submodule を作れない）
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
TEMPLATE = HERE.parent / "ci" / "verify.sh.template"

STUB = '''import os, sys
from pathlib import Path
key = sys.argv[1] if Path(__file__).stem == "fake_step" else Path(__file__).stem
for part in os.environ.get("STUB_RC", "").split(";"):
    k, _, v = part.partition("=")
    if k == key:
        if v == "sleep":                       # 止まる段（時間切れの試験・#174）
            import time
            time.sleep(60)
        if v == "selfreport":                  # 終了コード 0 で終わるが、一部を確かめていないと書く段（#240）
            with open(os.environ["HARNESS_STAGE_REPORT"], "a", encoding="utf-8") as f:
                f.write("not_run\\t原本の PDF がありません\\n")
            sys.exit(0)
        if v == "badreport":                   # 申告を書き間違える段（大文字。読める形は not_run<タブ>理由 だけ）
            with open(os.environ["HARNESS_STAGE_REPORT"], "a", encoding="utf-8") as f:
                f.write("NOT_RUN\\t原本の PDF がありません\\n")
            sys.exit(0)
        if v == "dumpfailed":                  # 渡された「落ちた段の一覧」を書き残す（not_yet_check の作り物）
            a = sys.argv
            src = Path(a[a.index("--stages-file") + 1]).read_text(encoding="utf-8")
            with open(os.environ["STUB_OUT"], "a", encoding="utf-8") as f:
                f.write(src)
            sys.exit(0)
        if v == "rundir":                      # 作業フォルダを書き残す段（#175）
            d = os.environ.get("HARNESS_RUN_DIR", "")
            with open(os.environ["STUB_OUT"], "a", encoding="utf-8") as f:
                f.write(d + "\\n")
            sys.exit(0 if d and Path(d).is_dir() else 3)
        sys.exit(int(v))
sys.exit(0)
'''

#: 段の結果をまとめる道具の前に置く作り物。`STUB_RESULT_FAIL` に書いた入口（mark-uncalled・
#: failed-list）だけを 2 で落とし、ほかは本物に渡す（まとめる道具が落ちたときの出口を試す）
RESULT_WRAPPER = '''import os, runpy, sys
from pathlib import Path
fail = os.environ.get("STUB_RESULT_FAIL")
if fail and ("--" + fail) in sys.argv:
    sys.exit(2)
sys.argv[0] = str(Path(__file__).with_name("stage_result_real.py"))
runpy.run_path(sys.argv[0], run_name="__main__")
'''

#: 本物の stage_check.py に見せる、身代わりの stage_check.py（自己検査を持つだけ）
CHECK_STANDIN = '''import sys
def self_test():
    print("self-test: OK")
    return 0
if __name__ == "__main__":
    sys.exit(self_test())
'''

QUICK_STAGE = "設定の書式（鍵と型。走査対象が0件でも回る）"   # quick の出口より前の段
PREV_STAGE = "個人の情報（公開に切り替える前に直すもの）"     # その1つ前の段（前提の段の試験に使う）
PIN_STAGE = "ハーネスの中身（記録されたピンと同じか）"


def build(base: Path, git: str):
    """作り物のハーネス（submodule）と案件を作り、案件の場所を返す。"""
    src = TEMPLATE.read_text(encoding="utf-8")
    tools = sorted(set(re.findall(r"\$HARNESS/tools/([A-Za-z0-9_]+)\.py", src)))
    up = base / "up"
    (up / "tools").mkdir(parents=True)
    (up / "engine").mkdir()
    for t in tools:
        (up / "tools" / f"{t}.py").write_text(STUB, encoding="utf-8")
    # **段を回す道具だけは本物**（#174）。作り物にすると、どの段も 0 を返して
    # 段の判定そのものを試せなくなる
    # 段の結果をまとめる道具も本物（#240）。作り物にすると、未実施が関門に届くかを試せない
    for real in ("stage_run.py", "stage_result.py", "_utf8.py"):
        shutil.copy(HERE.parent / "tools" / real, up / "tools" / real)
    (up / "engine" / "design_check.py").write_text(STUB, encoding="utf-8")

    def g(*a, cwd):
        subprocess.run([git, "-c", "user.email=t@t", "-c", "user.name=t",
                        "-c", "commit.gpgsign=false", *a], cwd=str(cwd), check=True,
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    g("init", "-q", "-b", "main", cwd=up)
    g("add", "-A", cwd=up)
    g("commit", "-qm", "stubs", cwd=up)

    prj = base / "prj"
    (prj / "design").mkdir(parents=True)
    g("init", "-q", "-b", "main", cwd=prj)
    add = subprocess.run([git, "-c", "protocol.file.allow=always", "submodule", "add", "-q",
                          str(up), "design/harness"], cwd=str(prj), capture_output=True,
                         text=True, encoding="utf-8", errors="replace")
    if add.returncode != 0:
        return None, f"submodule を作れませんでした: {add.stderr.strip()[:200]}"
    g("commit", "-qm", "sub", cwd=prj)

    body = src
    body = re.sub(r'(step "静的解析"\s+)\{\{[^}]*\}\}', r'\1"$PY" design/fake_step.py 静的解析', body)
    body = re.sub(r'(step "テスト"\s+)\{\{[^}]*\}\}', r'\1"$PY" design/fake_step.py テスト', body)
    body = re.sub(r"\{\{[^}]*\}\}", "x.json", body)
    (prj / "design" / "verify.sh").write_text(body, encoding="utf-8")
    (prj / "design" / "design_check.py").write_text(STUB, encoding="utf-8")
    (prj / "design" / "fake_step.py").write_text(STUB, encoding="utf-8")
    return prj, None


def run(prj: Path, home: Path, target=None, stub="", expected=None, extra=None):
    env = {k: v for k, v in os.environ.items()
           if k not in ("HARNESS_EXPECTED_FAILURES", "HARNESS_STAGE_TIMEOUT", "HARNESS_RUN_DIR",
                        "HARNESS_RESULT_FILE", "HARNESS_STAGE_REPORT")}
    env.update(HOME=str(home), FIGMA_TOKEN="x", PYTHON=sys.executable,
               PYTHONDONTWRITEBYTECODE="1", STUB_RC=stub)
    env.update(extra or {})
    if expected is not None:
        env["HARNESS_EXPECTED_FAILURES"] = expected
    cmd = ["bash", "design/verify.sh"] + ([target] if target else [])
    r = subprocess.run(cmd, cwd=str(prj), env=env, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=300)
    return r.returncode, r.stdout + r.stderr


def results(path: Path):
    """段の結果の控え（1段1行の JSON）を、名前 → 最後の控え で読む。"""
    import json
    out = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            d = json.loads(line)
            out[d["name"]] = d
    return out


class Variant:
    """案件の verify.sh を、段の前に行を足した形に一時的に書き換える。"""

    def __init__(self, prj: Path, before: str, lines: str):
        self.path = prj / "design" / "verify.sh"
        self.before, self.lines = before, lines

    def __enter__(self):
        self.orig = self.path.read_text(encoding="utf-8")
        mark = f'step "{self.before}"'
        if self.orig.count(mark) != 1:
            raise RuntimeError(f"段が見つかりません（試験の前提が崩れています）: {self.before}")
        self.path.write_text(self.orig.replace(mark, self.lines + mark), encoding="utf-8")
        return self

    def __exit__(self, *a):
        self.path.write_text(self.orig, encoding="utf-8")


def main(argv=None):
    git = shutil.which("git")
    if not git or not shutil.which("bash"):
        print("git か bash がありません。**確かめられないので落とします**", file=sys.stderr)
        return 2
    if not TEMPLATE.is_file():
        print(f"元ファイルがありません: {TEMPLATE}", file=sys.stderr)
        return 2

    ok = True
    n_checks = 0

    def ck(cond, msg, out=""):
        nonlocal ok, n_checks
        n_checks += 1
        if not cond:
            ok = False
            print(f"  NG: {msg}", file=sys.stderr)
            if out:
                print("    " + "\n    ".join(out.strip().splitlines()[-12:]), file=sys.stderr)

    with tempfile.TemporaryDirectory() as td:
        base = Path(td)
        home = base / "home"
        home.mkdir()
        prj, why = build(base, git)
        if why:
            print(why, file=sys.stderr)
            return 2

        # 1) 何も落ちなければ通る（作り物の上で元ファイルが最後まで走ること自体の確かめ）
        rc, out = run(prj, home)
        ck(rc == 0 and "すべての検証を通過しました" in out,
           f"何も落ちていないのに通らない（rc={rc}）", out)
        ck("これから直す段" not in out, "予告していないのに要約が出た", out)

        # 2) 予告していない段が落ちれば 1
        rc, out = run(prj, home, stub="config_schema_check=1")
        ck(rc == 1, f"予告していない段が落ちたのに 1 でない（rc={rc}）", out)

        # 3) 予告した段が落ちれば、別の見出しにして要約に出す（関門は通す）
        rc, out = run(prj, home, stub="config_schema_check=1", expected=QUICK_STAGE)
        ck(rc == 0 and "これから直す段（予告どおり）" in out
           and "予告どおり落ちた段: 1 件" in out,
           f"予告した段の扱いが違う（rc={rc}）", out)

        # 4) **途中の出口（quick）でも要約が出る**（FlashEnglish の実測で直したところ）
        rc, out = run(prj, home, target="quick", stub="config_schema_check=1",
                      expected=QUICK_STAGE)
        ck(rc == 0 and "予告どおり落ちた段: 1 件" in out,
           f"quick の出口で要約が出ない（rc={rc}）", out)

        # 5) 予告したのに落ちなかった段を言う（古い予告を残さない）
        rc, out = run(prj, home, expected=QUICK_STAGE)
        ck(rc == 0 and "予告したのに落ちなかった段: 1 件" in out,
           f"落ちなかった予告を言わない（rc={rc}）", out)

        # 6) **名前は完全一致で見る。**`テストの一部` で `テスト` の段を予告扱いにしない
        rc, out = run(prj, home, stub="テスト=1", expected="テストの一部")
        ck(rc == 1, f"名前の一部が合うだけで予告扱いにした（rc={rc}）", out)
        ck("予告した名前に合う段が、この回にありません: 1 件" in out and "テストの一部" in out,
           "合う段の無い予告を言わない", out)

        # 7) ハーネスの中身の段は予告しても外れない（step を通らない・外せない段）。
        #    予告は「合う段が無い」と言う
        (prj / "design" / "harness" / "tools" / "config_schema_check.py").write_text(
            "import sys\nsys.exit(0)\n", encoding="utf-8")         # ハーネスを書き換える
        rc, out = run(prj, home, expected=PIN_STAGE)
        ck(rc == 1 and "ハーネスの中身が書き換えられています" in out,
           f"ハーネスを書き換えたのに、予告で通った（rc={rc}）", out)
        ck("予告した名前に合う段が、この回にありません" in out and PIN_STAGE in out,
           "ハーネスの中身の段への予告を、黙って空振りした", out)
        subprocess.run([git, "checkout", "--", "."], cwd=str(prj / "design" / "harness"),
                       check=True, capture_output=True)

        # 8) quick では走らない段の予告も「この回に無い」と言う
        rc, out = run(prj, home, target="quick", expected="テスト")
        ck(rc == 0 and "予告した名前に合う段が、この回にありません: 1 件" in out,
           f"quick で走らない段の予告を言わない（rc={rc}）", out)

        # 9) **quick でも「まだ測れない段の宣言」を見る**（全体の検査と同じ扱い）。
        #    PlantTalk の実測: 宣言済みの段で、quick だけが毎回 1 を返していた。
        #    宣言の中身は作り物の not_yet_check が決める（0 = 覆っている・1 = 覆っていない）
        (prj / "design" / "stages.json").write_text("{}", encoding="utf-8")
        rc, out = run(prj, home, target="quick", stub="config_schema_check=2")
        ck(rc == 0 and "宣言が覆っているので関門は通します" in out,
           f"quick で宣言を見ない（rc={rc}）", out)
        rc, out = run(prj, home, target="quick", stub="config_schema_check=2;not_yet_check=1")
        ck(rc == 1, f"quick で宣言が覆っていないのに通した（rc={rc}）", out)
        rc, out = run(prj, home, stub="config_schema_check=2")
        ck(rc == 0 and "宣言が覆っているので関門は通します" in out,
           f"全体の検査で宣言を見ない（rc={rc}）", out)
        (prj / "design" / "stages.json").unlink()

        # 10) quick で何も落ちなければ、全体の検査と取り違えない言い方で通す
        rc, out = run(prj, home, target="quick")
        ck(rc == 0 and "quick の段をすべて通過しました" in out
           and "すべての検証を通過しました" not in out,
           f"quick の通過を、全体の検査の通過と同じ言い方にした（rc={rc}）", out)

        # 11) **止まった段は時間切れで「確かめられなかった」にして、検査全体を落とす**（#174）
        rc, out = run(prj, home, target="quick", stub="config_schema_check=sleep",
                      extra={"HARNESS_STAGE_TIMEOUT": "2"})
        ck(rc == 1 and "時間切れ" in out and "NG（確かめられなかった）" in out,
           f"止まった段を時間切れにしない（rc={rc}）", out)

        # 12) **検査1回ごとに専用の作業フォルダを渡し、終わったら消す**（#175）
        rec = base / "rundir.txt"
        for _ in range(2):
            rc, out = run(prj, home, target="quick", stub="config_schema_check=rundir",
                          extra={"STUB_OUT": str(rec)})
            ck(rc == 0, f"作業フォルダが段から見えない（rc={rc}）", out)
        dirs = [l for l in rec.read_text(encoding="utf-8").splitlines() if l]
        ck(len(dirs) == 2 and dirs[0] != dirs[1], f"検査ごとに別の作業フォルダになっていない: {dirs}")
        ck(all(not Path(d).exists() for d in dirs), f"検査のあと作業フォルダが残っている: {dirs}")

        # ══ 段の結果を、通過・不合格・未実施・中断に分ける（#240・#225・2026-12-23）══════
        res = base / "results.jsonl"
        keep = {"HARNESS_RESULT_FILE": str(res)}
        missing_dir = base / "node_modules_ない"

        # 13) 正常: 全部の段を pass と控え、4つの数を出す。控えは呼ぶ側が指定した場所に残る
        rc, out = run(prj, home, extra=keep)
        r = results(res)
        ck(rc == 0 and "全部確かめて通過しています" in out and "不合格 0 / 未実施 0 / 中断 0" in out,
           f"正常な回で、4つの数と通過を言わない（rc={rc}）", out)
        ck(len(r) > 40 and all(d["status"] == "pass" for d in r.values()),
           f"正常な回の控えが pass だけになっていない: {sorted(set(d['status'] for d in r.values()))}")
        ck(r[QUICK_STAGE]["exit_code"] == 0 and "seconds" in r[QUICK_STAGE], "控えに終了コードと秒数が無い")
        ck(any(d.get("note") for d in r.values()), "報せの段（note）の印が控えに無い")
        ck(str(res) in out, "指定した控えの場所を言わない", out)

        # 14) 実違反: 不合格（fail）。終了コード 1・見出しは今までどおり NG
        rc, out = run(prj, home, target="quick", stub="config_schema_check=1", extra=keep)
        r = results(res)
        ck(rc == 1 and r[QUICK_STAGE]["status"] == "fail" and r[QUICK_STAGE]["reason"] == "violation",
           f"違反した段を fail と控えない（rc={rc}）", out)
        ck("不合格 1 / 未実施 0 / 中断 0" in out and "不合格（確かめて違反）: 1 件" in out,
           "違反を、未実施や中断と分けて数えない", out)

        # 15) 準備不足: 回さずに未実施。何が無いかと直し方を出す。**通過に数えない**
        rec = base / "ran.txt"
        with Variant(prj, QUICK_STAGE, f'needs dir "{missing_dir}" "cd web && npm ci"\n'):
            rc, out = run(prj, home, target="quick", stub="config_schema_check=rundir",
                          extra=dict(keep, STUB_OUT=str(rec)))
        r = results(res)
        ck(rc == 1 and "NG（確かめられなかった）" in out, f"準備不足の段を通した（rc={rc}）", out)
        ck(r[QUICK_STAGE]["status"] == "not_run" and r[QUICK_STAGE]["reason"] == "missing",
           f"準備不足を not_run（missing）と控えない: {r[QUICK_STAGE]}")
        ck(not rec.exists(), "**準備不足なのに、段のコマンドを回した**")
        ck("未実施（準備不足）: 1 件" in out and str(missing_dir) in out and "cd web && npm ci" in out,
           "足りない物と直し方を、最後のまとめに出さない", out)
        ck("検査の失敗ではありません" in out and "通過に数えていません" in out,
           "準備不足を、検査の失敗と区別して言わない", out)
        # 宣言は次の1段にだけ効く（後ろの段まで未実施にしない）
        with Variant(prj, PREV_STAGE, f'needs dir "{missing_dir}"\n'):
            rc, out = run(prj, home, target="quick", extra=keep)
        r = results(res)
        ck(r[PREV_STAGE]["status"] == "not_run" and r[QUICK_STAGE]["status"] == "pass",
           "準備の宣言が、次の段より後ろまで効いた")

        # 16) 前提の段が落ちたら、後ろの段は回さずに未実施（「18段が一斉に落ちる」を分ける）
        with Variant(prj, QUICK_STAGE, f'after "{PREV_STAGE}"\n'):
            rc, out = run(prj, home, target="quick", stub="privacy_check=1;config_schema_check=rundir",
                          extra=dict(keep, STUB_OUT=str(rec)))
            r = results(res)
            ck(rc == 1 and r[PREV_STAGE]["status"] == "fail" and r[QUICK_STAGE]["status"] == "not_run"
               and r[QUICK_STAGE]["reason"] == "blocked",
               f"前提の段が落ちたのに、後ろの段を未実施（blocked）にしない（rc={rc}）", out)
            ck(not rec.exists(), "**前提の段が落ちているのに、後ろの段のコマンドを回した**")
            ck("未実施（前提の段が通っていない）: 1 件" in out and f"「{PREV_STAGE}」が不合格" in out
               and "不合格 1 / 未実施 1 / 中断 0" in out,
               "前提のどの段が落ちたかを、最後のまとめに出さない", out)
            # 前提の段が通っていれば、後ろの段は回る
            rc, out = run(prj, home, target="quick", extra=keep)
            ck(rc == 0 and results(res)[QUICK_STAGE]["status"] == "pass",
               f"前提の段が通っているのに、後ろの段を回さない（rc={rc}）", out)

        # 17) 時間切れ: 中断（aborted）。未実施とも違反とも分ける
        rc, out = run(prj, home, target="quick", stub="config_schema_check=sleep",
                      extra=dict(keep, HARNESS_STAGE_TIMEOUT="2"))
        r = results(res)
        ck(rc == 1 and r[QUICK_STAGE]["status"] == "aborted" and r[QUICK_STAGE]["reason"] == "timeout",
           f"時間切れを aborted（timeout）と控えない（rc={rc}）", out)
        ck("不合格 0 / 未実施 0 / 中断 1" in out and "中断（時間切れ）: 1 件" in out,
           "時間切れを、未実施や違反と分けて数えない", out)

        # 18) 段が終了コード 0 で終わっても、一部を確かめていないと書けば未実施（echo だけで抜けない）
        rc, out = run(prj, home, target="quick", stub="config_schema_check=selfreport", extra=keep)
        r = results(res)
        ck(rc == 1 and r[QUICK_STAGE]["status"] == "not_run" and r[QUICK_STAGE]["reason"] == "self_reported",
           f"**確かめていないと書いた段を、終了コード 0 のまま通した**（rc={rc}）", out)
        ck("原本の PDF がありません" in out, "段が書いた理由を出さない", out)

        # 19) verify.sh に書いてあるのに呼ばれなかった段は未実施（if で囲んで飛ばした段）
        skipped = 'if false; then\n  step "原本との照合（飛ばした段）" "$PY" design/fake_step.py 原本\nfi\n'
        with Variant(prj, QUICK_STAGE, skipped):
            rc, out = run(prj, home, extra=keep)
            r = results(res)
            ck(rc == 1 and r.get("原本との照合（飛ばした段）", {}).get("reason") == "uncalled",
               f"**呼ばれなかった段を、黙って通した**（rc={rc}）", out)
            ck("未実施（この回に呼ばれなかった）: 1 件" in out and "検証に失敗しました" in out,
               "呼ばれなかった段を、最後のまとめに出さない", out)
            # 途中の出口（quick）では、後ろの段を「呼ばれなかった」と数えない
            rc, out = run(prj, home, target="quick", extra=keep)
            ck(rc == 0 and "この回に呼ばれなかった" not in out,
               f"quick の出口で、走らない段を未実施に数えた（rc={rc}）", out)
            # **期限つきの宣言は今までどおり効く**: 落ちた段の一覧に、呼ばれなかった段が 2 で入る
            (prj / "design" / "stages.json").write_text("{}", encoding="utf-8")
            dump = base / "failed.txt"
            rc, out = run(prj, home, stub="not_yet_check=dumpfailed", extra=dict(keep, STUB_OUT=str(dump)))
            ck(rc == 0 and "宣言が覆っているので関門は通します" in out
               and "原本との照合（飛ばした段）\t2" in dump.read_text(encoding="utf-8"),
               f"呼ばれなかった段が、宣言の判定に 2 で渡っていない（rc={rc}）", out)
            ck("未実施 1" in out, "宣言で関門を通すとき、結果の表示まで通過にした", out)
            (prj / "design" / "stages.json").unlink()

        # 20) 報せの段（note）が未実施でも、関門は落とさない（まとめには出す）
        with Variant(prj, PREV_STAGE, ""):
            pass
        rc, out = run(prj, home, stub="coverage_check=2", extra=keep)
        ck(rc == 0 and "報せの段（落とさない）: " in out and "未実施 1" in out,
           f"報せの段の未実施で関門を落とした、またはまとめに出さない（rc={rc}）", out)

        # 21) 予告した段（これから直す段）は、結果の突き合わせでも関門に戻さない
        rc, out = run(prj, home, target="quick", stub="config_schema_check=1", expected=QUICK_STAGE,
                      extra=keep)
        ck(rc == 0 and "不合格 1" in out and "予告どおり落ちた段: 1 件" in out,
           f"予告した段を、結果の突き合わせで関門に戻した（rc={rc}）", out)

        # 22) 準備だけ見る入口（preflight）: 段は回さない。揃っていれば 0、足りなければ 2
        rec.unlink(missing_ok=True)
        rc, out = run(prj, home, target="preflight", stub="config_schema_check=rundir",
                      extra=dict(keep, STUB_OUT=str(rec)))
        ck(rc == 0 and "準備の確かめ（段は回していません）" in out and "全部揃っています" in out,
           f"準備が揃っているのに preflight が 0 でない（rc={rc}）", out)
        ck(not rec.exists(), "**preflight なのに、段のコマンドを回した**")
        ck("すべての検証を通過しました" not in out and "Figma との照合として" not in out,
           "preflight を、検査を通過したような言い方で終えた", out)
        with Variant(prj, QUICK_STAGE, f'needs dir "{missing_dir}" "cd web && npm ci"\n'):
            with Variant(prj, "静的解析", f'needs envpath HARNESS_TEST_ORIGINALS "原本の置き場を入れる"\n'
                                       f'after "{QUICK_STAGE}"\n'):
                rc, out = run(prj, home, target="preflight", extra=keep)
        ck(rc == 2 and "足りない物: 2 件" in out and str(missing_dir) in out
           and "HARNESS_TEST_ORIGINALS" in out and "準備が足りません" in out,
           f"足りない依存と原本を preflight が並べない（rc={rc}）", out)
        ck(all(d.get("preflight") for d in results(res).values()),
           "preflight の控えに、段を回した結果が混ざった")

        # 23) 段の結果をまとめる道具が無い（submodule が古い）なら、確かめられないので通さない
        tool = prj / "design" / "harness" / "tools" / "stage_result.py"
        saved = tool.read_text(encoding="utf-8")
        tool.unlink()
        v = prj / "design" / "verify.sh"
        orig = v.read_text(encoding="utf-8")
        pin = orig.index('if [ -e design/harness/.git ]; then')
        pin_end = orig.index('# 報せ。**走らせるが落とさない**')
        v.write_text(orig[:pin] + orig[pin_end:], encoding="utf-8")   # ピンの段は別の試験が見る
        rc, out = run(prj, home, target="quick")
        ck(rc == 1 and "段の結果をまとめる道具" in out,
           f"まとめる道具が無いのに通した（rc={rc}）", out)
        v.write_text(orig, encoding="utf-8")
        tool.write_text(saved, encoding="utf-8")

        # ══ 監査（2026-12-23）で見つかった抜け ═══════════════════════════════════
        # 24) **申告の書き間違いを、黙って通過にしない**（大文字で書いた段）
        rc, out = run(prj, home, target="quick", stub="config_schema_check=badreport", extra=keep)
        r = results(res)
        ck(rc == 1 and r[QUICK_STAGE]["status"] == "not_run" and r[QUICK_STAGE]["reason"] == "bad_report",
           f"**申告を書き間違えた段を、終了コード 0 のまま通した**（rc={rc}）: {r[QUICK_STAGE]}", out)
        ck("読めない行が 1 行" in out and "NOT_RUN" in out
           and "未実施（段の申告に読めない行がある）: 1 件" in out,
           "申告のどこが読めないかを出さない", out)

        # 25) **bash 3.2 と UTF-8 の locale で、「unbound variable」で止まらない**。
        #     変数名のすぐ後ろが全角の字だと、macOS の bash 3.2 はそこまでを変数名と読む
        src = TEMPLATE.read_text(encoding="utf-8")
        glued = [f"{i} 行目: {l.strip()[:70]}" for i, l in enumerate(src.splitlines(), 1)
                 if re.search(r"\$[A-Za-z_][A-Za-z0-9_]*[^\x00-\x7f]", l)]
        ck(not glued, "元ファイルに、変数名のすぐ後ろが全角の字の行がある（${名前} と書く）:\n    "
           + "\n    ".join(glued))
        utf8 = {"LANG": "ja_JP.UTF-8", "LC_ALL": "ja_JP.UTF-8"}
        not_a_file = base / "控えの置き場がフォルダ"
        not_a_file.mkdir()
        rc, out = run(prj, home, target="quick", extra=dict(utf8, HARNESS_RESULT_FILE=str(not_a_file)))
        ck(rc == 0 and "作業フォルダに控えます" in out and "unbound variable" not in out,
           f"控えに書けないとき、UTF-8 の locale で止まった（rc={rc}）", out)
        engine = prj / "design" / "harness" / "engine" / "design_check.py"
        engine_src = engine.read_text(encoding="utf-8")
        engine.unlink()
        rc, out = run(prj, home, target="quick", extra=utf8)
        engine.write_text(engine_src, encoding="utf-8")
        ck(rc == 1 and "準備不足です" in out and "git submodule update" in out
           and "unbound variable" not in out,
           f"検査エンジンが無いとき、UTF-8 の locale で案内が出る前に止まった（rc={rc}）", out)

        # 26) **段の結果をまとめる道具が落ちたら、確かめられないので通さない**（2つの入口）。
        #     道具の前に作り物を置き、入口を1つずつ落とす。ほかの段は全部通っている
        real = tool.with_name("stage_result_real.py")
        real.write_text(saved, encoding="utf-8")
        tool.write_text(RESULT_WRAPPER, encoding="utf-8")
        v.write_text(orig[:pin] + orig[pin_end:], encoding="utf-8")   # ピンの段は別の試験が見る
        rc, out = run(prj, home)
        ck(rc == 0 and "すべての検証を通過しました" in out,
           f"作り物を前に置いただけで落ちた（下の2つの試験の前提が崩れています・rc={rc}）", out)
        rc, out = run(prj, home, extra={"STUB_RESULT_FAIL": "mark-uncalled"})
        ck(rc == 1 and "呼ばれなかった段を数えられませんでした" in out,
           f"**呼ばれなかった段を数える道具が落ちたのに通した**（rc={rc}）", out)
        rc, out = run(prj, home, extra={"STUB_RESULT_FAIL": "failed-list"})
        ck(rc == 1 and "段の結果の控えを読めませんでした" in out,
           f"**段の結果の控えを読めないのに通した**（rc={rc}）", out)
        v.write_text(orig, encoding="utf-8")
        tool.write_text(saved, encoding="utf-8")
        real.unlink()

        # 27) **本物の stage_check.py を、控えの置き場つきで回す**。道具の自己検査の作り物の段が
        #     本物の控えに書かれると、全部の段が通っている検査が落ちる（監査の実測: 控えに 20 行）。
        #     見る道具は本物の stage_run.py と stage_result.py（stage_check.py だけ身代わり）
        real_tools = base / "real_tools"
        real_tools.mkdir()
        for name in ("stage_run.py", "stage_result.py", "_utf8.py"):
            shutil.copy(HERE.parent / "tools" / name, real_tools / name)
        (real_tools / "stage_check.py").write_text(CHECK_STANDIN, encoding="utf-8")
        tiny = base / "tiny_verify.sh"
        tiny.write_text(
            'step "段を回す道具" "$PY" "$HARNESS/tools/stage_run.py" --name x -- true\n'
            'step "段の結果のまとめ" "$PY" "$HARNESS/tools/stage_result.py" --summary\n'
            'step "段の数" "$PY" "$HARNESS/tools/stage_check.py" --stages --verify design/verify.sh\n',
            encoding="utf-8")
        outer = base / "outer-results.jsonl"
        env = {k: val for k, val in os.environ.items()
               if k not in ("HARNESS_STAGE_TIMEOUT", "HARNESS_RUN_DIR", "HARNESS_STAGE_REPORT")}
        env.update(HARNESS_RESULT_FILE=str(outer), PYTHONDONTWRITEBYTECODE="1")
        p = subprocess.run(
            [sys.executable, str(HERE.parent / "tools" / "stage_run.py"), "--name", "段の健全性", "--",
             sys.executable, str(HERE.parent / "tools" / "stage_check.py"),
             "--verify", str(tiny), "--tools", str(real_tools)],
            env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900)
        out = p.stdout + p.stderr
        got = results(outer) if outer.is_file() else {}
        ck(p.returncode == 0 and "stage_run" in out,
           f"本物の stage_check.py が、段を回す道具の自己検査を通していない（rc={p.returncode}）", out)
        ck(list(got) == ["段の健全性"] and got["段の健全性"]["status"] == "pass",
           f"**道具の自己検査の作り物の段が、本物の控えに書かれた**: {sorted(got)}")

    print("verify_template_test:", f"OK（{n_checks} 件の確かめ）" if ok else "NG")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
