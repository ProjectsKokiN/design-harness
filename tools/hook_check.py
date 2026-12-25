#!/usr/bin/env python3
"""押す前の関門（pre-push）が、**この機体で実際に効いているか**を見る。

## 実害（2026-09-07・machine-relay の記録）

Windows が `aub-familywalk` へ **`verify.sh` が rc=1 のまま push できた。**
`.githooks/pre-push` はリポジトリに入っているのに、**その機体のクローンで
`core.hooksPath` が設定されていなかった**ため、フックが1度も呼ばれていなかった。

**`core.hooksPath` は `.git/config` に書く、クローンごとのローカル設定です。**
**リポジトリを配っても付いてきません。** 同じ人の同じ機体で、
**`flash` は止まり、`aub` は素通り**した。押された中身はたまたま無事だった。

## なぜ「たまたま」で済ませないか

関門は「効いていること」が前提の仕組みで、**効いていないことに気づく道が
どこにも無かった。** 検査は1つも無く、見つけたのは人が `git status` を見たとき。
**関門そのものが、検査されていない唯一の段だった。**

## 見るもの

- `core.hooksPath` が `.githooks` を指しているか
- `.githooks/pre-push` が在り、**実行できるか**（Windows は実行ビットが無くても
  動くので、そこは求めない）
- そのフックが `verify.sh` を呼んでいるか（**在るだけで中身が空**を弾く）。
  注釈にした行・表示するだけの行（`echo`）・在るかを確かめるだけの行（`[ -f … ]`）は、呼んだと数えません

**見ていないもの**: 呼ぶ行まで本当に進むか（前に `exit 0` がある・呼ばれない関数の中・比べる道具が無いときだけ
`verify.sh` を呼ぶ `if … else` と `||`）。公開の判定の行で、`verify.sh` を変数に入れて呼ぶ形（ふつうの検査を呼ぶ行と見分けられません）

## 終了コード

    0  効いている
    1  効いていない（直し方を出す）
    2  **確かめられなかった**（git が無い・リポジトリの外・CI）
"""
import argparse
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _utf8  # noqa: F401


def _git(args, cwd):
    exe = shutil.which("git")
    if not exe:
        return None
    try:
        r = subprocess.run([exe] + args, cwd=str(cwd), capture_output=True,
                           text=True, encoding="utf-8", errors="replace")
    except OSError:
        return None
    return r.stdout.strip() if r.returncode == 0 else None


def in_ci():
    return os.environ.get("HARNESS_MACHINE") == "CI" or bool(os.environ.get("CI"))


#: フックから検査へ入る道具。`stage_compare.py push` は、押す版の写しで verify.sh を回す
ENTRIES = ("verify.sh", "stage_compare.py")
#: 命令の前に付く語
LEADS = {"if", "elif", "then", "else", "do", "while", "until", "!", "{", "time", "exec"}
#: 名前が出てきても、回したことにならない命令
IDLE = {"echo", "printf", ":", "[", "[[", "test", "ls", "cat", "grep"}


def no_comment(line):
    """シェルの行から注釈を除く。引用符の中と、語の途中（`$#`・`${x#y}`）の # は残す。"""
    quote, i = "", 0
    while i < len(line):
        c = line[i]
        if c == "\\" and quote != "'":
            i += 1
        elif quote:
            quote = "" if c == quote else quote
        elif c in "\"'":
            quote = c
        elif c == "#" and (i == 0 or line[i - 1] in " \t;&|("):
            return line[:i]
        i += 1
    return line


def substituted(line):
    """`$( … )` とバッククォートの中を抜き出す。(抜いたあとの行, 中の命令の一覧)。一重引用符の中は、ただの文字。"""
    out, inner, i, single, double = [], [], 0, False, False
    while i < len(line):
        c = line[i]
        if c == "\\" and not single:
            out.append(line[i:i + 2])
            i += 2
            continue
        if c == "'" and not double:
            single = not single
        elif c == '"' and not single:
            double = not double
        end = None
        if not single and c == "`":
            start, end = i + 1, line.find("`", i + 1)
        elif not single and line.startswith("$(", i) and not line.startswith("$((", i):
            start = j = i + 2
            depth = 1
            while j < len(line) and depth:
                depth += {"(": 1, ")": -1}.get(line[j], 0)
                j += 1
            end = j - 1 if not depth else None
        if end is not None and end > 0:
            inner.append(line[start:end])
            out.append("_")
            i = end + 1
        else:
            out.append(c)
            i += 1
    return "".join(out), inner


def joined(body):
    """注釈を除いてから、続きの行をつないだ行の一覧。先につなぐと、`\\` で終わる注釈が次の行（呼ぶ行）まで飲み込む。"""
    return "\n".join(no_comment(x) for x in body.splitlines()).replace("\\\n", " ").splitlines()


def called(body):
    """フックが回す検査の入口。(回す物, 在るかだけを確かめている物)。"""
    run, seen = set(), set()
    lines = joined(body)
    while lines:
        line = lines.pop(0)
        if not any(e in line for e in ENTRIES):
            continue
        # 表示や比べの中でも、`$( … )` とバッククォートの中は回る。取り出して、ふつうの行として見る
        line, inner = substituted(line)
        lines = inner + lines
        try:
            lex = shlex.shlex(line, posix=True, punctuation_chars=True)
            lex.whitespace_split, lex.commenters = True, ""
            words = list(lex)
        except ValueError:                      # 引用符が次の行へ続く。語に分けられない
            words = line.split()
        cmds = [[]]
        for w in words:
            if w and not w.strip("();<>|&"):
                if w in ("&", "&&") or w.strip("<>&"):      # 向き先（> と 2>&1）では、命令は終わらない
                    cmds.append([])
            else:
                cmds[-1].append(w)
        for cmd in cmds:
            while cmd and (cmd[0] in LEADS or len(cmd) > 1 and re.match(r"\w+=", cmd[0])):
                cmd = cmd[1:]
            hit = {e for e in ENTRIES if any(e in w for w in cmd)}
            if hit and cmd[0] not in IDLE:
                run |= hit
            elif hit and cmd[0] in ("[", "[[", "test"):
                seen |= hit
    return run, seen


def run_plain(body):
    """公開の判定（`verify.sh release …`）の行を除いて、回す物。"""
    return called("\n".join(x for x in joined(body) if not re.search(r"verify\.sh[\"']?\s+release\b", x)))[0]


def check(root: Path, want=".githooks", hook="pre-push"):
    """`(終了コード, 行の一覧)` を返す。"""
    out = []
    if in_ci():
        return 0, ["押す前の関門: CI なので見ません（CI は push しません）"]

    inside = _git(["rev-parse", "--is-inside-work-tree"], root)
    if inside != "true":
        return 2, ["**git のリポジトリではありません。**"
                   "関門が効いているか確かめられないので落とします"]

    path = _git(["config", "core.hooksPath"], root)
    if path is None:
        return 1, [
            "**押す前の関門が、この機体で効いていません。**",
            f"  `core.hooksPath` が設定されていません（既定の `.git/hooks` を見ています）。",
            f"  リポジトリの `{want}/` は**呼ばれません**。",
            "  **`core.hooksPath` はクローンごとのローカル設定で、"
            "リポジトリを配っても付いてきません。**",
            f"  直し方: `git config core.hooksPath {want}`",
            "  実害（2026-09-07）: これが未設定のクローンから、"
            "`verify.sh` が赤いまま push が通りました",
        ]
    # **文字列ではなく、解決したパスで比べます**（#103）。
    #
    # `core.hooksPath` は**相対でも絶対でも書けます。** 案件がリポジトリの
    # 直下に無いとき（QnD は `site/design/harness/verify.sh`）、絶対パスで
    # 設定しないと `stage_check --stages` がフックを見つけられません。
    # ところが**文字列で `.githooks` と比べていた**ため、絶対パスにすると
    # 今度はこちらが「置き場が違います」で落ちていました。
    # **どちらか一方しか緑にできない**状態でした（2026-09-09・QnD で実測）。
    #
    # **名前は問いません。** 問うのは実体です——
    # **リポジトリの中にあること**（外だと版管理されません）と、
    # **中身が `verify.sh` を呼んでいること**。
    try:
        hooks_dir = Path(path)
        hooks_dir = (root / hooks_dir) if not hooks_dir.is_absolute() else hooks_dir
        hooks_dir = hooks_dir.resolve()
        root_r = Path(root).resolve()
    except OSError as e:
        return 2, [f"**`core.hooksPath` を解決できません**: {path}: {e}"]

    if not hooks_dir.is_dir():
        return 1, [f"**関門の置き場がありません**: `core.hooksPath` = `{path}`",
                   f"  解決した先: `{hooks_dir}`",
                   f"  直し方: `git config core.hooksPath {want}`"]
    if root_r not in hooks_dir.parents and hooks_dir != root_r:
        return 1, [f"**関門の置き場がリポジトリの外にあります**: `{hooks_dir}`",
                   "  外に置くと**版管理されず、配っても付いてきません。**",
                   f"  直し方: `git config core.hooksPath {want}`"]

    f = hooks_dir / hook
    _rel = f.relative_to(root_r) if root_r in f.parents else f
    if not f.is_file():
        return 1, [f"**`{_rel}` がありません。**"
                   f"`core.hooksPath` は設定されているのに、呼ぶ先が空です",
                   f"  元ファイル: `design/harness/ci/app-pre-push` を写してください"]

    # **在るだけでは通しません。** 中身が verify.sh を呼んでいるか
    try:
        body = f.read_text(encoding="utf-8", errors="replace")
    except OSError as e:
        return 2, [f"**`{_rel}` が読めません**: {e}"]
    run, seen = called(body)
    # 雛形は `stage_compare.py` が在るかを確かめてから呼ぶ。確かめるだけで呼ばなければ、ふつうの push では何も回らない。
    # 雛形で残る `verify.sh` は公開の判定（release）だけなので、それのほかに `verify.sh` をじかに呼んでいれば通す
    if not run or "stage_compare.py" in seen - run and "verify.sh" not in run_plain(body):
        return 1, [f"**`{_rel}` が `verify.sh` を呼んでいません。**",
                   "  フックは在るのに何も検査していない状態です（注釈にした行と、表示するだけの行は数えません）"]

    # 実行ビット。**Windows では意味が無いので落としません**（報せるだけ）
    note = ""
    if os.name != "nt" and not os.access(f, os.X_OK):
        note = "（**実行ビットがありません**。`chmod +x` が要ります）"
        return 1, [f"**`{_rel}` に実行ビットがありません。**"
                   f"git は呼びません", f"  直し方: `chmod +x {_rel}`"]

    out.append(f"押す前の関門: 効いています（`{_rel}` が `verify.sh` を呼びます）{note}")
    return 0, out


def self_test():
    """**設定を外したら落ちること**が本体（妨害テスト）。"""
    from _gitenv import isolate
    isolate()                    # 作る一時のリポジトリを、外のリポジトリに向けない
    import tempfile
    ok = True

    def ck(c, m):
        nonlocal ok
        if not c:
            ok = False
            print(f"  NG: {m}")

    exe = shutil.which("git")
    if not exe:
        print("git がありません。**確かめられないので 2 を返します**", file=sys.stderr)
        return 2

    # **CI の環境変数を外してから測ります。**
    # `check()` は CI では何も見ずに 0 を返すので、**外さないと8件すべてが 0 になり、
    # self-test が「全部通った」ように見えます。**
    # 2026-09-07、GitHub Actions で実際にそうなりました（`CI=true` が立っている）。
    # **「0 件は見ていない」の典型を、この道具自身が踏みました。**
    # 手元では中身が走り、CI でだけ空になる——**手元で緑にしても気づけない形**です。
    _saved = {k: os.environ.pop(k, None) for k in ("CI", "HARNESS_MACHINE")}
    try:
        _body(exe, ck)
    finally:
        for _k, _v in _saved.items():
            if _v is not None:
                os.environ[_k] = _v
    print("self-test: OK" if ok else "self-test: NG")
    return 0 if ok else 1


def _body(exe, ck):
    """self-test の中身。**CI の環境変数を外した状態で呼ばれます。**"""
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        subprocess.run([exe, "init", "-q"], cwd=str(root), check=True)

        # 1) 何も設定していない → **落ちる**
        rc, lines = check(root)
        ck(rc == 1, f"未設定なのに落ちない: {rc}")
        ck(any("core.hooksPath" in x for x in lines), "直し方を出していない")

        # 1.5) **別の置き場を指している → 落ちる。**
        # これが無いと「置き場が違う」判定を潰しても self-test が気づきません
        # （2026-09-07 に仕込みで実測: 潰しても NG 0 件で素通りしました）
        subprocess.run([exe, "config", "core.hooksPath", ".otherhooks"],
                       cwd=str(root), check=True)
        rc, lines = check(root)
        ck(rc == 1, f"**別の置き場を指しているのに落ちない**: {rc}")
        ck(any(".otherhooks" in x for x in lines),
           f"どこを指しているかを出していない: {lines}")

        # 2) 設定したが呼ぶ先が無い → 落ちる
        subprocess.run([exe, "config", "core.hooksPath", ".githooks"],
                       cwd=str(root), check=True)
        rc, _ = check(root)
        ck(rc == 1, f"呼ぶ先が無いのに落ちない: {rc}")

        # 3) 在るが verify.sh を呼んでいない → **落ちる**（在るだけで通さない）
        hd = root / ".githooks"; hd.mkdir()
        hk = hd / "pre-push"
        hk.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        hk.chmod(0o755)
        rc, lines = check(root)
        ck(rc == 1, f"**何も検査しないフックを通した**: {rc}")
        ck(any("verify.sh" in x for x in lines), "理由を出していない")

        # 4) ちゃんと呼んでいる → 通る
        hk.write_text("#!/bin/sh\nsh design/verify.sh || exit 1\n", encoding="utf-8")
        hk.chmod(0o755)
        rc, _ = check(root)
        ck(rc == 0, f"効いているのに落ちる: {rc}")

        # 4.1) **呼ぶ行を注釈にしたら落ちる**（#165・2026-12-25）。雛形で、呼ぶ行だけの頭に # を付けた形も
        real = (Path(__file__).resolve().parent.parent / "ci/app-pre-push").read_text(encoding="utf-8")

        def off(*names):
            """雛形の、names を呼ぶ行だけを注釈にする。"""
            return "\n".join("# " + x if any(n in x for n in names) and not x.lstrip().startswith(("#", "echo", "if", "elif")) else x
                             for x in real.split("\n"))
        ck(off("verify.sh", "stage_compare.py").count("\n# ") >= real.count("\n# ") + 2, "雛形の、検査を呼ぶ行が見つからない")
        for want_rc, body in ((1, "#!/bin/sh\n# bash design/verify.sh\nexit 0\n"), (1, "#!/bin/sh\nexit 0  # bash design/verify.sh\n"),
                              (1, off("verify.sh", "stage_compare.py")), (1, off("stage_compare.py")),
                              (1, "echo 'bash design/verify.sh を回してください'\n"), (1, "[ -f design/verify.sh ] || exit 1\n"),
                              (0, real), (0, "[ -f design/verify.sh ] && bash design/verify.sh  # 検査\n"), (0, "V=design/verify.sh\nbash \"$V\"\n"),
                              (0, "out=$(bash design/verify.sh 2>&1) || exit 1\n"), (0, "[ $# -gt 0 ] && CI= bash \\\n  design/verify.sh\n"),
                              (0, "if ! bash \"$R/design/verify.sh\"; then echo 'don\\'; exit 1; fi\n"), (0, "bash design/verify.sh >&2 || { echo \"a\nb\"; exit 1; }\n"),
                              # 正しいのに「まだ」と言っていた形
                              (0, "# 検査します \\\nbash design/verify.sh\n"),
                              (0, "if [ ! -f design/harness/tools/stage_compare.py ]; then echo 古い; fi\nbash design/verify.sh\n"),
                              (0, 'echo "$(bash design/verify.sh)"\n'), (0, 'printf "%s\\n" "$(bash design/verify.sh)"\n'),
                              (0, '[ "$(bash design/verify.sh)" = x ] || true\n'), (0, "echo `bash design/verify.sh`\n"),
                              # 似ているが、回らない形
                              (1, "echo '$(bash design/verify.sh)'\n"), (1, 'echo "$(ls design/verify.sh)"\n'), (1, 'echo "\\$(bash design/verify.sh)"\n'),
                              (1, "# x $(bash design/verify.sh)\n"),
                              (1, "[ -f design/harness/tools/stage_compare.py ] || exit 1\nbash design/verify.sh release app\n"),
                              (1, "[ -f design/harness/tools/stage_compare.py ] || exit 1\nbash design/verify.sh \\\n  release app\n"),
                              (0, "[ -f design/harness/tools/stage_compare.py ] || exit 1\nbash design/verify.sh \\\n  release app\nbash \\\n  design/verify.sh\n")):
            hk.write_text(body, encoding="utf-8")
            rc, lines = check(root)
            ck(rc == want_rc, f"**呼んでいるかの見分けが違う**（{want_rc} のはず）: {rc} {lines} {body[-120:]!r}")
        hk.write_text("#!/bin/sh\nsh design/verify.sh || exit 1\n", encoding="utf-8")

        # 4.5) **絶対パスで設定していても通る**（#103）。
        # 案件がリポジトリの直下に無いと、`stage_check --stages` が
        # フックを見つけられず、絶対パスにするしかない場面があります。
        # **文字列で `.githooks` と比べていたときは、ここで落ちていました**
        # ——どちらか一方しか緑にできない状態でした（2026-09-09・QnD で実測）。
        subprocess.run([exe, "config", "core.hooksPath", str(hd.resolve())],
                       cwd=str(root), check=True)
        rc, lines = check(root)
        ck(rc == 0, f"**絶対パスで設定したら落ちた**（#103）: {rc} / {lines}")
        ck(any("pre-push" in x for x in lines), f"どこを見たかを出していない: {lines}")

        # 4.6) **リポジトリの外を指していたら落ちる**（絶対パスを許した代わりに要る）。
        # 外に置くと版管理されず、配っても付いてきません
        import tempfile as _tf
        with _tf.TemporaryDirectory() as _out:
            _od = Path(_out) / "hooks"; _od.mkdir()
            _oh = _od / "pre-push"
            _oh.write_text("#!/bin/sh\nsh design/verify.sh || exit 1\n", encoding="utf-8")
            _oh.chmod(0o755)
            subprocess.run([exe, "config", "core.hooksPath", str(_od.resolve())],
                           cwd=str(root), check=True)
            rc, lines = check(root)
            ck(rc == 1, f"**リポジトリの外を指しているのに通した**: {rc}")
            ck(any("リポジトリの外" in x for x in lines),
               f"外だと言っていない: {lines}")
        subprocess.run([exe, "config", "core.hooksPath", ".githooks"],
                       cwd=str(root), check=True)

        # 5) 実行ビットを外す → 落ちる（POSIX のみ）
        if os.name != "nt":
            hk.chmod(0o644)
            rc, _ = check(root)
            ck(rc == 1, f"**実行ビットが無いのに通した**: {rc}")
            hk.chmod(0o755)

        # 6) CI では見ない
        os.environ["HARNESS_MACHINE"] = "CI"
        subprocess.run([exe, "config", "--unset", "core.hooksPath"],
                       cwd=str(root), check=False)
        rc, _ = check(root)
        ck(rc == 0, f"CI なのに落ちる: {rc}")
        del os.environ["HARNESS_MACHINE"]

        # 7) git のリポジトリでなければ **2**
        with tempfile.TemporaryDirectory() as td2:
            rc, _ = check(Path(td2))
            ck(rc == 2, f"リポジトリの外なのに 2 を返さない: {rc}")

            # 8) **入口（main）まで通す。** `check` だけを見ていると、
            # 入口の落とす帰り道が**一度も走らない**（2026-09-07・
            # attack/mutation_test.py が「理由なしの素通り 2 件」として出した）
            import contextlib, io
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
                rc = main(["--root", td2])
            ck(rc == 2, f"**入口がリポジトリの外で 2 を返さない**: {rc}")

        subprocess.run([exe, "config", "--unset", "core.hooksPath"],
                       cwd=str(root), check=False)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            rc = main(["--root", str(root)])
        ck(rc == 1, f"**入口が未設定で 1 を返さない**: {rc}")
        subprocess.run([exe, "config", "core.hooksPath", ".githooks"],
                       cwd=str(root), check=True)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            rc = main(["--root", str(root)])
        ck(rc == 0, f"**入口が効いているのに 0 を返さない**: {rc}")


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="押す前の関門が、この機体で実際に効いているか")
    ap.add_argument("--root", type=Path, default=Path("."))
    ap.add_argument("--hooks-path", default=".githooks")
    ap.add_argument("--hook", default="pre-push")
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args(argv)
    if a.self_test:
        return self_test()
    rc, lines = check(a.root, a.hooks_path, a.hook)
    for x in lines:
        print(x, file=sys.stderr if rc else sys.stdout)
    # **落とす帰り道を式で書きます**（`return rc` にしない）。
    # 変異試験は「落ちる経路がソースに在るか」を見て測る対象を決めるので、
    # 変数で返すと**測れない道具**に分類され、素通りの分母から外れます
    # （2026-09-07・attack/mutation_test.py が実際にこの道具を弾きました）。
    if rc == 2:
        return 2
    if rc != 0:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
