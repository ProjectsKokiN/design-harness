"""作業ツリーの「いまの中身」を数にする部品（各道具が import するだけ・#244・#248・2026-12-23）。

commit だけでは、まだ commit していない変更が分からない。**commit と、未コミットのファイルのハッシュ**を
合わせて1つの値にし、始めと終わりで比べられるようにする。

    state = tree_state(root)
    state['commit']       HEAD の commit
    state['uncommitted']  {相対パス: ハッシュ}。変えた物・足した物。消した物は「なし」
    state['submodules']   {相対パス: 同じ形}。中の書き換えも見る
    state['digest']       上の全部を1つにした値

**git が無視している物は入らない**（組み立ての出力・依存・元データ）。要る物は `files_state()` で名指しする。
git が「変更なし扱い」にしている物（`assume-unchanged`・`skip-worktree`）は、`git status` に出ないので自分で読む。

**読むだけです。**索引も書き直さない（`GIT_OPTIONAL_LOCKS=0`）。ほかの人が作業している場所でも使えるように。
"""
import hashlib
import json
import os
import stat
import subprocess
from pathlib import Path

from _gitenv import other_repo

GONE = 'なし'


class SnapshotError(Exception):
    """作業ツリーを読めなかった。**「変わっていない」と読み替えない。**"""


def git_env(**extra):
    """場所の変数を外し、鍵を聞かず、索引を書き直さない環境。"""
    return {**other_repo(), 'GIT_OPTIONAL_LOCKS': '0', 'GIT_TERMINAL_PROMPT': '0', **extra}


def git(root, *args, ok=(0,), stdin=None, **env):
    """git を回して標準出力（bytes）を返す。`ok` に無い終わり方なら SnapshotError。"""
    try:
        r = subprocess.run(['git', '-C', str(root), *args], capture_output=True, input=stdin, env=git_env(**env))
    except OSError as e:
        raise SnapshotError(f'git を起こせません（{type(e).__name__}）') from e
    if r.returncode not in ok:
        said = r.stderr.decode('utf-8', 'replace').strip().splitlines()
        raise SnapshotError(f'git {" ".join(args[:2])} が失敗しました: {said[-1][:200] if said else r.returncode}')
    return r.stdout


def text(root, *args, **kw):
    return git(root, *args, **kw).decode('utf-8', 'replace').strip()


def names(out):
    return [os.fsdecode(p) for p in out.split(b'\0') if p]


def file_digest(path):
    """1つのファイルのハッシュ。リンクは指す先の名前、実行の可否も入れる。無ければ「なし」。"""
    path = Path(path)
    try:
        st = path.lstat()
        if stat.S_ISLNK(st.st_mode):
            return 'link:' + hashlib.sha256(os.fsencode(os.readlink(path))).hexdigest()
        if not stat.S_ISREG(st.st_mode):
            return 'special'
        h = hashlib.sha256()
        with open(path, 'rb') as f:
            for part in iter(lambda: f.read(1 << 20), b''):
                h.update(part)
        return ('x:' if st.st_mode & 0o100 else '') + h.hexdigest()
    except FileNotFoundError:
        return GONE
    except OSError as e:
        raise SnapshotError(f'読めないファイルがあります（{path.name}: {type(e).__name__}）') from e


def files_state(path):
    """フォルダかファイルの中身。`{相対パス: ハッシュ}`。リンクのフォルダはたどらない。"""
    path = Path(path)
    if path.is_symlink() or not path.is_dir():
        return {'.': file_digest(path)}

    def fail(e):
        raise SnapshotError(f'読めないフォルダがあります（{type(e).__name__}）')
    out = {}
    for base, dirs, files in os.walk(path, onerror=fail):
        for name in [*files, *(d for d in dirs if os.path.islink(os.path.join(base, d)))]:
            p = Path(base, name)
            out[p.relative_to(path).as_posix()] = file_digest(p)
    return dict(sorted(out.items()))


def digest_of(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode('utf-8', 'surrogatepass')).hexdigest()


def gitlinks(root):
    """索引に記録してある submodule。`{相対パス: commit}`"""
    out = {}
    for row in names(git(root, 'ls-files', '-s', '-z')):
        head, _, path = row.partition('\t')
        if head.startswith('160000 '):
            out[path] = head.split()[1]
    return out


def under_any(rel, tops):
    """`rel` が、`tops` のどれかそのものか、その中か。"""
    return any(rel == t or rel.startswith(t.rstrip('/') + '/') for t in tops)


def tree_state(root, skip=()):
    """`root`（リポジトリの一番上）の中身。`skip` は見ない相対パス（記録そのもの など）。"""
    root = Path(root)
    commit = text(root, 'rev-parse', '-q', '--verify', 'HEAD^{commit}', ok=(0, 1)) or None
    links = gitlinks(root)
    paths = {row[3:].rstrip('/') for row in names(git(root, 'status', '--porcelain=v1', '-z', '--no-renames',
                                                      '--untracked-files=all', '--ignore-submodules=none'))}
    # 「変更なし扱い」の印（小文字・S）が付いた物は status に出ない
    for row in names(git(root, 'ls-files', '-v', '-z')):
        if row[0].islower() or row[0] == 'S':
            paths.add(row[2:])
    changed = {}
    for rel in sorted(p for p in paths - set(links) if not under_any(p, skip)):
        p = root / rel
        if p.is_dir() and not p.is_symlink():       # git に入れていない、別のリポジトリ
            changed[rel + '/'] = digest_of(files_state(p))
        else:
            changed[rel] = file_digest(p)
    subs = {}
    for rel, pin in links.items():
        if (root / rel / '.git').exists():
            subs[rel] = tree_state(root / rel)
        else:
            subs[rel] = {'commit': None, 'digest': GONE, 'uncommitted': {}, 'submodules': {}}
        subs[rel]['pin'] = pin
    state = {'commit': commit, 'uncommitted': changed, 'submodules': subs}
    return {**state, 'digest': digest_of(state)}


def label(state):
    """人に見せる短い名前（`commit の頭12字` と、未コミットの分のハッシュの頭12字）。"""
    dirty = digest_of([state['uncommitted'], {k: [v['commit'], v['digest']] for k, v in state['submodules'].items()}])
    base = (state['commit'] or 'commit なし')[:12]
    return base + (f'+{dirty[:12]}' if is_dirty(state) else '')


def is_dirty(state):
    return bool(state['uncommitted'] or any(s['commit'] != s.get('pin') or is_dirty(s)
                                            for s in state['submodules'].values() if s['commit']))


def differences(before, after, prefix=''):
    """2つの中身の違い（1つ1行の文）。空なら同じ。"""
    out = []
    if before['commit'] != after['commit']:
        out.append(f'{prefix or "commit "}: {str(before["commit"])[:12]} → {str(after["commit"])[:12]}')
    a, b = before['uncommitted'], after['uncommitted']
    for rel in sorted(set(a) | set(b)):
        if a.get(rel) == b.get(rel):
            continue
        if rel not in a:
            what = '新しく変わりました' if b[rel] != GONE else '消えました'
        elif rel not in b:
            what = 'commit の中身に戻ったか、commit されました'
        else:
            what = '消えました' if b[rel] == GONE else '中身が変わりました'
        out.append(f'{prefix}{rel}: {what}')
    s, t = before['submodules'], after['submodules']
    for rel in sorted(set(s) | set(t)):
        if rel in s and rel in t:
            if s[rel].get('pin') != t[rel].get('pin'):
                out.append(f'{prefix}{rel}: 記録（ピン）が変わりました')
            out += differences(s[rel], t[rel], f'{prefix}{rel}/')
        else:
            out.append(f'{prefix}{rel}: submodule が{"増えました" if rel in t else "無くなりました"}')
    return out
