"""自己試験が作る一時のリポジトリを、**外のリポジトリから切り離す**部品（各道具が import するだけ）。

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

**本番の動きでは呼びません。**フックの中で案件のリポジトリを見る道具は、git が渡した変数のままで正しく動きます。

再発は `attack/selftest_git_env_test.py` が見ます（変数を付けて全部の自己試験を回す）。
"""
import os

#: **リポジトリの場所を変えない物だけ残す**（名前・日付・設定ファイルの指定・通信の道具）。ほかの `GIT_` は外す。
#: 外す名前を並べる形にしないのは、git が変数を足したときに、黙って漏れるため
KEEP = ("GIT_AUTHOR_", "GIT_COMMITTER_", "GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM", "GIT_CONFIG_NOSYSTEM",
        "GIT_EXEC_PATH", "GIT_SSH", "GIT_ASKPASS", "GIT_TERMINAL_PROMPT", "GIT_SSL_", "GIT_TRACE")


def without_git(environ) -> dict:
    """`GIT_` の変数を外した写し（子のプロセスに渡す用）。"""
    return {k: v for k, v in environ.items()
            if not k.upper().startswith("GIT_") or k.upper().startswith(KEEP)}


def isolate() -> None:
    """このプロセスの環境から外す。**自己試験の始めでだけ呼ぶ。**"""
    keep = without_git(os.environ)
    for k in [k for k in os.environ if k not in keep]:
        del os.environ[k]
