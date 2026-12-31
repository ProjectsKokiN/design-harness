#!/usr/bin/env python3
"""PreToolUse の hook のひな形: **書きかけを消す・隠す git の操作だけ、本人に確認を出す。1人で使う作業ツリーでは、控えを取って進める**（#237・2026-12-24、控えは 2026-12-30）。

同じ作業ツリーで複数の AI が動いているとき、1つが `git stash` すると、ほかの AI の書きかけが丸ごと隠れます。
消したほうにも、消されたほうにも、知らせは出ません。

- 確認を出すのは、**書きかけが実際に残っているときだけ**です。無ければ何も言いません（2026-12-24 ユーザー確定「確認を出す」）
- 誰の書きかけかは分からないので、自分の物でも出ます。確認の文に、件数・名前・最後に変わった時刻を書きます
- 消す・隠す操作なのに、書きかけを調べられなかったとき（場所を読めない・git が答えない）も、黙って通さず確認を出します
- 入れ方と、作業ツリーを分ける手順は `docs/parallel-sessions.md`

## 専用の作業ツリーでは、控えを取って、確認を出さずに進める

次の全部を満たすときだけです。1つでも欠けるか、読めなければ、今までどおり確認を出します（4 だけが欠けるときは、下の「分けて打つ」）。

1. `git worktree add` で作った作業ツリーである（元のリポジトリは、いつも共有とみなす）
2. 基準の時刻より後に、会話の記録（`~/.claude/projects`・`~/.codex`）で、**ほかのセッションにもサブエージェントにも、そこで書いた跡が無い**。
   読むだけの命令と道具は数えない。基準の時刻は、作業ツリーを作った時刻か、この hook が最後に「書きかけが1つも無い」と見た時刻の、新しいほう
3. このセッションには、そこで書いた記録がある
4. 同じ文の中で、消す操作より先に、ほかの命令がファイルを書かない（書いた分は控えに入らないため）。git が無視しているファイルがあるときは、
   移る先の版が先に変わらない（`git fetch && git reset --hard origin/main` など。どのファイルが上書きされるかを、先に選べないため）
5. 本人が画面の前にいる使い方である（`CLAUDE_CODE_ENTRYPOINT` が cli か claude-desktop）。定期実行では今までどおり断られる。Windows では、見分けを確かめていないので、いつも確認を出す
6. 控えが欠けずに取れた。空きが無い・写せない・時間切れ・中に別のリポジトリや submodule がある、などでは取れなかったとみなす

**分けて打つ**: 4 だけが欠けるときは、本人に確認を出さずに断り（deny）、「先の命令」と「消す git の操作」を別々に打つように、AI に返します。
文は1つも動いていないので、何も消えません。分けて打った git の操作は、先に書いた分も入った控えを取って進みます。

`stash drop`・`stash clear` は、stash が全部の作業ツリーで共有なので、いつも確認を出します。

- **置き場所**: `~/.local/state/git-wip-guard/backups/<日時>-<作業ツリーの名前>-<印>/`（`GIT_WIP_BACKUP_DIR` で変えられる。git のリポジトリと Syncthing の共有フォルダの中なら使わない）。
  `files/` は変更した・新しいファイルそのまま、`blobs/` は add した中身、`gitdir/` は index と途中の merge などの記録。git が無視しているファイル（鍵など）は、操作で消えるときだけ入る
- **戻し方**: `--list` で名前を見て `--restore <名前>`。作業ツリーを消したあとや、別の commit に移ったあとは `--to <まだ無い場所>` を付ける。いまある書きかけは上書きせず、止まる。
  merge などの途中で `git checkout --ours <ファイル>` などをしたあとも、その操作が書いた中身を書きかけと数えて止まるので、`--to` で別の場所へ戻す
- **片づけ**: 次に控えを取るとき、14日を過ぎた物を消す。合計が 5GB を超えたら、3日を過ぎた物を古い順に消し、それでも超えるなら控えを取らずに確認を出す

## 見る操作

| 操作 | 失われる・隠れる物 |
|---|---|
| `stash`（push・save）、`--autostash` の付いた pull・rebase・merge | 追跡しているファイルの変更（`-u`・`-a` なら新しいファイルも） |
| `stash drop`・`stash clear` | しまってある書きかけ |
| `reset --hard`・`--merge`、`checkout -f`・`switch -f`・`--discard-changes` | 追跡しているファイルの変更 |
| `checkout -- <場所>`・`checkout <場所>`・`restore`（`--staged` だけの物は除く） | その場所の変更 |
| `clean -f` | 新しいファイル（`git clean -n` で確かめる）。`-ff` なら、中にある別の作業ツリーも |
| `rm -f`・`mv -f`・`checkout-index -f`・`read-tree --reset`・`submodule update --force`・`submodule deinit -f`・`apply -R` | 変更 |
| merge・rebase・cherry-pick・revert・am の `--abort`・`--skip` | 途中の変更 |
| `worktree remove --force` | その作業ツリーの書きかけ |

`cd`・`cd -`・`pushd`・`popd` や `git -C` の行き先、`$(…)`・`bash -c`・`eval`・別名（alias）の中、`xargs` の後ろも見ます。

## 見ていない所

- スクリプトのファイルの中に書いた git、Python などの言語から呼ぶ git、git 以外で消す操作（`rm`・`mv`・上書き保存）
- `ssh` の先・`cd` に失敗したときだけ動く命令（`cd x || …`）の場所
- `git add -A`・`git commit -a` で、ほかの AI の変更を混ぜること（消えはしないので、止めません。作業ツリーを分けて防ぎます）
- `reset`（`--hard` なし）で、add しておいた印が外れること
- `git submodule foreach '…'` の中・`$G stash` のように git の名前そのものが変数の形・`echo "git stash" | sh`
- 同じ文の中で、先に作った物（`git stash pop; git reset --hard`・`echo x > a.txt; git checkout a.txt`）。ほかに書きかけがあれば、確認か「分けて打つ」になります。先に `git add` した新しいファイルは見ます
- スクリプトの引数（`$1`）や `while read` で受け取る場所は読めないので、消す操作（`git worktree remove --force "$1"` など）なら、書きかけが無くても確認が出ます。
  読めないときは確認を出す側に倒す、と決めた動きです
- `git add -A && git commit -m x && git reset --hard` は、先に commit されることまでは見ないので、確認が出ます
- `git clone … && cd 新しい場所 && git reset --hard` は、まだ無い場所へ移れないと読むので、いまの場所の書きかけで確認が出ます
- 確認のあとに、ほかの AI が書いた分
- 専用かどうかの見分けで: 本人がエディタやターミナルで書いた分、名前を書かずに作業ツリーへ移る命令（`for d in */; do cd $d; …`）、基準の時刻より1時間以上前に始めて裏で動き続けている命令、
  スクリプトをファイルに書いて `bash /tmp/run.sh` のように動かした物、`cd …/solo-*` のように名前を `*` で書いた物、許可を1時間以上待ってから書いた物。
  どれも専用とみなして進みます。ファイルは控えに残りますが、書いた AI に知らせは出ません
- `--force` の無い `git worktree remove` で、git が無視しているファイルが一緒に消えること

## 使い方

    （hook として）標準入力に Claude Code の JSON を受け取り、確認・断り・控えの知らせがあるときだけ JSON を返す
    git-wip-guard.py --asks       同じ入力を受け取り、確認か断りなら 10、要らなければ 0 で終わる
                                  （PermissionRequest で自動の許可をしている機体は、これで除く）
    git-wip-guard.py --list       控えの一覧
    git-wip-guard.py --restore <名前> [--to <まだ無い場所>]
    git-wip-guard.py --self-test
"""
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time

SHELLS = {'sh', 'bash', 'zsh', 'dash', 'ksh'}
#: 値を1つ取る、git の本体のオプション
GIT_VALUE = {'-C', '-c', '--git-dir', '--work-tree', '--namespace', '--exec-path', '--super-prefix', '--config-env'}
SUSPECT = re.compile(r'\bgit\b[\s\S]*?\b(?:stash|reset|checkout|switch|restore|clean|rm|abort|skip|autostash|worktree|submodule)\b')
SHOWN = 5
#: `mktemp -d` の答え。いま作ったばかりの場所なので、書きかけは無い
NEWDIR = '/\1mktemp'
#: `$(git rev-parse --show-toplevel)` の答え。いまの場所の、リポジトリの一番上
TOPDIR = '/\1top'
#: for で並べた場所を、いくつまで1つずつ見るか。これより多ければ「読めない」とする
LOOP = 30
#: merge などの途中にだけある記録
MIDWAY = ('MERGE_HEAD', 'CHERRY_PICK_HEAD', 'REVERT_HEAD')


class Unsure(Exception):
    """調べられなかった。黙って通さない。"""


class Apart(Exception):
    """専用の作業ツリーで、文を分ければ控えを取って進める。本人には聞かず、AI に分け方を返す。"""


# ── シェルの文を、命令ごとに分ける ───────────────────────────────

def lex(text):
    """[('cmd', 語の並び, 後ろの区切り) | ('(', None, '') | (')', None, 後ろの区切り)]。語は (字, 中に命令があればその文の並び)。
    出力・入力の行き先（`2>&1`・`> out.log`）は、語に入れない。区切りは ; & | && || と改行（\n）。"""
    out, words, word, inner = [], [], None, []
    quoted, away = False, False            # 引用符か \\ の付いた語か・次の語は行き先か
    heredocs, i, n = [], 0, len(text)

    def end_word():
        nonlocal word, inner, quoted, away
        if word is not None:
            if not away:
                words.append((word, inner))
            elif inner:
                out.append(('cmd', [('', inner)], ';'))        # 行き先の中の命令（> $(…)）は動く
            away = False
        word, inner, quoted = None, [], False

    def end_cmd(sep=';'):
        nonlocal words, away
        end_word()
        if words:
            out.append(('cmd', words, sep))
        elif out and out[-1][0] == ')' and not out[-1][2]:
            out[-1] = (')', None, sep)
        words, away = [], False

    def balanced(k):
        """`$(` の中身と、閉じた次の位置。"""
        depth, j, quote, docs = 1, k, None, []
        while j < n:
            c = text[j]
            if not quote and text.startswith('<<<', j):
                j += 3
                continue
            if not quote and text.startswith('<<', j) and '((' not in text[k:j]:      # ((1 << 2)) は計算
                *mark, j = heredoc_mark(text, j)
                docs.append(mark)
                continue
            if c == '\n' and not quote and docs:       # << の文の中の引用符とかっこは、数えない
                j += 1
                for mark in docs:
                    j = heredoc_end(text, j, *mark)[1]
                docs = []
                continue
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
        word = (word or '') + (NEWDIR if re.fullmatch(r'\s*mktemp\b[^;&|\n]*', body) else
                               TOPDIR if re.fullmatch(r'\s*git\s+rev-parse\s+--show-toplevel\s*(?:2>\s*/dev/null\s*)?', body) else '\0')       # \0 は、中身の分からない字
        return j

    while i < n:
        c = text[i]
        if c == '\\' and i + 1 < n:
            if text[i + 1] != '\n':
                word, quoted = (word or '') + text[i + 1], True
            i += 2
        elif c == "'":
            j = text.find("'", i + 1)
            if j < 0:
                raise Unsure('引用符が閉じていません')
            word, i, quoted = (word or '') + text[i + 1:j], j + 1, True
        elif c == '"':
            word, i, quoted = word or '', i + 1, True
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
            *mark, end = heredoc_mark(text, i)
            heredocs.append((*mark, words))
            i = end
        elif c == '\n':
            end_word()
            i += 1
            for mark, dash, plain, owner in heredocs:
                stop, after = heredoc_end(text, i, mark, dash, plain)
                body, i = text[i:stop], after
                if any(os.path.basename(w) in SHELLS for w, _ in owner):
                    owner.append(('', [body]))      # シェルに渡す文は、命令として読む
            heredocs = []
            end_cmd('\n')
        elif c in ';&|':
            if c == '&' and (text[i - 1:i] in ('>', '<') or text[i + 1:i + 2] == '>'):
                i += 1          # 2>&1 や &> は、区切りではない
                continue
            sep = c * 2 if c in '&|' and text.startswith(c * 2, i) else c
            end_cmd(sep)
            i += len(sep)
        elif c in '()':
            end_cmd()
            out.append((c, None, ''))
            i += 1
        elif c in '<>':
            if word is not None and not quoted and not inner and re.fullmatch(r'\d+|\{\w+\}', word):
                word = None                 # 2> の 2。場所の名前ではない
            end_word()
            m = re.compile(r'<<<|>>|>\||[<>]&|<>|[<>]').match(text, i)
            i = m.end()
            # <(…) と >(…) の中は、命令として読む。シェルに渡す字（bash <<< "…"）も残す
            away = not (text.startswith('(', i) or m[0] == '<<<' and any(os.path.basename(w) in SHELLS for w, _ in words))
        elif c in ' \t\r':
            end_word()
            i += 1
        else:
            word, i = (word or '') + c, i + 1
    end_cmd()
    return out


def heredoc_mark(text, i):
    """`<<` の (終わりの印, `<<-` か, 印に引用符が無いか, 印の次の位置)。"""
    m = re.compile(r"""<<(-?)[ \t]*((?:'[^'\n]*'|"(?:[^"\\\n]|\\.)*"|\\.|[^\s"'\\;&|()<>])+)""").match(text, i)
    if not m:
        raise Unsure('<< の終わりの印を読めません')
    mark = re.sub(r"""'([^']*)'|"([^"]*)"|\\(.)""", lambda x: x[1] or x[2] or x[3] or '', m[2])
    return mark, m[1], mark == m[2], m.end()


def heredoc_end(text, i, mark, dash, plain):
    """i から始まる `<<` の文の、(終わりの印の行の始まり, その行の終わり)。印が無ければ、どちらも文の終わり。
    シェルと同じに、行の全部が印と同じときだけを終わりと読む。字下げは `<<-` のタブだけ。印に引用符が無ければ（plain）、行末の \\ は次の行へ続く。"""
    joined = False
    while i < len(text):
        end = text.find('\n', i)
        end = len(text) if end < 0 else end
        line = text[i:end]
        if not joined and (line.lstrip('\t') if dash else line) == mark:
            return i, end
        joined = plain and (len(line) - len(line.rstrip('\\'))) % 2 == 1
        i = end + 1
    return len(text), len(text)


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
        self.where, self.env, self.cwd, self.added = where, env, cwd, []
        self.targets, self.refs = [], None        # 消す作業ツリー・移る先の版（None は「分からない」）
        # 先に何か書くか・何の操作か読めないか・移る先が、同じ文の中で先に変わるかもしれないか
        self.risky, self.unread, self.shifted = False, False, False

    def ask(self, *args):
        return git(self.where, *args, env=self.env)

    def changed(self, paths=(), untracked=False, ignored=False):
        """書きかけの場所の並び。リポジトリの外なら空。"""
        args = ['status', '--porcelain', '-z', '--no-renames', '--untracked-files=' + ('all' if untracked or ignored else 'no')]
        out = self.ask(*args, *(['--ignored'] if ignored else []), '--', *paths)
        names = [x[3:] for x in (out or '').split('\0') if len(x) > 3]
        if self.added and not untracked and not ignored:
            # 同じ文の中で先に `git add` した新しいファイル。この hook が動くのは、add の前
            # 名前は、どこで調べても一番上からの道。add した場所から調べれば、`cd` や `-C` の書き方が違っても合う
            fresh = {x for at, adds, forced in self.added for x in at.changed(adds, True, forced)}
            names += [x for x in self.changed(paths, True, True) if x in fresh and x not in names]
        return names

    def top(self):
        """リポジトリの一番上。外なら空。"""
        return (self.ask('rev-parse', '--show-toplevel') or '').rstrip('\n')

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
            at = dt.datetime.fromtimestamp(os.stat(os.path.join(self.top(), path)).st_mtime)
            return at.strftime('%m-%d %H:%M')
        except (OSError, Unsure):
            return '消してある'


class Nowhere(Place):
    """どこで動くか読めないとき。何の操作かを見るためだけの、書きかけが必ずある場所。"""

    def ask(self, *args):
        if args[0] == 'config':
            return args[args.index('--default') + 1]
        return 'Would remove ?' if 'clean' in args else '?'

    def changed(self, paths=(), untracked=False, ignored=False):
        return ['?']

    def overwritten(self, ref):
        return ['?']

    def is_ref(self, word):
        return word in ('HEAD', '-') or bool(re.fullmatch(r'[0-9a-f]{7,40}', word))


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
        # f が2つあると、中にある別の作業ツリーやリポジトリも丸ごと消える。下見にも同じ数を渡す
        twice = sum(a.count('f') if re.fullmatch(r'-[a-zA-Z]+', a) else a == '--force' for a in args) > 1
        out = place.ask('-c', 'core.quotePath=false', 'clean', '-n', *(['-ff'] if twice else []), *(a for a in kept if a != '-')) or ''
        return '新しいファイルを消します', [x.removeprefix('Would remove ') for x in out.splitlines() if x.startswith('Would remove ')]
    if sub == 'rm':
        if not flags(args, 'f', ('--force',)) or flags(args, long=('--cached',)):
            return None
        return '書きかけごと消します', place.changed([] if from_file else [*words, *after])
    if sub == 'mv':
        return ('移した先の書きかけを消します', place.changed(words[-1:], untracked=True)) if flags(args, 'f', ('--force',)) and not flags(args, 'n', ('--dry-run',)) else None
    if sub in ('merge', 'rebase', 'cherry-pick', 'revert', 'am') and flags(args, long=('--abort', '--skip')):
        return '途中の変更を消します', place.changed()
    if sub in ('pull', 'rebase', 'merge'):
        auto = flags(args, long=('--autostash',))
        rebasing = sub == 'rebase' or sub == 'pull' and (flags(args, 'r', ('--rebase',)) or not flags(args, long=('--no-rebase',))
                                                   and (place.ask('config', '--default', 'false', 'pull.rebase') or '').strip() not in ('false', ''))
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
        there = place.targets = [Place(['-C', tree_at(place, p)], place.env, place.cwd) for p in [*words[1:], *after]]
        return '作業ツリーごと書きかけを消します', [x for t in there for x in t.changed(untracked=True)]
    return None


def tree_at(place, name):
    """`worktree remove 名前` の場所。git は、場所の終わりの部分だけの名前（../wt/a を a）も受け取る。"""
    path = os.path.join(place.cwd, os.path.expanduser(name))
    if not os.path.isdir(path):
        trees = [x[9:] for x in (place.ask('worktree', 'list', '--porcelain') or '').split('\n') if x.startswith('worktree ')]
        path = next((x for x in trees if x.endswith('/' + name.strip('/'))), path)
    return path


def moves_to(place, sub, rest):
    """この操作で移る先の版の並び。None なら、git が無視しているファイルも全部消えるかもしれない。"""
    if None in rest or sub not in ('reset', 'checkout', 'switch', 'restore', 'stash', 'rm', 'clean'):
        return None
    if sub == 'stash' and flags(rest, 'a', ('--all',)) or sub == 'clean' and flags(rest, 'xX'):
        return None
    names = ['@{-1}' if a == '-' else re.sub(r'^(?:--source=|-s)', '', a) for a in rest]
    return [a for a in names if a and not a.startswith('-') and place.is_ref(a)]


def moving(place, sub, rest):
    """いまの commit ではない版の中身を、持ってくる操作か。言い切れなければ、そうだとみなす。"""
    if sub not in ('reset', 'checkout', 'switch', 'restore'):
        return False
    if None in rest:
        return True
    if sub == 'restore':
        return flags(rest, 's', ('--source',))
    names = split_paths(without_values(sub, rest))[0]
    if sub != 'reset' and flags(rest, 'bBcC', ('--orphan', '--create', '--force-create')):
        names = names[1:]           # 新しい枝の名前
    try:
        return any(a not in ('HEAD', '@') and not exists(place, [a]) for a in names)
    except Unsure:
        return True


def shifts(sub, rest):
    """枝や HEAD の指す先を変える操作か（reset・checkout・switch は moving で見る）。"""
    known = rest_known(rest)
    return (sub in ('fetch', 'push', 'commit') or sub == 'remote' and 'update' in known
            or sub in ('branch', 'tag') and flags(known, 'fmMC', ('--force', '--move')))


def exists(place, paths):
    """`checkout 名前` の名前が、枝ではなく場所か。"""
    return bool(place.ask('ls-files', '-z', '--', *paths))


# ── 1つの命令を見る ───────────────────────────────────────────

class Look:
    def __init__(self, cwd):
        self.found, self.cwd, self.vars = [], cwd, {}
        self.old, self.dirs = os.environ.get('OLDPWD'), []      # cd - の行き先・pushd で積んだ場所
        self.added = []                                         # この文の中で add した場所
        self.risky, self.cleaned = False, set()                 # 控えに無い中身を、先に書いたかもしれないか・印を見た場所
        self.shifted = False                                    # 枝や HEAD の指す先を、先に変えたかもしれないか

    def state(self):
        return self.cwd, dict(self.vars), self.old, list(self.dirs)

    def back(self, was, unsure=False):
        """was の所へ戻る。unsure は、シェルの種類で戻るかどうかが変わるとき（場所が違えば「読めない」にする）。"""
        if unsure and was[0] != self.cwd:
            was = (None, *was[1:])
        self.cwd, self.vars, self.old, self.dirs = was[0], dict(was[1]), was[2], list(was[3])

    def move(self, words):
        """cd・pushd・popd。"""
        name, to = words[0], [w for w in words[1:] if not re.fullmatch(r'-[A-Za-z]+|--', w)]
        if name == 'popd' or name == 'pushd' and (not to or re.fullmatch(r'[+-]\d+', to[0])):
            if to and re.fullmatch(r'[+-]\d+', to[0]) or not self.dirs:
                self.cwd = None if to else self.cwd         # 番号で選ぶ形は読まない。積んだ物が無ければ、動かない
                return
            there = self.dirs.pop()
            if name == 'pushd':
                self.dirs.append(self.cwd)
            self.old, self.cwd = self.cwd, there
            return
        there = self.old if to[:1] == ['-'] else self.value(to[0]) if to else os.path.expanduser('~')
        goal = None if there is None or self.cwd is None and not os.path.isabs(there) else os.path.normpath(os.path.join(self.cwd or '', there))
        if goal is None or goal.startswith(NEWDIR) or os.path.isdir(goal):     # 無い場所へは移れない。`cd 無い; git stash` は、いまの場所で動く
            if name == 'pushd':
                self.dirs.append(self.cwd)
            self.old, self.cwd = self.cwd, goal

    def value(self, word):
        """変数と ~ を開く。分からない物が残れば None。"""
        def one(m):
            name = m[1] or m[2]
            if name in ('PWD', 'OLDPWD'):
                return (self.cwd if name == 'PWD' else self.old) or '\0'
            return self.vars.get(name, os.environ.get(name, '\0'))
        if TOPDIR in word:
            word = word.replace(TOPDIR, self.cwd and Place(['-C', self.cwd], {}, self.cwd).top() or '\0')
        out = os.path.expanduser(re.sub(r'\$(?:(\w+)|\{(\w+)\})', one, word))
        return None if '\0' in out or '$' in out else out

    def text(self, text, depth=0):
        if depth > 6:
            raise Unsure('命令の入れ子が深すぎます')
        self.run(lex(text), depth)

    def run(self, toks, depth):
        stack, blocks, piped, was, i = [], [], False, None, -1
        while i + 1 < len(toks):
            i += 1
            kind, words, sep = toks[i]
            if not piped:
                was = self.state()                          # この並び（a | b | c）の始まりの場所
            if kind == '(':
                stack.append((self.state(), piped, was))
                piped = False
                continue
            if kind == ')':
                self.risky |= toks[i - 1][0] == '('             # 関数の定義。中の命令が、いつ動くか分からない
                if stack:
                    here, piped, was = stack.pop()
                    self.back(here)
            else:
                heads = [w for w, _ in words]
                while heads and heads[0] in OPENS | MIDDLE:
                    if heads[0] in OPENS:
                        blocks.append((piped, was))
                        piped = False
                        was = self.state()
                    self.risky |= heads[0] in ('while', 'until')     # 2周目の前に、中の命令が書いているかもしれない
                    if heads[0] in ('for', 'case', 'select'):
                        was_at, i = i, self.each(toks, i, heads, depth)
                        self.risky |= heads[0] != 'case' and i == was_at
                        break
                    heads = heads[1:]
                for _, inner in words:
                    for body in inner:
                        here = self.state()
                        self.text(body, depth + 1)
                        self.back(here)
                self.command([w for w, _ in words], depth, sep)
                if heads and heads[0] in CLOSES and blocks:
                    piped, was = blocks.pop()
            # `cd x | cat`・`cd x &` は、別のシェルの中で動く。並びの最後（`ls | cd x`）は、シェルの種類で変わる
            if sep in ('|', '&'):
                self.back(was)
            elif piped:
                self.back(was, unsure=True)
            piped = sep == '|'

    def each(self, toks, i, heads, depth):
        """`for r in a b; do …; done` の中を、並べた値ごとに見る。見たら done の手前、読めない並びなら i のまま。"""
        values = [self.value(w) for w in heads[3:]] if heads[0] == 'for' and heads[2:3] == ['in'] else []
        if not values or len(values) > LOOP or any(v is None or re.search(r'[*?\[{]', v) for v in values):
            if len(heads) > 1:
                self.vars[heads[1]] = '\0'
            return i
        level, j = 1, i
        while level:
            j += 1
            if j == len(toks):
                return i
            words = [w for w, _ in toks[j][1] or []]
            while words and words[0] in MIDDLE | {'{', 'if'}:
                words = words[1:]
            level += (words[:1] in (['for'], ['while'], ['until'], ['select'])) - (words[:1] == ['done'])
        for v in values:
            self.vars[heads[1]] = v
            self.run(toks[i + 1:j], depth)
        return j - 1

    def command(self, words, depth, sep=';'):
        self.one(words, depth, sep)
        self.risky |= not calm(words, GIT_KEEPS)

    def one(self, words, depth, sep):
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
        if words[0] in ('builtin', 'command') and words[1:2] and words[1] in ('cd', 'pushd', 'popd'):
            words = words[1:]
        if words[0] in ('cd', 'pushd', 'popd'):
            self.move(words)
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
                self.risky |= i > 0 and os.path.basename(words[0]) not in WRAPS
                fed = any(os.path.basename(x) in ('xargs', 'find', 'parallel') for x in words[:i])
                self.git(words[i + 1:] if name == 'git' else [name[4:], *words[i + 1:]], env, depth, fed, sep)
                return

    def git(self, args, env, depth, fed=False, sep=';'):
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
            place.unread = True
            self.found.append(('git', '書きかけを消すかもしれません（変数の中身を読めません）', place.changed(untracked=True), place))
            return
        else:
            raise Unsure('git の何の操作かを読めません')
        sub, rest = args[0], [None if re.search(r'\{.*,.*\}', a) else self.value(a) for a in args[1:]]     # {a,b} は開けない
        if fed and sub in ('checkout', 'restore', 'rm'):
            rest = [*(a if a and a.startswith('-') else None for a in rest), None]      # 場所は、ほかの命令から渡される
        shifted, self.shifted = self.shifted, self.shifted or shifts(sub, rest)
        if cwd is None or None in keep.values():
            # 先に操作の種類を見る。書きかけがあっても消さない操作なら、場所を読めなくても通す
            nowhere = Nowhere([], {}, '')
            known = [a for a in rest if a is not None]
            if (lost(nowhere, sub, known) if None not in rest else lost_any(nowhere, sub, rest)) if sub in KNOWN else SUSPECT.search('git ' + ' '.join(args)):
                raise Unsure('git がどこで動くかを読めません')
            return
        place = Place(['-C', cwd, *where], keep, cwd)
        if cwd not in self.cleaned and not where and not keep:
            self.cleaned.add(cwd)
            mark_clean(cwd)
        if sub in ('add', 'stage') and not flags(rest_known(rest), 'nu', ('--dry-run', '--update')):
            read = rest_known(rest)
            words, after, _ = split_paths(read)
            every = fed or None in rest or flags(read, long=('--pathspec-from-file',)) or not [*words, *after]
            self.added.append((place, [] if every else [*words, *after], flags(read, 'f', ('--force',))))
            return
        if sub == 'commit' and sep == '&&':
            self.added = [x for x in self.added if x[0].top() != place.top()]     # 失敗すれば、後ろは動かない
            return
        place.added = [x for x in self.added if x[0].top() == place.top()] if self.added else []
        alias = (place.ask('config', '--default', '', 'alias.' + sub) or '').strip() if sub not in KNOWN and re.fullmatch(r'[\w-]+', sub) else ''
        if alias:
            here = self.cwd
            self.cwd = cwd
            self.text(alias[1:] if alias.startswith('!') else 'git ' + ' '.join([alias, *args[1:]]), depth + 1)
            self.cwd = here
            return
        moves = moving(place, sub, rest)
        self.shifted |= moves
        unread = None in rest
        got = lost(place, sub, ['.' if a is None else a for a in rest]) if not unread else lost_any(place, sub, rest)
        if got and (got[1] or place.targets):
            place.risky, place.unread, place.shifted = self.risky, sub == 'submodule', shifted and moves
            place.refs = moves_to(place, sub, rest)
            self.found.append((f'git {sub}', got[0], got[1], place))


OPENS, MIDDLE, CLOSES = {'{', 'if', 'while', 'until', 'for', 'case', 'select'}, {'then', 'do', 'else', 'elif', '!', 'time'}, {'}', 'fi', 'done', 'esac'}


def rest_known(rest):
    return [a for a in rest if a is not None]


KNOWN = {'stash', 'reset', 'mv', 'checkout', 'switch', 'restore', 'clean', 'rm', 'merge', 'rebase', 'cherry-pick', 'revert', 'am', 'pull',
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


# ── 専用の作業ツリーなら、控えを取って進める ──────────────────────────────

#: 中身を変えない命令。ここに無い物は「何か書くかもしれない」とみなす
READS = set('cd pushd popd ls cat head tail wc grep egrep rg echo printf find diff cmp stat test [ [[ pwd sort uniq cut tr sleep date du file which '
            'basename dirname realpath true false jq shasum md5 : exit sed set wait gh'.split())
WRAPS = {'command', 'builtin', 'env', 'timeout', 'nohup', 'nice', 'xargs', 'time', 'find'}
GIT_READS = {'status', 'log', 'diff', 'show', 'rev-parse', 'ls-files', 'ls-tree', 'cat-file', 'describe', 'blame', 'grep', 'shortlog', 'rev-list',
             'merge-base', 'show-ref', 'for-each-ref', 'remote', 'fetch', 'push', 'branch', 'name-rev'}
#: 消す操作の前にあっても、控えに無い中身を作らない操作（消す操作そのものは、控えを取ってから動く）
GIT_KEEPS = GIT_READS | {'add', 'stage', 'commit', 'config', 'tag', 'stash', 'reset', 'checkout', 'switch', 'restore', 'clean', 'rm', 'mv', 'worktree'}
#: 書かない道具（ほかのセッションの記録を読むとき）
QUIET_TOOLS = {'Read', 'Grep', 'Glob', 'LS', 'SendMessage', 'Agent', 'Task', 'ToolSearch', 'Skill', 'WebFetch', 'WebSearch', 'TodoWrite',
               'AskUserQuestion', 'SendUserFile', 'EnterPlanMode', 'ExitPlanMode', 'MarkChapter', 'ReportFindings'}
#: 本人が画面の前にいる使い方。これ以外（`claude -p` の定期実行など）では、いつも確認の側（＝断られる）
ATTENDED = {'cli', 'claude-desktop'}
KEEP_DAYS, KEEP_BYTES, ONE_BYTES, SPARE_BYTES = 14, 5 << 30, 3 << 30, 1 << 30
SECONDS = 40            # hook の時間切れ（60 秒）では、操作が黙って進む。その前に、自分であきらめて確認を出す
LOOKBACK = 3600         # 基準の時刻より前に始まって、まだ終わっていない命令を探す幅
STAMP = 'git-wip-guard-clean'
STARTED = time.monotonic()


def left():
    s = SECONDS - (time.monotonic() - STARTED)
    if s <= 0:
        raise Unsure('時間内に終わりませんでした')
    return s


def raw(top, *args, feed=None):
    """git の答え（バイト列）。失敗したら Unsure。"""
    try:
        r = subprocess.run(['git', '-C', top, *args], input=feed, capture_output=True, timeout=left(), env={**os.environ, 'GIT_OPTIONAL_LOCKS': '0', 'LC_ALL': 'C'})
    except (OSError, subprocess.TimeoutExpired) as e:
        raise Unsure(f'git が答えません（{type(e).__name__}）') from e
    if r.returncode:
        raise Unsure(f'git が答えません: {r.stderr.decode("utf-8", "replace").strip()[:120]}')
    return r.stdout


def listed(out):
    return [os.fsdecode(x) for x in out.split(b'\0') if x]


def calm(words, gits):
    """この命令が、ファイルの中身を変えないと言い切れるか。gits は、許す git の操作。"""
    while words and (re.match(r'^\w+=', words[0]) or words[0] in MIDDLE | CLOSES | {'{', 'if', 'while', 'until', 'export'}):
        words = words[1:]
    if not words or words[0] in ('for', 'case', 'select'):
        return True
    name = os.path.basename(words[0])
    if name in WRAPS and any(os.path.basename(w) == 'git' for w in words):
        while os.path.basename(words[0]) != 'git':
            words = words[1:]
        name = 'git'
    elif name in WRAPS - {'find'}:
        words = words[1:]
        while words and re.match(r'-|\d|\w+=', words[0]):
            words = words[1:]
        return calm(words, gits)
    if name == 'git':
        words = words[1:]
        while words and words[0].startswith('-'):
            words = words[2 if words[0] in GIT_VALUE else 1:]
        if words[:1] == ['stash']:
            return 'stash' in gits and words[1:2] not in (['pop'], ['apply'], ['branch']) or words[1:2] in (['list'], ['show'])
        return not words or words[0] in gits and not any(w.startswith('--output') for w in words) or words[:2] in (['worktree', 'list'], ['worktree', 'add'])
    if name == 'find':
        return not any(re.match(r'-(delete|exec|ok|fprint|fls)', w) for w in words)
    if name == 'sed':
        return not any(re.match(r'-[a-zA-Z]*i|--in-place', w) or re.search(r'\bw\s', w) for w in words[1:])
    return name in READS and not (name == 'sort' and any(w.startswith(('-o', '--output')) for w in words))


def no_heredocs(text):
    return re.sub(r'((?<!<)<<(-)?[ \t]*(["\']?)\\?([^\s"\'\\;&|()<>]+)\3[^\n]*)\n(?:[\s\S]*?\n)??(?(2)\t*)\4(?=\n|\Z)', r'\1', text)


def writes_out(text, name):
    """出力の行き先に、作業ツリーの中かもしれない物があるか。言い切れない物は、あるとみなす。"""
    for to in re.findall(r'>[>|]?[ \t]*("[^"\n]*"|\'[^\'\n]*\'|[^\s;|()<>]*)', no_heredocs(text)):
        to = to.strip('"\'')
        if to == '/dev/null' or re.fullmatch(r'&[\d-]*', to) or re.match(r'/dev/null&', to):
            continue
        if not to.startswith(('/', '~/')) or '$' in to or '..' in to or named(name, to):
            return True
    return False


def only_reads(text, name):
    def look(text, depth):
        return depth < 6 and all(kind != 'cmd' or calm([w for w, _ in words], GIT_READS) and all(look(b, depth + 1) for _, inner in words for b in inner)
                                 for kind, words, _ in lex(text))
    try:
        return not writes_out(text, name) and look(text, 0)
    except Unsure:
        return False


def named(name, text):
    return bool(re.search(rf'(?<![\w.-]){re.escape(name)}(?![\w-]|\.\w)', text))


def linked(at):
    """at を含む、`git worktree add` で作った作業ツリーの (一番上, その管理の場所)。元のリポジトリ・submodule・リポジトリの外なら None。"""
    at = os.path.realpath(at)
    while not os.path.lexists(os.path.join(at, '.git')):
        if os.path.dirname(at) == at:
            return None
        at = os.path.dirname(at)
    if not os.path.isfile(os.path.join(at, '.git')):
        return None
    gitdir, common = (os.path.realpath(os.fsdecode(raw(at, 'rev-parse', '--path-format=absolute', x)).rstrip('\n')) for x in ('--git-dir', '--git-common-dir'))
    return (at, gitdir) if os.path.dirname(gitdir) == os.path.join(common, 'worktrees') else None


def mark_clean(at):
    """書きかけの無い作業ツリーに、「この時刻には何も無かった」と印を付ける。これより前に居た AI の物は、もう残っていない。"""
    try:
        got = linked(at)
        now = time.time()
        if got and not raw(got[0], 'status', '--porcelain', '-z', '--untracked-files=all', '--ignore-submodules=none'):
            part = os.path.join(got[1], f'{STAMP}.{os.getpid()}')
            with open(part, 'w', encoding='ascii') as f:
                f.write(repr(now))
            os.replace(part, os.path.join(got[1], STAMP))
    except (OSError, Unsure):
        pass            # 印が無ければ、確認の側に倒れるだけ


def since(gitdir, ignored):
    """ほかの AI の物が残っていないと言える、いちばん新しい時刻。作った時刻か、上の印。"""
    born = os.stat(os.path.join(gitdir, 'commondir')).st_mtime
    if ignored:
        return born         # 印は、git が無視しているファイルまでは見ていない
    try:
        with open(os.path.join(gitdir, STAMP), encoding='ascii') as f:
            return max(born, min(float(f.read()), time.time()))
    except (OSError, ValueError):
        return born


def config_home():
    return os.environ.get('CLAUDE_CONFIG_DIR') or os.path.expanduser('~/.claude')


def stamp_of(t):
    return dt.datetime.fromtimestamp(t, dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%f')[:-3] + 'Z'


WHEN = re.compile(rb'"timestamp":"(\d{4}-\d\d-\d\dT[\d:.]+Z)"')


def tail(path, after):
    """記録の、after より後ろ（後ろから読む）。"""
    with open(path, 'rb') as f:
        at, parts = f.seek(0, 2), []
        while at:
            left()
            size = min(at, 8 << 20)
            at -= size
            f.seek(at)
            parts.append(f.read(size))
            times = WHEN.findall(parts[-1])
            if times and max(times) < after:
                break
    body = b''.join(reversed(parts))
    return body[body.find(b'\n') + 1:] if at else body          # 途中から読んだ1行目は、欠けているので捨てる


def alone(top, gitdir, data, ignored):
    """この作業ツリーに、基準の時刻より後で書いたのが自分だけなら None。そうでなければ、その理由。"""
    start = since(gitdir, ignored)
    days = 30
    try:
        with open(os.path.join(config_home(), 'settings.json'), encoding='utf-8') as f:
            days = min(days, int(json.load(f).get('cleanupPeriodDays', days)))
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    if time.time() - start > (days - 2) * 86400:
        return '古い作業ツリーで、会話の記録がもう残っていないかもしれません'
    name, session, agent = os.path.basename(top), str(data.get('session_id') or ''), data.get('agent_id')
    me = f'agent-{str(agent).removeprefix("agent-")}' if agent else session
    if not session:
        return 'どのセッションか分かりません'
    branch = os.fsdecode(raw(top, 'rev-parse', '--abbrev-ref', 'HEAD')).strip()
    rx = re.compile(rf'(?<![\w/.-])(?:refs/heads/|(?:refs/remotes/)?origin/)?{re.escape(branch)}(?![\w/.-])') if '/' in branch else None
    after, begin, key = stamp_of(start - LOOKBACK).encode(), stamp_of(start), name.encode()
    escaped = json.dumps(name)[1:-1].encode()
    homes = {os.path.join(config_home(), 'projects')}
    if data.get('transcript_path'):
        homes.add(os.path.dirname(os.path.dirname(os.path.expanduser(str(data['transcript_path'])))))
    mine = False
    for home, codex in [*((h, False) for h in homes), *((os.path.expanduser(f'~/.codex/{x}'), True) for x in ('sessions', 'archived_sessions'))]:
        for at, _, files in os.walk(home):
            for file in files:
                path = os.path.join(at, file)
                if not file.endswith('.jsonl') or os.stat(path).st_mtime < start - 1:
                    continue
                body, own = tail(path, after), file == me + '.jsonl'
                if key not in body and escaped not in body:
                    continue
                for line in body.split(b'\n'):
                    if key not in line and escaped not in line:
                        continue
                    if codex:
                        t = WHEN.search(line)
                        if not t or t[1] >= after:
                            return '別の道具（Codex）のセッションの記録に、この作業ツリーが出てきます'
                        continue
                    if used(line, body, name, rx, begin, after.decode(), None if not own else data.get('tool_use_id')):
                        if not own:
                            return 'ほかのセッション（かサブエージェント）が、ここで書いた跡があります'
                        mine = True
    return None if mine else 'この書きかけを、このセッションが書いた記録がありません'


def used(line, body, name, branch, begin, after, current):
    """記録の1行が、この作業ツリーに書いたかもしれない道具の呼び出しか。"""
    try:
        d = json.loads(line)
        content = (d.get('message') or {}).get('content') if isinstance(d.get('message'), dict) else None
        calls = [c for c in content if isinstance(c, dict) and c.get('type') == 'tool_use'] if isinstance(content, list) else []
    except (ValueError, AttributeError):
        return b'"tool_use"' in line            # 書いている途中などで読めない行
    inside = f'/{name}/' in str(d.get('cwd') or '') + '/'
    for c in calls:
        if current and c.get('id') == current:
            continue
        tool, given = str(c.get('name')), c.get('input') if isinstance(c.get('input'), dict) else {}
        if tool in QUIET_TOOLS or tool.startswith('mcp__ccd_') or tool == 'mcp__terminal__read_terminal':
            continue
        if tool in ('Edit', 'Write', 'NotebookEdit', 'MultiEdit'):
            hit = f'/{name}/' in str(given.get('file_path') or given.get('notebook_path') or '/' + name + '/')
        elif tool == 'Bash':
            text = str(given.get('command') or '')
            seen = branch.sub('', text) if branch else text
            hit = (inside or named(name, seen)) and not only_reads(text, name)
        else:
            hit = inside or named(name, json.dumps(given, ensure_ascii=False))
        if not hit:
            continue
        at = str(d.get('timestamp') or '9')
        if at >= begin or given.get('run_in_background') and at >= after:
            return True
        if at >= after:             # 基準の時刻より前に始まった物は、終わった時刻で見る
            k = body.find(b'"tool_use_id":"' + str(c.get('id')).encode() + b'"')
            end = body[body.rfind(b'\n', 0, k) + 1:(body.find(b'\n', k) + 1 or len(body) + 1) - 1] if k >= 0 else b''
            t = WHEN.search(end)
            if not t or t[1].decode() >= begin:
                return True
    return False


# ── 控え ───────────────────────────────────────────────

def backup_home():
    return os.environ.get('GIT_WIP_BACKUP_DIR') or os.path.expanduser('~/.local/state/git-wip-guard/backups')


def safe_home():
    """控えの置き場所。git と Syncthing の中なら使わない（控えには、鍵などの秘密のファイルも入る）。"""
    home = os.path.realpath(backup_home())
    os.makedirs(home, mode=0o700, exist_ok=True)
    os.chmod(home, 0o700)
    at = home
    while True:
        for mark, what in (('.git', 'git のリポジトリ'), ('.stfolder', 'Syncthing の共有フォルダ')):
            if os.path.lexists(os.path.join(at, mark)):
                raise Unsure(f'控えの置き場所が {what}の中にあります')
        if os.path.dirname(at) == at:
            return home
        at = os.path.dirname(at)


def backups():
    """[(場所, 中身の記録)] 新しい順。この道具が最後まで書いた物だけ。"""
    home, out = backup_home(), []
    for x in sorted(os.listdir(home), reverse=True) if os.path.isdir(home) else []:
        try:
            with open(os.path.join(home, x, 'info.json'), encoding='utf-8') as f:
                info = json.load(f)
            if info.get('format') == 1:
                out.append((os.path.join(home, x), info))
        except (OSError, ValueError, AttributeError):
            continue
    return out


def tidy():
    """古い控えを消す。14日を過ぎた物と、合計が 5GB を超えたときは3日を過ぎた物を古い順に。"""
    all_, now = backups(), time.time()
    total = sum(i['bytes'] for _, i in all_)
    for at, info in reversed(all_):
        age = (now - info['made']) / 86400
        if age > KEEP_DAYS or total > KEEP_BYTES and age > 3:
            shutil.rmtree(at, ignore_errors=True)
            total -= info['bytes']
    for x in os.listdir(backup_home()):         # 途中で止まった控え
        at = os.path.join(backup_home(), x)
        if x.startswith('.part-') and now - os.lstat(at).st_mtime > 86400:
            shutil.rmtree(at, ignore_errors=True)
    return total


def clone(src, dst):
    """写す。Mac の APFS なら、場所を取らない写し（clonefile）。"""
    if sys.platform == 'darwin':
        try:
            if CLIB().clonefile(os.fsencode(src), os.fsencode(dst), 1) == 0:
                return
        except (OSError, AttributeError):
            pass
    shutil.copy2(src, dst, follow_symlinks=False)


def CLIB(kept=[]):          # noqa: B006  1回だけ読む
    if not kept:
        import ctypes
        kept.append(ctypes.CDLL(None))
    return kept[0]


def in_danger(top, refs):
    """refs の版に移ると上書きされる、git が無視しているファイル。"""
    names = listed(raw(top, 'ls-files', '-z', '-o', '-i', '--exclude-standard'))
    if not names:
        return []
    there = {x for r in refs for x in listed(raw(top, 'ls-tree', '-r', '-z', '--name-only', '--full-tree', r))}
    dirs = {x[:i] for x in there for i, c in enumerate(x) if c == '/'}
    return [x for x in names if x in there or x in dirs or any(x[:i] in there for i, c in enumerate(x) if c == '/')]


def contents(top, gitdir, refs):
    """控えに入れる物。refs が None なら、git が無視しているファイルも全部。"""
    if raw(top, 'rev-parse', '--shared-index-path').strip():
        raise Unsure('index が2つに分かれています')
    if any(x[:1].islower() or x[:1] == 'S' for x in listed(raw(top, 'ls-files', '-v', '-z'))):
        raise Unsure('変更を見ない印（assume-unchanged・skip-worktree）の付いたファイルがあります')
    if os.path.isdir(os.path.join(gitdir, 'modules')):
        raise Unsure('submodule があります')
    head = raw(top, 'rev-parse', '--verify', 'HEAD^{commit}').decode().strip()
    names = [os.fsdecode(x[3:]) for x in raw(top, 'status', '--porcelain', '-z', '--no-renames', '--untracked-files=all', '--ignore-submodules=none').split(b'\0') if len(x) > 3]
    names += listed(raw(top, 'ls-files', '-z', '-o', '-i', '--exclude-standard')) if refs is None else in_danger(top, ['HEAD', *refs])
    files, gone, size = [], [], 0
    for x in sorted(set(names)):
        path = os.path.join(top, x)
        try:
            s = os.lstat(path)
        except (FileNotFoundError, NotADirectoryError):
            gone.append(x)
            continue
        if x.endswith('/') or stat.S_ISDIR(s.st_mode) and raw(top, 'ls-files', '-s', '-z', '--', ':(top,literal)' + x).startswith(b'160000'):
            raise Unsure('中に別のリポジトリ（作業ツリーか submodule）があります')
        if stat.S_ISDIR(s.st_mode):
            gone.append(x)              # ファイルを消して、同じ名前のフォルダを作った
            continue
        if not (stat.S_ISREG(s.st_mode) or stat.S_ISLNK(s.st_mode)):
            raise Unsure('写せない種類のファイルがあります')
        files.append([x, s.st_size, s.st_mtime_ns, s.st_ctime_ns])
        size += s.st_size
    blobs = {}
    for x in raw(top, 'diff-index', '--cached', '--raw', '-z', '--no-renames', '--no-abbrev', 'HEAD').split(b'\0')[:-1]:
        if x.startswith(b':'):
            entry = x.split()
            last = entry[3].decode() if entry[1] != b'160000' else ''
        else:
            blobs[os.fsdecode(x)] = last
    unmerged = {x.split()[1].decode() for x in raw(top, 'ls-files', '-u', '-z').split(b'\0') if x}
    with open(os.path.join(gitdir, 'index'), 'rb') as f:
        index = hashlib.sha256(f.read()).hexdigest()
    mark = hashlib.sha256(json.dumps([head, index, files, gone]).encode()).hexdigest()
    return {'head': head, 'files': files, 'gone': gone, 'staged': blobs, 'unmerged': sorted(unmerged), 'bytes': size, 'index': index, 'mark': mark}


def whole(at, info):
    """控えが、書いたときのまま全部あるか。"""
    try:
        return all(os.lstat(os.path.join(at, 'files', x[0])).st_size == x[1] for x in info['files']) and os.path.isfile(os.path.join(at, 'gitdir', 'index'))
    except OSError:
        return False


def room(what):
    """控えの置き場所。入りきらなければ Unsure。"""
    home = safe_home()
    if what['bytes'] > ONE_BYTES or tidy() + what['bytes'] > KEEP_BYTES:
        raise Unsure('控えが大きすぎます')
    if shutil.disk_usage(home).free < what['bytes'] + SPARE_BYTES:
        raise Unsure('ディスクの空きが足りません')
    return home


def back_up(top, gitdir, what, data, command):
    """控えを取って、その場所を返す。少しでも欠けたら Unsure か OSError。"""
    home = room(what)
    part = tempfile.mkdtemp(prefix='.part-', dir=home)
    try:
        os.mkdir(os.path.join(part, 'files'))
        for x, size, mtime, ctime in what['files']:
            left()
            src, dst = os.path.join(top, x), os.path.join(part, 'files', x)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            clone(src, dst)
            s = os.lstat(src)
            if (s.st_size, s.st_mtime_ns, s.st_ctime_ns) != (size, mtime, ctime) or os.lstat(dst).st_size != size:
                raise Unsure('写している間に、ファイルが変わりました')
        os.mkdir(os.path.join(part, 'blobs'))
        ids = sorted({x for x in [*what['staged'].values(), *what['unmerged']] if x.strip('0')})
        out, at = raw(top, 'cat-file', '--batch', feed='\n'.join(ids).encode() + b'\n') if ids else b'', 0
        if len(out) > ONE_BYTES:
            raise Unsure('控えが大きすぎます')
        for x in ids:
            line, at = out[at:out.index(b'\n', at)], out.index(b'\n', at) + 1
            if line.split()[1:2] != [b'blob']:
                raise Unsure('add した中身を読めません')
            n = int(line.split()[2])
            with open(os.path.join(part, 'blobs', x), 'wb') as f:
                f.write(out[at:at + n])
            at += n + 1
        shutil.copytree(gitdir, os.path.join(part, 'gitdir'), symlinks=True, ignore=shutil.ignore_patterns('modules', '*.lock', STAMP + '*'))
        with open(os.path.join(part, 'gitdir', 'index'), 'rb') as f:
            if hashlib.sha256(f.read()).hexdigest() != what['index']:
                raise Unsure('写している間に、index が変わりました')
        info = {'format': 1, 'made': time.time(), 'tree': top, 'common': os.path.dirname(os.path.dirname(gitdir)), 'session': str(data.get('session_id')),
                'command': hashlib.sha256(command.encode('utf-8', 'surrogatepass')).hexdigest(), **what, 'bytes': what['bytes'] + len(out)}
        with open(os.path.join(part, 'info.json'), 'w', encoding='utf-8') as f:
            json.dump(info, f)
            f.flush()
            os.fsync(f.fileno())
        final = os.path.join(home, f'{dt.datetime.now():%Y%m%d-%H%M%S}-{os.path.basename(top)}-{os.path.basename(part)[6:]}')
        os.rename(part, final)
        return final
    except BaseException:
        shutil.rmtree(part, ignore_errors=True)
        raise


def keep(found, data, command):
    """(控えの場所の並び, None) か、(None, 確認の文に足す理由)。理由が '' なら、専用の作業ツリーの話ではないか、残す物が無い。
    文を分ければ進めるときは Apart。"""
    try:
        return try_keep(found, data, command)
    except (Unsure, OSError, shutil.Error, ValueError, KeyError) as e:
        return None, f'控えを取れませんでした（{e if isinstance(e, Unsure) else type(e).__name__}）'


def try_keep(found, data, command):
    if os.environ.get('CLAUDE_CODE_ENTRYPOINT') not in ATTENDED or os.environ.get('CLAUDE_CODE_SESSION_ATTENDED', '1') != '1':
        return None, ''         # 定期実行など。今までどおり
    if os.name == 'nt':
        return None, ''         # Windows は場所の書き方が違い、見分けを確かめていない
    trees, shifted = {}, set()
    for _, _, _, place in found:
        for at in place.targets or [place]:
            got = linked(at.where[1])
            if not got or place.targets and got[0] != os.path.realpath(at.where[1]):
                return None, ''
            refs = trees.setdefault(got, [])
            trees[got] = None if refs is None or place.refs is None else [*refs, *place.refs]
            shifted |= {got} if place.shifted else set()
    for _, what, names, place in found:
        if what[:2] == 'しま':
            return None, 'しまった書きかけ（stash）は、同じリポジトリの全部の作業ツリーで共有しています'
        if names and place.unread:
            return None, '何の操作かを読めません'
        if place.where[:1] != ['-C'] or set(place.where[2:]) - {'--no-pager', '-P'} or place.env:
            return None, 'git の動く場所が、オプションか環境変数で変えてあります'
    if re.search(r'\bGIT_(?:DIR|WORK_TREE|INDEX|COMMON|OBJECT|ALTERNATE|NAMESPACE|CONFIG)', command) or any(k in os.environ for k in ('GIT_DIR', 'GIT_WORK_TREE', 'GIT_INDEX_FILE', 'GIT_COMMON_DIR')):
        return None, 'git の動く場所が、環境変数で変えてあります'
    # ここから下の apart は、控えに入らない中身が出る形。ほかに確認の理由が無ければ、分けて打つように返す
    # apart は、AI に返す理由の文。空なら、分けなくてよい
    apart = ''
    risky = '・'.join(dict.fromkeys(f'`{op}`' for op, _, names, place in found if names and place.risky))
    if risky:
        apart = f'同じ文の中で {risky} より先に（または、同じくり返しや関数の中で）、ファイルを書くかもしれない命令が動くため'
    elif any(writes_out(command, os.path.basename(top)) for top, _ in trees):
        apart = '同じ文の中に、出力をファイルに書く所（> の字）があるため'
    # 移る先が変わると、上書きされる「git が無視しているファイル」を先に選べない。無視しているファイルが無ければ、関係ない
    if not apart and any(trees[t] is not None and raw(t[0], 'ls-files', '-z', '-o', '-i', '--exclude-standard') for t in shifted):
        apart = '移る先の版が同じ文の中で先に変わり（git fetch・枝の付け替えなど）、git が無視しているファイルのどれが上書きされるかを、先に調べられないため'
    out, digest = [], hashlib.sha256(command.encode('utf-8', 'surrogatepass')).hexdigest()
    old = [(at, i) for at, i in backups() if time.time() - i['made'] < 86400]
    for (top, gitdir), refs in trees.items():
        what = contents(top, gitdir, refs)
        if not (what['files'] or what['gone'] or what['staged']):
            if any(names for _, _, names, _ in found):
                raise Unsure('残っている書きかけを読めません')
            continue
        same = [(at, i) for at, i in old if i['tree'] == top and i['mark'] == what['mark'] and whole(at, i)]
        # 同じ文を、いま見たばかり（PermissionRequest の hook からの2回目）なら、記録を読み直さない
        if not any(i['session'] == str(data.get('session_id')) and i['command'] == digest and time.time() - i['made'] < 600 for _, i in same):
            why = alone(top, gitdir, data, refs is None)
            if why:
                return None, f'この作業ツリーを1人で使っているとは言い切れません（{why}）'
        if apart:
            room(what)
            continue
        out.append(same[0][0] if same else back_up(top, gitdir, what, data, command))
    if apart:
        raise Apart('・'.join(dict.fromkeys(f'`{op}`' for op, *_ in found)), apart)
    return out, None if out else ''


def present(top, x):
    """いまのファイルの中身。無ければ None。"""
    path = os.path.join(top, x)
    if os.path.islink(path):
        return b'->' + os.fsencode(os.readlink(path))
    if not os.path.isfile(path):
        return None
    with open(path, 'rb') as f:
        return f.read()


def restore(name, to=None):
    """控えから戻す。いまある書きかけは上書きしない。"""
    global SECONDS
    SECONDS = 3600              # 手で動かすときは、hook の時間切れが無い
    found = [(at, i) for at, i in backups() if os.path.basename(at) == os.path.basename(name.rstrip('/'))]
    if not found:
        raise Unsure(f'控えがありません: {name}')
    at, info = found[0]
    if not whole(at, info):
        raise Unsure(f'控えが欠けています: {at}')
    top, saved = info['tree'], os.path.join(at, 'files')
    if to:
        top = os.path.abspath(to)
        if os.path.lexists(top):
            raise Unsure(f'もうあります: {top}')
        raw(info['common'], 'worktree', 'add', '-q', '--detach', top, info['head'])
    other = '別の場所へ戻すなら --to <まだ無い場所> を付けてください'
    here = linked(top) if os.path.isdir(top) else None
    if not here:
        raise Unsure(f'元の作業ツリーがありません: {top}。{other}')
    now = contents(*here, [])
    if now['head'] != info['head']:
        raise Unsure(f'元の作業ツリーが、控えのときと違う commit にいます。{other}')
    ours, tracked = {x[0] for x in info['files']}, set(listed(raw(top, 'ls-files', '-z')))
    dirty = {x[0] for x in now['files']}

    def in_backup(x):
        """いまの中身が、控えにもあるか（add した分の中身でもよい）。"""
        blob = os.path.join(at, 'blobs', info['staged'].get(x) or '?')
        return present(top, x) in ([present(saved, x)] if x in ours else []) + ([present(*os.path.split(blob))] if os.path.isfile(blob) else [])
    # 書き換えるのは、控えにある場所だけ。そこに、控えに無い中身があれば止まる
    clash = [x for x in [*ours, *info['gone']] if present(top, x) is not None and (x in dirty or x not in tracked) and not in_backup(x)]
    clash += [x for x, b in now['staged'].items() if b.strip('0') and info['staged'].get(x) != b]
    if clash:
        midway = any(os.path.lexists(os.path.join(x, y)) for x in (here[1], os.path.join(at, 'gitdir')) for y in MIDWAY)
        raise Unsure(f'いまの作業ツリーに、控えに無い書きかけがあります: {"、".join(sorted(set(clash))[:SHOWN])}。'
                     + ('merge などの途中で `git checkout --ours <ファイル>` などをしたあとは、その操作が書いた中身も、控えに無い書きかけに数えます。そのときは、元の場所へは戻せません。' if midway else '') + other)
    for x in info['gone']:
        path = os.path.join(top, x)
        if os.path.islink(path) or os.path.isfile(path):
            os.unlink(path)
    for x in ours:
        dst = os.path.join(top, x)
        if os.path.lexists(dst) and os.lstat(dst).st_mode == os.lstat(os.path.join(saved, x)).st_mode and present(top, x) == present(saved, x):
            continue                    # もう同じ物がある。書けないフォルダの中なら、消えてもいない
        if os.path.isdir(dst) and not os.path.islink(dst):
            os.rmdir(dst)               # 空でなければ、ここで止まる
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        if os.path.lexists(dst):
            os.unlink(dst)
        clone(os.path.join(saved, x), dst)
    for x in os.listdir(os.path.join(at, 'blobs')):
        with open(os.path.join(at, 'blobs', x), 'rb') as f:
            if raw(top, 'hash-object', '-w', '--no-filters', '--stdin', feed=f.read()).decode().strip() != x:
                raise Unsure('add した中身が、控えと合いません')
    lock = os.path.join(here[1], 'index.lock')
    with open(lock, 'xb') as f, open(os.path.join(at, 'gitdir', 'index'), 'rb') as g:
        f.write(g.read())
    os.replace(lock, os.path.join(here[1], 'index'))
    away = [x for x in now['gone'] if x not in ours and x not in info['gone'] and not os.path.lexists(os.path.join(top, x))]
    if away:                    # 控えのときは変わっていなかったのに、いまは消えている物
        raw(top, 'checkout-index', '-q', '-z', '--stdin', feed=b''.join(os.fsencode(x) + b'\0' for x in away))
    for x in ('MERGE_MSG', 'MERGE_MODE', *MIDWAY):       # 途中だった merge など
        if os.path.isfile(os.path.join(at, 'gitdir', x)) and not os.path.lexists(os.path.join(here[1], x)):
            shutil.copy2(os.path.join(at, 'gitdir', x), os.path.join(here[1], x))
    subprocess.run(['git', '-C', top, 'update-index', '-q', '--refresh'], capture_output=True)
    return top, len(ours), len(info['gone'])


def verdict(data):
    """(確認の文, AI に渡す控えの知らせ)。どちらも、要らなければ None。文を分ければ進めるときは Apart。"""
    command = str((data.get('tool_input') or {}).get('command') or '')
    if 'git' not in command:
        return None, None
    look = Look(str(data.get('cwd') or os.getcwd()))
    why = None
    try:
        look.text(command)
    except Unsure as e:
        why = str(e)
    # 名前の無い物は、git が無視しているファイルだけが残る作業ツリーの削除。専用のときだけ控えを取り、ほかは今までどおり黙って通す
    only = [f for f in look.found if not f[2] and any(os.path.isdir(t.where[1]) for t in f[3].targets)]
    look.found = [f for f in look.found if f[2]]
    reason = ''
    if (look.found or only) and not (why and SUSPECT.search(command)):
        kept, reason = keep([*look.found, *only], data, command)
        if kept:
            return None, told(kept)
        if not look.found:
            return (f'作業ツリーを消すと、git が無視しているファイルも消えます。{reason}。消えてよければ許可してください。' if reason.startswith('控え') else None), None
    if look.found:
        parts = []
        for op, what, names, place in look.found:
            some = '、'.join(f'{x}（{place.when(x)}）' if what[:2] != 'しま' else x for x in names[:SHOWN])
            parts.append(f'`{op}` は{what}: {len(names)} 件。{some}{" ほか" if len(names) > SHOWN else ""}')
        return ('この作業ツリーに、まだ commit していない書きかけが残っています。' + ' ／ '.join(parts)
                + '。ほかのセッションの書きかけかもしれません。消えて（隠れて）よければ許可してください。'
                + (f'（控えで進めなかった理由: {reason}）' if reason else '')), None
    if why and SUSPECT.search(command):
        return f'書きかけを消す・隠すかもしれない git の操作ですが、書きかけが残っているかを調べられませんでした（{why}）。消えてよいか分からなければ、断ってください。', None
    return None, None


def told(kept):
    return ('この作業ツリーを使っているのはこのセッションだけなので、書きかけの控えを取って、確認を出さずに進めました（git-wip-guard.py）。控え: ' + '、'.join(kept)
            + f'。戻すとき: python3 "{os.path.abspath(__file__)}" --restore <控えの名前>。{KEEP_DAYS}日で消えます。')


def split_text(ops, why):
    return (f'この文は、まだ1つも動いていません。git-wip-guard.py が止めました。止めた理由: {why}。このまま動かすと、消えるのに書きかけの控えに入らない中身が出ます。本人が断ったのではないので、確認を待たずに、続けてください。'
            f'同じ文をもう一度送っても、また止まります。次の順に、別々の Bash の呼び出しに分けます。'
            f'(1) {ops} より前にある命令（ファイルを書く・消す命令、git fetch など）だけを動かし、終わるのを待つ。'
            f'(2) {ops} だけを、1回の呼び出しに1つずつ動かす。前に付けてよいのは cd だけ。while・関数・変数は使わず、場所と版の名前をそのまま書く。出力をファイルに書かず、文の中に > の字も入れない。'
            f'(3) 残りの命令を動かす。(2) の形なら、書きかけの控えを自動で取ってから進みます。')


NOTE = ('書きかけを消す・隠す git の操作は、本人が許可を押したときだけ実行されます（git-wip-guard.py）。断られたら、同じ操作を別の書き方で試さないでください。'
        '自分の変更だけを戻すなら、場所を名指しします。きれいな状態で試したいなら、git worktree add で別の作業ツリーを作ります。')


def main(argv):
    if '--self-test' in argv:
        return self_test()
    if '--list' in argv:
        for at, i in backups():
            print(f'{os.path.basename(at)}  ファイル {len(i["files"])}・消してある {len(i["gone"])}・add {len(i["staged"])}  {i["tree"]}')
        return 0
    if '--restore' in argv:
        try:
            rest = argv[argv.index('--restore') + 1:]
            top, n, gone = restore(rest[0], rest[rest.index('--to') + 1] if '--to' in rest else None)
        except (Unsure, OSError, IndexError) as e:
            print(f'戻せませんでした: {e}', file=sys.stderr)
            return 1
        print(f'戻しました: {top}（ファイル {n}・消してある物 {gone}）')
        return 0
    note, choice = None, 'ask'
    try:
        data = json.loads(sys.stdin.buffer.read().decode('utf-8', 'replace'))
        text, note = verdict(data) if isinstance(data, dict) else (None, None)
    except ValueError:
        return 0                # 入力が hook の形でない。ほかの道具の邪魔をしない
    except Apart as e:
        text, choice = split_text(*e.args), 'deny'
    except Exception as e:      # noqa: BLE001  守りが壊れたことを、黙って通さない
        text = f'書きかけを守る確認（git-wip-guard.py）が途中で落ちました（{type(e).__name__}）。書きかけが残っているかは分かりません。'
    if '--asks' in argv:
        return 10 if text else 0
    if text:
        answer = {'hookSpecificOutput': {'hookEventName': 'PreToolUse', 'permissionDecision': choice, 'permissionDecisionReason': text,
                                         **({'additionalContext': NOTE} if choice == 'ask' else {})}}
    elif note:                  # 許可の判断は付けない。いつもの許可の流れのまま
        answer = {'hookSpecificOutput': {'hookEventName': 'PreToolUse', 'additionalContext': note}}
    if text or note:
        sys.stdout.buffer.write((json.dumps(answer, ensure_ascii=False) + '\n').encode('utf-8'))
    return 0


# ── 自己試験 ────────────────────────────────────────────────

def solo_test(td, bad):
    """専用の作業ツリー: 実際に消し、控えから戻して、前と全部同じかを見る。共有・控えの失敗では、確認が残るか。"""
    from concurrent.futures import ThreadPoolExecutor

    class World:
        """捨てのリポジトリと、そこから作った作業ツリー solo。会話の記録と控えの置き場所も、この中だけ。"""

        def __init__(self, name):
            self.at = td / name
            self.main, self.tree, self.home = self.at / 'main', self.at / 'wt/solo', self.at / 'home'
            self.main.mkdir(parents=True)
            self.home.mkdir()
            self.env = {**os.environ, 'HOME': str(self.home), 'CLAUDE_CODE_ENTRYPOINT': 'claude-desktop'}
            for k in ('CLAUDE_CONFIG_DIR', 'CLAUDE_CODE_SESSION_ATTENDED', 'GIT_WIP_BACKUP_DIR'):
                self.env.pop(k, None)
            self.git('init', '-q', '-b', 'main', at=self.main)
            for n, x in (('a.txt', '1\n'), ('b.txt', '1\n'), ('c.txt', '1\n'), ('src/d.txt', '1\n'), ('.gitignore', '.env\nignored/\n')):
                (self.main / n).parent.mkdir(exist_ok=True)
                (self.main / n).write_text(x, encoding='utf-8')
            self.git('add', '.', at=self.main)
            self.git('commit', '-qm', '1', at=self.main)
            self.git('checkout', '-qb', 'topic', at=self.main)
            (self.main / 'a.txt').write_text('topic\n', encoding='utf-8')
            (self.main / 'new.txt').write_text('topic\n', encoding='utf-8')
            self.git('add', '.', at=self.main)
            self.git('add', '-f', '.gitignore', at=self.main)
            self.git('commit', '-qm', '2', at=self.main)
            self.git('checkout', '-q', 'main', at=self.main)
            self.git('worktree', 'add', '-q', '-b', 'work/solo', str(self.tree), 'main', at=self.main)

        def git(self, *a, at=None, ok=True):
            r = subprocess.run(['git', '-C', str(at or self.tree), '-c', 'user.name=t', '-c', 'user.email=t@t', *a], capture_output=True, env=self.env)
            if ok and r.returncode:
                raise RuntimeError(f'{a}: {r.stderr.decode()}')
            return r.stdout

        def say(self, session='me', tool='Edit', given=None, cwd='/', ago=0.0, ended=None, agent=None, codex=False):
            """会話の記録に、道具の呼び出しを1つ足す。"""
            path = self.home / ('.codex/sessions/x' if codex else '.claude/projects/p') / (f'{session}/subagents/agent-{agent}.jsonl' if agent else f'{session}.jsonl')
            path.parent.mkdir(parents=True, exist_ok=True)
            now, uid = time.time(), f'toolu_{time.monotonic_ns()}'
            rows = [{'type': 'assistant', 'cwd': str(cwd), 'message': {'content': [{'type': 'tool_use', 'id': uid, 'name': tool, 'input': given or {'file_path': str(self.tree / 'a.txt')}}]}, 'timestamp': stamp_of(now - ago)}]
            if ended is not None:
                rows.append({'type': 'user', 'cwd': str(cwd), 'message': {'content': [{'tool_use_id': uid, 'type': 'tool_result', 'content': 'ok'}]}, 'timestamp': stamp_of(now - ended)})
            with open(path, 'a', encoding='utf-8') as f:
                f.writelines(json.dumps(r, ensure_ascii=False, separators=(',', ':')) + '\n' for r in rows)

        def dirty(self):
            t = self.tree
            (t / 'a.txt').write_text('書きかけ\n', encoding='utf-8')
            (t / 'b.txt').write_text('add した中身\n', encoding='utf-8')
            self.git('add', 'b.txt')
            (t / 'b.txt').write_text('add のあとの中身\n', encoding='utf-8')
            (t / 'c.txt').unlink()
            (t / 'added.txt').write_text('add した新しいファイル\n', encoding='utf-8')
            self.git('add', 'added.txt')
            (t / 'new.txt').write_bytes(b'\0\xff new')
            (t / 'メモ dir').mkdir()
            (t / 'メモ dir/x y.sh').write_text('#!/bin/sh\n', encoding='utf-8')
            (t / 'メモ dir/x y.sh').chmod(0o755)
            (t / 'link').symlink_to('a.txt')
            (t / '.env').write_text('KEY=test\n', encoding='utf-8')
            (t / 'ignored').mkdir()
            (t / 'ignored/k').write_text('k', encoding='utf-8')

        def state(self, at=None):
            t, out = at or self.tree, {}
            for p in sorted(t.rglob('*')):
                if p.is_symlink():
                    out[str(p.relative_to(t))] = os.readlink(p)
                elif p.is_file() and p.name != '.git':
                    out[str(p.relative_to(t))] = (p.read_bytes(), p.stat().st_mode & 0o777)
            return out, self.git('status', '--porcelain', '-z', '-uall', '--ignored', at=t), self.git('ls-files', '-s', at=t)

        def hook(self, command, *args, cwd=None, env=None, **more):
            data = {'tool_name': 'Bash', 'session_id': 'me', 'cwd': str(cwd or self.tree), 'tool_input': {'command': command}, **more}
            r = subprocess.run([sys.executable, __file__, *args], input=json.dumps(data).encode(), capture_output=True, env={**self.env, **(env or {})})
            if args:
                return r.returncode
            if r.returncode or r.stderr:
                bad.append(f'落ちた: {command}: {r.stderr.decode()[-300:]}')
            out = json.loads(r.stdout)['hookSpecificOutput'] if r.stdout else {}
            return out.get('permissionDecision'), out.get('permissionDecisionReason') or out.get('additionalContext') or ''

        def kept(self):
            at = self.home / '.local/state/git-wip-guard/backups'
            return sorted(x.name for x in at.iterdir()) if at.is_dir() else []

        def back(self, *args):
            return subprocess.run([sys.executable, __file__, '--restore', self.kept()[-1], *args], capture_output=True, env={**self.env, 'PYTHONIOENCODING': 'utf-8'})

    def lose(i, command, prepare=None, to=False):
        """消して、戻して、比べる。"""
        w = World(f'lose{i}')
        w.dirty()
        if prepare:
            prepare(w)
        w.say()
        command = command.replace('TREE', str(w.tree))
        before, where = w.state(), w.main if to else w.tree
        got = w.hook(command, cwd=where)
        if got[0] or '控え' not in got[1]:
            return bad.append(f'専用の作業ツリーで、控えを取って進めない: {command} → {got}')
        if w.hook(command, '--asks', cwd=where) or len(w.kept()) != 1:
            bad.append(f'2回目の呼び出しで、確認になるか控えが増えた: {command} → {w.kept()}')
        subprocess.run(['bash', '-c', command], cwd=where, capture_output=True, env={**w.env, 'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@t', 'GIT_COMMITTER_NAME': 't', 'GIT_COMMITTER_EMAIL': 't@t'})
        if (w.tree.exists() if to else w.state() == before):
            return bad.append(f'試験の操作で、何も消えていない: {command}')
        moved = not to and w.git('rev-parse', 'HEAD') != w.git('rev-parse', 'main')
        dest = w.at / 'back' if to or moved else None
        r = w.back(*(['--to', str(dest)] if dest else []))
        after = w.state(dest) if not r.returncode else None
        if moved and after:             # 無視しているファイルは、消えた物だけが控えに入る
            before, after = ([x[0].items(), x[2]] for x in (before, after))
            lost_now = set(before[0]) - set(w.state()[0].items())
            before, after = [lost_now - set(after[0]), before[1]], [set(), after[1]]
        if after is None or before != after:
            bad.append(f'控えから元どおりに戻らない: {command}: {r.stderr.decode()[-200:]}' + (f' {[k for k in set(before[0]) | set(after[0]) if before[0].get(k) != after[0].get(k)]}' if after and isinstance(before[0], dict) else ''))

    def track_env(w):           # 移る先の版が、いま無視しているファイルを持っている
        w.git('checkout', '-q', 'topic', at=w.main)
        (w.main / '.env').write_text('topic\n', encoding='utf-8')
        w.git('add', '-f', '.env', at=w.main)
        w.git('commit', '-qm', '3', at=w.main)

    def merging(w):
        w.git('reset', '-q', '--hard')
        w.git('clean', '-qfd')
        (w.tree / 'a.txt').write_text('solo\n', encoding='utf-8')
        w.git('commit', '-qam', 's')
        w.git('merge', 'topic', ok=False)
        (w.tree / 'a.txt').write_text('途中まで直した\n', encoding='utf-8')
        w.git('branch', '-f', 'main', 'HEAD', at=w.main, ok=False)

    cases = [(c, None, False) for c in (
        'git stash', 'git stash -u', 'git stash -a', 'git reset --hard', 'git checkout -- .', 'git checkout -f', 'git restore -SW .', 'git clean -fdx', 'git clean -fd', 'git rm -rfq .',
        'git add -A && git stash 2>&1 | tail -1', 'cd src && git reset --hard && git clean -fdx ..', 'git checkout-index -f -a', 'git reset --hard topic', 'F=a.txt; git checkout $F',
        'git -C "TREE" reset --hard > /dev/null')]
    cases += [('git reset --hard topic', track_env, False), ('git merge --abort', merging, False), ('git worktree remove --force "TREE"', None, True), ('git worktree remove -f solo', None, True)]

    def stays(i, why, command, prepare=None, want='ask', says='', **more):
        """確認が出るか（want=None は、控えを取って進むか）。says は、文に入るはずの理由。"""
        w = World(f'stay{i}')
        w.dirty()
        if prepare is None or prepare(w) is not False:
            w.say()
        more = {k: str(v).replace('AT', str(w.at)) if k == 'cwd' else {a: b.replace('AT', str(w.at)) for a, b in v.items()} if k == 'env' else v for k, v in more.items()}
        got = w.hook(command.replace('TREE', str(w.tree)).replace('MAIN', str(w.main)), **more)
        if got[0] != want or want is None and '控え' not in got[1]:
            bad.append(f'{"**確認が出ない**" if want else "確認が出た"}（{why}）: {command} → {got}')
        if says not in got[1]:
            bad.append(f'止めた理由が文に無い（{why}）: {command} → {got[1]}')
        if want and w.kept():
            bad.append(f'確認を出すのに、控えが残った（{why}）: {w.kept()}')

    def by(tool='Edit', **k):
        def add(w):
            given = {a: b.replace('TREE', str(w.tree)) if isinstance(b, str) else b for a, b in (k.get('given') or {}).items()} or None
            w.say(k.get('session', 'other'), tool, given, str(k.get('cwd', '/')).replace('TREE', str(w.tree)), k.get('ago', 0), k.get('ended', k.get('ago', 0)), k.get('agent'), k.get('codex', False))
        return add

    def bash(command, **k):
        return by('Bash', given={'command': command, **({'run_in_background': True} if k.pop('background', False) else {})}, **k)

    def cleaned(before=None, after=None):
        """ほかの AI が使ったあと、commit して何も無くなり（印が付く）、そのあと自分が書いた。"""
        def do(w):
            by()(w)
            if before:
                before(w)
            w.git('add', '-A')
            w.git('commit', '-qm', 'x')
            time.sleep(0.01)
            w.hook('git status')
            time.sleep(0.01)
            (w.tree / 'a.txt').write_text('そのあと\n', encoding='utf-8')
            if after:
                after(w)
        return do

    def shared_main(w):
        (w.main / 'a.txt').write_text('2\n', encoding='utf-8')

    def nested(w):
        w.git('init', '-q', str(w.tree / 'in'), at=w.main)

    def old(w):
        g = w.main / '.git/worktrees/solo/commondir'
        os.utime(g, (time.time() - 29 * 86400,) * 2)

    def mkfile(w):
        (w.at / 'file').write_text('x', encoding='utf-8')
        (w.at / 'repo/.git').mkdir(parents=True)
        (w.at / 'sync/.stfolder').mkdir(parents=True)
        (w.at / 'locked').mkdir(mode=0o500)
        (w.at / 'locked').chmod(0o500)

    ask = [
        ('元のリポジトリ', 'git stash', shared_main, {'cwd': 'AT/main'}),
        ('元のリポジトリも一緒に', 'git reset --hard; git -C "MAIN" reset --hard', shared_main, {}),
        ('ほかのセッションが書いた', 'git reset --hard', by(), {}),
        ('ほかのセッションが、この場所で命令を動かした', 'git reset --hard', bash('python3 gen.py', cwd='TREE'), {}),
        ('ほかのセッションが、移って命令を動かした', 'git reset --hard', bash('cd "TREE" && python3 gen.py'), {}),
        ('ほかのセッションが、出力を書いた', 'git reset --hard', bash('echo x > TREE/a.txt'), {}),
        ('自分のサブエージェントが書いた', 'git reset --hard', by(session='me', agent='a1'), {}),
        ('サブエージェントから見て、親が書いた', 'git reset --hard', by(session='me'), {'agent_id': 'a1'}),
        ('Codex が使った', 'git reset --hard', by(codex=True), {}),
        ('自分が書いた記録が無い', 'git reset --hard', lambda w: False, {}),
        ('まだ終わっていない、ほかのセッションの命令', 'git reset --hard', cleaned(after=bash('cd TREE && make', ago=60, ended=None)), {}),
        ('印より後で終わった、ほかのセッションの命令', 'git reset --hard', cleaned(after=bash('cd TREE && make', ago=60, ended=0)), {}),
        ('ほかのセッションの、裏で動く命令', 'git reset --hard', cleaned(before=bash('cd TREE && make', ago=60, ended=59, background=True)), {}),
        ('無視しているファイルは、印では分からない', 'git clean -fdx; git stash', cleaned(), {}),
        ('印のあとで、ほかのセッションが書いた', 'git reset --hard', cleaned(after=by()), {}),
        ('記録が残っていないかもしれない古さ', 'git reset --hard', old, {}),
        ('stash は共有', 'git stash drop', lambda w: w.git('stash') and None, {}),
        ('stash は共有', 'git stash clear', lambda w: w.git('stash') and None, {}),
        ('先に、ほかの命令が書く', 'python3 gen.py && git reset --hard', None, {'want': 'deny', 'says': 'より先に'}),
        ('先に、stash から戻す', 'git stash pop; git reset --hard', None, {'want': 'deny', 'says': 'より先に'}),
        ('先に、出力を書く', 'echo x > a.txt; git checkout a.txt', None, {'want': 'deny', 'says': '> の字'}),
        ('くり返しの中', 'while read f; do git checkout -- $f; ./gen; done', None, {'want': 'deny', 'says': 'より先に'}),
        ('関数の中', 'f() { git reset --hard; }; ./gen; f', None, {'want': 'deny', 'says': 'より先に'}),
        ('あとで、出力を書く', 'git reset --hard; ls > out.txt', None, {'want': 'deny', 'says': '> の字'}),
        ('移る先が、先に変わる', 'git fetch && git reset --hard origin/main', None, {'want': 'deny', 'says': '移る先の版'}),
        ('移る先が、先に変わる', 'git checkout -f topic && git reset --hard HEAD~1', None, {'want': 'deny', 'says': '移る先の版'}),
        ('移る先が、先に変わる', 'git branch -f topic main; git checkout -f topic', None, {'want': 'deny', 'says': '移る先の版'}),
        # 分けても進めないときは、断らずに確認を出す
        ('先に書くが、元のリポジトリ', 'python3 gen.py; git reset --hard', shared_main, {'cwd': 'AT/main'}),
        ('先に書くが、ほかのセッションも書いた', 'python3 gen.py; git reset --hard', by(), {}),
        ('先に書くが、自分が書いた記録が無い', 'python3 gen.py; git reset --hard', lambda w: False, {}),
        ('先に書くが、中に別のリポジトリ', 'python3 gen.py; git reset --hard', nested, {}),
        ('先に書くが、stash は共有', 'python3 gen.py; git reset --hard; git stash drop', lambda w: w.git('stash') and (w.tree / 'a.txt').write_text('2') and None, {}),
        ('先に書くが、何の操作か読めない', 'python3 gen.py; git $OP', None, {}),
        ('先に書くが、定期実行', 'python3 gen.py; git reset --hard', None, {'env': {'CLAUDE_CODE_ENTRYPOINT': 'sdk-cli'}}),
        ('先に書くが、本人がいない', 'python3 gen.py; git reset --hard', None, {'env': {'CLAUDE_CODE_SESSION_ATTENDED': '0'}}),
        ('先に書くが、控えの置き場所が git の中', 'python3 gen.py; git reset --hard', mkfile, {'env': {'GIT_WIP_BACKUP_DIR': 'AT/repo/x'}}),
        ('何の操作か読めない', 'git $OP', None, {}),
        ('動く場所を変えてある', 'git --work-tree=. reset --hard', None, {}),
        ('動く場所を変えてある', 'export GIT_DIR=.git; git reset --hard', None, {}),
        ('場所を読めない操作が混ざる', 'git reset --hard; git -C "$X" stash', None, {}),
        ('中に別のリポジトリ', 'git reset --hard', nested, {}),
        ('変更を見ない印', 'git reset --hard', lambda w: w.git('update-index', '--assume-unchanged', '.gitignore') and None, {}),
        ('定期実行', 'git reset --hard', None, {'env': {'CLAUDE_CODE_ENTRYPOINT': 'sdk-cli'}}),
        ('使い方が分からない', 'git reset --hard', None, {'env': {'CLAUDE_CODE_ENTRYPOINT': ''}}),
        ('本人がいない', 'git reset --hard', None, {'env': {'CLAUDE_CODE_SESSION_ATTENDED': '0'}}),
        ('控えの置き場所を作れない', 'git reset --hard', mkfile, {'env': {'GIT_WIP_BACKUP_DIR': 'AT/file/x'}}),
        ('控えの置き場所が git の中', 'git reset --hard', mkfile, {'env': {'GIT_WIP_BACKUP_DIR': 'AT/repo/x'}}),
        ('控えの置き場所が Syncthing の中', 'git worktree remove --force "TREE"', mkfile, {'env': {'GIT_WIP_BACKUP_DIR': 'AT/sync/x'}}),
    ]
    if hasattr(os, 'getuid') and os.getuid():       # root には、書けない場所が無い
        ask += [('控えを書けない', 'git reset --hard', mkfile, {'env': {'GIT_WIP_BACKUP_DIR': 'AT/locked/x'}}),
                ('読めないファイルがある', 'git reset --hard', lambda w: (w.tree / 'new.txt').chmod(0) and None, {})]
    go = [
        ('ほかのセッションは読んだだけ', by('Read', given={'file_path': 'TREE/a.txt'})),
        ('ほかのセッションは読んだだけ', bash('cd "TREE" && git log --oneline -3 && git diff main | head -5 2>/dev/null')),
        ('ほかのセッションは、よそに報告を書いただけ', bash("cat > /tmp/r.md <<'EOF'\nTREE を見た > よい\nEOF")),
        ('ほかのセッションは、枝の名前を書いただけ', bash('git -C /x merge work/solo && make')),
        ('ほかのセッションは、名前の似た場所を使った', bash('cd /x/solo-2 && make')),
        ('ほかのセッションは、伝言を送っただけ', by('SendMessage', given={'message': 'TREE を直して'})),
        ('ほかのセッションが使ったあと、何も残っていなかった', cleaned()),
        ('使い終わった命令', cleaned(before=bash('cd TREE && make', ago=60, ended=59))),
    ]

    def split():
        """断られた文は、返した手順のとおりに分ければ進み、先に書いた分も控えに入る。"""
        w = World('split')
        merging(w)
        w.say()
        first = "python3 - <<'E'\nopen('b.txt','a').write('先に書いた')\nE"
        got = w.hook(first + '\ngit checkout --ours a.txt; git add a.txt')
        if got[0] != 'deny' or '`git checkout`' not in got[1] or '別々の Bash' not in got[1] or w.kept():
            bad.append(f'先に書く文を、分けるように返さない: {got}')
        if w.hook(first + '\ngit checkout --ours a.txt', '--asks') != 10:
            bad.append('断る文で、--asks が 10 でない')
        if w.hook(first) != (None, ''):
            bad.append('先に書く命令だけの文で、何かを言った')
        subprocess.run(['bash', '-c', first], cwd=w.tree, env=w.env, check=True)
        got = w.hook('git checkout --ours a.txt')
        if got[0] or len(w.kept()) != 1:
            return bad.append(f'分けた git の操作が、控えを取って進まない: {got}')
        files = w.home / '.local/state/git-wip-guard/backups' / w.kept()[0] / 'files'
        if '先に書いた' not in (files / 'b.txt').read_text(encoding='utf-8') or (files / 'a.txt').read_text(encoding='utf-8') != '途中まで直した\n':
            bad.append('先に書いた分が、控えに入っていない')
        # merge の途中の --ours のあとは、元の場所へは戻せず、--to なら戻せる
        before = w.state()
        w.git('checkout', '--ours', 'a.txt')
        now, r = w.state(), w.back()
        if not r.returncode or '--ours' not in r.stderr.decode() or '--to' not in r.stderr.decode() or w.state() != now:
            bad.append(f'merge の途中で戻せないときに、--to を勧めない: {r.stderr.decode()[-300:]}')
        r = w.back('--to', str(w.at / 'back'))
        if r.returncode or w.state(w.at / 'back')[0] != before[0]:
            bad.append(f'merge の途中の控えを、--to で戻せない: {r.stderr.decode()[-300:]}')
        # 無視しているファイルが、fetch で来た版に上書きされる
        w = World('fetch')
        subprocess.run(['git', 'clone', '-q', str(w.main), str(w.at / 'up')], check=True, capture_output=True, env=w.env)
        (w.at / 'up/.env').write_text('up\n', encoding='utf-8')
        w.git('add', '-f', '.env', at=w.at / 'up')
        w.git('commit', '-qm', 'env', at=w.at / 'up')
        w.git('remote', 'add', 'up', str(w.at / 'up'), at=w.main)
        w.dirty()
        w.say()
        if w.hook('git fetch up && git reset --hard up/main')[0] != 'deny':
            bad.append('fetch のあとに移る文を、分けるように返さない')
        w.git('fetch', '-q', 'up')
        if w.hook('git reset --hard up/main')[0] or not w.kept() or not (w.home / '.local/state/git-wip-guard/backups' / w.kept()[0] / 'files/.env').exists():
            bad.append('fetch を分けて打ったあと、上書きされる .env が控えに入らない')
        # 無視しているファイルが無ければ、移る先が変わっても1つの文で進む
        w = World('nofetch')
        (w.tree / 'a.txt').write_text('2\n', encoding='utf-8')
        w.say()
        for c in ('git fetch && git reset --hard topic', 'git reset --hard && git clean -fd'):
            if w.hook(c)[0]:
                bad.append(f'無視しているファイルが無いのに止めた: {c}')
        # 書けないフォルダの中に、消えずに残った新しいファイルがあっても、戻せる
        if hasattr(os, 'getuid') and os.getuid():
            w = World('locked')
            w.dirty()
            w.say()
            before = w.state()
            (w.tree / 'メモ dir').chmod(0o555)
            w.hook('git reset --hard && git clean -fd')
            w.git('reset', '-q', '--hard')
            w.git('clean', '-qfd', ok=False)
            r = w.back()
            (w.tree / 'メモ dir').chmod(0o755)
            if r.returncode or w.state() != before:
                bad.append(f'書けないフォルダがあると、戻せない: {r.stderr.decode()[-200:]}')

    def others():
        """残す物が無いとき・消えるのが無視しているファイルだけのとき・片づけ・戻す側の守り。"""
        w = World('misc')
        w.say()
        remove = f'git worktree remove --force "{w.tree}"'
        if w.hook(remove, cwd=w.main) != (None, '') or w.kept():
            bad.append('何も残っていない作業ツリーの削除で、何かを言った')
        (w.tree / '.env').write_text('KEY=test\n', encoding='utf-8')
        if w.hook(remove, cwd=w.main, env={'GIT_WIP_BACKUP_DIR': str(w.tree / 'x')})[0] != 'ask':
            bad.append('**確認が出ない**: 無視しているファイルだけが残り、控えを取れない')
        if '控え' not in w.hook(remove, cwd=w.main)[1] or len(w.kept()) != 1:
            bad.append('無視しているファイルだけが残る作業ツリーの削除で、控えを取らない')
        w.say('other')
        if w.hook(remove + ' ', cwd=w.main) != (None, ''):
            bad.append('共有の作業ツリーで、無視しているファイルだけのときの動きが変わった')
        w = World('tidy')
        w.dirty()
        w.say()
        w.hook('git reset --hard')
        store = w.home / '.local/state/git-wip-guard/backups'
        if store.stat().st_mode & 0o077:
            bad.append('控えの置き場所を、ほかの利用者が読める')
        first = w.kept()[0]
        # いまある書きかけは、戻すときに上書きしない
        w.git('reset', '-q', '--hard')
        (w.tree / 'a.txt').write_text('別の書きかけ\n', encoding='utf-8')
        if not w.back().returncode or (w.tree / 'a.txt').read_text(encoding='utf-8') != '別の書きかけ\n':
            bad.append('戻すときに、いまある書きかけを上書きした')
        if '--ours' in w.back().stderr.decode():
            bad.append('merge の途中でないのに、--ours の話を書いた')
        info = json.loads((store / first / 'info.json').read_text(encoding='utf-8'))
        (store / first / 'info.json').write_text(json.dumps({**info, 'made': time.time() - 15 * 86400}), encoding='utf-8')
        (store / '人のフォルダ').mkdir()
        if w.hook('git reset --hard')[0] or first in w.kept() or '人のフォルダ' not in w.kept() or len(w.kept()) != 2:
            bad.append(f'古い控えの片づけが違う: {w.kept()}')

    def safely(f, *a, **k):
        try:
            f(*a, **k)
        except Exception as e:      # noqa: BLE001
            bad.append(f'試験が落ちた: {a}: {type(e).__name__}: {e}')
    with ThreadPoolExecutor(6) as pool:
        for i, c in enumerate(cases):
            pool.submit(safely, lose, i, *c)
        for i, (why, command, prepare, more) in enumerate(ask):
            pool.submit(safely, stays, i, why, command, prepare, **more)
        for i, (why, prepare) in enumerate(go):
            pool.submit(safely, stays, 100 + i, why, 'git reset --hard', prepare, want=None)
        pool.submit(safely, others)
        pool.submit(safely, split)


def self_test():
    from concurrent.futures import ThreadPoolExecutor
    from pathlib import Path
    sys.stdout.reconfigure(encoding='utf-8')      # 1つのファイルだけで置けるように、_utf8 は使わない
    for k in [k for k in os.environ if k.startswith('GIT_')]:
        del os.environ[k]
    bad, beside = [], ThreadPoolExecutor(1)
    td = Path(tempfile.mkdtemp(prefix='git-wip-'))
    try:
        os.environ.update(GIT_CONFIG_GLOBAL=str(td / 'none'), GIT_CONFIG_SYSTEM=str(td / 'none'), HOME=str(td / 'home'))
        repo, other = td / 'repo', td / 'other tree'

        def g(*a, at=None):
            subprocess.run(['git', '-C', str(at or repo), '-c', 'user.name=t', '-c', 'user.email=t@t', *a], check=True, capture_output=True)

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
            with ThreadPoolExecutor(6) as pool:
                answers = list(pool.map(lambda c: ask(c, cwd), commands))
            for c, got in zip(commands, answers):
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
                'git stash >/dev/null 2>&1', 'git stash push -m x 2>&1', 'git stash push -m x 2>&1 | tail -1', 'git stash push -q > out.log', 'git stash push -q >out.log 2>err.log', 'git stash push &> out.log', 'git stash push -q >| out.log', 'git stash push 2>&-',
                '2>&1 git stash push', 'git checkout -- a.txt 2>/dev/null', 'git restore a.txt 2>/dev/null', 'ls > $(git stash)', 'bash <<< "git stash"', 'cat <(git stash)', 'git reset --hard {fd}>x',
                'for r in . /tmp; do cd $r; git stash; done', 'for r in src; do (cd $r && git stash); done', 'for d in src; do for e in .; do git -C $d/$e stash; done; done', 'for r in /tmp; do cd $r; cd -; done; git stash', 'git mv -f b.txt a.txt',
                'cd /tmp; cd -; git stash', 'cd /tmp; cd - >/dev/null; git stash', 'pushd /tmp >/dev/null; popd >/dev/null; git stash', 'pushd /tmp; pushd; git stash', 'cd /tmp | cat; git stash', '{ cd /tmp; ls; } | cat; git stash', 'cd /tmp & git stash',
                'ls | while read f; do cd /tmp; done; git stash', 'cd /tmp; cd "$OLDPWD" && git stash', 'if cd /tmp; then cd -; fi; git stash', '(cd /tmp; ls) | cat; git stash', 'cd "$PWD" && git stash', 'pushd +1; git stash', 'builtin cd /tmp; cd - && git stash', 'git stash 2>&1 | tail -1', 'bash <<EOF\ngit stash\nEOF', "D=src; cd $D && git stash", 'git checkout $FILE', 'git stash # しまう', 'git \\\n  stash', 'git "stash"',
                'cd "$UNKNOWN_DIR" && git stash', 'git -C $(pwd) stash', 'git $OP', 'OP="reset --hard"; git $OP', 'cd nowhere; git stash', "echo 'x\ngit stash", 'git st', 'git away', 'git status 2>&1; git stash', 'nohup git stash &', 'for f in a.txt b.txt; do git checkout -- $f; done', 'find . -name "*.txt" -exec git checkout -- {} \\;', 'git diff --name-only | xargs -I% git checkout -- %',
                'timeout 5 git stash', '{ git stash; }', 'git diff --name-only | while read f; do git checkout "$f"; done', 'git stash;', 'git  stash&&ls', 'GIT_DIR=.git git stash']
        # 出力の行き先は、場所の名前ではない
        safe = ['for r in /tmp /; do cd $r; git stash; done', 'for r in /tmp /; do git -C $r reset --hard; done', 'T=$(mktemp -d); git worktree add -q $T/h; git worktree remove --force $T/h', 'D=$(mktemp -d) && git clone -q . "$D/c" && cd "$D/c" && git reset --hard',
                'git -C "$X" checkout 2682c3d', 'git mv b.txt c.txt', 'git mv -f b.txt c.txt',
                'git checkout topic 2>/dev/null', 'git checkout -q topic >/dev/null 2>&1', 'git checkout b.txt 2>/dev/null > a.txt', 'git restore b.txt > a.txt', 'git switch topic &>/dev/null', 'git stash push b.txt 2>&1',
                'cd /tmp && git stash', 'pushd /tmp && git stash', 'cd /tmp; cd /; cd - && git stash', 'cd /tmp; (cd -; ls); git stash', 'if true; then cd /tmp; git stash; fi',
                # 場所を読めなくても、消さない操作
                *[f'git -C "$X" {c}' for c in ('submodule status', 'worktree list', 'checkout -b y', 'switch -c y', 'stash list', 'stash pop', 'restore --staged .', 'reset --soft HEAD', 'log -- src/reset.css', 'commit -m "stash の話"', 'clean -n', 'pull -q', 'show HEAD:docs/reset.md', 'add -A', 'worktree remove w')],
                'git status', 'git stash list', 'git stash show', 'git stash pop', 'git stash apply', 'git checkout topic', 'git checkout -b new', 'git switch topic', 'git switch -c new',
                'git restore --staged a.txt', 'git restore -S .', 'git reset', 'git reset --soft HEAD', 'git reset HEAD a.txt', 'git rm a.txt', 'git rm --cached -f a.txt', 'git clean -n', 'git clean',
                'git commit -m "git stash と git reset --hard を止める"', "git commit -F - <<'EOF'\ngit reset --hard の話\nEOF", 'grep "git stash" a.txt', 'git log --grep=stash', 'git pull', 'git rebase topic',
                'git merge topic', 'git stash drop', 'git stash clear', 'git add -A', 'git diff -- a.txt', 'git checkout b.txt', 'git restore b.txt src', 'git stash -- b.txt', 'cd ../elsewhere && ls', 'ls', 'git -C /nonexistent stash',
                'git worktree list', 'git diff | git apply --check -R', 'git apply x.patch', 'git branch -f topic', 'git push --force-with-lease', "git commit -m \"$(cat <<'EOF'\nstash の話\nEOF\n)\""]
        solo = beside.submit(solo_test if os.name != 'nt' else (lambda *_: print('専用の作業ツリーの試験: 未実施（Windows では使わない）')), td / 'solo', bad)       # 別の捨ての場所なので、並べて回せる
        fresh()
        g('config', 'alias.st', 'stash')
        g('config', 'alias.away', '!cd src && git reset --hard')
        # 書きかけが無ければ、どれも出ない（場所を読めない物を除く）
        ck(False, *tracked, *[w for w in ways if 'UNKNOWN' not in w and '+1' not in w and 'ls | while' not in w and "'x\n" not in w and '$(pwd)' not in w], *safe, why='書きかけが無い')
        # リポジトリの一番上へ移る、よくある書き方（#258）。書きかけが無ければ、どれも出ない
        tops = [c for t in ('"$(git rev-parse --show-toplevel)"', '$(git rev-parse --show-toplevel 2>/dev/null)', '"$(git rev-parse --show-toplevel)/src"', '`git rev-parse --show-toplevel`')
                for c in (f'cd {t} && git checkout topic', f'cd {t} && git reset --hard', f'cd src; cd {t} && git stash', f'R={t}; cd "$R" && git stash')] + ['git -C "$(git rev-parse --show-toplevel)" stash']
        ck(False, *tops, why='書きかけが無い')
        ck(True, 'git worktree remove --force "$1"', 'git worktree remove -f $W', 'while read w; do git worktree remove --force "$w"; done', 'cd /tmp && cd "$(git rev-parse --show-toplevel)" && git reset --hard', why='場所を読めない')
        ck(False, 'git worktree remove "$1"', why='--force が無ければ、git 自身が断る')
        ck(True, 'cd "$UNKNOWN_DIR" && git stash', 'git -C $X stash', 'git -C "$X" clean -fd', 'git -C "$X" reset --hard', 'git -C "$X" checkout -- a.txt', 'git -C "$X" stash drop', 'git -C "$X" worktree remove --force w', 'git -C "$X" pull --rebase --autostash', 'pushd +1; git stash', why='場所や操作を読めない')
        (repo / 'a.txt').write_text('2\n', encoding='utf-8')
        ck(True, *tracked, why='追跡しているファイルの書きかけ')
        ck(True, *ways, why='書き方の違い')
        ck(True, *[c for c in tops if 'checkout' not in c], why='一番上へ移ってから消す')
        ck(False, *[c for c in tops if 'checkout' in c], why='一番上へ移って、枝を移るだけ')
        ck(False, *safe, why='消さない操作')
        # `<<` の文の終わりは、シェルと同じに読む。文の中の例は命令ではなく、終わりの印の後ろは命令
        note = "cat > /x/r.md <<'END'\n手順\n"
        ck(False, *[f'{note}{x}\ngit checkout -- a.txt\nEND' for x in ('   END', '\tEND', 'END ', 'END x', 'xEND')], why='<< の文の中')
        ck(True, *[f'{note}{x}\nEND\ngit checkout -- a.txt' for x in ('   END', 'x')], why='<< の文の後ろ')
        ck(False, "cat <<-'END'\n  END\ngit stash\n\tEND", 'cat <<END\nx\\\nEND\ngit stash\nEND', "cat <<'A B'\nA\ngit stash\nA B", "cat <<A <<'B'\nB\nA\ngit stash\nB",
           *[f"git commit -m \"$(cat <<'EOF'\n{x}\n git stash の話\nEOF\n)\"" for x in ("don't", '1) a', '"', '(', '  EOF')], why='<< の文の中')
        ck(True, "cat <<-'END'\nx\n\t\tEND\ngit stash", 'cat <<\\END\nx\\\nEND\ngit stash', 'cat <<E"N"D\nx\nEND\ngit stash', "cat <<'A B'\nx\nA B\ngit stash", "cat <<A <<'B'\nA\nx\nB\ngit stash",
           "git commit -m \"$(cat <<'EOF'\n1) don't\nEOF\n)\" && git stash", "x=$(cat <<'EOF'\n1) don't\nEOF\ngit stash)", 'x=$(echo $((1 << 2))); git stash', 'x=$(cat <<< "a"); git stash',
           'bash <<EOF\n  EOF\ngit stash\nEOF', why='<< の文の後ろか、シェルに渡す文')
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
        ck(True, 'git stash -u', 'git stash --include-untracked', 'git stash -a', 'git clean -f', 'git clean -fd', 'git clean -xdf', 'git clean -f -- memo.txt', 'git clean --force', 'git clean -fd 2>&1', 'git clean -fd 2>&1 | tail -3', 'git clean -fdx > out.log', 'git stash push -u -m x 2>&1',
           'git add -A && git stash', 'git add . && git stash push -m x', 'git add -A; git reset --hard', 'git add memo.txt && git stash', 'git stage -A && git stash', 'git ls-files -o | xargs git add; git stash', 'git add "$F"; git reset --hard',
           'git add -A; git commit -m x; git reset --hard', 'cd src; git add -A ..; git stash', why='新しいファイル')
        # add と消す操作で、場所の書き方が違う（#258）
        ck(True, 'git add memo.txt && cd src && git reset --hard', 'git add memo.txt; git -C src stash', f'git -C "{repo}" add -A; git stash', '(cd src; git add ../memo.txt); git stash', 'cd src && git add .. && cd .. && git reset --hard',
           'cd "$(git rev-parse --show-toplevel)" && git add memo.txt && git stash', why='add と消す操作で、場所の書き方が違う')
        ck(False, 'git add memo.txt && cd src && git stash -- .', 'cd src; git add .; cd ..; git stash', 'git add -A && cd src && git commit -m x && git stash', why='add した物を消さない')
        ck(False, 'git stash', 'git reset --hard', 'git checkout .', 'git clean -n', 'git clean', 'git clean -fdn', 'git clean -f src', 'git clean -fd -e memo.txt -e dir',
           'git add -u && git stash', 'git add -n . && git stash', 'git add src && git stash', 'git add -A && git commit -m x && git stash', 'git add memo.txt && git stash -- src', 'git stash; git add -A', why='新しいファイルを消さない操作')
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
        g('config', 'pull.rebase', 'true')
        ck(True, 'git pull', why='設定の pull.rebase と autoStash')
        ck(False, 'git pull --no-rebase', 'git pull --no-autostash', why='autoStash を使わない')
        # 別の作業ツリー
        fresh()
        g('worktree', 'add', '-q', str(other), 'topic')
        ck(False, f'git worktree remove --force "{other}"', f'cd "{other}" && git stash', why='別の作業ツリーに書きかけが無い')
        (other / 'memo').write_text('x', encoding='utf-8')
        (other / 'a.txt').write_text('2\n', encoding='utf-8')
        ck(True, f'git worktree remove --force "{other}"', 'git worktree remove -f "../other tree"', f'cd "{other}" && git stash', f'git -C "{other}" stash', why='別の作業ツリーの書きかけ')
        ck(False, 'git stash', f'git worktree remove "{other}"', f'(cd "{other}"; ls); git stash', why='書きかけは別の作業ツリーにある')
        # 中にある別の作業ツリー（-ff のときだけ消える）
        fresh()
        g('worktree', 'add', '-q', str(repo / 'in/tree'), 'topic')
        ck(True, 'git clean -ffdx', 'git clean -ffd 2>&1', 'git clean -f -f -d', 'git clean --force --force -d', why='中の作業ツリーが消える')
        ck(False, 'git clean -fd', 'git clean -fdx', why='中の作業ツリーは残る')
        g('worktree', 'remove', '--force', str(repo / 'in/tree'))
        fresh()
        g('worktree', 'add', '-q', str(other), 'topic')
        (other / 'memo').write_text('x', encoding='utf-8')
        (other / 'a.txt').write_text('2\n', encoding='utf-8')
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
        solo.result()
    finally:
        beside.shutdown()
        shutil.rmtree(td, ignore_errors=True)
    for b in bad:
        print(f'  NG {b}')
    print('self-test: ' + ('OK' if not bad else f'NG（{len(bad)} 件）'))
    return 1 if bad else 0


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1:]))
