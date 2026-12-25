#!/usr/bin/env python3
"""**前からある不合格と、今回増えた不合格を見分ける。push は、前からの分だけでも止める**（#208・2026-12-25）。

使い方（案件のルートで）:

    stage_compare.py compare <基準の版> [候補の版]    # 候補（既定は HEAD）と基準を、同じ検査で、写しで回して比べる
    stage_compare.py push [--remote origin]           # push 前のフックから。stdin に押す枝の一覧を受ける
    stage_compare.py diff <基準の控え> <候補の控え>   # 記録（verify_copy.py run --out）2つを比べるだけ。回さない

案件の入口からも呼べます: `bash design/verify.sh compare <基準> [候補]`。

## なぜ要るか

- 前から落ちている段があると、今回の変更で増えた不合格が同じ「不合格」に紛れ、どれを直せばよいか分からなかった
- push 前の検査は作業ツリーで回していたので、検査の途中で中身が変わっても、変わる前の結果で通っていた

## 決まり（2026-12-25 ユーザー確定）

**全部直すまで止めます。**見分けるのは、どれを直すかを分かりやすくするためだけです。
前からの不合格しか残っていなくても、push は通りません。

## 分け方

| 言い方 | 中身 |
|---|---|
| 新規 | 基準には無かった指摘。基準で通っていた段の不合格は、全部これ |
| 既存 | 基準にもあった指摘。値だけが変わった物は、両方の値を出す |
| 改善 | 基準にあって、候補には無い指摘。候補の一覧が全部そろっているときだけ言う |
| 未判定 | 新しいかどうか言えない（一覧を出さない段が両方で不合格・基準で確かめていない・一覧が途中まで） |
| 未実行 | 候補で確かめていない段。要る物を出す |
| 環境中断 | 候補で、時間切れや容量不足で止まった段 |
| 対象外 | 基準にだけある段 |

指摘を1件ずつ比べられるのは、一覧を控えに出す段だけです（`tools/_findings.py`）。出さない段は、
**増えていないとは言わず「未判定」と書きます。**

## 基準の検査のしかた

検査そのもの（ハーネスのピン・`verify.sh`・`rules.json` など。`verify_copy.py` の `CHECKS`）は候補の版の物に揃えます。
検査を足しただけで見つかった前からの不合格を、今回の変更のせいにしないためです（対象の件数の期待値も候補の物なので、
基準では「件数が違う」と出て、改善に数えることがあります）。揃えない設定が違うときは名前を出します。
基準の控えは `.git/harness-compare/` に最近の分だけ残し、検査・元データ・隣のリポジトリが同じときだけ使い回します。

## 終了コード

    compare・diff   0 = 候補は通過 / 1 = 不合格がある（**前からの分だけでも 1**） / 2 = 確かめられない
    push            0 = 押す版が全部通過 / 1 = 不合格がある / 2 = 確かめられない（0 以外は全部止める）
"""
import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _utf8  # noqa: F401  出力の文字コードで死なない（tools/_utf8.py）
import stage_result
import stage_run
import verify_copy
from _snapshot import SnapshotError, git, names, text, under_any

COMMAND = ['bash', 'design/verify.sh']
KEEP = 20
SHOW = 20
KINDS = (('new', '新規'), ('unknown', '未判定'), ('old', '既存'), ('fixed', '改善'))


def say(msg=''):
    print(msg, flush=True)


# ── 比べる ───────────────────────────────────────────────────────────

def stages_of(record):
    """段の名前 → その段の結果（準備の確かめは除く）。同じ名前の段が2つ以上あれば、2つ目からは番号を付けて全部見る。"""
    out, seen = {}, Counter()
    for d in record.get('stages') or []:
        if not d.get('preflight'):
            seen[d['name']] += 1
            out[d['name'] + (f'（{seen[d["name"]]} 回目）' if seen[d['name']] > 1 else '')] = d
    return out


def failed(d):
    """不合格か。違反があっても 2 で終わる道具（design_check など）は、指摘を書いていれば不合格とみなす。"""
    return d.get('status') == 'fail' or (d.get('status') == 'not_run' and bool((d.get('findings') or {}).get('items')))


def row(say_, n, was=None):
    return {'say': say_, 'n': n, **({'was': was} if was and was != say_ else {})}


def compare_lists(base, cand):
    """両方で不合格の段の指摘を、目印ごとの件数で分ける。"""
    out = {k: [] for k, _ in KINDS}
    b = {i['id']: i for i in base['items']}
    c = {i['id']: i for i in cand['items']}
    for key, i in c.items():
        old = b.get(key, {'n': 0, 'say': None})
        both = min(i['n'], old['n'])
        if both:
            out['old'].append(row(i['say'], both, old['say']))
        if i['n'] > both:
            out['unknown' if base['partial'] else 'new'].append(row(i['say'], i['n'] - both))
    for key, i in b.items():
        gone = i['n'] - c.get(key, {'n': 0})['n']
        if gone > 0 and not cand['partial']:
            out['fixed'].append(row(i['say'], gone))
    return out


def judge(name, base, cand):
    """1つの段の判定。"""
    out = {'name': name, 'note': bool((cand or base).get('note')), 'why': None, **{k: [] for k, _ in KINDS}}
    if cand is None:
        return {**out, 'verdict': 'out', 'why': '候補では回していない段です'}
    lst = cand.get('findings')
    out['partial'] = bool((lst or {}).get('partial'))
    if cand.get('status') == 'pass':
        better = base is not None and failed(base)
        return {**out, 'verdict': 'fixed' if better else 'pass', 'why': '基準では不合格でした' if better else None}
    if not failed(cand):
        return {**out, 'verdict': 'aborted' if cand.get('status') == 'aborted' else 'not_run', 'why': stage_result.why_of(cand)}
    items = [row(i['say'], i['n']) for i in (lst or {}).get('items', [])]
    whole = [row(f'段の不合格（{stage_result.why_of(cand)}）', 1)]
    out['verdict'] = 'fail'
    if base is not None and base.get('status') == 'pass':
        return {**out, 'new': items or whole, 'why': '基準では通っていました'}
    if base is None or not failed(base):
        why = '基準ではこの段を回していません' if base is None else f'基準では確かめられていません（{stage_result.why_of(base)}）'
        return {**out, 'unknown': items or whole, 'why': why}
    if items and (base.get('findings') or {}).get('items'):
        out.update(compare_lists(base['findings'], lst))
        lack = [side for side, d in (('基準', base['findings']), ('候補', lst)) if d['partial']]
        return {**out, 'why': f'{"と".join(lack)}の一覧は全部ではありません' if lack else None}
    return {**out, 'unknown': items or whole, 'why': '基準でも不合格でした。指摘の一覧がそろわないので、増えた分があるかは言えません'}


def compare(base, cand):
    b, c = stages_of(base), stages_of(cand)
    return [judge(n, b.get(n), c.get(n)) for n in (*c, *(n for n in b if n not in c))]


def exit_of(record, rows):
    """候補の終了コード。**比べた結果では緩めない。**verify.sh が 0 を返したときだけ 0。"""
    if not record.get('exit_code') and rows:
        return 0
    return 1 if any(r['verdict'] == 'fail' and not r['note'] for r in rows) or record.get('exit_code') == 1 else 2


def count(rows, kind):
    return sum(i['n'] for r in rows if not r['note'] for i in r[kind])


def doubts(rows):
    """「今回増えていない」と言い切れない理由。1つでもあれば、言い切らない。"""
    rows = [r for r in rows if not r['note']]
    kinds = (('候補で確かめていない段', lambda r: r['verdict'] == 'not_run'), ('候補で途中で止まった段', lambda r: r['verdict'] == 'aborted'),
             ('候補では回っていない段', lambda r: r['verdict'] == 'out'), ('指摘の一覧が途中までの段', lambda r: r.get('partial')),
             ('増えたか分からない指摘のある段', lambda r: r['unknown']))
    return [f'{ja}（{"、".join(names_)}）' for ja, hit in kinds for names_ in [[r['name'] for r in rows if hit(r)]] if names_]


def show(rows, code):
    say('\n=== 基準の版との比べ ===')
    for r in rows:
        if r['verdict'] == 'pass':
            continue
        head = {'fail': '不合格', 'fixed': '改善', 'aborted': '環境中断', 'not_run': '未実行', 'out': '対象外'}[r['verdict']]
        say(f'{head}: {r["name"]}' + ('（報せの段。合否に数えない）' if r['note'] else '') + (f' — {r["why"]}' if r['why'] else ''))
        for kind, ja in KINDS:
            for i in r[kind][:SHOW]:
                say(f'  [{ja}] {i["say"]}' + (f'（{i["n"]} 件）' if i['n'] > 1 else '') + (f' ／ 基準では: {i["was"]}' if i.get('was') else ''))
            if len(r[kind]) > SHOW:
                say(f'  [{ja}] ほか {len(r[kind]) - SHOW} 種類（全部は記録にあります）')
    by = Counter(r['verdict'] for r in rows if not r['note'])
    say('\n' + ' ／ '.join([*(f'{ja} {count(rows, k)} 件' for k, ja in KINDS),
                            f'未実行 {by["not_run"]} 段', f'環境中断 {by["aborted"]} 段', f'通るようになった段 {by["fixed"]}']))
    unsure, worse = doubts(rows), sum(1 for r in rows if not r['note'] for i in r['old'] if i.get('was'))
    if code == 1 and not count(rows, 'new') and unsure:
        say(f'**通しません。今回増えた不合格が無いとは言えません**: {"／".join(unsure)}。')
    elif code == 1 and not count(rows, 'new') and count(rows, 'old'):
        say('**今回増えた不合格はありません。前からの不合格が残っているので、通しません**（全部直すまで止めます）。段の外で落ちた分は、控えに無いので見ていません。')
    elif code:
        say('**通しません。**' + ('不合格を直してください。' if code == 1 else '確かめられていない段があります。'))
    if worse:
        say(f'前からの指摘のうち {worse} 種類は、値が基準と違います。良くなったか悪くなったかは見ていません（上に両方の値を出しています）。')


# ── 控え ─────────────────────────────────────────────────────────────

def store_of(root):
    common = Path(text(root, 'rev-parse', '--git-common-dir'))
    return (common if common.is_absolute() else Path(root) / common).resolve() / 'harness-compare'


def condition(root, checks, command):
    """検査の条件。検査そのものの中身と、回すコマンド。"""
    paths, rows = verify_copy.checks_of(root, checks)
    return hashlib.sha256(json.dumps([sorted(paths), sorted(r.decode('utf-8', 'surrogateescape') for r in rows), command],
                                     ensure_ascii=True).encode()).hexdigest()[:16]


def save(path, record):
    """控えを残す。残せなくても検査の結果は変えない。"""
    try:
        path.parent.mkdir(exist_ok=True)
        tmp = path.with_name(f'.{path.name}.{os.getpid()}')
        tmp.write_text(json.dumps(record, ensure_ascii=False, indent=1) + '\n', encoding='utf-8', newline='\n')
        os.replace(tmp, path)
        kept = sorted(path.parent.glob('*.json'), key=lambda p: p.stat().st_mtime, reverse=True)
        for p in kept[KEEP:]:
            p.unlink(missing_ok=True)
    except OSError as e:
        print(f'注意: 控えを残せませんでした（{path}）: {type(e).__name__}', file=sys.stderr)


def usable(record, like):
    """基準の控えを使い回してよいか。元データと隣のリポジトリが同じで、環境のせいで欠けた段が無いときだけ。"""
    rows = record.get('stages')
    return (bool(rows) and not record.get('interrupted')
            and all(record.get(k) == like.get(k) for k in ('data', 'beside'))
            and not any(d.get('status') == 'aborted' or d.get('reason') == 'missing' for d in rows))


def cached(root, commit, checks, command, like):
    path = store_of(root) / f'{commit}.{condition(root, checks, command)}.json'
    try:
        record = json.loads(path.read_text(encoding='utf-8'))
        return record if usable(record, like) else None
    except (OSError, ValueError, AttributeError):
        return None


def check(root, commit, checks, command, offline=False, results=None):
    """その版を写しで回して控える。(終了コード, 記録) を返す。写しを用意できなければ記録は None。"""
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / 'record.json'
        code = verify_copy.run(root, commit, False, command, out=out, offline=offline, results=results,
                               checks=checks)
        if not out.is_file():
            return code or 2, None
        record = json.loads(out.read_text(encoding='utf-8'))
    path = store_of(root) / f'{commit}.{condition(root, checks, command)}.json'
    save(path, record)
    say(f'  記録: {path}')
    return code, record


def other_settings(root, base, cand):
    """検査に効きうるのに、候補の物へ揃えていない設定（`design/` の直下）で、中身が違う物。"""
    paths, _ = verify_copy.checks_of(root, cand)
    return [p for p in names(git(root, 'diff', '--name-only', '--no-renames', '-z', base, cand, '--', 'design'))
            if p.count('/') == 1 and p.endswith(('.json', '.sh', '.py', '.mjs')) and not under_any(p, paths)]


def report(root, base, cand, old, new):
    """比べて表示し、記録を残す。候補の終了コードを返す。"""
    rows = compare(old, new)
    code = exit_of(new, rows)
    show(rows, code)
    odd = other_settings(root, base, cand)
    if odd:
        say(f'注意: 次の設定は、基準と候補で違います。差がそのせいのこともあります: {"、".join(odd)}'
            '（揃えるなら design/checkout.json の checks に書いてください）')
    path = store_of(root) / f'compare-{base[:12]}-{cand[:12]}.json'
    save(path, {'schema': 1, 'tool': 'stage_compare', 'base': base, 'candidate': cand, 'exit_code': code,
                'different_settings': odd, 'stages': rows})
    say(f'基準: {base}\n候補: {cand}\n記録: {path}')
    return code


def with_hint(code, record):
    hint = verify_copy.lock_hint(record.get('undeclared_locks')) if code else None
    if hint:
        say(hint)
    return code


def commit_of(root, rev):
    return text(root, 'rev-parse', '-q', '--verify', '--end-of-options', f'{rev}^{{commit}}', ok=(0, 1, 128))


# ── 入口 ─────────────────────────────────────────────────────────────

def run_compare(root, base, cand, command, offline=False):
    shas = {rev: commit_of(root, rev) for rev in (base, cand)}
    for rev, sha in shas.items():
        if not sha:
            print(f'指定した版がありません: {rev}。確かめていません。', file=sys.stderr)
            return 2
    b, c = shas[base], shas[cand]
    say(f'##### 候補を回します: {c}')
    _, new = check(root, c, c, command, offline)
    if new is None or new.get('interrupted'):
        return 2
    old = cached(root, b, c, command, new)
    if old:
        say(f'\n##### 基準は、前に同じ検査を回した控えを使います: {b}')
    else:
        say(f'\n##### 基準を、候補と同じ検査で回します: {b}')
        _, old = check(root, b, c, command, offline)
        if old is None or old.get('interrupted'):
            print('基準を確かめられなかったので、比べられません。', file=sys.stderr)
            return new['exit_code'] or 2
    return with_hint(report(root, b, c, old, new), new)


def base_for(root, remote, remote_sha, commit):
    """push の基準。押す先のいまの版。無ければ（新しい枝）、既定の枝との分かれ目。"""
    if remote_sha.strip('0'):
        return commit_of(root, remote_sha)
    for ref in (f'refs/remotes/{remote}/HEAD', f'refs/remotes/{remote}/main', f'refs/remotes/{remote}/master'):
        if commit_of(root, ref):
            return text(root, 'merge-base', ref, commit, ok=(0, 1)) or None
    return None


def run_push(root, refs, remote, command, results=None, offline=False):
    todo, worst = {}, 0
    for line in refs.splitlines():
        part = line.split()
        if not part:
            continue
        if len(part) != 4 or not re.fullmatch(r'[0-9a-f]{40,64}', part[1]):
            print(f'押す枝の一覧を読めません: {line!r}。検査せずに push はしません。', file=sys.stderr)
            return 2
        if not part[1].strip('0'):
            continue                    # 枝の削除。送る中身が無い
        sha = commit_of(root, part[1])
        if not sha:
            print(f'押す物が commit ではないか、手元にありません: {part[0]}。検査せずに push はしません。', file=sys.stderr)
            return 2
        todo.setdefault(sha, part[3])
    if not todo:
        say('検査する版がありません（枝の削除だけです）。')
    for sha, remote_sha in todo.items():
        say(f'##### 押す版を、写しで検査します: {sha}')
        code, record = check(root, sha, sha, command, offline, results)
        if not code:
            continue
        worst = 1 if 1 in (worst, code) else 2
        if record is None:
            print('検査を始められませんでした。push はしません。手元だけにある物（依存・元データ）は、'
                  'design/checkout.json に書いてください。', file=sys.stderr)
            continue
        hint = verify_copy.lock_hint(record.get('undeclared_locks'))
        base = base_for(root, remote, remote_sha, sha)
        old = cached(root, base, sha, command, record) if base and base != sha else None
        if old:
            report(root, base, sha, old, record)
        elif base and base != sha:
            say('\n前からの不合格と今回の分を見分けるには（push は、どちらが残っていても止めます）:\n'
                f'  bash design/verify.sh compare {base[:12]} {sha[:12]}')
        print(f'検査が通らないので、push を止めました（{sha[:12]}）。' + (f'\n{hint}' if hint else ''), file=sys.stderr)
    return worst


def run_diff(base, cand):
    try:
        old, new = (json.loads(p.read_text(encoding='utf-8')) for p in (base, cand))
        rows = compare(old, new)
        if not stages_of(new):
            raise ValueError('段の結果が 0 件です')
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
        print(f'控えを読めません（{type(e).__name__}: {e}）。確かめていません。', file=sys.stderr)
        return 2
    code = exit_of(new, rows)
    show(rows, code)
    return code


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--self-test" in argv[:1]:
        return self_test()
    command = COMMAND
    if '--' in argv:
        i = argv.index('--')
        argv, command = argv[:i], argv[i + 1:] or COMMAND
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest='cmd', required=True)
    c = sub.add_parser('compare')
    c.add_argument('base')
    c.add_argument('candidate', nargs='?', default='HEAD')
    p = sub.add_parser('push')
    p.add_argument('--remote', default='origin')
    d = sub.add_parser('diff')
    d.add_argument('base', type=Path)
    d.add_argument('candidate', type=Path)
    for x in (c, p):
        x.add_argument('--root', default='.')
        x.add_argument('--offline', action='store_true', help='取りに行かない・入れない（手元の物だけ）')
    a = ap.parse_args(argv)
    try:
        if a.cmd == 'diff':
            return run_diff(a.base, a.candidate)
        root = Path(text(a.root, 'rev-parse', '--show-toplevel')).resolve()
        if a.cmd == 'compare':
            return run_compare(root, a.base, a.candidate, command, a.offline)
        kept = os.environ.get('HARNESS_RESULT_FILE')
        return run_push(root, sys.stdin.read(), a.remote, command, Path(kept).absolute() if kept else None, a.offline)
    except (SnapshotError, verify_copy.NotReady, OSError, ValueError) as e:
        print(f'確かめられませんでした（{type(e).__name__}）: {e}', file=sys.stderr)
        return 2


# ── 自己検査 ─────────────────────────────────────────────────────────

def self_test():
    import contextlib
    import io
    import subprocess
    from _gitenv import isolate
    isolate()
    bad = []
    outer = {k: os.environ.pop(k) for k in (*verify_copy.OUTER_ENV, stage_run.DEPTH_ENV) if k in os.environ}
    old_tmp, old_dir = os.environ.get('TMPDIR'), tempfile.tempdir

    def ck(cond, msg):
        if not cond:
            bad.append(msg)
            print(f'self-test NG: {msg}', flush=True)

    def stage(name, status, items=None, partial=(), **kw):
        d = {'name': name, 'status': status, 'exit_code': {'pass': 0, 'fail': 1}.get(status, 2), **kw}
        if status == 'fail':
            d.setdefault('reason', 'violation')
        if items is not None:
            d['findings'] = {'items': [{'id': i, 'n': n, 'say': s} for i, n, s in items], 'partial': list(partial)}
        return d

    def one(base, cand):
        return compare({'stages': [base] if base else []}, {'stages': [cand] if cand else []})[0]

    def got(r):
        return r['verdict'], *([(i['say'], i['n']) for i in r[k]] for k, _ in KINDS)

    # 分け方
    r = one(stage('a', 'fail', [('x', 2, 'X1'), ('z', 1, 'Z')]), stage('a', 'fail', [('x', 3, 'X2'), ('y', 1, 'Y')]))
    ck(got(r) == ('fail', [('X2', 1), ('Y', 1)], [], [('X2', 2)], [('Z', 1)]) and r['old'][0]['was'] == 'X1', f'新規・既存・改善を分けていない: {r}')
    ck(got(one(stage('a', 'fail', [('x', 1, 'X')], ['途中']), stage('a', 'fail', [('x', 1, 'X'), ('y', 1, 'Y')]))) == ('fail', [], [('Y', 1)], [('X', 1)], []),
       '基準の一覧が途中までなのに、新規と言い切った')
    ck(got(one(stage('a', 'fail', [('x', 1, 'X'), ('z', 1, 'Z')]), stage('a', 'fail', [('x', 1, 'X')], ['途中'])))[4] == [],
       '候補の一覧が途中までなのに、改善と言い切った')
    ck(got(one(stage('a', 'pass'), stage('a', 'fail', [('x', 1, 'X')])))[1] == [('X', 1)], '基準で通っていた段の不合格が新規でない')
    r = one(stage('a', 'pass'), stage('a', 'fail'))
    ck(len(r['new']) == 1, '一覧の無い段の新しい不合格を数えていない')
    for base in (stage('a', 'fail'), stage('a', 'fail', [('x', 1, 'X')]), stage('a', 'not_run', reason='missing'), None):
        r = one(base, stage('a', 'fail'))
        ck(r['verdict'] == 'fail' and len(r['unknown']) == 1 and not r['new'] and r['why'], f'言えない物を未判定にしていない: {base} {r}')
    ck(one(stage('a', 'fail'), stage('a', 'pass'))['verdict'] == 'fixed' and one(None, stage('a', 'pass'))['verdict'] == 'pass', '通過の分け方が違う')
    ck(one(stage('a', 'fail'), stage('a', 'aborted', reason='timeout', timeout=3))['verdict'] == 'aborted', '環境中断を分けていない')
    r = one(None, stage('a', 'not_run', reason='missing', missing=[{'kind': 'path', 'value': 'raw', 'why': 'ありません', 'how': '担当からもらう'}]))
    ck(r['verdict'] == 'not_run' and '担当からもらう' in r['why'], f'再開に要る物を出していない: {r}')
    ck(one(stage('a', 'fail'), None)['verdict'] == 'out', '基準にだけある段が対象外でない')
    ck(one(stage('a', 'pass'), stage('a', 'not_run', [('x', 1, 'X')]))['new'], '2 で終わる道具の指摘を、不合格とみなしていない')
    twice = stages_of({'stages': [stage('a', 'fail'), stage('a', 'pass')]})
    ck([d['status'] for d in twice.values()] == ['fail', 'pass'], f'同じ名前の段の、先の結果を捨てた: {twice}')

    # 「今回増えた不合格はありません」と言ってよいのは、確かめ終えたときだけ
    x, ok = ('x', 1, 'X'), '今回増えた不合格はありません'

    def words(b, c):
        o, rows = io.StringIO(), compare({'stages': b}, {'stages': c})
        with contextlib.redirect_stdout(o):
            show(rows, exit_of({'exit_code': 1}, rows))
        return o.getvalue()
    a = stage('a', 'fail', [x])
    ck(ok in words([a, stage('b', 'pass')], [a, stage('b', 'pass')]), '全部確かめて前からの分だけなのに、そう言わない')
    ck(ok in words([a, stage('b', 'pass', note=True)], [a, stage('b', 'not_run', note=True)]), '報せの段で、言えなくなった')
    for name, b, c in (('途中までの一覧', [a], [stage('a', 'fail', [x], ['60画面を測れない'])]), ('未実行', [a, stage('b', 'pass')], [a, stage('b', 'not_run', reason='blocked')]),
                       ('時間切れ', [a, stage('b', 'pass')], [a, stage('b', 'aborted', reason='timeout', timeout=5)]), ('消えた段', [a, stage('b', 'pass')], [a])):
        said = words(b, c)
        ck(ok not in said and '今回増えた不合格が無いとは言えません' in said and ('a' if name == '途中までの一覧' else 'b') in said.split('言えません**: ')[1], f'{name}があるのに、増えていないと言った: {said}')
    said = words([a, stage('b', 'pass'), stage('b', 'pass')], [a, stage('b', 'fail'), stage('b', 'pass')])
    ck(ok not in said and '新規 1 件' in said, f'同じ名前の段の、先の不合格を見落とした: {said}')
    ck('値が基準と違います' in words([stage('a', 'fail', [('x', 1, '1px')])], [stage('a', 'fail', [('x', 1, '300px')])]), '値の違う指摘を、違うと言っていない')
    ck(not stages_of({'stages': [stage('a', 'fail', preflight=True)]}), '準備の確かめを段として数えた')

    with tempfile.TemporaryDirectory() as td:
        base = Path(td).resolve()
        spot, prj = base / 'tmp', base / 'prj'
        spot.mkdir()
        (prj / 'design').mkdir(parents=True)
        os.environ['TMPDIR'] = tempfile.tempdir = str(spot)

        def g(*a):
            return subprocess.run(['git', '-c', 'user.email=t@t', '-c', 'user.name=t', '-c', 'commit.gpgsign=false', '-c', 'tag.gpgsign=false', *a],
                                  cwd=prj, check=True, capture_output=True, text=True, encoding='utf-8').stdout.strip()

        def commit(rows, code, **files):
            (prj / 'page.jsonl').write_text(''.join(json.dumps(x, ensure_ascii=False) + '\n' for x in rows), encoding='utf-8', newline='\n')
            (prj / 'rc').write_text(f'{code}\n', encoding='utf-8', newline='\n')
            for rel, body in files.items():
                (prj / 'design' / rel.replace('__', '.')).write_text(body, encoding='utf-8', newline='\n')
            g('add', '-A')
            g('commit', '-q', '--allow-empty', '-m', 'x')
            return g('rev-parse', 'HEAD')

        def call(*argv, stdin=''):
            o, was = io.StringIO(), sys.stdin
            sys.stdin = io.StringIO(stdin)
            try:
                with contextlib.redirect_stdout(o), contextlib.redirect_stderr(o):
                    rc = main([*argv[:1], *([] if argv[0] == 'diff' else ['--root', str(prj)]), *map(str, argv[1:])])
            finally:
                sys.stdin = was
            return rc, o.getvalue()
        g('init', '-q', '-b', 'main')
        # 段の代わり: 版に入っている結果を控えに写す。回るたびに印を足し、作業ツリーのほうを書き換える
        runs, touch = base / 'runs', base / 'touch'
        body = (f'git rev-parse HEAD >> "{runs}"\ncat page.jsonl > "$HARNESS_RESULT_FILE"\n'
                f'[ -f "{touch}" ] && echo 9 > "{prj}/rc"\nexit "$(cat rc)"\n')
        x, y = ('x', 1, 'まえからの指摘'), ('y', 1, 'あたらしい指摘')
        first = commit([stage('a', 'fail', [x])], 1, verify__sh='# 古い検査\nexit 0\n', stages__json='{}')
        good = commit([stage('a', 'pass')], 0, verify__sh=body)
        only_old = commit([stage('a', 'fail', [x])], 1)
        more = commit([stage('a', 'fail', [x, y])], 1, stages__json='{"a":1}')
        zero = '0' * 40

        def ran():
            n = runs.read_text(encoding='utf-8').split() if runs.is_file() else []
            runs.unlink(missing_ok=True)
            return n
        # 比べる: 基準も候補の検査で回す（基準の verify.sh は、何もせず 0 を返す古い物）
        rc, out = call('compare', first, more)
        ck(rc == 1 and ran() == [more, first] and '[新規] あたらしい指摘' in out and '[既存] まえからの指摘' in out
           and 'design/stages.json' in out and first in out and more in out, f'基準を候補の検査で回していない: {rc} {out}')
        saved = json.loads((prj / '.git/harness-compare' / f'compare-{first[:12]}-{more[:12]}.json').read_text(encoding='utf-8'))
        ck(saved['base'] == first and saved['exit_code'] == 1 and saved['stages'][0]['new'], f'記録が違う: {saved}')
        rc, out = call('compare', first, only_old)
        ck(rc == 1 and ran() == [only_old] and '今回増えた不合格はありません' in out and '通しません' in out, f'前からの分だけのとき: {rc} {out}')
        rc, out = call('compare', first, good)
        ck(rc == 0 and '改善: a' in out, f'通ったとき: {rc} {out}')
        ck(call('compare', 'nai')[0] == 2 and call('compare', first, more, '--', 'nai-command')[0] == 2, '確かめられないのに 2 でない')
        rc, out = call('compare', first, good, '--', 'bash', '-c', '[ -f rc.no ] || [ "$(cat rc)" = 0 ] || kill -9 $$; cp page.jsonl "$HARNESS_RESULT_FILE"')
        ck(rc == 0, f'基準の控えが空のとき: {rc} {out}')
        ran()

        # push: 押す版を写しで回す。途中で作業ツリーが変わっても結果は変わらない
        touch.write_text('', encoding='utf-8')
        ref = 'refs/heads/main'
        rc, out = call('push', stdin=f'{ref} {good} {ref} {first}\n')
        ck(rc == 0 and ran() == [good] and (prj / 'rc').read_text(encoding='utf-8') == '9\n', f'押す版を写しで回していない: {rc} {out}')
        touch.unlink()
        rc, out = call('push', stdin=f'{ref} {only_old} {ref} {first}\n')
        shown = re.findall(r'記録: (.+)', out)
        ck(len(shown) == 2 and all(Path(p).is_file() for p in shown), f'無い記録を案内した: {shown}')
        ck(rc == 1 and ran() == [only_old] and '[既存] まえからの指摘' in out and '止めました' in out, f'前からの分だけでも止めるはず: {rc} {out}')
        rc, out = call('push', stdin=f'{ref} {more} {ref} {good}\n')
        ck(rc == 1 and '[新規] あたらしい指摘' in out, f'基準の控えがあるのに見分けていない: {rc} {out}')
        g('update-ref', 'refs/remotes/origin/main', first)
        for p in (prj / '.git/harness-compare').iterdir():
            p.unlink()
        ran()
        rc, out = call('push', stdin=f'{ref} {more} refs/heads/new {zero}\n')
        ck(rc == 1 and ran() == [more] and f'compare {first[:12]} {more[:12]}' in out, f'控えが無いときの案内が違う: {rc} {out}')
        # 1つでも落ちれば止める・同じ版は1回・注釈つきのタグ・削除・読めない行・commit でない物
        g('tag', '-a', '-m', 't', 'v1', good)
        tag = g('rev-parse', 'v1')
        rc, out = call('push', stdin=f'{ref} {more} {ref} {first}\nrefs/tags/v1 {tag} refs/tags/v1 {zero}\n{ref} {good} refs/heads/b {zero}\n(delete) {zero} refs/heads/c {first}\n')
        ck(rc == 1 and ran() == [more, good], f'複数の枝: {rc} {out}')
        ck(call('push', stdin=f'(delete) {zero} refs/heads/c {first}\n')[0] == 0 and not ran(), '削除だけで検査した')
        ck(call('push', stdin='x y\n')[0] == 2 and call('push', stdin=f'{ref} {g("rev-parse", good + "^{tree}")} {ref} {zero}\n')[0] == 2, '読めない一覧を通した')
        cut = commit([stage('a', 'not_run', reason='missing', missing=[])], 2)
        ck(call('push', stdin=f'{ref} {cut} {ref} {good}\n')[0] == 2, '確かめられない版を通した')
        like = {'data': [], 'beside': {}}
        ck(usable({**like, 'stages': [stage('a', 'pass')]}, like) and not usable({**like, 'stages': [stage('a', 'aborted')]}, like)
           and not usable({**like, 'stages': []}, like) and not usable({'data': [1], 'beside': {}, 'stages': [stage('a', 'pass')]}, like), '使い回しの条件が違う')
        # 写しを用意できない
        broken = commit([stage('a', 'pass')], 0, checkout__json='{"data": [{"path": "raw"}]}')
        rc, out = call('push', stdin=f'{ref} {broken} {ref} {good}\n')
        ck(rc == 2 and 'design/checkout.json' in out, f'写しを用意できないとき: {rc} {out}')
        ck(call('compare', first, broken)[0] == 2, '候補を用意できないとき')
        (prj / 'design/checkout.json').unlink()         # 作業ツリーに在ると、宣言の無い版もそれを使う
        ck(call('compare', broken, only_old)[0] == 1 and call('compare', broken, good)[0] == 2, '基準を用意できないとき')
        with contextlib.redirect_stderr(io.StringIO()):
            ck(main(['compare', '--root', str(base), 'HEAD']) == 2, 'リポジトリの外で 2 でない')
        # 控えの数・控え2つを比べる
        for i in range(KEEP + 3):
            save(prj / '.git/harness-compare' / f't{i}.json', {})
        ck(len(list((prj / '.git/harness-compare').glob('*.json'))) == KEEP, '控えが増え続ける')
        a, b = base / 'a.json', base / 'b.json'
        a.write_text(json.dumps({'exit_code': 1, 'stages': [stage('a', 'fail', [x])]}), encoding='utf-8')
        b.write_text(json.dumps({'exit_code': 0, 'stages': [stage('a', 'pass')]}), encoding='utf-8')
        ck(call('diff', a, b)[0] == 0 and call('diff', b, a)[0] == 1, '控え2つを比べた結果が違う')
        a.write_text('{"exit_code": 0, "stages": []}', encoding='utf-8')
        ck(call('diff', b, a)[0] == 2 and call('diff', b, base / 'nai')[0] == 2, '空の控えを通した')
    tempfile.tempdir = old_dir
    os.environ.pop('TMPDIR', None)
    if old_tmp is not None:
        os.environ['TMPDIR'] = old_tmp
    os.environ.update(outer)
    print('self-test: ' + (f'NG（{len(bad)} 件）' if bad else 'OK（分け方・基準も同じ検査・前からの分だけでも止める・途中の変化・控え）'))
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
