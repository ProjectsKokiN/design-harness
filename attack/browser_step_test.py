#!/usr/bin/env python3
"""GitHub の検査のブラウザの段が、**1つ落ちても全部を回し、そのうえで落ちるか**を見る。

`.github/workflows/attack.yml` から段の中身を抜き出し、作り物の node と npx で回す。2026-12-25、操作の試験が落ちたところで
段が終わり、描画の試験が Linux で通るのかが分からなかった。
"""
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STEP = 'WebKitとChromiumの操作・描画の試験'


def main():
    text = (ROOT / '.github/workflows/attack.yml').read_text(encoding='utf-8')
    found = re.search(rf'- name: {STEP}\n        run: \|\n((?:          .*\n|\n)+)', text)
    if not found:
        print(f'browser_step_test: 「{STEP}」の段が読めません')
        return 2
    script = re.sub(r'(?m)^ {10}', '', found[1])
    want = sorted(f'attack/{p.name}' for p in (ROOT / 'attack').glob('web_*_test.mjs'))
    ng = [] if want else ['ブラウザの試験が1つもありません']
    # 画面の試験は Mac の job だけで回す。前の job を待つ書き方（needs）や、落ちても通す書き方は使わない
    jobs = dict(re.findall(r'(?ms)^  (\w+):\n(.*?)(?=^  \w+:\n|\Z)', text.split('\njobs:\n', 1)[-1]))
    where = [n for n, body in jobs.items() if re.search(r'attack/web_\S*_test\.mjs', body)]
    if where != ['browser'] or 'runs-on: macos-latest' not in jobs['browser'] or 'runs-on: ubuntu-latest' not in jobs.get('attack', ''):
        ng.append(f'画面の試験を回す job が違います: {where}・全部の job {list(jobs)}')
    ng += ['needs があります（2つの job は並んで回す）'] if re.search(r'(?m)^\s*needs\s*:', text) else []
    # 印を付けた後ろの段も、落ちた検査を通したことにしない（continue-on-error は使わない）
    ng += ['continue-on-error があります'] if re.search(r'(?m)^\s*continue-on-error\s*:', text) else []
    with tempfile.TemporaryDirectory() as td:
        for tool, body in (('node', 'echo "ran $2"\nfor b in $NG_TESTS; do [ "$b" = "$2" ] && exit 1; done\nexit 0\n'), ('npx', 'exit ${NG_NPX:-0}\n')):
            p = Path(td) / tool
            p.write_text('#!/bin/sh\n' + body, encoding='utf-8')
            p.chmod(0o755)

        def run(**env):
            r = subprocess.run(['bash', '-e', '-c', script], cwd=ROOT, capture_output=True, text=True, encoding='utf-8',
                               env={**os.environ, 'PATH': f'{td}:{os.environ["PATH"]}', 'NG_TESTS': '', **env})
            return r.returncode, re.findall(r'(?m)^ran (.+)$', r.stdout), r.stdout
        for name, bad in [('全部通る', []), *((f'{t} だけ落ちる', [t]) for t in want), ('全部落ちる', want)]:
            rc, ran, out = run(NG_TESTS=' '.join(bad))
            if rc != (1 if bad else 0) or sorted(ran) != want or any(b not in out.split('落ちた試験:')[-1] for b in bad):
                ng.append(f'{name}: 終了 {rc}・回した {ran}')
        rc, ran, _ = run(NG_NPX='1')
        if rc == 0 or ran:
            ng.append(f'ブラウザを用意できないのに進みました（終了 {rc}）')
    print('\n'.join('NG: ' + x for x in ng))
    print('browser_step_test:', f'NG（{len(ng)} 件）' if ng else f'OK（試験 {len(want)} 本）')
    return 1 if ng else 0


if __name__ == '__main__':
    sys.exit(main())
