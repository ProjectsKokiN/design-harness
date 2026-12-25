#!/usr/bin/env python3
"""**公開デザインシステム（配布物）を正にする案件**で、正が黙って変わっていないかを見る（#165）。

    python3 design/harness/tools/design_source_check.py --config design/design-source.json
    … --record packages --why "2.1.0 に上げた（変更点を確かめた）"
    … --record vendor/ds --from <写し元のフォルダ> --commit <写し元の版> --why "…"

    {
      "packages": [{"name": "@example/tokens", "files": ["dist/tokens.css"]}],
      "files":    [{"path": "design/upstream/tokens.json", "from": "https://…（書き出しの出どころ）"}],
      "copies":   [{"path": "vendor/ds", "from": "https://…（写し元のリポジトリ）",
                    "localChanges": [{"file": "button.css", "why": "押せる範囲を44pxにした", "date": "2026-12-25"}]}]
    }

`--record` が、版とハッシュを同じファイルの `recorded` に書きます（手で書かない）。

## 見るもの

- **packages**: `package.json` の版が固定か（`^`・`~`・範囲・`latest` は不可）。入っている版とファイルの中身が記録と同じか
- **files**: 書き出しなど、手で直してはいけないファイルが記録と同じか
- **copies**: 写した部品が、写した時点のままか。直した物・足した物・消した物は、`localChanges` に理由と日付があるときだけ通す。
  **要らなくなった宣言も落とす**（写しと同じに戻っている）。直しを黙って重ねると、次の版を取り込むときに消える

改行の違い（CRLF と LF）は、同じ中身とみなします。

## 見ていないもの

**`package.json` に書いた版と、入っている版が同じか**（`package.json` だけ上げて入れ直していない形。見るのは固定した書き方かと、
入っている物が記録と同じか）・配布物の中身が正しいか・配布物と Figma のどちらが新しいか・画面がそのトークンを使っているか（使い方は `rules.json` と `class_exists_check.py`）。

終了コード: 0 = 記録と同じ / 1 = 違う / 2 = 確かめられない（設定・記録・入っているパッケージが無い）
"""
import argparse
import datetime
import hashlib
import json
import re
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _findings
import _utf8  # noqa: F401  出力の文字コードで死なない（tools/_utf8.py）

EXACT = re.compile(r'\d+\.\d+\.\d+(?:-[\w.-]+)?')
SHAPE = {'packages': ({'name', 'files'}, {'root'}), 'files': ({'path', 'from'}, set()), 'copies': ({'path', 'from'}, {'localChanges'})}


class CannotTell(Exception):
    """確かめられない（終了コード 2）。"""


def filled(v):
    return isinstance(v, str) and bool(v.strip())


def sha(path):
    try:
        data = path.read_bytes()
    except OSError as e:
        raise CannotTell(f'読めません: {path}（{type(e).__name__}）') from e
    return hashlib.sha256(data if b'\0' in data else data.replace(b'\r\n', b'\n')).hexdigest()


def read_json(path):
    try:
        d = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError) as e:
        raise CannotTell(f'読めません: {path}（{type(e).__name__}）') from e
    if not isinstance(d, dict):
        raise CannotTell(f'{path} は {{…}} の形で書きます')
    return d


def load(path):
    d = read_json(path)
    if set(d) - {*SHAPE, 'recorded'}:
        raise CannotTell(f'設定に書けるのは {"・".join(SHAPE)} だけです（recorded は --record が書きます）')
    for key, (need, may) in SHAPE.items():
        rows = d.setdefault(key, [])
        if not isinstance(rows, list) or not all(isinstance(r, dict) and need <= set(r) <= need | may for r in rows):
            raise CannotTell(f'{key} は、{"・".join(sorted(need))} を持つ物の配列で書きます')
        for r in rows:
            if not all(filled(v) for k, v in r.items() if k not in ('files', 'localChanges')):
                raise CannotTell(f'{key} に空の項目があります: {r}')
            if key == 'packages' and (not isinstance(r['files'], list) or not r['files'] or not all(filled(f) for f in r['files'])):
                raise CannotTell(f'{r["name"]} の files に、画面が読むファイルを1つ以上書きます')
            for c in r.get('localChanges', []):
                if not isinstance(c, dict) or set(c) != {'file', 'why', 'date'} or not all(filled(v) for v in c.values()) \
                        or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', c['date']):
                    raise CannotTell(f'localChanges には file・why・date（年-月-日）を書きます: {c}')
    if not any(d[k] for k in SHAPE):
        raise CannotTell('正にする配布物が、1つも書かれていません')
    rec = d.setdefault('recorded', {})
    if not isinstance(rec, dict):
        raise CannotTell('recorded の形が違います。--record で作り直してください')
    return d


def tree(folder):
    if not folder.is_dir():
        raise CannotTell(f'フォルダがありません: {folder}')
    return {p.relative_to(folder).as_posix(): sha(p) for p in sorted(folder.rglob('*'))
            if p.is_file() and p.name != '.DS_Store' and not {'.git', 'node_modules'} & set(p.relative_to(folder).parts)}


def installed(row, root):
    at = root / row.get('root', '.')
    folder = at / 'node_modules' / row['name']
    if not (folder / 'package.json').is_file():
        raise CannotTell(f'{row["name"]} が入っていません（先に npm ci）')
    return {'version': read_json(folder / 'package.json').get('version'), 'files': {f: sha(folder / f) for f in row['files']}}


def check(conf, root):
    """違いの一覧 [(目印, 説明)]。"""
    out, rec = [], conf['recorded']
    for r in conf['packages']:
        name, at = r['name'], root / r.get('root', '.')
        manifest = read_json(at / 'package.json')
        spec = next((manifest[k][name] for k in ('dependencies', 'devDependencies') if name in (manifest.get(k) or {})), None)
        if spec is None:
            out.append((f'{name} 版', f'{name} が package.json にありません'))
        elif not EXACT.fullmatch(str(spec)):
            out.append((f'{name} 版', f'{name} の版を固定してください（いま {spec}）'))
        was, now = (rec.get('packages') or {}).get(name), installed(r, root)
        if not was:
            raise CannotTell(f'{name} の記録がありません（--record packages）')
        if was.get('version') != now['version']:
            out.append((f'{name} 記録の版', f'{name} の版が記録（{was.get("version")}）と違います（いま {now["version"]}）'))
        out += [(f'{name}/{f}', f'{name}/{f} の中身が記録と違います') for f, h in now['files'].items() if (was.get('files') or {}).get(f) != h]
    for r in conf['files']:
        was = (rec.get('files') or {}).get(r['path'])
        if not was:
            raise CannotTell(f'{r["path"]} の記録がありません（--record files）')
        if sha(root / r['path']) != was:
            out.append((r['path'], f'{r["path"]} の中身が記録と違います（手で直さず、出どころから取り直す）'))
    for r in conf['copies']:
        base = (rec.get('copies') or {}).get(r['path'])
        if not base or not base.get('files'):
            raise CannotTell(f'{r["path"]} の記録がありません（--record {r["path"]} --from <写し元>）')
        was, now, told = base['files'], tree(root / r['path']), {c['file'] for c in r.get('localChanges', [])}
        for f in sorted({*was, *now, *told}):
            say = None if was.get(f) == now.get(f) else '足されています' if f not in was else '消えています' if f not in now else '直されています'
            if say and f not in told:
                out.append((f'{r["path"]}/{f}', f'写しが{say}: {r["path"]}/{f}（案件の部品は別の場所に作るか、localChanges に理由と日付を書く）'))
            elif not say and f in told:
                out.append((f'宣言 {r["path"]}/{f}', f'localChanges にありますが、写しと同じです（宣言を消す）: {r["path"]}/{f}'))
    return out


def record(conf, root, what, why, source, commit):
    if not filled(why) or len(why.strip()) < 10:
        raise CannotTell('--why に、記録し直す理由を10文字以上で書いてください')
    note, rec = {'why': why, 'date': datetime.date.today().isoformat()}, conf['recorded']
    if what == 'packages':
        rec[what] = {r['name']: {**installed(r, root), **note} for r in conf[what]}
    elif what == 'files':
        rec[what] = {r['path']: sha(root / r['path']) for r in conf[what]}
        rec['filesNote'] = note
    else:
        if what not in [r['path'] for r in conf['copies']]:
            raise CannotTell(f'--record に書けるのは packages・files・copies の path です: {what}')
        # いまの写しから記録すると、手で直した所まで「元のまま」になる。写し元から取る
        if not source or not filled(commit):
            raise CannotTell('写しの記録には --from <写し元のフォルダ> と --commit <写し元の版> が要ります')
        if source.resolve() == (root / what).resolve():
            raise CannotTell('--from に、いまの写しは使えません（手で直した所が、元のままと記録されます）')
        there, here = tree(source), tree(root / what)
        told = {c['file'] for r in conf['copies'] if r['path'] == what for c in r.get('localChanges', [])}
        kept = {f: h for f, h in there.items() if f in here or f in told}        # 写し元の試験などは、写していなくてよい
        if not kept:
            raise CannotTell(f'写し元と同じ名前のファイルが、1つもありません: {source}')
        rec.setdefault('copies', {})[what] = {'commit': commit, 'files': kept, **note}
        left = sorted(set(there) - set(kept))
        if left:
            print(f'写していないファイルが {len(left)} 件あります: {"、".join(left[:5])}{" ほか" if len(left) > 5 else ""}')


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if "--self-test" in argv:
        return self_test()
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--config", type=Path, default=Path('design/design-source.json'))
    ap.add_argument('--root', type=Path, default=Path('.'))
    ap.add_argument('--record', metavar='packages|files|写しの場所')
    ap.add_argument('--from', dest='source', type=Path)
    ap.add_argument('--commit')
    ap.add_argument('--why')
    a = ap.parse_args(argv)
    try:
        conf = load(a.config)
        if a.record:
            record(conf, a.root, a.record, a.why, a.source, a.commit)
            a.config.write_text(json.dumps(conf, ensure_ascii=False, indent=2) + '\n', encoding='utf-8', newline='\n')
            print(f'記録しました: {a.record} → {a.config}')
            return 0
        rows = check(conf, a.root)
    except (CannotTell, OSError) as e:
        print(f'確かめられません: {e}', file=sys.stderr)
        return 2
    for _, say in rows:
        print(f'NG: {say}')
    _findings.tell(rows)
    told = sum(len(r.get('localChanges', [])) for r in conf['copies'])
    print(f'配布物: パッケージ {len(conf["packages"])}・ファイル {len(conf["files"])}・写し {len(conf["copies"])}（宣言した直し {told} 件）・違い {len(rows)} 件'
          + ('。package.json に書いた版と、入っている版が同じかは見ていません' if conf['packages'] else ''))
    return 1 if rows else 0


def self_test():
    import contextlib
    import io
    import shutil
    bad = []

    def ck(cond, msg):
        if not cond:
            bad.append(msg)
            print(f'self-test NG: {msg}')
    with tempfile.TemporaryDirectory() as td:
        root = Path(td) / 'prj'
        up = Path(td) / 'up'
        conf = root / 'design/design-source.json'

        def put(path, body):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(body if isinstance(body, str) else json.dumps(body, ensure_ascii=False), encoding='utf-8', newline='')

        def go(*argv):
            o = io.StringIO()
            with contextlib.redirect_stdout(o), contextlib.redirect_stderr(o):
                rc = main(['--config', str(conf), '--root', str(root), *map(str, argv)])
            return rc, o.getvalue()
        base = {'packages': [{'name': '@x/tokens', 'files': ['dist/t.css']}], 'files': [{'path': 'design/up.json', 'from': '書き出し'}],
                'copies': [{'path': 'vendor/ds', 'from': 'https://example.com/ds'}]}

        def package(v='1.2.3', spec='1.2.3', body='a'):
            put(root / 'package.json', {'dependencies': {'@x/tokens': spec}})
            put(root / 'node_modules/@x/tokens/package.json', {'version': v})
            put(root / 'node_modules/@x/tokens/dist/t.css', body)
        package()
        put(root / 'design/up.json', '{}')
        for d in (up, root / 'vendor/ds'):
            put(d / 'b.css', 'b\n')
            put(d / 'c/d.css', 'd\n')
        put(up / 'b.test.js', 'test')
        put(conf, base)
        why = ('--why', '最初に記録しました（試験）')
        ck(go()[0] == 2, '記録が無いのに通した')
        ck(go('--record', 'packages')[0] == 2 and go('--record', 'nai', *why)[0] == 2 and go('--record', 'vendor/ds', *why)[0] == 2, '足りない記録を通した')
        ck(go('--record', 'packages', *why)[0] == 0 and go()[0] == 2 and go('--record', 'files', *why)[0] == 0 and go()[0] == 2, '一部だけの記録で通した')
        ck(go('--record', 'vendor/ds', '--from', root / 'vendor/ds', '--commit', 'x', *why)[0] == 2, 'いまの写しから記録した')
        ck(go('--record', 'vendor/ds', '--from', root / 'design', '--commit', 'x', *why)[0] == 2, '関係の無いフォルダから記録した')
        rc, out = go('--record', 'vendor/ds', '--from', up, '--commit', 'x', *why)
        ck(rc == 0 and 'b.test.js' in out and go()[0] == 0, f'記録どおりなのに落ちた: {out} {go()}')

        def ng(label, *words):
            rc, out = go()
            ck(rc == 1 and all(w in out for w in words), f'{label}を通した: {rc} {out}')
        for spec in ('^1.2.3', '~1.2.3', 'latest', '1.x', '>=1.2.3'):
            package(spec=spec)
            ng(f'固定でない版（{spec}）', '固定してください')
        put(root / 'package.json', {})
        ng('package.json に無い', 'package.json にありません')
        package(v='1.2.4', spec='1.2.4')
        ng('上がった版', '記録（1.2.3）')
        package(body='b')
        ng('同じ版で違う中身', 'dist/t.css の中身')
        shutil.rmtree(root / 'node_modules')
        ck(go()[0] == 2, '入っていないのに 2 でない')
        package()
        put(root / 'design/up.json', '{"a":1}')
        ng('手で直した書き出し', 'design/up.json')
        put(root / 'design/up.json', '{}')
        put(root / 'vendor/ds/b.css', 'b\r\n')
        ck(go()[0] == 0, '改行の違いだけで落ちた')

        def told(*files, **over):
            d = json.loads(conf.read_text(encoding='utf-8'))
            d['copies'][0]['localChanges'] = [{'file': f, 'why': '押せる範囲', 'date': '2026-12-25', **over} for f in files]
            put(conf, d)
        put(root / 'vendor/ds/b.css', 'x')
        ng('直した写し', '直されています')
        told('b.css')
        ck(go()[0] == 0, '宣言した直しで落ちた')
        put(root / 'vendor/ds/b.css', 'b\n')
        ng('要らなくなった宣言', '宣言を消す')
        told()
        put(root / 'vendor/ds/new.css', 'n')
        ng('足した物', '足されています')
        (root / 'vendor/ds/new.css').unlink()
        (root / 'vendor/ds/c/d.css').unlink()
        ng('消した物', '消えています')
        told('c/d.css', date='きのう')
        ck(go()[0] == 2, '日付の無い宣言を通した')
        for odd in ({}, {**base, 'typo': 1}, {**base, 'packages': [{'name': 'x', 'files': []}]}, {**base, 'files': [{'path': 'a'}]}, {**base, 'files': [{'path': 'a', 'from': ''}]}, []):
            put(conf, odd)
            ck(go()[0] == 2, f'設定の間違いを通した: {odd}')
    print('self-test: ' + ('NG' if bad else 'OK（版の固定・中身・写しの直しと宣言・記録の仕方・設定の間違い）'))
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
