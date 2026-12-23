#!/usr/bin/env python3
"""自己試験が、外のリポジトリを変えないか（2026-12-23）。

## なぜ要るか

git は push 前のフックに `GIT_DIR` などの変数を渡します（worktree から push したとき）。この変数があると、
`git -C <一時フォルダ>` と書いても、`cwd` を変えても、**git は変数のほうのリポジトリに向きます。**
自己試験が一時フォルダに作ったつもりの commit や設定が、案件の本物のリポジトリに入りました。

999d259 の監査で実測: 捨ての案件の worktree から push すると、枝に「x」という空の commit が増え、
`core.bare` が true になって、本体のフォルダで git が動かなくなりました。前からある道具にも同じ形があり、
`not_yet_check.py` は自己試験の中の push がフックをまた呼び、終わらなくなりました。

**普通に回す CI では、この変数が渡らないので見つかりません。**ここで渡して回します。

## 何をするか

捨てのリポジトリ（本体・worktree・送り先・呼ばれたら跡を残すフック）を道具ごとに作り、その worktree の中で、
自己試験を持つ**全部の道具**を次の2通りで回します。

- フックと同じ: `GIT_DIR` と `GIT_PREFIX`（worktree からの push で git が渡す物）
- 全部: 上に加えて `GIT_WORK_TREE`・`GIT_INDEX_FILE`・`GIT_COMMON_DIR`・`GIT_OBJECT_DIRECTORY`

捨てのリポジトリの**全部のファイル**（HEAD・枝・設定・index・object・作業フォルダ）が1バイトも変わらないこと、
自己試験が通ること、時間内に終わることを見ます。道具の名前は書き並べません（足した道具も自動で入ります）。

直し方: 自己試験の始めで `_gitenv.isolate()` を呼びます。

終了コード: 0 = 変えない / 1 = 変えた・落ちた・終わらない / 2 = 確かめられなかった（git が無い など）
"""

import hashlib
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import _utf8  # noqa: E402,F401
import _gitenv  # noqa: E402

TIMEOUT = 150
MODES = ("フックと同じ", "全部")
#: 守りの無い自己試験の見本。**これを見つけられなければ、この試験が空振りしている**
UNSAFE = '''import subprocess, sys, tempfile
with tempfile.TemporaryDirectory() as d:
    subprocess.run(["git", "init", "-q", d])
    subprocess.run(["git", "-C", d, "-c", "user.email=t@t", "-c", "user.name=t",
                    "commit", "-q", "--allow-empty", "-m", "x"])
print("self-test: OK")
'''
HOOKS = ("pre-commit", "commit-msg", "post-commit", "pre-push", "post-checkout", "reference-transaction")


def git(cwd, *args):
    subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", "-c", "commit.gpgsign=false", *args],
                   cwd=str(cwd), check=True, capture_output=True)


def outer(base: Path) -> Path:
    """捨ての案件を作る。返り値は worktree の場所。"""
    app, wt = base / "app", base / "wt"
    app.mkdir(parents=True)
    git(base, "init", "-q", "--bare", "remote.git")
    git(app, "init", "-q")
    (app / "a.txt").write_text("a\n", encoding="utf-8")
    git(app, "add", "a.txt")
    git(app, "commit", "-qm", "first")
    git(app, "remote", "add", "origin", str(base / "remote.git"))
    git(app, "push", "-q", "origin", "HEAD:refs/heads/main")
    git(app, "worktree", "add", "-q", str(wt), "-b", "wt")
    (wt / "b.txt").write_text("b\n", encoding="utf-8")
    git(wt, "add", "b.txt")
    git(wt, "commit", "-qm", "second")
    hooks = app / ".git" / "hooks"
    hooks.mkdir(exist_ok=True)
    for name in HOOKS:              # 呼ばれたら跡を残して止める（自分を呼び続ける形も、ここで1回で分かる）
        h = hooks / name
        h.write_text('#!/bin/sh\necho "$0" >> "$(dirname "$0")/called"\nexit 1\n', encoding="utf-8", newline="\n")
        h.chmod(0o755)
    return wt


def snapshot(base: Path) -> dict:
    out = {}
    for p in sorted(base.rglob("*")):
        rel = p.relative_to(base).as_posix()
        out[rel] = hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else "dir"
    return out


def poisoned(base: Path, mode: str) -> dict:
    gd = base / "app" / ".git" / "worktrees" / "wt"
    env = _gitenv.without_git(os.environ)
    env = {k: v for k, v in env.items() if not k.startswith("HARNESS_")}
    env.update(GIT_DIR=str(gd), GIT_PREFIX="", PYTHONDONTWRITEBYTECODE="1")
    if mode == "全部":
        env.update(GIT_WORK_TREE=str(base / "wt"), GIT_INDEX_FILE=str(gd / "index"),
                   GIT_COMMON_DIR=str(base / "app" / ".git"),
                   GIT_OBJECT_DIRECTORY=str(base / "app" / ".git" / "objects"))
    return env


def probe(tool: Path, mode: str):
    """道具の自己試験を1本回す。(問題の一覧, 秒数)"""
    t0 = time.time()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        base = Path(td).resolve() / "case"
        base.mkdir()
        tmp = Path(td) / "tmp"
        tmp.mkdir()
        wt = outer(base)
        env = poisoned(base, mode)
        env.update(TMPDIR=str(tmp), TEMP=str(tmp), TMP=str(tmp))
        before = snapshot(base)
        p = subprocess.Popen([sys.executable, str(tool), "--self-test"], cwd=str(wt), env=env,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                             errors="replace", start_new_session=(os.name != "nt"))
        ng = []
        try:
            out, _ = p.communicate(timeout=TIMEOUT)
            if p.returncode != 0:
                last = [x for x in out.strip().splitlines() if x.strip()][-3:]
                ng.append(f"自己試験が通らない（終了コード {p.returncode}）: {' / '.join(last)[:300]}")
        except subprocess.TimeoutExpired:
            ng.append(f"{TIMEOUT} 秒で終わらない")
            if os.name == "nt":
                p.kill()
            else:
                os.killpg(p.pid, signal.SIGKILL)   # 自分が起こした組だけ
            p.communicate()
        after = snapshot(base)
        moved = sorted(k for k in before.keys() | after.keys() if before.get(k) != after.get(k))
        if moved:
            ng.insert(0, f"**外のリポジトリを変えた**（{len(moved)} 件。例: {', '.join(moved[:4])}）")
    return ng, time.time() - t0


def targets(root=ROOT):
    """自己試験を持つ道具の全部。**名前では外さない**（`_` で始まる部品も、自己試験を持てば同じ形で外を変えうる）。

    旗を読まず、直に起動すると自己試験を回す道具もあるので、関数の名前でも拾う（`_source_ext.py` など）。
    """
    return [f for d in ("tools", "engine", "build") for f in sorted((root / d).glob("*.py"))
            if any(w in f.read_text(encoding="utf-8") for w in ("--self-test", "def self_test"))]


def missed_names():
    """対象の選び方が、名前や書き方で外していないか。外した名前を返す（足した道具が黙って対象から落ちるのを止める）。"""
    with tempfile.TemporaryDirectory() as td:
        want = {"_zz_new.py": "# --self-test\n", "zz_new.py": "# --self-test\n", "zz_direct.py": "def self_test():\n    pass\n"}
        (Path(td) / "tools").mkdir()
        for n, text in want.items():
            (Path(td) / "tools" / n).write_text(text, encoding="utf-8")
        return sorted(set(want) - {f.name for f in targets(Path(td))})


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if not shutil.which("git"):
        print("git がありません。**確かめられないので落とします**", file=sys.stderr)
        return 2
    _gitenv.isolate()               # この試験自身が作るリポジトリも、外に向けない
    if missed_names():
        print(f"NG: 自己試験を持つのに、対象から外れる道具がある: {missed_names()}")
        return 1
    tools = [f for f in targets() if not argv or f.name in argv or f.stem in argv]
    if not tools or (not argv and len(tools) < 40):
        print(f"NG: 自己試験を持つ道具が {len(tools)} 本しか見つからない（走査が空振り）")
        return 1
    bad = 0
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        unsafe = Path(td) / "unsafe_sample.py"
        unsafe.write_text(UNSAFE, encoding="utf-8")
        for mode in MODES:
            if not any("変えた" in x for x in probe(unsafe, mode)[0]):
                print(f"NG: 守りの無い見本を「{mode}」で見つけられない。**この試験が空振りしています**")
                bad += 1
    jobs = [(f, m) for f in tools for m in MODES]
    with ThreadPoolExecutor(max(1, min(4, (os.cpu_count() or 2) // 2))) as pool:
        results = list(pool.map(lambda x: probe(*x), jobs))
    broke = set()
    for (f, mode), (ng, sec) in zip(jobs, results):
        for x in ng:
            print(f"NG: {f.name}（{mode}・{sec:.0f} 秒）: {x}")
        if ng:
            bad += 1
            broke.add(f.name)
    if broke:
        print(f"  直し方: 自己試験の始めで `_gitenv.isolate()` を呼ぶ（tools/_gitenv.py）。{len(broke)} 本")
    print(f"selftest_git_env_test: {'OK' if not bad else 'NG'}（道具 {len(tools)} 本 × {len(MODES)} 通り）")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
