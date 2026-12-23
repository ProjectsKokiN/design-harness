"""git が渡した `GIT_` の変数を外す部品（各道具が import するだけ）。使い分けは2つ。

- `isolate()`: 自己試験が作る一時のリポジトリを、**外のリポジトリから切り離す**
- `other_repo()`: 本番の道具が、**案件とは別のリポジトリ**（submodule・隣のクローン）や、場所を渡して探す git に使う

## なぜ要るか

git は worktree からの push で、フックに `GIT_DIR` などを渡します。この変数があると、`git -C <一時フォルダ>` も
`cwd=` も効かず、**自己試験の commit・設定・push が案件の本物のリポジトリに入ります**（2026-12-23 の監査で実測:
枝に余計な commit が増え、`core.bare` が true になった）。

## 使い方

    def self_test():
        from _gitenv import isolate
        isolate()

**自己試験の始めで、プロセスの環境ごと外します。**git を呼ぶ1行ずつで外さないのは、自己試験が
本番の関数（`_worktree.changed_files` など）も呼び、その中の git も同じ変数を読むためです。

**本番の動きでは `isolate()` を呼びません。**フックの中で案件のリポジトリそのものを見る git は、渡された変数のままで
正しく動きます（`GIT_INDEX_FILE` が指す、commit の途中のインデックスも読めます）。

    subprocess.run(["git", "-C", str(sub), "rev-parse", "HEAD"], env=other_repo())

**別のリポジトリを見る git だけ、`other_repo()` を渡します。**渡さないと、`-C design/harness` と書いても案件の HEAD が
返ります（2026-12-23・捨てのリポジトリで確認）。中身の合っているハーネスを「違うコミット」と言い、案件のファイルを
「未コミット」と数えます。見張りは `attack/other_repo_git_env_test.py` です。

再発は `attack/selftest_git_env_test.py` が見ます（変数を付けて全部の自己試験を回す）。
"""
import os
import subprocess
import unicodedata
from pathlib import Path

#: **リポジトリの場所を変えない物だけ残す**（名前・日付・設定ファイルの指定・通信の道具）。ほかの `GIT_` は外す。
#: 外す名前を並べる形にしないのは、git が変数を足したときに、黙って漏れるため
KEEP = ("GIT_AUTHOR_", "GIT_COMMITTER_", "GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM", "GIT_CONFIG_NOSYSTEM",
        "GIT_EXEC_PATH", "GIT_SSH", "GIT_ASKPASS", "GIT_TERMINAL_PROMPT", "GIT_SSL_", "GIT_TRACE")


def without_git(environ) -> dict:
    """`GIT_` の変数を外した写し（子のプロセスに渡す用）。"""
    return {k: v for k, v in environ.items()
            if not k.upper().startswith("GIT_") or k.upper().startswith(KEEP)}


#: git が「このリポジトリの場所」として渡す変数（`git rev-parse --local-env-vars` から設定の指定を除いた物）。
#: **設定の指定（`GIT_CONFIG_*`）は残す。**`git -c` で渡した物や、CI が `safe.directory` を渡す物で、
#: 消すと別のリポジトリが開けなくなる。git 自身も、submodule を見るときはこの2種類を残す
LOCATION = ("GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_COMMON_DIR", "GIT_DIR", "GIT_GRAFT_FILE", "GIT_IMPLICIT_WORK_TREE",
            "GIT_INDEX_FILE", "GIT_INTERNAL_SUPER_PREFIX", "GIT_NAMESPACE", "GIT_NO_REPLACE_OBJECTS",
            "GIT_OBJECT_DIRECTORY", "GIT_PREFIX", "GIT_REPLACE_REF_BASE", "GIT_SHALLOW_FILE", "GIT_WORK_TREE")


def other_repo(environ=None) -> dict:
    """別のリポジトリを見る git に渡す環境。**場所の変数だけ**外す（名前・設定・通信の指定は残す）。"""
    env = os.environ if environ is None else environ
    return {k: v for k, v in env.items() if k.upper() not in LOCATION}


def dirties_tree(path) -> bool:
    """このファイルに書くと、`git status` に出るか（git が追跡している、または無視していない）。

    git のリポジトリの外・git が無いときは `False`（汚す作業ツリーが無い）。
    """
    path = Path(path)
    try:
        r = subprocess.run(["git", "-C", str(path.parent), "check-ignore", "-q", "--", path.name],
                           capture_output=True, env=other_repo())
    except OSError:
        return False
    return r.returncode == 1      # 0 = 無視していて追跡もしていない / 1 = それ以外 / 128 = リポジトリの外


def _git_paths(root, *args):
    """`git ls-files` の結果（NFC にそろえた相対パス）。リポジトリの外・git が無い・失敗したら `None`。"""
    try:
        r = subprocess.run(["git", "-C", str(root), "ls-files", "-z", *args], capture_output=True, env=other_repo())
    except OSError:
        return None
    if r.returncode != 0:
        return None
    return {unicodedata.normalize("NFC", os.fsdecode(p)) for p in r.stdout.split(b"\0") if p}


def ignored_paths(root):
    """`root` の下で git が無視している物。フォルダごと無視なら `ig/` の形。**追跡している物は入らない。**

    `None` は「git に聞けなかった」。呼ぶ側は、空（無視している物が無い）と読み替えてよい（多めに見る側に倒れる）。
    """
    return _git_paths(root, "--others", "--ignored", "--exclude-standard", "--directory")


def untracked_paths(root):
    """`root` の下の、まだ git に入れていない（無視もしていない）ファイル。聞けなければ `None`。"""
    return _git_paths(root, "--others", "--exclude-standard")


def in_paths(rel: str, paths) -> bool:
    """相対パス `rel` が `ignored_paths` の中にあるか（上のフォルダごと無視も含む）。"""
    rel = unicodedata.normalize("NFC", rel)
    parts = rel.split("/")
    return rel in paths or any("/".join(parts[:i]) + "/" in paths for i in range(1, len(parts)))


def isolate() -> None:
    """このプロセスの環境から外す。**自己試験の始めでだけ呼ぶ。**"""
    keep = without_git(os.environ)
    for k in [k for k in os.environ if k not in keep]:
        del os.environ[k]
