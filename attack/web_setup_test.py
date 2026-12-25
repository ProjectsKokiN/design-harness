"""Web導入文書の規則例を本物のエンジンで試す（#165）。"""
import json
import os
import re
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'tools'))
import class_exists_check  # noqa: E402
import design_source_check  # noqa: E402
import web_setup_check  # noqa: E402


def try_examples(examples):
    """導入の検査3本の設定の例を、本物の道具に読ませる。書き方が違えば、道具が例外を出す。"""
    kinds = {'source': web_setup_check, 'packages': design_source_check, 'css': class_exists_check}
    tried = Counter()
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / 'x.json'
        for x in examples:
            for key, tool in kinds.items():
                if key in x:
                    p.write_text(json.dumps(x), encoding='utf-8')
                    tool.load(p)
                    tried[key] += 1
    if set(tried) != set(kinds):
        raise AssertionError(f'手順書に例が無い検査があります: {set(kinds) - set(tried)}')
    return sum(tried.values())


def check_words():
    """手順書の節の番号と、Playwright の版が、道具とハーネスの実物と合っているか。"""
    source = (ROOT / 'docs/web-setup.md').read_text(encoding='utf-8')
    heads = set(re.findall(r'(?m)^## ([0-9.]+?)\.? ', source))
    lost = {s[4] for s in web_setup_check.STEPS} - heads
    if lost:
        raise AssertionError(f'web_setup_check.py が案内する節が、手順書にありません: {lost}')
    want = json.loads((ROOT / 'package.json').read_text(encoding='utf-8'))['dependencies']['playwright']
    if f'いまは {want}' not in source:
        raise AssertionError(f'手順書の Playwright の版が、package.json（{want}）と違います')


def main():
    check_words()
    source = (ROOT / 'docs/web-setup.md').read_text(encoding='utf-8')
    examples = [json.loads(x) for x in re.findall(r'```json\n(.*?)\n```', source, re.S)
                if x.lstrip().startswith('{')]        # 設定の一部だけを抜いた例は、そのままでは読めない
    rules = next(x for x in examples if 'extends' in x)
    tried = try_examples(examples)
    rules['extends'] = [str(ROOT / 'rules/web.json')]
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        (root / 'design').mkdir()
        rules['expected_targets'] = 1
        rules['project_root'] = '..'
        p = root / 'design/rules.json'
        p.write_text(json.dumps(rules), encoding='utf-8')
        view = root / 'view.tsx'
        for code, expected in [('const A=()=> <div style={{padding:"var(--gap-xs)"}}/>;', 0),
                               ('const A=()=> <div style={{padding:16}}/>;', 2),
                               ('const A=()=> <div style={externalStyles}/>;', 2)]:
            view.write_text(code, encoding='utf-8')
            r = subprocess.run([sys.executable, str(ROOT / 'engine/design_check.py'), '--rules', str(p), '--all'],
                capture_output=True, text=True, encoding='utf-8', env={**os.environ, 'HARNESS_SOURCE': 'test'})
            if r.returncode != expected:
                raise AssertionError(r.stdout + r.stderr)
    print(f'Web導入例: 正常・違反・未解析の3ケースが期待どおりです。設定の例 {tried} 件も、道具が読めます')
    return 0


if __name__ == '__main__':
    sys.exit(main())
