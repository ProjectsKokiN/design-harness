#!/usr/bin/env python3
"""PreToolUse の hook のひな形: **書きかけを消す・隠す git の操作だけ、本人に確認を出す**（#237・2026-12-24）。

同じ作業ツリーで複数の AI が動いているとき、1つが `git stash` すると、ほかの AI の書きかけが丸ごと隠れます。
消したほうにも、消されたほうにも、知らせは出ません。

- 確認を出すのは、**書きかけが実際に残っているときだけ**です。無ければ何も言いません（2026-12-24 ユーザー確定「確認を出す」）
- 誰の書きかけかは分からないので、自分の物でも出ます。確認の文に、件数・名前・最後に変わった時刻を書きます
- 書きかけを調べられなかったとき（場所を読めない・git が答えない）も、黙って通さず確認を出します
- 入れ方と、作業ツリーを分ける手順は `docs/parallel-sessions.md`

## 見る操作

| 操作 | 失われる・隠れる物 |
|---|---|
| `stash`（push・save）、`--autostash` の付いた pull・rebase・merge | 追跡しているファイルの変更（`-u`・`-a` なら新しいファイルも） |
| `stash drop`・`stash clear` | しまってある書きかけ |
| `reset --hard`・`--merge`、`checkout -f`・`switch -f`・`--discard-changes` | 追跡しているファイルの変更 |
| `checkout -- <場所>`・`checkout <場所>`・`restore`（`--staged` だけの物は除く） | その場所の変更 |
| `clean -f` | 新しいファイル（`git clean -n` で確かめる） |
| `rm -f`・`checkout-index -f`・`read-tree --reset`・`submodule update --force`・`submodule deinit -f`・`apply -R` | 変更 |
| merge・rebase・cherry-pick・revert・am の `--abort`・`--skip` | 途中の変更 |
| `worktree remove --force` | その作業ツリーの書きかけ |

`cd` や `git -C` の行き先、`$(…)`・`bash -c`・`eval`・別名（alias）の中、`xargs` の後ろも見ます。

## 見ていない所

- スクリプトのファイルの中に書いた git、Python などの言語から呼ぶ git、git 以外で消す操作（`rm`・`mv`・上書き保存）
- `ssh` の先・`cd` に失敗したときだけ動く命令（`cd x || …`）の場所
- `git add -A`・`git commit -a` で、ほかの AI の変更を混ぜること（消えはしないので、止めません。作業ツリーを分けて防ぎます）
- `reset`（`--hard` なし）で、add しておいた印が外れること
- 確認のあとに、ほかの AI が書いた分

## 使い方

    （hook として）標準入力に Claude Code の JSON を受け取り、確認が要るときだけ JSON を返す
    git-wip-guard.py --asks       同じ入力を受け取り、確認が要るなら 10、要らなければ 0 で終わる
                                  （PermissionRequest で自動の許可をしている機体は、これで除く）
    git-wip-guard.py --self-test
"""
import datetime as dt
import json
import os
import re
import subprocess
import sys

SHELLS = {'sh', 'bash', 'zsh', 'dash', 'ksh'}
#: 値を1つ取る、git の本体のオプション
GIT_VALUE = {'-C', '-c', '--git-dir', '--work-tree', '--namespace', '--exec-path', '--super-prefix', '--config-env'}
SUSPECT = re.compile(r'\bgit\b[\s\S]*?\b(?:stash|reset|checkout|switch|restore|clean|rm|abort|skip|autostash|worktree|submodule)\b')
SHOWN = 5


class Unsure(Exception):
    """調べられなかった。黙って通さない。"""


# ── シェルの文を、命令ごとに分ける ───────────────────────────────

def lex(text):
    """[('cmd', 語の並び) | ('(', None) | (')', None)]。語は (字, 中に命令があればその文の並び)。"""
    out, words, word, inner = [], [], None, []
    heredocs, i, n = [], 0, len(text)

    def end_word():
        nonlocal word, inner
        if word is not None:
            words.append((word, inner))
        word, inner = None, []

    def end_cmd():
        nonlocal words
        end_word()
        if words:
            out.append(('cmd', words))
        words = []

    def balanced(k):
        """`$(` の中身と、閉じた次の位置。"""
        depth, j, quote = 1, k, None
        while j < n:
            c = text[j]
            if c == '\\' and quote != "'":
                j += 2
                continue
            if quote:
                quote = None if c == quote else quote
            elif c in '\'"':
                quote = c
            elif c == '(':
                depth += 1
            elif c == ')':
                depth -= 1
                if not depth:
                    return text[k:j], j + 1
            j += 1
        raise Unsure('文の終わりを読めません')

    def special(k):
        """`$(…)` と逆引用符。読めたら次の位置。"""
        nonlocal word
        if text.startswith('$(', k) and not text.startswith('$((', k):
            body, j = balanced(k + 2)
        elif text[k] == '`':
            j = text.find('`', k + 1)
            if j < 0:
                raise Unsure('文の終わりを読めません')
            body, j = text[k + 1:j], j + 1
        else:
            return None
        inner.append(body)
        word = (word or '') + '\0'       # 中身の分からない字
        return j

    while i < n:
        c = text[i]
        if c == '\\' and i + 1 < n:
            if text[i + 1] != '\n':
                word = (word or '') + text[i + 1]
            i += 2
        elif c == "'":
            j = text.find("'", i + 1)
            if j < 0:
                raise Unsure('引用符が閉じていません')
            word, i = (word or '') + text[i + 1:j], j + 1
        elif c == '"':
            word, i = word or '', i + 1
            while i < n and text[i] != '"':
                if text[i] == '\\' and i + 1 < n:
                    word, i = word + (text[i + 1] if text[i + 1] in '"\\$`' else text[i:i + 2]), i + 2
                    continue
                j = special(i)
                if j is None:
                    word, i = word + text[i], i + 1
                else:
                    i = j
            if i >= n:
                raise Unsure('引用符が閉じていません')
            i += 1
        elif c in '$`' and special_ahead(text, i):
            i = special(i)
        elif c == '#' and word is None:
            while i < n and text[i] != '\n':
                i += 1
        elif text.startswith('<<', i) and not text.startswith('<<<', i):
            end_word()
            m = re.compile(r'<<-?[ \t]*(["\']?)([^\s"\';&|()<>]+)\1').match(text, i)
            if not m:
                raise Unsure('<< の終わりの印を読めません')
            heredocs.append((m[2], words))
            i = m.end()
        elif c == '\n':
            end_word()
            i += 1
            for mark, owner in heredocs:
                m = re.compile(rf'^[ \t]*{re.escape(mark)}[ \t]*$', re.M).search(text, i)
                body, i = text[i:m.start() if m else n], (m.end() if m else n)
                if any(os.path.basename(w) in SHELLS for w, _ in owner):
                    owner.append(('', [body]))      # シェルに渡す文は、命令として読む
            heredocs = []
            end_cmd()
        elif c in ';&|':
            if c == '&' and (text[i - 1:i] in ('>', '<') or text[i + 1:i + 2] == '>'):
                i += 1          # 2>&1 や &> は、区切りではない
                continue
            end_cmd()
            i += 1
        elif c in '()':
            end_cmd()
            out.append((c, None))
            i += 1
        elif c in '<>':
            end_word()
            i += 1
        elif c in ' \t\r':
            end_word()
            i += 1
        else:
            word, i = (word or '') + c, i + 1
    end_cmd()
    return out


def special_ahead(text, i):
    return text[i] == '`' or text.startswith('$(', i) and not text.startswith('$((', i)


# ── git に聞く ─────────────────────────────────────────────

def git(where, *args, env=None):
    """git の答え。読むだけ。リポジトリの外なら None。"""
    try:
        r = subprocess.run(['git', *where, *args], capture_output=True, timeout=20,
                           env={**os.environ, **(env or {}), 'GIT_OPTIONAL_LOCKS': '0', 'LC_ALL': 'C'})
    except (OSError, subprocess.TimeoutExpired) as e:
        raise Unsure(f'git が答えません（{type(e).__name__}）') from e
    if r.returncode:
        err = r.stderr.decode('utf-8', 'replace')
        if 'not a git repository' in err or 'must be run in a work tree' in err or 'cannot change to' in err:
            return None
        raise Unsure(f'git が答えません: {err.strip()[:120]}')
    return r.stdout.decode('utf-8', 'replace')


class Place:
    """git が動く場所。"""

    def __init__(self, where, env, cwd):
        self.where, self.env, self.cwd = where, env, cwd

    def ask(self, *args):
        return git(self.where, *args, env=self.env)

    def changed(self, paths=(), untracked=False, ignored=False):
        """書きかけの場所の並び。リポジトリの外なら空。"""
        args = ['status', '--porcelain', '-z', '--no-renames', '--untracked-files=' + ('all' if untracked or ignored else 'no')]
        out = self.ask(*args, *(['--ignored'] if ignored else []), '--', *paths)
        return [x[3:] for x in (out or '').split('\0') if len(x) > 3]

    def overwritten(self, ref):
        """`ref` に移ると上書きされる、まだ追跡していないファイル。"""
        names = {x for x in (self.ask('ls-files', '-z', '--others', '--exclude-standard', '--full-name', ':/') or '').split('\0') if x}
        if not names:
            return []
        try:
            there = self.ask('ls-tree', '-r', '-z', '--name-only', '--full-tree', ref) or ''
        except Unsure:
            return []           # 無い名前なら、git 自身が断る
        return sorted(names & set(there.split('\0')))

    def is_ref(self, word):
        try:
            return bool(self.ask('rev-parse', '--verify', '-q', word + '^{commit}'))
        except Unsure:
            return False

    def when(self, path):
        try:
            top = (self.ask('rev-parse', '--show-toplevel') or '').strip()
            at = dt.datetime.fromtimestamp(os.stat(os.path.join(top, path)).st_mtime)
            return at.strftime('%m-%d %H:%M')
        except (OSError, Unsure):
            return '消してある'


def flags(args, short='', long=()):
    """`--` より前に、その印があるか。短い印は、まとめて書いた物（-fd）も読む。長い印は、縮めて書いた物も。"""
    for a in args:
        if a == '--':
            return False
        if a.startswith('--'):
            name = a.split('=')[0]
            if len(name) > 3 and any(x == name or x.startswith(name) for x in long):
                return True
        elif a.startswith('-') and any(c in a[1:] for c in short):
            return True
    return False


def split_paths(args):
    """(`--` より前の、印でない語, `--` より後ろ, `--` があるか)"""
    if '--' in args:
        i = args.index('--')
        return [a for a in args[:i] if not a.startswith('-') or a == '-'], args[i + 1:], True
    return [a for a in args if not a.startswith('-') or a == '-'], [], False


#: 値を1つ取る印。その値を、場所の名前と読まない
VALUE = {'stash': r'-[a-zA-Z]*m|--message', 'restore': r'-s|--source|--conflict', 'checkout': r'--conflict', 'switch': r'--conflict'}


def without_values(sub, args):
    rx, out, skip = VALUE.get(sub), [], False
    for i, a in enumerate(args):
        if a == '--':
            return out + args[i:]
        if skip:
            skip = False
            continue
        skip = bool(rx and re.fullmatch(rx, a))
        out.append(a)
    return out


def lost(place, sub, args):
    """この操作で消える・隠れる書きかけ (説明, 場所の並び)。関係ない操作なら None。"""
    args = without_values(sub, args)
    words, after, dashed = split_paths(args)
    from_file = flags(args, long=('--pathspec-from-file',))
    if sub == 'stash':
        verb = words[0] if words else 'push'
        if verb in ('list', 'show', 'apply', 'pop', 'create', 'store', 'branch'):
            return None
        if verb in ('drop', 'clear'):
            kept = [x for x in (place.ask('stash', 'list', '--format=%gd %s') or '').split('\n') if x]
            return 'しまってある書きかけを消します', kept
        every = flags(args, 'a', ('--all',))
        paths = [] if from_file or verb not in ('push',) else [*words[1:], *after]
        if flags(args, 'S', ('--staged',)) and verb == 'push':
            paths = []
        return '書きかけを隠します', place.changed(paths, flags(args, 'u', ('--include-untracked',)), every)
    if sub == 'reset':
        if not flags(args, long=('--hard', '--merge')):
            return None
        ref = words[0] if words else 'HEAD'
        return '書きかけを消します', [*place.changed(), *place.overwritten(ref)]
    if sub in ('checkout', 'switch'):
        making = flags(args, 'bBcC', ('--orphan', '--create', '--force-create'))
        if flags(args, 'f', ('--force', '--discard-changes')):
            return '書きかけを消します', [*place.changed(after), *(place.overwritten(words[0]) if words and not dashed else [])]
        if sub == 'switch' or making:
            return None
        if dashed or from_file or flags(args, 'p', ('--patch', '--ours', '--theirs')):
            return 'その場所の書きかけを消します', place.changed([] if from_file else after)
        if not words:
            return None
        if place.is_ref(words[0]) or words[0] == '-':
            paths = words[1:]
        else:
            paths = words
        return ('その場所の書きかけを消します', place.changed(paths)) if paths and exists(place, paths) else None
    if sub == 'restore':
        if flags(args, 'S', ('--staged',)) and not flags(args, 'W', ('--worktree',)):
            return None
        return 'その場所の書きかけを消します', place.changed([] if from_file else [*words, *after])
    if sub == 'clean':
        if flags(args, 'n', ('--dry-run',)):
            return None
        if not flags(args, 'fi', ('--force', '--interactive')) and (place.ask('config', '--default', 'true', '--bool', 'clean.requireForce') or '').strip() != 'false':
            return None         # git 自身が断る
        kept = [a for a in args if a not in ('--force', '--interactive', '--quiet')]
        kept = [('-' + re.sub('[fiq]', '', a[1:]) if re.fullmatch(r'-[a-zA-Z]+', a) and 'e' not in a else a) for a in kept]
        out = place.ask('-c', 'core.quotePath=false', 'clean', '-n', *(a for a in kept if a != '-')) or ''
        return '新しいファイルを消します', [x.removeprefix('Would remove ') for x in out.splitlines() if x.startswith('Would remove ')]
    if sub == 'rm':
        if not flags(args, 'f', ('--force',)) or flags(args, long=('--cached',)):
            return None
        return '書きかけごと消します', place.changed([] if from_file else [*words, *after])
    if sub in ('merge', 'rebase', 'cherry-pick', 'revert', 'am') and flags(args, long=('--abort', '--skip')):
        return '途中の変更を消します', place.changed()
    if sub in ('pull', 'rebase', 'merge'):
        auto = flags(args, long=('--autostash',))
        rebasing = sub == 'rebase' or sub == 'pull' and flags(args, 'r', ('--rebase',))
        if not auto and not flags(args, long=('--no-autostash',)):
            key = 'rebase.autoStash' if rebasing else 'merge.autoStash'
            auto = (place.ask('config', '--default', 'false', '--bool', key) or '').strip() == 'true'
        return ('書きかけを、終わるまで隠します', place.changed()) if auto else None
    if sub == 'apply' and flags(args, 'R', ('--reverse',)) and not flags(args, long=('--check', '--cached')):
        return '差分を逆に当てて、書きかけを消すかもしれません', place.changed()
    if sub == 'checkout-index' and flags(args, 'f', ('--force',)) or sub == 'read-tree' and flags(args, long=('--reset',)):
        return '書きかけを消します', place.changed()
    if sub == 'submodule' and flags(args, 'f', ('--force',)) and words[:1] in (['update'], ['deinit']):
        return 'submodule の中の書きかけを消します', place.changed()
    if sub == 'worktree' and words[:1] == ['remove'] and flags(args, 'f', ('--force',)):
        there = [Place(['-C', os.path.join(place.cwd, os.path.expanduser(p))], place.env, place.cwd) for p in [*words[1:], *after]]
        return '作業ツリーごと書きかけを消します', [x for t in there for x in t.changed(untracked=True)]
    return None


def exists(place, paths):
    """`checkout 名前` の名前が、枝ではなく場所か。"""
    return bool(place.ask('ls-files', '-z', '--', *paths))


# ── 1つの命令を見る ───────────────────────────────────────────

class Look:
    def __init__(self, cwd):
        self.found, self.cwd, self.vars = [], cwd, {}

    def value(self, word):
        """変数と ~ を開く。分からない物が残れば None。"""
        def one(m):
            name = m[1] or m[2]
            return self.vars.get(name, os.environ.get(name, '\0'))
        out = os.path.expanduser(re.sub(r'\$(?:(\w+)|\{(\w+)\})', one, word))
        return None if '\0' in out or '$' in out else out

    def text(self, text, depth=0):
        if depth > 6:
            raise Unsure('命令の入れ子が深すぎます')
        stack = []
        for kind, words in lex(text):
            if kind == '(':
                stack.append((self.cwd, dict(self.vars)))
            elif kind == ')':
                if stack:
                    self.cwd, self.vars = stack.pop()
            else:
                for _, inner in words:
                    for body in inner:
                        here = self.cwd, dict(self.vars)
                        self.text(body, depth + 1)
                        self.cwd, self.vars = here
                self.command([w for w, _ in words], depth)

    def command(self, words, depth):
        env = {}
        while words and re.match(r'^\w+=', words[0]):
            k, _, v = words[0].partition('=')
            env[k] = self.value(v)
            words = words[1:]
        while words and words[0] in ('then', 'do', 'else', 'elif', 'if', 'while', 'until', '!', '{', 'time', 'export'):
            words = words[1:]
        if not words:
            for k, v in env.items():
                self.vars[k] = '\0' if v is None else v
            return
        if words[0] in ('cd', 'pushd'):
            to = [w for w in words[1:] if not w.startswith('-')]
            there = self.value(to[0]) if to else os.path.expanduser('~')
            to = None if there is None or self.cwd is None and not os.path.isabs(there) else os.path.join(self.cwd or '', there)
            if to is None or os.path.isdir(to):
                self.cwd = to       # 無い場所へは移れない。`cd 無い; git stash` は、いまの場所で動く
            return
        for i, w in enumerate(words):
            name = os.path.basename(w.replace('\\', '/')).removesuffix('.exe')
            if name in SHELLS or name == 'eval':
                for x in words[i + 1:]:
                    if ' ' in x or name == 'eval':
                        self.text(' '.join(words[i + 1:]) if name == 'eval' else x, depth + 1)
                        if name == 'eval':
                            return
            elif name == 'git' or name.startswith('git-') and i == 0:
                fed = any(os.path.basename(x) in ('xargs', 'find', 'parallel') for x in words[:i])
                self.git(words[i + 1:] if name == 'git' else [name[4:], *words[i + 1:]], env, depth, fed)
                return

    def git(self, args, env, depth, fed=False):
        where, cwd = [], self.cwd
        while args and args[0].startswith('-'):
            if args[0] in GIT_VALUE and len(args) > 1:
                v = self.value(args[1])
                if args[0] == '-C':
                    cwd = None if v is None or cwd is None and not os.path.isabs(v) else os.path.join(cwd or '', v)
                else:
                    where += [args[0], v if v is not None else args[1]]
                args = args[2:]
            else:
                where.append(args[0])
                args = args[1:]
        if not args:
            return
        keep = {k: v for k, v in env.items() if k.startswith('GIT_')}
        op = self.value(args[0])
        if op is not None:
            args = [*op.split(), *args[1:]] or ['']
        elif cwd is not None and None not in keep.values():
            place = Place(['-C', cwd, *where], keep, cwd)
            self.found.append(('git', '書きかけを消すかもしれません（変数の中身を読めません）', place.changed(untracked=True), place))
            return
        else:
            raise Unsure('git の何の操作かを読めません')
        sub, rest = args[0], [None if re.search(r'\{.*,.*\}', a) else self.value(a) for a in args[1:]]     # {a,b} は開けない
        if fed and sub in ('checkout', 'restore', 'rm'):
            rest = [*(a if a and a.startswith('-') else None for a in rest), None]      # 場所は、ほかの命令から渡される
        if cwd is None or None in keep.values():
            if SUSPECT.search('git ' + ' '.join(args)):
                raise Unsure('git がどこで動くかを読めません')
            return
        place = Place(['-C', cwd, *where], keep, cwd)
        alias = (place.ask('config', '--default', '', 'alias.' + sub) or '').strip() if sub not in KNOWN and re.fullmatch(r'[\w-]+', sub) else ''
        if alias:
            here = self.cwd
            self.cwd = cwd
            self.text(alias[1:] if alias.startswith('!') else 'git ' + ' '.join([alias, *args[1:]]), depth + 1)
            self.cwd = here
            return
        unread = None in rest
        got = lost(place, sub, ['.' if a is None else a for a in rest]) if not unread else lost_any(place, sub, rest)
        if got and got[1]:
            self.found.append((f'git {sub}', got[0], got[1], place))


KNOWN = {'stash', 'reset', 'checkout', 'switch', 'restore', 'clean', 'rm', 'merge', 'rebase', 'cherry-pick', 'revert', 'am', 'pull',
         'checkout-index', 'read-tree', 'submodule', 'worktree', 'add', 'commit', 'push', 'fetch', 'log', 'diff', 'show', 'status', 'config'}


def lost_any(place, sub, rest):
    """読めない語（変数・別の命令の答え）があるとき。印だけで見て、場所は全部とみなす。"""
    known = [a for a in rest if a is not None]
    got = lost(place, sub, known)
    if got is None and sub == 'checkout' and not flags(known, 'bB', ('--orphan',)):
        # `git checkout $X`: 枝か場所か分からない
        return '書きかけを消すかもしれません（変数の中身を読めません）', place.changed()
    if got is not None and sub in ('stash', 'checkout', 'restore', 'rm'):
        return got[0], place.changed()
    if got is not None and sub == 'worktree':
        raise Unsure('どの作業ツリーを消すかを読めません')
    return got


def verdict(data):
    """確認の文。要らなければ None。"""
    command = str((data.get('tool_input') or {}).get('command') or '')
    if 'git' not in command:
        return None
    look = Look(str(data.get('cwd') or os.getcwd()))
    why = None
    try:
        look.text(command)
    except Unsure as e:
        why = str(e)
    look.found = [f for f in look.found if f[2]]
    if look.found:
        parts = []
        for op, what, names, place in look.found:
            some = '、'.join(f'{x}（{place.when(x)}）' if what[:2] != 'しま' else x for x in names[:SHOWN])
            parts.append(f'`{op}` は{what}: {len(names)} 件。{some}{" ほか" if len(names) > SHOWN else ""}')
        return ('この作業ツリーに、まだ commit していない書きかけが残っています。' + ' ／ '.join(parts)
                + '。ほかのセッションの書きかけかもしれません。消えて（隠れて）よければ許可してください。')
    if why and SUSPECT.search(command):
        return f'書きかけを消す・隠すかもしれない git の操作ですが、書きかけが残っているかを調べられませんでした（{why}）。消えてよいか分からなければ、断ってください。'
    return None


NOTE = ('書きかけを消す・隠す git の操作は、本人が許可を押したときだけ実行されます（git-wip-guard.py）。断られたら、同じ操作を別の書き方で試さないでください。'
        '自分の変更だけを戻すなら、場所を名指しします。きれいな状態で試したいなら、git worktree add で別の作業ツリーを作ります。')


def main(argv):
    if '--self-test' in argv:
        return self_test()
    try:
        data = json.loads(sys.stdin.buffer.read().decode('utf-8', 'replace'))
        text = verdict(data) if isinstance(data, dict) else None
    except ValueError:
        return 0                # 入力が hook の形でない。ほかの道具の邪魔をしない
    except Exception as e:      # noqa: BLE001  守りが壊れたことを、黙って通さない
        text = f'書きかけを守る確認（git-wip-guard.py）が途中で落ちました（{type(e).__name__}）。書きかけが残っているかは分かりません。'
    if '--asks' in argv:
        return 10 if text else 0
    if text:
        answer = {'hookSpecificOutput': {'hookEventName': 'PreToolUse', 'permissionDecision': 'ask',
                                         'permissionDecisionReason': text, 'additionalContext': NOTE}}
        sys.stdout.buffer.write((json.dumps(answer, ensure_ascii=False) + '\n').encode('utf-8'))
    return 0


# ── 自己試験 ────────────────────────────────────────────────

def self_test():
    import shutil
    import tempfile
    from pathlib import Path
    sys.stdout.reconfigure(encoding='utf-8')      # 1つのファイルだけで置けるように、_utf8 は使わない
    for k in [k for k in os.environ if k.startswith('GIT_')]:
        del os.environ[k]
    bad = []
    td = Path(tempfile.mkdtemp(prefix='git-wip-'))
    try:
        os.environ.update(GIT_CONFIG_GLOBAL=str(td / 'none'), GIT_CONFIG_SYSTEM=str(td / 'none'), HOME=str(td / 'home'))
        repo, other = td / 'repo', td / 'other tree'

        def g(*a, at=None):
            subprocess.run(['git', '-C', str(at or repo), '-c', 'user.name=t', '-c', 'user.email=t@example.invalid', *a], check=True, capture_output=True)

        def fresh():
            shutil.rmtree(repo, ignore_errors=True)
            shutil.rmtree(other, ignore_errors=True)
            repo.mkdir()
            g('init', '-q', '-b', 'main')
            for n in ('a.txt', 'b.txt', 'src/c.txt'):
                (repo / n).parent.mkdir(exist_ok=True)
                (repo / n).write_text('1\n', encoding='utf-8')
            (repo / '.gitignore').write_text('ignored/\n', encoding='utf-8')
            g('add', '.')
            g('commit', '-qm', '1')
            g('branch', 'topic')

        def ask(command, cwd=None):
            data = {'tool_name': 'Bash', 'cwd': str(cwd or repo), 'tool_input': {'command': command}}
            r = subprocess.run([sys.executable, __file__], input=json.dumps(data).encode(), capture_output=True)
            if r.returncode or r.stderr:
                bad.append(f'落ちた: {command}: {r.stderr.decode()[-300:]}')
            return json.loads(r.stdout)['hookSpecificOutput'] if r.stdout else None

        def ck(want, *commands, why='', cwd=None):
            for c in commands:
                got = ask(c, cwd)
                if bool(got) != want:
                    bad.append(f'{"**確認が出ない**" if want else "確認が出た"}（{why}）: {c}' + (f' → {got["permissionDecisionReason"]}' if got else ''))
                elif got and got['permissionDecision'] != 'ask':
                    bad.append(f'確認でなく {got["permissionDecision"]}: {c}')

        tracked = ['git stash', 'git stash push -m x', 'git stash push -km b.txt', 'git stash push -m x -- a.txt', 'git checkout -- {a,b}.txt', 'git stash save x', 'git stash -k', 'git stash -- a.txt', 'git stash push a.txt', 'git reset --hard',
                   'git reset --hard HEAD~0', 'git reset --har', 'git reset --merge', 'git checkout .', 'git checkout -- a.txt', 'git checkout a.txt',
                   'git checkout HEAD -- a.txt', 'git checkout HEAD a.txt', 'git checkout -f topic', 'git checkout -qf', 'git switch -f topic', 'git switch --discard-changes topic',
                   'git restore a.txt', 'git restore .', 'git restore -SW .', 'git restore --staged --worktree .', 'git restore -s HEAD .', 'git rm -f a.txt', 'git rm -rf .',
                   'git pull --rebase --autostash', 'git rebase --autostash topic', 'git merge --autostash topic', 'git merge --abort', 'git rebase --skip',
                   'git checkout-index -f -a', 'git read-tree --reset -u HEAD', 'git restore --pathspec-from-file=x', 'git checkout HEAD~0 -- .', 'git checkout main .', 'git restore :/', "git checkout -- ':!b.txt'", 'git diff | git apply -R']
        ways = ['cd src && git stash', 'git -C src stash', '(cd src; git stash)', 'true; git stash', 'git status && git reset --hard', 'git status | cat\ngit stash',
                'bash -c "git stash"', "sh -c 'cd src && git reset --hard'", 'eval "git stash"', 'eval git stash', 'echo "$(git stash)"', 'x=`git stash`', 'sudo git stash', '/usr/bin/git stash',
                'FOO=1 git stash', 'command git stash', 'env A=1 git stash', 'ls | xargs git checkout --', 'if true; then git stash; fi', 'git --no-pager stash', 'git -c a.b=c stash',
                'git stash >/dev/null 2>&1', 'git stash 2>&1 | tail -1', 'bash <<EOF\ngit stash\nEOF', "D=src; cd $D && git stash", 'git checkout $FILE', 'git stash # しまう', 'git \\\n  stash', 'git "stash"',
                'cd "$UNKNOWN_DIR" && git stash', 'git -C $(pwd) stash', 'git $OP', 'OP="reset --hard"; git $OP', 'cd nowhere; git stash', "echo 'x\ngit stash", 'git st', 'git away', 'git status 2>&1; git stash', 'nohup git stash &', 'for f in a.txt b.txt; do git checkout -- $f; done', 'find . -name "*.txt" -exec git checkout -- {} \\;', 'git diff --name-only | xargs -I% git checkout -- %',
                'timeout 5 git stash', '{ git stash; }', 'git diff --name-only | while read f; do git checkout "$f"; done', 'git stash;', 'git  stash&&ls', 'GIT_DIR=.git git stash']
        safe = ['git status', 'git stash list', 'git stash show', 'git stash pop', 'git stash apply', 'git checkout topic', 'git checkout -b new', 'git switch topic', 'git switch -c new',
                'git restore --staged a.txt', 'git restore -S .', 'git reset', 'git reset --soft HEAD', 'git reset HEAD a.txt', 'git rm a.txt', 'git rm --cached -f a.txt', 'git clean -n', 'git clean',
                'git commit -m "git stash と git reset --hard を止める"', "git commit -F - <<'EOF'\ngit reset --hard の話\nEOF", 'grep "git stash" a.txt', 'git log --grep=stash', 'git pull', 'git rebase topic',
                'git merge topic', 'git stash drop', 'git stash clear', 'git add -A', 'git diff -- a.txt', 'git checkout b.txt', 'git restore b.txt src', 'git stash -- b.txt', 'cd ../elsewhere && ls', 'ls', 'git -C /nonexistent stash',
                'git worktree list', 'git diff | git apply --check -R', 'git apply x.patch', 'git branch -f topic', 'git push --force-with-lease', "git commit -m \"$(cat <<'EOF'\nstash の話\nEOF\n)\""]
        fresh()
        g('config', 'alias.st', 'stash')
        g('config', 'alias.away', '!cd src && git reset --hard')
        # 書きかけが無ければ、どれも出ない（場所を読めない物を除く）
        ck(False, *tracked, *[w for w in ways if 'UNKNOWN' not in w and "'x\n" not in w and '$(pwd)' not in w], *safe, why='書きかけが無い')
        ck(True, 'cd "$UNKNOWN_DIR" && git stash', 'git -C $X stash', why='場所や操作を読めない')
        (repo / 'a.txt').write_text('2\n', encoding='utf-8')
        ck(True, *tracked, why='追跡しているファイルの書きかけ')
        ck(True, *ways, why='書き方の違い')
        ck(False, *safe, why='消さない操作')
        got = ask('git stash')
        if not got or '1 件' not in got['permissionDecisionReason'] or 'a.txt（' not in got['permissionDecisionReason'] or 'worktree' not in got['additionalContext']:
            bad.append(f'確認の文に、件数と名前が無い: {got}')
        ck(False, 'git stash', why='リポジトリの外', cwd=td)
        # add しただけの書きかけ・消した物
        fresh()
        (repo / 'new.txt').write_text('x', encoding='utf-8')
        g('add', 'new.txt')
        ck(True, 'git stash', 'git reset --hard', why='add した新しいファイル')
        fresh()
        (repo / 'b.txt').unlink()
        ck(True, 'git stash', 'git checkout .', why='消した物')
        # 新しいファイル
        fresh()
        (repo / 'memo.txt').write_text('x', encoding='utf-8')
        (repo / 'dir').mkdir()
        (repo / 'dir/x.txt').write_text('x', encoding='utf-8')
        ck(True, 'git stash -u', 'git stash --include-untracked', 'git stash -a', 'git clean -f', 'git clean -fd', 'git clean -xdf', 'git clean -f -- memo.txt', 'git clean --force', why='新しいファイル')
        ck(False, 'git stash', 'git reset --hard', 'git checkout .', 'git clean -n', 'git clean', 'git clean -fdn', 'git clean -f src', 'git clean -fd -e memo.txt -e dir', why='新しいファイルを消さない操作')
        g('checkout', '-qb', 'has')
        g('add', 'memo.txt')
        g('commit', '-qm', '2')
        g('checkout', '-q', 'main')
        (repo / 'memo.txt').write_text('書きかけ', encoding='utf-8')
        ck(True, 'git reset --hard has', 'git checkout -f has', why='移った先にある名前の、新しいファイル')
        # 無視しているファイル
        fresh()
        (repo / 'ignored').mkdir()
        (repo / 'ignored/k').write_text('x', encoding='utf-8')
        ck(True, 'git clean -fdx', 'git stash --all', why='無視しているファイル')
        ck(False, 'git clean -fd', 'git stash -u', why='無視しているファイルは残る')
        # しまってある物
        fresh()
        (repo / 'a.txt').write_text('2\n', encoding='utf-8')
        g('stash')
        ck(True, 'git stash drop', 'git stash clear', why='しまってある書きかけ')
        ck(False, 'git stash', 'git stash pop', why='しまったあと')
        # 設定で、いつも隠す
        fresh()
        (repo / 'a.txt').write_text('2\n', encoding='utf-8')
        g('config', 'rebase.autoStash', 'true')
        ck(True, 'git rebase topic', 'git pull --rebase', why='設定の autoStash')
        ck(False, 'git rebase --no-autostash topic', 'git pull', why='autoStash を使わない')
        # 別の作業ツリー
        fresh()
        g('worktree', 'add', '-q', str(other), 'topic')
        ck(False, f'git worktree remove --force "{other}"', f'cd "{other}" && git stash', why='別の作業ツリーに書きかけが無い')
        (other / 'memo').write_text('x', encoding='utf-8')
        (other / 'a.txt').write_text('2\n', encoding='utf-8')
        ck(True, f'git worktree remove --force "{other}"', 'git worktree remove -f "../other tree"', f'cd "{other}" && git stash', f'git -C "{other}" stash', why='別の作業ツリーの書きかけ')
        ck(False, 'git stash', f'git worktree remove "{other}"', f'(cd "{other}"; ls); git stash', why='書きかけは別の作業ツリーにある')
        # 入力の形・--asks
        def raw(data, *args):
            return subprocess.run([sys.executable, __file__, *args], input=data, capture_output=True)
        for data in (b'', b'x', b'[]', b'{}', b'{"tool_input":{"command":null}}', b'{"tool_input":{"file_path":"x"}}'):
            r = raw(data)
            if r.returncode or r.stdout:
                bad.append(f'関係のない入力で何かを返した: {data}')
        for at, want in ((other, 10), (repo, 0)):
            if raw(json.dumps({'cwd': str(at), 'tool_input': {'command': 'git stash'}}).encode(), '--asks').returncode != want:
                bad.append(f'--asks が {want} でない')
    finally:
        shutil.rmtree(td, ignore_errors=True)
    for b in bad:
        print(f'  NG {b}')
    print('self-test: ' + ('OK' if not bad else f'NG（{len(bad)} 件）'))
    return 1 if bad else 0


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1:]))
