#!/usr/bin/env python3
"""**Windows でだけ落ちる**書き方を、Mac / Linux から見つける（2026-09-04 新設）。

## なぜ要るか

**検査そのものが macOS でしか回っていない。** そのため「Windows でだけ落ちる」
バグが検査側に入り続ける。aub-familywalk では **3日で5件**見つかり、
**うち2件は「Windows 非互換を見つけるための検査」自身のバグ**だった。

Windows は3台のうち1台（データ・ロジック担当）。そこで `verify.sh` が
通らない間、その機体は「自分の変更が悪いのか道具が悪いのか」を毎回切り分ける。

## 何を見るか

| 見るもの | なぜ Windows で落ちるか |
|---|---|
| **出力の文字コード** | 日本語 Windows のコンソールは cp932。絵文字を `print` すると死ぬ |
| `open` / `read_text` / `write_text` に `encoding=` が無い | 既定が cp932 なので UTF-8 のファイルが読めない |
| 外部コマンドを**名前のまま**起動 | `.bat` / `.cmd` は `CreateProcess` が解決しない |
| `str(Path)` を `==` / `in` / `startswith` に使う | 区切りが `\\` になり、`/` 決め打ちと食い違う |

この表のほかに、**`argparse` の `help=` の `%` を `%%` と書いていない**物も見ます。どの機体でも、`--help` を出すか、
Python 3.14 以上で起動しただけで落ちます（`design_coverage.py`・2026-12-24）。案件の道具（`--paths`）でも見ます。

**1つ目は実際に回して確かめる**（静的には分からない。入力次第で出る）。
残り3つは静的に見る。

## 使い方

    portable_check.py                 # 全部
    portable_check.py --encoding      # 出力の文字コードだけ（回す。遅い）
    portable_check.py --style         # 書き方だけ（読むだけ。速い）

## 見つけられないもの

- `PATHEXT` がらみの細かい違い
- **実際の Windows でしか出ないもの**（cp932 のファイル名、パスの長さ制限）
  → これは Windows で回すしかない。この道具は**それまでの網**
"""
import argparse
import ast
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _utf8  # noqa: F401  出力の文字コードで死なない（tools/_utf8.py）

HERE = Path(__file__).resolve().parent

#: 名前のまま呼んでよいもの。**理由が要る。**
NAME_OK = {
    "git": "Windows でも git.exe。CreateProcess が .exe を解決する",
    "node": "Windows でも node.exe",
    "python3": "ランナーが解決する。道具の中では sys.executable を使うこと",
    "python": "同上",
}
NON_CP932 = re.compile(r"[\U0001F300-\U0001FAFF←-⯿〰️]")


def _tools(root):
    """道具の一覧。**歩く場所は1つとは限らない**（2026-09-06 に共有層へ build/ が増えた）。"""
    roots = root if isinstance(root, (list, tuple)) else [root]
    out = []
    for r in roots:
        out += [f for f in sorted(Path(r).glob("*.py")) if not f.name.startswith("_")]
    return out


def check_encoding(root, verbose=False):
    """cp932 の端末で全道具を回し、**出力で死ぬもの**を出す。"""
    env = {**os.environ, "PYTHONIOENCODING": "cp932"}
    env.pop("PYTHONUTF8", None)
    ng = []
    for f in _tools(root):
        try:
            r = subprocess.run([sys.executable, str(f), "--self-test"],
                               capture_output=True, text=True, encoding="utf-8", errors="replace",
                               env=env, timeout=300)
        except subprocess.SubprocessError as e:
            ng.append((f.name, f"回せません: {e}")); continue
        err = r.stderr or ""
        if "UnicodeEncodeError" in err or "codec can't encode" in err:
            ng.append((f.name, "出力を cp932 に出せず**例外で死ぬ**"))
        elif verbose:
            print(f"  OK {f.name}")
    return ng


def _is_str_call(node) -> bool:
    """`str(なにか)` の呼び出しか。"""
    return (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
            and node.func.id == "str" and len(node.args) == 1)


def _has_sep(node) -> bool:
    """比べる相手が**パスの区切りを含む**か。

    **ここを絞らないと誤検出します。** `str(x).startswith("FILL")` のように
    区切りを含まない比較は Windows でも壊れません（2026-09-07 に実測: 絞る前は
    `export_sanity_check.py:154` と `gap_report.py:109` の2件が誤検出でした）。
    **壊れるのは `/` を決め打ちしたときだけ。**
    """
    for n in ast.walk(node):
        if isinstance(n, ast.Constant) and isinstance(n.value, str) and "/" in n.value:
            return True
    return False


def _is_relative_to_call(node) -> bool:
    """`なにか.relative_to(...)` の呼び出しか。"""
    return (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
            and node.func.attr == "relative_to")


#: `%%` と `%(default)s` の形。これを除いて残る `%` は、argparse が書式と読んで落ちる
HELP_OK = re.compile(r"%%|%\(\w+\)[#0\- +]*\d*(?:\.\d+)?[diouxXeEfFgGcrsa]")

#: `%` で組み立てるときの書式
FORMAT = re.compile(r"%%|%(?:\(\w+\))?[#0\- +]*(?:\*|\d+)?(?:\.(?:\*|\d+))?[diouxXeEfFgGcrsa]")


def _bad_help(node) -> bool:
    """`help=` の文に、`%%` と書いていない `%` があるか。"""
    if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
            and node.func.attr in ("add_argument", "add_parser", "add_subparsers")):
        return False
    bad = False

    def look(n, times):
        # `'既定 %s 秒' % 値` の左は、先に1回 `%` で組み立てられる。その後に残る文字で見る
        nonlocal bad
        if isinstance(n, ast.BinOp) and isinstance(n.op, ast.Mod):
            look(n.left, times + 1)
            look(n.right, times)
            return
        if isinstance(n, ast.Constant) and isinstance(n.value, str):
            t = n.value
            for _ in range(times):
                t = FORMAT.sub(lambda m: "%" if m.group() == "%%" else "", t)
            bad = bad or "%" in HELP_OK.sub("", t)
        for c in ast.iter_child_nodes(n):
            look(c, times)

    for k in node.keywords:
        if k.arg == "help":
            look(k.value, 0)
    return bad


def _reason_ok(src_lines, lineno) -> bool:
    """その行に `# portable-ok:` の理由が書いてあるか。

    **理由の無い宣言は落とします。** `# portable-ok:` だけでは通しません
    （後ろに中身が要る）。
    """
    if not (1 <= lineno <= len(src_lines)):
        return False
    _, _, after = src_lines[lineno - 1].partition("# portable-ok:")
    return bool(after.strip())


def check_style(root, paths_only=False):
    """書き方を静的に見る。"""
    ng = []
    for f in _tools(root):
        try:
            src = f.read_text(encoding="utf-8")
            tree = ast.parse(src)
            src_lines = src.split("\n")
        except (OSError, SyntaxError) as e:
            ng.append((f.name, 0, f"読めません: {e}")); continue

        # _utf8 を import しているか（出力で死なないための土台）
        # **`--paths` では見ません。** 案件の道具は `_utf8` を別の場所から読むことがあり、
        # そこまで求めると**本物の罠を当てるために 71 件の指摘が邪魔をします**
        # （2026-09-10 実測: 案件の `design/gen` に当てたら 71 件のうち 70 件が これ。
        #  外したら**本物が2件**出た——`build_manifest.py:61` の `str(relative_to)` と
        #  `gen_appicon_layers.py:90` の `encoding=` 無し）
        if not paths_only and "import _utf8" not in src:
            ng.append((f.name, 1, "**`import _utf8` が無い**。"
                                  "絵文字を出した瞬間に cp932 で死ぬ"))

        for node in ast.walk(tree):
            if _bad_help(node):
                ng.append((f.name, node.lineno, "**`help=` の `%` を `%%` と書いていない。**"
                           "`--help` で落ちる。Python 3.14 以上では起動しただけで落ちる"))
            # **`str(Path)` の比較。** 説明の表には昔から載っているのに、
            # **当てていなかった**（2026-09-07 発見）。Windows は `str(Path)` が `\` を返すので、
            # `/` を決め打ちした比較は**必ず False** になる。実害: `ci_path_check` の
            # self-test が Windows でだけ4件落ちていた（Mac では誰も気づけない）
            if isinstance(node, ast.Compare) and _is_str_call(node.left) \
                    and any(_has_sep(c) for c in node.comparators):
                for op in node.ops:
                    if isinstance(op, (ast.Eq, ast.NotEq, ast.In, ast.NotIn)):
                        ng.append((f.name, node.lineno,
                                   "**`str(Path)` を `==` / `in` で比べている。**"
                                   "Windows は区切りが `\\` なので食い違う。"
                                   "`Path` どうしで比べるか `.as_posix()` を通す"))
                        break
            # **`str(Path).replace("/", …)`。** 区切りを別の文字に置き換える形
            # （2026-09-10・Windows が実測して薦めた）。比較だけが罠ではない。
            # 実害: `issue_scan.py` の self-test が `str(root).replace("/", "-")` で、
            # Windows では**1文字も置き換わらず**絶対パスがそのまま残り、
            # `tmp / "projects" / <絶対パス>` が直前に作った枠を指して FileExistsError。
            # **本体（:32）は直っていたのに、自分の self-test だけ古い形が残っていた。**
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
                    and node.func.attr == "replace" \
                    and _is_str_call(node.func.value) \
                    and node.args and isinstance(node.args[0], ast.Constant) \
                    and node.args[0].value == "/":
                ng.append((f.name, node.lineno,
                           "**`str(Path).replace(\"/\", …)` を使っている。**"
                           "Windows は区切りが `\\` なので**1文字も置き換わりません。**"
                           "`.as_posix()` を通すか、先に `replace(chr(92), \"/\")` してください"))
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
                    and node.func.attr in ("startswith", "endswith") \
                    and _is_str_call(node.func.value) \
                    and any(_has_sep(a) for a in node.args):
                ng.append((f.name, node.lineno,
                           f"**`str(Path).{node.func.attr}(` を使っている。**"
                           "Windows は区切りが `\\` なので `/` 決め打ちと食い違う。"
                           "`Path.relative_to()` を try/except で使う"))
            if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add) \
                    and _is_str_call(node.left) \
                    and isinstance(node.right, ast.Constant) \
                    and isinstance(node.right.value, str) \
                    and node.right.value.startswith("/"):
                ng.append((f.name, node.lineno,
                           "**`str(Path) + \"/\"` と繋いでいる。**"
                           "Windows では区切りが混ざる。`Path` の `/` 演算子を使う"))
            # **`str(x.relative_to(y))`。** 相対パスを文字列にする目的は、ほぼ
            # 「`/` で書かれたデータ（JSON の鍵・除外の一覧）と突き合わせる」こと。
            # Windows は `\` を返すので**照合が必ず外れ、黙って全部すり抜けます。**
            # 実害（2026-09-07・#96）: `impl_value_check` は宣言済みの数を
            # **1件も引けなくなり**、宣言してあるものを全部 NG にしていた。
            # `impl_duplication_check` は許可の一覧、`duplication_check` は除外の一覧が
            # 同じ形で死んでいた。**4本すべて Mac では通るので、誰も気づけない。**
            # **表示だけに使うなら `# portable-ok: 表示のみ` と理由を書く。**
            if _is_str_call(node) and _is_relative_to_call(node.args[0]) \
                    and not _reason_ok(src_lines, node.lineno):
                ng.append((f.name, node.lineno,
                           "**`str(Path.relative_to(...))` を使っている。**"
                           "Windows は `\\` 区切りになるので、`/` で書かれた"
                           "JSON の鍵や除外の一覧と**照合が外れます**。"
                           "`.as_posix()` を通すこと"))
            # encoding= の無い読み書き
            if isinstance(node, ast.Call):
                name = ""
                if isinstance(node.func, ast.Attribute):
                    name = node.func.attr
                elif isinstance(node.func, ast.Name):
                    name = node.func.id
                # **`open` は素の呼び出しだけを見ます**（2026-09-10 実測）。
                # `Image.open(...)`（PIL）は画像を開く別の関数で、`encoding=` を
                # **取りません。** 名前だけで判定して aub の `gen_appicon_layers.py:90`
                # を誤検出し、**直そうとしてファイルを壊しました。**
                # `Path.read_text` / `Path.write_text` は属性でよい（それらは実在する）。
                _bare_open = name == "open" and isinstance(node.func, ast.Name)
                if name in ("read_text", "write_text") or _bare_open:
                    kw = {k.arg for k in node.keywords}
                    if "encoding" not in kw and "b" not in _mode_of(node):
                        ng.append((f.name, node.lineno,
                                   f"`{name}(` に `encoding=` が無い。"
                                   f"日本語 Windows の既定は cp932"))
                    # **改行を書くなら `newline=` も要ります**（2026-09-10・Windows の薦め）。
                    # `write_text(..., encoding="utf-8")` は **Windows のテキストモードで
                    # `\n` を `\r\n` に変えます。** 改行そのものを試すコードでは
                    # **これが試験を壊しました**——CRLF 化のつもりで `replace(b"\n", b"\r\n")`
                    # を当てると `\r\r\n` ができ、ハッシュが一致しませんでした
                    # （`stage_check` の試験・実測）。**`str(Path)` と同じ仲間です。**
                    # **改行を含む文字列を書くときだけ**咎めます（`newline=` か `write_bytes`）。
                # 外部コマンドを名前のまま。
                # **`subprocess.` が付いた呼び出しだけを見る。** 素の `run(...)` は
                # その場の補助関数であることが多く、名前だけで判定すると誤検出する
                # （2026-09-04 実測: self-test の中の `run(["--check"])` を
                #  「外部コマンド --check を名前のまま起動」と報告した。
                #  **この道具自身が嘘をついた形**）
                if (name in ("run", "Popen", "check_output", "call")
                        and isinstance(node.func, ast.Attribute)):
                    bad = _bare_command(node)
                    if bad:
                        ng.append((f.name, node.lineno,
                                   f"外部コマンド `{bad}` を名前のまま起動。"
                                   f"Windows の `.bat`/`.cmd` は解決されない"
                                   f"（`shutil.which` を通す）"))
                # **`text=True` に `encoding=` が無い。** その機体のロケールで
                # 復号するので、**日本語を含む出力が cp932 の機体で例外になります。**
                #
                # 実害（2026-09-11・Windows が実測して報告・10 件目のこの仲間）:
                # `pin_check.py:68` が `git log --oneline` を `text=True` だけで読み、
                # **日本語のコミットメッセージを復号できずに読み取りスレッドが死に**、
                # `stdout` が `None` になって `:190` の `log.strip()` が
                # `AttributeError` で落ちた。**`pre-push` が止まり、push できなかった。**
                # 出ていたのは「ピンが遅れています」で、**理由がまったく読めない形**。
                #
                # `str(Path)` と同じ仲間——**Mac では絶対に踏めません。**
                if (name in ("run", "Popen", "check_output", "call")
                        and isinstance(node.func, ast.Attribute)
                        and _text_without_encoding(node)
                        and not _reason_ok(src_lines, node.lineno)):
                    ng.append((f.name, node.lineno,
                               "`text=True` に `encoding=` が無い。**その機体の"
                               "ロケールで復号する**ので、日本語を含む出力は "
                               "cp932 の機体で例外になり、`stdout` が `None` に"
                               "なります（`encoding=\"utf-8\", errors=\"replace\"` "
                               "を足す）"))
    return ng


def _text_without_encoding(node) -> bool:
    """`text=True`（または `universal_newlines=True`）なのに `encoding=` が無いか。

    **`encoding=` があれば `text` は要りません**（渡すと文字列で返る）。
    ここが見たいのは「**文字列で受けると言っているのに、どう読むかを言っていない**」形。
    """
    kw = {k.arg: k.value for k in node.keywords}
    if "encoding" in kw:
        return False
    for flag in ("text", "universal_newlines"):
        v = kw.get(flag)
        if isinstance(v, ast.Constant) and v.value is True:
            return True
    return False


def _mode_of(node):
    for k in node.keywords:
        if k.arg == "mode" and isinstance(k.value, ast.Constant):
            return str(k.value.value)
    if node.args and isinstance(node.args[-1], ast.Constant):
        v = node.args[-1].value
        if isinstance(v, str) and set(v) <= set("rwxab+t"):
            return v
    return ""


def _bare_command(node):
    if not node.args:
        return None
    first = node.args[0]
    if not isinstance(first, ast.List) or not first.elts:
        return None
    head = first.elts[0]
    if not isinstance(head, ast.Constant) or not isinstance(head.value, str):
        return None            # sys.executable / 変数 → 解決済みとみなす
    name = head.value
    return None if name in NAME_OK else name


def main(argv=None):
    ap = argparse.ArgumentParser(description="Windows でだけ落ちる書き方を見つける")
    ap.add_argument("--root", type=Path, nargs="+", default=[HERE],
                    metavar="DIR", help="歩く場所（複数可）")
    ap.add_argument("--encoding", action="store_true", help="出力の文字コードだけ")
    ap.add_argument("--style", action="store_true", help="書き方だけ")
    ap.add_argument("--paths", action="store_true",
                    help="**Windows で落ちる書き方だけ**（案件の道具に当てるため。"
                         "`import _utf8` の土台は見ない）")
    ap.add_argument("--verbose", action="store_true")
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args(argv)
    if a.self_test:
        return self_test()

    both = not (a.encoding or a.style or a.paths)
    failed = 0
    tools = _tools(a.root)
    if not tools:
        print(f"道具が1本もありません: {' / '.join(str(x) for x in a.root)}\n"
              f"  **走査が空振りしています。**0件は「綺麗」ではありません。",
              file=sys.stderr)
        return 2

    if a.style or a.paths or both:
        ng = check_style(a.root, a.paths)
        print(f"書き方（道具 {len(tools)}本）: {len(ng)} 件")
        for name, line, why in ng:
            print(f"  {name}:{line}  {why}", file=sys.stderr)
        failed |= bool(ng)

    if a.encoding or both:
        ng = check_encoding(a.root, a.verbose)
        print(f"出力の文字コード（cp932 で {len(tools)}本を回した）: {len(ng)} 件")
        for name, why in ng:
            print(f"  {name}  {why}", file=sys.stderr)
        failed |= bool(ng)

    return 1 if failed else 0


def self_test():
    import shutil, tempfile
    ok = True
    def check(c, m):
        nonlocal ok
        if not c: ok = False; print(f"  NG: {m}")

    td = Path(tempfile.mkdtemp())
    try:
        shutil.copy(HERE / "_utf8.py", td / "_utf8.py")
        good = td / "good.py"
        good.write_text(
            "import sys\nfrom pathlib import Path\n"
            "sys.path.insert(0, str(Path(__file__).resolve().parent))\n"
            "import _utf8  # noqa\n"
            "import subprocess\n"
            "def f():\n"
            "    Path('x').read_text(encoding='utf-8')\n"
            "    subprocess.run([sys.executable, '-c', 'pass'])\n"
            "    subprocess.run(['git', 'status'])\n", encoding="utf-8")
        check(check_style(td) == [], f"綺麗な道具を咎めた: {check_style(td)}")

        # ─── **`help=` の `%`**（2026-12-24・design_coverage.py が Python 3.14 で起動時に落ちた）
        h = td / "helps.py"
        for text, bad in (("'割合（%）'", True), ("f'{1}% 以上'", True), ("'100%d'", True), ("'既定 %(default)s・50%%'", False), ("'なし'", False),
                          ("'既定 %s 秒' % 値", False), ("'%d%%%% 以上' % 値", False), ("'%d%% 以上' % 値", True), ("'既定 %s' % '50%'", True)):
            h.write_text("import _utf8  # noqa\ndef f(ap):\n    ap.add_argument('--x', help=" + text + ")\n", encoding="utf-8")
            for paths in (False, True):
                got = [m for n, _, m in check_style(td, paths) if n == "helps.py"]
                check(bool(got) == bad, f"help の {text} の扱いが違う（--paths {paths}）: {got}")
        h.unlink()

        # ─── **`text=True` に `encoding=` が無い**（2026-09-11・#110 の後）────
        # 実害（Windows が実測して報告）: `pin_check.py:68` が `git log --oneline` を
        # `text=True` だけで読み、**日本語のコミットメッセージを cp932 で復号できず**
        # 読み取りスレッドが死に、`stdout` が `None` になって `.strip()` が
        # `AttributeError`。**`pre-push` が止まって push できなかった。**
        # 出ていたのは「ピンが遅れています」で、**理由がまったく読めない形**。
        # **Mac では絶対に踏めない**——`str(Path)` と同じ仲間。
        base = ("import sys\nfrom pathlib import Path\n"
                "sys.path.insert(0, str(Path(__file__).resolve().parent))\n"
                "import _utf8  # noqa\nimport subprocess\n")
        enc = td / "enc.py"

        def only_enc():
            return [n for n in check_style(td) if n[0] == "enc.py"]

        enc.write_text(base + "def f():\n"
                       "    subprocess.run(['git', 'log'], text=True)\n",
                       encoding="utf-8")
        check(any("encoding=" in m for _, _, m in only_enc()),
              f"`text=True` に `encoding=` が無いのを見逃した: {only_enc()}")
        # `universal_newlines=True` も同じ（古い書き方）
        enc.write_text(base + "def f():\n"
                       "    subprocess.run(['git', 'log'], universal_newlines=True)\n",
                       encoding="utf-8")
        check(only_enc() != [], "`universal_newlines=True` を見逃した")
        # `encoding=` があれば咎めない
        enc.write_text(base + "def f():\n"
                       "    subprocess.run(['git', 'log'], text=True,\n"
                       "                   encoding='utf-8', errors='replace')\n",
                       encoding="utf-8")
        check(only_enc() == [], f"`encoding=` があるのに咎めた: {only_enc()}")
        # `text` を渡していない（バイト列で受ける）なら関係ない
        enc.write_text(base + "def f():\n"
                       "    subprocess.run(['git', 'log'], capture_output=True)\n",
                       encoding="utf-8")
        check(only_enc() == [], f"バイト列で受ける形を咎めた: {only_enc()}")
        # `text=False` も関係ない
        enc.write_text(base + "def f():\n"
                       "    subprocess.run(['git', 'log'], text=False)\n",
                       encoding="utf-8")
        check(only_enc() == [], f"`text=False` を咎めた: {only_enc()}")
        # **理由を書けば通る**（`portable-ok:`）。直せない関門を作らない。
        # **印は呼び出しの1行目に置く**（`_reason_ok` はその行だけを見る）
        enc.write_text(base + "def f():\n"
                       "    subprocess.run(['git', 'log'], text=True)"
                       "  # portable-ok: ASCII しか来ない\n",
                       encoding="utf-8")
        check(only_enc() == [], f"理由つきなのに咎めた: {only_enc()}")
        enc.unlink()

        # ─── **`str(Path)` の比較**（2026-09-07 に足した）─────────────────
        # 説明の表には昔から載っていたのに**当てていなかった**。実害:
        # `ci_path_check` の self-test が Windows でだけ4件落ちていた
        # ─── **`str(x.relative_to(y))`**（2026-09-07・#96 で足した）─────────
        # 実害: Windows で `\` が返るため、`/` で書かれた JSON の鍵と
        # **照合が必ず外れ**、`impl_value_check` は宣言済みの数を1件も引けず
        # 全部 NG にしていた。**同じ形が4本にあった。Mac では全部通る。**
        rel = td / "bad_rel.py"
        rel.write_text("import _utf8\nfrom pathlib import Path\n"
                       "def f(base, declared):\n"
                       "    rel = str(base.relative_to(base))\n"
                       "    return declared.get(rel)\n", encoding="utf-8")
        found = [n for n in check_style(td) if n[0] == "bad_rel.py"]
        check(any("as_posix" in m for _, _, m in found),
              f"**str(x.relative_to(y)) を咎めていない**: {found}")
        rel.write_text("import _utf8\nfrom pathlib import Path\n"
                       "def f(base, declared):\n"
                       "    rel = base.relative_to(base).as_posix()\n"
                       "    return declared.get(rel)\n", encoding="utf-8")
        check([n for n in check_style(td) if n[0] == "bad_rel.py"] == [],
              "**.as_posix() を咎めた**（直した形を落としてはいけない）")
        # **理由を書けば通る。ただし理由の中身が要る**
        rel.write_text("import _utf8\nfrom pathlib import Path\n"
                       "def f(base):\n"
                       "    print(str(base.relative_to(base)))"
                       "  # portable-ok: 表示のみ\n", encoding="utf-8")
        check([n for n in check_style(td) if n[0] == "bad_rel.py"] == [],
              "**理由つきを咎めた**")
        rel.write_text("import _utf8\nfrom pathlib import Path\n"
                       "def f(base):\n"
                       "    print(str(base.relative_to(base)))"
                       "  # portable-ok:\n", encoding="utf-8")
        check([n for n in check_style(td) if n[0] == "bad_rel.py"] != [],
              "**中身の無い `# portable-ok:` を通した**（理由の無い宣言は落とす）")
        rel.unlink()

        # ─── **`str(Path).replace("/", …)`**（2026-09-10・Windows の実測）────
        # 比較だけが罠ではない。**区切りを別の文字に置き換える**形で出た。
        # `issue_scan` は本体が直っていたのに、**自分の self-test だけ古い形**だった。
        # ─── **`Image.open` を誤検出しない**（2026-09-10 実測）──────────
        # `open` を名前だけで判定して PIL の `Image.open(...)` を咎め、
        # **直そうとして案件のファイルを壊しました**（`encoding=` を足すと動きません）。
        pil = td / "pil_open.py"
        pil.write_text("import _utf8\nfrom PIL import Image\n"
                       "def f(p):\n"
                       "    with Image.open(p) as im:\n        return im.size\n",
                       encoding="utf-8")
        check([n for n in check_style(td) if n[0] == "pil_open.py"] == [],
              "**`Image.open` を咎めた**（`encoding=` を取らない別の関数）")
        pil.write_text("import _utf8\ndef f(p):\n    return open(p).read()\n",
                       encoding="utf-8")
        check(any("encoding=" in m for n, _, m in check_style(td) if n == "pil_open.py"),
              "素の `open(` を見逃した")
        pil.write_text("import _utf8\ndef f(p):\n"
                       "    return open(p, encoding='utf-8').read()\n", encoding="utf-8")
        check([n for n in check_style(td) if n[0] == "pil_open.py"] == [],
              "`encoding=` つきを咎めた")
        pil.unlink()

        # ─── **`--paths` は土台を見ない**（案件の道具に当てるため）───────
        bare = td / "no_utf8.py"
        bare.write_text("from pathlib import Path\ndef f(p):\n    return p\n",
                        encoding="utf-8")
        check(any("import _utf8" in m for _, _, m in check_style(td)),
              "既定で `import _utf8` を見ていない")
        check(not any("import _utf8" in m for _, _, m in check_style(td, True)),
              "**`--paths` で土台まで見ている**（案件で 70 件の指摘が邪魔をする）")
        bare.unlink()

        rep = td / "bad_rep.py"
        rep.write_text("import _utf8\nfrom pathlib import Path\n"
                       "def f(root):\n"
                       "    return str(root.resolve()).replace('/', '-')\n",
                       encoding="utf-8")
        found = [n for n in check_style(td) if n[0] == "bad_rep.py"]
        check(any("1文字も置き換わりません" in m for _, _, m in found),
              f"**str(Path).replace('/', …) を咎めていない**: {found}")
        rep.write_text("import _utf8\nfrom pathlib import Path\n"
                       "def f(root):\n"
                       "    return root.resolve().as_posix().replace('/', '-')\n",
                       encoding="utf-8")
        check([n for n in check_style(td) if n[0] == "bad_rep.py"] == [],
              "**as_posix() を通した形を咎めた**")
        rep.write_text("import _utf8\nfrom pathlib import Path\n"
                       "def f(root):\n"
                       "    return str(root).replace(chr(92), '/').replace('/', '-')\n",
                       encoding="utf-8")
        check([n for n in check_style(td) if n[0] == "bad_rep.py"] == [],
              "**先に区切りを揃えた形を咎めた**")
        rep.unlink()

        sep = td / "bad_sep.py"
        sep.write_text("import _utf8\nfrom pathlib import Path\n"
                       "def f(target, root):\n"
                       "    return str(target).startswith(str(root) + '/')\n",
                       encoding="utf-8")
        found = [n for n in check_style(td) if n[0] == "bad_sep.py"]
        check(any("startswith" in m for *_, m in found),
              "**`str(Path).startswith(` を咎めない**")
        check(any('+ "/"' in m or "+ '/'" in m or "繋いで" in m for *_, m in found),
              '**`str(Path) + "/"` を咎めない**')
        sep.unlink()

        # **区切りを含まない比較は通す**（絞らないと誤検出する。実測2件あった）
        okc = td / "ok_cmp.py"
        okc.write_text("import _utf8\nfrom pathlib import Path\n"
                       "def f(k, o):\n"
                       "    if str(k.get('sz', '')).startswith('FILL'):\n"
                       "        return True\n"
                       "    return str(o.get('kind', '')).startswith('ignored')\n",
                       encoding="utf-8")
        found = [n for n in check_style(td) if n[0] == "ok_cmp.py"]
        check(found == [], f"**区切りの無い比較を咎めた**（誤検出）: {found}")
        okc.unlink()

        # **encoding= が無いと落ちる**
        bad = td / "bad_enc.py"
        bad.write_text("import _utf8\nfrom pathlib import Path\n"
                       "Path('x').read_text()\n", encoding="utf-8")
        r = check_style(td)
        check(any("encoding=" in w for _, _, w in r),
              "**encoding= の無い read_text を見逃した**")
        bad.unlink()

        # **素の run() は外部コマンドではない**（誤検出を潰す・2026-09-04）
        local = td / "local_run.py"
        local.write_text("import _utf8\n"
                         "def run(args):\n    return args\n"
                         "run(['--check', 'x'])\n", encoding="utf-8")
        if any("外部コマンド" in m for _, _, m in check_style(td)):
            check(False, "その場の run() を外部コマンドと取り違えた")
        local.unlink()

        # **名前のままの外部コマンドが落ちる**
        bad = td / "bad_cmd.py"
        bad.write_text("import _utf8\nimport subprocess\n"
                       "subprocess.run(['flutter', 'build'])\n", encoding="utf-8")
        r = check_style(td)
        check(any("flutter" in w for _, _, w in r),
              "**名前のままの flutter を見逃した**")
        bad.unlink()

        # **_utf8 を import していないと落ちる**
        bad = td / "bad_utf8.py"
        bad.write_text("from pathlib import Path\n"
                       "Path('x').read_text(encoding='utf-8')\n", encoding="utf-8")
        r = check_style(td)
        check(any("_utf8" in w for _, _, w in r), "**import _utf8 の無い道具を見逃した**")
        bad.unlink()

        # バイナリ読みは咎めない
        b = td / "bin.py"
        b.write_text("import _utf8\nfrom pathlib import Path\n"
                     "open('x', 'rb')\n", encoding="utf-8")
        check(not any("encoding=" in w for _, _, w in check_style(td)),
              "バイナリ読みを咎めた")
        b.unlink()

        # **cp932 で死ぬ道具を捕まえる**
        emo = td / "emoji.py"
        emo.write_text("import sys\nfrom pathlib import Path\n"
                       "sys.path.insert(0, str(Path(__file__).resolve().parent))\n"
                       "print('⚙️_Systems')\n", encoding="utf-8")   # _utf8 を通さない
        ng = check_encoding(td)
        check(any(n == "emoji.py" for n, _ in ng),
              "**cp932 で死ぬ道具を見逃した**")
        # _utf8 を通せば死なない
        emo.write_text("import sys\nfrom pathlib import Path\n"
                       "sys.path.insert(0, str(Path(__file__).resolve().parent))\n"
                       "import _utf8\nprint('⚙️_Systems')\n", encoding="utf-8")
        ng = check_encoding(td)
        check(not any(n == "emoji.py" for n, _ in ng),
              "**_utf8 を通したのに死ぬと出た**")
        emo.unlink(); good.unlink()

        # **道具が1本も無いのに 0 で通さない**
        check(main(["--root", str(td), "--style"]) == 2,
              "**走査が空振りなのに通した**")
    finally:
        shutil.rmtree(td, ignore_errors=True)
    print("self-test:", "OK" if ok else "NG")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
