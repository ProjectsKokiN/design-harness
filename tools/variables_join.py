#!/usr/bin/env python3
"""変数の書き出し（export_variables.js）が分けて返した物を、1つにつなぐ（#239・2026-12-25）。

use_figma の戻りは約 20KB で切れます。1つのコレクションだけで 42KB になった案件があり、取り切れませんでした。
器は、収まらないときだけ `{"$part": {"n", "of", …}, "items": […]}` の形で分けて返します。

## 使い方

    # 器の PART を 0・1・2… に替えて回し、戻りを1つずつファイルに置いてから
    python3 design/harness/tools/variables_join.py part0.json part1.json part2.json --out design/figma/variables.json

つないだ物は、1回で書き出したときと同じ形です（`$meta.payloadDigest` も同じ値）。

## 終了コード

    0  つないで書いた
    2  つなげない（足りない・重なる・写し間違い・途中で Figma が動いた）。**何も書かない**

捕まえないもの: 中身が、いまの Figma と合っているか（鮮度の検査）
確かめた方法: --self-test（欠け・重なり・1文字の写し間違い・別のときに読んだ物の混ざり）と、attack/exporter_improvement_test.mjs（器との往復）
"""
import argparse
import copy
import json
import sys
from pathlib import Path

_HERE = str(Path(__file__).resolve().parent)
sys.path.insert(0, _HERE)
try:
    import _utf8  # noqa: F401
    from digest_check import fnv1a, payload_digest
finally:
    sys.path.remove(_HERE)


class CannotJoin(ValueError):
    pass


def items_hash(items):
    return fnv1a(json.dumps(items, ensure_ascii=False, sort_keys=True, separators=(',', ':')))


def join(docs):
    parts = {}
    for name, d in docs:
        p = d.get('$part') if isinstance(d, dict) else None
        if not isinstance(p, dict) or not isinstance(d.get('items'), list) or not all(type(p.get(k)) is int for k in ('n', 'of', 'payload', 'items')):
            raise CannotJoin(f'{name}: 分けて返した物の形ではありません（1回に収まった戻りは、そのまま保存してください）')
        if items_hash(d['items']) != p['items']:
            raise CannotJoin(f'{name}: 中身のハッシュが合いません（写し間違いか、一部が欠けています）')
        if p['n'] in parts:
            raise CannotJoin(f'{name}: {p["n"]} 番目が2つあります')
        parts[p['n']] = d
    if not parts:
        raise CannotJoin('つなぐ物がありません')
    if len({(d['$part']['of'], d['$part']['payload']) for d in parts.values()}) != 1:
        raise CannotJoin('別のときに読んだ物が混ざっています（途中で Figma が動いたか、設定が違います）。0 番目から取り直してください')
    of = next(iter(parts.values()))['$part']['of']
    lost = [n for n in range(of) if n not in parts]
    if lost or len(parts) != of:
        raise CannotJoin(f'{of} 個のうち、足りない物があります: {"・".join(map(str, lost))} 番目（器の PART を替えて回してください）')
    out = {'$meta': {}}
    for n in range(of):
        for path, value in copy.deepcopy(parts[n]['items']):
            at = out
            for k in path[:-1]:
                at = at[k]
            if path[-1] == '+':
                at.append(value)
            else:
                at[path[-1]] = value
    want, got = out['$meta'].get('payloadDigest'), payload_digest(out)
    if not isinstance(want, dict) or any(want.get(k) != got[k] for k in ('value', 'chars', 'rows')) or got['value'] != parts[0]['$part']['payload']:
        raise CannotJoin(f'つないだ物の全体のハッシュが合いません（記録 {want}・いま {got}）')
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description='分けて返された変数の書き出しを、1つにつなぐ')
    ap.add_argument('parts', nargs='*', type=Path)
    ap.add_argument('--out', type=Path)
    ap.add_argument('--self-test', action='store_true')
    a = ap.parse_args(argv)
    if a.self_test:
        return self_test()
    if not a.parts or not a.out:
        print('分けて返された物のファイルと、--out が要ります', file=sys.stderr)
        return 2
    try:
        doc = join([(p.name, json.loads(p.read_text(encoding='utf-8'))) for p in a.parts])
    except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError) as e:
        print(f'**つなげませんでした**（何も書いていません）: {e if isinstance(e, CannotJoin) else f"{type(e).__name__}: {e}"}', file=sys.stderr)
        return 2
    a.out.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + '\n', encoding='utf-8', newline='\n')
    n = sum(len(c['variables']) for c in doc['collections'].values())
    print(f'つなぎました: {len(a.parts)} 個 → コレクション {len(doc["collections"])}・変数 {n}（{a.out}）')
    return 0


def self_test():
    import contextlib
    import io
    import tempfile
    bad = []
    doc = {'collections': {'色': {'modes': ['A'], 'variables': [{'name': '赤'}, {'name': '青'}]}}, 'textStyles': []}
    digest = payload_digest(doc)
    rows = [[['$meta', 'payloadDigest'], digest], [['collections'], {}], [['collections', '色'], {}], [['collections', '色', 'modes'], ['A']],
            [['collections', '色', 'variables'], []], [['collections', '色', 'variables', '+'], {'name': '赤'}],
            [['collections', '色', 'variables', '+'], {'name': '青'}], [['textStyles'], []]]

    def part(n, items, of=2, payload=digest['value']):
        return {'$part': {'n': n, 'of': of, 'payload': payload, 'items': items_hash(items)}, 'items': items}
    one, two = part(0, rows[:6]), part(1, rows[6:])
    if join([('b', two), ('a', one)]) != {'$meta': {'payloadDigest': digest}, **doc}:
        bad.append('つないだ中身が違う')
    typo = copy.deepcopy(two)
    typo['items'][0][1]['name'] = '緑'
    for why, given in (('足りない', [one]), ('重なる', [one, one, two]), ('1文字の写し間違い', [one, typo]), ('別のときの物', [one, part(1, rows[6:], payload=1)]),
                       ('分け方の違う物', [one, part(1, rows[6:], of=3)]), ('全体のハッシュが違う', [one, part(1, rows[7:])]), ('分けていない戻り', [doc]), ('何も無い', [])):
        try:
            join([(str(k), d) for k, d in enumerate(given)])
            bad.append(f'**{why}のに、つないだ**')
        except CannotJoin as e:
            if why == '1文字の写し間違い' and not str(e).startswith('1: '):
                bad.append(f'写し間違いのあるファイルを名指ししない: {e}')
    with tempfile.TemporaryDirectory() as td, contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        paths = [Path(td) / f'{k}.json' for k in range(2)]
        for p, d in zip(paths, (one, two)):
            p.write_text(json.dumps(d), encoding='utf-8')
        out = Path(td) / 'out.json'
        if main([str(paths[0]), '--out', str(out)]) != 2 or out.exists():
            bad.append('**足りないのに書いた**')
        if main([*map(str, paths), '--out', str(out)]) != 0 or not out.exists():
            bad.append('そろっているのに書かない')
        if main([]) != 2:
            bad.append('引数が無いのに 2 でない')
    for m in bad:
        print(f'  NG: {m}')
    print('self-test: OK' if not bad else 'self-test: NG')
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
