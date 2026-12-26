#!/usr/bin/env python3
"""**Figma 側の点検を1本にまとめ、対象・件数・見ていない所を同じ形で出す**（#227・#228・2026-12-24）。

それまでは制作も監査も、その場でスクリプトを書いて Figma を数えていました。隠れた層や部品の中を数えたかどうかが
人ごとに違い、同じ物が 5,465 件・6,447 件のように食い違いました。数え方は `exporters/audit_core.js` の1つだけです。

## 使い方

鍵（FIGMA_TOKEN）を使わない案件（サインイン済みの use_figma で読む。**読むだけで Figma は変えません**）:

    figma_audit.py start --config design/figma-audit.json   # ページの一覧を読むスクリプトを書き出す
    （出てきたスクリプトを、書いてあるとおりに use_figma へ渡す。戻りは写さなくてよい）
    figma_audit.py next  --config …                         # 続きのスクリプト。そろったら結果を保存して、判定まで出す

REST の応答（`GET /v1/files/<key>` か `/nodes`）を保存してある案件:

    figma_audit.py rest  --config … --input design/figma/rest/file.json

保存した結果だけで判定する（verify.sh の段はこれ）:

    figma_audit.py check --config design/figma-audit.json

## 出す物

- **件数の表**（#227・合否には使わない）: 枠の切れ・はみ出し、固定の枠より大きい文字、区画や画面どうしの重なり、
  変数やスタイルに結ばれていない値、外部のライブラリの参照、全ページの使用箇所の数、表記の揃い。
  数は「直接・見える／直接・隠れている／部品の中・見える／部品の中・隠れている」に分ける
- **止める物**（#228・0件か、理由つきの宣言が要る）:
  - `主部品がページに無い` … 部品の本体が、どのページにも無いインスタンス（消した部品が残っている）
  - `結ばれていない切り替え` … どの層にも結ばれていない BOOLEAN（切り替えても何も起きない）
  - `仮の文字` … 部品の初期値の文字が、画面に残っている
  - `状態の列` … Ideal の列に無い部品を使っている、状態の画面（列の宣言がある案件だけ）
- **見ていない物**: 読んでいないページ、宣言が無くて見なかった点検、数で決められない層の数

## 設定（design/figma-audit.json）

    fileKey        Figma のファイルの ID（rest だけなら無くてよい）
    fileName       Figma のファイルの名前。**REST の応答だけ**で、読んだファイルの名前と照らす（応答には鍵が入っていないので、
                   別のファイルの応答を渡していないかは、これでしか確かめられない）。use_figma で読んだときは使わない
                   （fileKey は会話の記録から照らしてあり、ファイルの名前はどのファイルでも「Document」と返る）
    pageScope      読んでよいページの許可リスト（page-scope.json）。ここからの相対パス
    placeholders   仮の文字。無ければ Figma の初期値の Label・Text だけ。**完全に同じ文字だけ**を見る
                   （「label」「Label Label」や、部品ごとの初期値の文は、ここに書かないと見つからない）
    stateColumns   {"header": "見出しの札を並べた枠の名前", "ideal": "Ideal", "states": ["Loading", "Error"]}
                   札の文字と x の位置で、同じ区画の画面をどの列か決める。比べた枚数と、比べられなかった枚数・理由を必ず出す。
                   1枚も比べられなかった states があれば 2（札の言葉が違うか、まだ画面が無い。無いなら states から外す）
    labelMarker    層の名前に読み上げ名を書く案件の、印の文字列（例 "｜読み上げ名："）
    libraries      {"ライブラリの名前": ["部品・変数・スタイルの名前の始まり"]}（外部の参照を出どころ別に数える）
    allow          [{"kind": "仮の文字", "id": "12:34", "name": "Label", "why": "理由"}]。id に "*" と書くと、name だけで当てる
                   （**あとから別の画面で増えた物も通す**。"measured": {"count": 12} を書けば、件数が変わったときに落ちる）
                   "decision": {"id": "140", "says": "決定の文の一部"} か "undecided": "…" も書ける（形は tools/_declared.py・#236）
    decisions      決定の記録のファイルの一覧。allow の decision の番号と文が、そこにあるかを確かめる
    maxAgeDays     保存した結果を使ってよい日数（書かなければ、いつ読んだかを出すだけ）
    result         結果の置き場（既定は設定の隣の figma-audit-result.json）

## 捕まえないもの

- 読んだあとの Figma の変更（いつ読んだかは必ず出す）と、読んでいる途中の変更のうち、層の数が変わらない物（数が変われば止める）
- **高さの揺れと、人が高さを変えたこととの区別**。Figma は、同じ画面の高さを読むたびに少し違う値で返すことがある（2026-12-25 に実測）。
  高さの違いでは止めず、違いが見えた画面と項目を「揺れの可能性」として名指しする。はみ出し・切れ・重なりの数は、読み直すと変わりうる
- 1つの変異だけで10万層を超える部品（結ばれていない切り替えを調べる所で、Figma のエラーになる。合格にはならない）
- 表記の揃いのうち、意味は同じで言葉が違う物（「削除」と「消去」など）。見るのは全角半角・空白・記号・大文字小文字・長音の違い
- はみ出しのうち、スクロールする枠・絶対配置の子・省略記号で切る文字（数だけ「見ていない」に出す）
- 外部のライブラリの名前（Figma は、参照の側から出どころの名前を返さない。`libraries` の宣言で補う）
- 結ばれていない切り替えのうち、一部の変異だけで効かない物（注意として出し、止めない）

## 終了コード

    0  止める物が0件か、全部に理由つきの宣言がある
    1  宣言の無い物がある・当たる物の無い宣言がある・理由が無い
    2  確かめられなかった（結果が無い・足りない・古い・設定と合わない）
"""
import argparse
import json
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _utf8  # noqa: E402,F401
import _declared  # noqa: E402
from figma_direct import (CODE_LIMIT, EXPORTERS, MAX_AGE_LIMIT, READ_ERRORS, NotSure, code_sha, collect,  # noqa: E402
                          h64, local, now, read_json, state_dir, strip_js, when)

#: use_figma の1回で読む層の数。時間切れになるなら --nodes-per-call で下げる
NODES_PER_CALL = 8000
#: 層の数を数えるだけの読み取りは、その何倍まで歩くか（本物の Figma で、10万層は通り、17万層を超えるページは落ちた）
COUNT_TIMES = 7
#: 表記の揃い（名前と文字だけを読む）は、その何倍まで読むか
WORDS_TIMES = 3
#: 1本に入れる固まりの数（多いとスクリプトが長くなりすぎる）
PIECES_PER_CALL = 400
#: 結果の形の版。変わったら読み直しを求める
FORM = 4
#: 戻りが1回に収まらずに足される続きの数。1,000 層あたり。本物の1ページ（約21万層）で、続きが 44 本出た割合。見込みを言うためだけに使う
MORE_PER_1000 = 0.2
#: 項目ごとに、場所を書く数（audit_core.js の WHERE と同じ）
WHERE = 40
EPS = 1
PLACEHOLDERS = ['Label', 'Text']
KINDS = ('主部品がページに無い', '結ばれていない切り替え', '仮の文字', '状態の列')
SCREENS, MASTERS = ('FRAME', 'INSTANCE', 'GROUP', 'SLOT'), ('COMPONENT', 'COMPONENT_SET')
NO_PAGE_UNKNOWN = '主部品がページにあるか分からないインスタンス'
CONF_KEYS = {'fileKey', 'fileName', 'pageScope', 'placeholders', 'stateColumns', 'labelMarker', 'libraries', 'allow', 'decisions', 'maxAgeDays', 'result'}


def texts(v):
    return isinstance(v, list) and all(isinstance(x, str) and x.strip() for x in v)


def script_body():
    """点検のスクリプトの、依頼（1行目）の後ろ。前後の写し（figma_guard.py）が、読むだけの自分のスクリプトを見分けるのにも使う。"""
    direct = (EXPORTERS / 'direct_read.js').read_text(encoding='utf-8')
    helpers = direct[direct.index('function h64('):direct.index('/** 節点の置き場所')]
    return '\n'.join(strip_js(s) for s in (helpers, *((EXPORTERS / f).read_text(encoding='utf-8') for f in ('audit_core.js', 'audit_plugin.js'))))


class Conf:
    def __init__(self, path):
        self.path = Path(path).resolve()
        self.base = self.path.parent
        try:
            c = self.raw = read_json(self.path)
        except READ_ERRORS as e:
            raise NotSure(f'設定を読めません: {path}（{type(e).__name__}）') from e
        if not isinstance(c, dict):
            raise NotSure(f'設定の形が違います: {path}')
        odd = [k for k in c if k not in CONF_KEYS and not k.startswith('$')]
        if odd:
            raise NotSure(f'設定に知らない項目があります: {"・".join(odd)}（書き間違いだと、見たつもりで見ていないことになります）')
        try:
            self.pages = read_json(self.base / c['pageScope'])['allowed']
        except READ_ERRORS as e:
            raise NotSure(f'pageScope（読んでよいページの許可リスト）を読めません（{type(e).__name__}）') from e
        if not self.pages or not texts(self.pages):
            raise NotSure('pageScope の allowed が空です')
        self.placeholders = c.get('placeholders', PLACEHOLDERS)
        if not texts(self.placeholders):
            raise NotSure('placeholders は文字の一覧で書いてください')
        self.columns = c.get('stateColumns')
        if self.columns is not None and not (isinstance(self.columns, dict) and isinstance(self.columns.get('header'), str)
                                             and isinstance(self.columns.get('ideal'), str) and self.columns.get('states')
                                             and texts(self.columns['states'])):
            raise NotSure('stateColumns は header・ideal・states の3つを書いてください')
        self.marker = c.get('labelMarker')
        self.libraries = c.get('libraries') or {}
        self.allow = c.get('allow') or []
        if not isinstance(self.libraries, dict) or not all(texts(v) for v in self.libraries.values()):
            raise NotSure('libraries は {"ライブラリの名前": ["名前の始まり"]} の形で書いてください')
        if not isinstance(self.allow, list) or not all(isinstance(a, dict) for a in self.allow):
            raise NotSure('allow は [{"kind", "id", "name", "why"}] の形で書いてください')
        try:
            self.decisions = _declared.load_decisions(c.get('decisions'), self.base)
        except _declared.CannotTell as e:
            raise NotSure(str(e)) from e
        self.max_days = c.get('maxAgeDays')
        if self.max_days is not None and (isinstance(self.max_days, bool) or not isinstance(self.max_days, (int, float)) or self.max_days <= 0):
            raise NotSure('maxAgeDays は 0 より大きい数で書いてください')
        self.result = (self.base / c.get('result', 'figma-audit-result.json')).resolve()
        self.file_key = str(c.get('fileKey') or '')
        self.file_name = c.get('fileName')
        if self.file_name is not None and not (isinstance(self.file_name, str) and self.file_name.strip()):
            raise NotSure('fileName は、Figma のファイルの名前を書いてください')
        # 数え方に効く設定。結果に残し、変わったら読み直しを求める
        self.opt = {'placeholders': sorted(self.placeholders), 'header': (self.columns or {}).get('header'), 'marker': self.marker}


# ── use_figma で読む（依頼と読み取りの部品は figma_direct.py と同じ）────────────────

class Request:
    """読み取り（reads）と、それを1回ずつに分けたスクリプト（scripts）。"""

    def __init__(self, folder, data):
        self.dir, self.data = Path(folder), data

    @classmethod
    def new(cls, folder, conf, nodes_per_call):
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        for old in folder.glob('[0-9][0-9][0-9]-*.js'):
            old.unlink()
        r = cls(folder, {'nonce': secrets.token_hex(8), 'created': now().isoformat(), 'fileKey': conf.file_key, 'pages': conf.pages,
                         'opt': conf.opt, 'nodesPerCall': nodes_per_call, 'reads': [], 'scripts': []})
        for p in conf.pages:
            r.count('outline', p, [[None, 0, 0]])
        return r

    def count(self, mode, page, stack, **more):
        limit = self.data['nodesPerCall']
        self.read(mode, page=page, stack=stack, limit=limit, budget=limit * COUNT_TIMES, **more)

    @classmethod
    def open(cls, folder, conf):
        try:
            d = read_json(Path(folder) / 'request.json')
            when(d['created'])
            same = d['fileKey'] == conf.file_key and d['pages'] == conf.pages and d['opt'] == conf.opt
        except READ_ERRORS as e:
            raise NotSure(f'読み取りの依頼がありません（{type(e).__name__}）。figma_audit.py start から始めてください') from e
        if not same:
            raise NotSure('依頼のあとに設定が変わりました。start からやり直してください')
        return cls(folder, d)

    def read(self, mode, **args):
        self.data['reads'].append({'mode': mode, 'args': args})
        self.script(len(self.data['reads']) - 1, None)

    def script(self, read, part):
        r, seq = self.data['reads'][read], len(self.data['scripts']) + 1
        req = {'nonce': self.data['nonce'], 'seq': seq, 'mode': r['mode'], 'part': part, 'pages': self.data['pages'],
               'opt': self.data['opt'], **r['args']}
        code = f'const REQ = {json.dumps(req, ensure_ascii=False)};\n{script_body()}\n'
        if len(code) > CODE_LIMIT:
            raise NotSure(f'スクリプトが長すぎます（{len(code)} 字）。--nodes-per-call を下げて start からやり直してください')
        name = f'{seq:03d}-{r["mode"]}.js'
        (self.dir / name).write_text(code, encoding='utf-8', newline='\n')
        self.data['scripts'].append({'seq': seq, 'mode': r['mode'], 'file': name, 'sha': code_sha(code), 'read': read, 'part': part})

    def save(self):
        (self.dir / 'request.json').write_text(json.dumps(self.data, ensure_ascii=False, indent=1) + '\n', encoding='utf-8', newline='\n')


def assemble(req, got):
    """(読み終えた物 {番号: 中身}, まだのスクリプト, 揺れ {番号: 計算ごとに違った項目})。分かれた戻りの続きは、ここで依頼を足す。

    **続きは、同じ計算をやり直した物**なので、高さに左右されない分（data）はハッシュが同じでなければ止める。
    高さで決まる分（measured）は、1つの項目がいつも1回の計算でそろう形で届く（audit_plugin.js）。違いは止めずに、揺れとして残す。
    """
    done, waiting, shaky = {}, [], {}
    for i, _ in enumerate(req.data['reads']):
        mine = [s for s in req.data['scripts'] if s['read'] == i]
        head = (got.get(mine[0]['seq']) or {}).get('data')
        if head and len({(got[s['seq']]['data']['hash'], got[s['seq']]['data']['size']) for s in mine if 'data' in (got.get(s['seq']) or {})}) != 1:
            raise NotSure('読んでいる途中で Figma が動きました。start からやり直してください')
        if head and len(mine) == 1:
            for part in [{'from': a, 'to': b} for a, b in zip(head['cuts'][1:], head['cuts'][2:])] + [{'keys': k} for k in head['later']]:
                req.script(i, part)
            mine = [s for s in req.data['scripts'] if s['read'] == i]
        bad = [(s, got.get(s['seq'])) for s in mine if 'data' not in (got.get(s['seq']) or {})]
        if bad:
            waiting += bad
            continue
        parts = [(s['part'], got[s['seq']]['data']) for s in mine]
        whole = ''.join(d['data'] for part, d in sorted((x for x in parts if not (x[0] or {}).get('keys')), key=lambda x: (x[0] or {'from': 0})['from']))
        if h64(whole) != head['hash']:
            raise NotSure('戻りのハッシュが合いません（一部が欠けています）。start からやり直してください')
        asked = set(head['measured']) | {k for part, _ in parts for k in (part or {}).get('keys', [])}
        if set(head['marks']) - asked:
            raise NotSure(f'戻りの一部が届いていません（{"・".join(sorted(set(head["marks"]) - asked))}）。start からやり直してください')
        measured = {}
        for part, d in parts:
            lost = [k for k in (part or {}).get('keys', []) if k in d['marks'] and k not in d['measured']]
            if lost:
                raise NotSure(f'戻りの一部が届いていません（{"・".join(lost)}）。start からやり直してください')
            measured.update(d['measured'])
        shaky[i] = sorted(k for k in {k for _, d in parts for k in d['marks']} if len({d['marks'].get(k) for _, d in parts}) > 1)
        done[i] = put_back(req.data['reads'][i]['mode'], json.loads(whole), measured)
    return done, waiting, shaky


def put_back(mode, d, measured):
    """高さで決まる分を、元の場所に戻す。"""
    if mode == 'outline':
        for at, heights in measured.items():
            for u, h in zip(d['page']['units'][int(at):], heights):
                if u['box']:
                    u['box']['h'] = h
        if any(u['box'] and 'h' not in u['box'] for u in d['page']['units']):
            raise NotSure('画面の高さが全部は届いていません。start からやり直してください')
    else:
        for k, v in measured.items():
            for kind, x in v.items():
                d[kind][k] = x
    return d


def wobbles(req, got, shaky, pages):
    """高さが読むたびに違った画面と、数が計算ごとに違った項目。**一覧の高さは、見えた中でいちばん大きい値にする**（重なりを見逃さない側）。"""
    at, seen = {}, {}
    for name, (o, pieces, _) in pages.items():
        for x in pieces:
            at[tuple(x)] = (name, x[0])
        for i, u in enumerate(o['page']['units']):
            seen[(name, i)] = [u['box']['h']] if u['box'] else []
    for s in req.data['scripts']:
        r = req.data['reads'][s['read']]
        if r['mode'] == 'units':
            for x, h in zip(r['args']['pieces'], got[s['seq']]['data']['heights']):
                have = seen[at[tuple(x)]]
                if h is not None and all(abs(h - y) > 0.02 for y in have):      # 戻りは小数2桁に丸めてある
                    have.append(h)
    out = []
    for (name, i), hs in seen.items():
        if len(hs) > 1:
            u = pages[name][0]['page']['units'][i]
            u['box']['h'] = max(hs)
            out.append([u['id'], u['name'], sorted(hs)])
    return {'heights': out, 'counts': sorted({k for i, ks in shaky.items() if req.data['reads'][i]['mode'] == 'units' for k in ks})}


def counted(reads, done):
    """数え終えた分を、ページごとにまとめる: {ページ: (一覧の読み取り, [固まり], 続きの場所)}。"""
    pages = {}
    for i, r in enumerate(reads):
        if r['mode'] == 'outline' and i in done:
            pages[r['args']['page']] = [done[i], list(done[i]['pieces']), done[i]['stack']]
        elif r['mode'] == 'count' and i in done:
            p = pages[r['args']['page']]
            p[1] += done[i]['pieces']
            p[2] = done[i]['stack']
    return pages


def batches(pages, limit):
    """固まりを、1本で読む層の数以下にまとめる: [(固まりの一覧, 開くページ, 層の数)]。"""
    out = []
    for name, (_, pieces, _) in pages.items():
        for x in pieces:
            if not out or out[-1][2] + x[2] > limit or len(out[-1][0]) >= PIECES_PER_CALL:
                out.append(([], [], 0))
            ids, load, size = out[-1]
            ids.append(x)
            if name not in load:
                load.append(name)
            out[-1] = (ids, load, size + x[2])
    return out


def step(conf, req, roots):
    """次に渡すスクリプト。空なら読み終わり（結果を返す）。"""
    got, notes = collect(req, roots)
    for m in notes:
        print(f'  注意: {m}', file=sys.stderr)
    moved = sorted({g['problem'] for g in got.values() if 'start からやり直してください' in g.get('problem', '')})
    if moved:       # 同じスクリプトをもう一度渡しても直らない
        raise NotSure('読んでいる途中で Figma が動きました: ' + '・'.join(moved[:3]))
    before = len(req.data['scripts'])
    done, waiting, shaky = assemble(req, got)
    if len(req.data['scripts']) > before:
        print(f'  戻りが1回に収まらなかったので、続きを {len(req.data["scripts"]) - before} 本足しました')
    reads = req.data['reads']
    if not waiting and all(r['mode'] in ('outline', 'count') for r in reads):
        pages = counted(reads, done)
        known = sum(x[2] for _, pieces, _ in pages.values() for x in pieces)
        more = [(name, o, stack) for name, (o, _, stack) in pages.items() if stack]
        for name, o, stack in more:
            left = len(o['page']['units']) - stack[0][1]
            print(f'  層を数えています: {name} は、画面・部品 {len(o["page"]["units"])} のうち {left} がまだです（ここまでで {known:,} 層）')
            req.count('count', name, stack, unitsHash=o['unitsHash'])
        if not more:
            units, words = batches(pages, req.data['nodesPerCall']), batches(pages, req.data['nodesPerCall'] * WORDS_TIMES)
            if not units:
                raise NotSure('読んでよいページに、画面も部品も1つもありません')
            for mode, lot, extra in (('units', units, {}), ('words', words, {'whole': len(words) == 1})):
                for ids, load, _ in lot:
                    req.read(mode, pieces=ids, load=load, **extra)
            print(f'  本数の見込み: 全部で {known:,} 層なので、あと {len(units) + len(words)} 本です（点検 {len(units)}・表記の揃い {len(words)}）。'
                  + (f'戻りが1回に収まらない分の続きが、これに**およそ {extra} 本**足されて、合計はおよそ {len(units) + len(words) + extra} 本です'
                     '（本物の1ページで測った割合からの目安。画面の中身で変わります）' if (extra := round(known / 1000 * MORE_PER_1000)) else
                     '戻りが1回に収まらなければ、その続きの分だけ増えます'))
        waiting = [(s, None) for s in req.data['scripts'] if s['seq'] not in got]
    if waiting:
        return waiting, None
    first = min(g['at'] for g in got.values())
    if (now() - first).total_seconds() / 60 > MAX_AGE_LIMIT:
        raise NotSure(f'読み取りが古くなっています（{local(first)}）。start からやり直してください')
    outlines, pages = [done[i] for i, r in enumerate(reads) if r['mode'] == 'outline'], counted(reads, done)
    for i, r in enumerate(reads):
        # **数えたときと、点検したときの層の数が違えば、途中で Figma が動いている**（分け方の間違いで落とした層も、ここで分かる）
        want = sum(x[2] for x in r['args'].get('pieces', []))
        if r['mode'] in ('units', 'words') and done[i]['nodes'] != want:
            raise NotSure(f'層の数が、数えたときと違います（{want:,} → {done[i]["nodes"]:,}）。読んでいる途中で Figma が動きました。start からやり直してください')
    wobble = wobbles(req, got, shaky, pages)
    out = []
    for o, pieces, _ in pages.values():
        size = {}
        for x in pieces:
            size[x[0]] = size.get(x[0], 0) + x[2]
        out.append({**o['page'], 'units': [{**u, 'nodes': size[i]} for i, u in enumerate(o['page']['units'])]})
    # figma.root.name は、use_figma ではどのファイルでも「Document」と返る。本当の名前ではないので使わない
    return [], build(conf, 'use_figma', first.isoformat(), [], out, outlines[0]['unread'],
                     [done[i] for i, r in enumerate(reads) if r['mode'] == 'units'], [done[i] for i, r in enumerate(reads) if r['mode'] == 'words'], wobble)


def read_rest(conf, files):
    """保存してある REST の応答を読む（通信しない）。"""
    node = shutil.which('node')
    if not node:
        raise NotSure('node がありません（数え方の本体が JS です）')
    with tempfile.TemporaryDirectory() as td:
        opt = Path(td) / 'opt.json'
        opt.write_text(json.dumps({**conf.opt, 'pages': conf.pages}), encoding='utf-8')
        r = subprocess.run([node, str(Path(__file__).with_name('figma_audit_rest.mjs')), str(opt), *map(str, files)],
                           capture_output=True, text=True, encoding='utf-8')
    if r.returncode:
        raise NotSure(f'REST の応答を読めません: {r.stderr.strip().splitlines()[-1] if r.stderr.strip() else r.returncode}')
    d = json.loads(r.stdout)
    lost = [p for p in conf.pages if p not in {x['name'] for x in d['outline']['pages']}]
    if lost:
        raise NotSure(f'許可したページが、応答にありません: {"・".join(lost)}')
    if not any(p['units'] for p in d['outline']['pages']):
        raise NotSure('読んでよいページに、画面も部品も1つもありません')
    if len(d['outline']['files']) > 1:
        raise NotSure(f'別々の Figma ファイルの応答が混ざっています: {"・".join(sorted(d["outline"]["files"]))}')
    import datetime as dt
    at = min(dt.datetime.fromtimestamp(Path(f).stat().st_mtime, dt.timezone.utc) for f in files)
    out = build(conf, 'REST', at.isoformat(), d['outline']['files'], d['outline']['pages'], d['outline']['unread'], [d['units']], [d['words']])
    if not d['outline']['whole']:
        out['unseen']['ファイル全体の応答ではないので、読んでいないページの一覧'] = 1
    return out


# ── まとめる ─────────────────────────────────────────────

def overlaps(pages):
    """同じ親の区画どうし・画面どうしの重なりと、区画からはみ出した画面。"""
    found = {'区画どうしの重なり': [], '画面どうしの重なり': [], '画面が区画からはみ出している': []}
    for p in pages:
        for kind, items, up in (('区画どうしの重なり', p['sections'], 'parent'), ('画面どうしの重なり', p['units'], 'section')):
            groups = {}
            for x in items:
                if x['box'] and x['vis']:
                    groups.setdefault(x[up], []).append(x)
            for g in groups.values():
                g.sort(key=lambda x: x['box']['x'])
                for i, a in enumerate(g):
                    for b in g[i + 1:]:
                        A, B = a['box'], b['box']
                        if B['x'] >= A['x'] + A['w'] - EPS:
                            break
                        w = min(A['x'] + A['w'], B['x'] + B['w']) - B['x']
                        h = min(A['y'] + A['h'], B['y'] + B['h']) - max(A['y'], B['y'])
                        if w > EPS and h > EPS:
                            found[kind].append([a['id'], b['id'], a['name'], f'{b["name"]} と {round(w)}×{round(h)}px'])
        secs = {s['id']: s for s in p['sections']}
        for u in p['units']:
            s = secs.get(u['section'])
            if s and s['box'] and u['box'] and u['vis']:
                S, U = s['box'], u['box']
                d = max(S['x'] - U['x'], S['y'] - U['y'], U['x'] + U['w'] - S['x'] - S['w'], U['y'] + U['h'] - S['y'] - S['h'])
                if d > EPS:
                    found['画面が区画からはみ出している'].append([u['id'], s['id'], u['name'], f'{s["name"]} から {round(d)}px'])
    return found


def add4(a, b):
    return [x + y for x, y in zip(a, b)]


def join_words(parts):
    """表記の揃いを1つにまとめる。**分けて読んでも、またいだ違いが出る**（そろえた形が同じ書き方を集める）。"""
    out = {'groups': {}, 'counts': {}, 'where': {}, 'unseen': {}, 'sameLabel': []}
    for kind in parts[0]['entries']:
        seen = {}
        for d in parts:
            for raw, n, page, *key in d['entries'][kind]:
                g = seen.setdefault(key[0] if key else h64(raw), {})
                g[raw] = [raw, (g[raw][1] if raw in g else 0) + n, g[raw][2] if raw in g else page]
        out['groups'][kind] = [sorted(g.values(), key=lambda x: (-x[1], x[0].encode('utf-16-be', 'surrogatepass'))) for g in seen.values() if len(g) > 1]
        out['counts'][kind + '（種類）'] = parts[0]['kinds'][kind] if len(parts) == 1 else len(seen)
    labels = {}
    for d in parts:
        for k, v in d['counts'].items():
            out['counts'][k] = out['counts'].get(k, 0) + v
        for k, v in d['where'].items():
            out['where'][k] = (out['where'].get(k, []) + v)[:WHERE]
        for k, v in d['unseen'].items():
            out['unseen'][k] = out['unseen'].get(k, 0) + v
        for x in d['labels']:
            o = labels.setdefault((x['unit'], x['label']), {**x, 'n': 0, 'ids': []})
            o['n'], o['ids'] = o['n'] + x['n'], (o['ids'] + x['ids'])[:5]
    out['sameLabel'] = [o for o in labels.values() if o['n'] > 1]
    out['counts'] = dict(sorted(out['counts'].items()))
    return out


def build(conf, how, at, files, pages, unread, parts, words, wobble=None):
    """分けて読んだ物を1つにする。**分け方を変えても、同じ結果になる**（足し算と、並びの順の先頭だけ）。"""
    counts, where, unseen, usage, no_page, tags = {}, {}, {}, {k: {} for k in ('部品', '変数', 'スタイル')}, {}, {}
    used, headers, bools, lists = {}, [], {}, {k: [] for k in ('parts', 'props', 'partialProps')}
    for d in parts:
        for k, v in d['counts'].items():
            counts[k] = add4(counts.get(k, [0] * 4), v)
        for k, v in d['where'].items():
            where[k] = (where.get(k, []) + v)[:WHERE]
        for k, v in d['unseen'].items():
            unseen[k] = unseen.get(k, 0) + v
        for kind, m in d['usage'].items():
            for i, u in m.items():
                o = usage[kind].setdefault(i, {'name': u['name'], 'remote': u['remote'], 'n': [0] * 4, 'pages': {}})
                o['n'] = add4(o['n'], u['n'])
                for p, n in u['pages'].items():
                    o['pages'][p] = o['pages'].get(p, 0) + n
        for i, o in d['noPage'].items():
            x = no_page.setdefault(i, {**o, 'n': [0] * 4, 'where': []})
            x['n'], x['where'] = add4(x['n'], o['n']), (x['where'] + o['where'])[:5]
        for i, p in d['placeholders'].items():      # 1つの画面を分けて読むと、同じ文字が両方に出る
            o = tags.setdefault(i, {**p, 'n': 0, 'ids': []})
            o['n'], o['ids'] = o['n'] + p['n'], (o['ids'] + p['ids'])[:5]
        for i, m in d['used'].items():
            used[i] = dict(sorted({**used.get(i, {}), **m}.items()))
        headers += d['headers']
        lists['parts'] += d['parts']
        for i, x in d['bools'].items():
            o = bools.setdefault(i, {'id': i, 'name': None, 'page': None, 'keys': [], 'variants': 0, 'without': {}})
            if x['keys']:
                o.update(name=x['name'], page=x['page'], keys=x['keys'])
            o['variants'] += x['variants']
            for k, n in x['without'].items():
                o['without'][k] = o['without'].get(k, 0) + n
    for o in bools.values():
        for key in o['keys']:
            item, without = {'id': o['id'], 'name': o['name'], 'page': o['page'], 'prop': re.sub(r'#[^#]*$', '', key)}, o['without'].get(key, 0)
            if without == o['variants']:
                lists['props'].append(item)
            elif without:
                lists['partialProps'].append({**item, 'without': without, 'variants': o['variants']})
    for k, v in overlaps(pages).items():
        counts[k], where[k] = [len(v), 0, 0, 0], v[:WHERE]
    return {'$これは何': 'Figma 側の点検の結果（tools/figma_audit.py が書く。手で直さない）', 'form': FORM, 'how': how, 'readAt': at,
            'fileKey': conf.file_key, 'file': files[0] if files else None,
            'pages': conf.pages, 'opt': conf.opt, 'unread': unread,
            'targets': [{'page': p['name'], 'units': len(p['units']), 'sections': len(p['sections']), 'nodes': sum(u['nodes'] for u in p['units'])} for p in pages],
            # 名前・ページ・区画・[x, 幅]・画面か（文字や線だけの物は「ほか」）
            'units': {u['id']: [u['name'], p['name'], u['section'], u['box'] and [u['box']['x'], u['box']['w']],
                                'ほか' if u['type'] not in SCREENS + MASTERS else '隠れている' if not u['vis'] else '部品の本体' if u['type'] in MASTERS else '画面（1つの部品）' if u['type'] == 'INSTANCE' else '画面']
                      for p in pages for u in p['units']},
            'counts': dict(sorted(counts.items())), 'where': dict(sorted(where.items())), 'unseen': unseen,
            'usage': {k: dict(sorted(v.items())) for k, v in usage.items()}, 'noPage': no_page, 'placeholders': list(tags.values()),
            **lists, 'used': used, 'headers': headers, 'words': join_words(words),
            'wobble': wobble or {'heights': [], 'counts': []}}


# ── 判定と表示 ───────────────────────────────────────────

def state_findings(conf, d):
    """(見つけた物, 見ていない物, 比べた数の文か None)。Ideal の列に無い部品を使う、状態の画面。

    **比べた枚数と、比べられなかった枚数・理由を必ず返す**（#228）。札の言葉が違う・見出しが別の区画にある・画面が札の幅から
    外れているとき、1枚も比べていないのに「0 件」と出て通っていた。
    """
    c = conf.columns
    if c is None:
        return [], ['状態の列（設定に stateColumns がありません）'], None
    if not d['headers']:
        return [], [f'**状態の列（見出しの枠「{c["header"]}」が1つもありません）**'], None
    head_ids = {h['id'] for h in d['headers']}
    # 部品の本体は、見出しのある区画に置いた物だけを画面と見なす（部品のページを「比べていない」に数えない）
    zones = {h['section'] for h in d['headers']}
    screens = {i: u for i, u in d['units'].items() if i not in head_ids and (u[4] == '画面' or (u[4] == '部品の本体' and u[2] in zones))}
    out, why, n = {}, {}, {k: set() for k in [c['ideal'], *c['states']]}
    # 画面そのものが1つの部品だと、中の部品は読めていない。**比べたことにしない**
    why.update({i: '画面そのものが1つの部品なので、中の部品を見ていない' for i, u in d['units'].items() if i not in head_ids and u[4] == '画面（1つの部品）'})
    done, placed = set(), set()
    for h in d['headers']:
        members = {}
        for uid, (_, _, section, box, _) in screens.items():
            if section != h['section'] or not box:
                continue
            mid = box[0] + box[1] / 2
            at = [t for t, x, w in h['columns'] if x <= mid <= x + w]
            for t in at:
                members.setdefault(t, []).append(uid)
            if not at:
                why.setdefault(uid, '画面の中心が、どの札の幅にも入っていない')
            elif not set(at) & set(n):
                why[uid] = f'設定に無い列「{at[0]}」にある'
        ideal = {p: name for uid in members.get(c['ideal'], []) for p, name in d['used'].get(uid, {}).items()}
        for s in c['states']:
            for uid in members.get(s, []):
                if not members.get(c['ideal']):
                    why[uid] = f'同じ区画に、{c["ideal"]} の画面が無い'
                    continue
                placed.add(s)
                if not d['used'].get(uid):       # ばらした部品の画面は、比べる物が無い。**比べたことにしない**
                    why[uid] = '部品を1つも使っていないので、比べる物が無い'
                    continue
                n[s].add(uid)
                done.add(uid)
                for part, name in d['used'].get(uid, {}).items():
                    if part not in ideal:
                        twin = f'（同じ名前の別の部品 {part}）' if name in ideal.values() else ''
                        out[uid, part] = {'kind': '状態の列', 'id': uid, 'name': name,
                                          'say': f'{screens[uid][0]}（{s} の列）だけが、{c["ideal"]} の列に無い部品 {name}{twin} を使っています'}
        for uid in members.get(c['ideal'], []):
            n[c['ideal']].add(uid)
            done.add(uid)
    for uid, u in screens.items():
        if uid not in done:
            why.setdefault(uid, '大きさを読めない' if not u[3] else 'どの区画にも入っていない' if u[2] is None else '区画の直下に、見出しの枠が無い')
    left = {}
    for uid, w in why.items():
        if uid not in done:
            left.setdefault(w, []).append(uid)
    unseen = [f'状態の列: {w}画面 {len(ids)} 枚（例: {"・".join(d["units"][i][0] + " " + i for i in ids[:3])}）' for w, ids in sorted(left.items())]
    hidden = sum(u[4] == '隠れている' for u in d['units'].values())
    if hidden:
        unseen.append(f'状態の列: 隠れている画面 {hidden} 枚')
    none = [s for s in c['states'] if s not in placed]
    if none:
        words = sorted({t for h in d['headers'] for t, *_ in h['columns']})
        unseen.append(f'**状態の列「{"・".join(none)}」は、1枚も比べられませんでした（いまの札: {"・".join(words) or "なし"}）。'
                      '札の言葉と stateColumns を合わせるか、画面がまだ無い状態は states から外してください**')
    return list(out.values()), unseen, f'比べた画面 {len(done)} 枚（{"・".join(f"{k} {len(v)}" for k, v in n.items())}）・比べていない画面 {sum(map(len, left.values()))} 枚'


def findings(conf, d):
    out = [{'kind': '主部品がページに無い', 'id': o['id'], 'name': o['name'],
            'say': f'{o["name"]} の本体が、どのページにもありません（{sum(o["n"])} か所。例: {"・".join(w[1] for w in o["where"][:3])}）'} for o in d['noPage'].values()]
    out += [{'kind': '結ばれていない切り替え', 'id': p['id'], 'name': p['prop'],
             'say': f'部品 {p["name"]} の {p["prop"]} は、どの層にも結ばれていません（切り替えても何も起きません）'} for p in d['props']]
    out += [{'kind': '仮の文字', 'id': p['unit'], 'name': p['text'],
             'say': f'{(d["units"].get(p["unit"]) or ["?"])[0]} に、仮の文字「{p["text"]}」が {p["n"]} か所残っています（例: {"・".join(p["ids"][:3])}）'} for p in d['placeholders']]
    states, unseen, compared = state_findings(conf, d)
    return out + states, unseen, compared


def show(conf, d):
    at = local(when(d['readAt']))
    days = int((now() - when(d['readAt'])).total_seconds() // 86400)
    print(f'Figma 側の点検（use_figma で {at} に読んだ結果）' if d['how'] == 'use_figma'
          else f'Figma 側の点検（REST の応答を読んだ結果。応答のファイルの更新日時は {at}。写したり git から取り出したりすると変わる）')
    print(f'  {days} 日前の結果です' + (f'（上限 {conf.max_days} 日）' if conf.max_days is not None else '。**古さの上限（maxAgeDays）が設定に無いので、何日前の結果でも止めません**'))
    print(f'対象: fileKey {d["fileKey"]}（use_figma に渡した fileKey と照らしました。ファイルの名前は、use_figma では取れません）' if d['how'] == 'use_figma'
          else f'対象: Figma のファイル「{d["file"] or "（名前が応答にありません）"}」・fileKey {d["fileKey"] or "（設定にありません）"}'
          + ('（設定の値。**REST の応答には鍵が入っていないので、この fileKey の応答かは'
             + ('、名前だけで照らしました**）' if conf.file_name else '確かめていません**。設定に fileName を書くと、名前で照らします）')))
    for t in d['targets']:
        print(f'  {t["page"]}: 画面・部品 {t["units"]}・区画 {t["sections"]}・層 {t["nodes"]:,}')
    print('件数（直接・見える ｜ 直接・隠れている ｜ 部品の中・見える ｜ 部品の中・隠れている）:')
    for k, n in d['counts'].items():
        print(f'  {k}: ' + ' ｜ '.join(f'{x:,}' for x in n))
        for unit, node, name, note in d['where'].get(k, [])[:3]:
            print(f'      例 {node} {name}{f"（{note}）" if note else ""}' + (f' ← {d["units"][unit][0]}' if unit in d['units'] and unit != node else ''))
    print('  はみ出し・切れ・重なりは、読んだときの高さで数えています。**Figma は、同じ画面の高さを読むたびに少し違う値で返すことがあり、読み直すと数が変わりえます**（止める物には使いません）')
    w = d['wobble']
    if w['heights']:
        print(f'  高さが読むたびに違う画面: {len(w["heights"])} 件（**揺れの可能性**。読んでいる間に人が高さを変えたのとは区別できません。重なりは大きいほうの値で数えました）')
        for i, name, hs in w['heights'][:WHERE]:
            print(f'    {name}（{i}）: ' + ' / '.join(f'{h:,.10g}' for h in hs))
        if len(w['heights']) > WHERE:
            print(f'    ほか {len(w["heights"]) - WHERE} 件（全部は結果のファイルの wobble にあります）')
    if w['counts']:
        print(f'  計算のたびに数か場所が違った項目（**揺れの可能性**。そのうち1回の値です）: {"・".join(w["counts"])}')
    print(f'使用箇所（読んだページだけ: {"・".join(t["page"] for t in d["targets"])}）:')
    for kind, m in d['usage'].items():
        out = {}
        for i, u in m.items():
            if u['remote']:
                lib = next((lib for lib, heads in conf.libraries.items() if any(u['name'].startswith(x) or i.startswith(x) for x in heads)), '出どころの宣言なし')
                a = out.setdefault(lib, [0, 0])
                a[0] += 1
                a[1] += sum(u['n'])
        print(f'  {kind}: {len(m)} 種・{sum(sum(u["n"]) for u in m.values()):,} か所。外部のライブラリ: '
              + ('・'.join(f'{k} {a} 種 {b:,} か所' for k, (a, b) in sorted(out.items())) or 'なし'))
    w = d['words']
    print('表記の揃い（同じ言葉と見られるのに、書き方が違う組）:')
    for kind, groups in w['groups'].items():
        if kind == '読み上げ名' and not conf.marker:
            continue
        print(f'  {kind}: {len(groups)} 組（{w["counts"].get(kind + "（種類）", 0):,} 種のうち）')
        for g in groups[:5]:
            print('      ' + ' / '.join(f'「{s}」{n}' for s, n, _ in g[:4]))
    print(f'  名前を付けていない層: {w["counts"].get("名前を付けていない層", 0):,}')
    if conf.marker:
        print(f'  同じ画面の中で重なる読み上げ名: {len(w["sameLabel"])} 件')
    for p in d['partialProps'][:10]:
        print(f'  注意: 部品 {p["name"]} の {p["prop"]} は、変異 {p["variants"]} のうち {p["without"]} で、どの層にも結ばれていません')


def judge(conf, d):
    """保存した結果から判定する。"""
    show(conf, d)
    found, unseen, compared = findings(conf, d)
    bad, hit = [], [0] * len(conf.allow)
    for a in conf.allow:
        if a.get('kind') not in KINDS or not isinstance(a.get('id'), str) or not isinstance(a.get('name'), str) or not a['name']:
            bad.append(f'宣言の書き方が違います（kind は {"・".join(KINDS)}。id と name も要ります）: {json.dumps(a, ensure_ascii=False)}')
        elif not isinstance(a.get('why'), str) or not a['why'].strip():
            bad.append(f'宣言に理由（why）がありません: {a["kind"]} {a["id"]} {a["name"]}')
        else:
            m = a.get('measured')
            wrong = _declared.shape_error(a, needs_decision=False) or _declared.citation_error(a, conf.decisions)
            if not wrong and 'measured' in a and not (isinstance(m, dict) and set(m) == {'count'} and type(m['count']) is int and m['count'] > 0):
                wrong = 'measured は {"count": 件数} で書いてください'
            if wrong:
                bad.append(f'{wrong}: {a["kind"]} {a["id"]} {a["name"]}')
    n = {k: [0, 0] for k in KINDS}
    for f in found:
        at = [i for i, a in enumerate(conf.allow) if a.get('kind') == f['kind'] and a.get('name') == f['name'] and a.get('id') in (f['id'], '*')]
        for i in at:
            hit[i] += 1
        n[f['kind']][1 if at else 0] += 1
        if not at:
            bad.append(f'{f["kind"]}: {f["say"]}［id {f["id"]}・name {f["name"]}］')
    for a, k in zip(conf.allow, hit):
        if not k and a.get('kind') in KINDS:
            bad.append(f'当たる物の無い宣言です（直ったなら消してください）: {a["kind"]} {a.get("id")} {a.get("name")}')
        elif isinstance(a.get('measured'), dict) and a['measured'].get('count') != k:
            bad.append(f'宣言した件数と違います（実測 {k}・宣言 {a["measured"].get("count")}）: {a.get("kind")} {a.get("id")} {a.get("name")}')
        elif a.get('kind') in KINDS and (a.get('decision') or a.get('undecided')) and not _declared.shape_error(a, needs_decision=False):
            print(f'認めた物: {a["kind"]} {a.get("id")} {a.get("name")} {k} 件 — {_declared.say_why(a)}')
    for m in _declared.waiting(conf.allow) + _declared.unread(conf.allow, conf.decisions):
        print(m)
    print('見ていない物:')
    print(f'  読んでいないページ: {"・".join(d["unread"]) or "なし"}')
    for m in unseen + ([] if conf.marker else ['読み上げ名（設定に labelMarker がありません）']):
        print(f'  {m}')
    for k, v in sorted(d['unseen'].items()):
        print(f'  {k}: {v:,}')
    if d['words']['unseen']:
        print('  表記の揃い: ' + '・'.join(f'{k} {v:,}' for k, v in d['words']['unseen'].items()))
    print('止める物: ' + '・'.join(f'{k} ' + ('**見ていません**' if k == '状態の列' and compared is None else f'{a} 件（宣言つき {b}'
                                          + (f'・{compared}' if k == '状態の列' else '') + '）') for k, (a, b) in n.items()))
    if bad:
        print(f'**直すか、理由を付けて allow に宣言してください**（{len(bad)} 件）:', file=sys.stderr)
        for m in bad:
            print(f'  {m}', file=sys.stderr)
        return 1
    blocked = [m for m in unseen if m.startswith('**')]
    if d['unseen'].get(NO_PAGE_UNKNOWN):
        blocked.append(f'{NO_PAGE_UNKNOWN}が {d["unseen"][NO_PAGE_UNKNOWN]} あります。ファイル全体か、部品のページの応答も渡してください')
    if blocked:
        raise NotSure('・'.join(blocked))
    return 0


def saved(conf):
    try:
        d = read_json(conf.result)
        at = when(d['readAt'])
        if d.get('form') != FORM:
            raise NotSure(f'点検の結果の形が古い版です: {conf.result.name}。読み直してください')
        d['fileKey'], d['file'], d['units'], d['counts'], d['words']['groups'], d['usage'], d['targets'], d['wobble']['heights'], d['wobble']['counts']
    except READ_ERRORS as e:
        raise NotSure(f'点検の結果を読めません: {conf.result.name}（{type(e).__name__}）。start か rest で読み取ってください') from e
    if d['fileKey'] != conf.file_key:
        raise NotSure(f'結果は別の Figma ファイル（fileKey {d["fileKey"] or "なし"}{"" if d["how"] == "use_figma" else f"・「{d['file']}」"}）を読んだ物です。読み直してください')
    # use_figma で読んだ結果は、会話の記録の fileKey で照らしてある。名前は取れない（どのファイルでも「Document」と返る）
    if d['how'] != 'use_figma' and conf.file_name is not None and d['file'] != conf.file_name:
        raise NotSure(f'読んだ Figma のファイルの名前「{d["file"]}」が、設定の fileName「{conf.file_name}」と違います')
    if d['pages'] != conf.pages or d['opt'] != conf.opt:
        raise NotSure('結果を読んだあとに、設定（ページ・仮の文字・見出しの枠・印）が変わりました。読み直してください')
    if not d['units']:
        raise NotSure('点検の結果に、画面も部品も1つもありません')
    days = (now() - at).total_seconds() / 86400
    if days < -5 / 1440:
        raise NotSure(f'点検の結果の日時が、いまより先です（{local(at)}）。読み直してください')
    if conf.max_days is not None and days > conf.max_days:
        raise NotSure(f'点検の結果が古くなっています（{local(at)}・上限 {conf.max_days} 日）。読み直してください')
    return d


def store(conf, d):
    conf.result.write_text(json.dumps(d, ensure_ascii=False, indent=1) + '\n', encoding='utf-8', newline='\n')
    print(f'結果を保存しました: {conf.result}')


def run(a):
    conf = Conf(a.config)
    if a.cmd == 'check':
        return judge(conf, saved(conf))
    if a.cmd == 'rest':
        if not a.input:
            raise NotSure('--input（保存した REST の応答）が要ります')
        store(conf, read_rest(conf, a.input))
        return judge(conf, saved(conf))
    if not conf.file_key or '{{' in conf.file_key:
        raise NotSure('設定に fileKey がありません')
    folder = (Path(a.state).resolve() if a.state else state_dir(conf).with_name('audit-' + state_dir(conf).name))
    if a.cmd == 'start':
        if a.nodes_per_call < 1:
            raise NotSure('--nodes-per-call は1以上にしてください')
        req = Request.new(folder, conf, a.nodes_per_call)
        waiting, d = [(s, None) for s in req.data['scripts']], None
    else:
        req = Request.open(folder, conf)
        waiting, d = step(conf, req, a.transcript)
    if a.cmd == 'start':
        print(f'まず、ページごとに画面の一覧と層の数を読みます（{len(waiting)} 本）。全部の本数の見込みは、数え終わったところで出します'
              f'（目安: 点検は {a.nodes_per_call:,} 層ごと、表記の揃いは {a.nodes_per_call * WORDS_TIMES:,} 層ごとに1本）')
    req.save()
    if d is not None:
        store(conf, d)
        return judge(conf, saved(conf))
    print(f'次の {len(waiting)} 本を、中身を変えずに use_figma へ1本ずつ渡してください（fileKey: {conf.file_key}）:')
    for s, g in waiting:
        print(f'  {req.dir / s["file"]}' + (f'（前の結果: {g["problem"]}）' if g else ''))
    if any(g for _, g in waiting):
        print('  時間切れや Figma のエラーで失敗しているなら、--nodes-per-call を下げて start からやり直してください（数えるだけの読み取りも小さくなります）')
    print('渡し終わったら: figma_audit.py next --config ' + str(a.config))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description='Figma 側の点検を1本にまとめ、対象・件数・見ていない所を同じ形で出す')
    ap.add_argument('cmd', nargs='?', choices=('start', 'next', 'rest', 'check'))
    ap.add_argument('--config', type=Path)
    ap.add_argument('--input', type=Path, action='append', help='rest: 保存した REST の応答（複数可）')
    ap.add_argument('--state', type=Path, help='依頼の置き場（既定は .git の中）')
    ap.add_argument('--transcript', type=Path, action='append', help='会話の記録（既定は ~/.claude/projects）')
    ap.add_argument('--nodes-per-call', type=int, default=NODES_PER_CALL)
    ap.add_argument('--self-test', action='store_true')
    a = ap.parse_args(argv)
    if a.self_test:
        return self_test()
    if not a.cmd or not a.config:
        print('start・next・rest・check のどれかと、--config が要ります', file=sys.stderr)
        return 2
    try:
        return run(a)
    except NotSure as e:
        print(f'**確かめられませんでした**: {e}', file=sys.stderr)
        return 2
    except READ_ERRORS as e:
        print(f'**確かめられませんでした**: 読み取りか設定の形が違います（{type(e).__name__}: {e}）', file=sys.stderr)
        return 2


# ── 自己試験 ────────────────────────────────────────────────
# 数え方の本体（JS）と use_figma の往復は attack/figma_audit_test.mjs。ここは、まとめ方と判定を見る

def torn_test(ck):
    """分かれた戻りのつなぎ方。高さで決まる分は揺れてよいが、ほかの違いと、届いていない分は止める。"""
    whole = json.dumps({'counts': {}, 'where': {}, 'unseen': {}, 'x': 'あいう'}, ensure_ascii=False)

    def run(change=lambda a, b, c: None):
        req = Request(Path('.'), {'reads': [{'mode': 'units', 'args': {}}], 'scripts': [{'seq': 1, 'read': 0, 'part': None}]})
        req.script = lambda read, part: req.data['scripts'].append({'seq': len(req.data['scripts']) + 1, 'read': read, 'part': part})
        base = {'hash': h64(whole), 'size': len(whole), 'marks': {'縦': 'a', '横': 'b'}}
        one = {**base, 'data': whole[:9], 'measured': {'縦': {'counts': [1, 0, 0, 0]}}, 'cuts': [0, 9, len(whole)], 'later': [['横']]}
        two, three = {**base, 'data': whole[9:], 'measured': {}}, {**base, 'data': '', 'measured': {'横': {'unseen': 3}}}
        change(one, two, three)
        got = {1: {'data': one}}
        assemble(req, got)
        got.update({s['seq']: {'data': three if 'keys' in s['part'] else two} for s in req.data['scripts'][1:]})
        try:
            done, waiting, shaky = assemble(req, got)
        except NotSure as e:
            return str(e)
        return None if waiting else (done[0], shaky[0])
    ck(run() == ({'counts': {'縦': [1, 0, 0, 0]}, 'where': {}, 'unseen': {'横': 3}, 'x': 'あいう'}, []), '分かれた戻りをつなげない')
    r = run(lambda a, b, c: b.update(marks={'縦': 'z', '横': 'b'}))
    ck(isinstance(r, tuple) and r[1] == ['縦'], f'高さで決まる分の違いを、揺れとして残していない: {r}')
    for why, f, word in (('高さに左右されない分が違う', lambda a, b, c: b.update(hash='x'), 'Figma が動きました'), ('続きの中身が欠けた', lambda a, b, c: b.update(data=whole[10:]), '欠けています'),
                         ('高さで決まる分が届かない', lambda a, b, c: c.update(measured={}), '届いていません'), ('頼み忘れた項目がある', lambda a, b, c: a.update(later=[]), '届いていません')):
        ck(word in str(run(f)), f'**{why}のに止めない**: {run(f)}')


def self_test():
    import contextlib
    import io
    from _gitenv import isolate
    isolate()
    bad = []

    def ck(c, m):
        if not c:
            bad.append(m)
    torn_test(ck)

    def unit(i, name, x, section='S', y=0, w=100):
        return {'id': i, 'name': name, 'type': 'FRAME', 'section': section, 'box': {'x': x, 'y': y, 'w': w, 'h': 100}, 'vis': True, 'nodes': 3}

    def part(props=(), **more):
        more.setdefault('bools', {p['id']: {**{k: p[k] for k in ('id', 'name', 'page')}, 'keys': [p['prop'] + '#1:0'], 'variants': 2, 'without': {p['prop'] + '#1:0': p.get('without', 2)}} for p in props})
        return {'counts': {}, 'where': {}, 'unseen': {}, 'usage': {'部品': {}, '変数': {}, 'スタイル': {}}, 'noPage': {}, 'placeholders': {},
                'parts': [], 'used': {}, 'headers': [], 'nodes': 15, **more}

    def said(entries, whole=True, **more):
        return {'entries': {'文字': entries, '層の名前': [], '読み上げ名': []}, 'kinds': {'文字': 1, '層の名前': 0, '読み上げ名': 0},
                'counts': {}, 'where': {}, 'unseen': {}, 'labels': [], 'nodes': 15, **more}
    words = [said([['保存', 3, 'P'], ['保 存', 1, 'P', h64('保存')]])]
    page = {'name': 'P', 'sections': [{'id': 'S', 'name': '区画', 'parent': None, 'box': {'x': 0, 'y': 0, 'w': 1000, 'h': 400}, 'vis': True}],
            'units': [unit('1:1', '札', 0, y=-50), unit('1:2', '一覧', 200), unit('1:3', '一覧（読み込み中）', 400), unit('1:4', '重なり', 450), unit('1:5', '外', 950, y=200)]}
    head = {'section': 'S', 'id': '1:1', 'columns': [['Ideal', 200, 100], ['Loading', 400, 100]]}

    with tempfile.TemporaryDirectory() as td:
        base = Path(td)
        (base / 'scope.json').write_text('{"allowed": ["P"]}', encoding='utf-8')
        conf_path = base / 'audit.json'

        def conf(**more):
            conf_path.write_text(json.dumps({'fileKey': 'KEY', 'pageScope': 'scope.json', **more}, ensure_ascii=False), encoding='utf-8')
            return Conf(conf_path)

        def go(parts=None, at=None, setting=None, unread=(), pages=None):
            c = conf(**(setting or {}))
            d = build(c, 'REST', (at or now()).isoformat(), ['見本'], [page] if pages is None else pages, list(unread), parts or [part()], words)
            c.result.write_text(json.dumps(d, ensure_ascii=False), encoding='utf-8')
            return cli('check')

        def cli(*args):
            out = io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                return main([*args, '--config', str(conf_path)]), out.getvalue()

        rc, out = go(unread=['退役'])
        ck(rc == 0, f'何も無いのに落ちた: {out}')
        ck('読んでいないページ: 退役' in out and '状態の列（設定に' in out and '読み上げ名（設定に' in out, f'見ていない物を言わない: {out}')
        ck('画面どうしの重なり: 1 ' in out and '画面が区画からはみ出している: 2 ' in out, f'重なり・はみ出しの数が違う: {out}')
        ck('文字: 1 組' in out and '「保 存」1' in out, f'表記の組を出さない: {out}')
        ck('対象: Figma のファイル「見本」・fileKey KEY' in out and '  P: 画面・部品 5・区画 1・層 15' in out and 'この fileKey の応答かは確かめていません' in out, f'対象を出さない: {out}')

        four = part(noPage={'9:9': {'id': '9:9', 'name': '消えた部品', 'n': [1, 0, 0, 0], 'where': [['1:2', '1:20']]}},
                    placeholders={'1:2|Label': {'unit': '1:2', 'text': 'Label', 'n': 2, 'ids': ['1:21']}},
                    props=[{'id': '5:1', 'name': 'Chip', 'page': 'P', 'prop': 'ShowIcon'}],
                    used={'1:2': {'c1': 'Card'}, '1:3': {'c1': 'Card', 'b1': 'Banner'}}, headers=[head])
        cols = {'stateColumns': {'header': '札', 'ideal': 'Ideal', 'states': ['Loading']}}
        rc, out = go([four], setting=cols)
        for kind in KINDS:
            ck(rc == 1 and f'  {kind}: ' in out, f'**{kind}を止めない**: {out}')
        ck('Banner' in out and '部品 Card を' not in out, f'Ideal にもある部品を言った: {out}')
        allow = [{'kind': '主部品がページに無い', 'id': '9:9', 'name': '消えた部品', 'why': '差し替え待ち'}, {'kind': '仮の文字', 'id': '1:2', 'name': 'Label', 'why': '見本の画面'},
                 {'kind': '結ばれていない切り替え', 'id': '5:1', 'name': 'ShowIcon', 'why': '次の版で使う'}, {'kind': '状態の列', 'id': '*', 'name': 'Banner', 'why': '状態にだけ出す帯'}]
        ck(go([four], setting={**cols, 'allow': allow})[0] == 0, '理由つきの宣言を落とした')
        ck(go([four], setting={**cols, 'allow': allow[1:]})[0] == 1, '**宣言の足りない物を通した**')
        rc, out = go(setting={'allow': allow[:1]})
        ck(rc == 1 and '当たる物の無い宣言' in out, '**当たる物の無い宣言を通した**')
        ck(go([four], setting={**cols, 'allow': [{**allow[0], 'why': ' '}, *allow[1:]]})[0] == 1, '**理由の無い宣言を通した**')
        # 件数と決定の引用（#236）
        (base / 'log.md').write_text('140. 帯は状態にだけ出してよい\n', encoding='utf-8')
        cite = {**allow[3], 'measured': {'count': 1}, 'decision': {'id': '140', 'says': '状態にだけ出してよい'}}
        rc, out = go([four], setting={**cols, 'decisions': ['log.md'], 'allow': [*allow[:3], cite]})
        ck(rc == 0 and '認めた物: 状態の列 * Banner 1 件 — 状態にだけ出す帯（決定 140' in out, f'件数と決定の合う宣言を落とした: {out}')
        held = {**{k: v for k, v in cite.items() if k != 'decision'}, 'undecided': '本人に聞いている'}
        rc, out = go([four], setting={**cols, 'decisions': ['log.md'], 'allow': [*allow[:3], held]})
        ck(rc == 0 and '**本人の判断待ちの宣言が 1 件あります**: 本人に聞いている' in out, f'判断待ちの数を出していない: {out}')
        rc, out = go([four], setting={**cols, 'decisions': ['log.md'], 'allow': [*allow[:3], {**held, 'undecided': 5}]})
        ck(rc != 0 and 'undecided には' in out, f'書き方の誤った判断待ちを通した: {out}')
        for change, word in (({'measured': {'count': 2}}, '実測 1・宣言 2'), ({'measured': {}}, 'measured は'), ({'decision': {'id': '14', 'says': '状態にだけ出してよい'}}, '記録にありません'), ({'decision': '140'}, 'decision には')):
            rc, out = go([four], setting={**cols, 'decisions': ['log.md'], 'allow': [*allow[:3], {**cite, **change}]})
            ck(rc == 1 and word in out, f'**合わない宣言を通した**（{change}）: {rc} {out}')
        ck(go(setting={'allow': [{'kind': 'なにか', 'id': '1', 'name': 'x', 'why': 'y'}]})[0] == 1, '知らない種類の宣言を通した')
        ck(go([part(unseen={NO_PAGE_UNKNOWN: 1})])[0] == 2, '**主部品の有無が分からないのに合格した**')
        rc, out = go(setting=cols)
        ck(rc == 2 and '1つもありません' in out, f'**見出しの枠が無いのに、状態の列を見たことにした**: {out}')

        # **比べていないのに「0 件」と言わない**（#228）。比べた枚数・比べられなかった枚数と理由を必ず出す
        ok = part(used={'1:2': {'c1': 'Card'}, '1:3': {'c1': 'Card'}, '1:4': {'c1': 'Card'}, '1:5': {'c1': 'Card'}}, headers=[head])
        rc, out = go([ok], setting=cols)
        ck(rc == 0 and '状態の列 0 件（宣言つき 0・比べた画面 3 枚（Ideal 1・Loading 2）・比べていない画面 1 枚）' in out and '画面の中心が、どの札の幅にも入っていない画面 1 枚（例: 外 1:5）' in out,
           f'比べた枚数・比べられなかった枚数を言わない: {out}')
        rc, out = go(setting={})
        ck(rc == 0 and '状態の列 **見ていません**' in out and '状態の列 0 件' not in out, f'**列の宣言が無いのに、0 件と言った**: {out}')

        def moved(**more):
            return [{**page, 'units': [{**u, **more.get('n' + u['id'].replace(':', '_'), {})} for u in page['units']]}]
        for why, kw, word in (
                ('札の言葉が違う', {'parts': [part(used=ok['used'], headers=[{**head, 'columns': [['Ideal', 200, 100], ['読み込み中', 400, 100]]}])]}, '設定に無い列「読み込み中」にある画面 2 枚'),
                ('見出しが別の区画', {'parts': [part(used=ok['used'], headers=[{**head, 'section': 'T'}])]}, '区画の直下に、見出しの枠が無い画面 4 枚'),
                ('画面が札の幅の外', {'parts': [part(used=ok['used'], headers=[{**head, 'columns': [['Ideal', 200, 100], ['Loading', 700, 100]]}])]}, 'どの札の幅にも入っていない画面 3 枚'),
                ('Ideal の画面が無い', {'parts': [part(used=ok['used'], headers=[{**head, 'columns': [['Loading', 400, 100]]}])]}, 'Ideal の画面が無い画面 2 枚'),
                ('状態の画面が隠れている', {'parts': [ok], 'pages': moved(n1_3={'vis': False}, n1_4={'vis': False})}, '隠れている画面 2 枚'),
                ('区画に入っていない', {'parts': [ok], 'pages': moved(n1_3={'section': None}, n1_4={'section': None})}, 'どの区画にも入っていない画面 2 枚'),
                ('画面が1つの部品な', {'parts': [ok], 'pages': moved(n1_3={'type': 'INSTANCE'}, n1_4={'type': 'INSTANCE'})}, '中の部品を見ていない画面 2 枚'),
                ('Ideal が1つの部品な', {'parts': [ok], 'pages': moved(n1_2={'type': 'INSTANCE'})}, 'Ideal の画面が無い画面 2 枚'),
                ('大きさを読めない', {'parts': [ok], 'pages': moved(n1_3={'box': None}, n1_4={'box': None})}, '大きさを読めない画面 2 枚')):
            rc, out = go(setting=cols, **kw)
            ck(rc == 2 and '状態の列「Loading」は、1枚も比べられませんでした' in out and word in out, f'**{why}ので比べていないのに通したか、理由を言わない**（{rc}）{out}')
        rc, out = go([ok], setting=cols, pages=moved(n1_4={'type': 'INSTANCE'}))
        ck(rc == 0 and '比べた画面 2 枚' in out and '中の部品を見ていない画面 1 枚（例: 重なり 1:4）' in out, f'**画面そのものが1つの部品なのに、比べたと言った**（{rc}）{out}')
        rc, out = go([part(used={'1:2': {'c1': 'Card'}, '1:3': {'c1': 'Card'}}, headers=[head])], setting=cols)
        ck(rc == 0 and '比べた画面 2 枚' in out and '比べる物が無い画面 1 枚（例: 重なり 1:4）' in out, f'**部品を1つも使っていない画面を、比べたと言った**（{rc}）{out}')
        rc, out = go([ok], setting={'stateColumns': {**cols['stateColumns'], 'states': ['Loading', 'Error']}})
        ck(rc == 2 and '状態の列「Error」は' in out, f'**1つの状態だけ1枚も比べていないのに通した**（{rc}）{out}')
        rc, out = go([ok], setting=cols, pages=moved(n1_5={'type': 'TEXT'}, n1_4={'type': 'COMPONENT'}))
        ck(rc == 0 and '比べた画面 3 枚' in out and '比べていない画面 0 枚' in out, f'画面でない物を数えたか、列に置いた部品の本体を比べていない: {out}')
        # 同じ名前で ID の違う部品（古い版など）は、別の物
        rc, out = go([part(used={'1:2': {'c1': 'Card'}, '1:3': {'c9': 'Card'}}, headers=[head])], setting=cols)
        ck(rc == 1 and '部品 Card（同じ名前の別の部品 c9）' in out, f'**同じ名前の別の部品を、同じ物と見なした**（{rc}）{out}')

        # **別のファイルを読んだ結果で通さない**（#227）
        go()
        conf(fileKey='OTHER')
        rc, out = cli('check')
        ck(rc == 2 and '別の Figma ファイル（fileKey KEY・「見本」）' in out, f'**fileKey を替えたのに、前の結果で合格した**（{rc}）{out}')
        ck(go(setting={'fileName': '見本'})[0] == 0 and go(setting={'fileName': '別の見本'})[0] == 2, '**fileName と違うファイルの結果を通した**')
        c = conf()
        go()
        c.result.write_text(json.dumps({k: v for k, v in json.loads(c.result.read_text(encoding='utf-8')).items() if k != 'form'}, ensure_ascii=False), encoding='utf-8')
        rc, out = cli('check')
        ck(rc == 2 and '古い版' in out, f'古い形の結果を読んだ（{rc}）{out}')

        rc, out = go()
        ck('0 日前' in out and '古さの上限（maxAgeDays）が設定に無い' in out, f'古さの上限が無いことを言わない: {out}')
        import datetime as dt
        ck(go(at=now() + dt.timedelta(days=2))[0] == 2, '**未来の日付の結果を通した**')
        old = now().replace(year=now().year - 1)
        ck(go(at=old)[0] == 0 and go(at=old, setting={'maxAgeDays': 30})[0] == 2, '古い結果の扱いが違う')
        go()
        conf(placeholders=['Label', 'Text', '見出し'])
        ck(cli('check')[0] == 2, '**仮の文字を足したのに、前の結果で合格した**')
        conf()
        (base / 'figma-audit-result.json').unlink()
        ck(cli('check')[0] == 2, '結果が無いのに 2 でない')
        conf_path.write_text('{"fileKey": "KEY", "pageScope": "scope.json", "placeholder": []}', encoding='utf-8')
        ck(cli('check')[0] == 2, '設定の書き間違いに気づかない')
        for broken in ({'stateColumns': {'header': 'x'}}, {'placeholders': 'Label'}, {'allow': {}}, {'maxAgeDays': 0}, {'libraries': {'a': 'b'}}, {'fileName': ' '}, {'pageScope': 'none.json'}, {'decisions': ['none.md']}):
            conf_path.write_text(json.dumps({'fileKey': 'KEY', 'pageScope': 'scope.json', **broken}), encoding='utf-8')
            ck(cli('check')[0] == 2, f'設定の形が違うのに 2 でない: {broken}')
        conf_path.write_text('{"pageScope": "scope.json"}', encoding='utf-8')
        ck(cli('start', '--state', str(base / 's'))[0] == 2, 'fileKey が無いのに始めた')
        ck(cli('rest')[0] == 2, '応答が無いのに 2 でない')
        conf()
        ck(cli('next', '--state', str(base / 'none'))[0] == 2, '依頼が無いのに 2 でない')

        # 分けて読んでも、同じ結果になる
        c = conf()
        a = part(counts={'x': [1, 0, 0, 0]}, where={'x': [['1:2', 'a', 'n', '']]}, usage={'部品': {'k': {'name': 'K', 'remote': True, 'n': [1, 0, 0, 0], 'pages': {'P': 1}}}, '変数': {}, 'スタイル': {}})
        d = build(c, 'REST', now().isoformat(), ['見本'], [page], [], [a, json.loads(json.dumps(a))], words)
        w = join_words([said([['保存', 1, 'P'], ['送信', 1, 'P']], labels=[{'unit': 'u', 'label': '閉じる', 'n': 1, 'ids': ['a']}]),
                        said([['保存', 1, 'Q'], ['保 存', 3, 'Q', h64('保存')]], labels=[{'unit': 'u', 'label': '閉じる', 'n': 1, 'ids': ['b']}])])
        ck(w['groups']['文字'] == [[['保 存', 3, 'Q'], ['保存', 2, 'P']]] and w['counts']['文字（種類）'] == 2 and w['sameLabel'] == [{'unit': 'u', 'label': '閉じる', 'n': 2, 'ids': ['a', 'b']}],
           f'**分けて読んだ表記の、またいだ違いを落とした**: {w}')
        half = build(c, 'REST', now().isoformat(), ['見本'], [page], [], [part(props=[{'id': '5:1', 'name': 'Chip', 'page': 'P', 'prop': 'Icon', 'without': k}]) for k in (2, 1)], words)
        ck(not half['props'] and half['partialProps'][0]['without'] == 3 and half['partialProps'][0]['variants'] == 4, '分けて読んだ変異の数を足していない')
        ck(d['counts']['x'] == [2, 0, 0, 0] and len(d['where']['x']) == 2 and d['usage']['部品']['k'] == {'name': 'K', 'remote': True, 'n': [2, 0, 0, 0], 'pages': {'P': 2}},
           '分けて読んだ数を足していない')
    ck(main([]) == 2, '引数が無いのに 2 でない')
    for m in bad:
        print(f'  NG: {m}')
    print('self-test: OK' if not bad else 'self-test: NG')
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
