#!/usr/bin/env python3
"""公開する前に、Git の状態と、公開する成果物の検査・承認を確認する。コミット・公開は実行しない（#173・#194・#211）。

    deploy_check.py --root .                              # 未コミット・未追跡が無いか
    deploy_check.py --root . --expected-commit <SHA>      # さらに、公開元がその版か（submodule の中の変更も見る）
    deploy_check.py --root . --target app --env production --operation 公開 [--expected-commit <SHA>]

**`design/release-targets.json` がある案件では、`--target` が無いと 2 で止まる**（何を公開するのか分からないため）。
設定の書き方・承認の効く範囲・限界は `release_check.py` の冒頭にある。

終了コード: 0 = 公開してよい / 1 = 止める理由がある / 2 = 確かめられない
"""
import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import _utf8  # noqa: F401
import release_check as rel


def inspect(root):
    try:
        r = subprocess.run(['git', '-C', str(root), 'status', '--porcelain=v1', '--untracked-files=all'],
                           capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=30)
        if r.returncode:
            return 2, 'Gitの作業ツリーを確認できません'
        head = subprocess.run(['git', '-C', str(root), 'rev-parse', 'HEAD'], capture_output=True,
                              text=True, encoding='utf-8', errors='replace', timeout=30)
        if head.returncode:
            return 2, '公開元のコミットがありません'
        if r.stdout.strip():
            return 1, '未コミット・未追跡の変更があります。公開を止めます:\n' + r.stdout.strip()
        return 0, '公開元のコミット: ' + head.stdout.strip() + '（作業ツリーに変更なし）'
    except (OSError, subprocess.SubprocessError):
        return 2, 'Gitの状態を確認できません'


def judge(root, target=None, env=None, operation=None, expected=None):
    """公開してよいか。設定も `--target` も無ければ、今までどおり Git の状態だけを見る。"""
    if target is None and expected is None and not rel.declared(root):
        return inspect(root)
    try:
        rel.need(target is not None or not rel.declared(root), f'{rel.CONFIG} がある案件です。公開する成果物を --target・--env・--operation で指定してください')
        if target is None:
            return 0, f'公開元のコミット: {rel.head(root, expected)}（期待どおり・作業ツリーに変更なし）'
        rc, lines = rel.decide(root, target, env, operation, expected)
        return rc, '\n'.join(lines)
    except rel.Stop as e:
        return e.rc, '\n'.join(e.lines)
    except rel.snap.SnapshotError as e:
        return 2, f'Gitの状態を確認できません（{e}）'


def self_test():
    from _gitenv import isolate
    isolate()                    # 作る一時のリポジトリを、外のリポジトリに向けない
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        def git(*args):
            subprocess.run(['git', '-C', str(root), *args], check=True, capture_output=True)
        assert inspect(root)[0] == 2
        assert main(['--root', str(root)]) == 2
        git('init', '-q')
        assert inspect(root)[0] == 2
        # privacy_check がメールの形として拾うので、試験用の宛先も分けて書く
        git('-c', 'user.name=Test', '-c', 'user.email=test' + '@' + 'example.invalid', 'commit', '--allow-empty', '-qm', 'fixture')
        assert inspect(root)[0] == 0
        (root / 'file.txt').write_text('x', encoding='utf-8')
        assert inspect(root)[0] == 1
        assert main(['--root', str(root)]) == 1
        git('add', 'file.txt')
        assert inspect(root)[0] == 1

        # 期待するコミットとの照合（枝 codex/deployment-target-gate の試験から）
        def commit(*args, where=root):
            subprocess.run(['git', '-C', str(where), '-c', 'user.name=Test', '-c', 'user.email=test' + '@' + 'example.invalid', '-c', 'commit.gpgsign=false',
                            'commit', '-qm', 'x', *args], check=True, capture_output=True)
            return rel.snap.text(where, 'rev-parse', 'HEAD')
        before = rel.snap.text(root, 'rev-parse', 'HEAD')
        now = commit()

        def code(*args, where=root):
            return main(['--root', str(where), *args])
        assert code() == 0 and code('--expected-commit', now) == 0 and code('--expected-commit', now.upper()) == 0
        rc, message = judge(root, expected=before)
        assert rc == 1 and before in message and now in message
        assert code('--expected-commit', now[:12]) == 2 and code('--expected-commit', '') == 2
        (root / 'dist').mkdir()
        assert code(where=root / 'dist') == 0 and code('--expected-commit', now, where=root / 'dist') == 2
        part = root.parent / (root.name + '-part')
        try:
            subprocess.run(['git', 'init', '-q', str(part)], check=True, capture_output=True)
            commit('--allow-empty', where=part)
            git('-c', 'protocol.file.allow=always', 'submodule', 'add', '-q', str(part), 'part')
            git('config', '-f', '.gitmodules', 'submodule.part.ignore', 'all')
            git('add', '.gitmodules')
            now = commit()
            assert code('--expected-commit', now) == 0
            (root / 'part' / 'local.txt').write_text('x', encoding='utf-8')
            assert code('--expected-commit', now) == 1          # 「見ない」と書いた submodule の中の変更も止める
            (root / 'part' / 'local.txt').unlink()
        finally:
            shutil.rmtree(part, ignore_errors=True)

        # 公開の対象の設定がある案件（判定そのものの試験は release_check.py）
        assert code('--target', 'app', '--env', 'production', '--operation', '公開') == 2
        (root / 'design').mkdir()
        (root / rel.CONFIG).write_text('{}', encoding='utf-8')
        assert code() == 2
        (root / rel.CONFIG).write_text(json.dumps({'targets': {'app': {'what': 'x', 'inputs': ['file.txt'], 'stages': [], 'environments': {
            'production': {'operations': {'公開': {'approval': 'ask'}}}}}}}), encoding='utf-8')
        (root / 'design/verify.sh').write_text('step "x" x\n', encoding='utf-8')
        git('add', '-A')
        now = commit()
        assert code() == 2 and code('--expected-commit', now) == 2
        rc, message = judge(root, 'app', 'production', '公開', before)
        assert rc == 1 and 'コミットが違います' in message
        rc, message = judge(root, 'app', 'production', '公開', now)
        assert rc == 1 and '必須の段を回していません' in message and '承認がありません' in message
    print('self-test: OK')
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--root', type=Path, default=Path('.'))
    for k in ('--expected-commit', '--target', '--env', '--operation'):
        ap.add_argument(k)
    ap.add_argument("--self-test", action='store_true')
    args = ap.parse_args(argv)
    if args.self_test:
        return self_test()
    rc, message = judge(args.root, args.target, args.env, args.operation, args.expected_commit)
    print(message)
    if rc == 1:
        return 1
    if rc == 2:
        return 2
    return 0


if __name__ == '__main__':
    sys.exit(main())
