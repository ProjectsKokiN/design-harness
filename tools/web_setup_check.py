#!/usr/bin/env python3
"""Web 案件への導入（`docs/web-setup.md`）の、**済んだ手順と、まだの手順を並べる**（#165）。

    python3 design/harness/tools/web_setup_check.py              # 設定は design/web-setup.json

    {
      "source": "figma",
      "notNeeded": {"browser": "画面を持たない部品集なので、開くページが無い"},
      "leftovers": [{"what": "載せ替え前の手書きのトークン", "paths": ["src/styles/old-tokens.css"]}],
      "prototypes": [{"path": "src/app/(proto)/list", "figma": "12:34", "parts": "design/component-map.json",
                      "tokens": "site/tokens.css", "data": "design/fixtures/list.json（実データの写し）",
                      "checks": ["layout", "interaction"], "skip": {"accessibility": "文言が決まってから見る"},
                      "build": "out", "absent": ["out/list*"]}]
    }

## 見るもの

- 手順ごとに、要るファイルと中身があるか（下の `STEPS`）。要らない手順は `notNeeded` に理由を書く
- `source`: 見た目の正。`figma` か `design-system`（公開デザインシステムの配布物）。**手順の一部が替わる**
- 案件の Playwright の版が、ハーネスの `package.json` と同じ数字で固定されているか。違うと、版ごとに別のブラウザが要り、
  片方だけ入れた機体で画面の段が落ちる
- `leftovers`: 載せ替えで消すはずの物が、まだ残っていないか
- `prototypes`: ローカル試作の宣言。Figma の参照先・部品・トークン・見本のデータ・見る検査が決まっているか。
  `absent` に当たる物が組み立てた出力（`build`）に入っていれば、公開に混ざるので落とす

## 見ていないもの

手順の中身が正しいか（ファイルがあることと、`verify.sh` の注釈でない行に道具の名前があることまで。`echo` の中の名前も
「呼んでいる」と数えます）。試作の検査を本当に回したか。要るときだけ行う手順（`BY_CASE`。結果に名前を出します）。

終了コード: 0 = 全部済み / 1 = まだの手順か違反がある / 2 = 確かめられない（設定の間違い・組み立てた出力が無い）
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
import hook_check

HARNESS = Path(__file__).resolve().parent.parent
SOURCES = ('figma', 'design-system')
CHECKS = ('layout', 'interaction', 'accessibility')
SKIP = {'node_modules', '.git', '.next', 'out', 'dist', 'build'}
#: 段の呼び出し。関数の名前は案件で違う（step・stage・note）
GATE = r'''(?m)^\s*(?:(?:step|stage|note)\s+["'$]|(?!echo\b).*\bstage_run\.py\b)'''
#: (名前, 何をするか, 要る物 [(ファイル, 中に要る文字の正規表現)], どの正のときか, 手順書の節)
STEPS = (
    ('engine', '検査器を入れる', [('design/harness/engine/design_check.py', ''), ('design/design_check.py', '')], SOURCES, '2'),
    ('rules', '案件の禁止ルールを作る', [('design/rules.json', r'web\.json')], SOURCES, '3'),
    ('targets', '検査するファイル数の床を書く', [('design/rules.json', '"expected_targets"')], SOURCES, '3'),
    ('tokens', 'トークンを定義したファイルを書く', [('design/rules.json', '"token_sources"')], SOURCES, '3'),
    ('seeds', '種を置く', [('design/seeds/*', '')], SOURCES, '3'),
    ('export', 'Figma を機械で書き出す', [('design/figma/**/variables*.json', ''), ('design/figma/**/frames*.json', '')], ('figma',), '4'),
    ('source', '配布物の版と中身を記録する', [('design/design-source.json', '"recorded"')], ('design-system',), '1.5'),
    ('classes', '書いたクラスが CSS に在るかを見る', [('design/class-exists.json', ''), ('design/verify.sh', r'class_exists_check\.py')], SOURCES, '3.5'),
    ('expectations', '期待値の出どころを見る', [('design/expectations.json', '')], SOURCES, '7'),
    ('browser', 'ブラウザで操作と描画を見る', [('design/web-browser.json', ''), ('design/verify.sh', r'web_browser_check\.mjs')], SOURCES, '8'),
    ('render', '表示した画面を数値で点検する', [('design/web-render.json', ''), ('design/verify.sh', r'web_render_check\.mjs')], SOURCES, '8.5'),
    ('layout', '画面の枠を参照と照らす', [('design/web-layout.json', ''), ('design/verify.sh', r'web_layout_check\.mjs')], SOURCES, '8.6'),
    ('styles', '文字スタイル表に無い字を止める', [('design/web-style.json', ''), ('design/verify.sh', r'web_style_check\.mjs')], SOURCES, '8.7'),
    ('contrast', '文字以外の色の対比を知らせる', [('design/web-contrast.json', ''), ('design/verify.sh', r'web_contrast_check\.mjs')], SOURCES, '8.8'),
    ('gate', '関門へつなぐ', [('design/verify.sh', GATE)], SOURCES, '9'),
    ('push', 'push の前に検査する', [('.githooks/pre-push', r'verify\.sh')], SOURCES, '9'),
)
#: 要るときだけ行うので、済んだかを見られない手順
BY_CASE = '5（大きい画面の分割）・6（Figma の改名と鮮度の更新）'


class CannotTell(Exception):
    """確かめられない（終了コード 2）。"""


def filled(v):
    return isinstance(v, str) and bool(v.strip())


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
    if set(d) - {'source', 'notNeeded', 'leftovers', 'prototypes'} or d.get('source') not in SOURCES:
        raise CannotTell(f'source に {" か ".join(SOURCES)} を書きます。ほかに書けるのは notNeeded・leftovers・prototypes です')
    ids = [s[0] for s in STEPS] + ['playwright']
    skip = d.setdefault('notNeeded', {})
    if not isinstance(skip, dict) or set(skip) - set(ids) or not all(filled(v) for v in skip.values()):
        raise CannotTell(f'notNeeded は {{手順: 理由}} で書きます（手順は {"・".join(ids)}）')
    for r in d.setdefault('leftovers', []):
        if not isinstance(r, dict) or set(r) != {'what', 'paths'} or not filled(r['what']) or not paths_ok(r['paths']):
            raise CannotTell(f'leftovers には what と paths（配列）を書きます: {r}')
    for r in d.setdefault('prototypes', []):
        texts = ('path', 'figma', 'parts', 'tokens', 'data', 'build')
        if not isinstance(r, dict) or set(r) - {*texts, 'checks', 'skip', 'absent'} or not all(filled(r.get(k)) for k in texts) or not paths_ok(r.get('absent')):
            raise CannotTell(f'prototypes には {"・".join(texts)}・checks・absent（配列）を書きます: {r}')
        on, off = r.get('checks'), r.setdefault('skip', {})
        if not isinstance(on, list) or not isinstance(off, dict) or not all(filled(v) for v in off.values()) or sorted([*on, *off]) != sorted(CHECKS):
            raise CannotTell(f'試作 {r["path"]}: {"・".join(CHECKS)} のそれぞれを、checks（見る）か skip（見ない理由）のどちらかに書きます')
    return d


def paths_ok(v):
    return isinstance(v, list) and bool(v) and all(filled(p) and not Path(p).is_absolute() and '..' not in Path(p).parts for p in v)


def lacking(root, needs):
    """足りない物。無ければ空。"""
    out = []
    for pattern, want in needs:
        # 画面のコードが1つ下のフォルダにある案件は、設定を web/design/ に置くことがある
        found = [p for g in (pattern, f'*/{pattern}') for p in root.glob(g) if p.is_file() and not SKIP & set(p.relative_to(root).parts)]
        if not found:
            out.append(f'{pattern} がありません')
            continue
        # 注釈の中の例を、つないだ物と数えない
        texts = ('\n'.join(x for x in p.read_text(encoding='utf-8', errors='replace').splitlines() if not x.lstrip().startswith('#')) for p in found)
        if want and not any(re.search(want, t) for t in texts):
            out.append(f'{pattern} に、段の呼び出し（step "…" など）がありません' if want == GATE else f'{pattern} に {want.replace(chr(92), "")} がありません')
    return out


def hook(root):
    """push の前の検査が、このクローンで効いているか。(足りない物, 確かめられない理由)。"""
    code, lines = hook_check.check(root)
    say = ' '.join(x.strip().replace('**', '') for x in lines if '実害' not in x)
    return ([say], []) if code == 1 else ([], [f'push の前の検査: {say}'] if code else [])


def playwright(root):
    """Playwright の版が、ハーネスと違う package.json。使っていなければ None。"""
    want = read_json(HARNESS / 'package.json')['dependencies']['playwright']
    used, odd = 0, []
    for p in sorted(root.rglob('package.json')):
        rel = p.relative_to(root)
        if SKIP & set(rel.parts) or rel.parts[:2] == ('design', 'harness'):
            continue
        d = read_json(p)
        for name in ('playwright', '@playwright/test', 'playwright-core'):
            for kind in ('dependencies', 'devDependencies'):
                spec = (d.get(kind) or {}).get(name)
                used += spec is not None
                if spec is not None and spec != want:
                    odd.append(f'{rel.as_posix()} の {name} は {spec} です。ハーネスと同じ {want} に固定してください')
    return odd if used else None


def check(conf, root):
    """(手順の行 [(済みか, 名前, 説明)], 確かめられない理由)。"""
    rows, unsure, skip = [], [], conf['notNeeded']
    for key, what, needs, when, section in STEPS:
        if conf['source'] not in when:
            continue
        lack = lacking(root, needs)
        if key == 'push' and key not in skip and not hook_check.in_ci():
            told, odd = hook(root)
            lack = lack if odd else told            # 置き場は案件で違ってよい（効いていれば足りる）
            if odd and not lack:
                unsure += odd
                continue
        if key in skip:
            rows.append((True, key, f'{what} — 要らない（{skip[key]}）'))
        else:
            rows.append((not lack, key, f'{what}（手順書 {section}）' + (f' — {"。".join(lack)}' if lack else '')))
    odd = playwright(root)
    if 'playwright' in skip or odd is None:
        rows.append((True, 'playwright', 'Playwright の版 — ' + (f'要らない（{skip["playwright"]}）' if 'playwright' in skip else '案件では使っていません')))
    else:
        rows.append((not odd, 'playwright', 'Playwright の版（手順書 8）' + (f' — {"。".join(odd)}' if odd else '')))
    for r in conf['leftovers']:
        left = sorted({p.relative_to(root).as_posix() for g in r['paths'] for p in root.glob(g)})
        rows.append((not left, f'残り {r["what"]}', f'載せ替え: {r["what"]}' + (f' — まだ残っています: {"、".join(left[:5])}{" ほか" if len(left) > 5 else ""}' if left else '')))
    for r in conf['prototypes']:
        name, wrong = r['path'], []
        for k in ('path', 'parts', 'tokens'):
            if not (root / r[k]).exists():
                wrong.append(f'{k} に書いた {r[k]} がありません')
        mixed = sorted({p.relative_to(root).as_posix() for g in r['absent'] for p in root.glob(g)})
        if mixed:
            wrong.append(f'**公開する出力に入っています**: {"、".join(mixed[:5])}')
        elif not (root / r['build']).is_dir():
            unsure.append(f'試作 {name}: 組み立てた出力（{r["build"]}）が無いので、公開に混ざらないかを見ていません')
        rows.append((not wrong, f'試作 {name}', f'試作 {name}（見る検査: {"・".join(r["checks"]) or "なし"}'
                     + ''.join(f'／{k} は見ない: {v}' for k, v in r['skip'].items()) + '）' + (f' — {"。".join(wrong)}' if wrong else '')))
    return rows, unsure


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if "--self-test" in argv:
        return self_test()
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--config", type=Path, default=Path('design/web-setup.json'))
    ap.add_argument('--root', type=Path, default=Path('.'))
    a = ap.parse_args(argv)
    try:
        rows, unsure = check(load(a.config), a.root)
    except (CannotTell, OSError) as e:
        print(f'確かめられません: {e}', file=sys.stderr)
        return 2
    for done, _, say in rows:
        print(f'{"済み" if done else "まだ"}: {say}')
    for say in unsure:
        print(f'未確認: {say}')
    print(f'この一覧で見ていない手順: {BY_CASE}。要るときだけ行います')
    todo = [r for r in rows if not r[0]]
    _findings.tell([(key, say) for _, key, say in todo], unsure)
    print(f'手順 {len(rows)} 件のうち、済み {len(rows) - len(todo)}・まだ {len(todo)}・未確認 {len(unsure)}')
    return 1 if todo else 2 if unsure else 0


def self_test():
    import contextlib
    import io
    import os
    import shutil
    import subprocess
    from _gitenv import isolate
    isolate()
    for k in ('CI', 'HARNESS_MACHINE'):         # 案件の CI でも、手元と同じ形を試す
        os.environ.pop(k, None)
    bad = []

    def ck(cond, msg):
        if not cond:
            bad.append(msg)
            print(f'self-test NG: {msg}')
    global HARNESS
    real, want = HARNESS, '9.8.7'
    with tempfile.TemporaryDirectory() as td:
        root, HARNESS = Path(td) / 'prj', Path(td) / 'harness'
        HARNESS.mkdir()
        (HARNESS / 'package.json').write_text(json.dumps({'dependencies': {'playwright': want}}), encoding='utf-8')

        def put(rel, body='{}'):
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_text(body if isinstance(body, str) else json.dumps(body, ensure_ascii=False), encoding='utf-8')

        def go(**conf):
            put('design/web-setup.json', {'source': 'figma', **conf})
            o = io.StringIO()
            with contextlib.redirect_stdout(o), contextlib.redirect_stderr(o):
                rc = main(['--config', str(root / 'design/web-setup.json'), '--root', str(root)])
            return rc, o.getvalue()
        rc, out = go()
        ck(rc == 1 and out.count('まだ: ') == 15 and '未確認: ' not in out and '見ていない手順: 5' in out and '済み: Playwright' in out, f'何も無い案件: {rc} {out}')
        steps = ''.join(f'step "{n}" x {n}\n' for n in ('class_exists_check.py', 'web_browser_check.mjs', 'web_render_check.mjs', 'web_layout_check.mjs', 'web_style_check.mjs', 'web_contrast_check.mjs'))
        rules = {'extends': ['harness/rules/web.json'], 'expected_targets': 3, 'token_sources': ['a.css']}
        subprocess.run(['git', 'init', '-q', str(root)], check=True)
        for rel, body in (('design/harness/engine/design_check.py', ''), ('design/design_check.py', ''), ('design/rules.json', rules),
                          ('design/seeds/a.css', ''), ('design/figma/variables.json', '{}'), ('design/figma/b/frames.json', '{}'), ('design/class-exists.json', '{}'),
                          ('design/expectations.json', '{}'), ('design/web-browser.json', '{}'), ('design/web-render.json', '{}'), ('design/web-layout.json', '{}'), ('design/web-style.json', '{}'), ('design/web-contrast.json', '{}'),
                          ('design/verify.sh', steps), ('.githooks/pre-push', 'bash design/verify.sh')):
            put(rel, body)
        (root / '.githooks/pre-push').chmod(0o755)
        rc, out = go()
        ck(rc == 1 and 'まだ: push の前に検査する' in out and out.count('まだ: ') == 1 and 'git config core.hooksPath .githooks' in out, f'効いていないフックを済みにした: {rc} {out}')
        subprocess.run(['git', '-C', str(root), 'config', 'core.hooksPath', '.githooks'], check=True)
        put('.githooks/pre-push', '#!/bin/sh\n# bash design/verify.sh\nexit 0\n')
        rc, out = go()
        ck(rc == 1 and 'まだ: push の前に検査する' in out, f'検査を呼ぶ行を注釈にしたフックを済みにした: {rc} {out}')
        put('.husky/pre-push', 'bash design/verify.sh')
        (root / '.husky/pre-push').chmod(0o755)
        subprocess.run(['git', '-C', str(root), 'config', 'core.hooksPath', '.husky'], check=True)
        ck(go()[0] == 0, f'別の置き場の正しいフックが済みにならない: {go()}')
        put('.githooks/pre-push', 'bash design/verify.sh')
        subprocess.run(['git', '-C', str(root), 'config', '--unset', 'core.hooksPath'], check=True)
        ck(go(notNeeded={'push': 'CI で見る'})[0] == 0, 'push を要らないと書いても効かない')
        os.environ['CI'] = '1'
        ck(go()[0] == 0, 'CI で、機体の設定を求めた')
        del os.environ['CI']
        subprocess.run(['git', '-C', str(root), 'config', 'core.hooksPath', '.githooks'], check=True)
        ck(go()[0] == 0, f'全部済みで落ちた: {go()}')
        (root / '.git').rename(root / 'git-away')
        rc, out = go()
        ck(rc == 2 and '未確認: push の前の検査' in out and '済み: push' not in out, f'git の外で、push の前の検査を済みと言った: {rc} {out}')
        (root / 'git-away').rename(root / '.git')
        for key in ('expected_targets', 'token_sources'):
            put('design/rules.json', {k: v for k, v in rules.items() if k != key})
            rc, out = go()
            ck(rc == 1 and key in out and out.count('まだ: ') == 1, f'{key} が無いのに済みと言った: {out}')
        put('design/rules.json', rules)
        for body, want_rc in ((steps.replace('step ', 'stage '), 0), (steps.replace('step "', 'python3 tools/stage_run.py --name "'), 0), (steps.replace('step "', 'echo "stage_run.py '), 1)):
            put('design/verify.sh', body)
            rc, out = go()
            ck(rc == want_rc and '(?' not in out, f'段の呼び出しの見分けが違う: {rc} {out}')
        put('design/verify.sh', steps)
        (root / 'web/design').mkdir(parents=True)
        (root / 'design/web-render.json').rename(root / 'web/design/web-render.json')
        ck(go()[0] == 0, 'web/design/ に置いた設定を見つけない')
        (root / 'web/design/web-render.json').rename(root / 'design/web-render.json')
        put('design/verify.sh', steps.replace('step "class', '# step "class'))
        rc, out = go()
        ck(rc == 1 and 'まだ: 書いたクラス' in out and '3.5' in out, f'注釈の中の段を、つないだと数えた: {out}')
        ck(go(notNeeded={'classes': 'CSS Modules だけを使う'})[0] == 0, '要らない手順の宣言が効かない')
        put('design/verify.sh', steps)
        rc, out = go(source='design-system')
        ck(rc == 1 and 'まだ: 配布物の版' in out and 'Figma を機械で' not in out, f'正を替えても手順が替わらない: {out}')
        put('design/design-source.json', '{"recorded": {}}')
        ck(go(source='design-system')[0] == 0, '配布物の手順が済みにならない')
        # Playwright
        for name, spec, rc in (('playwright', want, 0), ('playwright', '^' + want, 1), ('@playwright/test', '1.0.0', 1)):
            put('web/package.json', {'devDependencies': {name: spec}})
            put('design/harness/package.json', {'dependencies': {'playwright': '0.0.1'}})
            put('web/node_modules/x/package.json', {'dependencies': {'playwright': '0.0.1'}})
            got = go()
            ck(got[0] == rc and (rc == 0 or 'web/package.json' in got[1]), f'Playwright {name} {spec}: {got}')
        shutil.rmtree(root / 'web')
        # 載せ替え
        left = [{'what': '手書きのトークン', 'paths': ['src/old*.css']}]
        put('src/old1.css')
        rc, out = go(leftovers=left)
        ck(rc == 1 and 'src/old1.css' in out, f'残っている物を通した: {out}')
        (root / 'src/old1.css').unlink()
        ck(go(leftovers=left)[0] == 0, '消したのに落ちた')
        # 試作
        put('src/proto/a.tsx')
        put('tokens.css')
        one = {'path': 'src/proto', 'figma': '12:34', 'parts': 'design/rules.json', 'tokens': 'tokens.css', 'data': '見本', 'checks': ['layout'],
               'skip': {'interaction': 'まだ押せない', 'accessibility': '文言が未定'}, 'build': 'out', 'absent': ['out/proto*']}
        rc, out = go(prototypes=[one])
        ck(rc == 2 and '未確認' in out, f'出力が無いのに、公開に混ざらないと言った: {out}')
        put('out/index.html')
        rc, out = go(prototypes=[one])
        ck(rc == 0 and '見ない: まだ押せない' in out, f'正しい試作で落ちた: {out}')
        put('out/proto/index.html')
        rc, out = go(prototypes=[one])
        ck(rc == 1 and '公開する出力に入っています' in out, f'公開に混ざった試作を通した: {out}')
        ck(go(prototypes=[{**one, 'tokens': 'nai.css', 'absent': ['out/x']}])[0] == 1, '無いトークンを通した')
        for conf in ({'source': 'x'}, {'typo': 1}, {'notNeeded': {'nai': 'x'}}, {'notNeeded': {'rules': ''}}, {'leftovers': [{'what': 'x', 'paths': []}]},
                     {'leftovers': [{'what': 'x', 'paths': ['../a']}]}, {'prototypes': [{**one, 'skip': {}}]}, {'prototypes': [{**one, 'checks': ['layout', 'interaction']}]},
                     {'prototypes': [{k: v for k, v in one.items() if k != 'figma'}]}):
            ck(go(**conf)[0] == 2, f'設定の間違いを通した: {conf}')
    HARNESS = real
    print('self-test: ' + ('NG' if bad else 'OK（済みとまだ・正の切り替え・Playwright の版・載せ替えの残り・試作・設定の間違い）'))
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
