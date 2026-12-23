#!/usr/bin/env python3
"""監査・検査の対象を、commit と未コミットの分のハッシュで控え、終わりに**変わっていたら無効**と言う（#244）。

使い方（案件のルートで）:

    audit_target.py start --out <記録.json> [--also <パス>]... [--own <パス>]...
    （監査をする）
    audit_target.py end <記録.json>

実害（2026-12-17・文科省の案件）: 監査の途中で制作が道具を直して出力を作り直し、監査は**2つの時点の
出力**で回すことになった。別の監査では、調べている数が途中で 18 → 22 に変わり、合否を出せずに
最初から通し直した。記録に commit もハッシュも無く、ファイルの更新時刻で「この時点では未修正」と
書くしかなかった。

**監査は、固定した写しで行うのがいちばん確実です**（`verify_copy.py run --commit <commit>`）。
この道具は、作業ツリーをそのまま見る監査のためのものです。

## 見る物

- HEAD の commit
- まだ commit していない物（変えた・足した・消した）の中身のハッシュ
- submodule の commit と、中の書き換え
- `--also` で名指しした物。**git が無視している出力や元データは、名指ししないと見ません**

`--own` は、監査が自分で書くファイルかフォルダ（報告など）です。変わっても無効にしません。記録に残ります。
記録のファイルそのものも同じ扱いです。

## 見えない物

始めと終わりの2回だけ見ます。**途中で変わって、終わる前に元へ戻った物は分かりません。**

## 終了コード

    start  0 = 控えた / 2 = 控えられない
    end    0 = 有効（変わっていない） / 1 = **無効**（変わった） / 2 = 確かめられない
"""
import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _snapshot as snap
import _utf8  # noqa: F401  出力の文字コードで死なない（tools/_utf8.py）

SCHEMA = 1
SHOW = 20


def now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def inside(root, path):
    """`root` からの相対パス。外なら None。"""
    try:
        return Path(path).resolve().relative_to(Path(root).resolve()).as_posix()
    except ValueError:
        return None


def look(root, skip, also):
    state = snap.tree_state(root, skip)
    extra = {}
    for rel in also:
        files = snap.files_state(Path(root) / rel)
        # 名指しした所の中の、自分で書くファイル・フォルダは外す
        extra[rel] = {k: v for k, v in files.items() if not snap.under_any(rel if k == '.' else f'{rel.rstrip("/")}/{k}', skip)}
    return {'state': state, 'also': extra}


def compare(a, b):
    out = snap.differences(a['state'], b['state'])
    for rel, before in a['also'].items():
        after = b['also'].get(rel, {})
        for name in sorted(set(before) | set(after)):
            if before.get(name, snap.GONE) != after.get(name, snap.GONE):
                what = ('増えました' if before.get(name, snap.GONE) == snap.GONE else
                        '消えました' if after.get(name, snap.GONE) == snap.GONE else '中身が変わりました')
                out.append(f'{rel if name == "." else rel.rstrip("/") + "/" + name}: {what}')
    return out


def describe(rec, out=None):
    out = out or sys.stdout
    seen = rec['start']
    state = seen['state']
    print(f'  対象: {snap.label(state)}（commit {state["commit"]}）', file=out)
    n = len(state['uncommitted'])
    print(f'  未コミットの変更: {n} 件' + (f'（{"、".join(list(state["uncommitted"])[:5])}'
                                     f'{f" ほか {n - 5} 件" if n > 5 else ""}）' if n else ''), file=out)
    for rel, s in state['submodules'].items():
        print(f'  submodule {rel}: {s["commit"] or "取り込まれていません"}'
              + ('（**記録と違うか、中が書き換えられています**）' if s['commit'] and
                 (s['commit'] != s['pin'] or snap.is_dirty(s)) else ''), file=out)
    for rel, files in seen['also'].items():
        print(f'  名指しした物 {rel}: {len(files)} 件・ハッシュ {snap.digest_of(files)[:12]}', file=out)
    print(f'  全体のハッシュ: {snap.digest_of(seen)}', file=out)
    if rec['own']:
        print(f'  監査が自分で書く物（見ない）: {"、".join(rec["own"])}', file=out)


def put(path, rec):
    Path(path).write_text(json.dumps(rec, ensure_ascii=False, indent=1) + '\n', encoding='utf-8', newline='\n')


def start(root, out, also=(), own=(), label_only=False):
    root = Path(snap.text(root, 'rev-parse', '--show-toplevel'))
    rels = []
    for p in also:
        rel = inside(root, root / p)
        if rel is None or not (root / rel).exists():
            print(f'名指しした物がありません: {p}（リポジトリの中のパスを書いてください）', file=sys.stderr)
            return 2
        rels.append(rel)
    skip = [r for r in (inside(root, root / p) for p in own) if r]
    mine = inside(root, out)
    rec = {'schema': SCHEMA, 'tool': 'audit_target', 'started': now(), 'own': skip,
           'start': look(root, [*skip, *([mine] if mine else [])], rels)}
    put(out, rec)
    if label_only:
        print(snap.label(rec['start']['state']))
        return 0
    print('監査の対象を控えました。')
    describe(rec)
    return 0


def load(path):
    try:
        rec = json.loads(Path(path).read_text(encoding='utf-8'))
        if rec['schema'] != SCHEMA or rec['tool'] != 'audit_target' or not isinstance(rec['start']['also'], dict):
            raise ValueError
        rec['start']['state']['uncommitted'], rec['own']
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return rec


def end(root, path):
    rec = load(path)
    if rec is None:
        print(f'記録が読めません: {path}（start が書いた物を渡してください）。**有効とは言えません。**', file=sys.stderr)
        return 2
    root = Path(snap.text(root, 'rev-parse', '--show-toplevel'))
    mine = inside(root, path)
    after = look(root, [*rec['own'], *([mine] if mine else [])], list(rec['start']['also']))
    diff = compare(rec['start'], after)
    rec.update(ended=now(), valid=not diff, changed=diff, end_digest=snap.digest_of(after))
    put(path, rec)
    if not diff:
        print('有効: 始めから終わりまで、対象は変わっていません。')
        describe(rec)
        return 0
    print(f'**無効: 途中で対象が変わりました（{len(diff)} 件）。**どの版を見た結果か、言えません。')
    describe(rec)
    for line in diff[:SHOW]:
        print(f'  - {line}')
    if len(diff) > SHOW:
        print(f'  - ほか {len(diff) - SHOW} 件（記録の changed に全部あります）')
    print('  もう一度、固定した写しで回してください: verify_copy.py run --commit <commit>（未コミットの分も見るなら --worktree）')
    return 1


def self_test():
    import contextlib
    import io
    import shutil
    import subprocess
    import tempfile
    from _gitenv import isolate
    isolate()
    bad = []

    def check(cond, msg):
        if not cond:
            bad.append(msg)

    def call(*argv):
        o, e = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(o), contextlib.redirect_stderr(e):
            rc = main([str(a) for a in argv])
        return rc, o.getvalue() + e.getvalue()

    with tempfile.TemporaryDirectory() as td:
        root = Path(td, 'prj')
        sub = Path(td, 'up')

        def g(*a, cwd=root):
            subprocess.run(['git', '-c', 'user.email=t@t', '-c', 'user.name=t', '-c', 'commit.gpgsign=false',
                            '-c', 'protocol.file.allow=always', *a], cwd=cwd, check=True, capture_output=True)
        for d in (root, sub):
            d.mkdir()
            g('init', '-q', '-b', 'main', cwd=d)
        (sub / 's.txt').write_text('s\n', encoding='utf-8')
        g('add', '-A', cwd=sub)
        g('commit', '-qm', 's', cwd=sub)
        (root / 'a.txt').write_text('1\n', encoding='utf-8')
        (root / 'b.txt').write_text('1\n', encoding='utf-8')
        (root / '.gitignore').write_text('out/\n', encoding='utf-8')
        (root / 'out').mkdir()
        (root / 'out/r.txt').write_text('18\n', encoding='utf-8')
        g('submodule', 'add', '-q', str(sub), 'sub')
        g('add', '-A')
        g('commit', '-qm', '1')
        log = Path(td, 'rec.json')
        at = ('--root', root)

        def round_(change, undo, *opts):
            """控える → 変える → 終える。(終了コード, 出力, 記録)"""
            check(call('start', '--out', log, *at, *opts)[0] == 0, 'start が控えられない')
            change()
            rc, out = call('end', log, *at)
            rec = json.loads(log.read_text(encoding='utf-8'))
            undo()
            return rc, out, rec

        def write(rel, body):
            def go():
                (root / rel).parent.mkdir(parents=True, exist_ok=True)
                (root / rel).write_text(body, encoding='utf-8')
            return go

        def nop():
            pass

        rc, out, rec = round_(nop, nop)
        head = snap.text(root, 'rev-parse', 'HEAD')
        check(rc == 0 and rec['valid'] is True and head in out, f'変えていないのに有効でない: {out}')
        rc, out, rec = round_(write('a.txt', '2\n'), write('a.txt', '1\n'))
        check(rc == 1 and '無効' in out and 'a.txt' in out and rec['valid'] is False, f'書き換えが無効にならない: {out}')
        rc, out, _ = round_(write('new.txt', 'n\n'), (root / 'new.txt').unlink)
        check(rc == 1 and 'new.txt' in out, f'足したファイルが無効にならない: {out}')
        rc, out, _ = round_((root / 'b.txt').unlink, write('b.txt', '1\n'))
        check(rc == 1 and 'b.txt' in out, f'消したファイルが無効にならない: {out}')
        # 始めから変えてあった物が、さらに変わる
        write('a.txt', '2\n')()
        rc, out, rec = round_(nop, nop)
        check(rc == 0 and rec['start']['state']['uncommitted'].keys() == {'a.txt'} and f'{head[:12]}+' in out,
              f'未コミットの分が記録に出ない: {out}')
        rc, out, _ = round_(write('a.txt', '3\n'), write('a.txt', '1\n'))
        check(rc == 1 and '中身が変わりました' in out, f'未コミットの物の変化が無効にならない: {out}')
        # commit だけが進む
        rc, out, _ = round_(lambda: g('commit', '-q', '--allow-empty', '-m', '2'), nop)
        check(rc == 1 and 'commit' in out, f'commit が進んだのに無効にならない: {out}')
        # git が無視している出力は、名指ししたときだけ見る
        rc, _, _ = round_(write('out/r.txt', '22\n'), write('out/r.txt', '18\n'))
        check(rc == 0, '名指ししていない出力を見ている')
        rc, out, _ = round_(write('out/r.txt', '22\n'), write('out/r.txt', '18\n'), '--also', 'out')
        check(rc == 1 and 'out/r.txt' in out, f'名指しした出力の変化が無効にならない: {out}')
        # 報告は変わってよい。記録をリポジトリの中に置いても、記録のせいで無効にしない
        rc, out, _ = round_(write('report.md', 'x\n'), (root / 'report.md').unlink, '--own', 'report.md')
        check(rc == 0 and 'report.md' in out, f'自分で書く報告で無効になる: {out}')
        for own in ('notes', 'notes/'):
            rc, out, _ = round_(write('notes/a.md', 'x\n'), lambda: shutil.rmtree(root / 'notes'), '--own', own)
            check(rc == 0, f'自分で書くフォルダ（{own}）で無効になる: {out}')
        rc, out, _ = round_(write('notes2/a.md', 'x\n'), lambda: shutil.rmtree(root / 'notes2'), '--own', 'notes')
        check(rc == 1, f'名前の頭が同じだけの別のフォルダを、見ていない: {out}')
        rc, out, _ = round_(write('out/mine/a.md', 'x\n'), lambda: shutil.rmtree(root / 'out/mine'), '--also', 'out', '--own', 'out/mine')
        check(rc == 0, f'名指しした所の中の、自分で書くフォルダで無効になる: {out}')
        inner = root / 'rec.json'
        call('start', '--out', inner, *at)
        check(call('end', inner, *at)[0] == 0, '記録そのもので無効になる')
        inner.unlink()
        # submodule の中の書き換え
        rc, out, _ = round_(write('sub/s.txt', 'x\n'), write('sub/s.txt', 's\n'))
        check(rc == 1 and 'sub/s.txt' in out, f'submodule の中の書き換えが無効にならない: {out}')
        # git に「変更なし扱い」と印を付けた物
        g('update-index', '--assume-unchanged', 'b.txt')
        rc, out, _ = round_(write('b.txt', '9\n'), write('b.txt', '1\n'))
        check(rc == 1 and 'b.txt' in out, f'変更なし扱いの物の書き換えを見逃す: {out}')
        # 読むだけ（索引を書き直さない）
        index = root / '.git/index'
        before = (index.read_bytes(), index.stat().st_mtime_ns)
        round_(nop, nop)
        check((index.read_bytes(), index.stat().st_mtime_ns) == before, '索引を書き直している')
        # 確かめられないとき
        check(call('start', '--out', log, *at, '--also', 'none')[0] == 2, '無い物の名指しが 2 でない')
        log.write_text('{}', encoding='utf-8')
        check(call('end', log, *at)[0] == 2, '壊れた記録が 2 でない')
        check(call('start', '--out', log, '--root', td)[0] == 2, 'リポジトリの外が 2 でない')
        check(call('start', '--out', Path(td, 'no/rec.json'), *at)[0] == 2, '書けない場所が 2 でない')

    for m in bad:
        print(f'self-test NG: {m}')
    if bad:
        return 1
    print('self-test: OK（無変更・書き換え・追加・削除・commit・出力・submodule・報告・壊れた記録）')
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('--self-test', action='store_true')
    sub = ap.add_subparsers(dest='cmd')
    s = sub.add_parser('start')
    s.add_argument('--out', required=True, help='記録を書くファイル')
    s.add_argument('--also', action='append', default=[], metavar='パス', help='git が無視している物のうち、見る物')
    s.add_argument('--own', action='append', default=[], metavar='パス', help='監査が自分で書く物（見ない）')
    s.add_argument('--label-only', action='store_true', help='短い名前だけを出す（verify.sh が使う）')
    e = sub.add_parser('end')
    e.add_argument('record')
    for p in (s, e):
        p.add_argument('--root', default='.')
    args = ap.parse_args(argv)
    if args.self_test:
        return self_test()
    try:
        if args.cmd == 'start':
            return start(args.root, args.out, args.also, args.own, args.label_only)
        if args.cmd == 'end':
            return end(args.root, args.record)
    except (snap.SnapshotError, OSError) as e:
        print(f'対象を控えられません: {e}。**有効とは言えません。**', file=sys.stderr)
        return 2
    ap.print_help()
    return 2


if __name__ == '__main__':
    sys.exit(main())
