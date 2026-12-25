#!/usr/bin/env python3
"""指定した版の**写し**を、依存つきで1コマンドで整えて、そこで検査する（#225・#248・#244）。

使い方（案件のルートで）:

    verify_copy.py setup                         # この作業ツリーに足りない物を用意する（在る物は触らない）
    verify_copy.py run [--commit <版>]           # その版（既定は HEAD）の写しで verify.sh を回す
    verify_copy.py run --worktree                # 未コミットの分も入れた、いまの中身の写しで回す
    verify_copy.py run --commit <版> -- bash design/verify.sh web   # 別のコマンドを回す

案件の入口からも呼べます: `bash design/verify.sh setup`・`at <版>`・`snapshot`。

## なぜ要るか

実害（2026-11-17〜12-17・文科省の案件）:

- 新しい作業ツリーに submodule・依存・git に入れない元データが無く、段が原因の見えない落ち方をした。
  検査用のコピーに依存が無く、組み立てから先の18段が落ちて、30分回し直した（#225）
- 検査の途中で別の担当が出力を組み直し、**新旧どちらを測ったか分からなくなった**。検査のあいだ、
  ほかの担当がデータを置けずに待った（#248）
- 監査の途中で作業ツリーが動き、どの版を見たのか記録に残らなかった（#244）

写しは一時フォルダに作り、終われば消します。**元の作業ツリーと `.git` には何も書きません**（読むだけ）。
写しの外を指すリンクがあると、写しから元のファイルに書けてしまうので、名前を出して止まります。
だから、検査中に元を直しても組み直しても、結果は変わりません。強制終了で残った写しは、次の回の始めに
回収します（`stage_env.py` の持ち主の印）。

## 用意する物の宣言（`design/checkout.json`）

    {
     "dependencies": [
       {"path": "node_modules", "lock": "package-lock.json", "install": "npm ci"},
       {"path": "web/node_modules", "lock": "web/package-lock.json", "install": "npm ci --prefix web"}
     ],
     "data":   [{"path": "design/figma-b/rest", "how": "書き出しの担当からもらう"}],
     "beside": [{"path": "../design-systems"}],
     "notNeeded": [{"path": "design/shots/*", "why": "手元の見本の画像。検査は読まない"}]
    }

- **submodule は宣言しなくても用意します**（記録されたピンの版を、手元にある物から。無ければ取りに行く）
- `dependencies`: 手元の作業ツリーに **lock と合う物**があれば複製し、無ければ `install` を回します。
  npm は、入っている物（`node_modules/.package-lock.json`）と lock を1つずつ突き合わせます。
  ほかの道具は、lock のファイルが同じかだけを見ます
- `data`: git に入れない元データ。手元の作業ツリーから複製します。**commit では決まらない物なので、
  ハッシュを記録に残します。**git に入っている物は書けません。中身が 0 件なら「無い」とみなします。`.env` の類は書けず、
  フォルダの中にあっても写しません（鍵を写しに残さない。写さなかった物は名前を出し、対象の表示に件数を付けます）
- `checks`: 案件の検査そのもの（検査の道具と決まりのファイル）。`stage_compare.py` が前の版を検査するとき、
  今回の版の物に差し替えます。`design/harness`・`design/verify.sh`・`design/design_check.py`・`design/rules.json`・
  `design/checks/` は、書かなくても差し替えます
- `beside`: 案件の隣に要るリポジトリ（レジストリなど）。同じ位置関係で写します。`run --commit` では隣の HEAD を写します

- `notNeeded`: git が無視していて、検査に要らない物（組み立ての出力・手元のメモなど）。`*` も使えます

**git が無視していて、作業ツリーには在るのに、どこにも宣言していない物があれば「準備不足」で止まります。**写しに入らないので、
それを見る段は、見る物が減って通ってしまうためです。`node_modules`・キャッシュ・組み立ての出力のような決まった名前
（`REGENERATED`・`GENERATED`）は、始めから要らない側に入れます。組み立ての出力（`build`・`dist`・`out` など）は**1つ残らず名前を出し**、
キャッシュと、道具が自動で作るファイルは種類ごとの数だけを出します。鍵のファイルも名前だけを出し、写しません（鍵しか無いフォルダも同じ）。
**名前で鍵と分からない物は見分けられません。**中身は読まないので、`data` に書く前に確かめてください。
git が無視していない追跡外のファイルは止めませんが、名前を出します。
submodule の中の、git が無視している物は見ていません。

足りない物は、**名前と直し方を並べて 2 で止まります。段は回しません。**ファイルが無い案件では submodule だけを
用意し、宣言に無い lock を挙げます。

## 記録

`--out <記録.json>` に、対象の commit・未コミットの分のハッシュ・submodule・依存の lock・元データのハッシュ・
コマンド・終了コードを書きます。監査の記録に貼れます。

## 限界

- 段が固定のポートを使っていれば、写しで回してもぶつかります（verify.sh の `with_server` を使ってください）
- 手元の依存を手で書き換えてあっても分かりません。疑わしいときは `--fresh`（必ず `install` を回す）
- Git LFS と、一部だけを取り出した作業ツリー（sparse checkout）の `--worktree` には対応していません
- Windows では確かめていません

## 終了コード

    setup  0 = 揃った / 2 = 足りない物がある
    run    回したコマンドの終了コード / 2 = 写しを用意できない（段は回していない）
"""
import argparse
import fnmatch
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _snapshot as snap
import _utf8  # noqa: F401  出力の文字コードで死なない（tools/_utf8.py）
import stage_env
import stage_run
from _gitenv import other_repo
from _snapshot import SnapshotError, git, text

CONFIG = 'design/checkout.json'
PARTIAL = '.harness-partial'
KEYS = {'dependencies': ({'path', 'lock', 'install'}, set()), 'data': ({'path'}, {'how', 'why'}),
        'beside': ({'path'}, {'how', 'why'}), 'checks': ({'path'}, {'why'}), 'notNeeded': ({'path', 'why'}, set())}
#: 組み立ての出力。元データを置くことがありうるので、写さない物の名前を全部出す
OUTPUTS = {'build', 'dist', 'out', 'coverage', '.output', '.nyc_output', 'storybook-static', 'playwright-report', 'test-results'}
#: 作り直せる物の決まった名前。宣言しなくても、要らない側に入れる
REGENERATED = OUTPUTS | {'node_modules', '__pycache__', '.next', '.nuxt', '.svelte-kit', '.astro', '.turbo', '.vercel', '.cache', '.parcel-cache', '.eslintcache',
               '.pytest_cache', '.mypy_cache', '.ruff_cache', '.venv', 'venv', '.dart_tool', '.flutter-plugins', '.flutter-plugins-dependencies', '.gradle', 'Pods', 'DerivedData',
               'xcuserdata', 'next-env.d.ts',
               '.harness', '.idea', '.vscode', '.claude'}
REGENERATED_EXT = ('.pyc', '.log', '.tsbuildinfo')
#: 道具が自動で作るファイル（ハーネス・Flutter）。場所の終わりがこの形なら、要らない側に入れる
GENERATED = ('design/.harness_log.jsonl', 'design/.gaps.md', 'design/.contact_sheets',
             'Flutter/Generated.xcconfig', 'Flutter/flutter_export_environment.sh', 'Flutter/ephemeral', 'flutter/ephemeral', 'GeneratedPluginRegistrant.*',
             'android/local.properties', 'android/gradlew', 'android/gradlew.bat', 'android/gradle/wrapper/gradle-wrapper.jar', '*.iml')
#: 前の版を検査するとき、今回の版から借りる物（検査そのもの。宣言の `checks` で足せる・#208）
CHECKS = ('design/harness', 'design/verify.sh', 'design/design_check.py', 'design/rules.json', 'design/checks')
LOCKS = re.compile(r'(^|/)(package-lock\.json|pnpm-lock\.yaml|yarn\.lock|bun\.lockb?|pubspec\.lock|Podfile\.lock)$')
#: 外側の検査が持っている値。写しの検査に渡すと、外側の控えや作業フォルダに書く
OUTER_ENV = ('HARNESS_RESULT_FILE', 'HARNESS_RUN_DIR', 'HARNESS_STAGE_REPORT', 'HARNESS_STAGE_PROGRESS', 'HARNESS_STAGE_FINDINGS', 'HARNESS_STAGE_PARENT', 'HARNESS_STAGE_TMP', 'HARNESS_TARGET',
             'HARNESS_PORT', 'HARNESS_URL', 'HARNESS_CONFIG', 'CLAUDE_PROJECT_DIR')


#: 写しの元の作業ツリーの場所。`figma_direct.py` が読む
SOURCE_ENV = 'HARNESS_COPY_OF'


class NotReady(Exception):
    """写しを用意できない。"""


class AfterRun(Exception):
    """段を回し終えたあとで、写しを読めなくなった。"""


def say(msg):
    print(msg, flush=True)


# ── 宣言 ─────────────────────────────────────────────────────────────

def load_config(path):
    """宣言を読む。無ければ None。書き方が違えば NotReady（**書き間違いを「宣言なし」と読まない**）。"""
    if not path.is_file():
        return None
    try:
        d = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError) as e:
        raise NotReady(f'{CONFIG} が読めません（{type(e).__name__}）') from e
    if not isinstance(d, dict):
        raise NotReady(f'{CONFIG} は {{…}} の形で書いてください')
    odd = [k for k in d if k not in KEYS and not k.startswith('$')]
    if odd:
        raise NotReady(f'{CONFIG} に知らない項目があります: {"、".join(odd)}（書けるのは {"・".join(KEYS)}）')
    for key, (need, may) in KEYS.items():
        rows = d.setdefault(key, [])
        if not isinstance(rows, list):
            raise NotReady(f'{CONFIG} の {key} は […] の形で書いてください')
        for row in rows:
            if (not isinstance(row, dict) or not need <= set(row) or set(row) - need - may
                    or not all(isinstance(v, str) and v.strip() for v in row.values())):
                raise NotReady(f'{CONFIG} の {key} の書き方が違います: {json.dumps(row, ensure_ascii=False)}'
                               f'（要る項目: {"・".join(sorted(need))}）')
            parts = Path(row['path']).parts
            if key == 'beside':
                good = len(parts) == 2 and parts[0] == '..' and parts[1] != '..'
            else:
                good = not Path(row['path']).is_absolute() and parts and '..' not in parts and '.git' not in parts
            if not good:
                raise NotReady(f'{CONFIG} の {key} に書けない場所です: {row["path"]}'
                               + ('（`../名前` の形だけ）' if key == 'beside' else '（リポジトリの中の相対パスだけ）'))
            if key == 'notNeeded' and any(row['path'] == d2['path'] for k in ('data', 'dependencies') for d2 in d.get(k) or [] if isinstance(d2, dict) and 'path' in d2):
                raise NotReady(f'{CONFIG} の {row["path"]} が、要る側と要らない側（notNeeded）の両方にあります。どちらかを消してください')
            if key == 'data' and any(p.startswith('.env') for p in parts):
                raise NotReady(f'{CONFIG} の data に鍵のファイルは書けません: {row["path"]}（写しに鍵を残さないため）')
    return d


# ── リポジトリの写し ─────────────────────────────────────────────────

def under(root, given):
    p = Path(given)
    return p if p.is_absolute() else Path(root) / p


def worktrees(root):
    """このリポジトリの作業ツリー（自分が先頭）。もう無い物は除く。"""
    root = Path(root).resolve()
    found = [Path(line[len('worktree '):]) for line in text(root, 'worktree', 'list', '--porcelain').splitlines()
             if line.startswith('worktree ')]
    return [root, *(p for p in found if p.is_dir() and p.resolve() != root)]


def make_repo(src, dst):
    """`src` と同じ履歴・参照・設定を持つ、中身の空のリポジトリを `dst` に作る。

    `git worktree add` を使わないのは、元の `.git` に登録が残り（強制終了のあとも）、参照も共有のままで
    検査中に動くため。履歴の実体は元の物を読み（alternates）、書く物は写しの側だけに入る。
    """
    common, objects, fmt = text(src, 'rev-parse', '--git-common-dir', '--git-path', 'objects', '--show-object-format').splitlines()
    common, objects = under(src, common).resolve(), under(src, objects).resolve()
    dst.mkdir(parents=True, exist_ok=True)
    git(dst, 'init', '-q', '--template=', *([f'--object-format={fmt}'] if fmt != 'sha1' else []))
    own = dst / '.git'
    (own / 'objects/info').mkdir(parents=True, exist_ok=True)
    (own / 'objects/info/alternates').write_text(f'{objects}\n', encoding='utf-8', newline='\n')
    for rel in ('config', 'shallow', 'info/exclude', 'info/attributes'):
        if (common / rel).is_file():
            (own / rel).parent.mkdir(exist_ok=True)
            shutil.copyfile(common / rel, own / rel)
    # submodule の設定は、元の作業ツリーを指している（core.worktree）。写しの中の git で開くと落ちるので、ファイルを直接直す
    mine = ['config', '--file', str(own / 'config')]
    # 作業ツリーごとの設定（あれば）を移し、場所を指す設定と、常駐して見張る設定は外す
    extra = git(src, 'config', '--worktree', '--list', '-z', ok=(0, 1, 128)) \
        if text(src, 'config', '--bool', 'extensions.worktreeConfig', ok=(0, 1)) == 'true' else b''
    for row in snap.names(extra):
        key, _, value = row.partition('\n')
        git(dst.parent, *mine, '--replace-all', key, value)
    drop_keys = r'^(core\.(worktree|fsmonitor|untrackedcache|sparsecheckout|sparsecheckoutcone)|extensions\.worktreeconfig)$'
    for key in sorted(set(snap.names(git(dst.parent, *mine, '--null', '--name-only', '--get-regexp', drop_keys, ok=(0, 1))))):
        git(dst.parent, *mine, '--unset-all', key)
    git(dst.parent, *mine, 'core.bare', 'false')
    plain, sym = [], []
    for row in text(src, 'for-each-ref', '--format=%(objectname) %(refname) %(symref)').splitlines():
        sha, ref, *to = row.split(' ')
        if ref.startswith(('refs/stash', 'refs/bisect/', 'refs/worktree/', 'refs/rewritten/')):
            continue
        (sym if to and to[0] else plain).append((ref, to[0] if to else '', sha))
    git(dst, 'update-ref', '--stdin', stdin=''.join(f'update {r} {s}\n' for r, _, s in plain).encode())
    for ref, to, _ in sym:
        git(dst, 'symbolic-ref', ref, to)


def set_head(src, dst, commit):
    """元が同じ版の枝に居れば枝の名前も同じに、違えば版だけを指す。"""
    branch = text(src, 'symbolic-ref', '-q', 'HEAD', ok=(0, 1))
    if branch and text(src, 'rev-parse', 'HEAD') == commit:
        git(dst, 'symbolic-ref', 'HEAD', branch)
        git(dst, 'update-ref', 'HEAD', commit)      # 控えたあとに枝が進んでいても、控えた版に揃える
    else:
        git(dst, 'update-ref', '--no-deref', 'HEAD', commit)


def fill_commit(dst, commit):
    git(dst, 'read-tree', commit)
    git(dst, 'checkout-index', '-a', '-f', '-q')
    git(dst, 'update-index', '-q', '--refresh', ok=(0, 1))


def fill_worktree(src, dst):
    """いまの作業ツリーの中身（未コミット・未追跡も。無視している物は除く）を写す。書くのは写しの側だけ。"""
    if text(src, 'config', '--bool', 'core.sparseCheckout', ok=(0, 1)) == 'true':
        raise NotReady('一部だけを取り出した作業ツリー（sparse checkout）の写しには対応していません。--commit を使ってください')
    listing = git(src, 'ls-files', '-s', '-z')
    git(dst, 'update-index', '-z', '--index-info', stdin=listing)      # 索引（何を add してあるか）は元のまま
    index = str(dst / '.git/harness-snapshot-index')
    here = {'GIT_DIR': str(dst / '.git'), 'GIT_WORK_TREE': str(src), 'GIT_INDEX_FILE': index}
    links = snap.gitlinks(src)
    git(src, 'update-index', '-z', '--index-info', stdin=listing, **here)
    keys = [p for p in snap.names(git(src, 'ls-files', '-o', '--exclude-standard', '-z')) if secret_path(p)]
    if keys:
        say(f'注意: git に入っていない鍵のファイルは写していません（{len(keys)} 件）: {"、".join(keys[:5])}{" ほか" if len(keys) > 5 else ""}')
    skip = [f':(exclude,literal,top){p}' for p in [*links, *keys]]
    last = None
    for _ in range(4):          # 写している間に動いたら、2回続けて同じになるまで取り直す
        git(src, '-c', 'core.safecrlf=false', '-c', 'advice.addEmbeddedRepo=false', 'add', '-A', '--', ':/', *skip, **here)
        tree = text(src, 'write-tree', **here)
        if tree == last:
            break
        last = tree
    else:
        raise NotReady('作業ツリーが動き続けていて、1つの時点の写しを取れません。書き込みが止まってから回してください')
    for row in snap.names(git(src, 'ls-files', '-s', '-z', **here)):
        head, _, path = row.partition('\t')
        if head.startswith('160000 ') and path not in links:
            say(f'注意: 中に別のリポジトリがあります（{path}）。submodule として記録していないので、写していません。')
    git(dst, 'checkout-index', '-a', '-f', '-q', GIT_INDEX_FILE=index)
    os.unlink(index)
    git(dst, 'update-index', '-q', '--refresh', ok=(0, 1))
    return keys


def checks_of(root, commit):
    """その版の「検査そのもの」の (場所, `git ls-tree` の行)。submodule はピンの行になる。"""
    raw = git(root, 'show', f'{commit}:{CONFIG}', ok=(0, 128))
    try:
        paths = (*CHECKS, *(row['path'] for row in (json.loads(raw).get('checks', []) if raw else [])))
    except (ValueError, AttributeError, TypeError, KeyError) as e:
        raise NotReady(f'{CONFIG} が読めません（{type(e).__name__}）') from e
    rows = git(root, 'ls-tree', '-r', '-z', '--full-tree', commit).split(b'\0')
    return paths, [r for r in rows if r and snap.under_any(os.fsdecode(r.partition(b'\t')[2]), paths)]


def borrow_checks(root, tree, commit):
    """写しの「検査そのもの」を、`commit` の物に差し替える。索引も替える（ピンの段が、替えたピンと照らすため）。"""
    paths, rows = checks_of(root, commit)
    old = [p for p in snap.names(git(tree, 'ls-files', '-z')) if snap.under_any(p, paths)]
    for p in old:
        drop(tree / p)
    gone = [f'0 {"0" * len(commit)}\t'.encode() + os.fsencode(p) for p in old]
    git(tree, 'update-index', '-z', '--index-info', stdin=b''.join(r + b'\0' for r in (*gone, *rows)))
    git(tree, 'checkout-index', '-a', '-f', '-q')
    git(tree, 'update-index', '-q', '--refresh', ok=(0, 1))


def submodule_sources(roots, rel, name):
    """その submodule を手元で持っている場所の候補。"""
    out = [r / rel for r in roots if (r / rel / '.git').exists()]
    out += [d for d in {under(r, text(r, 'rev-parse', '--git-common-dir')).resolve() / 'modules' / name for r in roots}
            if (d / 'HEAD').is_file()]
    return out


def sub_mismatch(inner, sha):
    """取り込んだ submodule が、記録された版の中身そのものでない理由。合っていれば None。"""
    if not (inner / '.git').exists():
        return '取り込めていません'
    if text(inner, 'rev-parse', '-q', '--verify', 'HEAD', ok=(0, 1, 128)) != sha:
        return '記録された版が、取りに行った先にありません（submodule の側を push し忘れていないか）'
    if text(inner, 'status', '--porcelain', '--ignore-submodules=all', ok=(0, 128)):
        return '記録された版の中身が揃っていません'
    return None


def add_submodules(roots, dst, offline, missing, prefix=''):
    """記録された版の submodule を写しに入れる。手元に無い版だけ、取りに行く。"""
    for rel, sha in snap.gitlinks(dst).items():
        shown = prefix + rel
        name = rel
        if (dst / '.gitmodules').is_file():
            for row in text(dst, 'config', '-f', '.gitmodules', '--get-regexp', r'^submodule\..*\.path$', ok=(0, 1)).splitlines():
                key, _, path = row.partition(' ')
                if path == rel:
                    name = key[len('submodule.'):-len('.path')]
        srcs = submodule_sources(roots, rel, name)
        have = [s for s in srcs if subprocess.run(['git', '-C', str(s), 'cat-file', '-e', f'{sha}^{{commit}}'],
                                                  capture_output=True, env=snap.git_env()).returncode == 0]
        inner = dst / rel
        if have:
            make_repo(have[0], inner)
            git(inner, 'update-ref', '--no-deref', 'HEAD', sha)
            fill_commit(inner, sha)
        else:
            why = '手元に、記録された版がありません'
            if not offline:
                say(f'submodule {shown} を取りに行きます。')
                try:
                    git(dst, 'submodule', 'update', '--init', '--', rel)
                except SnapshotError as e:
                    why = f'取りに行けませんでした: {e}'
                    if (inner / '.git').exists():
                        why = f'取りに行きましたが、{sub_mismatch(inner, sha)}: {e}'
                else:
                    why = f'取りに行きましたが、{sub_mismatch(inner, sha)}'
            # **取りに行けたかではなく、記録された版が入ったかを見る**（クローンだけできて版が無いと、中身が空のまま残る）
            if offline or sub_mismatch(inner, sha):
                missing.append(f'submodule {shown}（{sha[:12]}）— {why}（直し方: git submodule update --init {shown}）')
                continue
        add_submodules([s for s in srcs if (s / '.git').exists()], inner, offline, missing, shown + '/')


# ── 依存と元データ ───────────────────────────────────────────────────

def clone_path(src, dst):
    """複製する。ディスクを使わない複製（APFS・reflink）が使えれば使う。**出来上がってから置く**（途中の物を残さない）。"""
    src = Path(os.path.realpath(src))
    part = dst.with_name(dst.name + PARTIAL)
    drop(part)
    dst.parent.mkdir(parents=True, exist_ok=True)
    try:
        for flag in (['-c'] if sys.platform == 'darwin' else ['--reflink=auto'] if os.name == 'posix' else [None]):
            cp = shutil.which('cp') if flag else None
            if cp and subprocess.run([cp, flag, '-Rp', str(src), str(part)], capture_output=True).returncode == 0:
                break
        else:
            drop(part)
            if src.is_dir():
                shutil.copytree(src, part, symlinks=True)
            else:
                shutil.copy2(src, part)
        os.replace(part, dst)
    finally:
        drop(part)


def drop(path):
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path, ignore_errors=True)
    elif os.path.lexists(path):
        path.unlink()


def filled(path):
    if path.is_dir():
        return any(path.iterdir())
    return path.is_file()


#: 中身とは数えないファイル
CLUTTER = {'.DS_Store', 'Thumbs.db', 'desktop.ini', '.gitkeep', '.keep'}
SECRET = re.compile(r'^(?:\.env(?:\..*)?|\.envrc|\.npmrc|\.netrc|\.pypirc|\.?credentials(?:\.json)?|id_(?:rsa|dsa|ecdsa|ed25519)|.*service[-_]?account.*\.json|.*firebase-adminsdk.*\.json|key(?:store)?\.properties|\.?secrets(?:\.(?:json|ya?ml|toml|properties))?|GoogleService-Info\.plist|settings\.local\.json|.*\.(?:pem|p8|p12|pfx|key|jks|keystore))$', re.I)
#: `credentials/` のような、ふつうの名前のフォルダの中で、写してよい物（コードのファイル）
CODE = {'.ts', '.tsx', '.js', '.jsx', '.mjs', '.cjs', '.py', '.dart', '.swift', '.kt', '.java', '.go', '.rb', '.php', '.rs', '.vue', '.svelte', '.css', '.scss', '.html'}
SAMPLE = re.compile(r'\.(?:example|sample|template|dist)(?:\.json)?$', re.I)


def is_secret(name):
    """鍵を入れるファイルの名前か（見本は除く）。"""
    return bool(SECRET.match(name)) and not SAMPLE.search(name)


def secret_path(rel):
    """鍵のファイルか、鍵を入れるフォルダの中か。

    隠しフォルダ（`.credentials/` など）の中は全部。**`credentials/` のような、ふつうの名前のフォルダの中は、
    コードのファイルのほかを全部**鍵とみなす（`src/credentials/index.ts` は検査に要るが、`credentials/prod.json` は写さない）。
    """
    *folders, name = Path(rel).parts
    return is_secret(name) or any(is_secret(f) and (f.startswith('.') or Path(name).suffix.lower() not in CODE) for f in folders)


def data_state(path):
    """元データの中身。`{相対パス: ハッシュ}`。鍵のファイルと、中身と数えない物は除く。"""
    return {k: v for k, v in snap.files_state(path).items()
            if k == '.' or not (Path(k).name in CLUTTER or secret_path(k))}


def only_keys(path):
    """鍵のファイルしか入っていないか（中身と数えない物は除く）。名前だけを見る。"""
    path = Path(path)
    if not path.is_dir():
        return is_secret(path.name)
    files = [(Path(base, f).relative_to(path)) for base, _, names in os.walk(path) for f in names if f not in CLUTTER]
    return bool(files) and all(secret_path(f) for f in files)


def drop_secrets(path):
    """写した元データの中の、鍵のファイルを消す。消した物の相対パスを返す。"""
    found = []
    for base, dirs, files in os.walk(path):
        rel = Path(base).relative_to(path)
        for name in [*(d for d in dirs if d.startswith('.') and is_secret(d)), *(f for f in files if secret_path(rel / f))]:
            drop(Path(base, name))
            found.append(Path(base, name).relative_to(path).as_posix())
        dirs[:] = [d for d in dirs if not (d.startswith('.') and is_secret(d))]
    return sorted(found)


def outside_links(top, home):
    """`top` の中の、`home`（写しの置き場）の外を指すリンク。書くと元のファイルが変わる（まだ無い所なら、できる）。"""
    home, out = os.path.realpath(home), []
    for base, dirs, files in os.walk(top):
        dirs[:] = [d for d in dirs if d != '.git']
        for name in [*dirs, *files]:
            p = os.path.join(base, name)
            if os.path.islink(p):
                to = os.path.realpath(p)
                if os.path.commonpath([to, home]) != home:
                    out.append((os.path.relpath(p, top), to))
    return sorted(out)


def workspace_folders(lock):
    """npm の lock にある、workspace の中の node_modules（lock のある場所からの相対パス）。"""
    try:
        keys = json.loads(lock.read_text(encoding='utf-8'))['packages']
    except (OSError, ValueError, KeyError, TypeError):
        return []
    return sorted({k.split('/node_modules/')[0] + '/node_modules' for k in keys
                   if not k.startswith('node_modules/') and '/node_modules/' in k})


def nested_mismatch(path, want):
    if not path.exists():
        return None if any(want.get(k) for k in ('optional', 'devOptional', 'peer')) else 'lock にある物が入っていません'
    try:
        have = json.loads((path / 'package.json').read_text(encoding='utf-8')).get('version')
    except (OSError, ValueError, AttributeError):
        return None                 # 版を書いていない物。在ることまでを見る
    return None if have in (None, want.get('version')) else '版が lock と違います'


def npm_mismatch(folder, lock):
    """入っている物が npm の lock と違うなら、その理由。合っていれば None。"""
    try:
        want = json.loads(lock.read_text(encoding='utf-8'))['packages']
        have = json.loads((folder / '.package-lock.json').read_text(encoding='utf-8'))['packages']
    except (OSError, ValueError, KeyError, TypeError):
        return '入っている物の一覧（.package-lock.json）か lock を読めません'
    for key in have:
        if key.startswith('node_modules/') and key not in want:
            return f'lock に無い物が入っています（{key[13:]}）'
    for key, w in want.items():
        if w.get('link') or not (key.startswith('node_modules/') or '/node_modules/' in key):
            continue
        if not key.startswith('node_modules/'):         # workspace の中。入っている物の一覧に載らない版の npm がある
            why = nested_mismatch(folder.parent / key, w)
            if why:
                return f'{why}（{key}）'
            continue
        h = have.get(key)
        if h is None:
            if any(w.get(k) for k in ('optional', 'devOptional', 'peer')):
                continue        # この機体では入らない物（別の OS 用 など）
            return f'lock にある物が入っていません（{key[13:]}）'
        if (h.get('version'), h.get('integrity')) != (w.get('version'), w.get('integrity')):
            return f'版が lock と違います（{key[13:]}）'
        if not (folder / key[13:]).exists():
            return f'一覧にある物の中身がありません（{key[13:]}）'
    return None


def dep_mismatch(folder, lock, own_lock):
    """`folder` の依存が、`lock`（対象の版）と合わない理由。`own_lock` は、その依存の隣にある lock。"""
    if not lock.is_file():
        return f'lock（{lock.name}）がありません'
    if not filled(folder):
        return 'ありません'
    if lock.name == 'package-lock.json':
        return npm_mismatch(folder, lock)
    try:
        return None if own_lock.read_bytes() == lock.read_bytes() else 'lock が違います'
    except OSError:
        return 'lock を読めません'


def inside_repo(tree, rel):
    """`rel` を持つリポジトリ（submodule の中なら submodule）と、その中のパス。"""
    for link in snap.gitlinks(tree):
        if rel.startswith(link + '/'):
            return inside_repo(tree / link, rel[len(link) + 1:])
    return tree, rel


def tracked(tree, rel):
    repo, inner = inside_repo(tree, rel)
    return bool(git(repo, 'ls-files', '-z', '--', f':(literal){inner}'))


def add_dependencies(rows, tree, roots, missing, record, offline=False, fresh=False, stop=lambda: False):
    for row in rows:
        rel, dst, lock = row['path'], tree / row['path'], tree / row['lock']
        if tracked(tree, rel):
            missing.append(f'依存 {rel} — git に入っています（{CONFIG} の dependencies から外してください）')
            continue
        why = dep_mismatch(dst, lock, lock)
        how = None if why else '在る物'
        if why and filled(dst):         # setup で、もう在るが合わない。人の作業中かもしれないので触らない
            missing.append(f'依存 {rel} — {why}（直し方: {row["install"]}）')
            continue
        extra = workspace_folders(lock) if lock.name == 'package-lock.json' else []
        near = []           # 手元の物が使えない理由
        if why and not fresh and lock.is_file():
            for root in roots:
                if root == tree:
                    continue
                odd = dep_mismatch(root / rel, lock, root / row['lock'])
                if odd:
                    near += [odd] if filled(root / rel) else []
                    continue
                clone_path(root / rel, dst)
                put_in = []
                for more in extra:
                    src = (root / row['lock']).parent / more
                    if filled(src) and not filled(lock.parent / more):
                        clone_path(src, lock.parent / more)
                        put_in.append(lock.parent / more)
                why = dep_mismatch(dst, lock, root / row['lock'])       # 複製の途中で入れ直されていないか
                if not why:
                    how = '手元から複製'
                    break
                for p in (dst, *put_in):
                    drop(p)
                near.append(why)
        if why == 'ありません' and near:
            why = f'手元の物は使えません: {near[0]}'
        if why and lock.is_file() and not offline and not stop():
            say(f'依存を入れます（{rel}）: {row["install"]}')
            r = subprocess.run([shutil.which('bash') or 'bash', '-c', row['install']], cwd=tree, env=snap.git_env(), stdout=2)
            why = dep_mismatch(dst, lock, lock)
            if r.returncode != 0:
                why = f'入れるコマンドが {r.returncode} で終わりました'
            how = '入れた'
        if why:
            missing.append(f'依存 {rel} — {why}（直し方: {row["install"]}）')
            continue
        say(f'依存 {rel}: {how}')
        record['dependencies'].append({'path': rel, 'lock': snap.file_digest(lock), 'how': how})


def add_data(rows, tree, roots, missing, record):
    for row in rows:
        rel, dst = row['path'], tree / row['path']
        how = f'（直し方: {row["how"]}）' if row.get('how') else ''
        if tracked(tree, rel):
            missing.append(f'元データ {rel} — git に入っている物があります（{CONFIG} の data には、git に入れない物だけを書いてください）')
            continue
        there = next((r / rel for r in (tree, *roots) if filled(r / rel)), None)
        if there and only_keys(os.path.realpath(there)):
            missing.append(f'元データ {rel} — 鍵のファイルしかありません。写しに鍵を残さないため、data には書けません（{CONFIG} の data から消してください。宣言しなくても止まりません）')
            continue
        if filled(dst) and not data_state(dst):         # setup で、人の作業ツリーに在る物。消さない
            missing.append(f'元データ {rel} — フォルダはありますが、中身が 0 件です{how}')
            continue
        if not filled(dst):
            src = next((r / rel for r in roots if r != tree and filled(r / rel) and data_state(os.path.realpath(r / rel))), None)
            if src is None:
                missing.append(f'元データ {rel} — 手元のどの作業ツリーにも、中身がありません{how}')
                continue
            drop(dst)
            for _ in range(3):
                clone_path(src, dst)
                keys = drop_secrets(dst)
                state = data_state(dst)
                if state == data_state(os.path.realpath(src)):
                    break
                drop(dst)
            else:
                missing.append(f'元データ {rel} — 写している間に動き続けています（書き込みが止まってから回してください）')
                continue
            record.setdefault('secrets_left_out', []).extend(f'{rel}/{k}' for k in keys)
            if keys:
                say(f'注意: 元データ {rel} の中の、鍵と読んだファイルは写していません（{len(keys)} 件。検査が読むなら、鍵と読まれない名前に変えてください）: {"、".join(keys[:5])}{" ほか" if len(keys) > 5 else ""}')
        else:
            state = data_state(dst)
        say(f'元データ {rel}: {len(state)} 件・ハッシュ {snap.digest_of(state)[:12]}')
        record['data'].append({'path': rel, 'files': len(state), 'digest': snap.digest_of(state)})


def undecided(root, config):
    """作業ツリーに在り、git が無視していて、写しに入らない物。(決まっていない物, 作り直せる物, 鍵のファイル)。中身は読まない。"""
    config = config or {}
    wanted = [r['path'].rstrip('/') for k in ('data', 'dependencies') for r in config.get(k, [])]
    waived = [r['path'].rstrip('/') for r in config.get('notNeeded', [])]
    open_, again, keys = [], [], []

    def look(rel):
        name, path = rel.rsplit('/', 1)[-1], Path(root, rel)
        if snap.under_any(rel, wanted) or snap.under_any(rel, waived) or any(fnmatch.fnmatchcase(rel, w) for w in waived) or name in CLUTTER:
            return
        if secret_path(rel):
            keys.append(rel)
        elif name in REGENERATED or name.endswith(REGENERATED_EXT) or any(fnmatch.fnmatchcase('/' + rel, '*/' + g) for g in GENERATED):
            again.append(rel)
        elif path.is_dir() and not path.is_symlink():
            if any(w.startswith(rel + '/') for w in (*wanted, *waived)):       # 中の一部だけが決まっている
                for p in sorted(path.iterdir()):
                    look(f'{rel}/{p.name}')
            elif any(f not in CLUTTER for _, _, files in os.walk(path) for f in files):
                (keys if only_keys(path) else open_).append(rel)
        else:
            open_.append(rel)
    rows = sorted(r.rstrip('/') for r in snap.names(git(root, 'ls-files', '-o', '-i', '--exclude-standard', '--directory', '-z')))
    for n, rel in enumerate(rows):
        # 無視している物しか入っていないフォルダは、中の物と両方が並ぶ。中の物のほうを見る
        if not any(r.startswith(rel + '/') for r in rows[n + 1:]):
            look(rel)
    return sorted(open_), sorted(again), sorted(keys)


def ask_undecided(open_):
    """決まっていない物の案内。貼って、片方を消せば宣言になる形で出す。"""
    def rows(extra):
        return ',\n'.join('       ' + json.dumps({'path': p, **extra}, ensure_ascii=False) for p in open_)
    return (f'作業ツリーに在るのに、写しに入らない物が {len(open_)} 件あります（git が無視していて、宣言もありません）: {"、".join(open_)}\n'
            f'    検査がこれを読むなら、写しでは見る物が減り、違反があっても通ってしまいます。次を {CONFIG} に写し、1つの物につき\n'
            '    片方の行だけを残してください（要る物は data、要らない物は notNeeded に理由を書く）。\n'
            f'     "data": [\n{rows({})}\n     ],\n     "notNeeded": [\n{rows({"why": ""})}\n     ]')


def lock_hint(locks):
    """宣言に無い lock の案内。無ければ None。"""
    if not locks:
        return None
    install = {'package-lock.json': 'npm ci', 'pnpm-lock.yaml': 'pnpm install --frozen-lockfile', 'yarn.lock': 'yarn install --frozen-lockfile', 'pubspec.lock': 'flutter pub get'}
    rows = []
    for lock in locks:
        at, _, name = lock.rpartition('/')
        how = install.get(name, '（入れるコマンド）')
        folder = {'pubspec.lock': '.dart_tool', 'Podfile.lock': 'Pods'}.get(name, 'node_modules')
        rows.append('       ' + json.dumps({'path': f'{at}/{folder}' if at else folder, 'lock': lock, 'install': f'cd {at} && {how}' if at else how}, ensure_ascii=False))
    return (f'**依存を用意していない lock があります: {"、".join(locks)}。**「依存がありません」で落ちた段は、作業ツリーで入れ直しても直りません\n'
            f'（検査は写しで回し、写しには宣言した依存だけが入ります）。{CONFIG} に書いてください:\n     "dependencies": [\n' + ',\n'.join(rows) + '\n     ]')


def undeclared_locks(tree, config):
    known = {r['lock'] for r in (config or {}).get('dependencies', [])}
    return [p for p in snap.names(git(tree, 'ls-files', '-z')) if LOCKS.search(p) and p not in known]


def note_config(tree, config):
    locks = undeclared_locks(tree, config)
    if config is None:
        say(f'注意: 用意する物の宣言（{CONFIG}）がありません。submodule だけを用意します。')
    if locks:
        say(f'注意: 宣言に無い lock があります（依存を用意していません）: {"、".join(locks)}')


# ── 入口 ─────────────────────────────────────────────────────────────

def prepare(root, folder, commit, offline=False, fresh=False, stop=lambda: False, checks=None):
    """写しを `folder` の中に作る。(写しの場所, 中身, 記録) を返す。`commit` が None なら、いまの作業ツリー。"""
    tree = folder / root.name
    missing, left_out = [], []
    roots = worktrees(root)
    if commit is None:
        load_config(root / CONFIG)      # 書き間違いは、写す前に言う
    make_repo(root, tree)
    if commit is None:
        head = text(root, 'rev-parse', 'HEAD')
        for rel, s in snap.tree_state(root)['submodules'].items():
            if s['commit'] and (s['commit'] != s['pin'] or snap.is_dirty(s)):
                missing.append(f'submodule {rel} — 記録された版と違うか、中が書き換えられています'
                               '（写しには記録された版が入るので、そのままでは違う物を検査します。戻すか、ピンを git add してください）')
        set_head(root, tree, head)
        left_out += fill_worktree(root, tree)
    else:
        set_head(root, tree, commit)
        fill_commit(tree, commit)
        if checks and checks != commit:
            borrow_checks(root, tree, checks)
            say(f'検査そのもの（ハーネスのピン・verify.sh など）は、{checks[:12]} の物に差し替えました。')
    add_submodules(roots, tree, offline, missing)
    config = load_config(tree / CONFIG)
    if config is None and commit is not None and (root / CONFIG).is_file():
        say(f'この版には {CONFIG} がないので、いまの作業ツリーの宣言を使います。')
        config = load_config(root / CONFIG)
    if checks and checks != commit and config is not None:
        # 前の版の宣言に、今回の版で足した元データが無いと、前の版だけ見る物が減り、前からの違反が「今回の分」に見える
        raw = git(root, 'show', f'{checks}:{CONFIG}', ok=(0, 128))
        have = {r['path'] for r in config['data']}
        config['data'] += [r for r in (json.loads(raw).get('data', []) if raw else []) if r['path'] not in have and not tracked(tree, r['path'])]
    note_config(tree, config)
    record = {'dependencies': [], 'data': [], 'beside': {}, 'secrets_left_out': left_out, 'undeclared_locks': undeclared_locks(tree, config)}
    if config:
        for row in config['beside']:
            name = Path(row['path']).name
            src = next((r.parent / name for r in roots if (r.parent / name / '.git').exists()), None)
            if src is None or name == root.name:
                missing.append(f'隣のリポジトリ {row["path"]} — 手元にありません'
                               + (f'（直し方: {row["how"]}）' if row.get('how') else ''))
                continue
            head = text(src, 'rev-parse', 'HEAD')
            make_repo(src, folder / name)
            set_head(src, folder / name, head)
            if commit is None:
                left_out += [f'{name}/{k}' for k in fill_worktree(src, folder / name)]
            else:
                fill_commit(folder / name, head)
                if snap.is_dirty(snap.tree_state(src)):
                    say(f'注意: 隣の {name} に未コミットの変更があります。写しには入っていません。')
            add_submodules(worktrees(src), folder / name, offline, missing, name + '/')
            record['beside'][name] = snap.label(snap.tree_state(folder / name))
        add_dependencies(config['dependencies'], tree, roots, missing, record, offline, fresh, stop)
        add_data(config['data'], tree, roots, missing, record)
    if not checks or checks == commit:          # 前の版（比べる基準）では聞かない。今回の版で、もう聞いている
        open_, again, keys = undecided(root, config)
        again = [p for p in again if not filled(tree / p)]          # workspace の依存のように、もう写してある物
        outputs = [p for p in again if Path(p).name in OUTPUTS]
        kinds = Counter(('*' + Path(p).suffix) if Path(p).suffix in REGENERATED_EXT else Path(p).name for p in again if p not in outputs)
        for what, rows, n in (('組み立ての出力とみなして、写していません。検査が読むなら data に書いてください', outputs, len(outputs)),
                              ('鍵のファイルなので、写していません（中は読んでいません）。検査が読む元データなら、鍵と読まれない名前に変えてから data に書いてください', keys, len(keys)),
                              ('キャッシュ・依存・道具が自動で作る物は、写していません', [f'{k} {c}' for k, c in sorted(kinds.items())], sum(kinds.values()))):
            if rows:
                say(f'注意: git が無視している物のうち、{what}（{n} 件）: {"、".join(rows)}')
        if open_:
            missing.append(ask_undecided(open_))
    deps = tuple(r['path'] + '/' for r in (config or {}).get('dependencies', []))
    for rel, to in outside_links(folder, folder):
        inner = rel.split(os.sep, 1)[-1].replace(os.sep, '/')
        ours = any(os.path.commonpath([to, str(r)]) == str(r) for r in roots)
        if not ours and not os.path.lexists(to):
            continue
        if inner.startswith(deps) and not ours:         # 依存の中の、機体に入れた物を指すリンク（python の本体など）
            say(f'注意: 依存の中に、写しの外を指すリンクがあります: {inner} → {to}')
        else:
            missing.append(f'リンク {inner} — 写しの外（{to}）を指しています。写しで書くと、元のファイルが変わります'
                           '（直し方: 相対パスのリンクにするか、実物を置く）')
    if missing:
        raise NotReady('\n'.join(['写しに要る物が足りません:', *(f'  - {m}' for m in missing)]))
    # 対象の控えは、用意が全部済んでから取る（入れるコマンドが git の中のファイルを変えたら、それも対象の一部）
    state = snap.tree_state(tree)
    return tree, state, {
        'schema': 1, 'tool': 'verify_copy', 'mode': 'worktree' if commit is None else 'commit',
        'commit': state['commit'], 'uncommitted': state['uncommitted'], 'label': snap.label(state),
        'digest': state['digest'], 'submodules': {k: v['commit'] for k, v in state['submodules'].items()}, **record}


def not_ready(e):
    print(f'未実施（準備不足）: {e}\n  **これは検査の失敗ではありません。段は1つも回していません。**', file=sys.stderr)
    return 2


def run(root, commit, worktree, command, out=None, keep=False, offline=False, fresh=False, results=None, checks=None):
    root = Path(text(root, 'rev-parse', '--show-toplevel')).resolve()
    sha = None
    if not worktree:
        sha = text(root, 'rev-parse', '-q', '--verify', '--end-of-options', f'{commit}^{{commit}}', ok=(0, 1, 128))
        if not sha:
            return not_ready(f'指定した版がありません: {commit}')
    parent = Path(tempfile.gettempdir()).resolve()
    stage_env.reap(parent)                  # 強制終了で残った写しを回収する
    folder = Path(tempfile.mkdtemp(prefix='harness_copy.', dir=parent))
    try:
        stage_env.write_mark(folder, kind='copy')
        with stage_run._Stop() as stop:
            code = _run_in(root, folder, sha, command, out, offline, fresh, stop, results, checks)
            sig = stop.signum
    except NotReady as e:
        return not_ready(e)
    except AfterRun as e:
        print(f'確かめられませんでした: 段を回したあとで、写しの中身を読めませんでした（{e}）。何を検査したか言えません。', file=sys.stderr)
        return 2
    finally:
        if keep:
            say(f'写しを残しました: {folder / root.name}')
            (folder / stage_env.OWNER_FILE).unlink(missing_ok=True)     # 次の回に回収されないように
        elif not stage_env.remove_folder(folder):
            print(f'注意: 写しを消しきれませんでした（{folder}）。次の回の始めに、また試します。', file=sys.stderr)
    if sig is not None and os.name != 'nt' and sig == stage_run.signal.SIGINT:
        stage_run._die_by(sig)
    return code


def _run_in(root, folder, sha, command, out, offline, fresh, stop, keep_results=None, checks=None):
    say('=== 検査する写しの用意 ===')
    tree, before, record = prepare(root, folder, sha, offline, fresh, stop, checks)
    if sha is not None:
        left = len(snap.tree_state(root)['uncommitted'])
        if left:
            say(f'注意: 作業ツリーに未コミットの変更が {left} 件あります。**この検査には入っていません。**')
            new = snap.names(git(root, 'ls-files', '-o', '--exclude-standard', '--directory', '--no-empty-directory', '-z'))
            if new:
                say(f'    そのうち、git に足していない物: {"、".join(new)}（検査が読む物なら、足してから回してください）')
    say(f'検査の対象: {record["label"]}（commit {record["commit"]}'
        + (f' と未コミットの {len(record["uncommitted"])} 件' if record['uncommitted'] else '') + '）')
    say(f'対象のハッシュ: {record["digest"]}\n')
    env = {k: v for k, v in other_repo().items() if k not in OUTER_ENV and not re.match(r'HARNESS_CONFIG\d', k)}
    # `npm run` から呼ぶと、元の node_modules/.bin が PATH の先頭にある。同じ場所の、写しの側に読み替える
    env['PATH'] = os.pathsep.join(str(tree / Path(p).relative_to(root)) if p and Path(p).is_relative_to(root) else p
                                  for p in env.get('PATH', '').split(os.pathsep))
    env[stage_run.DEPTH_ENV] = str(stage_run.stage_depth() + 1)     # 中の段が、外側に強制終了される前に片づけ終えるように
    env[SOURCE_ENV] = str(root)         # 作業ツリーごとの記録（直接読み取りの依頼）を、読むだけで引き継ぐため
    results = folder / 'results.jsonl'
    env['HARNESS_RESULT_FILE'] = str(results)
    code, stopped = 2, stop()
    if not stopped:
        try:
            proc = stage_run._start(command, env, cwd=tree)
        except OSError as e:
            raise NotReady(f'コマンドを始められません: {command[0]}（{type(e).__name__}）') from e
        stage_env.add_worker(folder, proc.pid)
        while True:
            try:
                code = proc.wait(timeout=stage_run.POLL)
                break
            except subprocess.TimeoutExpired:
                if stop():
                    stage_run._kill_tree(proc)
                    code, stopped = 2, True
                    break
        stage_run._sweep_group(proc)
    if stopped:
        print(f'中断: 止める合図（{stop.why()}）を受けたので、写しでの検査を止めました（確かめられなかった）。', file=sys.stderr)
    elif code < 0:
        code = 128 - code
    try:
        changed = snap.differences(before, snap.tree_state(tree))
    except SnapshotError as e:
        raise AfterRun(str(e)) from e
    record.update(command=command, exit_code=code, interrupted=stopped, changed_by_command=changed)
    lack = len(record['secrets_left_out'])
    say(f'\n検査した対象: {record["label"]}' + (f'（鍵とみなして写していないファイル {lack} 件を除く）' if lack else '') + f' ／ 終了コード {code}')
    if changed:
        say(f'  検査が、写しの中のファイルを変えています（{len(changed)} 件。元の作業ツリーは変わっていません）: '
            + '、'.join(changed[:5]))
    hint = lock_hint(record['undeclared_locks']) if code and not stopped else None
    if hint and checks is None:
        say(hint)
    if keep_results and results.is_file():
        try:
            shutil.copyfile(results, keep_results)
        except OSError as e:
            print(f'注意: 段の結果の控えを書けませんでした（{keep_results}）: {type(e).__name__}', file=sys.stderr)
    if out:
        try:
            record['stages'] = stage_run.read_results(results) if results.is_file() else []
            out.write_text(json.dumps(record, ensure_ascii=False, indent=1) + '\n', encoding='utf-8', newline='\n')
        except (OSError, ValueError) as e:
            print(f'記録を書けませんでした（{out}）: {type(e).__name__}。**何を検査したか残せないので、2 にします。**', file=sys.stderr)
            return code or 2
        if checks is None:          # 比べる道具（stage_compare.py）は、自分の置き場に移して、そちらを出す
            say(f'  記録: {out}')
    return code


def setup(root, offline=False):
    """この作業ツリーに足りない物だけを用意する。**在る物は触らない。**"""
    root = Path(text(root, 'rev-parse', '--show-toplevel')).resolve()
    missing, record = [], {'dependencies': [], 'data': []}
    for rel, sha in snap.gitlinks(root).items():
        if not (root / rel / '.git').exists():
            why = '取り込まれていません'
            if not offline:
                say(f'submodule {rel} を取り込みます。')
                try:
                    git(root, 'submodule', 'update', '--init', '--recursive', '--', rel)
                except SnapshotError as e:
                    why = str(e)
            if not (root / rel / '.git').exists():
                missing.append(f'submodule {rel} — {why}（直し方: git submodule update --init {rel}）')
                continue
        if text(root / rel, 'rev-parse', 'HEAD', ok=(0, 128)) != sha:
            missing.append(f'submodule {rel} — 記録された版と違います（直し方: git submodule update {rel}。'
                           'ピンを上げている途中なら git add）')
        else:
            say(f'submodule {rel}: 在ります')
    try:
        config = load_config(root / CONFIG)
        note_config(root, config)
        if config:
            roots = worktrees(root)
            add_dependencies(config['dependencies'], root, roots, missing, record, offline)
            add_data(config['data'], root, roots, missing, record)
            for row in config['beside']:
                if not (root / row['path'] / '.git').exists():
                    missing.append(f'隣のリポジトリ {row["path"]} — ありません'
                                   + (f'（直し方: {row["how"]}）' if row.get('how') else ''))
    except NotReady as e:
        missing.append(str(e))
    if missing:
        print('準備不足: 次が足りません。', file=sys.stderr)
        for m in missing:
            print(f'  - {m}', file=sys.stderr)
        return 2
    say('準備が揃いました。')
    return 0


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if '--self-test' in argv[:1]:
        return self_test()
    command = None
    if '--' in argv:
        i = argv.index('--')
        argv, command = argv[:i], argv[i + 1:]
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest='cmd')
    s = sub.add_parser('setup')
    r = sub.add_parser('run')
    which = r.add_mutually_exclusive_group()
    which.add_argument('--commit', default='HEAD')
    which.add_argument('--worktree', action='store_true')
    r.add_argument('--out', type=Path, help='記録を書くファイル')
    r.add_argument('--results', type=Path, help='段ごとの結果の控え（1段1行の JSON）を写すファイル')
    r.add_argument('--keep', action='store_true', help='写しを消さずに残す')
    r.add_argument('--fresh', action='store_true', help='依存を手元から複製せず、必ず入れ直す')
    for p in (s, r):
        p.add_argument('--root', default='.')
        p.add_argument('--offline', action='store_true', help='取りに行かない・入れない（手元の物だけ）')
    args = ap.parse_args(argv)
    try:
        if args.cmd == 'setup':
            return setup(args.root, args.offline)
        if args.cmd == 'run':
            return run(args.root, args.commit, args.worktree, command or ['bash', 'design/verify.sh'],
                       args.out.absolute() if args.out else None, args.keep, args.offline, args.fresh,
                       args.results.absolute() if args.results else None)
    except (SnapshotError, NotReady, OSError) as e:
        return not_ready(e)
    ap.print_help()
    return 2


# ── 自己検査 ─────────────────────────────────────────────────────────

def self_test():
    import contextlib
    import io
    import signal
    from _gitenv import isolate
    isolate()
    bad = []
    outer = {k: os.environ.pop(k) for k in (*OUTER_ENV, stage_run.DEPTH_ENV) if k in os.environ}
    old_tmp = os.environ.get('TMPDIR')

    def check(cond, msg):
        if not cond:
            bad.append(msg)
            print(f'self-test NG: {msg}', flush=True)       # 途中で例外になっても、ここまでの失敗が見えるように

    def g(*a, cwd):
        subprocess.run(['git', '-c', 'user.email=t@t', '-c', 'user.name=t', '-c', 'commit.gpgsign=false',
                        '-c', 'protocol.file.allow=always', *a], cwd=cwd, check=True, capture_output=True)

    def put(path, body):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body if isinstance(body, str) else json.dumps(body, ensure_ascii=False), encoding='utf-8', newline='\n')

    with tempfile.TemporaryDirectory() as td:
        base = Path(td).resolve()
        spot = base / 'tmp'         # 写しの置き場は、この試験だけの物にする（本物の置き場を回収しない）
        spot.mkdir()
        os.environ['TMPDIR'] = tempfile.tempdir = str(spot)
        prj, up, beside, log = base / 'prj', base / 'up', base / 'registry', base / 'rec.json'
        for d in (prj, up, beside):
            d.mkdir()
            g('init', '-q', '-b', 'main', cwd=d)
        put(up / 'tool.txt', 'v1\n')
        g('add', '-A', cwd=up)
        g('commit', '-qm', '1', cwd=up)
        put(beside / 'r.txt', 'r1\n')
        g('add', '-A', cwd=beside)
        g('commit', '-qm', '1', cwd=beside)
        g('submodule', 'add', '-q', str(up), 'design/harness', cwd=prj)

        def lock(v):
            return {'packages': {'': {}, 'node_modules/a': {'version': v, 'integrity': f'h{v}'},
                                 'node_modules/mac': {'version': '1', 'optional': True}}}

        def install(tree, v, seen=None):
            put(tree / 'web/node_modules/.package-lock.json', {'packages': {
                'node_modules/a': {'version': v, 'integrity': f'h{v}'}}} if seen is None else seen)
            put(tree / 'web/node_modules/a/i.txt', f'{v}\n')
        # 入れるコマンドの代わり（lock の版を読んで置く）
        put(prj / 'install.py', '''import json, os
v = json.load(open("web/package-lock.json"))["packages"]["node_modules/a"]["version"]
os.makedirs("web/node_modules/a", exist_ok=True)
json.dump({"packages": {"node_modules/a": {"version": v, "integrity": "h" + v}}}, open("web/node_modules/.package-lock.json", "w"))
open("web/node_modules/a/i.txt", "w").write(v + " installed\\n")
''')
        config = {'dependencies': [{'path': 'web/node_modules', 'lock': 'web/package-lock.json',
                                    'install': f'"{sys.executable}" install.py'}],
                  'data': [{'path': 'raw', 'how': '担当からもらう'}], 'beside': [{'path': '../registry'}]}
        put(prj / CONFIG, config)
        put(prj / 'web/package-lock.json', lock('1'))
        put(prj / '.gitignore', 'node_modules/\nraw/\nout/\n')
        put(prj / 'page.txt', 'old\n')
        put(prj / 'gone.txt', 'x\n')
        g('add', '-A', cwd=prj)
        g('commit', '-qm', '1', cwd=prj)
        first = text(prj, 'rev-parse', 'HEAD')
        install(prj, '1')
        put(prj / 'raw/d.txt', 'd1\n')
        put(prj / 'out/built.txt', 'before\n')

        def call(*argv, quiet=True):
            o = io.StringIO()
            with contextlib.redirect_stdout(o), contextlib.redirect_stderr(o):
                rc = main([str(a) for a in argv])
            return rc, o.getvalue()

        def sh(script, *opts, root=prj):
            log.unlink(missing_ok=True)
            rc, out = call('run', '--root', root, '--out', log, *opts, '--', 'bash', '-c', script)
            rec = json.loads(log.read_text(encoding='utf-8')) if log.is_file() else {}
            return rc, out, rec
        see = base / 'see.txt'
        see.write_text('', encoding='utf-8')
        dump = (f'{{ cat page.txt design/harness/tool.txt web/node_modules/a/i.txt raw/d.txt ../registry/r.txt; '
                f'ls new.txt gone.txt out; git status --porcelain; git symbolic-ref HEAD; pwd; }} > "{see}" 2>/dev/null')

        def whole():
            return snap.files_state(prj), snap.files_state(beside)

        # 版の写し: 依存・元データ・submodule・隣のリポジトリが揃い、元は1バイトも変わらない
        was = whole()
        rc, out, rec = sh(dump + '; exit 0')
        got = see.read_text(encoding='utf-8').splitlines() if see.is_file() else []
        check(rc == 0 and got[:5] == ['old', 'v1', '1', 'd1', 'r1'] and 'refs/heads/main' in got, f'写しの中身が違う: {rc} {got} {out}')
        check('gone.txt' in got and 'out' not in got and not [x for x in got if x.startswith(('??', ' M', ' D'))],
              f'版の写しに、余計な物か足りない物がある: {got}')
        check(rec.get('commit') == first and first in out and rec.get('exit_code') == 0 and rec['data'][0]['digest']
              and rec['dependencies'][0]['how'] == '手元から複製' and rec['submodules']['design/harness'], f'記録が足りない: {rec}')
        check(whole() == was, '元のリポジトリが変わっている')
        check(not list(spot.iterdir()), f'写しが残っている: {list(spot.iterdir())}')
        rc, out, _ = sh(f'echo "$HARNESS_COPY_OF" > "{see}"')
        check(rc == 0 and see.read_text(encoding='utf-8').strip() == str(prj.resolve()), f'写しの中の検査に、元の作業ツリーの場所を教えていない: {out}')
        # 終了コードはそのまま
        for want, script in ((1, 'exit 1'), (2, 'exit 2'), (7, 'exit 7'), (137, 'kill -9 $$')):
            rc, out, rec = sh(script)
            check(rc == want and rec.get('exit_code') == want, f'終了コードが変わる: {want} → {rc} {out[-300:]}')

        # 未コミットの分: --commit には入らず、そう言う。--worktree には入り、git status も同じ
        put(prj / 'page.txt', 'new\n')
        put(prj / 'new.txt', 'n\n')
        (prj / 'gone.txt').unlink()
        rc, out, _ = sh(dump)
        check(see.read_text(encoding='utf-8').startswith('old\n') and '未コミットの変更が 3 件' in out and '足していない物: new.txt（' in out, f'未コミットの分の扱いが違う: {out}')
        was = whole()
        rc, out, rec = sh(dump, '--worktree')
        got = see.read_text(encoding='utf-8')
        check(got.startswith('new\n') and 'new.txt\n' in got and ' M page.txt' in got and '?? new.txt' in got
              and ' D gone.txt' in got, f'いまの中身の写しが違う: {got} {out}')
        check(rec.get('uncommitted', {}).keys() == {'page.txt', 'new.txt', 'gone.txt'} and '+' in rec.get('label', ''), f'未コミットの記録が違う: {rec}')
        check(whole() == was, '--worktree で元のリポジトリが変わっている')

        # 走っている間に元を直し、出力を組み直しても、2本とも単独と同じ結果になる
        def spawn(n, *opts):
            script = (f'touch "{base}/on{n}"; while [ ! -e "{base}/go" ]; do sleep 0.05; done; '
                      f'cat page.txt raw/d.txt web/node_modules/a/i.txt > "{base}/got{n}"; ls out new.txt 2>/dev/null >> "{base}/got{n}"; exit 0')
            return subprocess.Popen([sys.executable, __file__, 'run', '--root', str(prj), *opts, '--', 'bash', '-c', script],
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        pair = [spawn(1, '--commit', first), spawn(2, '--worktree')]
        check(stage_env.until(lambda: all((base / f'on{n}').exists() for n in (1, 2)), 60), '2本の写しが動き出さない')
        put(prj / 'page.txt', 'moved\n')
        put(prj / 'raw/d.txt', 'd2\n')
        put(prj / 'out/built.txt', 'after\n')
        shutil.rmtree(prj / 'web/node_modules')
        put(base / 'go', '')
        codes = [p.wait(60) for p in pair]
        for p in pair:
            p.stdout.close()
        check(codes == [0, 0] and (base / 'got1').read_text(encoding='utf-8') == 'old\nd1\n1\n'
              and (base / 'got2').read_text(encoding='utf-8') == 'new\nd1\n1\nnew.txt\n', '走っている間の変更が、写しの検査に入った')
        put(prj / 'raw/d.txt', 'd1\n')

        # 依存: 手元に無ければ入れる。lock と合わない物は使わない。--offline なら名前つきで止まる
        rc, out, rec = sh(dump)
        check(rc == 0 and '1 installed' in see.read_text(encoding='utf-8') and rec.get('dependencies') and rec['dependencies'][0]['how'] == '入れた', f'依存を入れていない: {out}')
        for label, v, seen in (('版が違う', '0', None), ('中身の一覧が無い', '1', {}),
                               ('lock に無い物', '1', {'packages': {'node_modules/a': {'version': '1', 'integrity': 'h1'},
                                                              'node_modules/z': {}}})):
            install(prj, v, seen)
            rc, out, _ = sh('exit 0', '--offline')
            check(rc == 2 and '依存 web/node_modules' in out and 'install.py' in out and '段は1つも回していません' in out,
                  f'合わない依存（{label}）で止まらない: {rc} {out}')
        install(prj, '1')
        rc, _, rec = sh('exit 0', '--fresh')
        check(rc == 0 and rec.get('dependencies') and rec['dependencies'][0]['how'] == '入れた', '--fresh で入れ直していない')

        # 元データ・隣のリポジトリが無ければ、名前と直し方を並べて止まる
        (prj / 'raw').rename(base / 'raw')
        beside.rename(base / 'away')
        rc, out, rec = sh('exit 0')
        check(rc == 2 and '元データ raw' in out and '担当からもらう' in out and '../registry' in out and not rec,
              f'足りない物を並べて止まらない: {rc} {out}')
        (base / 'away').rename(beside)

        # 中身が 0 件の元データは、無いのと同じ
        for name in ('empty/', '.DS_Store', '.env.local'):
            shutil.rmtree(prj / 'raw', ignore_errors=True)
            (prj / 'raw' / name).mkdir(parents=True) if name.endswith('/') else put(prj / 'raw' / name, 'x\n')
            rc, out, rec = sh('exit 0')
            check(rc == 2 and '元データ raw' in out and not rec, f'中身の無い元データ（{name}）で進んだ: {rc} {out}')
            rc, out = call('setup', '--root', prj)
            check(rc == 2 and (prj / 'raw' / name).exists(), f'setup が、在る物（{name}）を消したか、揃ったと言った: {out}')
        shutil.rmtree(prj / 'raw')
        # 元データの中の鍵は写さず、名前を言う。見本は写す
        for name in ('d.txt', '.env.local', 'sub/id_rsa', 'sub/.env.example', 'sub/k.txt', 'sub/AuthKey_A.p8', 'sub/server.key',
                     'sub/Service-Account-prod.json', 'sub/.credentials/a.txt', 'credentials/a.ts', 'sub/service-account.example.json',
                     'credentials/prod.json', 'credentials/in/token', 'sub/gcp-service-account-prod.json', 'sub/app-firebase-adminsdk-x1.json'):
            put(prj / 'raw' / name, 'x\n')
        rc, out, rec = sh(f'cd raw && find . -type f | sort > "{see}"')
        check(rc == 0 and see.read_text(encoding='utf-8').split() == ['./credentials/a.ts', './d.txt', './sub/.env.example', './sub/k.txt', './sub/service-account.example.json']
              and '.env.local' in out and rec['data'][0]['files'] == 5 and '写していないファイル 10 件を除く' in out
              and {'raw/sub/id_rsa', 'raw/sub/AuthKey_A.p8', 'raw/sub/.credentials', 'raw/credentials/prod.json', 'raw/credentials/in/token', 'raw/sub/gcp-service-account-prod.json',
                   'raw/sub/app-firebase-adminsdk-x1.json'} <= set(rec['secrets_left_out']), f'元データの鍵が写った: {out}')
        put(prj / '.env.mine', 'x\n')
        put(prj / 'src/credentials/index.ts', 'x\n')
        put(prj / 'src/credentials/prod.json', 'x\n')
        rc, out, _ = sh('[ ! -e .env.mine ] && [ -f src/credentials/index.ts ] && [ ! -e src/credentials/prod.json ]', '--worktree')
        check(rc == 0 and '.env.mine' in out and 'src/credentials/prod.json' in out and '（2 件）' in out and '件を除く' in out, f'git に入っていない鍵が写ったか、鍵でないフォルダが抜けた: {out}')
        (prj / '.env.mine').unlink()
        shutil.rmtree(prj / 'src/credentials')
        # 写しの外を指すリンク: 元データ・git・依存の中。元のファイルに書けてしまうので、回さない
        put(base / 'far.txt', 'far\n')
        for where, to in (('raw/link.txt', base / 'far.txt'), ('raw/new.txt', prj / 'none.txt'), ('web/node_modules/a/link.txt', prj / 'page.txt')):
            os.symlink(to, prj / where)
            rc, out, _ = sh(f'echo W >> {where}')
            check(rc == 2 and 'リンク ' + where in out, f'外を指すリンク（{where}）のまま回した: {rc} {out}')
            (prj / where).unlink()
        os.symlink(prj / 'page.txt', prj / 'abs.txt')
        rc, out, _ = sh('echo W >> abs.txt', '--worktree')
        check(rc == 2 and 'リンク abs.txt' in out and 'W' not in (prj / 'page.txt').read_text(encoding='utf-8'), f'元を指すリンクから書けた: {rc} {out}')
        (prj / 'abs.txt').unlink()
        os.symlink(base / 'far.txt', prj / 'web/node_modules/a/tool')
        os.symlink('i.txt', prj / 'web/node_modules/a/near')
        rc, out, _ = sh('cat web/node_modules/a/near')
        check(rc == 0 and '写しの外を指すリンクがあります' in out, f'依存の中のリンクの扱いが違う: {rc} {out}')
        for name in ('tool', 'near'):
            (prj / 'web/node_modules/a' / name).unlink()
        shutil.rmtree(prj / 'raw')
        put(prj / 'raw/d.txt', 'd1\n')
        # 外側の検査の値は渡さない。PATH の中の元の場所は、写しの側に読み替える
        old_path = os.environ['PATH']
        os.environ.update({k: 'outer' for k in OUTER_ENV}, HARNESS_CONFIG2='outer',
                          PATH=os.pathsep.join([str(prj / 'web/node_modules/.bin'), old_path]))
        rc, out, _ = sh(f'env > "{see}"')
        for k in (*OUTER_ENV, 'HARNESS_CONFIG2'):
            del os.environ[k]
        os.environ['PATH'] = old_path
        got = see.read_text(encoding='utf-8')
        check(rc == 0 and '=outer' not in got and str(prj / 'web') not in got and '/prj/web/node_modules/.bin' in got, f'外側の値か、元の PATH を渡した: {got}')
        # 段のあとで写しを読めなくなったら 2。「段は回していない」とは言わない
        rc, out, _ = sh('rm -rf .git; exit 0')
        check(rc == 2 and '段を回したあとで' in out and '1つも回していません' not in out, f'回したあとの失敗の言い方が違う: {rc} {out}')
        # 写している間に動いたら取り直す（1回だけ動く・動き続ける）
        real_text, real_clone = text, clone_path

        def moving(times, path):
            left = [times]

            def bump():
                if left[0]:
                    left[0] -= 1
                    path.write_text(f'move {left[0]}\n', encoding='utf-8')
            return bump
        for times, want in ((1, 0), (99, 2)):
            bump = moving(times, prj / 'page.txt')

            def slow_text(root, *args, **kw):
                got = real_text(root, *args, **kw)
                if args[0] == 'write-tree':
                    bump()
                return got
            globals()['text'] = slow_text
            rc, out, _ = sh(f'cat page.txt > "{see}"', '--worktree')
            globals()['text'] = real_text
            check(rc == want and (rc or see.read_text(encoding='utf-8') == 'move 0\n'), f'動いている作業ツリーの写し（{times} 回）: {rc} {out}')
            bump = moving(times, prj / 'raw/d.txt')

            def slow_clone(src, dst):
                real_clone(src, dst)
                if Path(dst).name == 'raw':
                    bump()
            globals()['clone_path'] = slow_clone
            rc, out, _ = sh(f'cat raw/d.txt > "{see}"')
            globals()['clone_path'] = real_clone
            check(rc == want and (rc or see.read_text(encoding='utf-8') == 'move 0\n'), f'動いている元データの写し（{times} 回）: {rc} {out}')
        put(prj / 'page.txt', 'moved\n')
        shutil.rmtree(prj / 'raw')

        # npm の workspaces: 中の node_modules も写し、足りなければ言う
        ws = base / 'ws'
        ws.mkdir()
        g('init', '-q', '-b', 'main', cwd=ws)
        put(ws / 'package-lock.json', {'packages': {'': {}, 'node_modules/w': {'link': True, 'resolved': 'packages/w'}, 'packages/w': {'version': '1'},
                                                    'packages/w/node_modules/a': {'version': '2'}}})
        put(ws / CONFIG, {'dependencies': [{'path': 'node_modules', 'lock': 'package-lock.json', 'install': 'exit 3'}]})
        put(ws / '.gitignore', 'node_modules/\n')
        g('add', '-A', cwd=ws)
        g('commit', '-qm', '1', cwd=ws)
        put(ws / 'node_modules/.package-lock.json', {'packages': {}})
        rc, out, _ = sh('exit 0', root=ws)
        check(rc == 2 and '依存 node_modules' in out, f'workspace の中の依存が無いのに進んだ: {rc} {out}')
        put(ws / 'packages/w/node_modules/a/package.json', {'version': '1'})
        rc, out, _ = sh('exit 0', '--offline', root=ws)
        check(rc == 2 and '版が lock と違います（packages/w/node_modules/a）' in out, f'手元の物が使えない理由を言わない: {rc} {out}')
        put(ws / 'packages/w/node_modules/a/package.json', {'version': '2'})
        rc, out, _ = sh('[ -f packages/w/node_modules/a/package.json ]', root=ws)
        check(rc == 0, f'workspace の中の依存が写らない: {rc} {out}')

        # 新しい作業ツリー: setup が submodule・依存・元データを、ほかの作業ツリーから揃える
        os.environ.update(GIT_CONFIG_COUNT='1', GIT_CONFIG_KEY_0='protocol.file.allow', GIT_CONFIG_VALUE_0='always')
        wt = base / 'wt'
        g('worktree', 'add', '-q', '--detach', str(wt), first, cwd=prj)
        rc, out = call('setup', '--root', wt, '--offline')
        check(rc == 2 and 'submodule design/harness' in out and '元データ raw' in out, f'足りない物を並べない: {out}')
        (base / 'raw').rename(prj / 'raw')
        rc, out = call('setup', '--root', wt)
        check(rc == 0 and (wt / 'design/harness/tool.txt').is_file() and (wt / 'raw/d.txt').read_text(encoding='utf-8') == 'd1\n'
              and (wt / 'web/node_modules/a/i.txt').read_text(encoding='utf-8') == '1\n', f'setup で揃わない: {rc} {out}')
        put(wt / 'raw/d.txt', 'mine\n')
        put(wt / 'web/node_modules/.package-lock.json', {'packages': {}})
        rc, out = call('setup', '--root', wt)
        check(rc == 2 and '依存 web/node_modules' in out and (wt / 'raw/d.txt').read_text(encoding='utf-8') == 'mine\n'
              and (wt / 'web/node_modules/a/i.txt').is_file(), f'在る物を触ったか、合わない依存を黙って通した: {out}')
        g('checkout', '-q', '--orphan', 'x', cwd=wt / 'design/harness')
        g('commit', '-qm', 'x', cwd=wt / 'design/harness')
        rc, out = call('setup', '--root', wt)
        check(rc == 2 and '記録された版と違います' in out, f'違う版の submodule を黙って通した: {out}')
        rc, out, _ = sh('exit 0', '--worktree', root=wt)
        check(rc == 2 and 'submodule design/harness' in out, f'書き換えた submodule のまま検査した: {rc} {out}')
        # worktree からの push では、git が GIT_DIR を渡す。写しの中の git が、元を読んだり変えたりしない
        g('checkout', '-q', '--detach', 'main', cwd=wt / 'design/harness')
        os.environ['GIT_DIR'] = text(wt, 'rev-parse', '--absolute-git-dir')
        was = snap.files_state(prj / '.git')
        rc, out, rec = sh('git rev-parse --show-toplevel >/dev/null; git -c user.name=t -c user.email=t@t commit -qm z --allow-empty', root=wt)
        del os.environ['GIT_DIR']
        check(rc == 0 and snap.files_state(prj / '.git') == was, f'写しの中の commit が、元のリポジトリに入った: {rc} {out}')
        check(any('commit' in c for c in rec.get('changed_by_command', [])), '写しの中の変化を記録していない')

        # 記録された版が、手元にも取りに行った先にも無い（submodule の側を push し忘れた）
        lost = base / 'lost'
        g('clone', '-q', str(prj), str(lost), cwd=base)
        (lost / CONFIG).unlink()
        g('add', '-A', cwd=lost)
        g('update-index', '--cacheinfo', f'160000,{"1" * 40},design/harness', cwd=lost)
        g('commit', '-qm', 'pin', cwd=lost)
        for opts in ((), ('--worktree',)):
            rc, out, rec = sh('exit 0', *opts, root=lost)
            check(rc == 2 and 'submodule design/harness' in out and 'push し忘れ' in out and not rec, f'**記録された版の無い submodule で回した**（{opts}）: {rc} {out}')
        # 取りに行けば在る版は、入る
        g('update-index', '--cacheinfo', f'160000,{text(up, "rev-parse", "HEAD")},design/harness', cwd=lost)
        g('commit', '-qm', 'pin2', cwd=lost)
        rc, out, _ = sh('[ -f design/harness/tool.txt ]', root=lost)
        check(rc == 0, f'取りに行けば在る submodule が入らない: {rc} {out}')

        # 書き方の間違い・git に入っている物・鍵・無い版
        good = json.loads(json.dumps(config))
        for label, change, words in (
                ('知らない項目', {'dependancies': []}, '知らない項目'), ('足りない項目', {'dependencies': [{'path': 'x'}]}, '書き方が違います'),
                ('外のパス', {'data': [{'path': '../x'}]}, '書けない場所'), ('隣でない場所', {'beside': [{'path': '../../x'}]}, '書けない場所'),
                ('鍵', {'data': [{'path': 'web/.env.local'}]}, '鍵のファイル'), ('git に入っている物', {'data': [{'path': 'page.txt'}]}, 'git に入っている')):
            put(prj / CONFIG, {**good, **change})
            rc, out, _ = sh('exit 0', '--worktree')
            check(rc == 2 and words in out, f'宣言の間違い（{label}）で止まらない: {rc} {out}')
        put(prj / CONFIG, '{')
        check(sh('exit 0', '--worktree')[0] == 2, '壊れた宣言で止まらない')
        put(prj / CONFIG, good)
        check(sh('exit 0', '--commit', 'nope')[0] == 2, '無い版で止まらない')
        check(call('run', '--root', base)[0] == 2, 'リポジトリの外で止まらない')
        check(call('run', '--root', prj, '--', str(base / 'none'))[0] == 2, '始められないコマンドで 2 にならない')
        check(sh('exit 0', '--out', base / 'no/r.json')[0] == 2, '記録を書けないのに 0')

        # 止める合図なら片づけて 2、強制終了なら残り、次の回で消える
        def held(name):
            p = subprocess.Popen([sys.executable, __file__, 'run', '--root', str(prj), '--', 'bash', '-c',
                                  f'echo $$ > "{base}/{name}"; exec sleep 300'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            check(stage_env.until(lambda: (base / name).is_file() and (base / name).read_text(encoding='utf-8').strip(), 60), '写しの検査が動き出さない')
            # 印に「使って動いている物」が控えられるまで待つ（その前に止めると、使用中と分からない）
            check(stage_env.until(lambda: any((stage_env.read_mark(d) or {}).get('workers') for d in spot.glob('harness_copy.*')), 60), '写しの印に、動いている物が控えられない')
            return p, int((base / name).read_text(encoding='utf-8'))
        p, inner = held('pid1')
        p.terminate()
        check(p.wait(60) == 2 and not list(spot.iterdir()), '止める合図のあとに写しが残る')
        check(stage_env.until(lambda: not stage_env.pid_alive(inner)), '止める合図のあとにコマンドが残る')
        p, inner = held('pid2')
        p.kill()
        p.wait()
        check(len(list(spot.glob('harness_copy.*'))) == 1, '強制終了で写しが残る前提が崩れている')
        sh('exit 0')
        check(len(list(spot.glob('harness_copy.*'))) == 1, '中でまだ動いている写しを消した')
        os.kill(inner, signal.SIGKILL)
        stage_env.until(lambda: not stage_env.pid_alive(inner))
        sh('exit 0')
        check(not list(spot.glob('harness_copy.*')), '強制終了で残った写しを、次の回で消していない')
        rc, out, _ = sh('exit 0', '--keep')
        kept = list(spot.glob('harness_copy.*'))
        sh('exit 0')
        check(len(kept) == 1 and kept[0].is_dir() and str(kept[0]) in out, '--keep の写しが残らない')

        # 前の版を、今回の版の「検査そのもの」で回す（#208）: ピン・verify.sh・足した場所は今回、ほかは前の版。元は変わらない
        two = base / 'two'
        two.mkdir()
        g('init', '-q', '-b', 'main', cwd=two)
        g('submodule', 'add', '-q', str(up), 'design/harness', cwd=two)
        for rel, body in (('design/verify.sh', 'old\n'), ('design/checks/gone', 'x\n'), ('design/stages.json', '{}'), ('mine/c', 'old\n'), ('page', 'old\n')):
            put(two / rel, body)
        g('add', '-A', cwd=two)
        g('commit', '-qm', '1', cwd=two)
        put(up / 'tool.txt', 'borrowed\n')
        g('commit', '-qam', 'b', cwd=up)
        g('pull', '-q', 'origin', 'HEAD', cwd=two / 'design/harness')
        (two / 'design/checks/gone').unlink()
        for rel, body in (('design/verify.sh', 'new\n'), ('design/checks/日本', 'x\n'), ('design/stages.json', '{"a": 1}'), ('mine/c', 'new\n'), ('page', 'new\n'),
                          (CONFIG, {'checks': [{'path': 'mine', 'why': '案件の検査'}]})):
            put(two / rel, body)
        g('add', '-A', cwd=two)
        g('commit', '-qm', '2', cwd=two)
        was = snap.files_state(two)
        look = f'{{ cat design/verify.sh design/harness/tool.txt mine/c page design/stages.json; echo; ls design/checks; git diff --name-only; git ls-files -o --exclude-standard; }} > "{see}"'
        for checks, want in (('HEAD', ['new', 'borrowed', 'new', 'old', '{}', '日本']), (None, ['old', 'gone'])):
            o = io.StringIO()
            with contextlib.redirect_stdout(o), contextlib.redirect_stderr(o):
                rc = run(two, 'HEAD~1', False, ['bash', '-c', look], checks=checks and text(two, 'rev-parse', checks))
            got = see.read_text(encoding='utf-8').splitlines()
            check(rc == 0 and (got == want if checks else (got[0], got[-1]) == tuple(want)), f'検査の差し替えが違う（{checks}）: {rc} {got} {o.getvalue()}')
        check(snap.files_state(two) == was, '検査を差し替えた写しが、元を変えた')

        # git が無視していて、宣言の無い物（#208）。要る・要らないが決まるまで、1つも回さない
        lone = base / 'lone'
        lone.mkdir()
        g('init', '-q', '-b', 'main', cwd=lone)
        put(lone / '.gitignore', 'node_modules/\nraw/\nshots/\n*.dat\n.env\ndist/\nempty/\n')
        put(lone / 'page', 'x\n')
        put(lone / 'web/package-lock.json', '{}')
        g('add', '-A', cwd=lone)
        g('commit', '-qm', '1', cwd=lone)

        def try_lone(conf=None, checks=None, cmd='ls -R . > /dev/null'):
            if conf is not None:
                put(lone / CONFIG, conf)
                g('add', '-A', cwd=lone)
                g('commit', '-qm', 'c', '--allow-empty', cwd=lone)
            o = io.StringIO()
            with contextlib.redirect_stdout(o), contextlib.redirect_stderr(o):
                rc = run(lone, 'HEAD~1' if checks else 'HEAD', False, ['bash', '-c', cmd], checks=checks and text(lone, 'rev-parse', checks))
            return rc, o.getvalue()
        for rel in ('node_modules/a', 'dist/b', '.env', 'web/node_modules/a', 'raw/.DS_Store'):
            put(lone / rel, '秘密の中身\n')
        (lone / 'empty').mkdir()
        rc, said = try_lone()
        check('鍵と読まれない名前に変えてから data に書いてください' in said, f'元データを鍵の名前の所に置いたとき、直し方を言わない: {said}')
        check(rc == 0 and 'node_modules' in said and 'dist' in said and '鍵のファイルなので' in said and '.env' in said and '秘密の中身' not in said and 'empty' not in said and 'raw' not in said,
              f'作り直せる物・鍵・空のフォルダで止まったか、名前を出していない: {rc} {said}')
        # 作り直せる物が多くても、組み立ての出力の名前は隠れない。キャッシュは種類と数だけ。道具が自動で作る物では止まらない
        put(lone / '.gitignore', 'node_modules/\nraw/\nshots/\n*.dat\n.env\ndist/\nempty/\n__pycache__/\nout/\n/auto/\n/keys/\n*.local.json\n/mixed/\n.secrets/\nsecrets.json\n*.properties\n*.plist\n'
            '.harness_log.jsonl\n.gaps.md\nGenerated.xcconfig\nephemeral/\n*.iml\ngradlew\n')
        for rel in (*(f'm{n}/__pycache__/a.pyc' for n in range(12)), 'z/out/a', 'design/.harness_log.jsonl', 'design/.gaps.md', 'app/ios/Flutter/Generated.xcconfig',
                    'app/ios/Flutter/ephemeral/a', 'app/android/local.properties', 'app/android/gradlew', 'app/x.iml', 'app/android/key.properties', 'secrets.json', '.secrets/a',
                    'app/GoogleService-Info.plist', 'web/settings.local.json', 'keys/prod.pem', 'keys/in/id_rsa'):
            put(lone / rel, '秘密の中身\n')
        rc, said = try_lone()
        note = {k: next((x for x in said.splitlines() if k in x), '') for k in ('組み立ての出力', '鍵のファイル', 'キャッシュ')}
        check(rc == 0 and 'z/out' in note['組み立ての出力'] and '__pycache__ 12' in note['キャッシュ'] and 'm3/' not in said and '秘密の中身' not in said
              and all(x in note['キャッシュ'] for x in ('.harness_log.jsonl', '.gaps.md', 'Generated.xcconfig', 'ephemeral', 'local.properties', 'gradlew', 'x.iml')),
              f'組み立ての出力の名前が隠れたか、自動で作る物で止まった: {rc} {said}')
        check(all(x in note['鍵のファイル'] for x in ('app/android/key.properties', 'secrets.json', '.secrets', 'app/GoogleService-Info.plist', 'web/settings.local.json', '、keys')), f'鍵と分かる名前を鍵にしていない: {said}')
        put(lone / 'mixed/a.pem', 'x\n')
        put(lone / 'mixed/a.csv', 'x\n')
        rc, said = try_lone()
        check(rc == 2 and '{"path": "mixed"}' in said and '"keys"' not in said, f'鍵とほかの物が混ざったフォルダを聞いていないか、鍵だけのフォルダを写す書き方を勧めた: {said}')
        shutil.rmtree(lone / 'mixed')
        put(lone / CONFIG, {'data': [{'path': 'keys'}]})
        g('add', '-A', cwd=lone)
        g('commit', '-qm', 'k', cwd=lone)
        rc, said = try_lone()
        check(rc == 2 and '元データ keys — 鍵のファイルしかありません' in said, f'鍵だけのフォルダを data に書いたときの理由が違う: {rc} {said}')
        (lone / CONFIG).unlink()
        g('add', '-A', cwd=lone)
        g('commit', '-qm', 'k2', cwd=lone)
        rc, said = try_lone(cmd='exit 1')
        check(rc == 1 and said.rstrip().endswith(']') and '"path": "web/node_modules", "lock": "web/package-lock.json", "install": "cd web && npm ci"' in said, f'落ちたときに、宣言に無い lock の書き方を最後に出していない: {rc} {said}')
        for rel in ('raw/bad', 'shots/1', 'web/a.dat'):
            put(lone / rel, 'x\n')
        rc, said = try_lone()
        check(rc == 2 and 'raw、shots、web/a.dat' in said and '段は1つも回していません' in said and '{"path": "raw"}' in said and '.env"' not in said, f'宣言の無い物で止まっていない: {rc} {said}')
        # 出した形をそのまま写し、1つにつき片方を残せば通る
        both = json.loads('{' + said[said.index('     "data": ['):said.index('  **これは')] + '}')
        need, not_ = [r for r in both['data'] if r['path'] == 'raw'], [{**r, 'why': '見本の画像'} for r in both['notNeeded'] if r['path'] != 'raw']
        check(try_lone({'data': need})[0] == 2, '一部だけ決めて通った')
        check(try_lone(both)[0] == 2, '理由の無い notNeeded か、両方に書いた形を通した')
        check(try_lone({'data': need, 'notNeeded': [{'path': 'raw', 'why': 'x'}, *not_]})[0] == 2, '要る側と要らない側の両方に書いた形を通した')
        rc, said = try_lone({'data': need, 'notNeeded': not_}, cmd='test -f raw/bad && ! test -e shots')
        check(rc == 0, f'決めたのに通らないか、写しの中身が違う: {rc} {said}')
        rc, said = try_lone({'data': need, 'notNeeded': [{'path': 's*', 'why': 'x'}, {'path': 'web/*.dat', 'why': 'x'}]})
        check(rc == 0, f'* の書き方が効かない: {rc} {said}')
        put(lone / 'raw2/x', 'x\n')
        put(lone / '.gitignore', 'node_modules/\nraw/\nraw2/\nshots/\n*.dat\n.env\ndist/\nempty/\n')
        rc, said = try_lone({'data': [*need, {'path': 'raw2'}], 'notNeeded': not_})
        rc, said = try_lone(checks='HEAD', cmd='test -f raw/bad && test -f raw2/x')
        check(rc == 0, f'前の版を回すときに、今回足した元データを用意していない: {rc} {said}')
        see.write_text('', encoding='utf-8')

    tempfile.tempdir = None
    os.environ.pop('TMPDIR', None)
    for k in ('GIT_CONFIG_COUNT', 'GIT_CONFIG_KEY_0', 'GIT_CONFIG_VALUE_0'):
        os.environ.pop(k, None)
    os.environ.update({**outer, **({'TMPDIR': old_tmp} if old_tmp is not None else {})})
    if bad:
        return 1
    print('self-test: OK（版と未コミットの写し・依存・元データ・submodule・隣・並べて回す・止める・強制終了・宣言の間違い・検査の差し替え・宣言の無い物）')
    return 0


if __name__ == '__main__':
    sys.exit(main())
