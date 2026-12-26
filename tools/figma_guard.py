#!/usr/bin/env python3
"""**Figma を書き換える前と後の写しを取り、どこが変わったか・守る物は変わっていないかを出す**（#229・#231・2026-12-24）。

書き換えたあとに「前の値が無いので比べられない」が続き、本人が直した画面を AI が作り直しても、気づくのは本人だけでした。
この道具は、**数値と構造**の写しを前と後に取って比べます。画像は撮りません。Figma には何も書き込みません。鍵も要りません。

## 使い方

    figma_guard.py before --config design/figma-freshness.json --name ヘッダー直し --scope 12:3 --keep 12:9
    （出てきたスクリプトを、書いてあるとおりに use_figma へ渡す。戻りは写さなくてよい）
    figma_guard.py next   --config … --name ヘッダー直し    # 続きを出す。そろうと「前の写し」を保存する
    （ここで書き換える）
    figma_guard.py after  --config … --name ヘッダー直し    # 同じ範囲を、別の呼び出しで取り直す
    figma_guard.py next   --config … --name ヘッダー直し    # そろうと「後の写し」を保存して、結果を出す
    figma_guard.py check  --config … --name ヘッダー直し    # 結果だけ
    figma_guard.py list   --config …                        # 取ってある写しの一覧

    --scope  書き換える範囲の ID。--keep  変えてはいけない範囲の ID（この作業だけ）

## 守る一覧（いつも変えてはいけない物）

設定に `"figmaProtected": "figma-protected.json"` と書き、そのファイルに並べます。本人が会話で言ったら、AI が書きます。

    {"nodes": [{"id": "12:9", "name": "料金の画面", "said": "本人の言葉", "date": "2026-12-24", "allow": ["characters"]}]}

一覧の物は、名指ししなくても毎回写しに入ります。`allow` は、変わっても違反にしない欄です（無くてよい）。

## 何を違反にするか

守る物とその中の、**削除・作り直し（ID が変わった）・追加・値の上書き・並び順・置き場所**です。
外側の枠が隠された・透けたことも違反にします。守る物の外の変化は、並べるだけで落としません。

## 上書きの数え方

インスタンスの上書きは、2つの数を並べて出します。**「上書き 0」とだけは言いません。**

- **印**: Figma が「上書きした」と記録している欄の数（`overrides` の `overriddenFields`）。値が元の部品と同じでも残る
- **値が違う**: 印のうち、いまの値が元の部品の値と違う数。元の部品を読めない物は「比べられない」に数える

## 見ていない所

- 変数とスタイルの中身（どれを使っているかは見る）・プラグインが保存した値・ほかの値から Figma が計算した欄
- インスタンスの中は、欄ごとのハッシュで比べる。**変わったことと欄の名前は言えるが、中のどの節点かは言えない**
  （上書きになった変化は、節点の名前まで出る）
- 範囲の外（同じページ）は、名前・種類・位置・大きさをまとめて比べるだけ。別のページは見ない
- 守る物の上に別の物を重ねる・覆い（mask）や外側の枠で切り取ることは、守る物の違反にはならない（範囲の変化か、範囲の外の変化には出る）
- 外側の枠の**ぼかしと混ぜ方**（effects・blendMode）は、その枠が範囲に入っていないと、どこにも出ない
- **高さの揺れと、書き換えとの区別**。Figma は、同じ画面の高さを読むたびに少し違う値で返すことがある（2026-12-25 に実測）。
  守る物の高さと、それに押された縦の位置だけが違うときは、変わったとも変わっていないとも言わず「揺れの可能性」と名指しして 2 で止める
- インスタンスの中のインスタンスの差し替えは、中の子の ID が変わらなければ見えない
- 守る物の複製は「範囲の外の件数が増えた」にしか出ない。部品そのものを守っても、使っている側の差し替えは見えない
- 記録に残らない変更（本人の手作業・ほかの機体）は、誰がしたか分からない。変わったことは出る
- **書く前には止めない**。守る物に当たりそうな書き込みの前に確認を出すのは `figma_write_guard.py`（#255）

## 終了コード

    0  守る物は変わっていない（変わった所は、範囲の中だけ）
    1  守る物が変わった
    2  確かめられなかった（守る物の高さだけが違う・写しが無い・足りない・読めない欄がある・守る物の指定が無い・写しのあとに書き換えがある・
       前と後の間に、書き換えの跡も変化も無い）

書き換えの跡は、この機体の会話の記録から数えます。読むだけと言い切れる呼び出し（`_figma_reads.py`）は数えず、
言い切れない物は「書き換えたかもしれない」に数えます。
"""
import argparse
import datetime as dt
import json
import os
import re
import secrets
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _snapshot  # noqa: E402
import _utf8  # noqa: E402,F401
import figma_direct as D  # noqa: E402
from _figma_reads import reads_only  # noqa: E402
from figma_direct import NotSure, READ_ERRORS, dumps, h64, local, now, read_json, when  # noqa: E402

HERE = Path(__file__).resolve().parent
VOCAB = HERE.parent / 'vocab' / 'figma-properties.json'
#: 公式の一覧では「読まない」になっているが、書き換えの前後では見る欄
EXTRA = ('locked', 'vectorPaths', 'handleMirroring', 'key', 'devStatus', 'documentationLinks', 'sectionContentsHidden')
#: 器が別の読み方をする欄（置き場所と大きさ・元の部品・上書き）
ELSEWHERE = {'x', 'y', 'width', 'height', 'mainComponent', 'note'}
NAME_RX = re.compile(r'^[^\s/\\:.][^/\\:]{0,60}$')
#: 書き込まないと分かっている Figma の道具。**ここに無い物は、書き換えたかもしれないと数える**
READ_TOOL = re.compile(r'^(?:get_|search_|list_|download_|export_|whoami|create_session|save_file_version|add_code_connect|'
                       r'send_code_connect|send_feedback|set_comment)')
SHOWN = 40


# ── 設定と守る一覧 ──────────────────────────────────────────

def ids_ok(ids, what):
    bad = [i for i in ids if not isinstance(i, str) or not D.ID_RX.match(i)]
    if bad:
        raise NotSure(f'{what} の ID の形が違います: {bad}（12:34 の形で書く。URL の 12-34 は 12:34）')
    return list(dict.fromkeys(ids))


class Conf:
    def __init__(self, path):
        self.path = Path(path).resolve()
        try:
            conf = read_json(self.path)
            self.file_key = str(conf.get('fileKey') or '')
            listed, self.unread_ok = conf.get('figmaProtected'), conf.get('figmaUnreadOk') or {}
        except READ_ERRORS as e:
            raise NotSure(f'設定を読めません: {path}（{type(e).__name__}）') from e
        if not self.file_key or '{{' in self.file_key:
            raise NotSure('設定に fileKey がありません')
        if not isinstance(self.unread_ok, dict) or not all(isinstance(v, str) and v.strip() for v in self.unread_ok.values()):
            raise NotSure('figmaUnreadOk は {"欄の名前": "理由"} の形で書いてください')
        self.listed = self._listed(self.path.parent / listed) if listed else None

    @staticmethod
    def _listed(path):
        try:
            nodes = read_json(path)['nodes']
        except READ_ERRORS as e:
            raise NotSure(f'守る一覧を読めません: {path.name}（{type(e).__name__}）') from e
        if not isinstance(nodes, list) or not all(isinstance(n, dict) and n.get('name') and n.get('said') for n in nodes):
            raise NotSure(f'{path.name}: 1件ごとに id・name・said（本人の言葉）が要ります')
        ids = [n.get('id') for n in nodes]
        if len(ids_ok(ids, path.name)) != len(ids):
            raise NotSure(f'{path.name}: 同じ ID が2回あります')
        out = {}
        for n in nodes:
            allow = n.get('allow') or []
            if not isinstance(allow, list) or not all(isinstance(a, str) and a for a in allow):
                raise NotSure(f'{path.name}: allow は欄の名前の並びで書いてください（{n["id"]}）')
            out[n['id']] = {'name': n['name'], 'allow': sorted(allow)}
        return out


def fields():
    """読む欄。公式の型定義から作った一覧（vocab）が正。"""
    out = []
    for group, items in read_json(VOCAB).items():
        if not group.startswith('$') and group != 'layoutの別表現':
            for name, v in items.items():
                out += v['api'].split(' / ') if v.get('api') else [name]
    return [k for k in dict.fromkeys([*out, *EXTRA]) if k not in ELSEWHERE]


# ── 依頼と写し ─────────────────────────────────────────────

def home(conf, given=None):
    """写しの置き場。**作業ツリーを分けていても同じ場所**（監査が別の作業ツリーから見られるように）。"""
    if given:
        return Path(given).resolve()
    try:
        rel = _snapshot.text(conf.path.parent, 'rev-parse', '--git-common-dir')
    except _snapshot.SnapshotError as e:
        raise NotSure(f'写しの置き場を決められません（--state で渡せます）: {e}') from e
    return (conf.path.parent / rel).resolve() / 'harness-figma-guard' / conf.file_key


def reader():
    direct = (D.EXPORTERS / 'direct_read.js').read_text(encoding='utf-8')
    helpers = direct[direct.index('/** 64bit'):direct.index('/** 節点の置き場所')]
    return D.strip_js(helpers) + '\n' + D.strip_js((D.EXPORTERS / 'guard_read.js').read_text(encoding='utf-8'))


def known_readers():
    """この仕組みが出す、読むだけのスクリプトの本体。1行目（依頼）のほかが同じなら、書き換えではない。"""
    from figma_audit import script_body
    direct = D.strip_js((D.EXPORTERS / 'direct_read.js').read_text(encoding='utf-8'))
    return {x.strip() for x in (reader(), direct, D.exporter_core() + '\n' + direct, script_body())}


#: 手で貼って使う書き出し器（exporters/README.md）。頭に前置き（_preamble.js）を貼ることがある
PASTED = ('export_frames.js', 'export_components.js', 'export_variables.js')
#: 案件が書き換えてよいのは、`{{…}}` の所と、`const 名前 = 値;` の値だけ。**値は、字・数・並びだけ**（命令や変数の名前は書けない）
VALUE = r"""(?:'[^'\\\n]*'|"[^"\\\n]*"|-?\d+(?:\.\d+)?|\b(?:true|false|null|Infinity)\b|\b\w+(?=\s*:)|[\[\]{},:\s])+"""
SETTING = re.compile(rf'(const [A-Z][A-Z_]* = ){VALUE};(?:\s*//.*)?')
BLANK = re.compile(r'\{\{[^}]*\}\}')


def bare(code):
    """注釈だけの行・空行・字下げを落とした行の並び。**注釈の後ろに命令がある行は、そのまま残す。**"""
    out, inside = [], False
    for line in str(code).splitlines():
        s = line.strip()
        if inside or s.startswith('/*'):
            _, end, after = s.partition('*/') if inside else s[2:].partition('*/')
            inside, s = not end, after.strip()
        if s and not s.startswith('//'):
            out.append(s)
    return out


def pasted_rows():
    """書き出し器ごとの、行の並び [(行, 書き換えてよい所を含む形 | None)]"""
    pre, out = bare((D.EXPORTERS / '_preamble.js').read_text(encoding='utf-8')), []
    for name in PASTED:
        body = bare((D.EXPORTERS / name).read_text(encoding='utf-8'))
        for rows in (body, pre + body):
            out.append([(r, line_rx(r)) for r in rows])
    return out


def line_rx(row):
    m = SETTING.fullmatch(row)
    if m:
        return re.compile(re.escape(m.group(1)) + VALUE + r';(?:\s*//.*)?')
    if not BLANK.search(row):
        return None
    out, at = '', 0
    for m in BLANK.finditer(row):
        quoted = row[m.start() - 1:m.start()] == "'"
        out, at = out + re.escape(row[at:m.start()]) + (r"[^'\\\n]*" if quoted else r'\d+(?:\.\d+)?'), m.end()
    return re.compile(out + re.escape(row[at:]))


def is_pasted(code, shapes):
    """ハーネスの書き出し器を、設定の値だけを書き換えて貼った物か。1行でも違えば偽（書き換えかもしれない）。"""
    rows = bare(code)
    return any(len(rows) == len(shape) and all(r == want or rx is not None and rx.fullmatch(r) for r, (want, rx) in zip(rows, shape)) for shape in shapes)


def read_only(code, known):
    if not isinstance(code, str):
        return False
    head, _, body = code.replace('\r\n', '\n').strip().partition('\n')
    if not head.startswith('const REQ = ') or not head.endswith(';'):
        return False
    try:
        json.loads(head[len('const REQ = '):-1])
    except ValueError:
        return False
    return body.strip() in known


class Work:
    """1つの作業の、依頼と写し。"""

    def __init__(self, conf, name, state, roots):
        if not NAME_RX.match(name or ''):
            raise NotSure('--name に、作業の名前を1つ書いてください（/ と : は使えません）')
        self.conf, self.name, self.roots = conf, name, roots
        self.dir = home(conf, state) / name

    def saved(self, phase):
        p = self.dir / f'{phase}.json'
        if not p.exists():
            return None
        try:
            d = read_json(p)
            if d['hash'] != h64(dumps(d['chunks'])) or d['total'] != sum(len(c['items']) for c in d['chunks']):
                raise ValueError('中身が、取ったときと違います')
            when(d['first']), when(d['last'])
        except READ_ERRORS as e:
            raise NotSure(f'「{self.name}」の{LABEL[phase]}を読めません（{type(e).__name__}: {e}）') from e
        if d['fileKey'] != self.conf.file_key:
            raise NotSure(f'「{self.name}」の{LABEL[phase]}は、別の Figma ファイルの物です')
        return d

    def request(self):
        p = self.dir / 'request.json'
        if not p.exists():
            raise NotSure(f'「{self.name}」の写しの依頼がありません。figma_guard.py before から始めてください')
        try:
            d = read_json(p)
            when(d['created'])
            if d['phase'] not in LABEL or not isinstance(d['scripts'], list):
                raise ValueError('形が違います')
        except READ_ERRORS as e:
            raise NotSure(f'依頼の記録を読めません（{type(e).__name__}）') from e
        return d

    def write(self, name, doc):
        tmp = self.dir / (name + '.tmp')
        tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + '\n', encoding='utf-8', newline='\n')
        os.replace(tmp, self.dir / name)

    def ask(self, phase, plan):
        self.dir.mkdir(parents=True, exist_ok=True)
        for old in self.dir.glob('[0-9][0-9][0-9]-*.js'):
            old.unlink()
        req = {'phase': phase, 'nonce': secrets.token_hex(8), 'created': now().isoformat(), 'fileKey': self.conf.file_key,
               'plan': plan, 'scripts': []}
        self.add(req, 'index', ms=SPEND, start=0)
        self.write('request.json', req)
        self.show(req, {})

    def add(self, req, mode, **more):
        plan, seq = req['plan'], len(req['scripts']) + 1
        head = {'nonce': req['nonce'], 'seq': seq, 'mode': mode, 'ids': plan['ids'], 'fields': plan['fields'],
                'outside': plan['outside'], 'bytes': D.CHUNK_BYTES, **more}
        code = f'const REQ = {dumps(head)};\n{reader()}\n'
        if len(code) > D.CODE_LIMIT:
            raise NotSure(f'スクリプトが長すぎます（{len(code)} 字）。範囲を分けて、別の --name で取ってください')
        file = f'{seq:03d}-{phase_mode(req["phase"], mode)}.js'
        (self.dir / file).write_text(code, encoding='utf-8', newline='\n')
        req['scripts'].append({'seq': seq, 'mode': mode, 'file': file, 'sha': D.code_sha(code), 'args': more})

    def show(self, req, got):
        todo = [s for s in alive(req) if 'data' not in got.get(s['seq'], {})]
        print(f'次の {len(todo)} 本を、**1本ずつ、中身を1字も変えずに** use_figma の code に渡してください'
              f'（fileKey は {req["fileKey"]}）。読むだけのスクリプトです。戻りを写す必要はありません:')
        for s in todo:
            why = got.get(s['seq'], {}).get('problem')
            print(f'  {self.dir / s["file"]}' + (f'（前の戻りは使えません: {why}）' if why else ''))
        late = [s['file'] for s in todo if got.get(s['seq'], {}).get('late')]
        if late:
            print(f'  Figma の時間の上限で止まりました（{"、".join(late)}）。もう1回渡しても止まるなら、くり返さずに、'
                  '**--scope を画面1つ・その中の枠1つまで小さくして、別の --name で分けて取ってください**')
        if any(got.get(s['seq'], {}).get('failed') and s['file'] not in late for s in todo):
            print('  Figma の一時的な失敗（An unexpected error occurred・502 など）なら、**同じファイルをもう1回そのまま渡せば通ります**')
        print(f'渡し終わったら figma_guard.py next --name {self.name} を回してください')

    def collect(self, req):
        class Holder:
            data = req
        return D.collect(Holder, self.roots)

    def others(self, since, until=None):
        """この Figma ファイルへの、読むだけとは言えない呼び出しの時刻。**ほかの会話の物も数える。**"""
        known, shapes, seen, out = known_readers(), pasted_rows(), {}, []

        def reads(code):
            if code not in seen:
                seen[code] = read_only(code, known) or is_pasted(code, shapes) or reads_only(code)
            return seen[code]
        for log in D.transcript_files(self.roots, since):
            with open(log, encoding='utf-8', errors='replace') as lines:
                for line in lines:
                    if self.conf.file_key not in line or '"tool_use"' not in line:
                        continue
                    try:
                        d = json.loads(line)
                        at, blocks = when(d['timestamp']), d['message']['content']
                    except READ_ERRORS:
                        continue
                    for b in blocks if isinstance(blocks, list) else []:
                        if not isinstance(b, dict) or b.get('type') != 'tool_use':
                            continue
                        given, tool = b.get('input') or {}, str(b.get('name')).rsplit('__', 1)[-1]
                        if self.conf.file_key not in dumps(given) or 'igma' not in str(b.get('name')) and 'fileKey' not in given:
                            continue
                        if READ_TOOL.match(tool) or tool == 'use_figma' and isinstance(given.get('code'), str) and reads(given['code']):
                            continue
                        if at >= since and (until is None or at <= until):
                            out.append(at)
        return sorted(out)

    def earlier(self, first):
        """前の写しより前に、同じファイルを書き換えた跡があれば言う。書き換えたあとの状態を「前」と呼ばないため。"""
        past = self.others(first - EARLIER, first)
        if past:
            print(f'**注意**: 前の写しを取る前の {int(EARLIER.total_seconds() // 3600)} 時間に、この Figma ファイルを書き換えたかもしれない呼び出しが {len(past)} 回あります'
                  f'（{local(past[0])}〜{local(past[-1])}）。**その書き換えは、比べた結果に出ません。**この作業の書き換えなら、「前」とは言えません。'
                  '**この行を、完了レポートにそのまま写してください**')

    def index(self, req, got):
        """目次（束の切れ目）を読み終えたら、1つにまとめて返す。足りなければ、続きのスクリプトを出して None。"""
        asked = [s for s in alive(req) if s['mode'] == 'index']
        last = asked[-1]
        mine = got.get(last['seq'], {})
        start, ms = last['args'].get('start', 0), last['args'].get('ms') or SPEND
        if mine.get('late'):
            # Figma が時間切れで止めた。1本にかける時間を半分にして、同じ所からやり直す（分け方は自動で決まる）
            if ms <= LEAST:
                raise NotSure(f'Figma の時間の上限で止まります（{last["file"]}）。1本をこれ以上は短くできません。'
                              '--scope を画面1つ・その中の枠1つまで小さくして、別の --name で分けて取ってください。--skip-outside を付けると、範囲の外の分が減ります')
            last['dead'] = True
            self.add(req, 'index', ms=ms // 2, start=start)
            self.write('request.json', req)
            print(f'Figma の時間の上限で止まりました。1本にかける時間を {ms // 2000} 秒までに減らしたスクリプトに替えます（{last["file"]} はもう使いません）')
            self.show(req, got)
            return None
        if any('data' not in got.get(s['seq'], {}) for s in asked):
            self.show(req, got)
            return None
        parts = [got[s['seq']]['data'] for s in asked]
        head = {**parts[-1], 'chunks': [c for p in parts for c in p['chunks']]}
        if any((p['total'], p['missing'], p['file']) != (head['total'], head['missing'], head['file']) for p in parts):
            raise NotSure(f'目次を読んでいる途中で Figma が動きました。{req["phase"]} からやり直してください')
        if head.get('next') is None or head['missing'] and req['phase'] == 'before':
            return head
        if head['next'] <= start and head['total'] and not parts[-1]['chunks']:
            raise NotSure('目次の続きが進みません。やり直してください')
        self.add(req, 'index', ms=ms, start=head['next'])
        self.write('request.json', req)
        if head['next'] < head['total']:
            self.forecast(req, round(len(head['chunks']) * head['total'] / head['next']), len(asked) * (head['total'] / head['next'] - 1))
        self.show(req, got)
        return None

    def forecast(self, req, rows, more=0):
        """**書き換える前に**、最後まで何本かかるかを言う。続きと、書き換えたあとの写しの分も入れる。"""
        done = sum(s['mode'] == 'index' for s in alive(req))
        one = done + round(more) + rows
        text = f'本数の{"目安" if more else "見込み"}: {LABEL[req["phase"]]}に全部で{"およそ" if more else ""} {one} 本（目次 {done + round(more)}・中身 {rows}）'
        if req['phase'] == 'before':
            text += f'。書き換えたあとの写しも同じくらいかかるので、合わせておよそ {one * 2} 本です。多ければ、まだ何も書き換えていないので、--scope を小さくして別の --name で始め直せます'
        print(text)

    def advance(self):
        """読めた所まで進める。写しを保存したら True。"""
        req = self.request()
        phase = req['phase']
        if self.saved(phase):
            return True
        got, notes = self.collect(req)
        for n in notes:
            print(f'注意: {n}')
        head = self.index(req, got)
        if head is None:
            return False
        if head['missing'] and phase == 'before':
            raise NotSure(f'Figma に無い ID があります: {"、".join(head["missing"])}。守る一覧か --scope・--keep を直して、before からやり直してください')
        ends = [c[1] for c in head['chunks']]
        if head['total'] != (ends[-1] if ends else 0) or [c[0] for c in head['chunks']] != [0, *ends][:len(ends)]:
            raise NotSure('写しの束が続いていません。やり直してください')
        if not head['total'] and phase == 'before':
            raise NotSure('写す物が 0 件です。範囲の ID を確かめてください')
        if not any(s['mode'] == 'rows' for s in alive(req)) and head['chunks']:
            for start, end, *_ in head['chunks']:
                self.add(req, 'rows', start=start, end=end)
            self.write('request.json', req)
            self.forecast(req, len(head['chunks']))
        if any('data' not in got.get(s['seq'], {}) for s in alive(req)):
            self.show(req, got)
            return False
        chunks, shaky = [], []
        for s, (start, end, want, loose) in zip([s for s in alive(req) if s['mode'] == 'rows'], head['chunks']):
            d = got[s['seq']]['data']
            if d['start'] != start or len(d['items']) != end - start or d['total'] != head['total']:
                raise NotSure(f'{s["file"]}: 読んでいる途中で Figma が動いたか、戻りが欠けています。{phase} からやり直してください')
            # 束の中身は1回の計算でそろう。高さだけが束の切れ目を決めたときと違うなら、止めずに、揺れとして残す
            if h64(dumps([d['pool'], d['items']])) == want:
                pass
            elif loose_hash(d['pool'], d['items']) == loose:
                shaky.append(f'{d["items"][0][2]}（{d["items"][0][0]}）から {end - start} 個の中')
            else:
                raise NotSure(f'{s["file"]}: 読んでいる途中で Figma が動いたか、戻りが欠けています。{phase} からやり直してください')
            chunks.append({'pool': d['pool'], 'items': d['items']})
        times = [got[s['seq']]['at'] for s in alive(req)]
        moved = self.others(when(req['created']), max(times))
        if moved:
            raise NotSure(f'{LABEL[phase]}を取り終える前に、読むだけとは言えない Figma の呼び出しが {len(moved)} 回あります（{local(moved[0])}）。'
                          f'写しに書き換えが混ざった疑いがあるので、{phase} からやり直してください')
        self.write(f'{phase}.json', {'fileKey': self.conf.file_key, 'file': head['file'], 'plan': req['plan'], 'first': min(times).isoformat(),
                                     'last': max(times).isoformat(), 'total': head['total'], 'missing': head['missing'],
                                     'outside': head['outside'], 'hash': h64(dumps(chunks)), 'chunks': chunks, 'shaky': shaky})
        print(f'{LABEL[phase]}を保存しました: {head["total"]} 個（fileKey {self.conf.file_key}・{local(min(times))}〜{local(max(times))}）')
        if phase == 'before':
            self.earlier(min(times))
        return True


#: 目次の1本にかけてよい時間（ミリ秒）と、時間切れのたびに半分にしていく下限。**Figma の時間の上限は公開されていない**ので、短めに始める
SPEND, LEAST = 8000, 1000


def alive(req):
    return [s for s in req['scripts'] if not s.get('dead')]


#: 前の写しの前を、どこまでさかのぼって見るか
EARLIER = dt.timedelta(hours=24)
LABEL = {'before': '前の写し', 'after': '後の写し'}


def phase_mode(phase, mode):
    return f'{phase}-{mode}'


# ── 比べる ────────────────────────────────────────────────

#: インスタンスの中の欄のうち、器が自分で付けた名前
INSIDE = {'node': '名前か種類', 'box': '横の位置か幅', 'tall': '高さか縦の位置'}


#: 上書きの一覧のうち、高さと縦の位置（guard_read.js の TALL と同じ）
OVER_TALL = ('height', 'y')


def loose_hash(pool, items):
    """高さと縦の位置を外したハッシュ（guard_read.js の looseOf と同じ）。高さだけの違いを、ほかの変更と分けるためだけに使う。"""
    out = []
    for i, parent, name, kind, x, _, w, _, f in items:
        fields = dict(pool[f])
        if isinstance(fields.get('inside'), dict) and 'tall' in fields['inside']:
            fields['inside'] = {k: v for k, v in fields['inside'].items() if k != 'tall'}
        if isinstance(fields.get('overrides'), dict) and 'marks' in fields['overrides']:
            o = {k: v for k, v in fields['overrides'].items() if k not in ('tall', 'differ')}
            if isinstance(o['list'], list):
                o['list'] = [x[:3] if x[2] in OVER_TALL else x for x in fields['overrides']['list']]
            fields['overrides'] = o
        out.append([i, parent, name, kind, x, w, fields])
    return h64(dumps(out))


#: 高さが変わると一緒に変わる欄（tall は、インスタンスの中の子の高さと縦の位置）
TALL = {'height', 'y', 'tall'}


def only_height(old, new, changes):
    """ID ごとの違いのうち、**高さの揺れかもしれない物**。Figma は、同じ画面の高さを読むたびに少し違う値で返すことがある（2026-12-25）。

    縦の位置だけの違いは、同じ親の中のどれか（親も入れる）の高さが変わっているときだけ。何の高さも変わらずに動いた物は、動かされた物。
    """
    tall = {i for i, c in changes.items() if {f for f, _ in c} & {'height', 'tall'}}
    near = {old[i]['parent'] for i in tall} | tall
    return {i for i, c in changes.items() if c and {f for f, _ in c} <= TALL
            and (i in tall or old[i]['parent'] in near) and old[i]['parent'] == new[i]['parent']}


def tree(doc):
    """{ID: 節点}。並びは、写したときの順。"""
    out, order = {}, []
    for c in doc['chunks']:
        for i, parent, name, kind, x, y, w, h, f in c['items']:
            order.append(i)
            out[i] = {'id': i, 'parent': order[parent] if parent >= 0 else None, 'name': name, 'type': kind,
                      'f': {'x': x, 'y': y, 'width': w, 'height': h, **c['pool'][f]}, 'kids': []}
            if parent >= 0:
                out[order[parent]]['kids'].append(i)
    return out


def under(nodes, keep):
    """{ID: 守る物の ID（いちばん内側）}"""
    out = {}
    for i, n in nodes.items():
        out[i] = i if i in keep else out.get(n['parent'])
    return out


def marks(f):
    o = f.get('overrides')
    return o if isinstance(o, dict) and 'marks' in o else None


def over_changes(old, new):
    """上書きの一覧どうしの違い [(欄, 文)]。一覧がハッシュになっていれば、どれが変わったかは言えない。"""
    p, q = (marks(x) or {'list': []} for x in (old, new))
    a, b = p['list'], q['list']
    # 長い一覧は、高さの上書き（tall）だけを分けてある
    far = [('height', f'上書きの高さ: {short(p.get("tall"))} → {short(q.get("tall"))}')] if p.get('tall') != q.get('tall') else []
    if not isinstance(a, list) or not isinstance(b, list):
        return far + ([('overrides', '上書きの一覧が変わった（長いのでハッシュで比べました）')] if a != b else [])
    a, b = ({(x[0], x[2]): x for x in y} for y in (a, b))
    out = []
    for k in sorted(set(a) | set(b)):
        p, q = a.get(k), b.get(k)
        if p != q:
            where = (q or p)[1] if k[0] else 'インスタンス自身'
            out.append((k[1], f'上書き {where} の {k[1]}: {short(p[4]) if p else "印なし"} → {short(q[4]) if q else "印なし"}'))
    return far + out


def short(v):
    if isinstance(v, dict) and '#' in v:
        return f'{v["head"]}…（長いのでハッシュで比べました）'
    t = '（なし・既定）' if v is None else dumps(v)
    return t if len(t) <= 100 else t[:100] + '…'


def field_changes(old, new):
    """[(欄, 文)]"""
    out = []
    if old['name'] != new['name']:
        out.append(('name', f'名前: {old["name"]} → {new["name"]}'))
    if old['type'] != new['type']:
        out.append(('type', f'種類: {old["type"]} → {new["type"]}'))
    if old['parent'] != new['parent']:
        out.append(('parent', f'親: {old["parent"]} → {new["parent"]}'))
    stay = [i for i in old['kids'] if i in set(new['kids'])]
    if stay != [i for i in new['kids'] if i in set(old['kids'])]:
        out.append(('order', '子の並び順（重なりの順）が変わった'))
    a, b = old['f'], new['f']
    for k in sorted(set(a) | set(b)):
        if a.get(k) == b.get(k) or k in ('unread', 'insideUnread'):
            continue
        if k == 'overrides':
            listed = over_changes(a, b)
            out += listed or [(k, '上書きの一覧が変わった（長いのでハッシュで比べました）')]
        elif k == 'inside' and all(isinstance(x.get(k) or {}, dict) and '#' not in (x.get(k) or {}) for x in (a, b)):
            p, q = a.get(k) or {}, b.get(k) or {}
            out += [(g, f'インスタンスの中の {INSIDE.get(g, g)} が変わった') for g in sorted(set(p) | set(q)) if p.get(g) != q.get(g)]
        elif k == 'up':
            out.append((k, f'外側の枠（置き場所・表示・透け）: {short(a.get(k))} → {short(b.get(k))}'))
        else:
            out.append((k, f'{k}: {short(a.get(k))} → {short(b.get(k))}'))
    return out


def compare(before, after, keep):
    """(違反, 範囲の中の変化, 見ていない物, 高さだけが違う守る物)。keep は {ID: {name, allow}}。"""
    old, new = tree(before), tree(after)
    pa, pb = under(old, keep), under(new, keep)
    red, plain, unsure, maybe = [], [], [], []
    changes = {i: field_changes(n, new[i]) for i, n in old.items() if i in new}
    shaky = only_height(old, new, changes)
    fresh = [i for i in new if i not in old]

    def label(n):
        return f'{n["name"]}（{n["type"]} {n["id"]}）'

    def put(owner, ident, kind, text, fields=()):
        ((maybe if ident in shaky else red) if owner else plain).append({'id': ident, 'owner': owner, 'kind': kind, 'text': text, 'fields': list(fields)})

    for i, n in old.items():
        owner = pa[i] or pb.get(i)      # 守る物の中へ、外から移した物も
        if i not in new:
            if n['parent'] is not None and n['parent'] not in new and pa[n['parent']] == owner:
                continue        # 親ごと消えた。数は親の行に書く（守る物は、外側ごと消えても必ず書く）
            count, todo = 0, list(n['kids'])
            while todo:
                k = todo.pop()
                count += k not in new
                todo += old[k]['kids']
            inside = f'・中の {count} 個も' if count else ''
            twin = [j for j in fresh if (new[j]['name'], new[j]['type']) == (n['name'], n['type'])]
            if twin:
                put(owner, i, '作り直し', f'{label(n)} が消えて、同じ名前の {"・".join(twin[:3])} ができています{inside}')
            else:
                put(owner, i, '削除', f'{label(n)} が消えました（削除か、範囲の外への移動）{inside}')
            continue
        changed = changes[i]
        allow = set(keep[owner]['allow']) if owner else set()
        for ok in (False, True):
            part = [c for c in changed if (c[0] in allow) == ok]
            if part:
                put(None if ok else owner, i, '変更' if not (owner and not ok) else '上書き',
                    f'{label(new[i])}{"（一覧の allow で許した欄）" if ok else ""}{"（高さか縦の位置だけ。**揺れの可能性**）" if i in shaky else ""}: ' + '／'.join(t for _, t in part), [f for f, _ in part])
    for i in fresh:
        n = new[i]
        if n['parent'] in new and n['parent'] not in old:
            continue            # 親ごと増えた
        put(pb[i], i, '追加', f'{label(n)} が増えました（中の {sum(1 for j in fresh if _inside(new, j, i))} 個も）')
    for side, nodes, own in (('前', old, pa), ('後', new, pb)):
        for i, n in nodes.items():
            bad = [*n['f'].get('unread', []), *(f'中の {k}' for k in n['f'].get('insideUnread', []))]
            m = marks(n['f'])
            if bad:
                unsure.append((own[i], side, label(n), bad))
            if m and m['unknown']:
                unsure.append((None, side, label(n), [f'元の部品と比べられない上書き {m["unknown"]} 件']))
    return red, plain, unsure, maybe


def _inside(nodes, i, top):
    p = nodes[i]['parent']
    while p is not None:
        if p == top:
            return True
        p = nodes[p]['parent']
    return False


def count_marks(nodes, ids):
    out = {'marks': 0, 'differ': 0, 'unknown': 0}
    for i in ids:
        m = marks(nodes[i]['f'])
        for k in out:
            out[k] += m[k] if m else 0
    return out


def report(work):
    conf = work.conf
    before = work.saved('before')
    if before is None:
        raise NotSure(f'「{work.name}」の**前の写しがありません**。書き換える前に figma_guard.py before で取ります。'
                      'もう書き換えたなら、前の状態とは比べられません')
    after = work.saved('after')
    if after is None:
        raise NotSure(f'「{work.name}」の後の写しがありません。figma_guard.py after で、同じ範囲を取り直してください')
    if after['plan'] != before['plan']:
        raise NotSure('前と後で、読んだ範囲か欄が違います。after からやり直してください')
    if when(after['first']) <= when(before['last']):
        raise NotSure('後の写しが、前の写しより古い時刻です')
    plan = before['plan']
    keep = plan['keep']
    red, plain, unsure, maybe = compare(before, after, keep)
    old, new = tree(before), tree(after)
    work.write('diff.json', {'keep': red, 'maybe': maybe, 'scope': plain, 'unread': unsure})
    print(f'「{work.name}」（fileKey {after["fileKey"]}）: 前 {before["total"]} 個（{local(when(before["first"]))}）→ 後 {after["total"]} 個（{local(when(after["first"]))}）')
    between = work.others(when(before['last']), when(after['first']))
    print(f'  前と後の間に、この機体の会話から Figma を書き換えたかもしれない呼び出し: {len(between)} 回')
    work.earlier(when(before['first']))
    stop = []
    if not between and not red and not plain and not maybe and [x[2:] for x in before['outside']] == [x[2:] for x in after['outside']]:
        stop.append('**比べる書き換えがありません。**前の写しと後の写しの間に、書き換えの跡も、変わった所も1つもありません。'
                    '前の写しを、書き換えたあとに取った疑いがあります。前の状態とは比べられていません')
    if maybe:
        stop.append(f'守る物の高さか縦の位置だけが違います（{len(maybe)} 件・**揺れの可能性**）。Figma は同じ画面の高さを読むたびに少し違う値で返すことがあり、'
                    '書き換えたのとは区別できません。after --redo で取り直してください。前の写しと同じ値が出れば揺れ、何度取り直しても同じ違いなら書き換えです')
    for side, doc in (('前', before), ('後', after)):
        if doc.get('shaky'):
            print(f'  {side}の写しを取る間に、高さが読むたびに違う値で返りました（**揺れの可能性**）: ' + '・'.join(doc['shaky'][:5]) + (f' ほか {len(doc["shaky"]) - 5} 件' if len(doc['shaky']) > 5 else ''))
    # 守る物
    if not keep:
        stop.append('守る物の指定がありません（--keep か、設定の figmaProtected の一覧）。「守る範囲は不変か」は言えません')
    listed = conf.listed or {}
    was = {i: k for i, k in keep.items() if k['listed']}
    if {i: k['allow'] for i, k in was.items()} != {i: k['allow'] for i, k in listed.items()}:
        stop.append('前の写しを取ったあとに、守る一覧（ID か allow）が変わっています。結果は前の写しのときの一覧で出しました')
    # 読めなかった欄
    known, closed = set(), []
    for owner, side, name, what in unsure:
        for w in what:
            field = w.removeprefix('中の ')
            if field in conf.unread_ok:
                known.add(field)
            elif owner:
                closed.append(f'{side}の {name}: {w}')
    if known:
        print('  読めないと宣言した欄（figmaUnreadOk）: ' + '、'.join(f'{k}（{conf.unread_ok[k]}）' for k in sorted(known)))
    if closed:
        stop.append(f'守る物の中に、読めなかった欄があります（{len(closed)} 件）: ' + '、'.join(closed[:5]) + (' ほか' if len(closed) > 5 else ''))
    loose = [u for u in unsure if not u[0]]
    if loose:
        print(f'  読めなかった・比べられなかった物（守る物の外と、上書きの比べ）: {len(loose)} 件。例: {loose[0][1]}の {loose[0][2]} の {"、".join(loose[0][3][:3])}')
    later = work.others(when(after['last']) + dt.timedelta(microseconds=1))
    if later:
        stop.append(f'後の写しのあとに、書き換えたかもしれない呼び出しが {len(later)} 回あります（{local(later[0])}〜）。その分は見ていません。'
                    '別の --name で取り直すか、after --redo で後の写しだけを取り直してください')
    # 上書きの数え方
    owned = [x for x in ((nodes, [i for i, o in under(nodes, keep).items() if o]) for nodes in (old, new))]
    for title, (a, b) in (('守る物の中', owned), ('写した範囲の全部', [(old, list(old)), (new, list(new))])):
        p, q = count_marks(*a), count_marks(*b)
        print(f'  インスタンスの上書き・{title}: 印 {p["marks"]} → {q["marks"]}／うち値が元の部品と違う {p["differ"]} → {q["differ"]}／比べられない {p["unknown"]} → {q["unknown"]}')
    print('    （印＝Figma が「上書きした」と記録した欄の数。値が元の部品と同じでも数える。欄の一覧は list --name で出ます）')
    # 範囲の中
    print(f'  変わった物（守る物の外）: {len(plain)} 件')
    lines(plain)
    # 範囲の外
    if not plan['outside']:
        print('  範囲の外は見ていません（--skip-outside）')
    for (pid, name, n, h, *loose), (_, _, n2, h2, *loose2) in zip(before['outside'], [*after['outside'], *[(0, 0, None, None)] * len(before['outside'])]):
        if n2 is None:
            print(f'  範囲の外（ページ「{name}」）: 後の写しにありません')
        else:
            print(f'  範囲の外（ページ「{name}」・名前と位置と大きさだけ）: ' + ('変わっていません' if (n, h) == (n2, h2) else f'{"高さか縦の位置だけが違います（**揺れの可能性**。" if loose and loose == loose2 else "**変わっています**（"}{n} 個 → {n2} 個。どれかは分かりません）'))
    print('  見ていない所: 変数とスタイルの中身・プラグインが保存した値・別のページ・インスタンスの中のどの節点か')
    # 結論
    print(f'守る物: {len(keep)} 件（中まで入れて 前 {len(owned[0][1])} 個 → 後 {len(owned[1][1])} 個）')
    for i, k in keep.items():
        mine, tall = ([r for r in x if r['owner'] == i] for x in (red, maybe))
        print(f'  - {k["name"]}（{i}）: ' + (f'**変わっています（{len(mine)} 件）**' if mine else f'高さか縦の位置だけが違います（{len(tall)} 件・**揺れの可能性**）' if tall else '違いは見つかりません'))
        lines([*mine, *tall], '    ')
    for s in stop:
        print(f'**確かめられていない**: {s}', file=sys.stderr)
    if red:
        print(f'**守る物が変わっています（{len(red)} 件）。**前の値は {work.dir / "before.json"} にあります。直し方は本人に確かめてください')
        return 1
    if stop:
        return 2
    print('**守る物は変わっていません**（上の「見ていない所」を除く）')
    return 0


def lines(rows, pad='  '):
    for r in rows[:SHOWN]:
        print(f'{pad}- {r["kind"]}: {r["text"]}')
    if len(rows) > SHOWN:
        print(f'{pad}- ほか {len(rows) - SHOWN} 件（全部は diff.json にあります）')


# ── 命令 ─────────────────────────────────────────────────

def show_list(work_dir, conf, name, roots):
    if name:
        w = Work(conf, name, work_dir, roots)
        doc = w.saved('after') or w.saved('before')
        if doc is None:
            raise NotSure(f'「{name}」の写しがありません')
        nodes = tree(doc)
        t = count_marks(nodes, nodes)
        print(f'インスタンスの上書き: 印 {t["marks"]}・うち値が元の部品と違う {t["differ"]}・比べられない {t["unknown"]}')
        for n in nodes.values():
            m = marks(n['f'])
            if not m or not m['marks']:
                continue
            print(f'- {n["name"]}（{n["id"]}）: 印 {m["marks"]}・違う {m["differ"]}')
            if not isinstance(m['list'], list):
                print('    一覧が長いので、写しにはハッシュしかありません')
                continue
            for path, node, field, same, v in m['list']:
                print(f'    {node if path else "インスタンス自身"} の {field}: {"元と同じ値" if same else "比べられない" if same is None else short(v)}')
        return 0
    base = home(conf, work_dir)
    names = sorted(p.name for p in base.iterdir() if p.is_dir()) if base.is_dir() else []
    print(f'取ってある写し: {len(names)} 件' + ('' if names else '（**まだ1つもありません**。書き換える前に before で取ります）'))
    for n in names:
        w = Work(conf, n, work_dir, roots)
        try:
            docs = {p: w.saved(p) for p in LABEL}
            print(f'- {n}: ' + '・'.join(f'{LABEL[p]} {local(when(d["first"])) if d else "なし"}' for p, d in docs.items()))
        except NotSure as e:
            print(f'- {n}: **読めません**（{e}）')
    return 0


def run(a):
    conf = Conf(a.config)
    if a.cmd == 'list':
        return show_list(a.state, conf, a.name, a.transcript)
    work = Work(conf, a.name, a.state, a.transcript)
    if a.cmd == 'before':
        if work.saved('before'):
            raise NotSure(f'「{a.name}」の前の写しは、もうあります。**上書きしません**（書き換えたあとの状態が「前」になるため）。別の --name を付けてください')
        scope, mine = ids_ok(a.scope, '--scope'), ids_ok(a.keep, '--keep')
        if not scope and not mine:
            raise NotSure('--scope（書き換える範囲の ID）が要ります')
        listed = conf.listed or {}
        keep = {i: {'name': '--keep で指定', 'allow': [], 'listed': False} for i in mine}
        keep.update({i: {**k, 'listed': True} for i, k in listed.items()})
        for i in scope:
            if i in keep:
                print(f'注意: 書き換える範囲の {i} は、守る物「{keep[i]["name"]}」そのものです。変えると違反になります')
        if conf.listed is None:
            print('注意: 守る一覧（設定の figmaProtected）はありません。この作業の --keep だけを見ます')
        work.ask('before', {'ids': list(dict.fromkeys([*scope, *keep])), 'keep': keep, 'fields': fields(), 'outside': not a.skip_outside})
        return 0
    if a.cmd == 'after':
        before = work.saved('before')
        if before is None:
            raise NotSure(f'「{a.name}」の**前の写しがありません**。前の状態とは比べられません')
        if work.saved('after'):
            if not a.redo:
                raise NotSure('後の写しは、もうあります。取り直すなら --redo を付けてください')
            (work.dir / 'after.json').unlink()
        work.ask('after', before['plan'])
        return 0
    if a.cmd == 'next':
        if not work.advance():
            return 2
        if work.request()['phase'] == 'before':
            print(f'書き換えてよい状態です。終わったら figma_guard.py after --name {a.name} を回してください')
            return 0
    return report(work)


def main(argv=None):
    ap = argparse.ArgumentParser(description='Figma を書き換える前と後の写しを取り、変わった所と守る物を比べる')
    ap.add_argument('cmd', nargs='?', choices=('before', 'after', 'next', 'check', 'list'))
    ap.add_argument('--config', type=Path)
    ap.add_argument('--name', help='作業の名前（写しの名前になる）')
    ap.add_argument('--scope', nargs='*', default=[], help='書き換える範囲の ID')
    ap.add_argument('--keep', nargs='*', default=[], help='この作業で変えてはいけない範囲の ID')
    ap.add_argument('--skip-outside', action='store_true', help='範囲の外（同じページ）を見ない。大きいページで時間切れになるとき')
    ap.add_argument('--redo', action='store_true', help='after: 後の写しを取り直す')
    ap.add_argument('--state', type=Path, help='写しの置き場（既定は .git の中）')
    ap.add_argument('--transcript', type=Path, action='append', help='会話の記録（既定は ~/.claude/projects）')
    ap.add_argument('--self-test', action='store_true')
    a = ap.parse_args(argv)
    if a.self_test:
        return self_test()
    if not a.cmd or not a.config:
        print('before・after・next・check・list のどれかと、--config が要ります', file=sys.stderr)
        return 2
    try:
        return run(a)
    except NotSure as e:
        print(f'**確かめられませんでした**: {e}', file=sys.stderr)
        return 2
    except READ_ERRORS as e:
        print(f'**確かめられませんでした**: 読み取りか写しの形が違います（{type(e).__name__}: {e}）', file=sys.stderr)
        return 2


# ── 自己試験 ────────────────────────────────────────────────
# 本物の器（JavaScript）で写しを作る試験は attack/figma_guard_test.mjs。ここは、写しのそろい方と比べ方を見る

class FakeFigma:
    """見本の Figma。nodes は {ID: [親, 名前, 種類, 欄]}（並びが描く順）。"""

    def __init__(self):
        self.nodes = {
            '1:1': [None, '画面', 'FRAME', {'width': 300}],
            '1:2': ['1:1', '見出し', 'TEXT', {'characters': 'こんにちは'}],
            '1:3': ['1:1', '料金', 'FRAME', {'fills': 'A'}],
            '1:4': ['1:3', '値段', 'TEXT', {'characters': '100円'}],
            '1:5': ['1:3', 'ボタン', 'INSTANCE', {'overrides': {'marks': 2, 'differ': 0, 'unknown': 0, 'list': [
                ['2:1', '字', 'characters', True, 'OK'], ['2:1', '字', 'fills', True, 'A']]}, 'inside': {'characters': 'aa', 'fills': 'bb'}}],
            '1:6': ['1:1', '下の帯', 'FRAME', {}]}
        self.outside, self.size = [['0:1', 'ページ', 5, 'h1']], 2

    def walk(self, ids):
        order, at = [], {}

        def enter(i, parent):
            if i in at or i not in self.nodes:
                return
            at[i] = len(order)
            order.append((i, parent))
            for j, n in self.nodes.items():
                if n[0] == i:
                    enter(j, at[i])
        for nested in (False, True):
            for i in ids:
                p, inner = self.nodes.get(i, [None])[0], False
                while p:
                    inner, p = inner or p in ids, self.nodes[p][0]
                if inner == nested:
                    enter(i, -1)
        return order

    def run(self, req):
        order = self.walk(req['ids'])

        def pack(a, b):
            pool, items = [], []
            for i, parent in order[a:b]:
                _, name, kind, f = self.nodes[i]
                pool.append({k: v for k, v in f.items() if k not in ('x', 'y', 'width', 'height')})
                items.append([i, parent, name, kind, *(f.get(k, 0) for k in ('x', 'y', 'width', 'height')), len(pool) - 1])
            return pool, items
        base = {'nonce': req['nonce'], 'seq': req['seq'], 'mode': req['mode'], 'file': '見本', 'total': len(order)}
        if req['mode'] == 'rows':
            pool, items = pack(req['start'], req['end'])
            return {**base, 'start': req['start'], 'pool': pool, 'items': items}
        cuts = [(a, min(a + self.size, len(order))) for a in range(0, len(order), self.size)]
        return {**base, 'missing': [i for i in req['ids'] if i not in self.nodes], 'outside': self.outside if req['outside'] else [],
                'chunks': [[a, b, h64(dumps(list(pack(a, b)))), loose_hash(*pack(a, b))] for a, b in cuts]}


READING = [
    'const n = await figma.getNodeByIdAsync("1:2"); return n.characters',
    'const out = {}; for (const n of figma.currentPage.findAll(x => x.type === "TEXT")) { out[n.id] = n.fills; } return out',
    'const o = {id: 1}\no.fills = [1]\nreturn JSON.stringify(o)',
    'const f = (n, d) => { const e = {}; e.name = n.name; return d ? e : f(n, 1) }; return figma.root.children.map(p => f(p, 0))',
    'let i = 0; i++; i += 2; let s = ""; s += `${figma.root.name} / ${i}`; return s',
    'await figma.setCurrentPageAsync(figma.root.children[1]); return figma.currentPage.name',
    'const r = /[/"]remove\\(/.test(figma.root.name); return r // n.remove()',
    'return "n.remove()"', 'const {width, height} = figma.root.children[0]; return width / height / 2',
    'const m = new Map(); m.set("a", 1); m.delete("a"); return [...m.keys()]',
    'const seen = {}; (seen["a"] = seen["a"] || []).push(1); return Object.assign({}, seen)',
    'const n = figma.root; return n?.children?.[0]?.name ?? null']
WRITING = [
    'n.remove()', 'const n = await figma.getNodeByIdAsync("1:2"); n.characters = "x"', 'const n = figma.root.children[0]; n["name"] = "x"', 'n.x += 1', 'n.x++', '++n.x',
    'const o = {n: node}; o.n.visible = false', 'const o = {}; for (const o of list) { o.name = "x" }', 'const f = o => { o.name = "x" }; const o = {}; f(n)', 'const o = {}.x || n; o.name = "x"', 'const o = [n][0]; o.name = "x"',
    'let o = {}; o = n; o.name = "x"', 'const [o] = [n]; o.name = "x"', 'let o; o = {}; o.name = "x"', 'list.map(figma.createFrame)', 'list.map(figma["createFrame"])', 'const {createFrame} = figma; createFrame()', 'figma["create" + "Frame"]()', 'const g = figma["createFrame"]; g()',
    'n[k](1)', 'n.remove?.()', 'Object.assign(n, {x: 1})', 'Reflect.set(n, "x", 1)', 'new Function("n.remove()")()', 'eval("1")', 'n.setPluginData("a", "b")', 'figma.createRectangle()',
    'figma.currentPage.selection = []', 'return `${n.remove()}`', 'return `${`${n.remove()}`}`', 'const a = 1 / 2; n.remove(); const b = 1 / 2', 'delete n.x', '[n.x, n.y] = [1, 2]', '({x: n.x} = {x: 1})', 'for (n.x of [1, 2]) {}',
    'await n.setRangeFills(0, 1, [])', 'figma.importComponentByKeyAsync("k")', 'const r = n.remove; r.call(n)', 'v.setValueForMode(m, 1)', 'mystery()', '"', 'n.remove(', '', None]


def self_test():
    import contextlib
    import copy
    import io
    import tempfile
    from _gitenv import isolate
    isolate()
    bad = []

    def ck(ok, why):
        if not ok:
            bad.append(why)

    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        (root / 'log').mkdir()
        fig, names = FakeFigma(), iter(range(10 ** 6))
        played = set()

        def put(name, doc):
            (root / name).write_text(json.dumps(doc, ensure_ascii=False), encoding='utf-8')

        def conf(listed=(), **more):
            put('conf.json', {'fileKey': 'KEY', **({'figmaProtected': 'list.json'} if listed is not None else {}), **more})
            put('list.json', {'nodes': [{'id': i, 'name': n, 'said': '触らないで', **({'allow': a} if a else {})} for i, n, a in listed or ()]})

        def cli(cmd, *args):
            out = io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                rc = main([cmd, '--config', str(root / 'conf.json'), '--state', str(root / 'state'), '--transcript', str(root / 'log'), *args])
            return rc, out.getvalue()

        def log(tool, given, answer=None, at=None):
            t, tid = (at or now()).isoformat(), secrets.token_hex(6)
            rows = [{'type': 'assistant', 'timestamp': t, 'message': {'content': [{'type': 'tool_use', 'id': tid, 'name': tool, 'input': given}]}}]
            if answer is not None:
                rows.append({'type': 'user', 'timestamp': t, 'message': {'content': [
                    {'type': 'tool_result', 'tool_use_id': tid, 'content': [{'type': 'text', 'text': dumps(answer)}]}]}})
            with open(root / 'log' / 'a.jsonl', 'a', encoding='utf-8', newline='\n') as f:
                f.write(''.join(dumps(x) + '\n' for x in rows))

        def edit(tool='mcp__figma__use_figma', code='n.remove()', at=None, **more):
            log(tool, {'fileKey': 'KEY', 'code': code, **more}, at=at)

        def play(name, change=None):
            for p in sorted((root / 'state' / name).glob('*.js')):
                code = p.read_text(encoding='utf-8')
                if code in played:
                    continue
                played.add(code)
                ans = fig.run(json.loads(code.split('\n')[0][len('const REQ = '):-1]))
                log('mcp__figma__use_figma', {'fileKey': 'KEY', 'code': code}, change(ans) if change else ans)

        def take(name, phase, *args, change=None):
            rc, out = cli(phase, '--name', name, *args)
            for _ in range(3):
                if rc not in (0, 2) or '渡し終わったら' not in out:
                    break
                play(name, change)
                rc, out = cli('next', '--name', name)
            return rc, out

        def job(work=None, scope=('1:1',), keep=(), between=None, change=None):
            """前の写し → 書き換え → 後の写し。最後の結果。"""
            nonlocal fig
            fig = FakeFigma()
            name = f'作業{next(names)}'
            rc, out = take(name, 'before', '--scope', *scope, *(['--keep', *keep] if keep else []))
            if rc or '書き換えてよい' not in out:
                return rc, out, name
            if work:
                work(fig.nodes)
            (between or edit)()
            return (*take(name, 'after', change=change), name)

        def kind(work, want, word, why, **kw):
            rc, out, _ = job(work, **kw)
            ck(rc == want and word in out, f'{why}（{rc}）\n{out}')

        def setf(i, **f):
            return lambda n: n[i][3].update(f)

        def drop(*ids):
            def go(n):
                for i in ids:
                    del n[i]
            return go

        price = [('1:3', '料金の枠', None)]
        conf(price)
        kind(None, 0, '守る物は変わっていません', '何も変えていないのに 0 でない')
        kind(setf('1:2', characters='さようなら'), 0, 'characters: "こんにちは" → "さようなら"', '**範囲の中の変化を出さない**')
        # 書き換えの跡も変化も無い（書き換えたあとに「前」を取った形）
        kind(None, 2, '比べる書き換えがありません', '**書き換えたあとに前の写しを取ったのに合格にした**', between=lambda: None)
        kind(setf('1:2', characters='さようなら'), 0, '守る物は変わっていません', '跡の無い変化（本人の手作業）で 0 でない', between=lambda: None)
        kind(None, 2, '比べる書き換えがありません', '**間にあるのが読むだけの呼び出しだけなのに、書き換えと数えた**',
             between=lambda: edit(code='const n = await figma.getNodeByIdAsync("1:3"); return n.name'))

        def outer():
            fig.outside = [['0:1', 'ページ', 6, 'h2']]
        kind(None, 0, '**変わっています**（5 個 → 6 個', '範囲の外だけの変化があるのに、書き換えが無いと言った', between=outer)
        fig = FakeFigma()
        (root / 'log' / 'a.jsonl').write_text('', encoding='utf-8')
        edit(at=now() - dt.timedelta(hours=30))
        rc, out = take('先に書いた1', 'before', '--scope', '1:1')
        ck(rc == 0 and '前の写しを取る前の' not in out, f'1日より前の跡で注意を出した（{rc}）{out}')
        edit(at=now() - dt.timedelta(minutes=5))
        rc, out = take('先に書いた2', 'before', '--scope', '1:1')
        ck(rc == 0 and '書き換えたかもしれない呼び出しが 1 回' in out, f'**前の写しの前の書き換えを言わない**（{rc}）{out}')
        edit()
        rc, out = take('先に書いた2', 'after')
        ck(rc == 0 and '前の写しを取る前の 24 時間' in out, f'**結果で、前の写しの前の書き換えを言わない**（{rc}）{out}')
        (root / 'log' / 'a.jsonl').write_text('', encoding='utf-8')
        # 守る物: 上書き・削除・作り直し・追加・並び順・置き場所・外側
        kind(setf('1:4', characters='200円'), 1, '上書き: 値段（TEXT 1:4）: characters: "100円" → "200円"', '**守る物の中の上書きを見逃した**')
        kind(setf('1:3', fills='B'), 1, 'fills', '**守る物そのものの上書きを見逃した**')
        kind(setf('1:3', x=9), 1, 'x: 0 → 9', '**守る物の移動を見逃した**')
        kind(setf('1:3', up=[['1:1', False, 1]]), 1, '外側の枠', '**外側の枠を隠したのを見逃した**')
        kind(drop('1:3', '1:4', '1:5'), 1, '削除: 料金（FRAME 1:3） が消えました（削除か、範囲の外への移動）・中の 2 個も', '**守る物の削除を見逃した**')
        kind(drop('1:4'), 1, '削除: 値段', '**守る物の中の削除を見逃した**')
        kind(drop('1:1', '1:2', '1:3', '1:4', '1:5', '1:6'), 1, '削除: 料金', '**外側ごと消えた守る物を見逃した**')

        def remake(n):
            drop('1:3', '1:4', '1:5')(n)
            n['9:3'] = ['1:1', '料金', 'FRAME', {'fills': 'A'}]
        kind(remake, 1, '作り直し: 料金（FRAME 1:3） が消えて、同じ名前の 9:3', '**作り直しを見逃した**')

        def add(n):
            n['9:1'] = ['1:3', '印', 'RECTANGLE', {}]
            n['9:2'] = ['9:1', '印の中', 'TEXT', {}]
        kind(add, 1, '追加: 印（RECTANGLE 9:1） が増えました（中の 1 個も）', '**守る物の中への追加を見逃した**')

        def move_in(n):
            n['1:6'][0] = '1:3'
        kind(move_in, 1, '親: 1:1 → 1:3', '**守る物の中へ移したのを見逃した**')

        def swap(n):
            n['1:4'] = n.pop('1:4')
        kind(swap, 1, '並び順', '**守る物の中の並び順の変化を見逃した**')

        def rename(n):
            n['1:4'][1] = '価格'
        kind(rename, 1, '名前: 値段 → 価格', '**改名を見逃した**')

        # 上書き（印と値）
        def over(same, value, marks_=2):
            return setf('1:5', overrides={'marks': marks_, 'differ': int(not same), 'unknown': 0, 'list': [
                ['2:1', '字', 'characters', same, value], ['2:1', '字', 'fills', True, 'A']][:marks_]})
        kind(over(False, 'NG'), 1, '上書き 字 の characters: "OK" → "NG"', '**インスタンスの上書きの変化を見逃した**')
        kind(over(False, 'NG'), 1, '印 2 → 2／うち値が元の部品と違う 0 → 1', '**上書きの2つの数を出さない**')
        kind(over(True, 'OK', 1), 1, '上書き 字 の fills: "A" → 印なし', '**印だけの変化を見逃した**')
        kind(setf('1:5', inside={'characters': 'aa', 'fills': 'cc'}), 1, 'インスタンスの中の fills が変わった', '**インスタンスの中の変化を見逃した**')
        kind(setf('1:5', overrides={'marks': 90, 'differ': 0, 'unknown': 0, 'list': {'#': 'x', 'size': 1, 'head': ''}}), 1, '上書きの一覧が変わった', '**長い上書きの一覧の変化を見逃した**')
        # allow
        conf([('1:3', '料金の枠', ['characters'])])
        kind(setf('1:4', characters='200円'), 0, '一覧の allow で許した欄', 'allow の欄が落ちる・黙って通る')
        kind(setf('1:4', characters='200円', opacity=0.5), 1, 'opacity', '**allow の欄と一緒に変わった、別の欄を見逃した**')
        # 0件・指定なし・一部だけ
        conf(None)
        kind(None, 2, '守る物の指定がありません', '**守る物が無いのに「不変」と言った**')
        conf(())
        kind(None, 2, '守る物の指定がありません', '**守る一覧が空なのに「不変」と言った**')
        kind(setf('1:3', fills='B'), 1, 'fills', '--keep を見ていない', keep=('1:3',))
        kind(None, 0, '守る物は変わっていません', '--keep だけでは 0 にならない', keep=('1:3',))
        kind(None, 2, 'Figma に無い ID があります: 7:7', '**Figma に無い ID を黙って飛ばした**', scope=('1:1', '7:7'))
        ck(cli('before', '--name', 'x')[0] == 2 and cli('before', '--name', 'x', '--scope', '12-3')[0] == 2, '範囲が無い・ID の形が違うのに 2 でない')
        ck(cli('before', '--name', 'a/b', '--scope', '1:1')[0] == 2 and cli('before', '--scope', '1:1')[0] == 2, '名前が無い・使えない字なのに 2 でない')
        conf([('1:3', '料金の枠', None), ('5:5', '無い物', None)])
        kind(None, 2, '5:5', '**一覧にあって Figma に無い物を黙って飛ばした**')
        conf(price)
        kind(setf('1:4', unread=['effects']), 2, '読めなかった欄があります', '**守る物の読めない欄があるのに 0**')
        kind(setf('1:5', insideUnread=['effects']), 2, '中の effects', '**インスタンスの中の読めない欄があるのに 0**')
        kind(setf('1:2', unread=['effects']), 0, '読めなかった・比べられなかった物', '守る物の外の読めない欄を言わない')
        conf(price, figmaUnreadOk={'effects': '古い版には無い'})
        kind(setf('1:4', unread=['effects']), 0, '古い版には無い', '読めないと宣言した欄で落ちる・理由を出さない')
        conf(price, figmaUnreadOk={'effects': ''})
        ck(cli('list')[0] == 2, '理由の無い figmaUnreadOk を認めた')
        conf(price)
        # 写しが無い・壊れている
        ck(cli('check', '--name', '無い')[0] == 2 and '前の写しがありません' in cli('check', '--name', '無い')[1], '**写しが無いのに 2 でない**')
        ck(cli('after', '--name', '無い')[0] == 2 and cli('next', '--name', '無い')[0] == 2, '写しが無いのに after・next が進む')
        ck(cli('list')[0] == 0 and '作業0: 前の写し' in cli('list')[1], 'list が写しを並べない')
        fig = FakeFigma()
        take('途中', 'before', '--scope', '1:1')
        rc, out = cli('check', '--name', '途中')
        ck(rc == 2 and '後の写しがありません' in out, f'**後の写しが無いのに 2 でない**（{rc}）{out}')
        rc, out = cli('before', '--name', '途中', '--scope', '1:1')
        ck(rc == 2 and '上書きしません' in out, f'**前の写しを上書きした**（{rc}）{out}')
        rc, out = cli('list', '--name', '途中')
        ck(rc == 0 and '印 2・うち値が元の部品と違う 0' in out and '字 の characters: 元と同じ値' in out, f'上書きの一覧を出さない: {out}')
        p = root / 'state' / '途中' / 'before.json'
        p.write_text(p.read_text(encoding='utf-8').replace('100円', '300円'), encoding='utf-8')
        ck(cli('after', '--name', '途中')[0] == 2 and '読めません' in cli('list')[1], '**書き換えられた前の写しを使った**')
        # 戻りが欠けている・途中で動いた
        def lose(ans):
            if ans['mode'] == 'rows':
                ans = copy.deepcopy(ans)
                ans['items'][0][2] = '別の名前'
            return ans
        kind(None, 2, '途中で Figma が動いたか', '**束のハッシュが合わないのに使った**', change=lose)
        kind(None, 2, '写しの束が続いていません', '**束が欠けた一覧を使った**', change=lambda a: {**a, 'chunks': a['chunks'][1:]} if a['mode'] == 'index' else a)
        # 写しの最中・あとの書き換え
        fig = FakeFigma()
        cli('before', '--name', '混ざる', '--scope', '1:1')
        play('混ざる')
        cli('next', '--name', '混ざる')
        edit()
        play('混ざる')
        rc, out = cli('next', '--name', '混ざる')
        ck(rc == 2 and '書き換えが混ざった疑い' in out, f'**前の写しを取り終える前の書き換えを見逃した**（{rc}）{out}')
        rc, out, name = job()
        ck('書き換えたかもしれない呼び出し: 1 回' in out, f'間の呼び出しの数を言わない: {out}')
        log('mcp__figma__get_metadata', {'fileKey': 'KEY'})
        log('mcp__figma__use_figma', {'fileKey': 'OTHER', 'code': 'x()'})
        edit(code='const out = {}; for (const n of figma.currentPage.children) out[n.id] = n.name; return out')
        ck(cli('check', '--name', name)[0] == 0, '読むだけの道具・別のファイルの呼び出しを、書き換えと数えた')
        log('mcp__x__upload_assets', {'fileKey': 'KEY'})
        rc, out = cli('check', '--name', name)
        ck(rc == 2 and '後の写しのあとに' in out, f'**後の写しのあとの書き換えを見逃した**（{rc}）{out}')
        ck(cli('after', '--name', name)[0] == 2, '後の写しを黙って取り直した')
        ck(take(name, 'after', '--redo')[0] == 0, '--redo で後の写しを取り直せない')
        body = reader()
        known = known_readers()
        ck(read_only('const REQ = {"a":1};\n' + body, known) and not read_only('const REQ = {"a":1};\n' + body + '\nn.remove()', known)
           and not read_only('const REQ = (n.remove(),1);\n' + body, known), '**書き換えを足したスクリプトを、読むだけと数えた**')
        # 読むだけの見分け。よく似た書き換えと並べる
        for ok, codes in ((True, READING), (False, WRITING)):
            for c in codes:
                ck(reads_only(c) == ok, f'{"読むだけの物を書き換えと数えた" if ok else "**書き換えを、読むだけと数えた**"}: {c}')
        # この仕組みの、読むだけの自分のスクリプト（点検・手で貼る書き出し）。1か所でも命令を足した物・名乗っただけの物は、書き換えと数える
        from figma_audit import script_body
        pre = (D.EXPORTERS / '_preamble.js').read_text(encoding='utf-8')
        own = ['const REQ = {"mode":"units"};\n' + script_body()]
        for f in PASTED:
            src = BLANK.sub(lambda m: '390' if '幅' in m.group() else '料金の画面', (D.EXPORTERS / f).read_text(encoding='utf-8'))
            own += [src, pre + '\n' + src]
        own.append(own[1].replace('const ONLY_IDS = [];', "const ONLY_IDS = ['1:2', \"3:4\"];   // 1枚だけ"))
        fake = [x + '\nn.remove()' for x in own]
        for x in own[1:]:
            fake += [x.replace('const NOT_READ = [];', y) for y in ('const NOT_READ = [n.remove()];', '/* x */ n.remove(); const NOT_READ = [];', '/* x */ n.remove()\nconst NOT_READ = [];', 'const NOT_READ = [];\u2028n.remove()',
                                                                     'const NOT_READ = []; // x\rn.remove()', 'const NOT_READ = `${n.remove()}`;')]
        fake += ['// tools/figma_audit.py\nconst REQ = {"mode":"units"};\nn.remove()', own[1].replace("'料金の画面'", "'' + n.remove()"), own[1].replace('!== 390', '!== n.remove()')]
        rc, out, name = job()
        ck(rc == 0, f'見本の作業が 0 でない: {out}')
        for x in own:
            edit(code=x)
        rc, out = cli('check', '--name', name)
        ck(rc == 0, f'**自分の点検・書き出しのスクリプトを、書き換えと数えた**（{rc}）{out}')
        shapes = pasted_rows()
        for x in own:
            ck(read_only(x, known) or is_pasted(x, shapes), f'自分のスクリプトを見分けられない: {x[:60]}')
        for x in fake:
            ck(x not in own and not (read_only(x, known) or is_pasted(x, shapes) or reads_only(x)), f'**命令を足したスクリプトを、読むだけと数えた**: …{x[-60:]}')
        edit(code=fake[0])
        ck(cli('check', '--name', name)[0] == 2, '**命令を足した点検のスクリプトを、書き換えと数えない**')
        # 前の写しのあとで一覧から外す・allow を足す
        for after_list, why in (((), '外した'), ([('1:3', '料金の枠', ['fills'])], 'allow を足した')):
            conf(price)
            fig = FakeFigma()
            name = f'一覧{next(names)}'
            take(name, 'before', '--scope', '1:1')
            conf(after_list)
            edit()
            rc, out = take(name, 'after')
            ck(rc == 2 and '守る一覧（ID か allow）が変わっています' in out, f'**前の写しのあとに一覧を{why}のに合格にした**（{rc}）{out}')
            fig.nodes['1:3'][3]['fills'] = 'B'
            ck(take(name, 'after', '--redo')[0] == 1, f'**一覧を{why}ら、守る物の変化が消えた**')
        conf(price)
        # 範囲の外
        def wider():
            edit()
            fig.outside = [['0:1', 'ページ', 6, 'h2']]
        kind(None, 0, '**変わっています**（5 個 → 6 個', '**範囲の外の変化を言わない**', between=wider)
        # 設定の壊れ
        for doc in ({'nodes': [{'id': '1:3', 'name': 'x'}]}, {'nodes': [{'id': '1:3', 'name': 'x', 'said': 'y'}] * 2}, {}, {'nodes': [{'id': 'x', 'name': 'x', 'said': 'y'}]},
                    {'nodes': [{'id': '1:3', 'name': 'x', 'said': 'y', 'allow': 'fills'}]}):
            put('list.json', doc)
            ck(cli('list')[0] == 2, f'守る一覧が壊れているのに 2 でない: {doc}')
        put('conf.json', {})
        ck(cli('list')[0] == 2, 'fileKey が無いのに 2 でない')
        ck(main(['check']) == 2, '--config が無いのに 2 でない')
        got = set(fields())
        ck({'opacity', 'paddingLeft', 'strokeTopWeight', 'reactions', 'locked'} <= got and not {'x', 'mainComponent', 'note', 'padding'} & got, f'読む欄の一覧が違う: {sorted(got)}')
    for b in bad:
        print(f'  NG {b}')
    print('self-test: ' + ('OK' if not bad else f'NG（{len(bad)} 件）'))
    return 1 if bad else 0


if __name__ == '__main__':
    raise SystemExit(main())
