#!/usr/bin/env python3
"""公開しない案件の名前が、これから公開する物に入っていないかを見る（2026-12-28 新設）。

このリポジトリは公開です。お客さんの案件の名前と経緯が、文書・commit の文・Issue に入っていました。
`privacy_check` は個人の情報（パス・メール・利用者名）だけを見ていて、案件の名前には当たりません。

## 使い方

    python3 tools/names_check.py                       # いまのファイル（git が追跡している物の中身とパス）
    python3 tools/names_check.py --range A..B          # これから送る commit（文と、足した行と、足したパス）
    python3 tools/names_check.py --pre-push            # push 前のフックから（送る物を標準入力で受ける）
    python3 tools/names_check.py --text 下書き.md      # Issue・PR・コメントに書く前の文（- なら標準入力）
    python3 tools/names_check.py --text 文.md --as-file  # 同じ文を、ファイルと同じ語だけで見る（PR の題と本文。CI が使う）
    python3 tools/names_check.py --self-test

0 = 入っていない / 1 = 入っている / 2 = 見ていない（**一覧が読めない・対象が0件**）

語の一覧は `tools/_private.py` の決めた、リポジトリの外の置き場から読みます。**読めなければ 2 で止まります**。
出力には語を書きません（CI のログも公開されるため）。ファイル・行・一覧の何番目の語かだけを出します。

**Issue とコメントでは、どの案件の名前も書きません**（2026-12-28 ユーザー確定）。`--text` は、一覧の `issue:` の語
（ファイルでは止めない案件の名前）も見ます。

## 見ていないもの

- 一覧に無い語。**名前を書かずに、中身で案件が分かる文**（画面の名前・日付・機能の組み合わせ）は、人が読んで直します
- 画像・PDF の中の文字と、過去の履歴。GitHub の Issue の編集の履歴
- `gh issue create` を直接打ったとき（`issue_sync.py` は止まる）。書く前に `--text` に通してください
- 語の途中に、空白・記号以外の字をはさんだ物。`word:` の語が、英字の続きの中にある物（`xxxName`）
"""

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _private
import _utf8  # noqa: F401  出力の文字コードで死なない（tools/_utf8.py）

ZERO = re.compile(r"^0+$")


def git(root, *args):
    r = subprocess.run(["git", "-C", str(root), "-c", "core.quotepath=off", *args], capture_output=True)
    if r.returncode != 0:
        raise RuntimeError(f"git {args[0]} が失敗しました: {r.stderr.decode('utf-8', 'replace').strip()[:200]}")
    return r.stdout.decode("utf-8", "replace")


def in_tree(root):
    """`[(場所, 文)]`。中身とパスの両方。"""
    out = []
    for rel in filter(None, git(root, "ls-files", "-z").split("\0")):
        out.append((f"パス {rel}", rel))
        p = Path(root) / rel
        if p.is_symlink():
            out.append((f"{rel}（リンクの先）", os.readlink(p)))
        elif p.is_file():
            b = p.read_bytes()
            if b"\0" not in b[:8000]:
                out.append((rel, b.decode("utf-8", "replace")))
    return out


def in_commits(root, *revs):
    """commit ごとの、文・足した行・足したパス。**途中で足して消した物も公開される**ので、1つずつ見る。"""
    out = []
    for c in git(root, "rev-list", *revs).split():
        out.append((f"commit {c[:7]} の文", git(root, "log", "-1", "--format=%an%n%B", c)))
        d = git(root, "show", "--format=", "--unified=0", "--no-color", "--no-ext-diff", "--no-textconv",
                "--no-renames", "--diff-merges=first-parent", c)
        added, head = [], True
        for line in d.split("\n"):
            if line.startswith("diff --git "):
                head = True
            elif line.startswith("@@"):
                head = False
            elif head and line.startswith("+++ "):
                added.append(line[4:])
            elif not head and line.startswith("+"):
                added.append(line[1:])
        out.append((f"commit {c[:7]} の足した行", "\n".join(added)))
        names = git(root, "show", "--format=", "--name-only", "--no-renames", "--diff-filter=d", "--diff-merges=first-parent", c)
        out.append((f"commit {c[:7]} のパス", names))
    return out


def pushed(root, remote, stdin):
    """push 前のフックに渡される `<手元の名前> <sha> <先の名前> <sha>` から、これから公開される物を集める。"""
    out, lines = [], [x.split() for x in stdin.splitlines() if x.strip()]
    for f in lines:
        if len(f) != 4:
            raise RuntimeError("push 前のフックの入力が読めません")
        _, new, ref, old = f
        if ZERO.match(new):
            out.append(("枝の削除", ""))         # 消すだけなら、公開される物は無い
            continue
        out.append(("枝やタグの名前", ref))
        if git(root, "cat-file", "-t", new).strip() == "tag":
            out.append((f"タグ {ref} の文", git(root, "cat-file", "-p", new)))
        out += in_commits(root, new, "--not", *([] if ZERO.match(old) or not has(root, old) else [old]), f"--remotes={remote}")
    return out


def has(root, sha):
    return subprocess.run(["git", "-C", str(root), "cat-file", "-e", sha + "^{commit}"], capture_output=True).returncode == 0


def main(argv=None, stdin=None):
    ap = argparse.ArgumentParser(description="公開しない案件の名前が入っていないか")
    ap.add_argument("--root", type=Path, default=Path("."))
    ap.add_argument("--range", metavar="A..B")
    ap.add_argument("--pre-push", action="store_true")
    ap.add_argument("--remote", default="origin")
    ap.add_argument("--text", metavar="FILE")
    ap.add_argument("--as-file", action="store_true", help="--text で、issue: の語を見ない")
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args(argv)
    if a.self_test:
        return self_test()
    try:
        words, _ = _private.load(issue=bool(a.text) and not a.as_file)
        if a.text:
            body = (sys.stdin.read() if stdin is None else stdin) if a.text == "-" else Path(a.text).read_text(encoding="utf-8")
            items = [("文", body)] if body.strip() else []
        elif a.pre_push:
            items = pushed(a.root, a.remote, sys.stdin.read() if stdin is None else stdin)
        elif a.range:
            items = in_commits(a.root, a.range)
        else:
            items = in_tree(a.root)
    except _private.Unreadable as e:
        print(f"{e}。**見ていません。**\n{_private.HOWTO}", file=sys.stderr)
        return 2
    except (OSError, RuntimeError, UnicodeDecodeError) as e:
        print(_private.mask(f"対象が読めません: {e}", words), file=sys.stderr)
        return 2
    if not items:
        print("対象が0件です。**名前が無いのではなく、見ていません。**", file=sys.stderr)
        return 2
    bad = [(where, ln, i) for where, text in items for ln, i in _private.hits(text, words)]
    if bad:
        print(f"**公開しない案件の名前が {len(bad)} か所にあります:**", file=sys.stderr)
        for where, ln, i in bad[:40]:
            print(f"  - {_private.mask(where, words)}:{ln}（一覧の {i} 番目の語）", file=sys.stderr)
        if len(bad) > 40:
            print(f"  ほか {len(bad) - 40} か所", file=sys.stderr)
        print("  「ある案件」「案件A」のように書き直してください。どの案件かは、非公開の側に残します。\n"
              "  commit の中にあるときは、直した commit を重ねても残ります。push の前に commit を作り直してください",
              file=sys.stderr)
        return 1
    print(f"公開しない案件の名前: {len(items)} 件の文を {len(words)} 語で見て、0 か所（一覧に無い語と、中身で分かる文は見ていません）")
    return 0


def self_test():
    import contextlib
    import io
    import tempfile
    from _gitenv import isolate
    isolate()                    # 作る一時のリポジトリを、外のリポジトリに向けない
    ok = True

    def check(cond, msg):
        nonlocal ok
        if not cond:
            print(f"self-test NG: {msg}"); ok = False

    keep = {k: os.environ.pop(k, None) for k in (_private.ENV, _private.ENV_FILE)}
    # 作り物の語（実在の名前を、検査のソースに書かない）
    LIST = "# 注釈\nzorbify\nやまびこ商店\nword:qxz\nissue:plomkin\nalias:case-z=~/dev/zorbify\n"

    def run(*args, stdin="", names=LIST):
        if names is None:
            os.environ.pop(_private.ENV, None)
        else:
            os.environ[_private.ENV] = names
        b = io.StringIO()
        with contextlib.redirect_stdout(b), contextlib.redirect_stderr(b):
            rc = main(list(args), stdin=stdin)
        out = b.getvalue()
        check(not re.search(r"zorbify|やまびこ|qxz|plomkin", out, re.I), f"**出力に語が出ている**: {args}")
        return rc, out

    try:
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            os.environ[_private.ENV_FILE] = str(td / "none.txt")
            for s in ("Zorbify の件", "ＺＯＲＢＩＦＹ", "zorb-ify", "https://x.test/zorbify/a", "https://x.test/%E3%82%84%E3%81%BE%E3%81%B3%E3%81%93%E5%95%86%E5%BA%97",
                      "やまびこ 商店", "やまびこ\n商店", "my_zorbify_app", "QXZ の案件", "a/qxz-2.py", "qxz_app", "zor\u200bbify"):
                check(run("--text", "-", stdin=s)[0] == 1, f"見逃した: {s.encode('unicode_escape').decode()[:12]}")
            for s in ("ある案件の話", "abqxzc", "やまびこ", "案件A"):
                check(run("--text", "-", stdin=s)[0] == 0, "名前の無い文で落ちた")
            rc, out = run("--text", "-", stdin="一\n二\nzorbify")
            check(":3（一覧の 1 番目" in out, f"行が違う: {out}")

            check(run("--text", "-", stdin="Plomkin")[0] == 1, "**Issue の文で、案件の名前を見逃した**")
            check(run("--text", "-", "--as-file", stdin="Plomkin")[0] == 0, "--as-file で Issue だけの語を止めた")
            check(run("--text", "-", stdin="ふつう", names="zorbify\n")[0] == 2, "**issue: の語が無いのに、Issue の文を見たと言った**")

            # 読めない・空・書き間違いは、通さない
            for n, why in ((None, "一覧が無い"), ("# だけ\n", "語が無い"), ("alias:a=b\n", "置き場だけ"), ("abc\n", "短い語"), ("zorbify\nalias:x\n", "壊れた行")):
                rc, out = run("--text", "-", stdin="ふつうの文", names=n)
                check(rc == 2 and "見ていません" in out, f"**{why}のに {rc}**")
            check(run("--text", "-", stdin="  ")[0] == 2, "空の文を、見たと言った")
            check(run("--text", str(td / "無い.md"))[0] == 2, "読めない文を、見たと言った")
            (td / "names.txt").write_text(LIST, encoding="utf-8")
            os.environ[_private.ENV_FILE] = str(td / "names.txt")
            check(run("--text", "-", stdin="zorbify", names=None)[0] == 1, "ファイルの一覧を読んでいない")
            os.environ[_private.ENV_FILE] = str(td / "none.txt")

            r = td / "r"
            subprocess.run(["git", "init", "-q", "-b", "main", str(r)], check=True, capture_output=True)
            g = lambda *a: git(r, "-c", "user.name=t", "-c", "user.email=t@example", *a).strip()
            check(run("--root", str(r))[0] == 2, "**追跡しているファイルが0件なのに通した**")
            check(run("--root", str(td / "none"))[0] == 2, "リポジトリでない所で通した")

            def commit(msg, **files):
                for k, v in files.items():
                    p = r / k.replace("__", ".")
                    p.unlink(missing_ok=True) if v is None else p.write_text(v, encoding="utf-8")
                g("add", "-A"); g("commit", "-q", "--allow-empty", "-m", msg)
                return g("rev-parse", "HEAD")
            a = commit("はじめ", a__md="ふつう plomkin\n")      # issue: の語は、ファイルでは止めない
            check(run("--root", str(r))[0] == 0, "名前の無いリポジトリで落ちた")
            b = commit("中身", a__md="ふつう\nzorbify\n")
            rc, out = run("--root", str(r))
            check(rc == 1 and "a.md:2" in out, f"中身を見逃した: {rc} {out}")
            c = commit("消す", a__md="ふつう\n")
            check(run("--root", str(r))[0] == 0, "消したのに落ちた")
            check(run("--root", str(r), "--range", f"{a}..{c}")[0] == 1, "**途中の commit にある名前を見逃した**")
            check(run("--root", str(r), "--range", f"{b}..{c}")[0] == 0, "名前を消した commit で落ちた")
            check(run("--root", str(r), "--range", f"{c}..{c}")[0] == 2, "commit が0件なのに通した")
            d = commit("zorbify を直す")
            check(run("--root", str(r), "--range", f"{c}..{d}")[0] == 1, "commit の文を見逃した")
            e = commit("パス", zorbify__bin="x")
            check(run("--root", str(r))[0] == 1 and run("--root", str(r), "--range", f"{d}..{e}")[0] == 1, "パスを見逃した")
            f = commit("パスを消す", zorbify__bin=None)
            z = "0" * 40
            push = lambda *ls: run("--root", str(r), "--pre-push", stdin="".join(x + "\n" for x in ls))[0]
            check(push(f"refs/heads/main {f} refs/heads/main {z}") == 1, "はじめての push で見逃した")
            check(push(f"refs/heads/main {c} refs/heads/main {b}") == 0, "名前の無い push で落ちた")
            check(push(f"refs/heads/x {c} refs/heads/qxz-fix {b}") == 1, "枝の名前を見逃した")
            check(push(f"(delete) {z} refs/heads/qxz-fix {b}") == 0, "枝を消す push を止めた")
            check(push("こわれた 行") == 2 and push() == 2, "読めない・空の入力で通した")
            g("tag", "-a", "v1", "-m", "zorbify", c)
            check(push(f"refs/tags/v1 {g('rev-parse', 'v1')} refs/tags/v1 {b}") == 1, "タグの文を見逃した")
            g("update-ref", "refs/remotes/origin/main", f)
            check(push(f"refs/heads/n {commit('ふつう', b__md='y')} refs/heads/n {z}") == 0, "もう公開済みの commit で、新しい枝を止めた")
            check(_private.load()[1]["case-z"].name == "zorbify", "置き場を読んでいない")
            check(_private.problem("ふつう", "zorbify") and not _private.problem("ふつう", None), "problem の判定が違う")
    finally:
        for k, v in keep.items():
            os.environ.pop(k, None)
            if v is not None:
                os.environ[k] = v
    print("self-test:", "OK" if ok else "NG")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
