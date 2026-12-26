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

同じ案件（2026-12-10〜17・#248・#247）で、環境が理由の失敗も「通常の不合格」に見えていました。

- 親・制作・監査が同じポートで検査を並べて回し、**互いのサーバーを止め合った**（回し直すと通った）
- 検査の一時フォルダが17個残って空きが尽き、**画面の段が3つ落ちた**（空きを作ると通った）

そこで、検査用のサーバーは実行ごとに空いているポートで起こし、止める合図を受けたら段と
サーバーを止め、強制終了で残った作業フォルダは次の検査の始めに回収するようにしました。
ここでは**2本を同時に回す・途中で止める・強制終了する・空き容量を宣言する**を見ます。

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
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "tools"))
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
        if v == "through":                     # `--` の後ろのコマンドを本当に回す（machine_scope の --owns の形）
            import subprocess
            sys.exit(subprocess.run(sys.argv[sys.argv.index("--") + 1:]).returncode if "--" in sys.argv else 0)
        if v.startswith("args"):               # 渡された引数を書き残す（後ろの数字を返す）
            with open(os.environ["STUB_OUT"], "a", encoding="utf-8") as f:
                f.write(" ".join([Path(sys.argv[0]).stem, *sys.argv[1:]]) + "\\n")
            sys.exit(int(v[4:]))
        if v == "rundir":                      # 作業フォルダを書き残す段（#175）
            d = os.environ.get("HARNESS_RUN_DIR", "")
            with open(os.environ["STUB_OUT"], "a", encoding="utf-8") as f:
                f.write(d + "\\n")
            sys.exit(0 if d and Path(d).is_dir() else 3)
        if v.startswith("signal"):              # 段が強制終了・異常終了した（後ろの数字の合図で、自分を落とす）
            os.kill(os.getpid(), int(v[len("signal"):]))
        if v == "diskgone":                    # 違反（1）を返す。終わったとき、宣言のパスの空きは 0（空きの無い所を指す）
            os.symlink(os.environ["STUB_EMPTY"], os.environ["STUB_LINK"])
            sys.exit(1)
        if v.startswith("stopserver"):         # 検査用のサーバーが途中で落ちた（コードの不具合の形）。後ろの数字を返す
            import socket, time
            open(os.environ["STUB_FLAG"], "w").close()
            while True:
                try:
                    socket.create_connection(("127.0.0.1", int(os.environ["HARNESS_PORT"])), timeout=1).close()
                    time.sleep(0.02)
                except OSError:
                    break
            sys.exit(int(v[len("stopserver"):]))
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

#: 止まる段（60秒眠る）を打ち切る秒数。ほかの段にも同じ上限がかかるので、遅い機械で python の起動に数秒かかっても足りる長さにする
STOP = "10"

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


def build(base: Path, git: str, more=()):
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
    for real in ("stage_run.py", "stage_result.py", "stage_env.py", "_utf8.py",
                 "audit_target.py", "verify_copy.py", "_snapshot.py", "_gitenv.py", "_findings.py", "stage_compare.py", *more):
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


def run_env(home: Path, stub="", expected=None, extra=None):
    env = {k: v for k, v in os.environ.items()
           if k not in ("HARNESS_EXPECTED_FAILURES", "HARNESS_STAGE_TIMEOUT", "HARNESS_RUN_DIR",
                        "HARNESS_RESULT_FILE", "HARNESS_STAGE_REPORT", "HARNESS_STAGE_PROGRESS", "HARNESS_STAGE_FINDINGS", "HARNESS_STAGE_TMP",
                        "HARNESS_MIN_FREE", "HARNESS_PORT", "HARNESS_URL", "HARNESS_CONFIG",
                        "HARNESS_STAGE_DEPTH", "HARNESS_TARGET")}
    # **一時フォルダの置き場は、この試験だけの物にする**（#247）。検査は始めに、置き場に残った
    # 持ち主の居ない作業フォルダを回収する。本物の置き場で回すと、並べて回したほかの試験の物や、
    # この機体に残っている本物の作業フォルダまで回収してしまう
    tmp = home.parent / "tmp"
    tmp.mkdir(exist_ok=True)
    env.update(HOME=str(home), FIGMA_TOKEN="x", PYTHON=sys.executable,
               PYTHONDONTWRITEBYTECODE="1", STUB_RC=stub, TMPDIR=str(tmp))
    env.update(extra or {})
    if expected is not None:
        env["HARNESS_EXPECTED_FAILURES"] = expected
    return env


def run(prj: Path, home: Path, target=None, stub="", expected=None, extra=None):
    cmd = ["bash", "design/verify.sh"] + ([target] if target else [])
    r = subprocess.run(cmd, cwd=str(prj), env=run_env(home, stub, expected, extra), capture_output=True,
                       text=True, encoding="utf-8", errors="replace", timeout=300)
    return r.returncode, r.stdout + r.stderr


def spawn(prj: Path, home: Path, log: Path, target=None, extra=None):
    """検査を裏で始める（同時に回す・途中で止める試験のため）。自分の組にして、合図を組へ送れるようにする。"""
    cmd = ["bash", "design/verify.sh"] + ([target] if target else [])
    with open(log, "wb") as f:
        return subprocess.Popen(cmd, cwd=str(prj), env=run_env(home, extra=extra), stdout=f,
                                stderr=subprocess.STDOUT, start_new_session=True)


def pid_alive(pid) -> bool:
    try:
        os.kill(int(pid), 0)
    except (ProcessLookupError, ValueError, TypeError):
        return False
    except PermissionError:
        return True
    return True


def answers(port) -> bool:
    """そのポートで、誰かが聞いているか（127.0.0.1 だけ）。"""
    try:
        with socket.create_connection(("127.0.0.1", int(port)), timeout=1):
            return True
    except (OSError, ValueError):
        return False


def wait_words(path: Path, n: int, seconds=90):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            text = ""
        if text.endswith("\n") and len(text.split()) >= n:
            return text.split()
        time.sleep(0.1)
    return []


def until(cond, seconds=30) -> bool:
    """そうなるまで、上限つきで待つ。**待たずに見ると、機体が混んだときだけ落ちる試験になる。**"""
    end = time.monotonic() + seconds
    while not cond():
        if time.monotonic() >= end:
            return bool(cond())
        time.sleep(0.05)
    return True


def wait_gone(pids, seconds=30) -> bool:
    return until(lambda: not any(pid_alive(p) for p in pids), seconds)


def empty_place():
    """空きが 0 と出る所（macOS の /dev・Linux の /proc など）。無ければ None。"""
    for p in ("/dev", "/proc", "/sys"):
        try:
            if os.path.isdir(p) and shutil.disk_usage(p).free == 0:
                return p
        except OSError:
            continue
    return None


class Background(list):
    """裏で始めたプロセスの一覧。**試験が途中で例外になっても**、止めてから終わる。"""

    def __enter__(self):
        return self

    def __exit__(self, *_):
        for p in self:
            if p.poll() is None:
                p.terminate()                  # 段を回す道具は、合図を受けると段と一時フォルダを片付けて終わる
                try:
                    p.wait(timeout=60)
                except subprocess.TimeoutExpired:
                    p.kill()


#: 印のファイルができたら終わるサーバー（段の途中で落ちるサーバーの役）
DYING = '''import http.server, os, sys, threading, time
s = http.server.HTTPServer(("127.0.0.1", int(sys.argv[1])), http.server.SimpleHTTPRequestHandler)
threading.Thread(target=s.serve_forever, daemon=True).start()
while not os.path.exists(sys.argv[2]):
    time.sleep(0.02)
'''


#: 段の役（#248・#247）。孫を起こし、自分・孫の PID、作業フォルダ、段ごとの一時フォルダ、ポートを
#: 書き残してから待つ。**止めたあとに何が残るか**を見るため
KID = '''import os, subprocess, sys, time
p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
tmp = os.environ.get("HARNESS_STAGE_TMP", "-")
if tmp != "-":
    open(os.path.join(tmp, "big.bin"), "w").write("x")
with open(os.environ["STUB_OUT"], "w", encoding="utf-8") as f:
    f.write(" ".join([str(os.getpid()), str(p.pid), os.environ.get("HARNESS_RUN_DIR", "-"), tmp,
                      os.environ.get("HARNESS_PORT", "-")]) + "\\n")
time.sleep(120)
'''

#: 段の役。渡された URL を読んで中身を確かめ、差し替えた設定の URL が同じサーバーを指すかを見る
SEE = '''import json, os, socket, sys, time, urllib.parse
time.sleep(1.5)                                   # 同時に回したとき、重なるようにする
u = urllib.parse.urlsplit(sys.argv[1])
c = socket.create_connection((u.hostname, u.port), timeout=10)
c.sendall(b"GET /index.html HTTP/1.0\\r\\n\\r\\n")
data = b""
while True:
    part = c.recv(4096)
    if not part:
        break
    data += part
conf = json.load(open(sys.argv[2], encoding="utf-8"))
ok = data.endswith(os.environ["SITE_WANT"].encode()) \\
    and conf["pages"][0]["url"] == sys.argv[1] + "/index.html" \\
    and sys.argv[1] == os.environ["HARNESS_URL"]
if os.environ.get("STUB_OUT"):
    with open(os.environ["STUB_OUT"], "w", encoding="utf-8") as f:
        f.write(os.environ.get("HARNESS_RUN_DIR", "-") + "\\n")
sys.exit(0 if ok else 1)
'''


#: 段の役（#248）。始まったら印を置き、合図を待ってから、作業ツリーの物を読む
SLOW = '''import os, sys, time
open(os.environ["SLOW_FLAG"], "w").close()
end = time.monotonic() + 90
while not os.path.exists(os.environ["SLOW_GO"]) and time.monotonic() < end:
    time.sleep(0.05)
try:
    got = [open(p, encoding="utf-8").read().strip() for p in ("page.txt", "raw/d.txt", "node_modules/a.txt")]
except OSError as e:
    got = [str(e)]
print(got)
sys.exit(0 if got == [os.environ["SLOW_WANT"], "d1", "a1"] else 1)
'''


def git_out(git, cwd, *args):
    return subprocess.run([git, *args], cwd=str(cwd), check=True, capture_output=True, text=True,
                          encoding="utf-8").stdout.strip()


def run_args(prj: Path, home: Path, args, extra):
    """引数を並べて入口を呼ぶ（at・snapshot・setup）。"""
    r = subprocess.run(["bash", "design/verify.sh", *args], cwd=str(prj), env=run_env(home, extra=extra),
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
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
    from _gitenv import isolate
    isolate()                    # 作る一時のリポジトリを、外のリポジトリに向けない
    # shell の `&` や nohup で起こされると SIGINT・SIGHUP が「無視」で引き継がれ、
    # 途中で止める試験が、止まるのを待ち続ける（道具は無視を尊重する）。既定に戻してから回す
    for name in ("SIGINT", "SIGHUP", "SIGTERM"):
        sig = getattr(signal, name, None)
        if sig is not None and signal.getsignal(sig) == signal.SIG_IGN:
            signal.signal(sig, signal.default_int_handler if name == "SIGINT" else signal.SIG_DFL)
    git = shutil.which("git")
    if not git or not shutil.which("bash"):
        print("git か bash がありません。**確かめられないので落とします**", file=sys.stderr)
        return 2
    if not TEMPLATE.is_file():
        print(f"元ファイルがありません: {TEMPLATE}", file=sys.stderr)
        return 2

    ok = True
    n_checks = 0
    ng = []

    def ck(cond, msg, out=""):
        nonlocal ok, n_checks
        n_checks += 1
        if not cond:
            ok = False
            ng.append(msg)
            print(f"  NG: {msg}", file=sys.stderr)
            if out:
                print("    " + "\n    ".join(out.strip().splitlines()[-30:]), file=sys.stderr)

    with tempfile.TemporaryDirectory() as td, Background() as background:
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
        ck("すべての検証を通過しました" not in out and "予告した 1 段は落ちています" in out,
           "**予告した段が落ちているのに、すべて通過したと言った**（#251）", out)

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
        # 7.1) **宣言で覆われた段が一緒に落ちていても、ハーネスの書き換えは通さない**（#251）。
        #      落ちた段の一覧に名前が無かったので、宣言の側は「全部覆っている」と言い、検査全体が 0 で終わっていた。
        #      作り物の not_yet_check は何でも覆う（0）ので、名前を宣言に書いた形も同じに見る
        (prj / "design" / "stages.json").write_text("{}", encoding="utf-8")
        for target in (None, "quick"):
            rc, out = run(prj, home, target=target, stub="privacy_check=2")
            ck(rc == 1 and "宣言が覆っているので" not in out and "宣言は見ません" in out,
               f"**ハーネスを書き換えたのに、宣言で通った**（{target}・rc={rc}）", out)
        (prj / "design" / "stages.json").unlink()
        # 落ちた段の一覧（公開の判定も読む）に、名前が載っている
        with Variant(prj, QUICK_STAGE, 'cp "$FAILED_LIST" "$HOME/failed"\n'):
            run(prj, home, target="quick")
        ck(PIN_STAGE in (home / "failed").read_text(encoding="utf-8"), "ハーネスの書き換えが、落ちた段の一覧に載っていない")
        (home / "failed").unlink()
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
                      extra={"HARNESS_STAGE_TIMEOUT": STOP})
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
                      extra=dict(keep, HARNESS_STAGE_TIMEOUT=STOP))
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

        # 19.5) 名前に変数のある段も、呼ばれなければ未実施（#251）
        for cond, want in (("false", 1), ("true", 0)):
            with Variant(prj, QUICK_STAGE, f'APP=web\nif {cond}; then\n  step "組み立て（$APP）" true\nfi\n'):
                rc, out = run(prj, home, extra=keep)
                ck(rc == want and ("組み立て（$APP）" in out) == bool(want), f"**名前に変数のある段の数え方が違う**（{cond}・rc={rc}）", out)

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
        for name in ("stage_run.py", "stage_env.py", "stage_result.py", "_utf8.py", "_findings.py"):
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
        with open(base / "outer.log", "wb") as f:
            health = subprocess.Popen(
                [sys.executable, str(HERE.parent / "tools" / "stage_run.py"), "--name", "段の健全性", "--",
                 sys.executable, str(HERE.parent / "tools" / "stage_check.py"),
                 "--verify", str(tiny), "--tools", str(real_tools)], env=env, stdout=f, stderr=subprocess.STDOUT)
        # 1分以上かかるので、下の場面と並べて回し、結果は最後に見る（使うファイルは重なっていない）

        background.append(health)

        def see_health():
            try:
                health.wait(timeout=900)
            except subprocess.TimeoutExpired:
                health.terminate()
                health.wait(timeout=60)
            out = (base / "outer.log").read_text(encoding="utf-8", errors="replace")
            got = results(outer) if outer.is_file() else {}
            ck(health.returncode == 0 and "stage_run" in out,
               f"本物の stage_check.py が、段を回す道具の自己検査を通していない（rc={health.returncode}）", out)
            ck(list(got) == ["段の健全性"] and got["段の健全性"]["status"] == "pass",
               f"**道具の自己検査の作り物の段が、本物の控えに書かれた**: {sorted(got)}")

        # ══ 検査を回す環境（ポート・後始末・作業フォルダ・空き容量。#248・#247・2026-12-23）══
        py = sys.executable
        # 一時フォルダの置き場を、この試験だけの物にする（検査の作業フォルダは $TMPDIR に作られる）。
        # **本物の一時フォルダで回収を走らせない**: 並べて回したほかの試験の物を、互いに回収してしまう
        tmpdir = base / "tmp"                       # run_env が渡している置き場
        ck(tmpdir.is_dir() and list(tmpdir.iterdir()) == [],
           f"ここまでの試験のあと、一時フォルダに物が残っている: {[x.name for x in tmpdir.iterdir()] if tmpdir.is_dir() else '置き場が無い'}")
        tmp_env = {"TMPDIR": str(tmpdir)}
        kid, see = base / "kid.py", base / "see.py"
        kid.write_text(KID, encoding="utf-8")
        see.write_text(SEE, encoding="utf-8")
        conf = base / "web.json"
        conf.write_text(json.dumps({"pages": [{"url": "http://127.0.0.1:8802/index.html"}]}),
                        encoding="utf-8")
        served = ('with_server "\\"$PY\\" -m http.server @PORT@ --bind 127.0.0.1 --directory \\"$SITE_DIR\\""\n'
                  f'server_config "{conf}"\n'
                  f'step "画面（検査用のサーバー）" "$PY" "{see}" @URL@ @CONFIG@\n')

        # 28) **2本を同時に回す**: ポートがぶつからず、それぞれが自分のサーバーを読んで通る
        with Variant(prj, QUICK_STAGE, served):
            procs = []
            for who in ("甲", "乙", "丙"):
                site = base / f"site-{who}"
                site.mkdir()
                (site / "index.html").write_text(f"SITE-{who}", encoding="utf-8")
                rf = base / f"同時-{who}.jsonl"
                procs.append((who, rf, spawn(prj, home, base / f"同時-{who}.log", target="quick",
                                             extra=dict(tmp_env, HARNESS_RESULT_FILE=str(rf),
                                                        STUB_OUT=str(base / f"同時-{who}.dir"),
                                                        SITE_DIR=str(site), SITE_WANT=f"SITE-{who}"))))
            ports = []
            run_dirs = []
            for who, rf, p in procs:
                try:
                    rc = p.wait(timeout=300)
                except subprocess.TimeoutExpired:
                    p.kill()
                    rc = None
                log = (base / f"同時-{who}.log").read_text(encoding="utf-8", errors="replace")
                r = results(rf).get("画面（検査用のサーバー）", {}) if rf.exists() else {}
                ck(rc == 0 and r.get("status") == "pass" and r.get("server", {}).get("port"),
                   f"同時に回した検査（{who}）が通らない（rc={rc}・{r.get('status')}・{r.get('reason')}）", log)
                if r.get("server"):
                    ports.append(r["server"]["port"])
                run_dirs += wait_words(base / f"同時-{who}.dir", 1, seconds=1)
            ck(len(ports) == 3 and len(set(ports)) == 3, f"同時に回した検査のポートが重なった: {ports}")
            ck(until(lambda: not any(answers(port) for port in ports)), "同時に回したあと、検査用のサーバーが残っている")
            ck(len(set(run_dirs)) == 3 and not any(Path(d).exists() for d in run_dirs),
               f"同時に回した検査の作業フォルダが、同じか、残っている: {run_dirs}")

            # 相手が違う中身を出しているときは、不合格のまま（サーバーつきでも、違反は違反）
            rc, out = run(prj, home, target="quick",
                          extra=dict(tmp_env, HARNESS_RESULT_FILE=str(res), SITE_DIR=str(base / "site-甲"),
                                     SITE_WANT="べつの中身"))
            ck(rc == 1 and results(res)["画面（検査用のサーバー）"]["status"] == "fail",
               f"サーバーつきの段の違反を、不合格にしない（rc={rc}）", out)

        # 29) **途中で止めたあとに、何も残らない**: 段・段が起こした子・サーバー・作業フォルダ
        stopped = ('with_server "\\"$PY\\" -m http.server @PORT@ --bind 127.0.0.1 --directory \\"$SITE_DIR\\""\n'
                   f'step "止められる段" "$PY" "{kid}"\n')
        left_run_dir = None
        with Variant(prj, QUICK_STAGE, stopped):
            for label, how in (("組へ SIGTERM（CI の取り消し・端末を閉じた形）", "group-term"),
                               ("組へ SIGINT（端末の Ctrl-C の形）", "group-int"),
                               ("検査の入口だけへ SIGTERM", "bash-term"),
                               ("検査の入口を強制終了（SIGKILL）", "bash-kill")):
                out_file = base / f"pids-{how}.txt"
                rf = base / f"止める-{how}.jsonl"
                log = base / f"止める-{how}.log"
                p = spawn(prj, home, log, target="quick",
                          extra=dict(tmp_env, HARNESS_RESULT_FILE=str(rf), STUB_OUT=str(out_file),
                                     SITE_DIR=str(base / "site-甲")))
                got = wait_words(out_file, 5)
                if len(got) != 5:
                    p.kill()
                    ck(False, f"{label}: 段が始まらない", log.read_text(encoding="utf-8", errors="replace"))
                    continue
                stage_pid, grand_pid, run_dir, stage_tmp, port = got
                ck(Path(run_dir).is_dir() and Path(stage_tmp).is_dir() and answers(port)
                   and (Path(run_dir) / ".harness-owner.json").is_file(),
                   f"{label}: 作業フォルダ・持ち主の印・段ごとの一時フォルダ・サーバーが用意されていない")
                if how == "group-term":
                    os.killpg(p.pid, signal.SIGTERM)
                elif how == "group-int":
                    os.killpg(p.pid, signal.SIGINT)
                elif how == "bash-term":
                    os.kill(p.pid, signal.SIGTERM)
                else:
                    os.kill(p.pid, signal.SIGKILL)
                try:
                    p.wait(timeout=60)
                except subprocess.TimeoutExpired:
                    p.kill()
                    ck(False, f"{label}: 検査が終わらない")
                gone = wait_gone([stage_pid, grand_pid])
                ck(gone, f"**{label}: 止めたあとに、段か、段が起こした子のプロセスが残っている**")
                # 検査の入口だけが止められたときは、段を回す道具が入口より後まで生きて後始末をする。
                # **後始末が終わるまで待ってから見る**（待たずに見ると、機体が重いときだけ落ちる試験になる）
                until(lambda: not answers(port) and not Path(stage_tmp).exists())
                ck(not answers(port), f"**{label}: 止めたあとに、検査用のサーバーが残っている**")
                ck(not Path(stage_tmp).exists(), f"{label}: 止めたあとに、段ごとの一時フォルダが残っている")
                text = log.read_text(encoding="utf-8", errors="replace")
                ck("すべての検証を通過しました" not in text, f"{label}: 止めたのに、通過したと言った", text)
                if how == "bash-kill":
                    # 強制終了は後始末を走らせられない。**作業フォルダは残る**（次の検査が回収する）
                    ck(Path(run_dir).is_dir(), "強制終了のあと、作業フォルダが消えている（試験の前提が違う）")
                    left_run_dir = Path(run_dir)
                    # 控えは、段を回す道具が後始末のあとに書く。入口はもう居ないので、書かれるまで待つ
                    until(lambda: rf.exists() and results(rf).get("止められる段"))
                    r = results(rf).get("止められる段", {}) if rf.exists() else {}
                    ck(r.get("status") == "aborted" and r.get("reason") == "interrupted"
                       and r.get("signal") == "parent_gone",
                       f"呼び出し元が居なくなったことを、中断と控えない: {r}")
                else:
                    ck(not Path(run_dir).exists(), f"{label}: 止めたあとに、検査の作業フォルダが残っている")
                    for d in (kids for kids in [stage_pid, grand_pid] if pid_alive(kids)):
                        os.kill(int(d), signal.SIGKILL)

        # 30) **強制終了で残った作業フォルダは、次の検査の始めに回収する。**回収するのは、持ち主の印が
        #     あって持ち主がもう居ない物だけ（使用中の物・案件が自分で残した物には触らない）
        if left_run_dir is not None:
            (left_run_dir / "大きな書き出し.bin").write_bytes(b"x" * 1024)
            ck(sorted(x.name for x in left_run_dir.iterdir())
               == sorted([".harness", ".harness-owner.json", "大きな書き出し.bin"]),
               f"強制終了のあとの作業フォルダの中身が違う: {[x.name for x in left_run_dir.iterdir()]}")
            parent = left_run_dir.parent
            ck(os.path.realpath(parent) == os.path.realpath(tmpdir),
               f"検査の作業フォルダが、$TMPDIR の下に作られていない: {left_run_dir}")
            project_own = parent / f"mext-web-verify.試験{os.getpid()}"     # 案件が自分で残した物（印が無い）
            project_own.mkdir()
            (project_own / "out.bin").write_bytes(b"x")
            in_use = parent / f"harness_run.使用中{os.getpid()}"            # ほかの検査が使っている物（持ち主はこの試験）
            in_use.mkdir()
            (in_use / ".harness-owner.json").write_text(json.dumps(
                dict(json.loads((left_run_dir / ".harness-owner.json").read_text(encoding="utf-8")),
                     pid=os.getpid(), started=None, path=os.path.realpath(in_use))), encoding="utf-8")
            rc, out = run(prj, home, target="quick", extra=tmp_env)
            ck(rc == 0 and "回収しました" in out and not left_run_dir.exists(),
               f"**強制終了で残った作業フォルダを、次の検査が回収しない**（rc={rc}）", out)
            ck(project_own.is_dir() and (project_own / "out.bin").exists(),
               "**案件が自分で残した作業フォルダ（持ち主の印が無い物）を消した**", out)
            ck(in_use.is_dir(), "**ほかの検査が使っている作業フォルダを消した**", out)
            rc, out = run(prj, home, target="quick", extra=tmp_env)
            ck(rc == 0 and "回収しました" not in out, "回収する物が無いのに、回収したと言った", out)
            shutil.rmtree(project_own)
            shutil.rmtree(in_use)

            # 30b) **入口と段を回す道具の両方が強制終了され、段だけが動いているとき**、次の検査は
            #      その作業フォルダを消さない。段が終われば回収する。書き込めないフォルダがあっても消しきる
            out_file, log = base / "pids-both.txt", base / "止める-both.log"
            with Variant(prj, QUICK_STAGE, f'step "動き続ける段" "$PY" "{kid}"\n'):
                p = spawn(prj, home, log, target="quick", extra=dict(tmp_env, STUB_OUT=str(out_file)))
                got = wait_words(out_file, 5)
            if len(got) == 5:
                stage_pid, grand_pid, run_dir, stage_tmp, _ = got
                mark = json.loads((Path(stage_tmp).parent / ".harness-owner.json").read_text(encoding="utf-8"))
                runner = mark["pid"]
                try:
                    # 段を回す道具を先に止める（入口が先だと、道具が気づいて段を止めてしまう）
                    ck(runner != p.pid and [w["pid"] for w in mark.get("workers", [])] == [int(stage_pid)],
                       f"段ごとの印に、段を回す道具と段の PID が無い: {mark}")
                    os.kill(p.pid, signal.SIGSTOP)
                    os.kill(runner, signal.SIGKILL)
                    os.kill(p.pid, signal.SIGKILL)
                    p.wait(timeout=60)
                    ck(until(lambda: not pid_alive(runner)) and pid_alive(stage_pid),
                       "段だけが動いている形を作れない（試験の前提が違う）")
                    rc, out = run(prj, home, target="quick", extra=tmp_env)
                    ck(rc == 0 and Path(stage_tmp, "big.bin").is_file(),
                       f"**段がまだ使っている作業フォルダを、次の検査が消した**（rc={rc}）", out)
                finally:
                    for x in (stage_pid, grand_pid):
                        if pid_alive(x):
                            os.kill(int(x), signal.SIGKILL)
                wait_gone([stage_pid, grand_pid])
                locked = Path(run_dir) / "書き込めない"
                locked.mkdir(parents=True, exist_ok=True)     # 上で消されていても、理由を出して先へ進む
                (locked / "x").write_text("x", encoding="utf-8")
                locked.chmod(0o500)
                rc, out = run(prj, home, target="quick", extra=tmp_env)
                ck(rc == 0 and "回収しました" in out and not Path(run_dir).exists(),
                   f"段が終わったのに、作業フォルダを回収しないか、消しきれない（rc={rc}）", out)
            else:
                p.kill()
                ck(False, "段だけが残る形: 段が始まらない", log.read_text(encoding="utf-8", errors="replace"))

            # 30c) 検査が普通に終わるとき、段が書き込めないフォルダを残しても、作業フォルダを消しきる
            lock_stage = ('step "書き込めない物を残す段" bash -c \'mkdir -p "$HARNESS_RUN_DIR/out/in" '
                          '&& touch "$HARNESS_RUN_DIR/out/in/x" && chmod 500 "$HARNESS_RUN_DIR/out/in"\'\n')
            with Variant(prj, QUICK_STAGE, lock_stage):
                rc, out = run(prj, home, target="quick", extra=tmp_env)
            ck(rc == 0 and list(tmpdir.iterdir()) == [],
               f"書き込めないフォルダのある作業フォルダが残った（rc={rc}）: {list(tmpdir.iterdir())}", out)

            # 30d) **どうしても消せない物が残っても、検査の結果は変わらない。**注意を出し、印を残し、
            #      消せるようになったら次の検査が回収する（消せない物は、macOS の変更禁止の旗で作る）
            if shutil.which("chflags"):
                stuck = ('step "消せない物を残す段" bash -c \'touch "$HARNESS_RUN_DIR/stuck" '
                         '&& chflags uchg "$HARNESS_RUN_DIR/stuck"\'\n')
                try:
                    with Variant(prj, QUICK_STAGE, stuck):
                        rc, out = run(prj, home, target="quick", extra=tmp_env)
                    left = [d for d in tmpdir.iterdir() if (d / ".harness-owner.json").is_file()]
                    ck(rc == 0, f"**作業フォルダを消せなかっただけで、通った検査の終了コードが変わった**（rc={rc}）", out)
                    ck("消しきれませんでした" in out and len(left) == 1,
                       f"消しきれなかったのに、注意を出さないか、持ち主の印が残っていない: {list(tmpdir.iterdir())}", out)
                finally:
                    subprocess.run(["chflags", "-R", "nouchg", str(tmpdir)], check=False)
                rc, out = run(prj, home, target="quick", extra=tmp_env)
                ck(rc == 0 and "回収しました" in out and list(tmpdir.iterdir()) == [],
                   f"前に消しきれなかった作業フォルダを、次の検査が回収しない（rc={rc}）", out)
        else:
            ck(False, "強制終了の場合が回らなかったので、回収を確かめられない")

        # 31) **空き容量は、案件が宣言したときだけ見る。**足りなければ、段を回さずに環境の問題として止まる
        huge = f"{10 ** 9}G"
        rec.unlink(missing_ok=True)
        rc, out = run(prj, home, target="quick", stub="config_schema_check=rundir",
                      extra=dict(tmp_env, HARNESS_MIN_FREE=huge, STUB_OUT=str(rec)))
        ck(rc == 2 and "=== 空き容量 ===" in out and "環境の問題" in out and not rec.exists(),
           f"空きが宣言より少ないのに、段を回したか、環境の問題として止まらない（rc={rc}）", out)
        ck("検証に失敗しました" not in out, "空きの不足を、検査の失敗として言った", out)
        rc, out = run(prj, home, target="quick", extra=dict(tmp_env, HARNESS_MIN_FREE="1"))
        ck(rc == 0, f"空きが足りているのに止めた（rc={rc}）", out)
        with Variant(prj, QUICK_STAGE, f'min_free {huge}\n'):
            rec.unlink(missing_ok=True)
            rc, out = run(prj, home, target="quick", stub="config_schema_check=rundir",
                          extra=dict(tmp_env, HARNESS_RESULT_FILE=str(res), STUB_OUT=str(rec)))
            r = results(res)
            ck(rc == 1 and r[QUICK_STAGE]["status"] == "aborted" and r[QUICK_STAGE]["reason"] == "disk_low"
               and not rec.exists(), f"段ごとの空きの宣言で、回さずに中断にしない（rc={rc}）", out)
            ck("不合格 0 / 未実施 0 / 中断 1" in out and "中断（環境不足（空き容量が足りない））: 1 件" in out,
               "空きの不足を、不合格と分けて数えない", out)
            ck(r[PREV_STAGE]["status"] == "pass", "空きの宣言が、ほかの段にまで効いた")
            rc, out = run(prj, home, target="preflight", extra=dict(tmp_env, HARNESS_RESULT_FILE=str(res)))
            ck(rc == 2 and "空き容量" in out and "準備が足りません" in out,
               f"準備だけ見る入口が、空きの不足を言わない（rc={rc}）", out)
        rc, out = run(prj, home, target="preflight", extra=dict(tmp_env, HARNESS_MIN_FREE=huge))
        ck("=== 空き容量 ===" not in out and "空き容量" in out and rc == 2,
           f"準備だけ見る入口が、段ごとの不足を並べずに止まった（rc={rc}）", out)

        # 31b) **本当の違反は、環境に何があっても違反のまま**（2026-12-23 の監査）。中核の段（条件7）を
        #      期限つきで宣言し、本物の not_yet_check.py で関門まで通す。違反（1）が中断（2）に変わると、
        #      宣言が「確かめられなかった」と読んで、全体が 0 になる
        core = re.search(r'step "(実装網羅（条件7[^"]*)"', TEMPLATE.read_text(encoding="utf-8")).group(1)
        nyc = prj / "design" / "harness" / "tools" / "not_yet_check.py"
        nyc_stub = nyc.read_text(encoding="utf-8")
        gsum = nyc.with_name("gate_summary.py")
        gsum_stub = gsum.read_text(encoding="utf-8")
        v = prj / "design" / "verify.sh"
        orig = v.read_text(encoding="utf-8")
        pin = orig.index('if [ -e design/harness/.git ]; then')
        pin_end = orig.index('# 報せ。**走らせるが落とさない**')
        conf_file = prj / "design" / "stages.json"
        flag, link, dying = base / "server.flag", base / "空きの宣言の先", base / "dying.py"
        dying.write_text(DYING, encoding="utf-8")
        server_line = f'with_server "\\"$PY\\" \\"{dying}\\" @PORT@ \\"{flag}\\""\n'
        try:
            shutil.copy(HERE.parent / "tools" / "not_yet_check.py", nyc)
            shutil.copy(HERE.parent / "tools" / "gate_summary.py", gsum)
            v.write_text(orig[:pin] + orig[pin_end:], encoding="utf-8")   # ピンの段は別の試験が見る
            conf_file.write_text(json.dumps({"まだ測れない": {core: {
                "why": "部品の実装がまだ0件です（試験の宣言）", "reviewBy": "2999-12-31"}}}, ensure_ascii=False),
                encoding="utf-8")
            empty = empty_place()
            cases = [("違反（環境は普通）", "", "1", 1, "fail"),
                     ("確かめられなかった（環境は普通）", "", "2", 0, "not_run"),
                     ("違反・サーバーが途中で落ちた", server_line, "stopserver1", 1, "fail"),
                     ("確かめられなかった・サーバーが途中で落ちた", server_line, "stopserver2", 0, "aborted"),
                     ("段は 0・サーバーが途中で落ちた", server_line, "stopserver0", 0, "aborted")]
            # **1 以外の落ち方も、宣言では覆えない**（2026-12-23）。関門が違反を「1 のとき」だけで見ていて、
            # 段の結果は不合格なのに、宣言があるだけで全体が 0 になっていた
            odd = [("3 で終わった", "", "3", 1, "fail"),
                   ("127 で終わった（コマンドが無い）", "", "127", 1, "fail")]
            if os.name != "nt":                 # Windows には、合図で落ちる形が無い
                odd += [("強制終了された", "", f"signal{int(signal.SIGKILL)}", 1, "aborted"),
                        ("異常終了した", "", f"signal{int(signal.SIGSEGV)}", 1, "fail")]
            cases += odd
            abnormal = {c[0] for c in odd}
            if empty:
                cases.append(("違反・空きが宣言を下回った", f'min_free "1@{link}"\n', "diskgone", 1, "fail"))
            else:
                print("  （空きが 0 と出る所が無い機体なので、空きの場合は stage_run.py の自己検査だけで見ます）")
            for label, line, code, want, status in cases:
                flag.unlink(missing_ok=True)
                link.unlink(missing_ok=True)
                with Variant(prj, core, line):
                    rc, out = run(prj, home, stub=f"impl_coverage_check={code}",
                                  extra=dict(tmp_env, HARNESS_RESULT_FILE=str(res), STUB_FLAG=str(flag),
                                             STUB_LINK=str(link), STUB_EMPTY=str(empty)))
                r = results(res).get(core, {})
                # **要約（gate_summary.py）が、関門と同じことを言うか**（2026-12-23）。要約だけが
                # 「違反を宣言で覆っている」と言い、すぐ下で関門が拒んでいた
                summary = re.search(r"^  条件7 .*$", out, re.M)
                said = summary.group(0) if summary else ""
                ck(("（宣言あり）" in said) == (want == 0) and ("宣言はあるが、覆えない" in said) == (want != 0),
                   f"**{label}: 要約の文が、関門の判定（全体 {rc}）と食い違う**: {said}", out)
                ck(rc == want and r.get("status") == status,
                   f"**{label}: 宣言のある中核の段の扱いが違う**（全体 {rc}・{want} のはず / {r}）", out)
                if label in abnormal:
                    ck("異常な終わり方をしています" in out and "関門は通しません" in out,
                       f"{label}: 関門で、異常な終わり方だと言っていない", out)
                if status == "fail" and line:
                    ck(r.get("env_notes") and "添え書き" in out, f"{label}: 環境の話を添え書きにしていない: {r}", out)
        finally:
            nyc.write_text(nyc_stub, encoding="utf-8")
            gsum.write_text(gsum_stub, encoding="utf-8")
            v.write_text(orig, encoding="utf-8")
            conf_file.unlink(missing_ok=True)

        # 32) 環境を見る道具が無い（submodule が古い）のに空きを宣言していたら、確かめられないので通さない
        tool = prj / "design" / "harness" / "tools" / "stage_env.py"
        moved = base / "stage_env.py.bak"
        v = prj / "design" / "verify.sh"
        orig = v.read_text(encoding="utf-8")
        pin = orig.index('if [ -e design/harness/.git ]; then')
        pin_end = orig.index('# 報せ。**走らせるが落とさない**')
        v.write_text(orig[:pin] + orig[pin_end:], encoding="utf-8")   # ピンの段は別の試験が見る
        shutil.move(str(tool), str(moved))
        try:
            rc, out = run(prj, home, target="quick", extra=dict(tmp_env, HARNESS_MIN_FREE="1"))
        finally:
            shutil.move(str(moved), str(tool))
            v.write_text(orig, encoding="utf-8")
        ck(rc == 2 and "空き容量を見る道具" in out, f"環境を見る道具が無いのに、空きの宣言を黙って飛ばした（rc={rc}）", out)

        # 33) 検査の作業フォルダを作れない（空きが尽きた など）なら、環境の問題として 2 で止まる
        fake_bin = base / "fake-bin"
        fake_bin.mkdir()
        (fake_bin / "mktemp").write_text("#!/bin/sh\necho 'mktemp: No space left on device' >&2\nexit 1\n",
                                         encoding="utf-8")
        (fake_bin / "mktemp").chmod(0o755)
        rec.unlink(missing_ok=True)
        rc, out = run(prj, home, target="quick", stub="config_schema_check=rundir",
                      extra=dict(tmp_env, STUB_OUT=str(rec), PATH=f"{fake_bin}{os.pathsep}{os.environ.get('PATH', '')}"))
        ck(rc == 2 and "=== 検査の作業フォルダ ===" in out and "環境の問題" in out and not rec.exists(),
           f"作業フォルダを作れないのに、段を回したか、環境の問題として止まらない（rc={rc}）", out)
        ck(list(tmpdir.iterdir()) == [],
           f"試験のあと、一時フォルダに物が残っている: {[x.name for x in tmpdir.iterdir()]}")
        see_health()

        # 34) **検査の対象を控え、途中で変わったら言う**（#244）。終了コードは変えない
        for args in (("checkout", "-q", "--", "."), ("clean", "-fdq")):       # 前の場合が書き換えた作り物の道具を戻す
            subprocess.run([git, "-C", str(prj / "design" / "harness"), *args], check=True, capture_output=True)
        log = base / "target.jsonl"
        rc, out = run(prj, home, target="quick", extra=dict(tmp_env, HARNESS_RESULT_FILE=str(log)))
        head = git_out(git, prj, "rev-parse", "HEAD")
        rows = results(log)
        side = Path(f"{log}.target.json")
        kept = json.loads(side.read_text(encoding="utf-8")) if side.is_file() else {}
        ck(rc == 0 and f"検査の対象: {head[:12]}+" in out and "有効:" in out and "言えません" not in out
           and rows and all(d.get("target", "").startswith(head[:12]) for d in rows.values())
           and kept.get("valid") is True and kept["start"]["state"]["commit"] == head,
           f"検査の対象を控えていない（rc={rc}）", out)
        for stub, want in (("config_schema_check=rundir", 0), ("config_schema_check=rundir;privacy_check=1", 1)):
            moved = prj / "made.txt"
            rc, out = run(prj, home, target="quick", stub=stub, extra=dict(tmp_env, STUB_OUT=str(moved)))
            moved.unlink()
            ck(rc == want and "無効:" in out and "made.txt" in out
               and "どの版の結果とも言えません" in out.strip().splitlines()[-1],
               f"途中で対象が変わったのに言わないか、終了コードが変わった（rc={rc}・期待 {want}）", out)

        # 34b) **鍵が無ければ、直接読み取りの結果で決まる**（#205）。台帳は、宣言があるときだけ回す（#206）
        fresh_stage = "鮮度（条件4: Figma 本体 → 書き出し。design/ の担当機のみ）"
        ledger_stage = "画面の台帳（確定・退役の区画と、残っている参照）"
        said = base / "args.txt"
        for token, code, want in (("", 2, "aborted|not_run|blocked"), ("", 1, "fail"), ("", 0, "pass")):
            said.write_text("", encoding="utf-8")
            res = base / "direct.jsonl"
            res.unlink(missing_ok=True)
            rc, out = run(prj, home, stub=f"machine_scope=through;figma_freshness=args{code}",
                          extra=dict(tmp_env, FIGMA_TOKEN=token, STUB_OUT=str(said), HARNESS_RESULT_FILE=str(res)))
            st = results(res).get(fresh_stage, {}).get("status")
            ck("figma_freshness --config design/figma-freshness.json --direct" in said.read_text(encoding="utf-8")
               and (st == want or (code == 2 and st not in ("pass", "fail", None))) and (rc == 0) == (code == 0),
               f"鍵が無いとき、直接読み取りの結果（{code}）が段に届かない（rc={rc}・{st}）", out)
            ck("画面の台帳 ===\n**見ていません**" in out, "台帳が無いのに、見ていないと言わない", out)
        (prj / "design" / "figma-freshness.json").write_text("{}", encoding="utf-8")
        plain = v.read_text(encoding="utf-8")
        # 台帳があるのに # を外し忘れたら、見ていないと言うだけで終わらせない
        for name, put in (("台帳のファイル", ("screen-ledger.json", "{}")), ("設定の宣言", ("figma-freshness.json", '{"screenLedger": "x.json"}'))):
            keep = {p: p.read_bytes() if p.exists() else None for p in [prj / "design" / put[0]]}
            (prj / "design" / put[0]).write_text(put[1], encoding="utf-8")
            rc, out = run(prj, home, stub="machine_scope=through;figma_freshness=args0", extra=dict(tmp_env, FIGMA_TOKEN="", STUB_OUT=str(said)))
            ck(rc == 1 and "台帳の段が有効になっていません" in out, f"台帳があるのに段が無効（{name}）でも落ちない（rc={rc}）", out)
            for p, was in keep.items():
                p.unlink() if was is None else p.write_bytes(was)
        piped = [n for n, x in enumerate(TEMPLATE.read_text(encoding="utf-8").splitlines(), 1)
                 if not x.lstrip().startswith("#") and re.search(r"(?<!\|)\|(?!\|)[^|]*\bgrep\s+-[A-Za-z]*q", x)]
        ck(not piped, f"ひな形に、前の命令を落とす `| grep -q` があります（{piped} 行）")
        # 既定のモード・Figma 側の点検も同じ（#235・#227）。使っていなければ「見ていません」、設定があるのに # のままなら落とす
        for title, conf in (("変数の既定のモード", "figma-modes.json"), ("Figma 側の点検", "figma-audit.json"),
                            ("原本との全量の照合", "full-match.json")):
            rc, out = run(prj, home, stub="machine_scope=through;figma_freshness=args0", extra=dict(tmp_env, FIGMA_TOKEN="", STUB_OUT=str(said)))
            ck(rc == 0 and f"**見ていません**（{title}の段" in out, f"{title}を使っていないのに、見ていないと言わない（rc={rc}）", out)
            (prj / "design" / conf).write_text("{}", encoding="utf-8")
            rc, out = run(prj, home, stub="machine_scope=through;figma_freshness=args0", extra=dict(tmp_env, FIGMA_TOKEN="", STUB_OUT=str(said)))
            ck(rc == 1 and f"{title}の段が有効になっていません" in out, f"{conf} があるのに段が無効でも落ちない（rc={rc}）", out)
            on = re.sub(r'^# (step "' + title + r'.*\\\n)# (.*\n)', r"\1\2", plain, flags=re.M)
            ck(on != plain, f"雛形に、# を外せば動く{title}の段が無い")
            v.write_text(on, encoding="utf-8")
            rc, out = run(prj, home, stub="machine_scope=through;figma_freshness=args0", extra=dict(tmp_env, FIGMA_TOKEN="", STUB_OUT=str(said)))
            ck(rc == 0 and f"（{title}の段" not in out and f"{title}の段が有効になっていません" not in out, f"{title}の段が有効なのに、見ていないと言った（rc={rc}）", out)
            # 有効な段の後ろに行がたくさんあっても、見つけられる。`… | grep -q` と書くと、見つけた grep が先に終わって前の命令が落ち、
            # pipefail で「無い」に化ける（GitHub の Linux で起きた件）。書き込み先のあふれる長さにすると、速さによらず必ず起きる
            v.write_text(on + "\n" + ": 'あとに続く行'\n" * 20000, encoding="utf-8")
            rc, out = run(prj, home, stub="machine_scope=through;figma_freshness=args0", extra=dict(tmp_env, FIGMA_TOKEN="", STUB_OUT=str(said)))
            ck(rc == 0 and f"{title}の段が有効になっていません" not in out, f"長いひな形で、有効な{title}の段を見落とした（rc={rc}）", out)
            v.write_text(plain, encoding="utf-8")
            (prj / "design" / conf).unlink()
        (prj / "design" / "screen-ledger.json").write_text("{}", encoding="utf-8")
        on = re.sub(r'^# (step "画面の台帳.*\\\n)# (.*\\\n)# (.*\n)', r"\1\2\3", plain, flags=re.M)
        ck(on != plain, "雛形に、# を外せば動く台帳の段が無い")
        v.write_text(on, encoding="utf-8")
        said.write_text("", encoding="utf-8")
        res.unlink(missing_ok=True)
        rc, out = run(prj, home, stub="machine_scope=through;screen_ledger=args1;figma_direct=args2",
                      extra=dict(tmp_env, FIGMA_TOKEN="", STUB_OUT=str(said), HARNESS_RESULT_FILE=str(res)))
        lines = said.read_text(encoding="utf-8")
        ck(rc == 1 and results(res).get(ledger_stage, {}).get("status") == "fail"
           and "screen_ledger check --config design/screen-ledger.json" in lines, f"台帳の食い違いで落ちない（rc={rc}）", out)
        ck("figma_direct status --config design/figma-freshness.json" in lines and "写しの状態を読めませんでした" in out
           and lines.index("figma_direct status") < lines.index("screen_ledger check"), "写しが古いかもしれないことを、先に言わない", out)
        ck("**見ていません**（台帳の段" not in out and "段が有効になっていません" not in out, "台帳の段が有効なのに、見ていないと言った", out)
        (prj / "design" / "screen-ledger.json").unlink()
        (prj / "design" / "figma-freshness.json").unlink()
        v.write_text(plain, encoding="utf-8")

        # 35) **写しで回す**（#225・#248）。走っている間に元を書き換えても組み直しても、結果は単独と同じ。
        #     比べるため、作業ツリーでじかに回した物も並べる（こちらは途中の書き換えを読む）
        (prj / ".gitignore").write_text("raw/\nnode_modules/\n", encoding="utf-8")
        (prj / "page.txt").write_text("old\n", encoding="utf-8")
        (prj / "raw").mkdir()
        (prj / "raw" / "d.txt").write_text("d1\n", encoding="utf-8")
        (prj / "node_modules").mkdir()
        (prj / "node_modules" / "a.txt").write_text("a1\n", encoding="utf-8")
        (prj / "pubspec.lock").write_text("1\n", encoding="utf-8")
        (prj / "design" / "checkout.json").write_text(json.dumps({
            "dependencies": [{"path": "node_modules", "lock": "pubspec.lock", "install": "exit 9"}],
            "data": [{"path": "raw", "how": "担当からもらう"}]}, ensure_ascii=False), encoding="utf-8")
        (prj / "design" / "slow.py").write_text(SLOW, encoding="utf-8")
        orig = v.read_text(encoding="utf-8")
        v.write_text(orig.replace(f'step "{QUICK_STAGE}"', 'step "途中で読む段" "$PY" design/slow.py\n'
                                  f'step "{QUICK_STAGE}"'), encoding="utf-8")
        for a in (("add", "-A"), ("commit", "-qm", "copy")):
            subprocess.run([git, "-c", "user.email=t@t", "-c", "user.name=t", "-c", "commit.gpgsign=false", *a],
                           cwd=str(prj), check=True, capture_output=True)
        (prj / "page.txt").write_text("edit\n", encoding="utf-8")       # 未コミットの分
        flags = base / "flags"
        flags.mkdir()
        jobs = {}
        for name, args, want in (("at", ["at", "HEAD", "quick"], "old"), ("snapshot", ["snapshot", "quick"], "edit"),
                                 ("direct", ["quick"], "edit")):
            res = base / f"copy-{name}.jsonl"
            with open(base / f"copy-{name}.log", "wb") as f:
                jobs[name] = subprocess.Popen(
                    ["bash", "design/verify.sh", *args], cwd=str(prj), stdout=f, stderr=subprocess.STDOUT,
                    start_new_session=True,
                    env=run_env(home, extra=dict(tmp_env, HARNESS_RESULT_FILE=str(res), SLOW_WANT=want,
                                                 SLOW_FLAG=str(flags / name), SLOW_GO=str(flags / "go"))))
            background.append(jobs[name])
        ck(until(lambda: all((flags / n).exists() for n in jobs), 90), "写しの検査が、途中の段まで進まない")
        (prj / "page.txt").write_text("moved\n", encoding="utf-8")
        (prj / "raw" / "d.txt").write_text("d2\n", encoding="utf-8")
        shutil.rmtree(prj / "node_modules")
        (flags / "go").write_text("", encoding="utf-8")
        for name, p in jobs.items():
            rc = p.wait(timeout=120)
            out = (base / f"copy-{name}.log").read_text(encoding="utf-8", errors="replace")
            st = results(base / f"copy-{name}.jsonl").get("途中で読む段", {}).get("status")
            if name == "direct":
                ck(rc == 1 and st == "fail" and "どの版の結果とも言えません" in out,
                   f"作業ツリーでじかに回した検査が、途中の書き換えを読んでいない（試験の前提が崩れている・rc={rc}）", out)
            else:
                ck(rc == 0 and st == "pass" and "ハーネスの中身: 記録されたピンと同じです" in out and "無効:" not in out,
                   f"写しの検査（{name}）が、途中の書き換えに影響された（rc={rc}・{st}）", out)
        rc, out = run_args(prj, home, ["at", "HEAD", "quick"], dict(tmp_env))
        ck(rc == 2 and "依存 node_modules" in out and "段は1つも回していません" in out and "=== 途中で読む段" not in out,
           f"依存の無い写しで、段を回した（rc={rc}）", out)
        rc, out = run_args(prj, home, ["at"], dict(tmp_env))
        ck(rc == 2 and "版を書いてください" in out, f"版を書いていないのに進んだ（rc={rc}）", out)

        # 36) **新しいクローンを1コマンドで整える**（#225）。submodule が無い所から始める
        fresh = base / "fresh"
        subprocess.run([git, "clone", "-q", str(prj), str(fresh)], check=True, capture_output=True)
        allow = dict(tmp_env, GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="protocol.file.allow", GIT_CONFIG_VALUE_0="always")
        rc, out = run_args(fresh, home, ["at", "HEAD"], allow)
        ck(rc == 2 and "design/verify.sh setup" in out, f"submodule が無いときの案内が出ない（rc={rc}）", out)
        rc, out = run_args(fresh, home, ["setup"], allow)
        ck(rc == 2 and "元データ raw" in out and "担当からもらう" in out and "依存 node_modules" in out
           and (fresh / "design/harness/tools/stage_run.py").is_file(),
           f"setup が submodule を入れないか、足りない物を名前つきで言わない（rc={rc}）", out)
        for d, body in (("raw", "d"), ("node_modules", "a")):
            (fresh / d).mkdir(exist_ok=True)
            (fresh / d / "x.txt").write_text(body, encoding="utf-8")
        rc, out = run_args(fresh, home, ["setup"], allow)
        ck(rc == 0 and "準備が揃いました" in out, f"揃っているのに setup が通らない（rc={rc}）", out)
        ck(list(tmpdir.iterdir()) == [],
           f"写しの試験のあと、一時フォルダに物が残っている: {[x.name for x in tmpdir.iterdir()]}")

    print("verify_template_test:", f"OK（{n_checks} 件の確かめ）" if ok else f"NG（{n_checks} 件中 {len(ng)} 件）")
    # **落ちた理由は、最後の行のあとにもう一度出す**（2026-12-23）。標準エラーを捨てて回す呼び方だと、
    # 「NG」としか残らず、たまに落ちたときに何が落ちたか分からなかった
    for msg in ng:
        print(f"  NG: {msg}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
