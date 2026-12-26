#!/usr/bin/env python3
"""**公開する成果物を1つ選び、その成果物に要る検査と、本人の承認だけで、公開してよいかを決める**（#194・#211・2026-12-25）。

同じリポジトリに、配信していない旧版といまの版があると、旧版の画面の不合格が、いまの版の公開を止めていました（#194）。
データの切り替えと決まっていない画面が同じ候補に入り、「どの版を・どこへ・何をする」承認だったのかを、会話で何度も聞き直しました（#211）。

## 設定（`design/release-targets.json`。**無い案件は、今までどおりで何も変わらない**）

    {"targets": {
       "app": {"what": "いまの Web アプリ", "inputs": ["web", "data"], "stages": ["組み立て（web）"],
               "environments": {"production": {"where": "https://example.com", "operations": {
                   "公開": {"ref": "refs/heads/main", "approval": "ask"}}}}},
       "old": {"what": "旧版（配信していない）", "inputs": ["index.html"], "stages": ["旧版の表示"]}},
     "records": ["SESSION_LOG.md"], "decisions": ["docs/DECISIONS.md"]}

    inputs    成果物の材料（共通のデータも書く）。commit に無ければ止める
    stages    **その成果物だけに要る段**の名前。どの成果物にも書いていない段は、**共通の段として全部に要る**。
              新しい段は書き忘れても共通になるので、黙って外れない。ほかの成果物の段は回さず、名前と持ち主を毎回出す
    without   {"条件7": "理由"}。関門の条件を測る段が、この成果物に1つも残らないとき、理由が要る
    ref       この操作のきっかけになる push の先。`ci/app-pre-push` が、押す先から成果物を決める
    approval  "ask"（版ごとに本人に聞く）か {"why": "…", "decision": {"id": "137", "says": "決定の文"}}（聞かないと決まっている）
    records   版が変わったと数えない記録（.md だけ。どの成果物の inputs にも入っていない物）
    allStages 自分で書いた verify.sh で、`step "名前"` の形で段を読めない案件だけ、必須の段の名前を全部並べる。
              控えにあるのに、ここにもほかの成果物の stages にも無い段は、合格でも名指しして止める

## 使い方

    bash design/verify.sh release app          # app に要る段だけを回し、結果をこの作業ツリーの .git に控える
    release_check.py judge --target app [--expected-commit <SHA>]     # 控えだけで判定（CI はこれ。承認は見ない）
    release_check.py ask --target app --env production --operation 公開 [--instead '段の名前=根拠=2027-01-31'] [--until 日付]
        # 技術の残りと、本人に聞くことを分けて出す。もう承認済み・答えが届いているなら、そう言う（聞き直さない）
    release_check.py approve （同じ引数）      # 会話の記録から本人の答えを取り出し、design/release-approvals.json に書く
    deploy_check.py --root . --target app --env production --operation 公開      # 公開の入口に置く。検査と承認の両方を見る

`ask` が出した文は、**そのまま本人に見せます**。答えはその次の発言だけを読みます（選択肢で聞いたときは、選んだ答え）。

## 承認の記録（`design/release-approvals.json`）

    {"approvals": [{"target": "app", "environment": "production", "operation": "公開", "commit": "<完全な SHA>",
       "instead": [{"stage": "鮮度（条件4）", "by": "代わりの照合の根拠", "until": "2027-01-31"}],
       "until": "2027-01-31", "said": "本人の言葉", "date": "2026-12-25"}]}

- 効くのは、成果物・出し先・操作・版が**全部同じ**ときだけ。版は、この記録と `records` のほかに違いが無ければ同じと見る
- `instead` は「未実施・中断」の段だけを補う。**違反は補えない。補っても合格とは言わない**（`design/stages.json` の「まだ測れない」では、公開の判定は通らない）
- 記録に書いてあるだけでは効かない。`ask` の文と、そのあとの本人の発言が、この機体の会話の記録にあることを確かめる

## 見ていない所（限界）

- **「はい」が何への答えか**は、直前に見せた文でしか決めていない。返事は、全部が承認の言い方のときだけ通す（`approves`）。
  条件つき・別の話・知らない言い方は、承認のつもりでも 2 で聞き直す。使った言葉は毎回出すので、監査が読む
- 自分で書いた `verify.sh` が**回しもせず、控えにも残さない段**（控えに名前がある段だけを、設定と照らせる）
- **会話の記録や控えを、手で作り替えること**。どちらもこの機体のファイルなので、AI が書き換えられる。この道具を呼ばずに公開することも止められない。
  それを止めたいときは、GitHub の Environments の承認（required reviewers）のように、AI が押せない所に置く
- 承認のあとに口頭で取り消したこと（`ask` の文を見せ直していないとき）。記録から消す
- 会話の記録が無い所（CI・ほかの機体）では、承認を確かめられない（2）
- 検査した版から**組み立てた物**と、実際に送った物が同じか（#216。行わないと決まった）・git が無視している材料・`inputs` の書き漏れ
- 検査してからの時間（いつ検査したかは出す）

## 終了コード

    0  公開してよい    1  止める理由がある（違反・版の不一致・承認が無い）
    2  確かめられない（成果物が分からない・必須の段を回していない・設定が読めない・会話の記録が無い）
"""
import argparse
import datetime as dt
import hashlib
import json
import os
import re
import sys
import unicodedata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _declared as dc  # noqa: E402
import _snapshot as snap  # noqa: E402
import _utf8  # noqa: E402,F401
import stage_result as sres  # noqa: E402
import stage_run as sr  # noqa: E402
from not_yet_check import COND_RX, parse_failed  # noqa: E402

CONFIG, APPROVALS = 'design/release-targets.json', 'design/release-approvals.json'
SHA = re.compile(r'[0-9a-f]{40}(?:[0-9a-f]{24})?')
#: 断り・保留・聞き返しに見える言葉。1 で止める。**ここに無くても、approves が読めない返事は 2 で止める**
REFUSAL = re.compile(r'だめ|ダメ|駄目|やめ|止め|待っ|待て|保留|いいえ|まだ|しない|しなくて|中止|却下|反対|ストップ|あとで|後で|[?？]|\b(?:no|stop|wait|not)\b', re.I)


def approves(said, operation):
    """**返事の全部が、承認の言い方だけでできているか。**知らない言葉・条件・別の話が1つでも混ざれば False（聞き直す）。

    「大丈夫です」「わかりました」「いいです」「ありがとう」は、断りや相づちにも使うので、ほかの承認の言葉と一緒のときだけ通す。
    """
    t = unicodedata.normalize('NFKC', said)
    op = re.escape(unicodedata.normalize('NFKC', operation)) + ('|公開' if '公開' in operation else '')
    please = r'(?:下さい|ください|(?:いい|良い|よい|OK|大丈夫)(?:です)?|構いません|かまいません)?(?:よ|ね)?'
    verb = rf'(?:(?:(?:{op})を?)?(?:進め|すすめ|実行し|行っ|やっ)|(?:{op})を?し|承認し)て'
    yes = (rf'{verb}{please}|(?:進める|進めます|進めましょう|(?:{op})(?:する|します|しましょう)|実行する|承認(?:する|します)?)'
           rf'|(?:(?:{op})を?)?(?:よろしく)?お願い(?:し|いたし|致し)ます|(?:はい|うん|ええ|オッケー|オーケー|OK|yes)(?:です)?(?:よ|ね)?'
           rf'|(?:{op})(?:は|も)?(?:OK|オッケー|オーケー)(?:です)?(?:よ|ね)?|(?:(?:{op})を?)?どうぞ|(?:{op})して(?:も)?(?:いい|良い|よい)です(?:よ)?'
           r'|(?:いい|よい)ですよ|良いです(?:よ|ね)?|問題(?:ない|無い|なし|無し|ありません)(?:です)?(?:ので|から)?(?:よ|ね)?')
    aside = (r'大丈夫です|いいです|わかりました|分かりました|了解(?:です|しました)?|承知しました|確認しました|ありがとう(?:ございます)?|では|それでは|じゃあ'
             r'|(?:この|その)(?:内容|まま|形)で|[それこ]れで|\((?:推奨|おすすめ|recommended)\)')
    gap = r'[\s、。,.!・]*'
    return len(t) <= 100 and bool(re.fullmatch(rf'{gap}(?:(?:{aside}){gap})*(?:{yes}){gap}(?:(?:{yes}|{aside}){gap})*', t, re.I))


class Stop(Exception):
    def __init__(self, rc, *lines):
        super().__init__(*lines)
        self.rc, self.lines = rc, list(lines)


def need(ok, message, rc=2):
    if not ok:
        raise Stop(rc, message)


# ── 設定 ─────────────────────────────────────────────────────────────

def at_commit(root, rel, commit='HEAD'):
    """commit に入っているファイルの中身。無ければ None（**手元だけの設定は使わない**）。"""
    if not snap.names(snap.git(root, 'ls-tree', '-z', '--name-only', '--full-tree', commit, '--', rel)):
        return None
    return snap.git(root, 'show', f'{commit}:{rel}').decode('utf-8', 'replace')


def declared(root):
    """この案件に、公開の対象の設定があるか（手元か、commit に）。"""
    try:
        return (Path(root) / CONFIG).exists() or at_commit(root, CONFIG) is not None
    except snap.SnapshotError:
        return False


def keys(d, must, may, where):
    need(isinstance(d, dict), f'{where} は {{…}} の形で書いてください')
    odd = [k for k in d if k not in must | may and not k.startswith('$')]
    need(not odd, f'{where} に知らない項目があります: {"、".join(odd)}')
    lost = sorted(must - set(d))
    need(not lost, f'{where} に {"・".join(lost)} がありません')


def words(v, where, empty=False):
    need(isinstance(v, list) and all(dc.filled(x) for x in v) and (v or empty) and len(set(v)) == len(v),
         f'{where} は、重なりの無い文字の並びで書いてください')
    return v


def no_twins(pairs):
    seen = dict(pairs)
    need(len(seen) == len(pairs), '同じ名前が2回書いてあります（後ろだけが効いてしまいます）: '
         + '、'.join(sorted({k for k, _ in pairs if [x for x, _ in pairs].count(k) > 1})))
    return seen


def parse(text, rel):
    try:
        return json.loads(text, object_pairs_hook=no_twins)
    except ValueError as e:
        raise Stop(2, f'{rel} を読めません（{e}）') from e
    except Stop as e:
        raise Stop(2, f'{rel}: {e.lines[0]}') from e


def load(root):
    text = at_commit(root, CONFIG)
    need(text is not None, f'{CONFIG} が commit に入っていません。公開する成果物が分かりません')
    c = parse(text, CONFIG)
    keys(c, {'targets'}, {'verify', 'allStages', 'records', 'decisions'}, CONFIG)
    need(isinstance(c['targets'], dict) and c['targets'], f'{CONFIG} の targets に、成果物が1つもありません')
    inputs, there = [], snap.names(snap.git(root, 'ls-tree', '-r', '-z', '--name-only', '--full-tree', 'HEAD'))
    for name, t in c['targets'].items():
        need(re.fullmatch(r'[\w.-]+', name) and name.strip('.'), f'成果物の名前に使えない字があります: {name}')
        keys(t, {'what', 'inputs', 'stages'}, {'environments', 'without'}, f'成果物 {name}')
        need(dc.filled(t['what']), f'成果物 {name} の what が空です')
        words(t['stages'], f'{name} の stages', empty=True)
        for p in words(t['inputs'], f'{name} の inputs'):
            need(not p.startswith('/') and '..' not in Path(p).parts, f'{name} の inputs は、リポジトリの中のパスで書いてください: {p}')
            need(p == '.' or any(snap.under_any(x, [p]) for x in there),
                 f'{name} の材料が commit にありません: {p}')
            inputs.append(p.rstrip('/'))
        need(isinstance(t.get('without', {}), dict) and all(dc.filled(v) for v in t.get('without', {}).values()), f'{name} の without には、理由が要ります')
        need(isinstance(t.get('environments', {}), dict), f'{name} の environments の形が違います')
        for env, e in t.get('environments', {}).items():
            keys(e, {'operations'}, {'where'}, f'{name} の {env}')
            need(isinstance(e['operations'], dict) and e['operations'], f'{name} の {env} に、操作（operations）が1つもありません')
            for op, o in e['operations'].items():
                at = f'{name} の {env} の {op}'
                keys(o, {'approval'}, {'ref'}, at)
                need('ref' not in o or (dc.filled(o['ref']) and o['ref'].startswith('refs/')), f'{at} の ref は refs/ から書いてください')
                a = o['approval']
                if a != 'ask':
                    need(isinstance(a, dict) and 'undecided' not in a, f'{at} の approval は "ask" か、聞かないと決めた決定の引用です')
                    wrong = dc.shape_error(a)
                    need(not wrong, f'{at} の approval: {wrong}')
    c['records'] = words(c.get('records', []), 'records', empty=True)
    for r in c['records']:
        need(r.endswith('.md') and '.' not in inputs and not snap.under_any(r, inputs),
             f'records に書けるのは、どの成果物の材料でもない .md だけです: {r}')
    return c


def pick(c, target):
    names = '・'.join(c['targets'])
    need(target, f'公開する成果物が指定されていません（--target。書けるのは {names}）')
    need(target in c['targets'], f'「{target}」という成果物は、{CONFIG} にありません（書けるのは {names}）')
    return c['targets'][target]


def pick_operation(t, target, env, op):
    envs = t.get('environments', {})
    need(env in envs, f'{target} の出し先「{env}」は、{CONFIG} にありません（書けるのは {"・".join(envs) or "無し"}）')
    ops = envs[env]['operations']
    need(op in ops, f'{target} の {env} に、操作「{op}」はありません（書けるのは {"・".join(ops)}）')
    return envs[env], ops[op]


def stages_of(root, c, target):
    """(要る段, 回さない段 {名前: 持ち主})。"""
    path = Path(root) / c.get('verify', 'design/verify.sh')
    need(path.is_file(), f'{path.name} がありません')
    steps = [n for kind, n in sres.declared_stages(path) if kind == 'step']
    steps += [n for n in words(c.get('allStages', []), 'allStages', empty=True) if n not in steps]
    # 名前に変数のある段は、実際の名前が分からない。一覧に無いまま if などで飛ばすと、要る段が抜けたことに気づけない（#251）
    loose = [n for kind, n, form in sres.variable_stages(path) if kind == 'step' and not any(form.fullmatch(s) for s in steps)]
    need(not loose, f'名前に変数のある段は、実際の名前を {CONFIG} の allStages に並べてください（呼ばれなくても気づけないため）: {"・".join(loose)}')
    need(steps, f'{path.name} から段を1つも読めません。必須の段の名前を {CONFIG} の allStages に並べてください')
    owners = {}
    for name, t in c['targets'].items():
        for s in t['stages']:
            need(s in steps, f'{name} の stages の「{s}」が、検査の段にありません（名前は完全に同じに書く。報せの段は書けない）')
            owners.setdefault(s, []).append(name)
    out = {s: '・'.join(o) for s, o in owners.items() if target not in o}
    want = [s for s in steps if s not in out]
    need(want, f'{target} に要る段が1つもありません')
    t = c['targets'][target]
    left = {f'条件{n}' for s in want for n in COND_RX.findall(s)}
    gone = {f'条件{n}' for s in out for n in COND_RX.findall(s)} - left
    bare = sorted(gone - set(t.get('without', {})))
    need(not bare, f'{target} には、関門の{"・".join(bare)}を測る段が残りません。無くてよい理由を without に書いてください')
    idle = sorted(set(t.get('without', {})) - gone)
    need(not idle, f'{target} の without の {"・".join(idle)} は、外れていないので要りません')
    return want, out


# ── 版 ──────────────────────────────────────────────────────────────

def head(root, expected=None):
    """作業ツリーの一番上で、変更が無いことを確かめて、いまの commit を返す。"""
    need(expected is None or SHA.fullmatch(expected.lower()), '期待するコミットには、短縮していない SHA を指定してください')
    top = snap.text(root, 'rev-parse', '--show-toplevel')
    need(Path(root).resolve() == Path(top).resolve(), '公開元には、git の作業ツリーの一番上を指定してください')
    state = snap.tree_state(root)
    need(state['commit'], '公開元のコミットがありません')
    dirt = list(state['uncommitted'])
    for rel, s in state['submodules'].items():
        if s['commit'] is not None and (s['commit'] != s['pin'] or snap.is_dirty(s)):
            dirt.append(f'{rel}（submodule）')
    need(not dirt, '未コミット・未追跡の変更があります。公開を止めます: ' + '、'.join(dirt[:10]) + (f' ほか {len(dirt) - 10} 件' if len(dirt) > 10 else ''), 1)
    need(expected is None or expected.lower() == state['commit'],
         f'**コミットが違います。**期待: {expected} ／ 公開元: {state["commit"]}', 1)
    return state['commit']


def changed(root, a, b, but=()):
    """2つの版で違うファイル（`but` を除く）。比べられなければ None。"""
    if a == b:
        return []
    try:
        out = snap.git(root, 'diff-tree', '-r', '-z', '--no-renames', '--name-only', a, b, '--')
    except snap.SnapshotError:
        return None
    return [p for p in snap.names(out) if p not in but]


# ── 検査の控え ──────────────────────────────────────────────────────

def record_path(root, target):
    p = Path(snap.text(root, 'rev-parse', '--git-path', f'harness-release/{target}.json'))
    return p if p.is_absolute() else Path(root) / p


def forget(root, target):
    record_path(root, target).unlink(missing_ok=True)


def write_record(root, target, start, results, failed, before=0):
    try:
        first = json.loads(Path(start).read_text(encoding='utf-8'))
        rows = [r for r in sr.read_results(results) if not r.get('preflight')]
        fails = [f for f in parse_failed(Path(failed).read_text(encoding='utf-8').splitlines()) if f[0]] if failed else []
    except (OSError, ValueError) as e:
        raise Stop(2, f'検査の結果を読めないので、控えを作れません（{e}）') from e
    need(first.get('target') == target, '始めに選んだ成果物と違います')
    if before:
        fails.append(('段より前の確かめ（ハーネスの中身など）', 1))
    try:
        moved = '' if head(root) == first['commit'] else '検査の途中でコミットが変わりました'
    except Stop as e:
        moved = '検査の途中で作業ツリーが変わりました: ' + e.lines[0]
    rec = {'schema': 1, 'target': target, 'commit': first['commit'], 'started': first['at'],
           'finished': dt.datetime.now().astimezone().isoformat(timespec='seconds'), 'moved': moved, 'failed': fails,
           'rows': [{**{k: r.get(k) for k in ('name', 'status', 'reason', 'exit_code', 'note', 'target', 'elsewhere')},
                     'why': '' if r.get('status') == 'pass' else sres.why_of(r)} for r in rows]}
    p = record_path(root, target)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(rec, ensure_ascii=False, indent=1), encoding='utf-8')


def judge(root, c, target, commit, record=None):
    """控えから判定する。`{fails, holes: {段: 理由}, lines}`。**違反・未実施・版の違いを、どれも合格にしない。**"""
    want, out = stages_of(root, c, target)
    path = Path(record) if record else record_path(root, target)
    need(path.is_file(), f'{target} の検査の控えがありません。**必須の段を回していません**: bash {c.get("verify", "design/verify.sh")} release {target}')
    try:
        rec = json.loads(path.read_text(encoding='utf-8'))
        made, rows, failed = rec['commit'], rec['rows'], rec['failed']
        by = {}
        for r in rows:
            by.setdefault(r['name'], []).append(r)
        need(isinstance(made, str) and SHA.fullmatch(made), '控えの commit が読めません')
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise Stop(2, f'検査の控えを読めません（{type(e).__name__}）') from e
    need(rec.get('target') == target, f'控えは「{rec.get("target")}」の物です。{target} の判定には使えません', 1)
    diff = changed(root, made, commit, (APPROVALS,))
    need(diff == [], f'**検査した版と、公開する版が違います。**検査: {made[:12]} ／ 公開: {commit[:12]}'
         + (f'（違うファイル: {"、".join(diff[:5])}{" ほか" if len(diff) > 5 else ""}）' if diff else ''), 1)
    need(not rec.get('moved'), f'どの版の結果とも言えません。{rec.get("moved")}', 1)
    # 自分で書いた verify.sh で、足した段を一覧に書き忘れた形。結果が合格でも、要る段かどうかが決まっていない
    lost = [s for s, got in by.items() if s not in want and s not in out and not all(r.get('note') for r in got)]
    need(not lost, f'**検査の控えに、{CONFIG} の設定に無い段があります。**要る段か決まっていないので、公開の判定をしません: '
         + '、'.join(f'{s}（{sr.STATUS_JA.get(by[s][-1].get("status"), "結果が読めない")}）' for s in lost)
         + f'。{CONFIG} の allStages に足してください（1つの成果物だけの段なら、その stages にも）。'
         + '落とさない報せの段なら、足さずに、その段を回す stage_run.py に --note を付けて回し直してください')
    fails, holes, passed = [], {}, 0
    for s in want:
        got = by.get(s, [])
        bad = [r for r in got if r.get('status') != 'pass']
        lie = [r for r in got if r.get('status') == 'pass' and r.get('exit_code') != 0]
        far = [r for r in got if r.get('target') and r['target'] != made[:12]]
        if [r for r in bad if r.get('status') not in ('not_run', 'aborted')]:
            fails.append(f'{s} — 不合格')
        elif lie:
            fails.append(f'{s} — **終了コード {lie[0].get("exit_code")} なのに「通過」と書いてあります**（控えの書き換え）')
        elif far:
            fails.append(f'{s} — 別の版（{far[0]["target"]}）の結果です')
        elif bad:
            holes[s] = f'{sr.STATUS_JA[bad[0]["status"]]}（{bad[0].get("why") or bad[0].get("reason")}）'
        elif not got:
            holes[s] = '必須の段なのに、回していません'
        elif [r for r in got if r.get('elsewhere')]:
            holes[s] = f'{sr.ELSE_JA}（{"・".join(next(r["elsewhere"] for r in got if r.get("elsewhere")))}）。担当の機体で検査してください'
        elif all(r.get('note') for r in got):
            holes[s] = '必須の段なのに、報せの段として回しています'
        else:
            passed += 1
    for name, rc in failed:
        if name in out or name in holes or any(f.startswith(name + ' — ') for f in fails):
            continue
        if rc == 2:
            holes[name] = '確かめられなかった'
        else:
            fails.append(f'{name} — 不合格（終了コード {rc}）')
    t = c['targets'][target]
    lines = [f'公開する成果物: {target}（{t["what"]}）／材料: {"・".join(t["inputs"])}',
             f'検査した版: {made}（{rec.get("finished")} に検査）', f'必須の段 {len(want)}: 通過 {passed}／不合格 {len(fails)}／確かめていない {len(holes)}']
    lines += [f'  不合格: {f}' for f in fails] + [f'  確かめていない: {s} — {w}' for s, w in holes.items()] + skipped(t, out)
    return {'fails': fails, 'holes': holes, 'want': want, 'lines': lines}


def skipped(t, out):
    return ([f'  この成果物の段ではないので見ていない: {s}（{o} の段）' for s, o in out.items()]
            + [f'  この成果物では測らない: {k}（理由: {v}）' for k, v in t.get('without', {}).items()])


# ── 承認 ─────────────────────────────────────────────────────────────

def day(v, where):
    try:
        need(isinstance(v, str) and len(v) == 10, f'{where} は 2026-12-31 の形で書いてください')
        return dt.date.fromisoformat(v)
    except ValueError as e:
        raise Stop(2, f'{where} が日付ではありません: {v}') from e


def check_entry(e, where):
    keys(e, {'target', 'environment', 'operation', 'commit', 'said', 'date'}, {'instead', 'until'}, where)
    need(all(dc.filled(e[k]) for k in ('target', 'environment', 'operation', 'commit', 'said')), f'{where} に、空の項目があります')
    need(SHA.fullmatch(e['commit']), f'{where} の commit は、短縮していない SHA で書いてください')
    day(e['date'], f'{where} の date')
    if 'until' in e:
        day(e['until'], f'{where} の until')
    need(isinstance(e.get('instead', []), list), f'{where} の instead は […] で書いてください')
    for x in e.get('instead', []):
        keys(x, {'stage', 'by', 'until'}, set(), f'{where} の instead')
        need(dc.filled(x['stage']) and dc.filled(x['by']) and len(dc.flat(x['by'])) >= 6, f'{where} の instead には、段の名前と、代わりの照合の根拠が要ります')
        day(x['until'], f'{where} の instead の until')


def approvals_in(text):
    if text is None:
        return []
    d = parse(text, APPROVALS)
    keys(d, {'approvals'}, set(), APPROVALS)
    need(isinstance(d['approvals'], list), f'{APPROVALS} の approvals は […] で書いてください')
    for i, e in enumerate(d['approvals'], 1):
        check_entry(e, f'{APPROVALS} の {i} 件目')
    return d['approvals']


def question(c, e):
    """本人に見せる文。**承認の中身が1つでも違えば、確認番号も違う。**"""
    t = c['targets'].get(e['target'], {})
    env = t.get('environments', {}).get(e['environment'], {})
    what = {k: e.get(k) for k in ('target', 'environment', 'operation', 'commit', 'until')}
    what['instead'] = [[x['stage'], x['by'], x['until']] for x in e.get('instead') or []]
    no = 'K-' + snap.digest_of(what)[:12]
    held = [f'・{s}: 代わりに「{by}」で確かめます（{u} まで）' for s, by, u in what['instead']]
    return no, '\n'.join([f'公開の確認 {no}', f'成果物: {e["target"]}（{t.get("what", "")}）', f'出し先: {e["environment"]}（{env.get("where", "")}）',
                          f'操作: {e["operation"]}', f'版: {e["commit"][:12]}', '検査が全部通ったときだけ行います' + ('。ただし次の段は、確かめられないまま進めます' if held else ''), *held,
                          f'この承認の期限: {e.get("until") or "なし"}', 'この内容で進めてよいですか。（答え方の例: 「はい」「進めてください」）'])


def bare(s):
    return re.sub(r'[\s*`>|\\#-]+', '', s)


def spoken(content):
    """本人が打った文だけ。貼り付けと、機械が足した部分は除く。"""
    parts = [content] if isinstance(content, str) else [b.get('text', '') for b in content if isinstance(b, dict) and b.get('type') == 'text']
    return re.sub(r'<(pasted_content|system-reminder)\b.*?(?:</\1\s*[^>]*>|$)', '', '\n'.join(parts), flags=re.S).strip()


def answers(no, shown, since, roots=None):
    """`shown` を見せた**すぐあと**の、本人の答え。`[(時刻, 言葉)]`（古い順）。会話の記録が無ければ None。"""
    roots = roots or [Path(os.environ.get('CLAUDE_CONFIG_DIR') or Path.home() / '.claude') / 'projects']
    files = [f for r in roots for f in sorted(Path(r).rglob('*.jsonl'))]
    if not files:
        return None
    out, key, want = {}, no.encode(), bare(shown)
    for f in files:
        try:
            if f.stat().st_mtime < since or key not in (data := f.read_bytes()):
                continue
        except OSError:
            continue
        waiting = False
        for line in data.decode('utf-8', 'replace').split('\n'):
            try:
                d = json.loads(line)
                content = (d.get('message') or {}).get('content') or []
            except (ValueError, AttributeError):
                continue
            if d.get('isSidechain') or d.get('isMeta') or d.get('isCompactSummary'):
                continue
            stamp = (d.get('timestamp') or '', d.get('uuid') or '')
            if d.get('type') == 'assistant' and isinstance(content, list):
                said = '\n'.join(b.get('text') or '' for b in content if isinstance(b, dict) and b.get('type') == 'text')
                waiting = waiting or want in bare(said)
            elif d.get('type') == 'user':
                r, origin = d.get('toolUseResult'), d.get('origin')
                if isinstance(r, dict) and isinstance(r.get('answers'), dict) and isinstance(r.get('questions'), list):
                    note = r.get('annotations') if isinstance(r.get('annotations'), dict) else {}
                    for q, a in r['answers'].items():
                        if want in bare(q):      # 選んだ答えに付いた注記も、本人の言葉として一緒に読む
                            more = note[q].get('notes') if isinstance(note.get(q), dict) else None
                            out[stamp] = '\n'.join(['、'.join(map(str, a)) if isinstance(a, list) else str(a), *([str(more)] if more else [])])
                elif isinstance(origin, dict) and origin.get('kind') == 'human':
                    if waiting:
                        out[stamp] = spoken(content)
                    waiting = False
    return [(k[0], v) for k, v in sorted(out.items())]


def reply_to(root, c, e, roots=None):
    """この承認の文への、いちばん新しい答え。(時刻, 言葉)。承認と読めなければ Stop。"""
    no, shown = question(c, e)
    try:
        since = float(snap.text(root, 'show', '-s', '--format=%ct', e['commit'])) - 3600
    except (snap.SnapshotError, ValueError):
        since = 0
    got = answers(no, shown, since, roots)
    need(got is not None, 'この機体に会話の記録が無いので、本人の承認を確かめられません（CI・ほかの機体では確かめられません）')
    need(got, f'**確認 {no} の文を見せて、本人が答えた記録が、この機体の会話にありません。**記録に書いてあるだけでは、承認と見なしません')
    when, said = got[-1]
    need(dc.filled(said), f'確認 {no} への答えに、文がありません（貼り付けや画像は、承認と読みません）')
    need(not REFUSAL.search(said), f'確認 {no} への答えは、承認と読めません（断り・保留・聞き返しに見えます）: 「{said[:80]}」', 1)
    need(approves(said, e['operation']), f'確認 {no} への答えを、承認と読めません（条件・別の話・知らない言い方が入っています）: 「{said[:80]}」')
    return when, said


def standing(root, c, o, at):
    """「聞かない」と決まっている操作なら、その理由。`ask` なら None。"""
    a = o['approval']
    if a == 'ask':
        return None
    try:
        files = c.get('decisions')
        wrong = dc.citation_error(a, dc.load_decisions(files, root))
    except dc.CannotTell as e:
        raise Stop(2, str(e)) from e
    need(not wrong, f'{at} を聞かないとした決定: {wrong}', 1)
    return dc.say_why(a)


def find(root, c, entries, commit, target, env, op):
    """この候補・出し先・操作への承認（新しい順）と、近いが使えない承認の説明。"""
    hit, near = [], []
    for e in reversed(entries):
        if e['target'] != target:
            continue
        diff = changed(root, e['commit'], commit, (APPROVALS, *c['records']))
        place = (e['environment'], e['operation']) == (env, op)
        if place and diff == []:
            hit.append(e)
        elif place:
            mine = [p for p in diff or [] if snap.under_any(p, [i.rstrip('/') for i in c['targets'][target]['inputs']])]
            near.append(f'  別の版 {e["commit"][:12]} への承認（{e["date"]}）は使いません（'
                        + ('その版がこの機体にありません' if diff is None else f'違うファイル {len(diff)} 件・うち成果物の材料 {len(mine)} 件: {"、".join((mine or diff)[:5])}') + '）')
        elif diff == []:
            near.append(f'  この版への承認ですが、別の{"操作" if e["environment"] == env else "出し先"}（{e["environment"]} の {e["operation"]}・{e["date"]}）の物なので使いません')
    return hit, near


def approval(root, c, commit, target, env, op, holes, today=None, roots=None):
    """承認を確かめて、出す行を返す。`holes` は確かめていない段。補えなければ Stop。"""
    today = today or dt.date.today()
    t = pick(c, target)
    _, o = pick_operation(t, target, env, op)
    at = f'{target} の {env} の {op}'
    why = standing(root, c, o, at)
    if why and not holes:
        return [f'承認: 版ごとには聞かないと決まっています。{why}']
    entries = approvals_in(at_commit(root, APPROVALS))
    hit, near = find(root, c, entries, commit, target, env, op)
    if not hit:
        raise Stop(2 if holes and why else 1, f'**{at} を、この版（{commit[:12]}）で行う承認がありません。この操作だけを止めます。**', *near,
                   f'  聞く文を出すには: release_check.py ask --target {target} --env {env} --operation {op}')
    e = hit[0]
    need('until' not in e or day(e['until'], 'until') >= today, f'{at} の承認は、{e.get("until")} で期限が切れています', 1)
    for x in e.get('instead', []):
        need(x['stage'] not in holes or day(x['until'], 'until') >= today, f'「{x["stage"]}」の代わりの照合は、{x["until"]} で期限が切れています', 1)
    when, said = reply_to(root, c, e, roots)
    need(bare(e['said']) and bare(e['said']) in bare(said), f'承認の記録の言葉「{e["said"]}」が、本人の答え「{said[:80]}」にありません', 1)
    lines = [f'承認: {at}・版 {e["commit"][:12]}（{when[:10]} 本人「{said[:200]}」）']
    cover = {x['stage']: x for x in e.get('instead', [])}
    left = [s for s in holes if s not in cover]
    need(not left, '確かめていない段に、承認された代わりの照合がありません: ' + '、'.join(left))
    lines += [f'  **確かめていないまま公開する段**: {s}（合格ではありません。承認された代わりの照合: {cover[s]["by"]}・{cover[s]["until"]} まで）' for s in holes]
    lines += [f'  要らなくなった代わりの照合: {s}（いまは確かめて結果が出ています）' for s in cover if s not in holes]
    twins = [x for x in hit[1:] if question(c, x)[0] == question(c, e)[0]]
    if twins:
        lines.append(f'  **同じ内容の承認が {len(twins) + 1} 件あります**。承認済みの物を聞き直しています')
    return lines


def decide(root, target, env, op, expected=None, record=None, today=None, roots=None):
    """検査と承認の両方。(終了コード, 行)。**止める理由は、1つで止めずに全部出す。**"""
    c = load(root)
    pick_operation(pick(c, target), target, env, op)
    commit = head(root, expected)
    lines, codes, holes = [f'公開する版: {commit}（作業ツリーに変更なし）'], [], {}
    try:
        j = judge(root, c, target, commit, record)
        lines += j['lines']
        holes = j['holes']
        codes += [1] if j['fails'] else []
    except Stop as e:
        lines += e.lines
        codes.append(e.rc)
    try:
        lines += approval(root, c, commit, target, env, op, holes, today, roots)
    except Stop as e:
        lines += e.lines
        codes.append(e.rc)
    rc = 1 if 1 in codes else max(codes, default=0)
    return rc, lines + [f'**{target} を {env} に「{op}」してよい状態です。**' if rc == 0 else f'**{target} の「{op}」を止めます。**']


# ── 本人に聞く ──────────────────────────────────────────────────────

def draft(c, a, commit):
    instead = []
    for x in a.instead:
        p = x.rsplit('=', 2)
        need(len(p) == 3, "--instead は '段の名前=根拠=2027-01-31' の形で書いてください")
        instead.append(dict(zip(('stage', 'by', 'until'), p)))
    e = {'target': a.target, 'environment': a.env, 'operation': a.operation, 'commit': commit,
         **({'instead': instead} if instead else {}), **({'until': a.until} if a.until else {}), 'said': '-', 'date': dt.date.today().isoformat()}
    check_entry(e, '承認')
    return e


def prepare(root, a, roots=None):
    """(設定, 承認の下書き, 技術の残り)。もう済んでいる・聞かなくてよいなら Stop(0)。"""
    c = load(root)
    _, o = pick_operation(pick(c, a.target), a.target, a.env, a.operation)
    commit = head(root)
    want, _ = stages_of(root, c, a.target)
    e = draft(c, a, commit)
    todo, holes = [], None
    try:
        j = judge(root, c, a.target, commit)
        todo, holes = [f'  不合格: {f}' for f in j['fails']], j['holes']
        cover = [x['stage'] for x in e.get('instead', [])]
        todo += [f'  確かめていない: {s} — {w}' for s, w in holes.items() if s not in cover]
        off = [s for s in cover if s not in holes]
        need(not off, '代わりの照合を書けるのは、確かめていない段だけです（違反や、合格した段には書けません）: ' + '、'.join(off))
    except Stop as x:
        need(not a.instead, x.lines[0], x.rc)
        todo = ['  ' + x.lines[0]]
    try:
        lines = approval(root, c, commit, a.target, a.env, a.operation, holes or {}, roots=roots)
    except Stop:
        lines = None
    if lines:
        raise Stop(0, '**もう承認されています。聞き直さないでください。**', *lines, *(['残っているのは技術の作業です（本人に聞くことではありません）:', *todo] if todo else []))
    return c, e, todo


def ask(root, a, roots=None):
    c, e, todo = prepare(root, a, roots)
    head_lines = ['技術の残り（**本人に聞かずに直す**）:', *todo, ''] if todo else []
    try:
        when, said = reply_to(root, c, e, roots)
    except Stop as x:
        when = None
        if 'への答え' in x.lines[0]:
            head_lines += [f'**{x.lines[0]}**', '先に、この答えで言われたことに応えてください。承認が要るときは、下の文をもう一度見せます', '']
    if when:
        return 0, [*head_lines, f'**もう答えが届いています（{when[:10]}「{said[:80]}」）。聞き直さずに、approve で記録してください。**']
    return 1, [*head_lines, '本人に聞くこと（下の文を、**そのまま**見せる）:', '', question(c, e)[1]]


def approve(root, a, roots=None):
    """本人の答えを会話の記録から取り出して、承認の記録に足す。**言葉は引数で受け取らない。**"""
    c, e, _ = prepare(root, a, roots)
    when, said = reply_to(root, c, e, roots)
    e.update(said=said[:200], date=dt.datetime.fromisoformat(when.replace('Z', '+00:00')).astimezone().date().isoformat())
    p = Path(root) / APPROVALS
    rows = approvals_in(p.read_text(encoding='utf-8') if p.is_file() else None)
    p.write_text(json.dumps({'approvals': [*rows, e]}, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    return 0, [f'{APPROVALS} に書きました（「{said[:80]}」）。このファイルだけを commit してください。版は変わったと数えません']


# ── push の先から成果物を決める ─────────────────────────────────────

def pushed(root, refs):
    """押す先に当たる `(成果物, 出し先, 操作)`。当たらなければ空（呼ぶ側は、今までどおり全部を検査する）。"""
    c = load(root)
    rows = [x.split() for x in refs.splitlines() if x.strip()]
    need(all(len(x) == 4 for x in rows), 'push の一覧を読めません')
    out = []
    for name, t in c['targets'].items():
        for env, e in t.get('environments', {}).items():
            for op, o in e['operations'].items():
                for _, sha, ref, _ in rows:
                    if o.get('ref') == ref:
                        need(set(sha) != {'0'}, f'{name} を公開している {ref} を消そうとしています', 1)
                        need(sha == snap.text(root, 'rev-parse', 'HEAD'), f'{ref} に押す版（{sha[:12]}）が、いま検査できる版と違います', 1)
                        out.append((name, env, op))
    for name in {x[0] for x in out}:
        forget(root, name)              # 前の控えで通さない
    return out


def others(root, refs):
    """押す物のうち、公開の先ではない行（#251）。**公開の判定は成果物の段しか回さない**ので、残りは呼ぶ側が全部の検査で見る。削除は送る中身が無い。"""
    refs_out = {o.get('ref') for t in load(root)['targets'].values() for e in t.get('environments', {}).values() for o in e['operations'].values()}
    rows = [x.split() for x in refs.splitlines() if x.strip()]
    need(all(len(x) == 4 for x in rows), 'push の一覧を読めません')
    return [' '.join(x) for x in rows if x[2] not in refs_out and set(x[1]) != {'0'}]


def plan(root, target, start, skip):
    """検査を始める。前の控えを消し、回さない段を書き出す。"""
    c = load(root)
    t = pick(c, target)
    forget(root, target)
    commit = head(root)
    want, out = stages_of(root, c, target)
    Path(start).write_text(json.dumps({'target': target, 'commit': commit, 'at': dt.datetime.now().astimezone().isoformat(timespec='seconds')}), encoding='utf-8')
    if skip:
        Path(skip).write_text(''.join(s + '\n' for s in out), encoding='utf-8')
    return [f'公開する成果物: {target}（{t["what"]}）／材料: {"・".join(t["inputs"])}', f'版: {commit}', f'必須の段 {len(want)}。これ以外は、公開の判定に使いません', *skipped(t, out)]


def main(argv=None, roots=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('command', nargs='?', choices=['plan', 'record', 'judge', 'ask', 'approve', 'push'])
    ap.add_argument('--root', type=Path, default=Path('.'))
    for k in ('--target', '--env', '--operation', '--expected-commit', '--until', '--start', '--skip-file', '--results', '--failed', '--record'):
        ap.add_argument(k)
    ap.add_argument('--instead', action='append', default=[])
    ap.add_argument('--before', type=int, default=0)
    ap.add_argument('--rest', action='store_true', help='push で、公開の先ではない行だけを出す')
    ap.add_argument('--self-test', action='store_true')
    a = ap.parse_args(argv)
    if a.self_test:
        return self_test()
    rc = 0
    try:
        need(a.command, 'plan・record・judge・ask・approve・push のどれかが要ります')
        if a.command == 'push':
            lines = others(a.root, sys.stdin.read()) if a.rest else ['\t'.join(x) for x in pushed(a.root, sys.stdin.read())]
        elif a.command == 'plan':
            need(a.start, '--start が要ります')
            lines = plan(a.root, a.target, a.start, a.skip_file)
        elif a.command in ('record', 'judge'):
            c = load(a.root)
            pick(c, a.target)
            if a.command == 'record':
                need(a.start and a.results, '--start と --results が要ります')
                write_record(a.root, a.target, a.start, a.results, a.failed, a.before)
            j = judge(a.root, c, a.target, head(a.root, a.expected_commit), a.record)
            rc = 1 if j['fails'] else 2 if j['holes'] else 0
            lines = j['lines'] + [f'**{a.target} の検査は' + ('全部通っています。**' if rc == 0 else '通っていません。**') + '（本人の承認は、ここでは見ていません）']
        else:
            rc, lines = {'ask': ask, 'approve': approve}[a.command](a.root, a, roots)
    except Stop as e:
        rc, lines = e.rc, e.lines
    except snap.SnapshotError as e:
        rc, lines = 2, [f'git の状態を確かめられません: {e}']
    print('\n'.join(lines), file=sys.stderr if rc and a.command == 'push' else sys.stdout)
    return rc


def self_test():
    import contextlib
    import io
    import tempfile
    from _gitenv import isolate
    isolate()                    # 作る一時のリポジトリを、外のリポジトリに向けない
    bad = []
    today = dt.date.today()
    far, old = (today + dt.timedelta(30)).isoformat(), (today - dt.timedelta(1)).isoformat()

    def ck(ok, message):
        if not ok:
            bad.append(message)

    with tempfile.TemporaryDirectory() as td:
        base = Path(td)
        root, log = base / 'case', base / 'log'
        (root / 'design').mkdir(parents=True)
        log.mkdir()

        def git(*args):
            return snap.text(root, '-c', 'user.name=Test', '-c', 'user.email=test' + '@' + 'example.invalid', '-c', 'commit.gpgsign=false', *args)

        def put(rel, body):
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_text(body if isinstance(body, str) else json.dumps(body, ensure_ascii=False), encoding='utf-8')

        def save(**files):
            for rel, body in files.items():
                put(rel, body)
            git('add', '-A')
            git('commit', '-qm', 'x', '--allow-empty')
            return git('rev-parse', 'HEAD')

        git('init', '-q', '-b', 'main')
        ask_op = {'operations': {'公開': {'approval': 'ask', 'ref': 'refs/heads/main'}, 'データの切り替え': {'approval': 'ask'}}}
        conf = {'targets': {
            'app': {'what': 'いまの版', 'inputs': ['web', 'data'], 'stages': ['組み立て'], 'environments': {'production': ask_op, 'preview': ask_op}},
            'old': {'what': '旧版', 'inputs': ['index.html', 'data'], 'stages': ['旧版の表示'], 'environments': {
                'production': {'operations': {'公開': {'approval': {'why': '毎回は聞かない', 'decision': {'id': '7', 'says': '旧版の公開は確認しない'}}}}}}}},
            'records': ['LOG.md'], 'decisions': ['DECISIONS.md']}
        verify = 'step "禁止（条件1）" x\nstep "鮮度（条件4）" x\nstep "組み立て" x\nstep "旧版の表示" x\nnote "参考" x\n'
        first = save(**{CONFIG: conf, 'design/verify.sh': verify, 'web/a': '1', 'data/d': '1', 'index.html': '1', 'LOG.md': '1',
                        'DECISIONS.md': '## 7\n\n旧版の公開は確認しないで行う。\n'})
        ALL = ('禁止（条件1）', '鮮度（条件4）', '組み立て', '旧版の表示')

        def row(name, status='pass', code=None, **more):
            return {'name': name, 'status': status, 'reason': 'stage_said', **more, 'exit_code': {'pass': 0, 'fail': 1}.get(status, 2) if code is None else code}

        def ran(target, rows, failed='', before=0, during=lambda: None):
            """検査を1回回したことにする。"""
            plan(root, target, base / 'start', base / 'skip')
            during()
            (base / 'rows').write_text(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in rows), encoding='utf-8')
            (base / 'failed').write_text(failed, encoding='utf-8')
            write_record(root, target, base / 'start', base / 'rows', base / 'failed', before)

        def cli(*args, stdin=''):
            buf, was = io.StringIO(), sys.stdin
            sys.stdin = io.StringIO(stdin)
            try:
                with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
                    rc = main([*args, '--root', str(root)], roots=[log])
            finally:
                sys.stdin = was
            return rc, buf.getvalue()

        def go(rc, *words, target='app', env='production', op='公開', why='', **more):
            try:
                got, lines = decide(root, target, env, op, roots=[log], **more)
            except Stop as e:
                got, lines = e.rc, e.lines
            text = '\n'.join(lines)
            ck(got == rc and all(w in text for w in words), f'{why or words}: 期待 {rc}・実際 {got}\n{text}')
            return text

        def judged(rc, *words, target='app', why='', args=()):
            got, text = cli('judge', '--target', target, *args)
            ck(got == rc and all(w in text for w in words), f'{why or words}: 期待 {rc}・実際 {got}\n{text}')
            return text

        OK = [row(s) for s in ALL if s != '旧版の表示']
        OLD = [row(s) for s in ALL if s != '組み立て']

        # ── #194: 選んだ成果物の段だけで決まる ──
        judged(2, '必須の段を回していません')
        ran('app', OK)
        judged(0, '通過 3', '見ていない: 旧版の表示（old の段）', '本人の承認は、ここでは見ていません', args=('--expected-commit', first))
        ck((base / 'skip').read_text(encoding='utf-8') == '旧版の表示\n', '回さない段が違う')
        judged(2, '検査の控えがありません', target='old', why='app の検査で、旧版まで通した')
        ran('old', [*OLD[:-1], row('旧版の表示', 'fail')], '旧版の表示\t1\n')
        judged(1, '不合格: 旧版の表示', target='old', why='旧版を選んだのに、旧版の不合格で止まらない')
        judged(0, why='旧版の不合格で、いまの版が止まった')
        ran('old', OLD)
        judged(0, '見ていない: 組み立て（app の段）', target='old')
        go(0, '版ごとには聞かないと決まっています', target='old')
        # 対象が分からない
        judged(2, 'という成果物は', target='nai')
        for args in (('judge',), ('ask', '--target', 'app', '--env', 'nai', '--operation', '公開'), ('ask', '--target', 'app', '--env', 'preview', '--operation', 'nai'), ()):
            ck(cli(*args)[0] == 2, f'分からない対象を 2 にしない: {args}')
        # 必須の段の抜け・中断・違反・書き換え
        for rows, failed, rc, word in (
                (OK[:2], '', 2, '組み立て — 必須の段なのに、回していません'), ([], '', 2, '確かめていない 3'),
                ([*OK[:2], row('組み立て', 'aborted', reason='timeout', timeout=600)], '組み立て\t2\n', 2, '組み立て — 中断（600 秒で終わらず止めました'),
                ([*OK[:2], row('組み立て', 'fail'), row('組み立て')], '', 1, '不合格: 組み立て'), ([*OK[:2], row('組み立て', 'not_run'), row('組み立て')], '', 2, '組み立て — 未実施'),
                ([*OK[:2], row('組み立て', code=2)], '', 1, '控えの書き換え'), ([*OK[:2], row('組み立て', note=True)], '', 2, '報せの段として'),
                ([*OK[:2], row('組み立て', target='0' * 12)], '', 1, '別の版'), (OK, '段が有効になっていません\t1\n', 1, '段が有効になっていません'),
                (OK, '読めない段\t2\n', 2, '読めない段'), (OK, '組み立て\t1\n', 1, '不合格: 組み立て')):
            ran('app', rows, failed)
            judged(rc, word)
        ran('app', OK, before=1)
        judged(1, '段より前の確かめ')
        ran('app', OK, during=lambda: put('web/a', '途中で変えた'))
        put('web/a', '1')
        judged(1, '検査の途中で作業ツリーが変わりました')
        # 始めた時点で、前の控えは消える
        ran('app', OK)
        plan(root, 'app', base / 'start', None)
        judged(2, '必須の段を回していません', why='途中で止まった検査が、前の控えで通った')
        # 版の不一致・手元の変更
        ran('app', OK)
        judged(1, 'コミットが違います', args=('--expected-commit', '0' * 40))
        judged(2, '短縮していない', args=('--expected-commit', first[:12]))
        put('web/b', '1')
        judged(1, '未コミット・未追跡', 'web/b')
        second = save(**{'web/a': '2'})
        judged(1, '検査した版と、公開する版が違います', 'web/a')
        kept = record_path(root, 'app').read_text(encoding='utf-8')
        ran('app', OK)
        other = base / 'other.json'
        other.write_text(kept, encoding='utf-8')
        judged(1, '検査した版と、公開する版が違います', args=('--record', str(other)))
        other.write_text(record_path(root, 'app').read_text(encoding='utf-8').replace('"target": "app"', '"target": "old"', 1), encoding='utf-8')
        judged(1, '控えは「old」の物', args=('--record', str(other)))
        other.write_text('{', encoding='utf-8')
        judged(2, '控えを読めません', args=('--record', str(other)))

        # ── push の先 ──
        sha = git('rev-parse', 'HEAD')
        rc, text = cli('push', stdin=f'refs/heads/x {sha} refs/heads/x {"0" * 40}\n')
        ck((rc, text.strip()) == (0, ''), f'公開の先でない push を、公開と読んだ: {text}')
        judged(0, why='公開でない push で、控えを消した')
        rc, text = cli('push', stdin=f'refs/heads/x {sha} refs/heads/x {sha}\nrefs/heads/x {sha} refs/heads/main {sha}\n')
        ck(rc == 0 and 'app\tproduction\t公開' in text and 'old' not in text, f'押す先から成果物を決めていない: {rc} {text}')
        judged(2, '必須の段を回していません', why='push の前に、前の控えを消していない')
        ck(cli('push', stdin=f'x {first} refs/heads/main {sha}\n')[0] == 1 and cli('push', stdin=f'x {"0" * 40} refs/heads/main {sha}\n')[0] == 1, '別の版・公開先の削除の push を通した')
        rows = f'refs/heads/x {sha} refs/heads/x {sha}\nrefs/heads/x {sha} refs/heads/main {sha}\n(delete) {"0" * 40} refs/heads/y {sha}\n'
        rc, text = cli('push', '--rest', stdin=rows)
        ck((rc, text.strip()) == (0, f'refs/heads/x {sha} refs/heads/x {sha}'), f'公開の先と一緒に押す、ほかの枝の選び方が違う: {text}')
        ck(cli('push', stdin='x\n')[0] == 2, '読めない push の一覧を通した')

        # ── #211: 承認は、承認した候補・出し先・操作だけに効く ──
        n = iter(range(1, 10 ** 6))

        def talk(*items, name='a.jsonl'):
            """会話の記録に足す。('AI', 文)・('本人', 文)・('選択', 質問, 答え)・そのほかは種類ごと。"""
            with open(log / name, 'a', encoding='utf-8') as f:
                for kind, text, *more in items:
                    i = next(n)
                    d = {'uuid': f'{i:06}', 'timestamp': f'{today}T00:{i // 60 % 60:02}:{i % 60:02}.000Z', 'type': 'assistant' if kind == 'AI' else 'user',
                         'message': {'content': [{'type': 'text', 'text': text}] if kind == 'AI' else text}}
                    if kind == '本人':
                        d['origin'] = {'kind': 'human'}
                    elif kind == '別のセッション':
                        d['origin'] = {'kind': 'peer'}
                    elif kind == '選択':
                        d['toolUseResult'] = {'questions': [{'question': text}], 'answers': {text: more[0]}, **({'annotations': {text: {'notes': more[1]}}} if more[1:] else {})}
                    elif kind == '道具の戻り':
                        d['toolUseResult'] = {'stdout': text}
                    elif kind == '差し込み':
                        d.update(origin={'kind': 'human'}, isMeta=True)
                    elif kind == '要約':
                        d.update(origin={'kind': 'human'}, isCompactSummary=True)
                    f.write(json.dumps(d, ensure_ascii=False) + '\n')

        def opts(target='app', env='production', op='公開', instead=(), until=None):
            return ['--target', target, '--env', env, '--operation', op, *[x for i in instead for x in ('--instead', i)], *(['--until', until] if until else [])]

        def shown(**kw):
            rc, text = cli('ask', *opts(**kw))
            ck(rc == 1 and '公開の確認 K-' in text, f'聞く文を出さない: {rc}\n{text}')
            return text[text.find('公開の確認 K-'):]

        def fresh(**kw):
            """承認の記録も会話も無い、検査だけ通った新しい候補を作る。"""
            for f in log.glob('*.jsonl'):
                f.unlink()
            put('web/a', f'{next(n)}')
            (root / APPROVALS).unlink(missing_ok=True)
            save()
            ran('app', kw.get('rows', OK), kw.get('failed', ''))

        def agree(answer='はい、進めてください', **kw):
            talk(('AI', '**確認です**\n\n> ' + shown(**kw).replace('\n', '\n> ')), ('本人', answer))
            rc, text = cli('approve', *opts(**kw))
            ck(rc == 0, f'本人の答えを記録できない: {text}')
            return save()

        fresh()
        go(1, 'この版', '承認がありません', 'ask --target app')
        agree()
        go(0, 'はい、進めてください', '「公開」してよい状態です')
        rc, text = cli('ask', *opts())
        ck(rc == 0 and '聞き直さないでください' in text and '公開の確認 K-' not in text, f'承認済みの物を聞き直す: {text}')
        go(1, 'この版への承認ですが、別の出し先', env='preview')
        go(1, 'この版への承認ですが、別の操作', op='データの切り替え')
        save(**{'LOG.md': '2'})
        ran('app', OK)
        go(0, why='記録だけの変更で、聞き直しになった')
        save(**{'web/a': '別の候補'})
        ran('app', OK)
        go(1, '別の版', 'への承認', '使いません', 'うち成果物の材料 1 件: web/a')
        save(**{'README': '材料の外'})
        ran('app', OK)
        go(1, '承認がありません', why='材料の外の変更を、同じ版と読んだ')
        # 記録の commit だけを、いまの版に書き換えても通らない
        d = json.loads((root / APPROVALS).read_text(encoding='utf-8'))
        d['approvals'][0]['commit'] = git('rev-parse', 'HEAD')
        save(**{APPROVALS: d})
        ran('app', OK)
        go(2, '記録に書いてあるだけでは', why='AI が書いただけの承認が通った')

        # 本人の発言と読む物・読まない物
        def reply(rc, *talks, word='', said='はい'):
            fresh()
            text = shown()
            talk(*[(k, text if t is None else t, *more) for k, t, *more in talks])
            save(**{APPROVALS: {'approvals': [{'target': 'app', 'environment': 'production', 'operation': '公開', 'commit': git('rev-parse', 'HEAD'), 'said': said, 'date': str(today)}]}})
            go(rc, word, why=f'{talks}')
        reply(0, ('AI', None), ('道具の戻り', '途中'), ('AI', 'つなぎの文'), ('本人', 'はい'))
        reply(0, ('選択', None, 'はい'))
        reply(0, ('AI', None), ('本人', 'だめです'), ('AI', None), ('本人', 'はい'))
        reply(0, ('AI', None), ('本人', '<system-reminder>まだ</system-reminder>はい'))
        reply(1, ('AI', None), ('本人', 'はい'), ('AI', None), ('本人', 'やっぱりやめます'), word='断り・保留')
        for no in ('だめです', 'まだ公開しないで', 'これは何ですか？', 'あとで見ます', 'No'):
            reply(1, ('AI', None), ('本人', no), word='承認と読めません', said=no)
        reply(1, ('選択', None, 'いいえ'), word='承認と読めません')
        # 承認でない返事（監査の表の全部と、条件つき・注記）。道具のほうから「記録して」と勧めない
        for no in ('違います', 'いや、違う', 'やらないで', 'キャンセル', '取り消し', 'いらない', '明日の朝にしましょう', '公開は明日で', 'ちょっと考えます', 'うーん', 'わかりません',
                   'その前に、ボタンの色を青に直してください', '先にデータを見せて', 'やり直して', 'どういう意味ですか', '説明して', 'ありがとう。ところで別の件はどうなった',
                   'preview のほうだけお願いします', 'これは旧版のほうです', 'はい、でも先に色を直して', 'はい。ただし明日の朝に', '公開していい時間を確認して', '問題ないか見て進めて',
                   'データの切り替えをお願いします', '大丈夫です', 'いいです', 'わかりました', 'ありがとうございます', '進めていいですか', 'OKではない', '。', '公開はいいです', '公開OKですか', '公開OKになったら教えて', 'どうぞ先に色を直して', 'どうして'):
            fresh()
            talk(('AI', shown()), ('本人', no))
            rc, text = cli('ask', *opts())
            ck(rc == 1 and 'もう答えが' not in text and 'への答え' in text and '先に、この答えで言われたことに応えて' in text and '公開の確認 K-' in text, f'承認でない返事「{no}」で、記録を勧めた: {rc} {text}')
            ck(cli('approve', *opts())[0] in (1, 2) and not (root / APPROVALS).exists(), f'承認でない返事「{no}」を記録した')
            ck(not approves(no, '公開'), f'「{no}」を承認と読んだ')
        for a in ('先に色を直す', '別の日にする'):
            reply(2, ('選択', None, a), word='承認と読めません', said=a)
        reply(2, ('選択', None, 'はい', '色を直してから'), word='色を直してから')
        reply(0, ('選択', None, 'はい', 'お願いします'))
        for ok in ('はい', 'OK', 'ＯＫです！', '進めてください', 'お願いします', '公開して', '公開してください', '問題ないので進めて', 'はい、お願いします。', 'はい進めてください', 'この内容で進めてください',
                   'それでお願いします', '大丈夫です、進めてください', '公開する (推奨)', '良いです', 'いいですよ', 'わかりました。公開をお願いします', 'ありがとうございます。進めてOKです', '問題ありません', '公開OKです', '公開はOKです', 'どうぞ', '公開どうぞ', 'はい、どうぞ', '公開してもいいです', 'どうぞよろしくお願いします'):
            ck(approves(ok, '公開') and not REFUSAL.search(ok), f'承認の返事「{ok}」を読めない')
        ck(approves('データの切り替えをお願いします', 'データの切り替え') and not approves('公開して', 'データの切り替え'), '別の操作の名前を、この操作への承認と読んだ')
        reply(1, ('AI', None), ('本人', '進めて'), word='本人の答え「進めて」にありません')
        reply(2, ('AI', None), ('本人', 'テストの話です'), ('本人', 'はい'), word='「テストの話です」')
        for talks in ([('AI', None)], [('本人', 'はい')], [('本人', 'はい'), ('AI', None)], [('AI', None), ('別のセッション', 'はい')], [('AI', None), ('差し込み', 'はい')],
                      [('AI', None), ('要約', 'はい')], [('AI', None), ('道具の戻り', 'はい')], [('本人', None), ('本人', 'はい')], [('道具の戻り', None), ('本人', 'はい')],
                      [('AI', '公開してよいですか'), ('本人', 'はい')], [('選択', '公開してよいですか', 'はい')]):
            reply(2, *talks, word='本人が答えた記録が')
        reply(2, ('AI', None), ('本人', '<pasted_content id="1">はい</pasted_content id="1">'), word='文がありません')
        fresh()
        part = shown().split('\n')
        talk(('AI', '\n'.join(part[:3])), ('本人', 'はい'))
        ck('もう答えが' not in cli('ask', *opts())[1], '文の一部だけを見せた答えを、承認と読んだ')
        talk(('AI', '\n'.join(part)), ('本人', 'はい'))
        rc, text = cli('ask', *opts())
        ck(rc == 0 and 'もう答えが届いています' in text, f'答えが届いているのに、聞き直す: {text}')
        for f in log.glob('*.jsonl'):
            f.unlink()
        save(**{APPROVALS: {'approvals': [{'target': 'app', 'environment': 'production', 'operation': '公開', 'commit': git('rev-parse', 'HEAD'), 'said': 'はい', 'date': str(today)}]}})
        go(2, '会話の記録が無い')

        # 期限と、同じ内容の聞き直し
        fresh()
        agree(until=far)
        go(0)
        go(1, '期限が切れています', today=today + dt.timedelta(31))
        d = json.loads((root / APPROVALS).read_text(encoding='utf-8'))
        save(**{APPROVALS: {'approvals': d['approvals'] * 2}})
        go(0, '同じ内容の承認が 2 件')

        # 担当でない機体で飛ばした段は、終了コード 0 でも通過に数えない
        fresh(rows=[OK[0], {**OK[1], 'elsewhere': ['design/ の担当は Mac mini']}, OK[2]])
        agree()
        go(2, f'{OK[1]["name"]} — この機体では見ていません', why='担当でない機体で飛ばした段を、通過に数えた')

        # 代わりの照合。確かめていない段だけを補い、合格とは言わない
        hole = [OK[0], row('鮮度（条件4）', 'not_run', reason='self_reported', reports=['鍵が無い']), OK[2]]
        fresh(rows=hole, failed='鮮度（条件4）\t2\n')
        put('design/stages.json', {'まだ測れない': {'鮮度（条件4）': {'why': '宣言', 'reviewBy': far}}})
        save()
        ran('app', hole)
        text = shown()
        rc, whole = cli('ask', *opts())
        ck('本人に聞かずに直す' in whole.split('公開の確認')[0] and '鮮度（条件4） — 未実施（鍵が無い）' in whole, f'技術の残りを、聞くことと分けていない: {whole}')
        agree()
        go(2, '鮮度（条件4） — 未実施', '承認された代わりの照合がありません', why='「まだ測れない」の宣言だけで通した')
        judged(2, '確かめていない 1')
        way = f'鮮度（条件4）=前の日に全部の画面を手で照合した=%s'
        fresh(rows=hole)
        text = shown(instead=[way % far])
        ck('前の日に全部の画面を手で照合した' in text and far in text, '代わりの照合を、聞く文に出していない')
        agree(instead=[way % far])
        text = go(0, '確かめていないまま公開する段', '合格ではありません', '確かめていない 1')
        ck('通過 2' in text, '補った段を通過に数えた')
        ck(cli('ask', *opts(instead=[way % far]))[0] == 0, '承認済みの物を聞き直す')
        go(1, '代わりの照合は', '期限が切れています', today=today + dt.timedelta(31))
        ran('app', OK)
        go(0, '要らなくなった代わりの照合')
        ran('app', [OK[0], row('鮮度（条件4）', 'fail'), OK[2]])
        go(1, '不合格: 鮮度（条件4）', why='違反を、代わりの照合で通した')
        fresh()
        for i in (way % far, 'x', f'鮮度（条件4）=短い={far}', '鮮度（条件4）=前の日に全部の画面を手で照合した=あした'):
            rc, text = cli('ask', *opts(instead=[i]))
            ck(rc == 2, f'合格した段・書き方の違う代わりの照合を受けた: {i}\n{text}')

        # 書き方の誤り
        good = {'target': 'app', 'environment': 'production', 'operation': '公開', 'commit': second, 'said': 'はい', 'date': str(today)}
        for wrong in ({'result': 'pass'}, {'commit': second[:12]}, {'said': ''}, {'date': 'きょう'}, {'until': '2026-13-01'}, {'instead': [{'stage': '鮮度（条件4）', 'by': '前の日に全部を手で照合した'}]}, {'instead': 'x'}):
            save(**{APPROVALS: {'approvals': [{**good, **wrong}]}})
            ran('app', OK)
            go(2, APPROVALS, why=f'承認の書き方の誤りを通した: {wrong}')
        (root / APPROVALS).unlink()

        def broken(change, word):
            c = json.loads(json.dumps(conf))
            change(c)
            save(**{CONFIG: c})
            judged(2, word, why=f'設定の誤りを 2 にしない: {word}')
        app = lambda c: c['targets']['app']                                   # noqa: E731
        op = lambda c: app(c)['environments']['production']['operations']['公開']   # noqa: E731
        for change, word in (
                (lambda c: c.update(targets={}), '1つもありません'), (lambda c: c.update(x=1), '知らない項目'), (lambda c: app(c).pop('inputs'), 'inputs がありません'),
                (lambda c: app(c).update(inputs=[]), 'inputs は'), (lambda c: app(c).update(inputs=['nai']), '材料が commit にありません'), (lambda c: app(c).update(inputs=['../x']), 'リポジトリの中'),
                (lambda c: app(c).update(stages=['組立て']), '検査の段にありません'), (lambda c: app(c).update(stages=['参考']), '検査の段にありません'), (lambda c: app(c).update(what=' '), 'what が空'),
                (lambda c: c['targets']['old']['stages'].append('鮮度（条件4）'), '条件4を測る段が残りません'), (lambda c: app(c).update(without={'条件4': '理由'}), '外れていないので要りません'),
                (lambda c: app(c).update(without={'条件4': ''}), '理由が要ります'), (lambda c: c['targets']['old'].update(stages=list(ALL)) or app(c).update(stages=[]), '要る段が1つもありません'),
                (lambda c: c.update(records=['web/a.md']), 'records に'), (lambda c: c.update(records=['design/verify.sh']), 'records に'), (lambda c: op(c).update(approval='いらない'), 'approval は'),
                (lambda c: op(c).update(approval={'why': 'いらない'}), '決定の引用'), (lambda c: op(c).update(approval={'why': 'x', 'undecided': '本人待ち'}), 'approval は'), (lambda c: op(c).update(ref='main'), 'refs/'),
                (lambda c: app(c)['environments']['production'].update(operations={}), '操作（operations）が1つも'), (lambda c: c['targets'].update({'../x': app(c)}), '使えない字'),
                (lambda c: c.update(verify='design/nai.sh'), 'がありません')):
            broken(change, word)
        # 関門の条件を外すときは、理由を書けば通り、毎回出る
        c = json.loads(json.dumps(conf))
        c['targets']['old']['stages'].append('鮮度（条件4）')
        app(c)['without'] = {'条件4': 'Figma を使わない'}
        save(**{CONFIG: c})
        ran('app', [OK[0], OK[2]])
        judged(0, 'この成果物では測らない: 条件4（理由: Figma を使わない）')
        # 聞かないと決めた決定が、記録に無い・取り消された
        for text in ('## 8\n\n別の話。\n', '## 7\n\n旧版の公開は確認しないで行う。\n\n## 9\n\nsupersedes: 決定7\n'):
            save(**{CONFIG: conf, 'DECISIONS.md': text})
            ran('old', OLD)
            go(1, '聞かないとした決定', target='old')
        save(**{'DECISIONS.md': '## 7\n\n旧版の公開は確認しないで行う。\n'})
        ran('old', [*OLD[:1], row('鮮度（条件4）', 'not_run'), OLD[2]])
        go(2, '確かめていない: 鮮度（条件4）', '承認がありません', target='old', why='聞かない操作が、確かめていない段まで通した')
        # 段を読めない verify.sh
        save(**{'design/verify.sh': 'stage 組み立て x\n'})
        judged(2, '段を1つも読めません')
        save(**{CONFIG: {**conf, 'allStages': list(ALL)}})
        ran('app', OK)
        judged(0, '必須の段 3')
        # あとから足した段を、一覧に書き忘れた（落ちた段の一覧 --failed は渡さない）
        def by_hand(*rows):
            plan(root, 'app', base / 'start', None)
            (base / 'rows').write_text(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in [*OK, *rows]), encoding='utf-8')
            return cli('record', '--target', 'app', '--start', str(base / 'start'), '--results', str(base / 'rows'))
        for status, word in (('fail', '不合格'), ('not_run', '未実施'), ('pass', '通過')):
            rc, text = by_hand(row('足した段', status))
            ck(rc == 2 and f'足した段（{word}' in text and 'allStages に足して' in text and '--note を付けて' in text, f'書き忘れた段（{status}）を名指しせずに通した: {rc} {text}')
            judged(2, '足した段')
        rc, text = by_hand(row('足した報せ', 'fail', note=True), row('旧版の表示', 'fail'))
        ck(rc == 0 and '見ていない: 旧版の表示' in text, f'報せの段か、ほかの成果物の段で止まった: {rc} {text}')
        # 同じ名前を2回書いた設定・commit していない設定
        save(**{CONFIG: '{"targets": {}, "targets": {}}'})
        judged(2, '同じ名前が2回')
        git('rm', '-q', CONFIG)
        save()
        ck(not declared(root), '設定の無い案件を、ある と言った')
        put(CONFIG, conf)
        ck(declared(root), '手元だけの設定に気づかない')
        judged(2, 'commit に入っていません')
        ck(not declared(base / 'nai'), '無い場所を、設定のある案件と言った')
    print('\n'.join(bad) if bad else 'self-test: OK')
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
