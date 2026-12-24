#!/usr/bin/env python3
"""**use_figma に渡したコードが、読むだけだと言い切れるか**を見る部品（import するだけ・#229・#231・2026-12-25）。

`figma_guard.py` は、写しのあとの呼び出しを「書き換えたかもしれない」と数えます。読むだけの呼び出しまで数えると、
誰かが Figma を読んだだけで合格が取り消しになります。

**真を返すのは、読むと分かっている命令だけでできているときだけです。**知らない命令・読めない書き方が1つでもあれば偽です。
書き換えを「読むだけ」と間違えるほうが損が大きいので、名前の一覧は「してよいこと」だけを並べます。

- 呼んでよい命令は `CALLS` と `get…`・`find…`。`x[…]()` のように名前が決まらない呼び出しは偽
- 書いてよいのは変数と、**その場で `{}`・`[]` から作った入れ物の1段目**（`out[k] = …`）。節点の欄へ書く形は偽。
  `reduce((o, n) => { o[n.id] = …; return o }, {})` の `o` も、節点かどうかを見分けないので偽
- わざと隠した書き換えを見つける道具ではありません
"""
import re

#: 呼んでも Figma の中身が変わらない命令（JavaScript の物と、Figma の物）
CALLS = set('''push pop shift unshift map filter forEach reduce reduceRight some every includes indexOf lastIndexOf join slice splice concat flat
flatMap sort reverse toSorted toReversed find findIndex findLast findLastIndex at keys values entries fromEntries from of isArray hasOwn hasOwnProperty has get set
add delete clear split trim trimStart trimEnd replace replaceAll match matchAll test exec startsWith endsWith padStart padEnd repeat toFixed
toPrecision toString toLocaleString toUpperCase toLowerCase charCodeAt codePointAt charAt fromCharCode fromCodePoint substring substr normalize
localeCompare stringify parse max min round floor ceil abs imul fill sqrt pow hypot sign trunc log log2 log10 atan2 cos sin all allSettled race resolve reject then catch
finally toISOString now encode decode warn error info is isInteger isFinite isNaN subarray
loadAsync loadAllPagesAsync loadFontAsync listAvailableFontsAsync setCurrentPageAsync exportAsync resolveForConsumer closePlugin notify'''.split())
READS = re.compile(r'(?:get|find)(?!OrCreate)[A-Z]\w*')
#: 呼ばずに渡しただけでも、書き換えになりうる命令の名前（`list.map(figma.createFrame)`）
WRITES = re.compile(r'(?:create|set|remove|append|insert|import|clone|combine|group|ungroup|flatten|union|subtract|intersect|exclude|swap|detach|reset|delete|add'
                    r'|edit|rescale|resize|move|reorder|rename|outline|extend|commit|trigger|undo|save|upload)(?:[A-Z]\w*)?')
GLOBALS = {'String', 'Number', 'Boolean', 'Array', 'Object', 'Set', 'Map', 'Symbol', 'parseInt', 'parseFloat', 'isNaN', 'isFinite', 'BigInt',
           'encodeURIComponent', 'decodeURIComponent', 'escape', 'unescape'}
NEW = {'Map', 'Set', 'WeakMap', 'WeakSet', 'Date', 'RegExp', 'Error', 'TypeError', 'Array', 'Uint8Array', 'TextEncoder', 'TextDecoder'}
STOP = {'eval', 'Function', 'class', 'import', 'with', 'yield', 'arguments', 'Reflect', 'Proxy', 'globalThis', 'window', 'self', 'super', 'fetch', 'XMLHttpRequest',
        '__proto__', 'prototype', 'constructor', 'call', 'apply', 'bind', 'setTimeout', 'setInterval', 'postMessage', 'clientStorage'}
#: 後ろに ( が来ても、呼び出しではない語
WORDS = {'if', 'for', 'while', 'switch', 'catch', 'return', 'typeof', 'await', 'async', 'function', 'of', 'in', 'instanceof', 'new', 'void', 'case', 'else', 'do',
         'throw', 'delete', 'try', 'finally', 'const', 'let', 'var', 'default', 'break', 'continue'}
ASSIGN = {'=', '+=', '-=', '*=', '/=', '%=', '**=', '&&=', '||=', '??=', '<<=', '>>=', '>>>=', '&=', '|=', '^='}
OPS = sorted([*ASSIGN, '=>', '===', '!==', '==', '!=', '<=', '>=', '...', '?.', '++', '--', '&&', '||', '??', '**', '<<', '>>', '>>>', *'{}()[];,<>+-*/%&|^!~?:.@#'],
             key=len, reverse=True)
NAME = re.compile(r'[A-Za-z_$\u0080-\uffff][\w$\u0080-\uffff]*')
NUM = re.compile(r'(?:0[xXbBoO][\da-fA-F_]+|(?:\d[\d_]*\.?[\d_]*|\.\d+)(?:[eE][+-]?\d+)?)n?')
PAIR = {')': '(', ']': '[', '}': '{'}


class Unread(Exception):
    pass


def tokens(code):
    """[(種類, 字, 前に改行があるか)]。種類は name・num・str・op。`${…}` の中も、( ) で囲んだ式として並べる。"""
    out, i, n, line = [], 0, len(code), True

    def add(kind, text):
        nonlocal line
        out.append((kind, text, line))
        line = False

    def template(k):
        """逆引用符の後ろから、閉じた次まで。"""
        add('str', '')
        while k < n:
            if code[k] == '\\':
                k += 2
            elif code[k] == '`':
                return k + 1
            elif code.startswith('${', k):
                depth, j = 1, k + 2
                j = inner(j)
                add('op', '+')
                add('op', '(')
                out.extend(tokens(code[k + 2:j]))
                add('op', ')')
                k = j + 1
                del depth
            else:
                k += 1
        raise Unread('文字列が閉じていません')

    def inner(j):
        """`${` の中を読み飛ばして、閉じる } の位置。"""
        depth = 0
        while j < n:
            c = code[j]
            if c in '\'"':
                m = re.compile(r'(?:[^\\\n]|\\[\s\S])*?' + c).match(code, j + 1)
                if not m:
                    raise Unread('文字列が閉じていません')
                j = m.end()
                continue
            if c == '`':
                j = skip(j + 1)
                continue
            if c == '}' and not depth:
                return j
            depth += (c == '{') - (c == '}')
            j += 1
        raise Unread('文字列が閉じていません')

    def skip(j):
        while j < n:
            if code[j] == '\\':
                j += 2
            elif code[j] == '`':
                return j + 1
            elif code.startswith('${', j):
                j = inner(j + 2) + 1
            else:
                j += 1
        raise Unread('文字列が閉じていません')

    while i < n:
        c = code[i]
        if c == '\n':
            line, i = True, i + 1
        elif c.isspace() or c == '\ufeff':
            i += 1
        elif code.startswith('//', i):
            i = (code.find('\n', i) + 1 or n + 1) - 1
        elif code.startswith('/*', i):
            j = code.find('*/', i + 2)
            if j < 0:
                raise Unread('説明が閉じていません')
            line, i = line or '\n' in code[i:j], j + 2
        elif c in '\'"':
            m = re.compile(r'((?:[^\\\n]|\\[\s\S])*?)' + c).match(code, i + 1)
            if not m:
                raise Unread('文字列が閉じていません')
            add('str', m[1])
            i = m.end()
        elif c == '`':
            i = template(i + 1)
        elif c == '/' and (not out or out[-1][0] == 'op' and out[-1][1] not in (')', ']', '}') or out[-1][:2] in (('name', w) for w in ('return', 'typeof', 'case', 'of', 'in'))):
            m = re.compile(r'/(?:[^\\\n/\[]|\\.|\[(?:[^\\\n\]]|\\.)*\])+/\w*').match(code, i)
            if not m:
                raise Unread('/ を読めません')
            add('str', '')
            i = m.end()
        elif c.isdigit() or c == '.' and code[i + 1:i + 2].isdigit():
            m = NUM.match(code, i)
            add('num', m[0])
            i = m.end()
        elif m := NAME.match(code, i):
            add('name', m[0])
            i = m.end()
        else:
            op = next((o for o in OPS if code.startswith(o, i)), None)
            if op is None or op in '@#':
                raise Unread(f'{c} を読めません')
            if op == '?.' and code[i + 2:i + 3].isdigit():
                op = '?'
            add('op', op)
            i += len(op)
    return out


def why_not(code):
    """読むだけと言い切れない理由。言い切れるなら None。"""
    try:
        ts = tokens(str(code))
    except Unread as e:
        return str(e)
    t = [x[1] if x[0] in ('op', 'name') else '\0' for x in ts] + [''] * 4      # 文字列と数は、名前や記号と間違えない形にする
    kind, n = [x[0] for x in ts] + [''] * 4, len(ts)
    mate, stack = {}, []
    for i in range(n):
        if kind[i] == 'op' and t[i] in '([{':
            stack.append(i)
        elif kind[i] == 'op' and t[i] in PAIR:
            if not stack or t[stack[-1]] != PAIR[t[i]]:
                return 'かっこが合いません'
            j = stack.pop()
            mate[i], mate[j] = j, i
    if stack:
        return 'かっこが合いません'
    member = [i > 0 and t[i - 1] in ('.', '?.') for i in range(n)]
    # 名前がどこで決まるか
    params, picked, funcs, boxes, writes = set(), set(), set(), {}, {}

    def names(a, b):
        return {t[k] for k in range(a, b) if kind[k] == 'name' and not member[k]}

    for i in range(n):
        if t[i] == '=>':
            params |= {t[i - 1]} if kind[i - 1] == 'name' else names(mate[i - 1], i) if t[i - 1] == ')' else set()
        elif t[i] == '(' and t[mate[i] + 1] == '{' and (t[i - 1] == 'catch' or i and kind[i - 1] == 'name' and t[i - 1] not in WORDS or t[i - 1] in ('function', '*')):
            params |= names(i, mate[i])           # function f(…) { ・ f(…) { ・ catch (e) {
        if t[i] in ('const', 'let', 'var') and kind[i] == 'name' and t[i + 1] in ('{', '['):
            picked |= names(i + 1, mate[i + 1])   # 分けて受け取る名前は、中身が節点や、Figma の命令かもしれない
        if t[i] == 'function' and kind[i + 1] == 'name':
            funcs.add(t[i + 1])
        if kind[i] == 'name' and not member[i] and t[i + 1] == '=':
            name, j = t[i], i + 2
            writes[name] = writes.get(name, 0) + 1
            j += t[j] == 'async'
            if t[j] == 'function' or kind[j] == 'name' and t[j + 1] == '=>' or t[j] == '(' and t[mate[j] + 1] == '=>':
                funcs.add(name)
            if t[i - 1] in ('const', 'let', 'var'):
                end = mate[j] if t[j] in ('{', '[') else mate[j + 2] if t[j] == 'new' and t[j + 1] in NEW and t[j + 2] == '(' else None
                if end is not None and (t[end + 1] in (';', ',', '') or ts[end + 1][2] and (kind[end + 1] == 'name' and t[end + 1] not in ('in', 'instanceof') or t[end + 1] == '}')):
                    boxes[name] = boxes.get(name, 0) + 1
    # 入れ物と言えるのは、どこで決めても {} か [] から作っている名前だけ
    boxes = {b for b, k in boxes.items() if writes[b] == k and b not in params | picked | funcs}
    loose = {t[i + 1] for i in range(n) if t[i] in ('const', 'let', 'var') and kind[i + 1] == 'name' and t[i + 2] != '='}
    boxes -= loose

    def target(i):
        """i で終わる書き先が、書いてよい所か。"""
        if kind[i] == 'name' and not member[i]:
            return True                                     # ただの変数
        if t[i] in (']', '}') and t[mate[i] - 1] in ('const', 'let', 'var'):
            return True                                     # const {a} = …
        if kind[i] == 'name':
            root = i - 2
            if t[root] == 'figma' and t[i] == 'skipInvisibleInstanceChildren':
                return True
        elif t[i] == ']':
            root = mate[i] - 1
        else:
            return False
        return root >= 0 and kind[root] == 'name' and not member[root] and t[root] in boxes

    for i in range(n):
        x = t[i]
        if kind[i] == 'name':
            if x in STOP and not (i + 1 < n and t[i + 1] == ':'):
                return f'{x} を使っています'
            if member[i] and t[i + 1] != '(' and WRITES.fullmatch(x) and x != 'set':
                return f'{x} を渡しています'
            if x == 'new' and not member[i] and t[i + 1] not in NEW:
                return f'new {t[i + 1]} を使っています'
            if x == 'delete' and not member[i] and t[i + 1] != ':':
                j = i + 1
                while t[j + 1] in ('.', '?.', '['):
                    j = mate[j + 1] if t[j + 1] == '[' else j + 2
                if not target(j) or kind[j] == 'name' and not member[j]:
                    return '欄を消しています'
            if x == 'of' and i > 1 and member[i - 1]:
                return '欄へ書いています'
            if t[i + 1] == '(' and (member[i] or x not in WORDS):
                if t[mate[i + 1] + 1] == '{' and not member[i]:
                    continue                                # 命令を決めている所
                if member[i]:
                    fresh = x == 'assign' and t[i - 2] == 'Object' and t[i + 2] == '{' and t[mate[i + 2] + 1] in (',', ')')
                    if not (x in CALLS or READS.fullmatch(x) or fresh):
                        return f'{x}() を呼んでいます'
                elif x not in GLOBALS and x not in NEW and x not in funcs and (x not in params or x in picked):
                    return f'{x}() を呼んでいます'
        elif kind[i] == 'op':
            if x == '(' and i and (t[i - 1] in (']', '?.')):
                return '名前の決まらない呼び出しがあります'
            if x == '[' and i and t[i - 1] == 'figma':
                return '名前の決まらない読み方があります'
            if x in ASSIGN and not target(i - 1):
                return '欄へ書いています'
            if x in ('++', '--'):
                j = i + 1
                if kind[j] == 'name' and not (kind[i - 1] == 'name' and t[i - 1] not in WORDS or t[i - 1] in (']', ')')):
                    while t[j + 1] in ('.', '?.', '['):
                        j = mate[j + 1] if t[j + 1] == '[' else j + 2
                else:
                    j = i - 1
                if not target(j):
                    return '欄へ書いています'
    return None


def reads_only(code):
    return isinstance(code, str) and bool(code.strip()) and why_not(code) is None
