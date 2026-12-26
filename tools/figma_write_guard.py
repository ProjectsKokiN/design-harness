#!/usr/bin/env python3
"""PreToolUse の hook: **Figma に書き込む直前に、守る物（本人が指定した部品・手直しした画面）に当たる見込みがあれば、本人に確認を出す**（#255・2026-12-26）。

`figma_guard.py` は、書き換えたあとに前後の写しを比べて気づく道具です。気づいたときには、本人が元に戻す手間がかかります。
こちらは、書き込む**前**に、渡そうとしているコードを読みます。Figma には触りません。鍵も要りません。

守る物は、`figma_guard.py` と同じ一覧です（設定の `figmaProtected`。書き方は `docs/figma-guard.md` の3）。
**一覧を宣言していない案件・別の Figma ファイル・読むだけの呼び出しでは、何も言いません。**

| 渡そうとしている物 | すること |
|---|---|
| 守る物・その中の物・外側の枠・使っている部品の元の ID が書いてある。名前で探して守る物に当たる。守る物のあるページの中を探す・ページを消す | **本人に確認を出す**（`ask`）。答える人のいない定期実行では、断られる |
| 守る物に当たるかを読み取れない（ページ全体から探す・`parent` でたどる・ID を組み立てる・ID を関数の引数や読んだ値で渡す・知らない ID・変数とスタイルの書き換え） | 止めずに、**読み取れないことを知らせる**（AI には毎回。本人の画面には、会話ごとに1回） |
| 書いてある ID が、全部、守る物の外だと分かっている。守る物のあるページは、開く・物を足すことにしか使っていない | 何も言わない |

「中の物」「外側の枠」「外だと分かっている物」は、`figma_guard.py` が取った写しと、画面の書き出し（設定の `framesExport`）の ID から決めます。
どちらも無ければ、一覧の ID と名前だけで見るので、「読み取れない」の知らせが増えます。

## 見ていない所

- **見込みで言うだけで、確かに当たるかは分かりません。**守る物を読んで、別の所に書くだけのコードでも、確認が出ます。一覧の `allow` の欄だけを変えるコードでも出ます
- 写しと書き出しを取ったあとに、増えた物・守る物の中へ移した物（古い写しでは「外」のまま）
- 変数・スタイル・部品の元の書き換えが、守る物の見た目を変えるか。使っている部品の元は、写しに出た1段目だけを見る（部品の中の部品は見ない）
- 別のファイルのライブラリを書き換えて、守る物の見た目が変わること
- `setPluginData` などに残した ID を読んで書き換える形・わざと隠した書き方
- 直に書いた ID の並びを、別の名前で受けてから足す形（`const b = ids; b.push(…)`）・`Object.assign` で入れ替える形・`getFileThumbnailNodeAsync` で取った物を書き換える形。外の ID だけが書いてあれば、何も言わない
- 開いたページの中を `figma.currentPage` から探す形は、確認ではなく「読み取れない」の知らせになる。ページに足した物が、守る物の上に重なるかは見ない
- 本人の手作業・ほかの機体・hook を登録していない機体の書き込み（前後の写しで見る）

## 使い方

    （hook として）標準入力に Claude Code の JSON を受け取る。登録のしかたは docs/figma-guard.md の6
    figma_write_guard.py [--config design/figma-freshness.json]
    figma_write_guard.py --self-test
"""
import io
import json
import os
import re
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _utf8  # noqa: E402,F401
import figma_guard as G  # noqa: E402
from _figma_reads import ASSIGN, Unread, reads_only, tokens  # noqa: E402
from figma_direct import NotSure, READ_ERRORS, read_json, when  # noqa: E402

CONFIG = Path('design') / 'figma-freshness.json'
ID = re.compile(r'(?<![\d:;-])(I?)(\d+)[:-](\d+)((?:;\d+:\d+)*)(?![\d:-])')
#: ID の一部だけの字（`'12:' + n`・`[12, 9].join(':')`）
PIECE = re.compile(r'I?\d*:|:\d*')
#: ページや親から広く探す・たどる書き方。何に当たるかは、動かすまで分からない
BROAD = [
    (re.compile(r'\b(?:currentPage|root)\b(?!\s*=[^=])(?!\s*\??\.\s*(?:appendChild|insertChild|name|id|type|loadAsync|backgrounds)\b)'), 'ページの全体から探しています'),
    (re.compile(r'\.\s*parent\b|\{[^{}()]*\bparent\b[^{}()]*\}\s*=(?![=>])'), 'parent で外側へたどっています'),
    (re.compile(r'\bselection\b(?!\s*=[^=])'), '選んでいる物を相手にしています'),
    (re.compile(r'\b(?:getMainComponentAsync|mainComponent|masterComponent|getInstancesAsync|instances)\b'), '部品の元か、使っている側へたどっています'),
    (re.compile(r'\b(?:setValueForMode|removeMode|getLocal\w+|getStyleById\w*|getVariableCollectionById\w*)\b'), '変数かスタイルを相手にしています（守る物の見た目が変わることがあります）'),
    (re.compile(r'\btriggerUndo\b'), '前の操作を取り消しています'),
    (re.compile(r'\b(?:eval|Function|globalThis|Reflect)\b|\bfigma\s*\['), '何を呼ぶかが、動かすまで決まらない書き方です'),
]
FINDS = re.compile(r'\b(?:find\w*|children|filter)\b')
PARTLY = re.compile(r'\b(?:includes|startsWith|endsWith|indexOf|test|match)\b')


def norm(i):
    """比べる形の ID。インスタンスの中の物（I12:9;2:1）は、外のインスタンス（12:9）も返す。"""
    m = ID.fullmatch(i)
    return [f'{m[1]}{m[2]}:{m[3]}{m[4]}', f'{m[2]}:{m[3]}'] if m else []


class Map:
    """守る物と、その周りの ID。inside {ID: 守る物}・around {ID: (守る物, 何か)}・outside {ID}。"""

    def __init__(self, conf):
        self.listed, self.names, self.seen, self.notes = conf.listed, {}, False, []
        self.inside, self.around, self.outside, self.pages = {i: i for i in conf.listed}, {}, set(), set()
        for i, k in conf.listed.items():
            self.names.setdefault(k['name'], i)
        for nodes in [*self.snapshots(conf), *self.export(conf)]:
            self.add(nodes)
        self.outside -= set(self.inside) | set(self.around)

    def snapshots(self, conf):
        try:
            base = G.home(conf)
        except NotSure:
            return
        for p in sorted(base.glob('*/*.json')) if base.is_dir() else []:
            if p.name not in ('before.json', 'after.json'):
                continue
            try:
                doc = read_json(p)
                when(doc['last'])
                yield G.tree(doc) if doc['fileKey'] == conf.file_key else {}
            except (*READ_ERRORS, IndexError):
                self.notes.append(f'写し {p.parent.name} を読めません')

    def export(self, conf):
        """画面の書き出し。行の深さから、親をたどれる形にする。"""
        raw = read_json(conf.path)
        if not raw.get('framesExport'):
            return
        try:
            frames = read_json(conf.path.parent / raw['framesExport'])['frames']
            for f in frames.values():
                nodes, stack = {}, []
                for row, ids in zip(f['rows'], f.get('ids') or []):
                    depth, name, kind = row.split('|')[:3]
                    del stack[int(depth):]
                    for i in ids if isinstance(ids, list) else [ids]:
                        nodes[i] = {'id': i, 'parent': stack[-1] if stack else None, 'name': name, 'type': kind, 'f': {}}
                    stack.append(ids[0] if isinstance(ids, list) else ids)
                yield nodes
        except (*READ_ERRORS, IndexError):
            self.notes.append('画面の書き出し（framesExport）を読めません')

    def add(self, nodes):
        self.seen = self.seen or bool(nodes)
        owner = G.under(nodes, self.listed)
        for i, n in nodes.items():
            top = owner[i]
            if not top:
                self.outside.add(i)
                continue
            self.inside[i] = top
            if i == top:
                self.names.setdefault(n['name'], i)
                p = n['parent']
                while p is not None:
                    self.around[p] = (top, '外側の枠')
                    if nodes[p]['type'] == 'PAGE':
                        self.pages.add(p)
                    p = nodes[p]['parent']
                up = [u[0] for u in n['f'].get('up') or [] if isinstance(u, list) and u]
                for u in up:
                    if u not in self.listed:
                        self.around[u] = (top, '外側の枠')
                self.pages.update(up[-1:])          # 写しは、親からページまでを順に書く（guard_read.js の upOf）。最後がページ
            main = n['f'].get('mainComponent')
            if isinstance(main, dict) and main.get('id'):
                self.around.setdefault(main['id'], (top, '使っている部品の元'))

    def look(self, ident):
        """('hit', 守る物, 何か) | ('out',) | ('unknown',)"""
        for i in norm(ident):
            if i in self.inside:
                return 'hit', self.inside[i], '守る物そのもの' if i in self.listed else 'その中の物'
            if i in self.around:
                return ('hit', *self.around[i])
        return ('out',) if any(i in self.outside for i in norm(ident)) else ('unknown',)


def ids_in(texts):
    return list(dict.fromkeys(m[0] for t in texts for m in ID.finditer(t)))


def literal(ts, k):
    """ts[k] から始まる値が、字と数だけで書いてあるか（字・字の並び・字の対応表）。後ろに計算が続けば偽。"""
    depth = 0
    for j in range(k, len(ts)):
        kind, text, _ = ts[j]
        depth += (text in ('[', '{')) - (text in (']', '}')) if kind == 'op' else 0
        if not (kind in ('str', 'num') or kind == 'op' and text in '[]{},:' or kind == 'name' and (ts[j + 1:j + 2] or [('', '')])[0][1] == ':'):
            return False
        if depth == 0:
            return j + 1 == len(ts) or ts[j + 1][1] in (';', ',', ')', '}') or ts[j + 1][2] and ts[j + 1][0] != 'op'
    return False


def settled(ts, name, deep=True):
    """変数 name の中身が、コードに直に書いた値だけか。入れ直す・足す・関数の引数で受け取る形が1つでもあれば偽。"""
    good, text = False, [t[1] if t[0] != 'str' else '' for t in ts]
    for k, (kind, word, _) in enumerate(ts):
        if kind != 'name' or word != name or k and text[k - 1] in ('.', '?.'):
            continue
        after = text[k + 1:k + 4] + ['', '', '']
        if after[0] == '=':
            if not literal(ts, k + 2):
                return False
            good = True
        elif after[0] in ASSIGN or after[0] == '=>' or after[0] == '.' and after[1] in ('push', 'unshift', 'splice', 'fill') or after[0] == '.' and after[2] == '=':
            return False
        else:
            # 引数の並び `(a, name) =>`・`function f(name)` と、くり返しの頭 `const [name, x] of …`
            a, b = k, k
            while a and (ts[a - 1][0] == 'name' and text[a - 1] not in ('const', 'let', 'var', 'of') or text[a - 1] in (',', '[', '{', ':')):
                a -= 1
            while b + 1 < len(ts) and (ts[b + 1][0] == 'name' and text[b + 1] != 'of' or text[b + 1] in (',', ']', '}', ':')):
                b += 1
            end = text[b + 1:b + 3] + ['', '']
            if a and text[a - 1] == '(' and end[0] == ')' and (end[1] == '=>' or end[1] == '{' and text[a - 2] not in ('if', 'while', 'switch', 'for')):
                return False                                    # 関数・メソッド・catch が受け取る、同じ名前の別の物
            if end[0] == '=' and unpacks(ts, k):
                return False
            if a and text[a - 1] in ('const', 'let', 'var'):
                k = b + 2
                if end[0] != 'of':
                    return False
                if text[k:k + 2] == ['Object', '.'] and text[k + 3:k + 4] == ['(']:
                    k += 4
                if not (literal(ts, k) or deep and k < len(ts) and ts[k][0] == 'name' and text[k + 1:k + 2] == [')'] and settled(ts, text[k], False)):
                    return False
                good = True
            elif after[0] == '[' and '=' in text[k:k + 6]:
                return False
    return good


def unpacks(ts, k):
    """ts[k] が、分けて受け取る側（`[id] = …`・`({name: id} = n)`）にあるか。`map[id] = …` は、鍵に使っているだけ。"""
    depth = 0
    for j in range(k - 1, -1, -1):
        t = ts[j][1] if ts[j][0] == 'op' else ''
        depth += (t in (']', '}')) - (t in ('[', '{'))
        if depth < 0:
            return t == '{' or not (j and (ts[j - 1][0] == 'name' and ts[j - 1][1] not in ('const', 'let', 'var') or ts[j - 1][1] in (')', ']')))
        if t in (';', '(', ')'):
            return False
    return False


def held(ts, s, e, fine):
    """式 ts[s..e] が返す物の使い道が、全部 fine に当たるか。変数に入れたら、その変数の使い道を全部見る。"""
    text = [t[1] if t[0] != 'str' else '' for t in ts] + [''] * 3
    while s and (text[s - 1] == 'await' or text[s - 1] == '(' and text[e + 1] == ')' and (s < 2 or ts[s - 2][0] != 'name' or text[s - 2] in ('await', 'return'))):
        s, e = s - 1, e + (text[s - 1] == '(')
    if fine(text, s, e):
        return True
    ends = e + 1 >= len(ts) or text[e + 1] in (';', ',', '}') or ts[e + 1][2] and ts[e + 1][0] == 'name'
    if s < 2 or text[s - 1] != '=' or ts[s - 2][0] != 'name' or text[s - 3] == '.' and s > 2 or not ends:
        return False
    name = text[s - 2]
    for k, (kind, word, _) in enumerate(ts):
        if kind != 'name' or word != name or s - 2 <= k <= e or k and text[k - 1] in ('.', '?.') or k and text[k - 1] in ('{', ',') and text[k + 1] == ':':
            continue
        if not (fine(text, k, k) or text[k - 1] in ('let', 'var') and text[k + 1] == ';' or text[k - 1] == '!' and text[k + 1] in (')', '&&', '||')
                or text[k - 2:k] == ['if', '('] and text[k + 1] == ')' or text[k + 1] in ('&&', '?') or {text[k - 1], text[k + 1]} & {'===', '!==', '==', '!='}):
            return False
    return True


def reads(text, e, names):
    return text[e + 1] in ('.', '?.') and text[e + 2] in names and text[e + 3] not in ASSIGN


def page_fine(text, s, e):
    """ページを、開く・足す先にする・名前や ID を読む、のどれか。"""
    return text[max(0, s - 2):s] == ['setCurrentPageAsync', '('] and text[e + 1] == ')' or text[max(0, s - 2):s] == ['currentPage', '='] or \
        reads(text, e, ('appendChild', 'insertChild', 'id', 'name', 'type', 'loadAsync'))


def bind_fine(text, s, e):
    """変数（Figma のバリアブル）を、結ぶために渡す・読む、のどちらか。"""
    if reads(text, e, ('id', 'name', 'key', 'resolvedType', 'valuesByMode', 'variableCollectionId', 'resolveForConsumer', 'remote')):
        return True
    depth = 0
    for j in range(s - 1, 0, -1):
        depth += (text[j] in (')', ']', '}')) - (text[j] in ('(', '[', '{'))
        if depth < 0:
            return text[j] == '(' and (text[j - 1].startswith('setBoundVariable') or text[j - 1] == 'createVariableAlias') and text[e + 1] in (',', ')')
        if text[j] == ';':
            break
    return False


def close(ts, k):
    """ts[k] の開きかっこに合う閉じかっこの位置。"""
    depth = 0
    for j in range(k, len(ts)):
        if ts[j][0] == 'op':
            depth += (ts[j][1] in ('(', '[', '{')) - (ts[j][1] in (')', ']', '}'))
            if not depth:
                return j
    return len(ts) - 1


def begin(ts, k):
    """`figma.variables.get…` の、figma の位置。"""
    while k > 1 and ts[k - 1][1] in ('.', '?.') and ts[k - 2][0] == 'name':
        k -= 2
    return k


def only_opened(ts, code, page):
    """守る物のあるページの ID を、開く・物を足すことにしか使っていないと言い切れるか。言い切れなければ偽（確認を出す）。"""
    text = [t[1] if t[0] != 'str' else '' for t in ts] + [''] * 3
    if f'`{page}`' in code:
        return False

    def got(k, one):
        """ts[k] の字か変数が、ページを取る所に渡っていて、取った物の使い道も許す物だけか。"""
        if k > 1 and re.fullmatch(r'getNodeById(?:Async)?', text[k - 2]) and text[k - 1] == '(' and text[k + 1] == ')':
            return held(ts, begin(ts, k - 2), k + 1, page_fine)
        if k > 3 and text[k - 1] in ('===', '!==', '==', '!=') and text[k - 3:k - 1] == ['.', 'id']:
            if text[k - 5:k - 3] == ['.', 'currentPage']:
                return True
            j = next((j for j in range(k - 5, max(-1, k - 10), -1) if text[j] == 'find'), -1)       # figma.root.children.find(p => p.id === "0:1")
            return j > 5 and text[j - 6:j + 2] == ['figma', '.', 'root', '.', 'children', '.', 'find', '('] and text[k - 1] in ('===', '==') and text[k + 1] == ')' and held(ts, j - 6, k + 1, page_fine)
        if one and k > 1 and text[k - 1] == '=' and ts[k - 2][0] == 'name' and text[k - 3:k - 2] != ['.'] and literal(ts, k):
            return all(j == k - 2 or got(j, False) for j, t in enumerate(ts) if t[:2] == ('name', text[k - 2]) and not (j and text[j - 1] in ('.', '?.')))
        return False
    spots = [k for k, t in enumerate(ts) if t[0] == 'str' and page in ids_in([t[1].replace('-', ':')])]
    return all(ts[k][1] == page and got(k, True) for k in spots) and not re.search(r'\bcurrentPage\s*\??\s*\.\s*remove\b', ' '.join(text))


def bends_variable(ts):
    """ID で取ったバリアブルを、結ぶ・読むほかのこと（名前の変更・削除・ほかの関数へ渡す）に使っているか。"""
    return any(t[:2] == ('name', 'getVariableByIdAsync') and not (ts[k + 1:k + 2] and ts[k + 1][1] == '(' and held(ts, begin(ts, k), close(ts, k + 1), bind_fine)) for k, t in enumerate(ts))


def loose_lookup(ts):
    """`getNodeByIdAsync(…)` に渡す ID が、コードに直に書いた物だと言い切れない所があるか。"""
    for k, (kind, word, _) in enumerate(ts):
        if kind != 'name' or not re.fullmatch(r'getNodeById(?:Async)?', word):
            continue
        if ts[k + 1:k + 2] and ts[k + 1][1] == '(' and len(ts) > k + 3:
            arg, then = ts[k + 2], ts[k + 3][1]
            if arg[0] == 'str' and then == ')' or arg[0] == 'name' and then in (')', '.', '[') and settled(ts, arg[1]):
                continue
        return True
    return False


def judge(tool, given, known):
    """(当たる見込みの文, 読み取れない理由)"""
    hits, unsure = {}, []
    code = given.get('code') if tool == 'use_figma' else None
    if isinstance(code, str):
        try:
            ts = tokens(code)
        except Unread as e:
            ts, texts, plain = None, [code], ''
            unsure.append(f'コードを読めません（{e}）')
        if ts is not None:
            texts = [t[1] for t in ts if t[0] == 'str']
            plain = ' '.join('""' if t[0] == 'str' else t[1] for t in ts).replace(' . ', '.').replace(' ?. ', '?.')
            if '`' in code:                 # 逆引用符の字は、部品（tokens）が中身を残さない
                texts.append(code)
                if re.search(r'`[^`]*(?:\d|\}):(?:\d|\$\{)[^`]*`', code) and '${' in code:
                    unsure.append('ID を組み立てています')
            if any(PIECE.fullmatch(t) for t in texts if t != code):
                unsure.append('ID を組み立てています')
        unsure += [why for rx, why in BROAD if rx.search(plain)]
        if 'parent' in texts:
            unsure.append('parent で外側へたどっています')
        if ts is not None and loose_lookup(ts):
            unsure.append('どの ID を相手にするかが、動かすまで決まりません')
        if ts is not None and bends_variable(ts):
            unsure.append('変数かスタイルを相手にしています（守る物の見た目が変わることがあります）')
        if FINDS.search(plain):
            part = PARTLY.search(plain)
            for name, i in known.names.items():
                if any(t == name or part and len(t) > 1 and t in name for t in texts if t != code):
                    hits.setdefault(i, f'名前「{name}」で探しています')
        if not unsure and not ids_in(texts) and not re.search(r'\bfigma\s*\??\.\s*(?:create|import)[A-Z]', plain):
            unsure.append('どこに書き込むか（ID）が、コードに書いてありません')
    else:
        ts, texts = None, [json.dumps(given, ensure_ascii=False)]
        if not ids_in(texts):
            unsure.append(f'{tool} が、どこに書き込むかを読み取れません')
    strange = []
    for i in ids_in(texts):
        got = known.look(i)
        if got[0] == 'hit' and got[2] == '外側の枠' and i.replace('-', ':') in known.pages:
            if ts is not None and only_opened(ts, code, i.replace('-', ':')):
                continue
            got = ('hit', got[1], '守る物のあるページで、開く・物を足すほかにも使っているかもしれない物')
        if got[0] == 'hit':
            hits.setdefault(got[1], f'{i} は{got[2]}です')
        elif got[0] == 'unknown' and ':' in i:         # 12-9 の形は、日付や番号のこともある。守る物に当たるときだけ見る
            strange.append(i)
    if strange:
        unsure.append(f'守る物の中か外か分からない ID があります（{"・".join(strange[:5])}{" ほか" if len(strange) > 5 else ""}）')
    return hits, list(dict.fromkeys(unsure))


def verdict(data, config=None):
    """hook の答え（dict）か None。"""
    given, name = data.get('tool_input') or {}, str(data.get('tool_name') or '')
    if data.get('hook_event_name', 'PreToolUse') != 'PreToolUse' or not isinstance(given, dict) or 'igma' not in name and 'fileKey' not in given:
        return None
    tool = name.rsplit('__', 1)[-1]
    if G.READ_TOOL.match(tool):
        return None
    path = find_config(data, config)
    if path is None:
        return None
    try:
        raw = read_json(path)
    except READ_ERRORS:
        raw = None
    if not isinstance(raw, dict):
        return tell('Figma の設定（design/figma-freshness.json）を読めないので、守る物があるかを確かめていません')
    key = raw.get('figmaProtected') and str(raw.get('fileKey') or '')
    if not key or key not in json.dumps(given, ensure_ascii=False):
        return None                                                        # 宣言が無い・別のファイル
    code = given.get('code')
    if tool == 'use_figma' and isinstance(code, str) and (reads_only(code) or G.read_only(code, G.known_readers()) or G.is_pasted(code, G.pasted_rows())):
        return None
    try:
        conf = G.Conf(path)
    except NotSure as e:
        return ask(f'Figma に書き込もうとしていますが、守る一覧を読めないので、守る物に当たるかを確かめられません（{e}）')
    if not conf.listed:
        return None
    known = Map(conf)
    hits, unsure = judge(tool, given, known)
    if hits:
        rows = [f'- {conf.listed[i]["name"]}（{i}）: {why}' for i, why in hits.items()]
        return ask('**触らないと決めた物を、Figma で書き換える見込みです。**\n' + '\n'.join(rows) + '\n書き換えてよいときだけ、許可してください。')
    if unsure:
        more = known.notes + ([] if known.seen else ['写しも画面の書き出しも無いので、守る物の中と外の ID が分かりません。先に figma_guard.py before で写しを取ると、分かるようになります'])
        return tell(f'Figma に書き込みますが、守る物（{"・".join(k["name"] for k in conf.listed.values())}）に当たるかを読み取れません: ' + '／'.join([*unsure, *more]))
    return None


def ask(text):
    return {'hookSpecificOutput': {'hookEventName': 'PreToolUse', 'permissionDecision': 'ask', 'permissionDecisionReason': text,
                                   'additionalContext': '守る物に当たる見込みで、本人に確認を出しました。断られたら、同じ書き換えを別の書き方でやり直さず、守る物に触らない形を本人に相談してください。'}}


def tell(text):
    return {'systemMessage': text, 'hookSpecificOutput': {'hookEventName': 'PreToolUse', 'additionalContext': f'{text}。**守る物に当たらないことを、自分で確かめてから進めてください。**'
                                                          '書き換える物の ID をコードに直に書くと、読み取れます。書き換えたら figma_guard.py after で比べてください。'}}


def once(answer, data):
    """「読み取れない」の知らせを、本人の画面には会話ごとに1回だけ出す。**AI には毎回渡す。確認（ask）は毎回出す。**

    過去の本物の呼び出しに当てると、写しの無い案件では書き込みの9割が「読み取れない」だった。毎回出すと、読まれなくなる。
    """
    session = str(data.get('session_id') or '')
    if not answer or 'systemMessage' not in answer or not session:
        return answer
    try:
        mark = Path(tempfile.gettempdir()) / 'harness-figma-write-guard' / re.sub(r'[^\w-]', '_', session)[:80]
        mark.parent.mkdir(exist_ok=True)
        mark.touch(exist_ok=False)
        answer['systemMessage'] += '（この会話では、同じ種類の知らせを画面に出すのはこの1回だけです。確認は毎回出ます）'
    except FileExistsError:
        del answer['systemMessage']
    except OSError:
        pass                    # 印を残せなければ、毎回出す
    return answer


def find_config(data, given=None):
    if given:
        return Path(given)
    for start in (os.environ.get('CLAUDE_PROJECT_DIR'), data.get('cwd')):
        if start:
            here = Path(start)
            for d in (here, *here.parents):
                if (d / CONFIG).is_file():
                    return d / CONFIG
                if (d / '.git').exists():
                    break
    return None


def main(argv):
    if '--self-test' in argv:
        return self_test()
    config = argv[argv.index('--config') + 1] if '--config' in argv[:-1] else None
    try:
        data = json.loads(sys.stdin.buffer.read().decode('utf-8', 'replace'))
    except ValueError:
        return 0                # 入力が hook の形でない。ほかの道具の邪魔をしない
    try:
        answer = once(verdict(data, config), data) if isinstance(data, dict) else None
    except Exception as e:      # noqa: BLE001  守りが壊れたことを、黙って通さない
        answer = tell(f'Figma の守る物を確かめる hook（figma_write_guard.py）が途中で落ちました（{type(e).__name__}: {e}）。守る物に当たるかは分かりません')
    if answer:
        sys.stdout.buffer.write((json.dumps(answer, ensure_ascii=False) + '\n').encode('utf-8'))
    return 0


# ── 自己試験 ────────────────────────────────────────────────

def self_test():
    import subprocess
    from _gitenv import isolate
    from figma_direct import dumps, h64
    isolate()
    os.environ.pop('CLAUDE_PROJECT_DIR', None)
    bad = []
    with tempfile.TemporaryDirectory() as td:
        root = Path(td).resolve()
        (root / 'design').mkdir()
        subprocess.run(['git', 'init', '-q', str(root)], check=True, capture_output=True)

        def put(name, doc):
            p = root / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(doc if isinstance(doc, str) else json.dumps(doc, ensure_ascii=False), encoding='utf-8')

        def conf(**more):
            put('design/figma-freshness.json', {'fileKey': 'KEY', 'figmaProtected': 'list.json', **more})
        put('design/list.json', {'nodes': [{'id': '12:9', 'name': '料金の画面', 'said': '触らないで'}]})
        conf()

        def run(code=None, tool='mcp__figma__use_figma', cwd=root, session='', **given):
            data = {'session_id': session, 'hook_event_name': 'PreToolUse', 'tool_name': tool, 'cwd': str(cwd), 'tool_input': {'fileKey': 'KEY', **({'code': code} if code is not None else {}), **given}}
            return hook(json.dumps(data).encode())

        def hook(sent, argv=()):
            keep, sys.stdin, sys.stdout = (sys.stdin, sys.stdout), io.TextIOWrapper(io.BytesIO(sent)), io.TextIOWrapper(io.BytesIO())
            try:
                rc = main(list(argv))
                said = sys.stdout.buffer.getvalue()
            finally:
                sys.stdin, sys.stdout = keep
            if rc:
                bad.append(f'hook が 0 でない（{rc}）')
            return json.loads(said) if said.strip() else None

        def ck(want, *codes, why='', words=(), **kw):
            for c in codes:
                got = run(c, **kw)
                kind = 'なし' if got is None else '確認' if got['hookSpecificOutput'].get('permissionDecision') == 'ask' else '知らせ' if 'permissionDecision' not in got['hookSpecificOutput'] and got.get('systemMessage') else '?'
                if kind != want or not all(w in json.dumps(got, ensure_ascii=False) for w in words):
                    bad.append(f'{want} のはずが {kind}（{why}）: {str(c)[:110]} → {got}')

        get = 'const n = await figma.getNodeByIdAsync("{}"); '
        hit = [get.format('12:9') + 'n.remove()', "const n = await figma.getNodeByIdAsync('12:9'); n.name = 'x'", 'const n = await figma.getNodeByIdAsync(`12:9`); n.x = 1',
               'for (const id of ["1:2", "12:9"]) { const n = await figma.getNodeByIdAsync(id); n.visible = false }', get.format('I12:9;2:1') + 'n.characters = "x"',
               'const n = figma.currentPage.findOne(n => n.name === "料金の画面"); n.remove()', 'figma.currentPage.findAll(n => n.name.includes("料金")).forEach(n => n.remove())',
               'const p = "https://figma.example/design/KEY/x?node-id=12-9"; const n = await open(p); n.remove()']
        ck('確認', *hit, why='守る物の ID か名前', words=['料金の画面（12:9）', '触らないと決めた物'])
        # hook として本当に起動しても同じ答え（ここだけ別のプロセスで動かす）。設定の場所は --config でも渡せる
        sent = json.dumps({'tool_name': 'mcp__figma__use_figma', 'cwd': str(root), 'tool_input': {'fileKey': 'KEY', 'code': hit[0]}}).encode()
        real = subprocess.run([sys.executable, __file__], input=sent, capture_output=True, cwd=td)
        if real.returncode or real.stderr or json.loads(real.stdout or b'null') != run(hit[0]):
            bad.append(f'起動した hook の答えが違う（{real.returncode}）: {real.stdout.decode()[-200:]}{real.stderr.decode()[-300:]}')
        away = json.dumps({**json.loads(sent), 'cwd': str(root.parent)}).encode()
        if hook(away) is not None or hook(away, ['--config', str(root / 'design/figma-freshness.json')]) is None:
            bad.append('--config で渡した設定を読まない')
        if hook(b'{') is not None or hook(b'[]') is not None:
            bad.append('hook の形でない入力に、何か言った')
        # 途中で落ちたら、黙って通さずに知らせる
        keep, G.Conf = G.Conf, None
        if '途中で落ちました' not in json.dumps(hook(sent), ensure_ascii=False):
            bad.append('**hook が途中で落ちたのに、黙って通した**')
        G.Conf = keep
        for f in G.WRITING:
            if isinstance(f, str) and f.strip() and 'figma.create' not in f and 'figma.import' not in f:
                ck('知らせ', f, why='見本の書き換え')
        unsure = ['figma.currentPage.findAll(n => n.type === "TEXT").forEach(n => { n.fontSize = 12 })', 'const p = figma.currentPage; p.children[0].remove()', 'figma.currentPage.selection[0].remove()',
                  'const n = await figma.getNodeByIdAsync("12:" + 9); n.remove()', 'const n = await figma.getNodeByIdAsync([12, 9].join(":")); n.remove()', 'const a = 12; const n = await figma.getNodeByIdAsync(`${a}:${9}`); n.remove()',
                  'const n = await figma.getNodeByIdAsync(key); n.remove()', get.format('5:5') + 'n.remove()', get.format('5:5') + 'n.parent.remove()', 'v.setValueForMode(m, 1)', 'figma["root"].remove()', 'n.remove(', 'const s = "', None]
        ck('知らせ', *unsure, why='読み取れない', words=['料金の画面', '読み取れません', 'figma_guard.py before'])
        silent = [*G.READING, 'const f = figma.createFrame(); f.name = "新しい"; figma.currentPage.appendChild(f)', 'const f = figma.createText(); f.characters = "料金の画面"', G.reader() and 'const REQ = {"ids":["12:9"]};\n' + G.reader()]
        ck('なし', *silent, why='読むだけ・新しく作るだけ')
        ck('なし', None, why='読むだけの道具', tool='mcp__figma__get_metadata', nodeId='12:9')
        ck('確認', None, why='別の書き込みの道具', tool='mcp__x__figma_upload_assets', nodeId='12-9')
        ck('知らせ', None, why='場所の無い書き込みの道具', tool='mcp__x__upload_assets')
        ck('なし', hit[0], why='別のファイル', fileKey='OTHER')
        ck('なし', 'git stash 12:9', why='Figma でない道具', tool='Bash', fileKey='')
        # 画面への知らせは会話ごとに1回。AI への知らせと、本人への確認は毎回
        import uuid
        talk = f'self-test-{uuid.uuid4().hex}'
        three = [run(unsure[0], session=talk) for _ in range(2)] + [run(unsure[0], session=talk + 'b')]
        if ['systemMessage' in (x or {}) for x in three] != [True, False, True] or not all((x or {}).get('hookSpecificOutput', {}).get('additionalContext') for x in three):
            bad.append(f'**画面への知らせが、会話ごとに1回・AI には毎回、になっていない**: {three}')
        if not all((run(hit[0], session=talk) or {}).get('hookSpecificOutput', {}).get('permissionDecision') == 'ask' for _ in range(2)):
            bad.append('**2回目の確認を出さなかった**')
        for x in (talk, talk + 'b'):
            (Path(tempfile.gettempdir()) / 'harness-figma-write-guard' / x).unlink(missing_ok=True)
        # 写しがあると、中・外側・部品の元・外が分かる
        items = [['1:1', -1, '画面の束', 'FRAME', 0, 0, 1, 1, 0], ['12:9', 0, '料金', 'FRAME', 0, 0, 1, 1, 1], ['12:10', 1, '値段', 'TEXT', 0, 0, 1, 1, 0], ['12:11', 1, 'ボタン', 'INSTANCE', 0, 0, 1, 1, 2], ['1:5', 0, '見出し', 'TEXT', 0, 0, 1, 1, 0]]
        chunks = [{'pool': [{}, {'up': [['1:1', True, 1], ['0:1', True, 1]]}, {'mainComponent': {'id': '2:0', 'name': 'ボタン'}}], 'items': items}]
        snap = {'fileKey': 'KEY', 'first': '2026-12-26T00:00:00+00:00', 'last': '2026-12-26T00:00:01+00:00', 'total': 5, 'chunks': chunks, 'hash': h64(dumps(chunks))}
        put('.git/harness-figma-guard/KEY/直し/before.json', snap)
        for i, word in (('12:10', 'その中の物'), ('I12:11;2:1', 'その中の物'), ('1:1', '外側の枠'), ('0:1', '守る物のあるページ'), ('2:0', '使っている部品の元')):
            ck('確認', get.format(i) + 'n.remove()', why='写しから分かる', words=['料金の画面（12:9）', word])
        ck('確認', 'figma.currentPage.findOne(n => n.name === "料金").remove()', why='写しにある本当の名前')
        ck('なし', get.format('1:5') + 'n.characters = "x"', get.format('I1:5;3:1') + 'n.characters = "料金"', get.format('1:5') + 'n.children[0].remove()', why='**守る物の外の書き込みを止めた**')
        ck('知らせ', get.format('5:5') + 'n.remove()', get.format('1:5') + 'n.parent.remove()', why='知らない ID・たどる')
        if 'figma_guard.py before' in json.dumps(run(get.format('5:5') + 'n.remove()'), ensure_ascii=False):
            bad.append('写しがあるのに、写しを取るように言った')
        # 外の ID が書いてあっても、ほかの物へたどれる書き方は黙って通さない。直に書いた ID を変数に入れただけなら言わない
        out, by = get.format('1:5'), 'const m = await figma.getNodeByIdAsync({}); m.name = "x"'
        ck('知らせ', 'const { parent } = await figma.getNodeByIdAsync("1:5"); parent.remove()', out + 'const {name, parent: p} = n; p.remove()', out + 'n["parent"].remove()',
           'const f = figma.createFrame(); ' + by.format('key'), out + by.format('n.name'), out + by.format('key'), 'const get = id => figma.getNodeByIdAsync(id); (await get("1:5")).name = "x"',
           'function go(a, id) { return figma.getNodeByIdAsync(id) } (await go(1, "1:5")).name = "x"', 'let id = "1:5"; id = n.name; ' + by.format('id'), 'const ids = ["1:5"]; ids.push(n.name); for (const id of ids) { ' + by.format('id') + ' }',
           'const o = {a: "1:5"}; o.a = n.name; ' + by.format('o.a'), 'for (const id of ["1:5", n.name]) { ' + by.format('id') + ' }', 'const id = "1:5" && n.name; ' + by.format('id'), out + '[n.name].map(figma.getNodeByIdAsync).forEach(p => p.then(m => m.remove()))', why='**動かすまで決まらない相手を、黙って通した**')
        ck('なし', 'const id = "1:5"; ' + by.format('id'), 'const id = "1:5"\n' + by.format('id'), 'for (const id of ["1:5"]) { ' + by.format('id') + ' }', 'const ids = ["1:5"]; for (const id of ids) { ' + by.format('id') + ' }',
           'for (const [id, t] of [["1:5", "a"]]) { ' + by.format('id') + ' }', 'const o = {"1:5": "a"}; for (const [id, t] of Object.entries(o)) { ' + by.format('id') + ' }', 'const o = {a: "1:5"}; ' + by.format('o.a'),
           out + 'function add(name, parent) { const t = figma.createText(); parent.appendChild(t) } add("a", n)', why='直に書いた、外の ID')
        # 上の1つずつの条件が、外の ID と一緒でも効く
        one = 'const id = "1:5"; '
        ck('知らせ', one + 'function go(a, id) { return figma.getNodeByIdAsync(id) } (await go(1, n)).name = "x"', one + 'const go = id => figma.getNodeByIdAsync(id); (await go(n)).name = "x"', one + 'const go = async ({id}) => { ' + by.format('id') + ' }',
           one + 'try { x() } catch (id) { ' + by.format('id') + ' }', one + 'const o = {async go(id) { ' + by.format('id') + ' }}', 'let ids = ["1:5"]; ids[0] = n.name; ' + by.format('ids[0]'), 'let id = "1:5"; id += n.name; ' + by.format('id'),
           'let id = "1:5"; id ||= n.name; ' + by.format('id'), 'let id = "1:5"; [id] = [n.name]; ' + by.format('id'), 'let id = "1:5"; ({name: id} = n); ' + by.format('id'), why='**あとから変わる ID を、黙って通した**')
        ck('知らせ', out + by.format('"12:" + 9'), why='組み立てた ID', words=['ID を組み立てています'])
        ck('知らせ', out + 'figma.currentPage.findAll(n => n.type === "TEXT").forEach(n => { n.fontSize = 12 })', out + 'figma.root.children[0].remove()', why='ページの全体', words=['ページの全体から'])
        var = 'const v = await figma.variables.getVariableByIdAsync("VariableID:9:9"); '
        ck('知らせ', out + 'v.setValueForMode(m, 1)', out + 'const s = await figma.getStyleByIdAsync("S:a"); s.paints = []', out + var + 'v.name = "x"', out + var + 'v.remove()', out + var + 'change(v)', out + '(await figma.variables.getVariableByIdAsync("VariableID:9:9")).remove()',
           out + 'const f = id => figma.variables.getVariableByIdAsync(id); (await f("VariableID:9:9")).name = "x"', out + '["a"].map(figma.variables.getVariableByIdAsync).forEach(p => p.then(v => v.remove()))', why='変数とスタイル', words=['変数かスタイルを'])
        ck('知らせ', out + 'n.masterComponent.name = "x"', out + 'figma.triggerUndo()', why='部品の元・取り消し')
        ck('なし', one + 'const m = {}; m[id] = 1; if (id) { ' + by.format('id') + ' }', out + var + 'n.setBoundVariable("width", v)', out + var + 'if (!v) throw 1; n.fills = [figma.variables.setBoundVariableForPaint({type: "SOLID", color: {r: 0, g: 0, b: 0}}, "color", v)]; n.name = v.name',
           out + 'n.setBoundVariable("width", await figma.variables.getVariableByIdAsync("VariableID:9:9"))', why='結ぶだけ・鍵に使うだけ')
        # 守る物のあるページ（0:1）は、開く・足すだけなら言わない。中を探す・消す・ほかへ渡すなら確認
        pg, go = 'const p = await figma.getNodeByIdAsync("0:1"); ', 'await figma.setCurrentPageAsync(p); '
        ck('なし', pg + go + out + 'n.name = "x"', pg + go + 'const f = figma.createFrame(); p.appendChild(f)', 'await figma.setCurrentPageAsync(await figma.getNodeByIdAsync("0:1")); ' + out + 'n.name = "x"', 'const P = "0:1"\nconst p = await figma.getNodeByIdAsync(P)\n' + go + out + 'n.name = "x"',
           pg + 'if (!p) throw new Error("x"); if (figma.currentPage.id !== "0:1") ' + go + out + 'n.name = p.name', '(await figma.getNodeByIdAsync("0:1")).appendChild(figma.createFrame())', why='**ページを開くだけ・足すだけで、確認か知らせが出た**')
        ck('知らせ', 'const p = figma.root.children.find(p => p.id === "0:1"); ' + out + 'n.name = "x"', pg + go + out + 'figma.currentPage.findAll(() => true).forEach(x => x.remove())', why='ページを開いて、全体から探す')
        ck('確認', pg + go + 'p.children[0].remove()', pg + go + 'const q = await figma.getNodeByIdAsync("0:1"); q.children[0].remove()', pg + go + out + 'p.findAll(() => true).forEach(x => x.remove())', pg + 'p.remove()', pg + 'p.name = "x"', pg + go + 'figma.currentPage.remove()', pg + go + out + 'wipe(p)', pg + 'const q = p; q.children[0].remove()',
           'const P = "0:1"; const p = await figma.getNodeByIdAsync(P); p.children[0].remove()', 'const P = "0:1"; wipe(P); ' + out + 'n.name = "x"', '(await figma.getNodeByIdAsync("0:1")).children[0].remove()', 'const {children} = await figma.getNodeByIdAsync("0:1"); children[0].remove()',
           'for (const id of ["0:1", "1:5"]) { ' + by.format('id') + ' }', 'const p = await figma.getNodeByIdAsync(`0:1`); p.children[0].remove()', 'const p = figma.root.children.find(p => p.id === "0:1"); p.children[0].remove()', pg + go + 'const q = await figma.getNodeByIdAsync("1:1"); q.appendChild(p)',
           'let p; p = await figma.getNodeByIdAsync("0:1"); for (const c of p.children) c.remove()', why='**ページの中を探す・消すのに、確認が出ない**', words=['料金の画面（12:9）'])
        ck('確認', pg + go + get.format('12:10') + 'n.remove()', pg + go + get.format('1:1') + 'n.appendChild(p)', why='ページを開いて、守る物・外側の枠に書く')
        put('.git/harness-figma-guard/KEY/直し/after.json', '{')
        ck('知らせ', get.format('5:5') + 'n.remove()', why='壊れた写し', words=['写し 直し を読めません'])
        import shutil
        shutil.rmtree(root / '.git' / 'harness-figma-guard')
        # 画面の書き出しだけでも分かる
        conf(framesExport='frames.json')
        put('design/frames.json', {'frames': {'1:1': {'name': '画面', 'rows': ['0|画面|FRAME|1|1|0|0', '1|料金|FRAME|1|1|0|0', '2|点×2|ELLIPSE|1|1|-|-|at=0,0 1,1', '1|見出し|TEXT|1|1|0|0'], 'ids': ['1:1', '12:9', ['12:20', '12:21'], '1:5']}}})
        ck('確認', get.format('12:21') + 'n.remove()', get.format('1:1') + 'n.remove()', why='書き出しから分かる')
        ck('なし', get.format('1:5') + 'n.characters = "x"', why='書き出しで外と分かる')
        # 宣言が無い案件では、何も変わらない
        for doc in ({'fileKey': 'KEY'}, {'figmaProtected': 'list.json'}):
            put('design/figma-freshness.json', doc)
            ck('なし', *hit, *unsure, why='**宣言が無いのに何か言った**')
        conf(figmaProtected='empty.json')
        put('design/empty.json', {'nodes': []})
        ck('なし', *hit, why='一覧が空')
        conf(figmaProtected='none.json')
        ck('確認', hit[0], why='**守る一覧を読めないのに黙って通した**', words=['守る一覧を読めない'])
        ck('なし', G.READING[0], why='一覧を読めなくても、読むだけなら言わない')
        put('design/figma-freshness.json', '{')
        ck('知らせ', hit[0], why='設定が壊れている')
        conf()
        (root / 'src').mkdir()
        ck('確認', hit[0], why='下のフォルダから', cwd=root / 'src')
        (root / 'design' / 'figma-freshness.json').unlink()
        ck('なし', *hit, why='設定が無い')
    for b in bad:
        print(f'  NG {b}')
    print('self-test: ' + ('OK' if not bad else f'NG（{len(bad)} 件）'))
    return 1 if bad else 0


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1:]))
