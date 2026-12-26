#!/usr/bin/env python3
"""**案件とは別のリポジトリを見る検査が、git の渡した変数で案件のほうを読まないか**（2026-12-23）。

git は worktree からの push で、フックに `GIT_DIR` を渡します。この変数があると、`git -C design/harness` と
書いても案件の HEAD が返ります。中身の合っているハーネスを「違うコミット」と言って push を止め、
submodule や隣のクローンの汚れは、案件のほうを見て答えていました。

捨ての案件（submodule・worktree・隣のクローン）を作り、同じ検査を**変数なし**と**変数あり**で回して、
終了コードと出力が同じかを見ます。**変数なしの答えそのものも、期待どおりかを見ます**（両方とも空振りなら
「同じ」になるため）。最後に、本物の `git push` をフックつきで1回回します。

    python3 attack/other_repo_git_env_test.py

捕まえないもの: 新しく書いた道具が、別のリポジトリを見る git に変数を渡したままかどうか（下の一覧に足す）。
"""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(HERE), str(ROOT / "tools")]
import _utf8  # noqa: E402,F401
import _gitenv  # noqa: E402
from engine_clean_test import TEMPLATE, extract_guard  # noqa: E402

TOOLS = ROOT / "tools"
IDENT = ["-c", "user.email=t@t", "-c", "user.name=t", "-c", "commit.gpgsign=false",
         "-c", "protocol.file.allow=always"]


def git(cwd, *args, env=None):
    r = subprocess.run(["git", *IDENT, *args], cwd=str(cwd), capture_output=True, text=True,
                       encoding="utf-8", errors="replace", env=env)
    if r.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)}: {r.stderr.strip()[:300]}")
    return r.stdout.strip()


def commit(repo, name, text, msg):
    f = repo / name
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(text, encoding="utf-8", newline="\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", msg)
    return git(repo, "rev-parse", "HEAD")


def build(base: Path, guard: str):
    up = base / "up"
    up.mkdir(parents=True)
    git(up, "init", "-q", "-b", "main")
    old = commit(up, "tools/a.py", "print(1)\n", "one")
    head = commit(up, "engine/x.py", "x = 1\n", "two")
    git(up, "checkout", "-q", "-b", "side")
    side = commit(up, "engine/y.py", "y = 1\n", "side")
    git(up, "checkout", "-q", "main")

    app = base / "app"
    app.mkdir()
    git(base, "init", "-q", "--bare", "-b", "main", "remote.git")
    git(app, "init", "-q", "-b", "main")
    git(app, "remote", "add", "origin", str(base / "remote.git"))
    git(app, "submodule", "add", "-q", str(up), "design/harness")
    (app / ".githooks").mkdir()
    # フックは雛形の段そのものと、ピンの検査。落ちた理由が分かるように出力を残す
    (app / ".githooks" / "pre-push").write_text(
        "#!/bin/bash\nexec > \"$HOOK_LOG\" 2>&1\necho \"GIT_DIR=${GIT_DIR:-なし}\"\nbash design/guard.sh || exit 1\n"
        f'"{sys.executable}" "{TOOLS / "pin_check.py"}" --no-fetch || exit 1\n', encoding="utf-8", newline="\n")
    (app / ".githooks" / "pre-push").chmod(0o755)
    (app / "design" / "guard.sh").write_text("FAILED=0\n" + guard + "\nexit $FAILED\n", encoding="utf-8", newline="\n")
    (app / "site" / "design").mkdir(parents=True)
    (app / "site" / "design" / "rules.json").write_text("{}\n", encoding="utf-8")
    git(app, "config", "core.hooksPath", ".githooks")
    git(app, "add", "-A")
    git(app, "commit", "-qm", "first")
    git(app, "push", "-q", "--no-verify", "origin", "HEAD:refs/heads/main")
    git(app, "remote", "set-head", "origin", "main")

    wt = base / "wt"
    git(app, "worktree", "add", "-q", str(wt), "-b", "wt")
    git(wt, "submodule", "update", "-q", "--init")
    commit(wt, "b.txt", "b\n", "second")

    reg = base / "home" / "dev" / "reg"
    reg.parent.mkdir(parents=True)
    git(base, "clone", "-q", str(up), str(reg))
    git(reg, "remote", "set-url", "--add", "origin", "https://github.com/o/registry.git")
    git(reg, "config", "--replace-all", "remote.origin.url", "https://github.com/o/registry.git")
    return wt, reg, {"old": old, "head": head, "side": side}


def clean_env(base: Path):
    env = {k: v for k, v in _gitenv.without_git(os.environ).items() if not k.startswith("HARNESS_")}
    env.update(HOME=str(base / "home"), PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1", GIT_CONFIG_GLOBAL=os.devnull)
    return env


def hook_envs(base: Path):
    gd = base / "app" / ".git" / "worktrees" / "wt"
    hook = {"GIT_DIR": str(gd), "GIT_PREFIX": ""}
    return {"フックと同じ": hook,
            "全部": {**hook, "GIT_WORK_TREE": str(base / "wt"), "GIT_INDEX_FILE": str(gd / "index"),
                     "GIT_COMMON_DIR": str(base / "app" / ".git"),
                     "GIT_OBJECT_DIRECTORY": str(base / "app" / ".git" / "objects")}}


def main() -> int:
    guard, why = extract_guard(TEMPLATE)
    if why:
        print(why, file=sys.stderr)
        return 2
    bad, ran = [], 0
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        base = Path(td).resolve() / "case"
        wt, reg, rev = build(base, guard)
        sub, env0 = wt / "design" / "harness", clean_env(base)
        py = sys.executable

        def tool(name, *a):
            return [py, str(TOOLS / f"{name}.py"), *a]

        def call(mod, expr):
            """道具の関数を1つだけ呼んで、答えを出す。"""
            return [py, "-c", f"import sys; sys.path.insert(0, {str(TOOLS)!r}); from pathlib import Path; "
                              f"import {mod} as m; print({expr})"]

        def ck(label, cmd, want_rc, want_text=()):
            """変数なしの答えが期待どおりで、変数ありでも同じか。"""
            nonlocal ran
            ran += 1

            def once(extra):
                r = subprocess.run(cmd, cwd=str(wt), env={**env0, **extra}, capture_output=True, text=True,
                                   encoding="utf-8", errors="replace", timeout=120)
                return r.returncode, r.stdout + r.stderr
            plain = once({})
            if plain[0] != want_rc or any(w not in plain[1] for w in want_text):
                bad.append(f"{label}: 変数なしの答えが期待と違う（終了コード {plain[0]}・期待 {want_rc}）\n{plain[1][:500]}")
                return
            for mode, extra in hook_envs(base).items():
                got = once(extra)
                if got != plain:
                    bad.append(f"{label}（{mode}）: 変数があると答えが変わる（終了コード {plain[0]} → {got[0]}）\n"
                               f"    {got[1].strip()[:400]}")

        shell = ["bash", "design/guard.sh"]
        pin = tool("pin_check", "--no-fetch")
        subs, regc = tool("shared_check", "--submodules"), tool("shared_check", "--registry", str(reg))

        # 1) 合っているとき
        ck("ハーネスの中身の段・合っている", shell, 0, [rev["head"]])
        ck("ピン・最新", pin, 0, ["最新です"])
        ck("submodule・綺麗", subs, 0)
        ck("レジストリ・綺麗", regc, 0)

        # 2) **違反は、変数があっても違反のまま**
        (sub / "tools" / "a.py").write_text("print(999)\n", encoding="utf-8")
        ck("ハーネスの中身の段・書き換え", shell, 1, ["書き換えられています", "a.py"])
        ck("submodule・汚れ", subs, 1, ["未コミットが 1 件", "a.py"])
        git(sub, "checkout", "--", ".")
        git(sub, "checkout", "-q", rev["old"])
        ck("ハーネスの中身の段・違うコミット", shell, 1, [rev["old"], rev["head"]])
        ck("ピン・1つ遅れ", pin, 0, ["1 コミット遅れています"])
        git(sub, "checkout", "-q", rev["side"])
        ck("ピン・枝の途中", pin, 1, [rev["side"][:7], "入っていません"])
        git(sub, "checkout", "-q", rev["head"])
        (reg / "tools" / "a.py").write_text("print(999)\n", encoding="utf-8")
        ck("レジストリ・汚れ", regc, 1, ["未コミットが 1 件", "a.py"])
        git(reg, "checkout", "--", ".")
        git(reg, "checkout", "-q", "-b", "mine")
        ck("レジストリ・別の枝", regc, 1, ["`mine` に居ます"])
        git(reg, "checkout", "-q", "main")

        # 3) 場所を渡して根や日付を探す物
        ck("Issue を立てる先（隣のクローンの origin）",
           call("issue_sync", "m.target_repo({'blockedBy': 'reg'}, 'default/x')"), 0, ["o/registry"])
        ck("フックの場所（案件がリポジトリの直下に無い）",
           call("stage_check", "m.resolve_prepush(Path('site').resolve(), None)[0]"), 0,
           [str(wt / ".githooks" / "pre-push")])
        ck("ルールのあるリポジトリの根", call("ci_path_check", "m._git_root(Path('site/design/rules.json').resolve())"),
           0, [str(wt)])
        # いま手を入れているファイル。GIT_DIR が残ると、変えていないファイルが「消えた」と並ぶ（#258）
        ck("手を入れているファイル（案件が下のフォルダ）", call("_worktree", "m.changed_files('site')"), 0, ["({'b.txt'}, True)"])
        ck("書き出しの日付", call("staleness_check", "m.git_date(Path('site/design/rules.json').resolve())[1]"), 0, ["git"])
        rec = base / "rec.json"
        rec.write_text('{"rules.json": [{"at": "2000-01-01", "落ちた": true}]}', encoding="utf-8")
        ck("仕込みの記録の古さ", call("hollow_check", f"len(m.check_sabotage(Path({str(rec)!r}), Path('site/design').resolve()))"),
           0, ["1"])

        # 4) 上流を取りに行く先も submodule（案件の origin ではない）
        git(sub, "update-ref", "-d", "refs/remotes/origin/side")
        for mode, extra in hook_envs(base).items():
            r = subprocess.run(tool("pin_check"), cwd=str(wt), env={**env0, **extra}, capture_output=True,
                               text=True, encoding="utf-8", errors="replace", timeout=120)
            got = subprocess.run(["git", "rev-parse", "-q", "--verify", "refs/remotes/origin/side"], cwd=str(sub),
                                 env=env0, capture_output=True, text=True).stdout.strip()
            if r.returncode != 0 or got != rev["side"]:
                bad.append(f"ピンが上流を取りに行く先（{mode}）: submodule に届いていない（終了コード {r.returncode}）\n"
                           f"    {(r.stdout + r.stderr).strip()[:300]}")
            git(sub, "update-ref", "-d", "refs/remotes/origin/side")
            ran += 1

        # 5) **本物の push**（フックは雛形の段とピンの検査）。合っていれば通り、書き換えれば止まる
        log = base / "hook.log"
        for label, want in (("合っている", True), ("書き換えた", False)):
            if not want:
                commit(wt, "c.txt", "c\n", "third")
                (sub / "tools" / "a.py").write_text("print(999)\n", encoding="utf-8")
            r = subprocess.run(["git", *IDENT, "push", "-q", "origin", "HEAD:refs/heads/wt"], cwd=str(wt),
                               env={**env0, "HOOK_LOG": str(log)}, capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=120)
            text = log.read_text(encoding="utf-8") if log.is_file() else "（フックが動いていない）"
            ran += 1
            if "GIT_DIR=" not in text or "GIT_DIR=なし" in text:
                bad.append(f"worktree からの push・{label}: フックに GIT_DIR が渡っていない（再現になっていない）\n{text[:300]}")
            elif (r.returncode == 0) != want:
                bad.append(f"worktree からの push・{label}: 終了コード {r.returncode}（通るはず: {want}）\n{text[:600]}")
            log.unlink(missing_ok=True)

    for b in bad:
        print(f"  NG: {b}", file=sys.stderr)
    print(f"other_repo_git_env_test: {'OK' if not bad else 'NG'}（{ran} 場面）")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
