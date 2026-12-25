#!/usr/bin/env python3
"""画面のコードに書いたクラスが、**組み立てた CSS に実在するか**を見る（#165）。

    python3 design/harness/tools/class_exists_check.py --config design/class-exists.json

    {"css": ["out/_next/static/css/*.css"], "sources": ["src/app", "src/components"],
     "exclude": ["src/components/vendor"],
     "allow": [{"class": "js-open", "why": "動きを付ける目印。見た目は無い"}]}

## なぜ要るか

Tailwind は、知らないクラス（綴りの誤り・テーマに無いトークンの名前）を**何も言わずに捨てます**。見た目が抜けても
組み立ては通り、直値の検査にも当たりません。だから、組み立てたあとの CSS と照らします。

## 読むもの

- `.tsx`・`.jsx`・`.html` の `className="…"`・`class="…"` と、`className={…}` の中の文字列（条件・配列・テンプレートも）
- `clsx`・`cn`・`classNames`・`twMerge` の呼び出しの中の文字列（`.ts`・`.js` も）
- `group`・`peer`（名前つきも）は、CSS に単独では出ないので外します

## 見ていないもの

- 変数・props・CSS Modules（`styles.x`）で渡すクラス、`` `bg-${色}` `` のように組み立てる名前。**場所の数を毎回出します**
- `cva` など、クラスと設定の名前が混ざる呼び出し。CSS に在るが、当てる所を間違えたクラス
- CSS が古いかどうか。**組み立ての段のあとに回してください**（`--after`）

終了コード: 0 = 全部ある / 1 = 無いクラスか、要らなくなった `allow` がある / 2 = 確かめられない（CSS が無い・クラス 0 件・設定の間違い）
"""
import argparse
import json
import re
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _findings
import _utf8  # noqa: F401  出力の文字コードで死なない（tools/_utf8.py）

MARKUP = {'.tsx', '.jsx', '.html'}
CODE = MARKUP | {'.ts', '.js', '.mjs'}
STRING = r'''"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*\''''
ATTR = re.compile(r'''(?<![\w.-])(?:className|class)\s*=\s*(?:"([^"]*)"|'([^']*)'|(\{))''')
CALL = re.compile(r'(?<![\w.$])(?:clsx|cn|classNames|twMerge)\s*(\()')
MARK = re.compile(r'(?:group|peer)(?:/[\w-]+)?')
TOKEN = re.compile(rf'{STRING}|`|[{{}}()\[\]]', re.S)
#: 文字を比べたり引いたりする所。中の文字列はクラスではない（.includes('x')・map['x']）。.concat() は足すだけ
ASKS = re.compile(r'\.\s*(?!concat\b)[\w$]+\s*\($|[\w$)\]]\s*\[$')
ASKED = re.compile(r'\s*\??\.\s*(?:includes|indexOf|some|every|find|findIndex)\b')


class CannotTell(Exception):
    """確かめられない（終了コード 2）。"""


def css_classes(css):
    """CSS のセレクタに出るクラスの名前。逃がし（`\\:`・`\\32 `）は戻す。"""
    css = re.sub(r'/\*.*?\*/', ' ', css, flags=re.S)
    css = re.sub(rf'(\\.)|{STRING}|url\([^)]*\)', lambda m: m[1] or ' ', css, flags=re.S)
    out = set()
    for prelude in re.findall(r'((?:\\.|[^{};\\])*)\{', css, re.S):
        for name in re.findall(r'\.((?![0-9])(?:\\[0-9a-fA-F]{1,6}\s?|\\.|[\w-]|[^\x00-\x7f])+)', prelude):
            out.add(re.sub(r'\\(?:([0-9a-fA-F]{1,6})\s?|(.))', lambda m: chr(int(m[1], 16)) if m[1] else m[2], name))
    return out


def blank(m):
    return re.sub(r'[^\n]', ' ', m[0])


def template(src, i):
    """`src[i]` の ` から始まるテンプレートを読む。(文字の部分 [(位置, 字, 途中で切れているか)], 埋め込み [(始め, 終わり)], 次の位置)。"""
    texts, holes, start = [], [], i + 1
    i += 1
    while i < len(src) and src[i] != '`':
        if src[i] == '\\':
            i += 2
        elif src.startswith('${', i):
            texts.append((start, src[start:i]))
            end = block(src, i + 1)[1]
            holes.append((i + 2, end - 1))
            i = start = end
        else:
            i += 1
    texts.append((start, src[start:i]))
    return texts, holes, i + 1


def block(src, i):
    """`src[i]` の開き括弧から、対になる閉じ括弧の次まで。(中の文字列 [(位置, 字)], 次の位置, 読めない所の数)。"""
    out, unread, end, stack = [], 0, None, []         # stack: (中を読まないか, 開いたときの件数)
    while end is None:
        m = TOKEN.search(src, i)
        if not m:
            return out, len(src), unread + 1
        t, i = m[0], m.end()
        if t in '{([':
            stack.append((bool(stack) and (stack[-1][0] or t != '{' and bool(ASKS.search(src[max(0, i - 80):i]))), len(out)))
        elif t in '})]':
            mute, had = stack.pop()
            if mute or t == ']' and ASKED.match(src, i):
                del out[had:]
            if not stack:
                end = i
        elif t == '`':
            texts, holes, i = template(src, m.start())
            for n, (at, s) in enumerate(texts):
                # 埋め込みにくっついた語（bg-${色}）は、名前が決まらない
                left = n > 0 and s[:1].strip() != ''
                right = n < len(holes) and s[-1:].strip() != ''
                words = [(w.start(), w[0]) for w in re.finditer(r'\S+', s)]
                keep = words[1 if left else 0:len(words) - (1 if right else 0)]
                out += [(at + p, w) for p, w in keep]
            for n, (a, b) in enumerate(holes):
                if texts[n][1][-1:].strip() or texts[n + 1][1][:1].strip():
                    unread += 1
                    continue
                inner, _, odd = block('(' + src[a:b] + ')', 0)
                out += [(a + p - 1, w) for p, w in inner]
                unread += odd or not inner
        elif not re.search(r'[=!]==?\s*$', src[:m.start()][-6:]) and not re.match(r'\s*[=!]==?', src[i:i + 6]):
            out.append((m.start() + 1, t[1:-1]))        # 比べる相手の文字（tab === 'home'）はクラスではない
    return out, end, unread


def written(path):
    """そのファイルに書いてあるクラス [(行, クラス)] と、名前が決まらない所の数。"""
    src = re.sub(r'/\*.*?\*/|<!--.*?-->|(?<=[\n;{}])[ \t]*//[^\n]*', blank, '\n' + path.read_text(encoding='utf-8'), flags=re.S)
    found, unread, done = [], 0, 0
    spots = [(m, 'attr') for m in ATTR.finditer(src)] if path.suffix in MARKUP else []
    spots += [(m, 'call') for m in CALL.finditer(src)]
    for m, kind in sorted(spots, key=lambda x: x[0].start()):
        if m.start() < done:            # className={clsx(…)} の中の clsx は、もう読んだ
            continue
        if kind == 'attr' and not m[3]:
            found.append((m.end(), m[1] if m[1] is not None else m[2]))
            continue
        inner, done, odd = block(src, m.end() - 1)
        found += inner
        unread += odd or not inner
    rows = {(src.count('\n', 0, at + w.start()), w[0]) for at, s in found for w in re.finditer(r'\S+', s)}
    return sorted(rows), unread


def load(path):
    try:
        d = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError) as e:
        raise CannotTell(f'設定を読めません: {path}（{type(e).__name__}）') from e
    if not isinstance(d, dict) or set(d) - {'css', 'sources', 'exclude', 'allow'}:
        raise CannotTell('設定に書けるのは css・sources・exclude・allow だけです')
    for key in ('css', 'sources', 'exclude'):
        v = d.setdefault(key, [])
        if not isinstance(v, list) or not all(isinstance(x, str) and x.strip() for x in v) or (key != 'exclude' and not v):
            raise CannotTell(f'{key} は、パスの配列で書きます')
    allow = d.setdefault('allow', [])
    if not isinstance(allow, list) or not all(isinstance(a, dict) and set(a) == {'class', 'why'}
                                              and all(isinstance(x, str) and x.strip() for x in a.values()) for a in allow):
        raise CannotTell('allow は {"class": …, "why": 理由} の配列で書きます')
    return d


def check(conf, root):
    known, files = set(), sorted({p for g in conf['css'] for p in root.glob(g) if p.is_file()})
    if not files:
        raise CannotTell(f'組み立てた CSS がありません（{"・".join(conf["css"])}）。先に組み立ててください')
    for p in files:
        known |= css_classes(p.read_text(encoding='utf-8'))
    if not known:
        raise CannotTell('組み立てた CSS から、クラスを1つも読めません')
    gone = [root / x for x in conf['exclude']]
    allow, used, missing, seen, unread = {a['class'] for a in conf['allow']}, set(), [], 0, 0
    for s in conf['sources']:
        if not (root / s).exists():
            raise CannotTell(f'sources のパスがありません: {s}')
        for p in sorted([root / s] if (root / s).is_file() else (root / s).rglob('*')):
            if p.suffix not in CODE or not p.is_file() or 'node_modules' in p.parts or any(p == g or g in p.parents for g in gone):
                continue
            rows, odd = written(p)
            seen, unread = seen + len(rows), unread + odd
            for line, name in rows:
                if name in known or MARK.fullmatch(name):
                    continue
                if name in allow:
                    used.add(name)
                else:
                    missing.append((p.relative_to(root).as_posix(), line, name))
    if not seen:
        raise CannotTell('コードから、クラスを1つも読めません。sources を確かめてください')
    return {'css': len(files), 'seen': seen, 'unread': unread, 'missing': missing, 'stale': sorted(allow - used)}


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if "--self-test" in argv:
        return self_test()
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--config", type=Path, default=Path('design/class-exists.json'))
    ap.add_argument('--root', type=Path, default=Path('.'))
    a = ap.parse_args(argv)
    try:
        r = check(load(a.config), a.root)
    except (CannotTell, OSError, UnicodeDecodeError) as e:
        print(f'確かめられません: {e}', file=sys.stderr)
        return 2
    for path, line, name in r['missing']:
        print(f'NG: 組み立てた CSS に無いクラスです: {path}:{line} {name}')
    for name in r['stale']:
        print(f'NG: allow の宣言が要らなくなっています（CSS に在るか、もう書いていません）: {name}')
    _findings.tell([(f'{p} {n}', f'{p}:{line} {n} が CSS に無い') for p, line, n in r['missing']]
                   + [(f'allow {n}', f'allow の {n} が要らない') for n in r['stale']])
    print(f'クラス {r["seen"]} 件・無い物 {len(r["missing"])} 件（CSS {r["css"]} ファイル）'
          + (f'。名前が決まらず見ていない所 {r["unread"]} か所（変数・CSS Modules・組み立てる名前）' if r['unread'] else ''))
    return 1 if r['missing'] or r['stale'] else 0


def self_test():
    import contextlib
    import io
    bad = []

    def ck(cond, msg):
        if not cond:
            bad.append(msg)
            print(f'self-test NG: {msg}')
    css = r'''/* .comment{} */ @import url("x.woff"); .p-4{padding:1.5rem;content:".fake{"} .hover\:bg-a:hover,.w-1\/2>.mt-\[3px\]{x:y}
@media (min-width:40.5em){.md\:flex{a:b}.\32xl\:p-0{a:b}.\@container{a:b}} .あ{a:b} .before\:content-\[\'\{\'\]::before{a:b}'''
    want = {'p-4', 'hover:bg-a', 'w-1/2', 'mt-[3px]', 'md:flex', '2xl:p-0', '@container', 'あ', "before:content-['{']"}
    ck(css_classes(css) == want, f'CSS の読み方が違う: {css_classes(css) ^ want}')
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        (root / 'src/skip').mkdir(parents=True)
        (root / 'a.css').write_text(css, encoding='utf-8')
        (root / 'src/skip/x.tsx').write_text('<a className="skipped"/>', encoding='utf-8')
        conf = root / 'c.json'

        def go(body, name='a.tsx', **extra):
            for p in (root / 'src').glob('*.*'):
                p.unlink()
            (root / 'src' / name).write_text(body, encoding='utf-8')
            conf.write_text(json.dumps({'css': ['*.css'], 'sources': ['src'], 'exclude': ['src/skip'], **extra}), encoding='utf-8')
            o = io.StringIO()
            with contextlib.redirect_stdout(o), contextlib.redirect_stderr(o):
                rc = main(['--config', str(conf), '--root', str(root)])
            return rc, o.getvalue()
        for body in ('<a className="p-4 hover:bg-a group/x peer"/>', "<a className='w-1/2'/>", '<a className={on ? "p-4" : \'md:flex\'}/>',
                     '<a className={`p-4 ${on ? "md:flex" : ""} あ`}/>', '<a className={clsx("p-4", {"md:flex": tab === "home"})}/>',
                     '{/* <a className="old"/> */}<a className="p-4"/>', '// className="old"\n<a className="p-4"/>'):
            ck(go(body)[0] == 0, f'在るクラスで落ちた: {body} {go(body)}')
        for body in ('<a className={["x", "y"].includes(k) ? "p-4" : ""}/>', '<a className={m["x"].has("y") && "p-4"}/>', '<a className={["p-4", on && "あ"].filter(Boolean).join(" ")}/>'):
            ck(go(body)[0] == 0, f'比べる相手の文字を、クラスとして読んだ: {body} {go(body)}')
        ck(go('<a className={["p-4", on && "nai"].join(" ")}/>')[0] == 1 and go('<a className={"p-4 ".concat("nai")}/>')[0] == 1, '配列か concat のクラスを読んでいない')
        for body, at in (('<a\n className="p-4 nai"/>', 'a.tsx:2 nai'), ('<a className={on ? "nai" : "p-4"}/>', 'nai'), ('<a className={`p-4 nai ${x}`}/>', 'nai'),
                         ('<a className={`p-4 ${on ? "nai" : ""}`}/>', 'nai'), ('<a className={cn(["p-4", on && "nai"])}/>', 'nai'),
                         ('<a className={f({a: 1}, "nai")} id="p"/>', 'nai')):
            rc, out = go(body)
            ck(rc == 1 and at in out and '無い物 1 件' in out, f'無いクラスを通した: {body} {out}')
        ck(go('const x = cn("nai")', 'a.ts')[0] == 1 and go('<p class="nai">', 'a.html')[0] == 1, '.ts の呼び出しか .html を見ていない')
        ck(go('<a className={`p-4 p${on ? "-4" : "-9"} md:flex`}/>')[0] == 0, '組み立てる名前の切れ端を、クラスとして読んだ')
        rc, out = go('<a className={`p-4 bg-${c}`}/><a className={styles.x}/>')
        ck(rc == 0 and '見ていない所 2 か所' in out, f'名前が決まらない所を言っていない: {out}')
        ck(go('<a className="p-4 js"/>', allow=[{'class': 'js', 'why': '目印'}])[0] == 0 and go('<a className="p-4"/>', allow=[{'class': 'js', 'why': '目印'}])[0] == 1,
           'allow が効かないか、古い宣言を通した')
        for extra in ({'css': ['no/*.css']}, {'sources': ['no']}, {'sources': []}, {'allow': [{'class': 'x'}]}, {'typo': 1}, {'css': 'a.css'}):
            ck(go('<a className="p-4"/>', **extra)[0] == 2, f'確かめられないのに 2 でない: {extra}')
        ck(go('<a id="x"/>')[0] == 2, 'クラス 0 件を通した')
        (root / 'a.css').write_text('a{b:c}', encoding='utf-8')
        ck(go('<a className="p-4"/>')[0] == 2, 'クラスの無い CSS を通した')
    print('self-test: ' + ('NG' if bad else 'OK（CSS の逃がし・条件とテンプレート・見ていない所・宣言・確かめられない形）'))
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
