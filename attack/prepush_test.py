#!/usr/bin/env python3
"""push 前のフックが「何を飛ばし、何を止めるか」を実際に回して見る（#61・#60）。

## なぜ要るか

`ci/app-pre-push` は**シェルで書かれていて、誰も試していなかった。**

実害（FlashEnglish・2026-09-04）: マージ済みの枝6本を消そうとして
**10分で時間切れ**になり、3本が消えないまま残った。削除は**送る中身が
1バイトもありません**。それでも検査が丸ごと3分走る。

もう1つ（#60）: ピンの検査が `2>/dev/null || true` で呼ばれており、
**出力を捨てて必ず成功していた。**

## 何をするか

雛形をそのまま `sh` に渡し、`design/verify.sh` を合成した偽物に差し替えて、
**押された枝の一覧（stdin）ごとに何が起きるか**を見る。写しで回す道具（`stage_compare.py`）は本物を使う（#208）。
"""

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HOOK = ROOT / "ci" / "app-pre-push"

ZERO = "0" * 40
SHA = "a" * 40


TOOLS = ("stage_compare", "stage_result", "stage_run", "stage_env", "verify_copy", "_snapshot", "_gitenv", "_utf8", "_findings")


def run_case(refs, uname="Darwin", verify=True, body="echo '検査を回しました'\n", tool=True, stale="", dirty=False, later="", raw="", conf="", lock=False):
    """作り物の案件に commit を作り、フックを回す。refs の @ は押す版、% は1つ前の版。`stale` は commit のあとで作業ツリーに足す行"""
    with tempfile.TemporaryDirectory() as td:
        d = Path(td).resolve() / "prj"
        tools = d / "design/harness/tools"
        tools.mkdir(parents=True)
        for t in TOOLS:
            if tool or t != "stage_compare":
                shutil.copy(ROOT / "tools" / f"{t}.py", tools)
        # uname を差し替える（Mac かどうかで分岐するため）
        bin_ = d.parent / "bin"
        bin_.mkdir()
        (bin_ / "uname").write_text(f"#!/bin/sh\necho {uname}\n", encoding="utf-8")
        (bin_ / "uname").chmod(0o755)
        (bin_ / "python3").symlink_to(sys.executable)
        (d.parent / "tmp").mkdir()
        env = {"PATH": f"{bin_}:/usr/bin:/bin", "HOME": str(d.parent), "TMPDIR": str(d.parent / "tmp"), "PYTHONDONTWRITEBYTECODE": "1",
               "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}

        def g(*a):
            return subprocess.run(["git", *a], cwd=d, env=env, check=True, capture_output=True, text=True).stdout.strip()
        g("init", "-q", "-b", "main")
        if raw:             # git に入れない元データ（違反の見本）
            (d / ".gitignore").write_text("design/raw/\n", encoding="utf-8")
            (d / "design/raw").mkdir()
            (d / "design/raw/a").write_text(raw, encoding="utf-8")
        if conf:
            (d / "design/checkout.json").write_text(conf, encoding="utf-8")
        if lock:
            (d / "package-lock.json").write_text("{}", encoding="utf-8")
        (d / "page").write_text("old\n", encoding="utf-8")
        g("add", "-A")
        g("commit", "-qm", "1")
        old = g("rev-parse", "HEAD")
        (d / "page").write_text("new\n", encoding="utf-8")
        if verify:
            (d / "design/verify.sh").write_text(body.replace("@WORK@", str(d)), encoding="utf-8")
        g("add", "-A")
        g("commit", "-qm", "2")
        head = g("rev-parse", "HEAD")
        if later:           # 押さない commit を、いまの枝に積む
            (d / "page").write_text(later, encoding="utf-8")
            g("commit", "-qam", "3")
        if stale:
            (d / "page").write_text(stale, encoding="utf-8")
        r = subprocess.run(["sh", str(HOOK), "origin", "url"], input=refs.replace("@", head).replace("%", old), capture_output=True,
                           text=True, cwd=d, env=env)
        return r.returncode, r.stdout + r.stderr


CASES = [
    ("枝の削除だけなら検査を飛ばす",
     f"(delete) {ZERO} refs/heads/old {SHA}\n"
     f"(delete) {ZERO} refs/heads/old2 {SHA}\n",
     0, "検査を飛ばします", "検査を回しました"),
    ("**1行でも削除以外があれば検査する**（混ぜた push を素通りさせない）",
     f"(delete) {ZERO} refs/heads/old {SHA}\n"
     f"refs/heads/work @ refs/heads/work {ZERO}\n",
     0, "検査を回しました", "検査を飛ばします"),
    ("ふつうの push は検査に入る",
     f"refs/heads/work @ refs/heads/work {ZERO}\n",
     0, "検査を回しました", None),
    # main 直 push の禁止は 2026-09-05 に廃止（ユーザー確定）。**止めないことを試験する。**
    # 廃止したのに雛形に分岐が残っていた実例があるので、逆向きに固定しておく
    ("Mac から main へ直 push できる（2026-09-05 に禁止を廃止）",
     f"refs/heads/main @ refs/heads/main {ZERO}\n",
     0, "検査を回しました", "直 push は止めています"),
    ("main 宛ての削除は検査を飛ばす（送る中身が無い）",
     f"(delete) {ZERO} refs/heads/main {SHA}\n",
     0, "検査を飛ばします", "直 push は止めています"),
    ("Mac 以外でも main へ push できる",
     f"refs/heads/main @ refs/heads/main {ZERO}\n",
     0, "検査を回しました", "直 push は止めています"),
    ("verify.sh が無ければ落とす（黙って通さない）",
     f"refs/heads/work @ refs/heads/work {ZERO}\n",
     1, "検査せずに push はしません", None),
]


# 段を回す代わりに、控えを書く。前からの指摘 x が残っている
OLD_FAIL = ("printf '%s\\n' '{\"name\": \"a\", \"status\": \"fail\", \"exit_code\": 1, \"reason\": \"violation\"}' "
            "> \"$HARNESS_RESULT_FILE\"\nexit 1\n")
PUSH = f"refs/heads/work @ refs/heads/work {ZERO}\n"
# (名前, refs, 期待, 出る文, 出ない文, run_case への指定)
COPIES = [
    ("落ちれば止める（前からの分だけでも）", "refs/heads/work @ refs/heads/work %\n", 1, "verify.sh compare", None, dict(body=OLD_FAIL)),
    ("**検査の途中で作業ツリーが壊れても、押す版の結果で決まる**", PUSH, 0, "中身: new", None,
     dict(body='echo broken > "@WORK@/page"\necho "中身: $(cat page)"\ngrep -q new page\n')),
    ("**検査の途中で作業ツリーが直っても、押す版の結果で決まる**", PUSH, 1, "中身: new", None,
     dict(body='echo fixed > "@WORK@/page"\necho "中身: $(cat page)"\ngrep -q fixed page\n')),
    ("いまの枝ではなく、押す版を検査する", PUSH, 0, "中身: new", "中身: later", dict(body='echo "中身: $(cat page)"\ngrep -q new page\n', later="later\n")),
    ("未コミットの変更があれば、回す前に止める", PUSH, 1, "未コミットの変更", "検査を回しました", dict(stale="x\n")),
    ("**git に入れない元データの宣言を忘れたら、名前を出して止める**（違反が黙って通らない・#208）", PUSH, 1, "design/raw", "検査を回しました",
     dict(raw="NG\n", body="echo '検査を回しました'\n! grep -rq NG design/raw\n")),
    ("元データを要ると書けば、中の違反で止まる", PUSH, 1, "検査を回しました", None,
     dict(raw="NG\n", conf='{"data": [{"path": "design/raw"}]}', body="echo '検査を回しました'\n! grep -rq NG design/raw\n")),
    ("要らないと書けば、写しに入れずに回す", PUSH, 0, "検査を回しました", None,
     dict(raw="NG\n", conf='{"notNeeded": [{"path": "design/raw", "why": "見本"}]}', body="echo '検査を回しました'\n! test -e design/raw\n")),
    ("宣言の無い lock があって落ちたら、最後に書き方を出す", PUSH, 1, '"lock": "package-lock.json"', None,
     dict(lock=True, body="echo 'npm ci をしてください'\nexit 2\n")),
    ("写しで回す道具が無ければ落とす", PUSH, 1, "検査せずに push はしません", "検査を回しました", dict(tool=False)),
]


def main():
    ok = True
    for name, refs, want, needle, absent, *more in CASES + COPIES:
        uname = "Linux" if "Mac 以外" in name else "Darwin"
        verify = "verify.sh が無ければ" not in name
        rc, out = run_case(refs, uname=uname, verify=verify, **(more[0] if more else {}))
        if rc != want:
            print(f"NG: {name} → exit {rc}（期待 {want}）")
            print("   " + out.strip().replace("\n", "\n   ")[:400])
            ok = False
            continue
        if needle and needle not in out:
            print(f"NG: {name} → 「{needle}」が出ていない\n   {out.strip()[:300]}")
            ok = False
        if absent and absent in out:
            print(f"NG: {name} → 「{absent}」が出てはいけない")
            ok = False

    # **ピンの検査が握り潰されていないこと**（#60。`2>/dev/null || true` の再発防止）
    text = HOOK.read_text(encoding="utf-8")
    for bad in ("pin_check.py 2>/dev/null", "pin_check.py || true"):
        if bad in text:
            print(f"NG: ピンの検査が握り潰されています: {bad}")
            ok = False
    if "pin_check.py --root . || exit 1" not in text:
        print("NG: ピンの検査の結果を見ていません")
        ok = False

    print(f"prepush_test: {'OK' if ok else 'NG'}（{len(CASES) + len(COPIES) + 2} 件）")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
