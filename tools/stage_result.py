#!/usr/bin/env python3
"""段の結果の控えを読んで、**通過・不合格・未実施・中断を分けてまとめる**（#240・#225・2026-12-23）。

## なぜ要るか

verify.sh は段ごとに OK / NG を出しますが、**「確かめていない段」は通った段に紛れます。**

実害（2026-12-16〜17・文科省の案件）:

- 原本の PDF を使う段が、置き場が無いと echo だけで終わり、**通った段と同じ表示・終了コード0**
  だった。合流前の確認から黙って抜けていた（#240）
- 検査用のコピーに node_modules が無くて組み立てが落ち、**そこから先の18段が落ちた**。
  コードの問題か準備の問題か、ログからは判断できなかった（#225）

`stage_run.py` が段ごとに控えた結果（1段1行の JSON）を読んで、最後に次を出します。

- 4つの数（通過・不合格・未実施・中断）。**未実施と中断は通過に数えません**
- 未実施の段と理由（準備不足なら何が無いか・前提の段が落ちたならどの段か）
- 中断した段（時間切れ）
- verify.sh に書いてあるのに、この回に呼ばれなかった段（`if` で囲んで飛ばした段など）

## これは検査の結果であって、通すかどうかの判断ではありません

期限つきの宣言（`design/stages.json` の「まだ測れない」）で関門を通すかどうかは、
`not_yet_check.py` が別に判定します。**ここでは宣言を読みません。**結果と判断を混ぜると、
「宣言があるから未実施でよい」と「確かめた」が同じ表示になります。

## 使い方（verify.sh の最後から呼ぶ。手で回してもよい）

    stage_result.py --summary        [--result-file <控え>]
    stage_result.py --failed-list    [--result-file <控え>] [--expected-file <予告した段の一覧>]
    stage_result.py --mark-uncalled --verify design/verify.sh [--result-file <控え>]
    stage_result.py --preflight-summary [--result-file <控え>]

`--result-file` を省くと、環境変数 HARNESS_RESULT_FILE を読みます。

## 終了コード

    --summary            0 = 必須の段が全部通過 / 1 = 不合格がある / 2 = 不合格は無いが未実施か中断がある
    --failed-list        0 = 出せた（通過でない必須の段を `名前<TAB>終了コード` で1行ずつ）
    --mark-uncalled      0 = 見られた（呼ばれなかった段があれば、未実施として控えに足す）
    --preflight-summary  0 = 準備が全部揃っている / 2 = 足りない物がある
    どれも、控えや verify.sh が無い・読めないときは 2（**0 件として読みません**）

## 呼ばれなかった段の読み方（`--mark-uncalled`）と、読めない形

verify.sh の**行頭の `step "名前"`・`note "名前"`** だけを段として読みます（`stage_check.py` と同じ読み方）。

- **1 つも読めないときは 2 で止まります。**案件が自分で書いた verify.sh（`stage 名前 …` の形など）は
  この読み方では 0 段になり、黙って「呼ばれなかった段は無い」と言ってしまうためです
  （2026-12-23 の監査で実測: 文科省とポートフォリオの verify.sh は 0 段と数え、何も言わずに 0 を返した）
- 数えない形（飛ばしても気づけません）: 1 行で書いた `if … ; then step … ; fi`・`&&` のあとの段・
  `case` の枝の段・一重引用符の名前・別のファイルに書いて source した段
- 名前に変数（`$`）のある段は、変数の所を「何かの字」として控えの名前と照らします。**繰り返しで何回か呼ぶ段は、
  1回でも呼ばれていれば「呼ばれた」と数えます**（何回呼ぶはずだったかは分かりません）
- 段の名前に `$( … )` を入れ子にすると（`"組（$(basename "$(pwd)")）"`・`$((n+1))`）、回っていても「呼ばれなかった」になります。先に変数へ入れてから書いてください
- 誤って「呼ばれなかった」と数える形（通っていても落ちます）: ヒアドキュメントの中の `step "…"` の行・
  呼ばない関数の中の段・名前に `\\"` がある段・**`settle_results`（最後の要約の直前）より後ろに書いた段**
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _utf8  # noqa: F401  出力の文字コードで死なない（tools/_utf8.py）
import stage_run as sr

#: stage_check.py の STEP_RX と同じ読み方（段の行）
STEP_RX = re.compile(r'^\s*(step|note)\s+"([^"]+)"')


def load(path):
    """控えを読む。(段の結果, 準備の確かめ) を返す。同じ名前は後ろが勝つ。"""
    runs, pre = {}, {}
    for d in sr.read_results(path):
        (pre if d.get('preflight') else runs)[str(d['name'])] = d
    return runs, pre


def declared_stages(verify_path):
    """verify.sh に書いてある段。`[(種類, 名前)]`。名前に変数（$）を含む行は `variable_stages` が見る。"""
    text = Path(verify_path).read_text(encoding='utf-8', errors='replace')
    out, seen = [], set()
    for line in text.splitlines():
        m = STEP_RX.match(line)
        if not m or '$' in m.group(2) or m.group(2) in seen:
            continue
        seen.add(m.group(2))
        out.append((m.group(1), m.group(2)))
    return out


def variable_stages(verify_path):
    """名前に変数のある段（`step "組み立て（$APP）"`）。`[(種類, 書いてある名前, 名前に合う形)]`。

    実際の名前は回すまで決まらないので、**変数の所を「何かの字」として**、控えの名前と照らす（#251）。
    """
    text = Path(verify_path).read_text(encoding='utf-8', errors='replace')
    out, seen = [], set()
    for line in text.splitlines():
        m = STEP_RX.match(line)
        if not m or '$' not in m.group(2) or m.group(2) in seen:
            continue
        seen.add(m.group(2))
        parts = re.split(r'\$\{[^}]*\}|\$\([^)]*\)|\$\w+|\$[@*#?!-]', m.group(2))
        out.append((m.group(1), m.group(2), re.compile('.*'.join(re.escape(p) for p in parts), re.S)))
    return out


def mark_uncalled(verify_path, result_file):
    """verify.sh に書いてあるのに結果が無い段を、未実施として控えに足す。足した名前を返す。"""
    runs, _ = load(result_file) if Path(result_file).is_file() else ({}, {})
    added = []
    for kind, name in declared_stages(verify_path):
        if name in runs:
            continue
        rec = {'schema': sr.SCHEMA, 'name': name, 'note': kind == 'note', 'status': 'not_run',
               'reason': 'uncalled', 'exit_code': 2, 'seconds': 0.0}
        if not sr.write_result(result_file, rec):
            raise OSError(f'控えに書けません: {result_file}')
        added.append((kind, name))
    # **名前に変数のある段も数える**（#251）。変数の無い名前の段の結果を除いて、形の合う結果が1つも無ければ、呼ばれていない。
    # 繰り返しで何回か呼ぶ段は、1回でも呼ばれていれば足りる（何回呼ぶはずだったかは、ここからは分からない）
    fixed = {name for _, name in declared_stages(verify_path)}
    for kind, name, form in variable_stages(verify_path):
        if name in runs or any(form.fullmatch(n) for n in runs if n not in fixed):
            continue
        rec = {'schema': sr.SCHEMA, 'name': name, 'note': kind == 'note', 'status': 'not_run',
               'reason': 'uncalled', 'exit_code': 2, 'seconds': 0.0}
        if not sr.write_result(result_file, rec):
            raise OSError(f'控えに書けません: {result_file}')
        added.append((kind, name))
    return added


def gating(runs, expected=()):
    """通過でない必須の段（報せの段と、呼んだ側が予告した段は除く）。"""
    return [d for d in runs.values()
            if not d.get('note') and d.get('status') != 'pass' and d.get('name') not in expected]


def why_of(d):
    """その段が通過でない理由を、1行で。"""
    reason = d.get('reason')
    if reason == 'missing':
        items = []
        for m in d.get('missing') or []:
            how = f'（直し方: {m["how"]}）' if m.get('how') else ''
            items.append(f'{sr.NEED_JA.get(m.get("kind"), m.get("kind"))} {m.get("value")} — {m.get("why")}{how}')
        return '次が足りません: ' + ' / '.join(items) if items else '準備不足'
    if reason == 'blocked':
        items = []
        for b in d.get('blocked_by') or []:
            st = sr.STATUS_JA.get(b.get('status'), '結果がありません')
            items.append(f'「{b.get("name")}」が{st}')
        return '前提の段 ' + '・'.join(items) if items else '前提の段が通っていない'
    if reason == 'self_reported':
        return ' / '.join(d.get('reports') or []) or '理由が書かれていません'
    if reason == 'bad_report':
        rows = ' / '.join(repr(r) for r in d.get('bad_reports') or [])
        return f'申告の形が違います（読める形は not_run<タブ>理由 か aborted<タブ>理由）: {rows}' if rows else '申告の形が違います'
    if reason == 'timeout':
        t = d.get('timeout')
        said = f'{t:g} 秒で終わらず止めました' if isinstance(t, (int, float)) else '時間切れで止めました'
        p = d.get('progress')
        return said + (f'（予定 {p["total"]} 件のうち {p["measured"]} 件まで測りました）' if p else '')
    if reason == 'uncalled':
        return 'verify.sh に書いてありますが、この回に呼ばれていません（if で囲んで飛ばしていないか）'
    if reason == 'killed':
        code = d.get('exit_code')
        if isinstance(code, int) and code > 0 and sr.killed_by(code):
            return f'{sr.killed_ja(code)}。回し直しても同じ番号なら、段の出力を見てください'
        return f'段が外からの合図（{d.get("signal") or "番号の控えなし"}）で止まりました。回し直してください'
    if reason == 'interrupted':
        if d.get('signal') == 'parent_gone':
            return '呼び出し元が居なくなったので止めました'
        return f'止める合図（{d.get("signal")}）で止めました' if d.get('signal') else '止める合図で止めました'
    if reason in ('disk_low', 'disk_full'):
        items = []
        for f in d.get('free') or []:
            if isinstance(f.get('free'), int) and isinstance(f.get('need'), int):
                items.append(f'空き {sr.stage_env.fmt_size(f["free"])} / 必要 '
                             f'{sr.stage_env.fmt_size(f["need"])}（{f.get("path")}）')
            else:
                items.append(f'空きを測れません（{f.get("path")}）')
        head = '回していません。' if reason == 'disk_low' else '段が終わったあとに測りました。'
        return head + ' / '.join(items) if items else sr.REASON_JA[reason]
    if reason == 'env_reported':
        return ' / '.join(d.get('aborts') or []) or '理由が書かれていません'
    if reason == 'port_conflict':
        tries = (d.get('server') or {}).get('tries')
        return ('回していません。ほかの検査が同じポートを使っています'
                + (f'（{tries} 回試しました）' if tries else ''))
    if reason == 'server_died':
        return sr.LOST_JA.get(d.get('server_lost'), '検査用のサーバーが途中で止まりました') + '（段の結果は当てになりません）'
    if reason == 'violation':
        notes = d.get('env_notes') or []
        p = d.get('progress')
        rest = f'（予定 {p["total"]} 件のうち {len(p["left"])} 件は測っていません）' if p and p.get('left') else ''
        return f'終了コード {d.get("exit_code")}' + (f'（環境の添え書き: {" / ".join(notes)}）' if notes else '') + rest
    if d.get('detail'):
        return str(d['detail'])
    return sr.REASON_JA.get(reason, str(reason))


def summary(result_file, out=None) -> int:
    out = out or sys.stdout
    runs, _ = load(result_file)
    if not runs:
        print('段の結果が 1 件もありません。**何を確かめたか言えません。**', file=out)
        return 2
    need = [d for d in runs.values() if not d.get('note')]
    notes = [d for d in runs.values() if d.get('note')]

    def count(rows, st):
        return sum(1 for d in rows if d.get('status') == st)

    print('  必須の段: ' + ' / '.join(f'{sr.STATUS_JA[s]} {count(need, s)}' for s in sr.STATUS_JA)
          + f'（全 {len(need)} 段）', file=out)
    if notes:
        print('  報せの段（落とさない）: '
              + ' / '.join(f'{sr.STATUS_JA[s]} {count(notes, s)}' for s in sr.STATUS_JA), file=out)

    def block(title, rows):
        if not rows:
            return
        print(f'  {title}: {len(rows)} 件', file=out)
        for d in rows:
            mark = '（報せ）' if d.get('note') else ''
            print(f'    {d.get("name")}{mark} — {why_of(d)}', file=out)

    all_rows = list(runs.values())
    not_run = ('missing', 'blocked', 'uncalled', 'self_reported', 'bad_report', 'stage_said',
               'cannot_start', 'bad_args') + tuple(sr.SERVER_NOT_RUN)
    for reason in not_run:
        block(f'未実施（{sr.REASON_JA[reason]}）',
              [d for d in all_rows if d.get('status') == 'not_run' and d.get('reason') == reason])
    block('未実施（理由の控えなし）',
          [d for d in all_rows if d.get('status') == 'not_run' and d.get('reason') not in not_run])
    # **中断は理由ごとに分けます**（#248・#247）。どれも環境が理由で、コードの問題とは数えません
    for reason in sr.ABORT_REASONS:
        block(f'中断（{sr.REASON_JA[reason]}）',
              [d for d in all_rows if d.get('status') == 'aborted' and d.get('reason') == reason])
    block('中断（理由の控えなし）',
          [d for d in all_rows if d.get('status') == 'aborted' and d.get('reason') not in sr.ABORT_REASONS])
    block('不合格（確かめて違反）', [d for d in all_rows if d.get('status') == 'fail'])
    unknown = [d for d in all_rows if d.get('status') not in sr.STATUS_JA]
    block('状態が読めない控え', unknown)

    away = [d for d in all_rows if d.get('status') == 'pass' and d.get('elsewhere')]
    if away:
        print(f'  {sr.ELSE_JA}（通過に数えていますが、確かめるのは担当の機体です）: {len(away)} 件', file=out)
        for d in away:
            print(f'    {d.get("name")}{"（報せ）" if d.get("note") else ""} — {"・".join(d["elsewhere"])}', file=out)

    bad = gating(runs)
    if not bad:
        if [d for d in away if not d.get('note')]:
            print('  必須の段に、落ちた物はありません。**ただし、上の段はこの機体では確かめていません。**', file=out)
            return 0
        print('  **必須の段は、全部確かめて通過しています。**', file=out)
        return 0
    n_not = sum(1 for d in bad if d.get('status') != 'fail')
    if n_not:
        print(f'  **未実施・中断の {n_not} 段は、通過に数えていません**（確かめていないものを緑にしない）。',
              file=out)
    print('  これは検査の結果です。期限つきの宣言（まだ測れない）で関門を通すかは、別に判定します。',
          file=out)
    if any(d.get('status') == 'fail' for d in bad):
        return 1
    return 2


def failed_list(result_file, expected=(), out=None) -> int:
    out = out or sys.stdout
    runs, _ = load(result_file)
    for d in gating(runs, expected):
        code = d.get('exit_code')
        if not isinstance(code, int) or code == 0:
            code = 2 if d.get('status') in ('not_run', 'aborted') else 1
        print(f'{d.get("name")}\t{code}', file=out)
    return 0


def preflight_summary(result_file, out=None) -> int:
    out = out or sys.stdout
    _, pre = load(result_file)
    if not pre:
        print('準備の確かめが 1 件もありません。**準備が揃っているか言えません。**', file=out)
        return 2
    not_ready = [d for d in pre.values() if not d.get('ready')]
    declared = sum(1 for d in pre.values() if d.get('declared'))
    #: 報せの段（落とさない段）の準備不足は、並べるが終了コードには数えない
    blocking = [d for d in not_ready if not d.get('note')]
    print(f'  段 {len(pre)} のうち、準備を宣言している段 {declared} / 準備が足りない段 {len(not_ready)}'
          + (f'（うち報せの段 {len(not_ready) - len(blocking)}）' if len(blocking) != len(not_ready) else ''),
          file=out)
    items = {}
    for d in not_ready:
        for m in d.get('missing') or []:
            key = (m.get('kind'), m.get('value'), m.get('why'), m.get('how') or '')
            items.setdefault(key, []).append(d.get('name'))
    if items:
        print(f'  足りない物: {len(items)} 件', file=out)
        for (kind, value, why, how), names in items.items():
            tail = f'（直し方: {how}）' if how else ''
            print(f'    {sr.NEED_JA.get(kind, kind)} {value} — {why}{tail}', file=out)
            print(f'      これが無いと実行できない段: {"・".join(str(n) for n in names)}', file=out)
    blocked = [d for d in not_ready if d.get('blocked_by') and not d.get('missing')]
    if blocked:
        print(f'  前提の段の準備が足りないので、実行できない段: {len(blocked)} 件', file=out)
        for d in blocked:
            print(f'    {d.get("name")} — 前提: '
                  + '・'.join(f'「{b.get("name")}」' for b in d['blocked_by']), file=out)
    if not blocking:
        print('  **必須の段に宣言された準備は、全部揃っています。**'
              '（宣言の無い段の準備は、回したときに分かります）', file=out)
        return 0
    print('  **準備が足りません。これは検査の失敗ではありません。**上を揃えてから回してください。',
          file=out)
    return 2


def self_test() -> int:
    import io
    import tempfile
    ok = True

    def check(cond, msg):
        nonlocal ok
        if not cond:
            print(f'self-test NG: {msg}')
            ok = False

    def rec(name, status, reason, code, **kw):
        d = {'schema': sr.SCHEMA, 'name': name, 'note': False, 'status': status,
             'reason': reason, 'exit_code': code}
        d.update(kw)
        return d

    with tempfile.TemporaryDirectory() as td:
        t = Path(td)
        res = t / 'r.jsonl'

        def put(*rows):
            res.write_text(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in rows),
                           encoding='utf-8', newline='\n')

        def run(argv):
            buf = io.StringIO()
            old = sys.stdout
            sys.stdout = buf
            try:
                rc = main(argv + ['--result-file', str(res)])
            finally:
                sys.stdout = old
            return rc, buf.getvalue()

        ok_rec = rec('禁止パターン（全量・条件1）', 'pass', 'passed', 0)
        fail_rec = rec('テスト', 'fail', 'violation', 1)
        miss = rec('組み立て', 'not_run', 'missing', 2,
                   missing=[{'kind': 'dir', 'value': 'web/node_modules', 'why': 'ありません',
                             'how': 'cd web && npm ci'}])
        blk = rec('画面の計測', 'not_run', 'blocked', 2,
                  blocked_by=[{'name': '組み立て', 'status': 'not_run'}])
        tmo = rec('止まる段', 'aborted', 'timeout', 2, timeout=600)
        said = rec('原本の照合', 'not_run', 'self_reported', 2, reports=['原本の PDF がありません'])
        badrep = rec('書き間違えた申告', 'not_run', 'bad_report', 2, bad_reports=['NOT_RUN\t原本がありません'])
        note = rec('Figma の直値', 'not_run', 'stage_said', 2, note=True)

        # 全部通過
        put(ok_rec)
        rc, out = run(['--summary'])
        check(rc == 0 and '全部確かめて通過' in out, f'全部通過なのに 0 でない: {rc}')

        # 担当でない機体で飛ばした段。止めないが、「全部確かめて」とは言わない
        put(ok_rec, rec('鮮度', 'pass', 'passed', 0, elsewhere=['design/ の担当は Mac mini']))
        rc, out = run(['--summary'])
        check(rc == 0 and '全部確かめて通過' not in out and '鮮度 — design/ の担当は Mac mini' in out,
              f'**この機体で見ていない段があるのに、全部確かめたと言った**: {rc}\n{out}')

        # 未実施・中断だけ → 2。**通過に数えない**
        put(ok_rec, miss, blk, tmo, said, note)
        rc, out = run(['--summary'])
        check(rc == 2, f'未実施と中断があるのに 2 でない（**確かめていないものを通過に数えた**）: {rc}')
        check('通過 1 / 不合格 0 / 未実施 3 / 中断 1' in out, '4つの数を分けて出していない:\n' + out)
        check('web/node_modules' in out and 'cd web && npm ci' in out, '足りない物と直し方を出していない')
        check('「組み立て」が未実施' in out, '前提のどの段が落ちたかを出していない')
        check('600 秒で終わらず' in out, '時間切れの段を出していない')
        check('原本の PDF がありません' in out, '段が自分で書いた理由を出していない')
        check('Figma の直値（報せ）' in out and '報せの段' in out, '報せの段を分けて出していない')
        check('通過に数えていません' in out and '別に判定します' in out,
              '未実施を通過に数えないことと、宣言の判断が別であることを言っていない')

        # **環境が理由の中断は、理由ごとに分けて出す**（#248・#247）。不合格には数えない
        put(ok_rec, tmo,
            rec('止めた段', 'aborted', 'interrupted', 2, signal='SIGTERM'),
            rec('親が消えた段', 'aborted', 'interrupted', 2, signal='parent_gone'),
            rec('組み立て', 'aborted', 'disk_low', 2,
                free=[{'path': '/tmp/x', 'need': 2 * 1024 ** 3, 'free': 117 * 1024 ** 2}]),
            rec('書き出し', 'aborted', 'disk_full', 2, free=[{'path': '/tmp/y', 'need': 5, 'free': None}]),
            rec('表示の点検', 'aborted', 'port_conflict', 2, server={'tries': 3}),
            rec('操作の点検', 'aborted', 'server_died', 2, server_lost='replaced'),
            rec('大きな書き出し', 'aborted', 'env_reported', 2, aborts=['容量が尽きた']),
            rec('知らない中断', 'aborted', '知らない理由', 2),
            rec('動きの点検', 'not_run', 'server_failed', 2),
            rec('配置の点検', 'not_run', 'server_not_ready', 2),
            rec('知らない未実施', 'not_run', '知らない理由', 2))
        rc, out = run(['--summary'])
        check(rc == 2 and '不合格 0' in out and '中断 9' in out and '未実施 3' in out,
              '環境が理由の中断を、不合格に数えたか数え落とした:\n' + out)
        for want in ('中断（時間切れ）: 1 件', '中断（止める合図を受けた）: 2 件', '止める合図（SIGTERM）で止めました',
                     '呼び出し元が居なくなったので止めました',
                     '中断（環境不足（空き容量が足りない））: 1 件', '空き 117.0MB / 必要 2.0GB（/tmp/x）',
                     '中断（環境不足（空き容量が尽きた））: 1 件', '空きを測れません（/tmp/y）',
                     '中断（環境の衝突（ポート））: 1 件', '3 回試しました',
                     '中断（環境の衝突（検査用のサーバーが途中で止まった））: 1 件', 'ほかの誰かが答えていました',
                     '中断（段が環境の理由で止めたと書いた）: 1 件', '容量が尽きた',
                     '中断（理由の控えなし）: 1 件', '未実施（検査用のサーバーが起きない）: 1 件',
                     '未実施（検査用のサーバーが答えない）: 1 件', '未実施（理由の控えなし）: 1 件'):
            check(want in out, f'まとめに「{want}」が無い:\n' + out)
        rc, out = run(['--failed-list'])
        check(rc == 0 and out.count('\t2') == 12 and '\t1' not in out,
              '環境が理由の中断と未実施を、終了コード 2 の段として挙げていない:\n' + out)

        # 不合格があれば 1
        put(ok_rec, miss, fail_rec)
        rc, out = run(['--summary'])
        check(rc == 1 and '不合格（確かめて違反）: 1 件' in out, f'不合格があるのに 1 でない: {rc}')
        check('添え書き' not in out, '環境の話が無い不合格に、添え書きを出した')
        put(ok_rec, dict(fail_rec, env_notes=['検査用のサーバーが止まっていました']))
        rc, out = run(['--summary'])
        check(rc == 1 and '不合格 1' in out and '環境の添え書き: 検査用のサーバーが止まっていました' in out,
              f'不合格の、環境の添え書きを出していないか、不合格に数えていない: {rc}\n' + out)

        # 申告の書き間違い（読めない行）は未実施。何と書いてあったかを出す
        put(ok_rec, badrep)
        rc, out = run(['--summary'])
        check(rc == 2 and '未実施（段の申告に読めない行がある）: 1 件' in out and 'NOT_RUN' in out
              and '読める形は not_run<タブ>理由 か aborted<タブ>理由' in out,
              f'申告の書き間違いを、未実施として理由つきで出していない: {rc}\n{out}')

        # 報せの段だけが未実施なら、必須の段は通過
        put(ok_rec, note)
        rc, out = run(['--summary'])
        check(rc == 0, f'報せの段の未実施で、必須の段を落とした: {rc}')

        # 同じ名前は後ろが勝つ（回し直した段）
        put(fail_rec, rec('テスト', 'pass', 'passed', 0))
        check(run(['--summary'])[0] == 0, '回し直して通った段を、前の結果で数えた')

        # 関門に渡す一覧: 通過でない必須の段だけ。予告した段と報せの段は出さない
        put(ok_rec, miss, fail_rec, tmo, note)
        exp = t / 'expected.txt'
        exp.write_text('テスト\n', encoding='utf-8')
        rc, out = run(['--failed-list'])
        check(rc == 0 and out.splitlines() == ['組み立て\t2', 'テスト\t1', '止まる段\t2'],
              f'通過でない必須の段の一覧が違う: {out!r}')
        rc, out = run(['--failed-list', '--expected-file', str(exp)])
        check(out.splitlines() == ['組み立て\t2', '止まる段\t2'], f'予告した段を外していない: {out!r}')
        put(rec('コードなし', 'not_run', 'uncalled', None), rec('コード0の違反', 'fail', 'violation', 0))
        rc, out = run(['--failed-list'])
        check(out.splitlines() == ['コードなし\t2', 'コード0の違反\t1'],
              f'終了コードの無い控えを 0 で渡した: {out!r}')

        # 呼ばれなかった段
        sh = t / 'verify.sh'
        sh.write_text('step "禁止パターン（全量・条件1）" x\n'
                      '# step "注釈の中の段" x\n'
                      'if false; then\n  step "飛ばした段" \\\n    x\nfi\n'
                      'note "呼ばれなかった報せ" x\n'
                      'step "$NAME" x\n'
                      'step "禁止パターン（全量・条件1）" y\n', encoding='utf-8')
        put(ok_rec)
        rc, out = run(['--mark-uncalled', '--verify', str(sh)])
        runs, _ = load(res)
        check(rc == 0 and runs.get('飛ばした段', {}).get('reason') == 'uncalled',
              f'**verify.sh にあるのに呼ばれなかった段を、未実施にしていない**: {rc}')
        check(runs.get('呼ばれなかった報せ', {}).get('note') is True, '呼ばれなかった報せの段の印が違う')
        check('注釈の中の段' not in runs, '注釈の中の段を数えた')
        check(runs.get('$NAME', {}).get('reason') == 'uncalled', '**名前が変数だけの段が呼ばれていないのに、何も言わない**')
        check(len(runs) == 4, f'呼ばれた段まで足した: {sorted(runs)}')
        rc, out = run(['--summary'])
        check(rc == 2 and 'この回に呼ばれていません' in out, f'呼ばれなかった段を通過に数えた: {rc}')
        rc, _ = run(['--mark-uncalled', '--verify', str(sh)])
        check(rc == 0 and len(load(res)[0]) == 4, '2回呼ぶと、同じ段を足し直した')
        # 名前に変数のある段（#251）。形の合う結果があれば呼ばれた。ほかの段の結果を、その代わりに数えない
        loose = t / 'loose.sh'
        loose.write_text('step "組み立て（一覧）" x\nstep "組み立て（$APP）" x\nnote "計測（${A:-b}・$(date)）" x\n', encoding='utf-8')
        for names, want in ((('組み立て（一覧）', '組み立て（web）', '計測（x・y）'), []), (('組み立て（一覧）',), ['組み立て（$APP）', '計測（${A:-b}・$(date)）']),
                            (('組み立て（一覧）', '組み立て'), ['組み立て（$APP）', '計測（${A:-b}・$(date)）'])):
            put(*({**ok_rec, 'name': n} for n in names))
            rc, _ = run(['--mark-uncalled', '--verify', str(loose)])
            got = [n for n, d in load(res)[0].items() if d.get('reason') == 'uncalled']
            check(rc == 0 and got == want, f'**名前に変数のある段の数え方が違う**: {names} → {got}')
        check(run(['--mark-uncalled', '--verify', str(t / '無い.sh')])[0] == 2,
              'verify.sh が無いのに 2 で止まらない')
        check(run(['--mark-uncalled'])[0] == 2, '--verify が無いのに 2 で止まらない')
        # **案件が自分で書いた形（stage 名前 …）は読めない。0 段として黙って通さない**
        own = t / 'own.sh'
        own.write_text('stage 組み立て npm run build\nstage 原本との照合 node check.mjs\n',
                       encoding='utf-8', newline='\n')
        before = res.read_text(encoding='utf-8')
        rc, out = run(['--mark-uncalled', '--verify', str(own)])
        check(rc == 2 and '段を 1 つも読めませんでした' in out and res.read_text(encoding='utf-8') == before,
              f'**段を 1 つも読めない verify.sh を、呼ばれなかった段が無いものとして通した**: rc={rc} {out}')

        # 準備の確かめのまとめ
        pre_ok = {'schema': 1, 'name': 'A', 'preflight': True, 'ready': True, 'declared': 1,
                  'missing': [], 'blocked_by': []}
        pre_ng = {'schema': 1, 'name': '組み立て', 'preflight': True, 'ready': False, 'declared': 1,
                  'missing': miss['missing'], 'blocked_by': []}
        pre_ng2 = {'schema': 1, 'name': '型の検査', 'preflight': True, 'ready': False, 'declared': 1,
                   'missing': miss['missing'], 'blocked_by': []}
        pre_blk = {'schema': 1, 'name': '画面の計測', 'preflight': True, 'ready': False, 'declared': 1,
                   'missing': [], 'blocked_by': [{'name': '組み立て', 'status': 'not_run'}]}
        put(pre_ok)
        rc, out = run(['--preflight-summary'])
        check(rc == 0 and '全部揃っています' in out, f'準備が揃っているのに 0 でない: {rc}')
        put(pre_ok, dict(pre_ng, note=True))
        rc, out = run(['--preflight-summary'])
        check(rc == 0 and 'うち報せの段 1' in out and 'web/node_modules' in out,
              f'報せの段の準備不足で止めた、または並べていない: {rc}')
        put(pre_ok, pre_ng, pre_ng2, pre_blk)
        rc, out = run(['--preflight-summary'])
        check(rc == 2 and '足りない物: 1 件' in out and '組み立て・型の検査' in out,
              f'足りない物を1つにまとめて、困る段を並べていない: {rc}\n{out}')
        check('実行できない段: 1 件' in out and '画面の計測' in out, '前提の段で止まる段を出していない')
        check('検査の失敗ではありません' in out, '準備不足を検査の失敗と区別して言っていない')
        check(run(['--summary'])[0] == 2, '準備の確かめだけの控えを、段の結果として数えた')
        put(ok_rec)
        check(run(['--preflight-summary'])[0] == 2, '準備の確かめが無いのに、揃っていると言った')

        # 控えが無い・壊れている・空 → 2（0 件として読まない）
        res.write_text('{壊れた\n', encoding='utf-8')
        for mode in ('--summary', '--failed-list', '--preflight-summary'):
            check(run([mode])[0] == 2, f'**壊れた控えを 0 件として読んだ**: {mode}')
        check(run(['--mark-uncalled', '--verify', str(sh)])[0] == 2, '壊れた控えに足そうとした')
        res.write_text('', encoding='utf-8')
        check(run(['--summary'])[0] == 2, '段の結果が 0 件なのに 2 で止まらない')
        res.unlink()
        for mode in ('--summary', '--failed-list', '--preflight-summary'):
            check(run([mode])[0] == 2, f'控えが無いのに 2 で止まらない: {mode}')
        check(run(['--failed-list', '--expected-file', str(t / '無い.txt')])[0] == 2,
              '予告の一覧が読めないのに 2 で止まらない')

        # 控えの指定が無い・することの指定が無い
        saved = os.environ.pop(sr.RESULT_ENV, None)
        try:
            buf = io.StringIO()
            old = sys.stdout
            sys.stdout = buf
            try:
                rc = main(['--summary'])
            finally:
                sys.stdout = old
            check(rc == 2, '控えの指定が無いのに 2 で止まらない')
        finally:
            if saved is not None:
                os.environ[sr.RESULT_ENV] = saved
        put(ok_rec)
        check(run([])[0] == 2, 'することの指定が無いのに 2 で止まらない')

    check(why_of({'reason': 'violation', 'exit_code': 3}) == '終了コード 3'
          and '準備不足' == why_of({'reason': 'missing'})
          and 'x' == why_of({'reason': 'bad_args', 'detail': 'x'}), '理由の言い方が変わった')
    part = {'total': 9, 'measured': 4, 'failed': ['a'], 'left': ['b'] * 5}
    check('予定 9 件のうち 4 件まで' in why_of({'reason': 'timeout', 'timeout': 5, 'progress': part})
          and '5 件は測っていません' in why_of({'reason': 'violation', 'exit_code': 1, 'progress': part}),
          '途中経過を、まとめに出していない')
    check('SIGTERM' in why_of({'reason': 'killed', 'signal': 'SIGTERM', 'exit_code': -15}), '外から止められた段の、合図の名前を言わない')
    check('分かりません' in why_of({'reason': 'killed', 'signal': 'SIGHUP', 'exit_code': 129}), '**段が自分で 129 を返したかもしれないのに、止められたと言い切った**')
    check(why_of({'reason': 'interrupted'}) == '止める合図で止めました'
          and why_of({'reason': 'disk_low'}) == sr.REASON_JA['disk_low']
          and why_of({'reason': 'env_reported'}) == '理由が書かれていません'
          and why_of({'reason': 'port_conflict'}) == '回していません。ほかの検査が同じポートを使っています'
          and why_of({'reason': 'server_failed'}) == sr.REASON_JA['server_failed'],
          '環境が理由の言い方が変わった')

    print('self-test: ' + ('OK' if ok else 'NG'))
    return 0 if ok else 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description='段の結果の控えを読んでまとめる')
    ap.add_argument('--result-file', default=os.environ.get(sr.RESULT_ENV) or None)
    ap.add_argument('--summary', action='store_true')
    ap.add_argument('--failed-list', action='store_true')
    ap.add_argument('--expected-file', type=Path, default=None,
                    help='呼んだ側が予告した段の名前を1行ずつ書いたファイル（関門に渡す一覧から外す）')
    ap.add_argument('--mark-uncalled', action='store_true')
    ap.add_argument('--verify', type=Path, default=None, help='verify.sh（--mark-uncalled で読む）')
    ap.add_argument('--preflight-summary', action='store_true')
    ap.add_argument("--self-test", action="store_true")   # 変異試験は、この書き方（二重引用符）で旗を探します
    a = ap.parse_args(argv)
    if a.self_test:
        return self_test()
    if not a.result_file:
        print(f'段の結果の控えが指定されていません（--result-file か環境変数 {sr.RESULT_ENV}）。'
              f'**何を確かめたか言えません。**')
        return 2
    try:
        if a.mark_uncalled:
            if a.verify is None or not a.verify.is_file():
                print(f'verify.sh がありません: {a.verify}。**呼ばれなかった段を見られません。**')
                return 2
            if not declared_stages(a.verify) and not variable_stages(a.verify):
                print(f'{a.verify} から、段を 1 つも読めませんでした（読めるのは行頭の step "名前"・'
                      f'note "名前" の形だけです）。**呼ばれなかった段を数えられません。**'
                      f'0 段として読むと、飛ばした段が黙って通ります。')
                return 2
            for kind, name in mark_uncalled(a.verify, a.result_file):
                tag = '報せの段' if kind == 'note' else '段'
                print(f'未実施（この回に呼ばれなかった）: {tag}「{name}」', file=sys.stderr)
            return 0
        if not Path(a.result_file).is_file():
            print(f'段の結果の控えがありません: {a.result_file}。**何を確かめたか言えません。**')
            return 2
        if a.summary:
            return summary(a.result_file)
        if a.failed_list:
            expected = set()
            if a.expected_file is not None:
                expected = {l.strip() for l in a.expected_file.read_text(
                    encoding='utf-8', errors='replace').splitlines() if l.strip()}
            return failed_list(a.result_file, expected)
        if a.preflight_summary:
            return preflight_summary(a.result_file)
    except (OSError, ValueError) as e:
        print(f'段の結果の控えを読めません: {e}。**0 件として読むと、未実施が見えなくなります。**')
        return 2
    print('することが指定されていません（--summary・--failed-list・--mark-uncalled・--preflight-summary）。')
    return 2


if __name__ == '__main__':
    sys.exit(main())
