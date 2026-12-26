#!/usr/bin/env python3
"""**公開する成果物を選ぶ入口（`verify.sh release`・`app-pre-push`・`deploy_check.py`）を、作り物の案件で通して回す**（#194・#211）。

判定の細かい場合分けは `tools/release_check.py --self-test` にある。ここで見るのは、シェルの側がその判定に正しくつながっているか:
ほかの成果物の段を回さないか・落ちた検査や途中で止まった検査が通らないか・push の先から成果物が決まるか・
**設定の無い案件の動きが変わっていないか**。押す先は、一時フォルダに作った空のリポジトリ。
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / 'tools')]
import verify_template_test as vt  # noqa: E402
from _gitenv import isolate  # noqa: E402

REAL = ('release_check.py', 'deploy_check.py', 'not_yet_check.py', '_declared.py')
CONF = {'targets': {
    'app': {'what': 'いまの版', 'inputs': ['web'], 'stages': ['静的解析'], 'environments': {'production': {'operations': {
        '公開': {'approval': 'ask', 'ref': 'refs/heads/main'}}}}},
    'old': {'what': '旧版', 'inputs': ['index.html'], 'stages': ['テスト']}}}


def main():
    isolate()
    git = shutil.which('git')
    ng = []
    with tempfile.TemporaryDirectory() as td:
        base = Path(td)
        home = base / 'home'
        log = home / '.claude' / 'projects' / 'x'
        log.mkdir(parents=True)
        prj, why = vt.build(base, git, REAL)
        if why:
            print(f'release_test: 確かめられません（{why}）')
            return 2

        def sh(*cmd, stub='', **extra):
            env = vt.run_env(home, stub, extra=extra)
            env.pop('CLAUDE_CONFIG_DIR', None)
            env.update(GIT_CONFIG_COUNT='3', GIT_CONFIG_KEY_0='user.name', GIT_CONFIG_VALUE_0='t', GIT_CONFIG_KEY_1='user.email', GIT_CONFIG_VALUE_1='t@t',
                       GIT_CONFIG_KEY_2='commit.gpgsign', GIT_CONFIG_VALUE_2='false')
            r = subprocess.run(cmd, cwd=prj, env=env, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=600)
            return r.returncode, r.stdout + r.stderr

        def ck(name, got, rc, *words, without=()):
            if got[0] != rc or any(w not in got[1] for w in words) or any(w in got[1] for w in without):
                ng.append(f'{name}: 期待 {rc}・実際 {got[0]}（出るはず {words}・出ないはず {without}）\n' + got[1][-2500:])

        def save(rel=None, body=None):
            if rel:
                (prj / rel).parent.mkdir(parents=True, exist_ok=True)
                (prj / rel).write_text(body if isinstance(body, str) else json.dumps(body, ensure_ascii=False), encoding='utf-8')
            sh('git', 'add', '-A')
            sh('git', 'commit', '-qm', 'x')

        def verify(*args, **kw):
            return sh('bash', 'design/verify.sh', *args, **kw)

        def tool(name, *args):
            return sh(sys.executable, f'design/harness/tools/{name}.py', *args)
        deploy = ('deploy_check', '--root', '.', '--target', 'app', '--env', 'production', '--operation', '公開')
        subprocess.run([git, 'init', '-q', '--bare', str(base / 'remote')], check=True)
        sh('git', 'remote', 'add', 'origin', str(base / 'remote'))
        (prj / '.githooks').mkdir()
        shutil.copy(HERE.parent / 'ci' / 'app-pre-push', prj / '.githooks' / 'pre-push')
        (prj / '.githooks' / 'pre-push').chmod(0o755)
        (prj / 'web').mkdir()
        (prj / 'web' / 'a').write_text('1', encoding='utf-8')
        save('index.html', '1')
        sh('git', 'config', 'core.hooksPath', '.githooks')

        # ── 設定の無い案件: 今までどおり ──
        ck('設定が無ければ、旧版の不合格で全体が落ちる', verify(stub='テスト=1'), 1, '=== テスト ===', without=('公開する成果物',))
        ck('設定が無ければ、push は全部の段を回す', sh('git', 'push', '-q', 'origin', 'main', stub='テスト=1'), 1, '=== テスト ===', without=('公開する成果物',))
        ck('比べる入口は、控えと写しで回して見分ける', verify('compare', 'HEAD', stub='テスト=1'), 1, '不合格: テスト', '[未判定]', '記録: ')
        ck('比べる入口に基準が無い', verify('compare'), 2, '基準の版を書いてください', without=('=== 静的解析 ===',))
        ck('設定が無ければ、公開前の確認は Git だけ', tool('deploy_check', '--root', '.'), 0, '作業ツリーに変更なし')
        ck('設定が無いのに release は回さない', verify('release', 'app'), 2, 'commit に入っていません', without=('=== 静的解析 ===',))

        # ── 選んだ成果物の段だけで決まる ──
        save('design/release-targets.json', CONF)
        ck('旧版が落ちていても、いまの版は通る', verify('release', 'app', stub='テスト=1'), 0, '回していません（公開する成果物「app」の段ではありません）',
           '見ていない: テスト（old の段）', '**app の検査は全部通っています。**')
        ck('旧版を選べば、旧版の段を回して止まる', verify('release', 'old', stub='テスト=1'), 1, '不合格: テスト', '見ていない: 静的解析（app の段）')
        ck('旧版の通常例', verify('release', 'old', stub='静的解析=1'), 0, '**old の検査は全部通っています。**')
        ck('全体の検査は、今までどおり旧版で落ちる', verify(stub='テスト=1'), 1, '=== テスト ===', without=('公開の判定',))
        ck('共通の段が落ちれば止まる', verify('release', 'app', stub='config_schema_check=1'), 1, f'不合格: {vt.QUICK_STAGE}')
        ck('予告した不合格も、公開では通さない', verify('release', 'app', stub='静的解析=1', HARNESS_EXPECTED_FAILURES='静的解析'), 1, '不合格: 静的解析')
        ck('対象が無い', verify('release'), 2, '公開する成果物が指定されていません', without=('=== 静的解析 ===',))
        ck('対象が分からない', verify('release', 'nai'), 2, 'という成果物は', without=('=== 静的解析 ===',))
        save('design/stages.json', {'まだ測れない': {'静的解析': {'why': '部品がまだ無い', 'reviewBy': '2999-01-01', 'instead': '手で見る'}}})
        ck('確かめていない段は、公開では通さない', verify('release', 'app', stub='静的解析=2'), 2, '確かめていない: 静的解析')
        ck('その結果で、公開の入口が止まる', tool(*deploy), 1, '確かめていない: 静的解析', '承認がありません')
        ck('対象を書かない公開は止める', tool('deploy_check', '--root', '.'), 2, '--target')

        # ハーネスの中身が書き換えられている
        verify('release', 'app')
        (prj / 'design/harness/tools/x.txt').write_text('x', encoding='utf-8')
        ck('ハーネスを書き換えたら始めない', verify('release', 'app'), 1, 'design/harness（submodule）', without=('=== 静的解析 ===',))
        (prj / 'design/harness/tools/x.txt').unlink()
        ck('始められなかった検査の前の控えは残らない', tool(*deploy), 1, '必須の段を回していません')
        # 段が、材料を書き換えた
        save('design/fake_step.py', "import sys\nopen('web/a', 'w').write('2') if '静的解析' in sys.argv else None\n")
        ck('検査の途中で中身が変わった', verify('release', 'app'), 1, '公開を止めます: web/a', without=('検査は全部通っています',))
        (prj / 'web' / 'a').write_text('1', encoding='utf-8')
        save('design/fake_step.py', vt.STUB)

        # ── push ──
        ck('公開の先への push は、旧版で止まらず、承認で止まる', sh('git', 'push', '-q', 'origin', 'main', stub='テスト=1'), 1,
           '公開する成果物: app', '**app の検査は全部通っています。**', '承認がありません。この操作だけを止めます')
        ck('公開の先でない push は、今までどおり', sh('git', 'push', '-q', 'origin', 'main:refs/heads/work', stub='テスト=1'), 1, '=== テスト ===', without=('公開の判定',))
        ask = ('release_check', 'ask', *deploy[3:])
        rc, text = tool(*ask)
        ck('聞く文を出す', (rc, text), 1, '公開の確認 K-', '成果物: app')
        shown = text[text.find('公開の確認 K-'):]
        rows = [{'type': 'assistant', 'timestamp': '2026-12-25T00:00:01Z', 'message': {'content': [{'type': 'text', 'text': shown}]}},
                {'type': 'user', 'timestamp': '2026-12-25T00:00:02Z', 'origin': {'kind': 'human'}, 'message': {'content': '進めてください'}}]
        (log / 'a.jsonl').write_text(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in rows), encoding='utf-8')
        ck('答えを記録する', tool('release_check', 'approve', *deploy[3:]), 0, '進めてください')
        save()
        ck('検査が落ちれば、承認があっても押せない', sh('git', 'push', '-q', 'origin', 'main', stub='静的解析=1'), 1, '不合格: 静的解析', '進めてください')
        ck('検査を始められなければ押せない', sh('git', 'push', '-q', 'origin', 'main', HARNESS_MIN_FREE='999999T'), 1, '必須の段を回していません')
        ck('検査と承認がそろえば押せる', sh('git', 'push', '-q', 'origin', 'main', stub='テスト=1'), 0, '「公開」してよい状態です')
        ck('押したあとも、公開の入口で同じ判定', tool(*deploy), 0, '進めてください')
        # **公開の先と、ほかの枝を1回で押す**（#251）。ほかの枝の分は、成果物に絞らず全部を検査する
        sh('git', 'commit', '-q', '--allow-empty', '-m', 'x')
        both = ('git', 'push', '-q', 'origin', 'main', 'main:refs/heads/work2')
        ck('ほかの枝の分が落ちれば、公開の先も押さない', sh(*both, stub='テスト=1'), 1, '「公開」してよい状態です', '検査が通らないので、push を止めました')
        ck('ほかの枝の分も通れば押せる', sh(*both), 0, '「公開」してよい状態です', '=== テスト ===')
        save('web/a', '3')
        ck('別の版への流用は押せない', sh('git', 'push', '-q', 'origin', 'main'), 1, '別の版', 'web/a')
        (prj / '.githooks/pre-push').write_text((prj / '.githooks/pre-push').read_text(encoding='utf-8').replace('design/harness/tools/release_check.py', 'design/harness/tools/nai.py'), encoding='utf-8')
        save()
        ck('道具が無ければ押せない', sh('git', 'push', '-q', 'origin', 'main'), 1, '検査せずに push はしません')
    print('\n'.join('NG: ' + x for x in ng))
    print('release_test:', f'NG（{len(ng)} 件）' if ng else 'OK')
    return 1 if ng else 0


if __name__ == '__main__':
    sys.exit(main())
