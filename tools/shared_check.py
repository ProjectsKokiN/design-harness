#!/usr/bin/env python3
"""「自分の機体だけ緑」を止める（2026-09-04 新設・#44 / #51 / #42 / #56）。

## 何を見るか

段8 の課題は、根が1つです。**git のブランチという境界と、共有物の境界がずれている。**

| 何が届いていないか | 実害 |
|---|---|
| 自動検査そのもの（#44） | 数時間、検査が1度も動いていないのに、動いていると思って直し続けた |
| デザインの書き出し（#51） | 2日間、1台でしか通らない状態だった |
| 3台への依頼書（#42） | 527行の依頼が2日間、相手に届いていなかった |
| 変更の説明（#56） | 入っていない変更を「入っている」と書き、2台に無駄なビルドをさせた |

**症状も同じです。自分の機体だけ緑で、他の機体が赤くなって初めて分かります。**

## 4つの面（どれもネットワークも認証も要りません）

    python3 tools/shared_check.py --conflict            # #44
    python3 tools/shared_check.py --registry ~/dev/design-systems   # #51
    python3 tools/shared_check.py --shared design/machine-scope.json  # #42
    python3 tools/shared_check.py --claims design/pr-claims.json     # #56

`--conflict` は `git merge-tree` で衝突を見ます。**衝突していると GitHub は
マージ参照を作れず、workflow を起動しません。** 赤でもなく緑でもなく「無い」
という状態で、PR の画面には前回の結果が残るので、人も AI も赤い理由を探し続けます。

`--registry` は隣接クローン（submodule ではない）が**既定ブランチに居て、
未コミットを持っていないか**を見ます。ブランチに居ると、その機体だけが新しい
データを持ち、**他のどの機体で取っても古いまま**になります。

`--shared` は `machine-scope.json` の `shared`（3台の受信箱）が
**既定ブランチにあるか**を見ます。受信箱をブランチに置いた瞬間、受信箱として
機能しなくなります。**受信箱だけの枝は許します**（Mac は main へ直接 push しないので、
司令塔は PR で受信箱に書く。すぐマージして届ける前提）。コードと一緒の枝は落とします。
あわせて `受信箱の必須の節`（#69）を見ます: 宣言した節が受信箱から消えていたら落とす
（aub で 3 回、受信箱が 33 行まで削られ、2 回は緑だった）。

    "inbox": ["MACHINE_TASKS.md", "SESSION_LOG.md", "MACHINE_TASKS_ARCHIVE.md"],
    "受信箱の必須の節": {"MACHINE_TASKS.md": ["## セッションログの書き方", "## 未対応の依頼（索引）"]}

`--claims` は「このブランチに入っているはず」の宣言を、**実際の差分と
突き合わせます**。PR の説明は他機体が行動を決める根拠になるので、間違っていると
実機を持つ機体が動いてから分かります（1往復ぶん無駄になる）。

## 捕まえないもの

- 変更の**中身が正しいか**。ここは「共有されているか」だけを見ます
- 上流の最新（取りに行きません）。**取りに行っていないことは必ず言います**
- 確かめた方法: --self-test（合成したリポジトリで4面とも落ちること）
"""

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _utf8  # noqa: F401  出力の文字コードで死なない（tools/_utf8.py）
from _gitenv import other_repo


def run(*args, cwd=None, other=False):
    """`other=True` は、案件とは別のリポジトリ（隣のクローン・submodule）を見るとき。

    git がフックに渡した場所の変数を外す。外さないと、`cwd` を変えても案件のリポジトリを読む（2026-12-23）。
    """
    return subprocess.run(["git", *args], capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=cwd,
                          env=other_repo() if other else None)


def default_ref(cwd, other=False):
    """上流の既定ブランチ。**main を決め打ちしない。**"""
    r = run("symbolic-ref", "-q", "--short", "refs/remotes/origin/HEAD", cwd=cwd, other=other)
    if r.returncode == 0 and r.stdout.strip():
        return r.stdout.strip()
    for name in ("origin/main", "origin/master"):
        if run("rev-parse", "--verify", "-q", name, cwd=cwd, other=other).returncode == 0:
            return name
    return None


def check_conflict(root):
    """既定ブランチと衝突していないか（#44）。

    衝突していると GitHub は `refs/pull/N/merge` を作れず、**workflow を
    起動しません。** `gh pr view` の `mergeStateStatus` は `DIRTY` になります。
    **赤でもなく緑でもなく「無い」。**
    """
    ref = default_ref(root)
    if ref is None:
        return [f"  上流の既定ブランチが分かりません（origin/HEAD も main も master も）"]
    head = run("rev-parse", "HEAD", cwd=root).stdout.strip()
    base = run("rev-parse", ref, cwd=root).stdout.strip()
    if head == base:
        return []
    r = run("merge-tree", "--write-tree", ref, "HEAD", cwd=root)
    # 衝突があると 1 を返し、出力に CONFLICT の行が並ぶ
    if r.returncode == 0 and "CONFLICT" not in r.stdout:
        return []
    files = sorted(set(re.findall(r"CONFLICT \([^)]*\): (?:Merge conflict in )?(\S+)",
                                  r.stdout)))
    return [f"  **{ref} と衝突しています。**\n"
            f"    衝突していると GitHub はマージ参照を作れないので、"
            f"**CI が1度も起動しません。**\n"
            f"    赤でも緑でもなく「無い」状態になり、PR の画面には前回の結果が"
            f"残ります。\n"
            + (f"    衝突: {' / '.join(files[:8])}\n" if files else "")
            + f"    先に {ref} を取り込んで解いてください。"]


def _from_shell(path):
    """シェルから渡ったパスを、この機体の Path に直す（2026-09-19 Windows）。

    **Git Bash の `$HOME` は `/c/Users/...`** です。Windows の Python はこれを
    ドライブ文字の無いパスとして読むので、**実在しません**。`verify.sh` は
    `--registry "$HOME/dev/design-systems"` と渡しているため、Windows では
    この段が**いつも「git リポジトリではありません」で落ちて**いました。

    同じ日に `~/dev/design-systems` が **21 コミット遅れて**おり、そのせいで
    別の段（`rules_selftest`）が「_selftest が無い」で落ちていました。
    **原因と症状が2段離れて見えます。** この段は遅れを見ていなかったので
    （枝・未コミット・push 前だけ）、遅れを見る分をあわせて足しました。

    macOS と Linux では何もしません（`/c` が実在しうるため、実在する側を優先）。
    """
    s = str(path)
    if os.name == "nt":
        # **区切りをそろえてから見ます。** `--registry` は argparse の
        # `type=Path` を通るので、ここに届く時点で `/c/Users/...` は
        # すでに `\c\Users\...` になっています（2026-09-19 実測）。
        u = s.replace("\\", "/")
        m = re.fullmatch(r"/([A-Za-z])(/.*)?", u)
        if m and not Path(s).exists():
            s = m.group(1) + ":" + (m.group(2) or "/")
    return Path(s).expanduser()


def check_registry(path):
    """隣接クローンが既定ブランチに居て、未コミットが無いか（#51）。"""
    p = _from_shell(path)
    if not (p / ".git").exists():
        return [f"  レジストリが git リポジトリではありません: {p}"]
    ref = default_ref(p, other=True)
    if ref is None:
        return [f"  レジストリの既定ブランチが分かりません: {p}"]
    cur = run("rev-parse", "--abbrev-ref", "HEAD", cwd=p, other=True).stdout.strip()
    want = ref.split("/", 1)[1]
    errs = []
    if cur != want:
        errs.append(f"  **レジストリが `{cur}` に居ます**（既定は `{want}`）: {p}\n"
                    f"    この機体だけが新しいデータを持ち、"
                    f"**他のどの機体で取っても古いまま**です。\n"
                    f"    2日間、1台でしか通らない状態をつくった形です。")
    dirty = run("status", "--porcelain", cwd=p, other=True).stdout.strip()
    if dirty:
        n = len(dirty.splitlines())
        errs.append(f"  **レジストリに未コミットが {n} 件あります**: {p}\n"
                    f"    その変更はこの機体にしかありません。\n"
                    + "\n".join(f"      {l}" for l in dirty.splitlines()[:6]))
    ahead = run("rev-list", "--count", f"{ref}..HEAD", cwd=p, other=True).stdout.strip()
    if ahead.isdigit() and int(ahead) > 0:
        errs.append(f"  **レジストリが {ahead} コミット先に居ます**（push 前）: {p}\n"
                    f"    push するまで他の機体には届きません。")
    # **遅れも見ます**（2026-09-19 Windows）。先に居る分だけ見ていたので、
    # **取り込んでいないだけの機体は緑**でした。実害: `~/dev/design-systems` が
    # 21 コミット遅れていたため、レジストリのルールに `_selftest` が無い版を読み、
    # **別の段（`rules_selftest`）が「確かめられない」で落ちて**いました。
    # 原因はレジストリなのに、症状は2段離れたところに出ます。
    # `git fetch` はしません（手元の `origin/main` で見ます）。
    behind = run("rev-list", "--count", f"HEAD..{ref}", cwd=p, other=True).stdout.strip()
    if behind.isdigit() and int(behind) > 0:
        errs.append(f"  **レジストリが {behind} コミット遅れています**: {p}\n"
                    f"    古いデザインの書き出しを読んでいます。\n"
                    f"    `git -C {p} pull --ff-only` で取り込んでください。")
    return errs


#: 受信箱。**他の機体が読んで動く**ファイル。ここが枝に取り残されると依頼が届かない（#42）
INBOX = ("MACHINE_TASKS.md", "SESSION_LOG.md", "MACHINE_TASKS_ARCHIVE.md")


def check_submodules(root):
    """**上流管理の submodule に、行き場のない変更が当たっていないか**（2026-09-19 新設）。

    submodule の中身は**上流のリポジトリのもの**です。こちらからは commit も
    push もできないので、作業ツリーに当てた変更は**どこにも共有されません。**

    さらに悪いことに、**`git submodule update` を打つと黙って消えます。**
    落ちる合図が出ないまま、人の書いたものが失われます。

    実害（2026-09-19・`~/.claude`）: `skills/frontend-slides`（CLAUDE.md が
    「ここで直接改変しません」と宣言している上流管理の submodule）の `SKILL.md` に
    +17 行の変更が当たったままでした。**誰がいつ当てたかの記録はありません。**
    `machine_scope` は担当の外を見て、`shared_check --registry` は隣のクローンを
    見ていましたが、**submodule の中は誰も見ていませんでした。**
    """
    r = run("submodule", "status", "--recursive", cwd=root)
    if r.returncode != 0:
        return []
    errs = []
    for line in r.stdout.splitlines():
        line = line.rstrip()
        if not line:
            continue
        # 先頭の印: " " 一致 / "+" ピンとずれている / "-" 未取得 / "U" 衝突
        mark, rest = line[0], line[1:].strip()
        parts = rest.split()
        if len(parts) < 2:
            continue
        sha, path = parts[0], parts[1]
        sub = root / path
        if mark == "-":
            errs.append(f"  **submodule が取得されていません**: {path}\n"
                        f"    `git submodule update --init` を打つまで中身がありません。")
            continue
        dirty = run("status", "--porcelain", cwd=sub, other=True).stdout.strip()
        if dirty:
            n = len(dirty.splitlines())
            errs.append(
                f"  **上流管理の submodule に未コミットが {n} 件あります**: {path}\n"
                f"    中身は上流のものなので、**こちらからは commit も push もできません。**\n"
                f"    **`git submodule update` を打つと黙って消えます。**\n"
                + "\n".join(f"      {l}" for l in dirty.splitlines()[:6]))
    return errs


def check_shared(root, conf_path, inbox=INBOX):
    """3台の受信箱が、既定ブランチにあるか（#42）。

    `machine-scope.json` の `shared` は「誰が編集してもよい」の宣言で、
    **受信箱とは別の概念**。aub の取り込み（2026-09-05）で、`shared` に載る
    試験ファイルを枝で直しただけで push が止まった。落とすのは受信箱だけにし、
    それ以外の共有物は注意にとどめる。
    """
    p = Path(conf_path)
    if not p.exists():
        return [f"  担当の宣言がありません: {p}"]
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
        shared = doc.get("shared") or []
    except (OSError, json.JSONDecodeError) as e:
        return [f"  担当の宣言が読めません: {p}: {e}"]
    if not shared:
        return []
    # 受信箱の一覧は宣言（machine-scope.json の `inbox`）から取る。無ければ道具の
    # 既定を使うが、**既定を使ったことと、shared のうち何件を受信箱と見たかを毎回出す**
    # （#73: 一覧が手書きのままだと、新しい受信箱を足しても照合に入らない）
    declared = doc.get("inbox")
    if isinstance(declared, list) and declared:
        inbox = tuple(Path(str(x).rstrip("/")).name for x in declared)
        src = "machine-scope.json の inbox"
    else:
        src = "道具の既定（machine-scope.json に inbox の宣言が無い）"
    inbox_shared = [s for s in shared if Path(str(s).rstrip("/")).name in inbox]
    print(f"受信箱: shared {len(shared)} 件のうち受信箱として見るのは {len(inbox_shared)} 件"
          f"（{src}）: " + (" / ".join(inbox_shared) or "**なし**"))
    if not inbox_shared:
        print("  **受信箱が1つも無いので、この検査は何も守っていません。** shared に"
              "受信箱を入れるか、inbox に名前を宣言してください")

    # ── 必須の節（#69）: 受信箱が丸ごと削られても誰も気づかなかった ──────────
    # aub 2026-09-04〜05: MACHINE_TASKS.md が 3 回 33 行まで削られ、2 回は verify.sh が緑。
    # 消えたのは「セッションログの書き方」「ビルドを頼むときの決まり」「完了した依頼の扱い」
    # 「未対応の依頼（索引）」——依頼を受けた機体が書き方を知る唯一の場所。
    # どの節が無いと運用が止まるかは案件が宣言する（machine-scope.json の「受信箱の必須の節」）
    errs = []
    req = doc.get("受信箱の必須の節") or {}
    if isinstance(req, dict) and req:
        for fname, heads in req.items():
            fp = Path(root) / fname
            if not fp.exists():
                errs.append(f"  必須の節を宣言した受信箱がありません: {fname}")
                continue
            body = [ln.rstrip() for ln in fp.read_text(encoding="utf-8",
                                                        errors="ignore").splitlines()]
            missing = [h for h in (heads or []) if not any(ln.startswith(h) for ln in body)]
            if missing:
                errs.append(f"  **{fname} に必須の節がありません**（{len(missing)}/{len(heads)}）: "
                            + " / ".join(missing) + "\n"
                            f"    丸ごと削られた形です（aub 2026-09-04〜05 に 3 回）。"
                            f"git で戻してください")
        req_names = {Path(k).name for k in req}
        n_req = len([f for f in inbox_shared if Path(str(f).rstrip("/")).name in req_names])
        print(f"必須の節: 受信箱 {len(inbox_shared)} 件のうち宣言あり {n_req} 件"
              f"（{sum(len(v or []) for v in req.values())} 節を見ました）")
    else:
        print("必須の節: **宣言がありません**（machine-scope.json の「受信箱の必須の節」）。"
              "節が消えても誰も気づきません")

    ref = default_ref(root)
    if ref is None:
        return errs + [f"  上流の既定ブランチが分かりません"]
    head = run("rev-parse", "--abbrev-ref", "HEAD", cwd=root).stdout.strip()
    if head == ref.split("/", 1)[1]:
        return errs                     # 既定ブランチで作業しているなら届く
    diff = run("diff", "--name-only", f"{ref}...HEAD", cwd=root).stdout.split()
    stuck, other = [], []
    for s in shared:
        for f in diff:
            if f == s or (s.endswith("/") and f.startswith(s)):
                (stuck if Path(f).name in inbox else other).append(f)
    if other:
        print(f"注意: 共有物（受信箱ではない）を枝で変えています（{len(set(other))}件）: "
              + " / ".join(sorted(set(other))[:6]) + "。他の機体は既定ブランチで読みます。")
    if not stuck:
        return errs
    # **受信箱だけの枝は、すぐマージして届ける前提で許す。** Mac は main へ直接 push しない
    # （2026-08-19 ユーザー確定）ので、machine-relay の司令塔は PR で受信箱に書く。
    # それを落とすと Mac は受信箱に一生書けない（aub 2026-09-05 に実際に詰まった）。
    # コードと一緒の枝は今までどおり落とす（コードのレビュー待ちで受信箱が止まる）
    if diff and all(Path(f).name in inbox for f in diff):
        print(f"注意: 受信箱だけの枝（{head}・{len(set(stuck))} 件）。**PR をすぐにマージして"
              f"届ける前提**でだけ許します。マージせずに残すと受信箱として機能しません")
        return errs
    return errs + [f"  **受信箱の変更が枝（{head}）に取り残されています**（{len(stuck)}件）。\n"
                   f"    受信箱は3台が読む場所です。**枝に置いた瞬間、受信箱として"
                   f"機能しなくなります。**\n"
                   f"    " + " / ".join(sorted(set(stuck))[:8])
                   + ("…" if len(set(stuck)) > 8 else "") + "\n"
                   f"    {ref} へ先に出すか、**受信箱だけを別の枝に分けて**すぐマージしてください。"]


def check_claims(root, conf_path):
    """「入っているはず」の宣言を、実際の差分と突き合わせる（#56）。"""
    p = Path(conf_path)
    if not p.exists():
        return [f"  宣言がありません: {p}\n"
                f"    **説明の裏取りを誰もしていません。**"]
    try:
        conf = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        return [f"  宣言が読めません: {p}: {e}"]
    ref = default_ref(root)
    if ref is None:
        return ["  上流の既定ブランチが分かりません"]
    diff = set(run("diff", "--name-only", f"{ref}...HEAD", cwd=root).stdout.split())
    # 逆向きも出す: **入っているのに書いていない**差分（#73・網羅率）。他の機体は
    # 説明を根拠に動くので、書いていない変更は届かない。落とさず名指しする
    claimed = set(conf.get("files", [])) | {
        g.get("file") for g in conf.get("greps", []) if g.get("file")}
    missing = sorted(diff - claimed)
    print(f"説明の網羅: 差分 {len(diff)} ファイルのうち宣言に現れるのは {len(diff & claimed)} 件"
          + (f"。**宣言に無い差分 {len(missing)} 件**: " + " / ".join(missing[:8])
             + ("…" if len(missing) > 8 else "") if missing else "。全部書いてあります"))
    errs = []
    for f in conf.get("files", []):
        if f not in diff:
            errs.append(f"  宣言した `{f}` が、このブランチの差分にありません。\n"
                        f"    **入っていないものを「入っている」と書いています。**")
    for g in conf.get("greps", []):
        f, pat = g.get("file"), g.get("pattern")
        want = int(g.get("min", 1))
        if not f or not pat:
            errs.append(f"  grep の宣言に file か pattern がありません: {g}")
            continue
        target = root / f
        n = 0
        if target.exists():
            n = len(re.findall(pat, target.read_text(encoding="utf-8",
                                                     errors="ignore")))
        if n < want:
            errs.append(f"  宣言した `{pat}` が {f} に {n} 件しかありません"
                        f"（{want} 件以上のはず）。")
    return errs


def main(argv=None):
    ap = argparse.ArgumentParser(description="共有されているかを見る")
    ap.add_argument("--root", type=Path, default=Path("."))
    ap.add_argument("--conflict", action="store_true", help="#44 既定ブランチとの衝突")
    ap.add_argument("--registry", type=Path, help="#51 隣接クローンの置き場")
    ap.add_argument("--shared", type=Path, help="#42 machine-scope.json")
    ap.add_argument("--claims", type=Path, help="#56 入っているはずの宣言")
    ap.add_argument("--submodules", action="store_true",
                    help="上流管理の submodule に行き場のない変更が無いか")
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args(argv)

    if args.self_test:
        return self_test()

    root = args.root.resolve()
    if not (root / ".git").exists():
        r = run("rev-parse", "--show-toplevel", cwd=root, other=True)
        if r.returncode != 0:
            print(f"git リポジトリではありません: {root}", file=sys.stderr)
            return 2
        root = Path(r.stdout.strip())

    errs, ran = [], []
    if args.conflict:
        ran.append("衝突")
        errs += check_conflict(root)
    if args.registry:
        ran.append("レジストリ")
        errs += check_registry(args.registry)
    if args.submodules:
        ran.append("submodule")
        errs += check_submodules(root)
    if args.shared:
        ran.append("受信箱")
        errs += check_shared(root, args.shared)
    if args.claims:
        ran.append("説明の裏取り")
        errs += check_claims(root, args.claims)

    if not ran:
        print("見る面を1つも指定していません"
              "（--conflict / --registry / --shared / --claims）。\n"
              "  **何も見ていません。**", file=sys.stderr)
        return 2
    if errs:
        print(f"共有されていないものがあります（{' / '.join(ran)}）:", file=sys.stderr)
        print("\n".join(errs), file=sys.stderr)
        return 1
    print(f"共有の検査（{' / '.join(ran)}）: 問題ありません。"
          f"**上流は取りに行っていません**（手元の参照で見ています）。")
    return 0


def self_test():
    from _gitenv import isolate
    isolate()                    # 作る一時のリポジトリを、外のリポジトリに向けない
    import tempfile
    ok = True

    def g(*a, cwd):
        return run(*a, cwd=cwd)

    def repo(path, branch="main"):
        path.mkdir(parents=True, exist_ok=True)
        g("init", "-q", "-b", branch, cwd=path)
        g("config", "user.email", "t@t", cwd=path)
        g("config", "user.name", "t", cwd=path)
        return path

    with tempfile.TemporaryDirectory() as td:
        base = Path(td)
        up = repo(base / "up")
        (up / "a.txt").write_text("1\n", encoding="utf-8")
        (up / "MACHINE_TASKS.md").write_text("依頼\n", encoding="utf-8")
        g("add", "-A", cwd=up); g("commit", "-qm", "1", cwd=up)

        work = base / "work"
        g("clone", "-q", str(up), str(work), cwd=base)
        g("config", "user.email", "t@t", cwd=work)
        g("config", "user.name", "t", cwd=work)
        (work / "design").mkdir()
        (work / "design" / "machine-scope.json").write_text(
            json.dumps({"shared": ["MACHINE_TASKS.md", "docs/"]}), encoding="utf-8")
        ms = str(work / "design" / "machine-scope.json")

        import contextlib, io

        def call(*a):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
                rc = main(["--root", str(work), *a])
            return rc, buf.getvalue()

        # ── #44 衝突 ──────────────────────────────────────────
        rc, out = call("--conflict")
        if rc != 0:
            print(f"self-test NG: 衝突が無いのに落ちた（{rc}）\n   {out[:300]}"); ok = False
        # 上流と手元で同じ行を別々に変える
        (up / "a.txt").write_text("上流\n", encoding="utf-8")
        g("add", "-A", cwd=up); g("commit", "-qm", "up", cwd=up)
        g("fetch", "-q", "origin", cwd=work)
        g("checkout", "-q", "-b", "mine", cwd=work)
        (work / "a.txt").write_text("手元\n", encoding="utf-8")
        g("add", "-A", cwd=work); g("commit", "-qm", "mine", cwd=work)
        rc, out = call("--conflict")
        if rc != 1 or "CI が1度も起動しません" not in out:
            print(f"self-test NG: 衝突を見逃した（{rc}）\n   {out[:300]}"); ok = False
        if "a.txt" not in out:
            print("self-test NG: 衝突したファイルを名指ししていない"); ok = False

        # ── #42 受信箱 ────────────────────────────────────────
        rc, out = call("--shared", ms)
        if rc != 0:
            print(f"self-test NG: 受信箱を触っていないのに落ちた（{rc}）"); ok = False
        if "shared 2 件のうち受信箱として見るのは 1 件" not in out or "既定" not in out:
            print(f"self-test NG: 受信箱の網羅を出していない\n   {out[:300]}"); ok = False
        # inbox を宣言すれば既定ではなく宣言で見る（新しい受信箱を足せる）
        Path(ms).write_text(json.dumps({"shared": ["MACHINE_TASKS.md", "docs/", "INBOX_B.md"],
                                        "inbox": ["INBOX_B.md"]}), encoding="utf-8")
        rc, out = call("--shared", ms)
        if "受信箱として見るのは 1 件（machine-scope.json の inbox）: INBOX_B.md" not in out:
            print(f"self-test NG: inbox の宣言を使っていない\n   {out[:300]}"); ok = False
        Path(ms).write_text(json.dumps({"shared": ["docs/"]}), encoding="utf-8")
        rc, out = call("--shared", ms)
        if "何も守っていません" not in out:
            print("self-test NG: 受信箱 0 件を言っていない"); ok = False
        Path(ms).write_text(json.dumps({"shared": ["MACHINE_TASKS.md", "docs/"]}), encoding="utf-8")
        (work / "MACHINE_TASKS.md").write_text("枝で書いた依頼\n", encoding="utf-8")
        g("add", "-A", cwd=work); g("commit", "-qm", "tasks", cwd=work)
        rc, out = call("--shared", ms)
        if rc != 1 or "受信箱として" not in out:
            print(f"self-test NG: 枝に取り残された受信箱を見逃した（{rc}）"); ok = False
        # **受信箱でない共有物**（docs/）は注意にとどめる（aub の取り込みで過剰に止まった）
        g("checkout", "-q", "main", cwd=work); g("checkout", "-q", "-b", "w2", cwd=work)
        # main には machine-scope.json が無い（mine で足した）ので、この枝にも置く
        Path(ms).parent.mkdir(parents=True, exist_ok=True)
        Path(ms).write_text(json.dumps({"shared": ["MACHINE_TASKS.md", "docs/"]}), encoding="utf-8")
        (work / "docs").mkdir(exist_ok=True)
        (work / "docs" / "x.md").write_text("枝で直した文書\n", encoding="utf-8")
        g("add", "-A", cwd=work); g("commit", "-qm", "docs", cwd=work)
        rc, out = call("--shared", ms)
        if rc != 0 or "受信箱ではない" not in out:
            print(f"self-test NG: 受信箱でない共有物で止めた（{rc}）\n   {out[:200]}"); ok = False
        # ── #69: 受信箱だけの枝は許す（すぐマージして届ける前提）・必須の節 ──
        g("checkout", "-q", "main", cwd=work); g("checkout", "-q", "-b", "w3", cwd=work)
        ms3 = base / "ms3.json"          # 作業ツリーの外に置く（枝の差分に混ぜない）
        ms3.write_text(json.dumps({"shared": ["MACHINE_TASKS.md"],
                                   "受信箱の必須の節": {"MACHINE_TASKS.md": ["## セッションログの書き方"]}},
                                  ensure_ascii=False), encoding="utf-8")
        (work / "MACHINE_TASKS.md").write_text("枝の依頼\n", encoding="utf-8")
        g("add", "MACHINE_TASKS.md", cwd=work); g("commit", "-qm", "inbox only", cwd=work)
        rc, out = call("--shared", str(ms3))
        if rc != 1 or "必須の節がありません" not in out:
            print(f"self-test NG: 受信箱の必須の節が消えたのを見逃した（{rc}）\n   {out[:300]}"); ok = False
        (work / "MACHINE_TASKS.md").write_text("枝の依頼\n\n## セッションログの書き方\n\n決まり\n",
                                               encoding="utf-8")
        g("add", "MACHINE_TASKS.md", cwd=work); g("commit", "-qm", "inbox only 2", cwd=work)
        rc, out = call("--shared", str(ms3))
        if rc != 0 or "受信箱だけの枝" not in out or "宣言あり 1 件" not in out:
            print(f"self-test NG: 受信箱だけの枝を落とした／網羅を出していない（{rc}）\n   {out[:300]}")
            ok = False
        g("checkout", "-q", "mine", cwd=work)   # 後続の場面は mine の状態を前提にする

        # ── #56 説明の裏取り ──────────────────────────────────
        cl = work / "claims.json"
        cl.write_text(json.dumps({"files": ["MACHINE_TASKS.md"]}), encoding="utf-8")
        rc, out = call("--claims", str(cl))
        if rc != 0:
            print(f"self-test NG: 本当に入っているのに落ちた（{rc}）\n   {out[:300]}")
            ok = False
        # 逆向き: 入っているのに書いていない差分（a.txt）を名指しする
        if "説明の網羅" not in out or "a.txt" not in out:
            print(f"self-test NG: 宣言に無い差分を名指ししていない\n   {out[:300]}"); ok = False
        cl.write_text(json.dumps({"files": ["test/safe_area_test.dart"]}),
                      encoding="utf-8")
        rc, out = call("--claims", str(cl))
        if rc != 1 or "入っていないものを" not in out:
            print(f"self-test NG: 入っていない主張を通した（{rc}）"); ok = False
        cl.write_text(json.dumps({"greps": [
            {"file": "MACHINE_TASKS.md", "pattern": "枝で書いた", "min": 1}]}),
            encoding="utf-8")
        rc, _ = call("--claims", str(cl))
        if rc != 0:
            print(f"self-test NG: 実在する grep の主張で落ちた（{rc}）"); ok = False
        cl.write_text(json.dumps({"greps": [
            {"file": "MACHINE_TASKS.md", "pattern": "ない文字列", "min": 1}]}),
            encoding="utf-8")
        rc, out = call("--claims", str(cl))
        if rc != 1 or "しかありません" not in out:
            print(f"self-test NG: 存在しない grep の主張を通した（{rc}）"); ok = False

        # ── シェルから渡るパス（Git Bash の $HOME）──────────────
        # **Windows でだけ壊れる形**なので、そこでだけ変換を見る
        if os.name == 'nt':
            # **argparse を通った形**（これが実際に届く形）
            got = str(_from_shell(Path('/c/Users')))
            if not got.lower().startswith('c:'):
                print(f'self-test NG: Path を通った /c/... を直せなかった（{got}）')
                ok = False
            got = str(_from_shell('/c/Users'))
            if not got.lower().startswith('c:'):
                print(f'self-test NG: /c/... をドライブに直せなかった（{got}）')
                ok = False
        same = base / 'reg-plain'
        same.mkdir(exist_ok=True)
        if _from_shell(str(same)) != Path(str(same)):
            print('self-test NG: 実在するパスを変えてしまった'); ok = False

        # ── #51 レジストリ ────────────────────────────────────
        reg_up = repo(base / "regup")
        (reg_up / "t.json").write_text("{}\n", encoding="utf-8")
        g("add", "-A", cwd=reg_up); g("commit", "-qm", "1", cwd=reg_up)
        reg = base / "reg"
        g("clone", "-q", str(reg_up), str(reg), cwd=base)
        g("config", "user.email", "t@t", cwd=reg); g("config", "user.name", "t", cwd=reg)
        rc, out = call("--registry", str(reg))
        if rc != 0:
            print(f"self-test NG: 既定ブランチのレジストリで落ちた（{rc}）\n   {out[:300]}")
            ok = False
        g("checkout", "-q", "-b", "figma-reexport", cwd=reg)
        rc, out = call("--registry", str(reg))
        if rc != 1 or "他のどの機体で取っても古いまま" not in out:
            print(f"self-test NG: 枝に居るレジストリを通した（{rc}）"); ok = False
        g("checkout", "-q", "main", cwd=reg)
        (reg / "t.json").write_text('{"new": 1}\n', encoding="utf-8")
        rc, out = call("--registry", str(reg))
        if rc != 1 or "未コミット" not in out:
            print(f"self-test NG: 未コミットのレジストリを通した（{rc}）"); ok = False
        g("add", "-A", cwd=reg); g("commit", "-qm", "2", cwd=reg)
        rc, out = call("--registry", str(reg))
        if rc != 1 or "コミット先に居ます" not in out:
            print(f"self-test NG: push 前のレジストリを通した（{rc}）"); ok = False

        # **遅れているレジストリ**（取り込んでいないだけの機体）
        reg2 = base / "reg2"
        g("clone", "-q", str(reg_up), str(reg2), cwd=base)
        g("config", "user.email", "t@t", cwd=reg2); g("config", "user.name", "t", cwd=reg2)
        rc, out = call("--registry", str(reg2))
        if rc != 0:
            print(f"self-test NG: 取り込み済みのレジストリで落ちた（{rc}）"); ok = False
        (reg_up / "t2.json").write_text("{}\n", encoding="utf-8")
        g("add", "-A", cwd=reg_up); g("commit", "-qm", "3", cwd=reg_up)
        g("fetch", "-q", "origin", cwd=reg2)
        rc, out = call("--registry", str(reg2))
        if rc != 1 or "コミット遅れています" not in out:
            print(f"self-test NG: 遅れているレジストリを通した（{rc}）"); ok = False

        # 面を指定しなければ落ちる（**何も見ていない**）
        rc, out = call()
        if rc != 2 or "何も見ていません" not in out:
            print(f"self-test NG: 面の指定なしで通した（{rc}）"); ok = False

    # ---- 上流管理の submodule（2026-09-19）。**落ちることを仕込みで確かめる** ----
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        base = Path(td)
        up = repo(base / "upstream")
        (up / "SKILL.md").write_text("上流の中身\n", encoding="utf-8")
        g("add", "-A", cwd=up); g("commit", "-qm", "init", cwd=up)

        main_r = repo(base / "main")
        (main_r / "README.md").write_text("親\n", encoding="utf-8")
        g("add", "-A", cwd=main_r); g("commit", "-qm", "init", cwd=main_r)
        r = g("-c", "protocol.file.allow=always", "submodule", "add", "-q",
              str(up), "sub", cwd=main_r)
        if r.returncode != 0:
            print("self-test 情報: submodule を作れないので submodule の場は飛ばします")
        else:
            g("commit", "-qm", "add sub", cwd=main_r)

            # **綺麗なら通す**
            if check_submodules(main_r):
                print("self-test NG(submodule): 綺麗なのに咎めました"); ok = False

            # **汚したら捕まえる**
            (main_r / "sub" / "SKILL.md").write_text("手で書き換えた\n", encoding="utf-8")
            errs = check_submodules(main_r)
            if not errs or "未コミット" not in "".join(errs):
                print(f"self-test NG(submodule): 汚れを捕まえませんでした: {errs}"); ok = False

            # **戻したら通す**（偽の赤を出さない）
            (main_r / "sub" / "SKILL.md").write_text("上流の中身\n", encoding="utf-8")
            if check_submodules(main_r):
                print("self-test NG(submodule): 戻したのに咎めました"); ok = False

    print("self-test:", "OK" if ok else "NG")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
