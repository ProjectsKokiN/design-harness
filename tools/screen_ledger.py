#!/usr/bin/env python3
"""**画面の台帳。**画面の ID ごとに、Figma での置き場所・状態・どこから参照されているかを
1か所で見て、食い違いを名指しする（#206・2026-12-23）。

画面のハッシュは ID ごとに取るので、画面を別の区画へ移しても `figma_freshness.py` の差には出ません。
Figma で退役させた画面の ID が、照合の設定・書き出し・依頼の文に残っていても、誰も言いませんでした。

**公開してよいかは、Figma の区画で決めます**（2026-12-23 本人の答え「区画で決める」）。
確定の区画にある画面は、それだけで公開してよい扱いです。画面ごとの印は要りません（`published` は書けません）。
区画の名前は案件ごとに違うので、台帳の `zones` に宣言します。

## 台帳（design/screen-ledger.json。パスはこのファイルの置き場から書く）

    {
      "freshness": "figma-freshness.json",
      "zones": {                                  // ページ名か、ページ名/区画名。中の区画にも効く。長いほうが勝つ
        "confirmed": ["Design/確定"],              //   公開してよい
        "review":    ["Design/確認中"],            //   まだ決まっていない
        "retired":   ["Design/退役", "Archive"]    //   使わない
      },
      "screens": {
        "1:1": {"name": "ホーム", "at": "Design/確定", "state": "confirmed"},
        "1:5": {"name": "旧ホーム", "at": "Archive", "state": "retired", "replacedBy": "1:1", "why": "作り直した"},
        "1:6": {"name": "検索", "at": "Design/確定", "state": "confirmed", "formerNames": ["さがす"]}
      },
      "references": ["../web/src", "component-map.json"],   // 画面の ID・名前を書いているファイルやフォルダ（要る。無いなら []）
      "requests":   ["requests"],                           // 依頼の文（Figma のリンクを照らす）
      "keep":       {"map.json#1:5": "…", "archive/*": "過去の記録なので直さない"},  // 残してよい参照（理由が要る）
      "labels":     {"confirmed": ["確定"], "review": ["未確定"], "retired": ["退役"]}  // 省ける
    }

`keep` は、`パス#ID` か `パス#名前` で書くと、そのファイルのその参照だけを残せます。パスだけなら、ファイル全体を探しません。

**承認した移動・改名は、台帳の `at`・`name` を書き換えて表します**（書き換えるまで落ちます）。

## 使い方

    screen_ledger.py check --config design/screen-ledger.json    # 照らす（verify.sh の段）
    screen_ledger.py list  --config …                            # ID ごとの所属・状態・公開・参照の一覧
    screen_ledger.py init  --config … [--write]                  # 台帳に無い画面を足す

いまの置き場所は、FIGMA_TOKEN があれば REST、無ければ `figma_direct.py` の読み取りから取ります
（figma-freshness.json に `"screenLedger": "screen-ledger.json"` を書くと、台帳の ID も一緒に読みます）。

## 見ていないもの

- 依頼の文は、Figma の URL（node-id つき）だけを照らします。URL でなく文字で書いた ID と、画面の名前は見ません
- 読んでよいページの外にある画面のうち、台帳にも依頼にも無い物
- 参照は文字で探します。名前は、引用符で囲んだ全体一致だけです。`"1-3"` の形の ID は、引用符で囲んだ物だけです
- 依頼の「退役」の行に確定の画面が並ぶと落とします。通すのは、台帳の `replacedBy` がその画面で、行に「置き換え」「差し替え」「代わり」か矢印があるときだけです
- 退役した画面の名前は、同じ名前の確定の画面があると、どちらを指すか決められないので落としません（件数は知らせます）
- 比率（`ratio: "1:3"` のように、直前が ratio か比率の物）は ID と数えません

## 終了コード

    0  食い違いが無い   1  食い違いか、残った参照がある   2  確かめられなかった（台帳が空・Figma を読めない・references が無い）
"""
import argparse
import fnmatch
import json
import os
import re
import sys
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _utf8  # noqa: E402,F401
import figma_http  # noqa: E402

#: 依頼の行で、片方がもう片方の置き換え先だと分かる言葉
REPLACE_RX = re.compile(r'置き換え|置換|差し替え|代わり|→|⇒|->|=>')
STATES = {'confirmed': '確定', 'review': '未確定', 'retired': '退役'}
LABELS = {'confirmed': ['確定'], 'review': ['未確定', '確認中', 'レビュー中', 'Review'], 'retired': ['退役', '廃止', 'Archive']}
ID_RX = re.compile(r'^\d+:\d+$')
LINK_RX = re.compile(r'figma\.com/(?:design|file|proto|board)/([A-Za-z0-9]+)[^\s)"\'<>]*?node-id=(\d+)(?:-|:|%3A)(\d+)', re.I)
#: 直前がこれなら、`1:3` は画面の ID でなく比率
RATIO_RX = re.compile(r'(?:ratio|比率)["\'`]?\s*[:=]\s*["\'`]?$', re.I)
TEXT_EXT = {'.json', '.css', '.js', '.mjs', '.cjs', '.ts', '.tsx', '.jsx', '.py', '.dart', '.swift', '.kt', '.md', '.html', '.yaml', '.yml',
            '.toml', '.sh', '.txt', '.csv'}
SKIP = {'.git', 'node_modules', '__pycache__', '.next'}
READ_ERRORS = (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError)


class LedgerError(Exception):
    """確かめられなかった。**合格にも違反にも読み替えない。**"""


class Ledger:
    def __init__(self, path):
        self.path = Path(path).resolve()
        try:
            d = json.loads(self.path.read_text(encoding='utf-8'))
        except (OSError, ValueError) as e:
            raise LedgerError(f'台帳を読めません: {self.path.name}（{type(e).__name__}）') from e
        if not isinstance(d, dict):
            raise LedgerError('台帳の形が違います')
        self.doc, self.base = d, self.path.parent
        self.zones = self._zones(d.get('zones'))
        self.screens = d.get('screens') or {}
        self._screens()
        self.keep = d.get('keep') or {}
        if not isinstance(self.keep, dict) or not all(isinstance(v, str) and v.strip() for v in self.keep.values()):
            raise LedgerError('keep は {"パス": "理由"} の形で書いてください')
        self.labels = {**LABELS, **(d.get('labels') or {})}
        if set(self.labels) != set(STATES):
            raise LedgerError(f'labels の状態は {"・".join(STATES)} だけです')
        fresh = d.get('freshness')
        if not fresh:
            raise LedgerError('台帳に freshness（figma-freshness.json のパス）がありません')
        self.freshness = (self.base / fresh).resolve()
        try:
            self.conf = json.loads(self.freshness.read_text(encoding='utf-8'))
            self.file_key = self.conf['fileKey']
        except READ_ERRORS as e:
            raise LedgerError(f'{fresh} を読めません（{type(e).__name__}）') from e

    @staticmethod
    def _zones(zones):
        if not isinstance(zones, dict) or not zones.get('confirmed') or set(zones) - set(STATES):
            raise LedgerError(f'zones に confirmed（公開してよい区画）が要ります。書ける状態は {"・".join(STATES)} です')
        out = {}
        for state, names in zones.items():
            for n in names if isinstance(names, list) else [None]:
                if not isinstance(n, str) or not n.strip():
                    raise LedgerError(f'zones の {state} は、区画の名前の並びで書いてください')
                if n in out:
                    raise LedgerError(f'区画「{n}」が2つの状態に入っています')
                out[n] = state
        return out

    def _screens(self):
        if not isinstance(self.screens, dict):
            raise LedgerError('screens の形が違います')
        for i, s in self.screens.items():
            if not ID_RX.match(i) or not isinstance(s, dict) or s.get('state') not in STATES \
                    or not isinstance(s.get('name'), str) or not isinstance(s.get('at'), str) \
                    or not isinstance(s.get('formerNames', []), list):
                raise LedgerError(f'台帳の {i} が読めません（name・at・state（{"・".join(STATES)}）が要ります）')
            if 'published' in s:
                raise LedgerError(f'台帳の {i} の published は使えません。公開してよいかは区画（zones の confirmed）で決めるので、消してください')
            if s['state'] == 'retired' and not s.get('replacedBy') and not str(s.get('why') or '').strip():
                raise LedgerError(f'台帳の {i}: 退役には、replacedBy（置き換え先）か why（置き換えない理由）が要ります')

    def zone_of(self, place):
        """置き場所（ページ/区画/…）の状態。当たる宣言が無ければ None。"""
        hit = [z for z in self.zones if place == z or place.startswith(z + '/')]
        return self.zones[max(hit, key=len)] if hit else None

    def files(self, key):
        """宣言したファイルとフォルダの中の、文字のファイル。**無いパスは飛ばさない。**"""
        out = []
        for rel in self.doc.get(key) or []:
            p = (self.base / rel).resolve()
            if not p.exists():
                raise LedgerError(f'{key} の {rel} がありません')
            found = [p] if p.is_file() else [f for f in sorted(p.rglob('*')) if f.is_file() and f.suffix in TEXT_EXT
                                             and not set(f.relative_to(p).parts) & SKIP]
            if not found:
                raise LedgerError(f'{key} の {rel} に、読めるファイルがありません')
            out += found
        return [f for f in dict.fromkeys(out) if f != self.path]

    def show(self, f):
        return Path(os.path.relpath(f, self.base.parent)).as_posix()

    def kept(self, f, what=None):
        """残すと宣言した参照か。`what`（ID か名前）が無ければ、ファイル全体を残す宣言だけを見る。"""
        paths = (self.show(f), Path(os.path.relpath(f, self.base)).as_posix())
        for k in self.keep:
            path, _, only = k.partition('#')
            if (not only or only == what) and any(fnmatch.fnmatch(p, path) for p in paths):
                return True
        return False


def lines_of(path):
    try:
        return path.read_text(encoding='utf-8', errors='replace').splitlines()
    except OSError as e:
        raise LedgerError(f'{path.name} を読めません（{type(e).__name__}）') from e


def links(ledger):
    """依頼の文の Figma のリンク: [(場所, 行の文, ファイルの鍵, ID, 残す宣言があるか)]"""
    out = []
    for f in ledger.files('requests'):
        for n, line in enumerate(lines_of(f), 1):
            out += [(f'{ledger.show(f)}:{n}', line, m[1], f'{m[2]}:{m[3]}', ledger.kept(f, f'{m[2]}:{m[3]}')) for m in LINK_RX.finditer(line)]
    return out


def ids_to_look_up(path):
    """`figma_direct.py` が一緒に読む ID（台帳の画面と、依頼のリンクの先）。"""
    led = Ledger(path)
    more = {s['replacedBy'] for s in led.screens.values() if s.get('replacedBy')}
    return sorted(set(led.screens) | more | {i for _, _, key, i, _ in links(led) if key == led.file_key})


def references(ledger, ids, names):
    """({ID か名前: [ファイル:行]}, 探したファイルの数, keep で残した数)。`names` は引用符で囲んだ全体一致だけ。"""
    found, kept = {}, 0
    files = ledger.files('references')
    if ledger.conf.get('framesExport'):
        export = (ledger.freshness.parent / ledger.conf['framesExport']).resolve()
        if export.exists() and export not in files:
            files.append(export)
    id_rx = re.compile(r'(?<![\d:])(\d+):(\d+)(?![\d:])|node-id=(\d+)(?:-|%3A)(\d+)(?![\d-])'
                       r'|[-_](\d+)-(\d+)(?=\.json\b)|(?<=["\'`])(\d+)-(\d+)(?=["\'`])', re.I)
    name_rx = re.compile('(["\'`])(' + '|'.join(map(re.escape, sorted(names, key=len, reverse=True))) + r')\1') if names else None
    for f in files:
        if ledger.kept(f):
            kept += 1
            continue
        for n, line in enumerate(lines_of(f), 1):
            where = f'{ledger.show(f)}:{n}'
            hits = {f'{m[1] or m[3] or m[5] or m[7]}:{m[2] or m[4] or m[6] or m[8]}' for m in id_rx.finditer(line)
                    if not RATIO_RX.search(line[:m.start()])} & ids
            if name_rx:
                hits |= {m[2] for m in name_rx.finditer(line)}
            for h in hits:
                if ledger.kept(f, h):
                    kept += 1
                else:
                    found.setdefault(h, []).append(where)
    return found, len(files), kept


def state_word(ledger, line):
    """行に書いてある状態の言葉。「未確定」の中の「確定」は数えない（長い言葉から消していく）。"""
    said = set()
    for word, state in sorted(((w, s) for s, ws in ledger.labels.items() for w in ws), key=lambda x: -len(x[0])):
        if word in line:
            said.add(state)
            line = line.replace(word, ' ')
    return said


def judge(ledger, seen, frames, exported, refs, found_links):
    """(食い違いの文の並び, 知らせるだけの文の並び)。

    seen: {ID: None（Figma に無い）か (名前, 置き場所, 見えるか)}・frames: いま読んでよいページにある画面の ID 一覧（同じ形）
    exported: 書き出しにある画面の ID（書き出しが無ければ None）
    """
    out, notes = [], []
    confirmed = {s['name'] for s in ledger.screens.values() if s['state'] == 'confirmed'}

    def left(i, names=()):
        r = [w for k in (i, *names) for w in refs.get(k, [])]
        return ('。残っている参照: ' + '、'.join(r[:12]) + (f' ほか {len(r) - 12} か所' if len(r) > 12 else '')) if r else ''

    for i, s in ledger.screens.items():
        what, o, state = f'{s["name"]}（{i}）', seen[i], s['state']
        # 退役した画面は、名前で書いた参照も残りとみなす。同じ名前の確定の画面があれば、そちらの参照かもしれないので言わない
        called = [s['name']] if state == 'retired' and s['name'] not in confirmed else []
        if state == 'retired' and not called and refs.get(s['name']):
            notes.append(f'{what}: 同じ名前の確定の画面があるので、名前で書いた参照 {len(refs[s["name"]])} か所が、どちらを指すか分かりません（落としません）')
        if s.get('replacedBy'):
            to = s['replacedBy']
            t = seen.get(to)
            if t is None or ledger.zone_of(t[1]) != 'confirmed':
                out.append(f'{what}: 置き換え先 {to} が、確定の区画にありません')
        if o is None:
            if state != 'retired':
                out.append(f'{what}: Figma から消えています。置き換え先も書いてありません{left(i)}')
            elif left(i, called):
                out.append(f'{what}: 退役して Figma からも消えた画面です{left(i, called)}')
            continue
        name, place, visible = o
        zone = ledger.zone_of(place)
        if zone is None:
            out.append(f'{what}: いまの置き場所「{place}」が、zones のどれにも当たりません{left(i)}')
        elif zone != state:
            out.append(f'{what}: 台帳では{STATES[state]}ですが、Figma では{STATES[zone]}の区画「{place}」にあります{left(i)}')
        elif place != s['at']:
            out.append(f'{what}: 「{s["at"]}」から「{place}」へ移っています。承認した移動なら、台帳の at を直してください')
        if state == 'retired' and zone == 'retired' and left(i, called):
            out.append(f'{what}: 退役した画面です{left(i, called)}')
        if name != s['name']:
            out.append(f'{what}: 名前が「{name}」に変わっています{left("", [s["name"]])}')
        for old in s.get('formerNames', []):
            if left('', [old]):
                out.append(f'{what}: 前の名前「{old}」が残っています{left("", [old])}')
        if state == 'confirmed' and zone == 'confirmed' and not visible:
            out.append(f'{what}: 確定の区画にある（公開してよい）画面ですが、Figma では非表示です')
        if exported is not None and state == 'confirmed' and i not in exported:
            out.append(f'{what}: 確定の画面ですが、書き出しにありません')
    strays = {}
    for i, (name, place, _) in frames.items():
        if i not in ledger.screens:
            zone = ledger.zone_of(place)
            if zone == 'confirmed':
                out.append(f'{name}（{i}）: 確定の区画「{place}」にありますが、台帳にありません')
            else:
                strays.setdefault(zone, []).append(f'{name}（{i}・{place}）')
    for zone, them in strays.items():
        notes.append(f'台帳に無い画面が、{STATES[zone] + "の区画" if zone else "zones のどれにも当たらない場所"}に {len(them)} 件あります'
                     f'（残っている参照は探していません）: ' + '、'.join(them[:8]) + (' ほか' if len(them) > 8 else ''))
    for i in sorted((exported or set()) - set(ledger.screens)):
        out.append(f'{i}: 書き出しにありますが、台帳にありません')
    # 「退役 A を B に置き換える」の B。**台帳でも A の置き換え先が B の行だけ**（「退役した画面は次の2つ」に混ざった確定の画面を通さない）
    successor = {(w, (ledger.screens.get(i) or {}).get('replacedBy')) for w, _, key, i, _ in found_links
                 if key == ledger.file_key and seen[i] and ledger.zone_of(seen[i][1]) == 'retired'}
    for where, line, key, i, kept in found_links:
        if key != ledger.file_key:
            continue
        o = seen[i]
        if o is None:
            out.append(f'依頼 {where}: リンクの先 {i} が Figma にありません')
            continue
        said, zone = state_word(ledger, LINK_RX.sub(' ', line)), ledger.zone_of(o[1])
        if said == {'retired'} and zone == 'confirmed' and (where, i) in successor and REPLACE_RX.search(LINK_RX.sub(' ', line)):
            continue      # 「退役」は、同じ行のもう1つのリンクのこと
        if len(said) == 1 and zone not in said:
            out.append(f'依頼 {where}: 「{STATES[next(iter(said))]}」と書いてありますが、{o[0]}（{i}）は'
                       f'{STATES[zone] + "の区画" if zone else "どの状態にも当たらない場所"}「{o[1]}」にあります'
                       + ('（退役の画面の置き換え先なら、台帳の replacedBy に書き、行に「置き換え」と書きます）' if said == {'retired'} and zone == 'confirmed' else ''))
        elif zone == 'retired' and said != {'retired'} and not kept:
            out.append(f'依頼 {where}: 退役した画面 {o[0]}（{i}・「{o[1]}」）を指しています。置き換え先のリンクに直してください'
                       '（退役の画面だと分かって書いているなら、同じ行に「退役」と書きます）')
        elif zone != 'confirmed' and not said:
            notes.append(f'依頼 {where}: {o[0]}（{i}）は、{STATES[zone] + "の区画" if zone else "どの状態にも当たらない場所"}「{o[1]}」にある画面です。' + ('keep の宣言で残しています' if zone == 'retired' else 'まだ確定していません'))
    return out, notes


# ── いまの Figma ───────────────────────────────────────────

def observe_direct(ledger, state=None, transcript=None):
    """`figma_direct.py` の読み取りから。"""
    import figma_direct as fd
    try:
        if not ledger.conf.get('screenLedger') or (ledger.freshness.parent / ledger.conf['screenLedger']).resolve() != ledger.path:
            raise LedgerError(f'{ledger.freshness.name} に "screenLedger" でこの台帳を書いてください（直接読み取りで台帳の ID も読むため）')
        case = fd.Case(ledger.freshness)
        _, _, info = fd.evaluate(case, fd.Request.open(fd.read_dir(case, fd.state_dir(case, state), state)), transcript)
    except fd.NotSure as e:
        raise LedgerError(str(e)) from e
    seen = {i: None if v[0] is None else (v[0], '/'.join([v[1] or '', *v[2]]), v[4]) for i, v in info['placed'].items()}
    frames = {i: (x[2], '/'.join([x[3], *x[4]]), x[5]) for i, x in info['frames'].items()}
    return seen, frames, f'{fd.HOW}（{fd.local(info["first"])}。版の番号は保証しません）'


def observe_rest(ledger, ids):
    """REST から。消えた ID は `/nodes` が null で返す（2026-09-25 実測）。"""
    key, tok = ledger.file_key, os.environ.get('FIGMA_TOKEN')
    scope = ledger.conf.get('pageScope')
    try:
        allowed = json.loads((ledger.freshness.parent / scope).read_text(encoding='utf-8'))['allowed']
    except READ_ERRORS as e:
        raise LedgerError(f'pageScope を読めません（{type(e).__name__}）') from e

    def get(path, **params):
        try:
            return figma_http.fetch_json(f'https://api.figma.com/v1/files/{key}{path}?{urllib.parse.urlencode(params)}', tok, 300)
        except figma_http.FigmaHttpError as e:
            raise LedgerError(f'Figma を読めませんでした: {e}') from None

    seen, frames = {}, {}

    def walk(n, place, visible, want, into):
        for c in n.get('children') or []:
            v = visible and c.get('visible', True)
            if want(c):
                into[c['id']] = (c['name'], '/'.join(place), v)
            if c.get('type') in ('CANVAS', 'SECTION'):
                walk(c, [*place, c['name']], v, want, into)
            elif into is seen:
                walk(c, place, v, want, into)

    for k in range(0, len(ids), 50):
        part = ids[k:k + 50]
        nodes = get('/nodes', ids=','.join(part), depth=1).get('nodes') or {}
        if set(part) - set(nodes):
            raise LedgerError('Figma の応答に、頼んだ ID の一部がありません')
        alive = [i for i in part if nodes[i]]
        seen.update({i: None for i in part if not nodes[i]})
        if alive:
            walk(get('', ids=','.join(alive))['document'], [], True, lambda c, a=set(alive): c['id'] in a, seen)
        if [i for i in alive if i not in seen]:
            raise LedgerError('Figma にある ID の置き場所を読めませんでした')
    pages = [p for p in get('', depth=1)['document']['children'] if p['name'] in allowed]
    if not pages:
        raise LedgerError(f'許可したページが Figma にありません: {allowed}')
    got = get('/nodes', ids=','.join(p['id'] for p in pages)).get('nodes') or {}
    for p in pages:
        if not got.get(p['id']):
            raise LedgerError(f'ページ {p["name"]} を読めませんでした')
        walk(got[p['id']]['document'], [p['name']], True, lambda c: c.get('type') == 'FRAME', frames)
    return seen, frames, 'REST で確認'


def exported_ids(ledger):
    rel = ledger.conf.get('framesExport')
    if not rel:
        return None
    try:
        frames = json.loads((ledger.freshness.parent / rel).read_text(encoding='utf-8'))['frames']
    except READ_ERRORS as e:
        raise LedgerError(f'画面の書き出し {rel} を読めません（{type(e).__name__}）') from e
    if not isinstance(frames, dict) or not frames:
        raise LedgerError(f'画面の書き出し {rel} が空です')
    return set(frames)


def run(a):
    led = Ledger(a.config)
    if a.cmd != 'init' and not led.screens:
        raise LedgerError('台帳に画面が1つもありません（init で足せます）')
    if a.cmd != 'init' and 'references' not in led.doc:
        raise LedgerError('台帳に references（画面の ID や名前を書いているファイル）がありません。残っている参照を見ていないのに'
                          '「食い違いはありません」とは言えません。探す所が無いなら "references": [] と書いてください')
    found = links(led)
    ids = ids_to_look_up(a.config)
    if os.environ.get('FIGMA_TOKEN') and not a.direct:
        seen, frames, how = observe_rest(led, ids)
    else:
        seen, frames, how = observe_direct(led, a.state, a.transcript)
    if set(ids) - set(seen):
        raise LedgerError('台帳か依頼の ID の一部を読めていません')
    if a.cmd == 'init':
        return init(led, frames, a.write)
    names = {n for s in led.screens.values() for n in [s['name'], *s.get('formerNames', [])]}
    refs, files, kept = references(led, set(led.screens), names)
    if not files:
        raise LedgerError('参照を探すファイルがありません（references に書いてください）')
    exported = exported_ids(led)
    if a.cmd == 'list':
        print('| ID | 名前 | いまの置き場所 | 状態 | 公開 | 書き出し | 参照 |\n|---|---|---|---|---|---|---|')
        for i, s in led.screens.items():
            o = seen[i]
            print(f'| {i} | {s["name"]} | {o[1] if o else "Figma に無い"} | {STATES[s["state"]]} | {"してよい" if o and led.zone_of(o[1]) == "confirmed" else "—"} | '
                  f'{"—" if exported is None else "ある" if i in exported else "無い"} | {"<br>".join(refs.get(i, [])) or "—"} |')
    bad, notes = judge(led, seen, frames, exported, refs, found)
    other = sum(key != led.file_key for _, _, key, *_ in found)
    print(f'画面の台帳: {len(led.screens)} 画面・依頼のリンク {len(found)} 件・参照を探したファイル {files} 件（{how}）')
    if other:
        print(f'  別の Figma ファイルへのリンク {other} 件は照らしていません')
    unseen = [w for k, w in (('references', '残っている参照（references が空です。画面の書き出しだけを探しました）'),
                             ('requests', '依頼の文（requests がありません）')) if not led.doc.get(k)]
    for w in unseen:
        print(f'  **見ていません**: {w}')
    if kept:
        print(f'  keep の宣言で残した参照: {kept} 件')
    for n in notes:
        print(f'  知らせ: {n}')
    if bad:
        print(f'**台帳と食い違っています（{len(bad)} 件）:**')
        for b in bad:
            print(f'  - {b}')
        return 1
    print('食い違いはありません' + ('（上の「見ていません」を除く）' if unseen else ''))
    return 0


def init(led, frames, write):
    new = {i: (n, p) for i, (n, p, _) in frames.items() if i not in led.screens}
    lost = [f'{n}（{i}・{p}）' for i, (n, p) in new.items() if led.zone_of(p) is None]
    if lost:
        raise LedgerError(f'zones のどれにも当たらない画面が {len(lost)} 件あります: ' + '、'.join(lost[:8]))
    for i, (n, p) in new.items():
        s = {'name': n, 'at': p, 'state': led.zone_of(p)}
        if s['state'] == 'retired':
            s['why'] = '台帳を作ったときに、もう退役の区画にあった'
        led.doc.setdefault('screens', {})[i] = s
    print(f'台帳に足す画面: {len(new)} 件')
    if write and new:
        led.path.write_text(json.dumps(led.doc, ensure_ascii=False, indent=1) + '\n', encoding='utf-8', newline='\n')
        print(f'書きました: {led.path.name}')
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description='画面の台帳と、いまの Figma・参照を照らす')
    ap.add_argument('cmd', nargs='?', choices=('check', 'list', 'init'))
    ap.add_argument('--config', type=Path)
    ap.add_argument('--direct', action='store_true', help='鍵があっても、直接読み取りの結果を使う')
    ap.add_argument('--state', type=Path)
    ap.add_argument('--transcript', type=Path, action='append')
    ap.add_argument('--write', action='store_true')
    ap.add_argument('--self-test', action='store_true')
    a = ap.parse_args(argv)
    if a.self_test:
        with figma_http.closed_network():
            return self_test()
    if not a.cmd or not a.config:
        print('check・list・init のどれかと、--config が要ります', file=sys.stderr)
        return 2
    try:
        return run(a)
    except LedgerError as e:
        print(f'**台帳を確かめられませんでした**: {e}', file=sys.stderr)
        return 2
    except READ_ERRORS as e:
        print(f'**台帳を確かめられませんでした**: 形が違います（{type(e).__name__}: {e}）', file=sys.stderr)
        return 2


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

    base = {'freshness': 'fresh.json', 'zones': {'confirmed': ['Design'], 'review': ['Design/確認中'], 'retired': ['Design/退役', 'Archive']},
            'screens': {'1:1': {'name': 'ホーム', 'at': 'Design/A', 'state': 'confirmed'},
                        '1:2': {'name': '検索', 'at': 'Design/確認中', 'state': 'review'},
                        '1:3': {'name': '旧ホーム', 'at': 'Archive', 'state': 'retired', 'replacedBy': '1:1'}},
            'references': ['map.json'], 'requests': ['req.md']}
    # いまの Figma: ID → (名前, ページ, [区画], 見えるか)
    live0 = {'1:1': ('ホーム', 'Design', ['A'], True), '1:2': ('検索', 'Design', ['確認中'], True), '1:3': ('旧ホーム', 'Archive', [], True)}
    url = 'https://www.figma.com/design/KEY/x?node-id='
    real, old_token = figma_http.fetch_json, os.environ.pop('FIGMA_TOKEN', None)
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)

        def put(name, doc):
            (root / name).write_text(doc if isinstance(doc, str) else json.dumps(doc, ensure_ascii=False), encoding='utf-8')

        def tree(live, only=None):
            pages = {}
            for i, (n, page, secs, vis) in live.items():
                if only and i not in only:
                    continue
                kids = pages.setdefault(page, {'id': f'p{page}', 'name': page, 'type': 'CANVAS', 'children': []})['children']
                for s in secs:
                    kids.append({'id': f's{s}{i}', 'name': s, 'type': 'SECTION', 'children': []})
                    kids = kids[-1]['children']
                kids.append({'id': i, 'name': n, 'type': 'FRAME', 'visible': vis, 'children': [{'id': f'9{i}', 'name': '中', 'type': 'FRAME'}]})
            return {'document': {'type': 'DOCUMENT', 'children': list(pages.values())}}

        def fake(live, broken=None):
            def fetch(u, tok, timeout):
                if broken:
                    raise figma_http.FigmaHttpError('timeout', '時間切れ')
                q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(u).query))
                ids = q.get('ids', '').split(',')
                if '/nodes' in u:
                    pages = {p['id']: p for p in tree(live)['document']['children']}
                    return {'nodes': {i: {'document': pages[i]} if i in pages else {'document': {}} if i in live else None for i in ids}}
                return tree(live, ids if q.get('ids') else None)
            return fetch

        def go(led=None, live=None, cmd='check', maps='{}', req='', broken=None, frames=('1:1',), more=(), conf=None):
            put('fresh.json', {'fileKey': 'KEY', 'pageScope': 'scope.json', 'framesExport': 'frames.json', **(conf or {})})
            put('scope.json', {'allowed': ['Design']})
            put('frames.json', {'frames': {i: {'rows': ['x']} for i in frames}})
            put('map.json', maps)
            put('req.md', req)
            put('ledger.json', led or base)
            figma_http.fetch_json, os.environ['FIGMA_TOKEN'] = fake(live or live0, broken), 'dummy'
            out = io.StringIO()
            try:
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                    rc = main([cmd, '--config', str(root / 'ledger.json'), *more])
            finally:
                figma_http.fetch_json = real
                os.environ.pop('FIGMA_TOKEN', None)
            return rc, out.getvalue()

        def with_(path, value, d=None):
            d = copy.deepcopy(d or base)
            at = d
            for k in path[:-1]:
                at = at[k]
            if value is None:
                del at[path[-1]]
            else:
                at[path[-1]] = value
            return d

        rc, out = go(maps='{"a": "1:1"}', req=f'確定: {url}1-1\n未確定: {url}1-2')
        ck(rc == 0, f'食い違いが無いのに 0 でない: {out}')
        live = lambda **k: {**live0, **{i.replace('_', ':').lstrip('n'): v for i, v in k.items()}}   # noqa: E731
        ref = '{"screen": "1:1",\n "url": "node-id=1-1"}'
        for why, kw, words in (
                ('移動', {'live': live(n1_1=('ホーム', 'Design', ['B'], True))}, ['へ移っています']),
                ('退役の区画へ', {'live': live(n1_1=('ホーム', 'Design', ['退役'], True)), 'maps': ref}, ['退役の区画', 'map.json:1', 'map.json:2', 'frames.json:1']),
                ('未確定の区画へ', {'live': live(n1_1=('ホーム', 'Design', ['確認中'], True))}, ['未確定の区画']),
                ('宣言の無い場所へ', {'live': live(n1_1=('ホーム', 'Sandbox', [], True))}, ['zones のどれにも']),
                ('消えた', {'live': {k: v for k, v in live0.items() if k != '1:1'}, 'maps': ref}, ['消えています', 'map.json:1', '置き換え先 1:1']),
                ('改名', {'live': live(n1_1=('Home', 'Design', ['A'], True)), 'maps': '{"screen": "ホーム"}'}, ['名前が「Home」', 'map.json:1']),
                ('非表示の公開', {'live': live(n1_1=('ホーム', 'Design', ['A'], False))}, ['非表示']),
                ('退役の参照が残る', {'maps': '{"x": "1:3"}'}, ['退役した画面です', 'map.json:1']),
                ('退役の画面が書き出しに残る', {'frames': ('1:1', '1:3')}, ['退役した画面です', 'frames.json']),
                ('消えた退役の参照が残る', {'live': {k: v for k, v in live0.items() if k != '1:3'}, 'maps': '{"x": "1:3"}'}, ['Figma からも消えた']),
                ('台帳に無い', {'live': live(n5_5=('新', 'Design', ['A'], True))}, ['台帳にありません']),
                ('書き出しに無い', {'frames': ('8:8',)}, ['書き出しにありません', '8:8: 書き出しにありますが']),
                ('置き換え先が未確定', {'led': with_(['screens', '1:3', 'replacedBy'], '1:2')}, ['置き換え先 1:2']),
                ('前の名前が残る', {'led': with_(['screens', '1:1', 'formerNames'], ['トップ']), 'maps': '["トップ"]'}, ['前の名前「トップ」']),
                ('書き出しのファイル名に残る', {'maps': '["screens-1-3.json"]'}, ['退役した画面です', 'map.json:1']),
                ('依頼の ID が無い', {'req': f'{url}7-7'}, ['req.md:1', '7:7 が Figma にありません']),
                ('退役の画面への、言葉の無いリンク', {'req': f'この画面を実装してください {url}1-3'}, ['req.md:1', '退役した画面 旧ホーム']),
                ('名前で書いた退役の画面', {'maps': '{"screen": "旧ホーム"}'}, ['退役した画面です', 'map.json:1']),
                ('消えた退役の画面の名前', {'live': {k: v for k, v in live0.items() if k != '1:3'}, 'maps': '["旧ホーム"]'}, ['Figma からも消えた', 'map.json:1']),
                ('ハイフンの ID', {'maps': '["1-3"]'}, ['退役した画面です', 'map.json:1']),
                ('部品の中の ID', {'maps': '["I5:5;1:3"]'}, ['退役した画面です', 'map.json:1']),
                ('残す宣言の無いほうの参照', {'led': with_(['keep'], {'map.json#1:1': '別の画面'}), 'maps': '["1:3"]'}, ['map.json:1']),
                ('退役だけを並べた行の、確定の画面', {'req': f'退役 {url}1-1 {url}1-1'}, ['「退役」と書いてありますが']),
                ('退役の画面と並べた行の、確定の画面', {'req': f'退役した画面は次の2つ {url}1-3 {url}1-1'}, ['「退役」と書いてありますが、ホーム', 'replacedBy']),
                ('台帳の置き換え先でない、確定の画面', {'led': with_(['screens', '1:3'], {'name': '旧ホーム', 'at': 'Archive', 'state': 'retired', 'why': '使わない'}), 'req': f'退役 {url}1-3 を {url}1-1 に置き換える'}, ['「退役」と書いてありますが、ホーム']),
                ('確定と書いた行に混ざる退役の画面', {'req': f'確定 {url}1-1 {url}1-3'}, ['「確定」と書いてありますが、旧ホーム']),
                ('依頼の状態が違う', {'req': f'確定した画面 {url}1%3A2'}, ['「確定」と書いてありますが'])):
            rc, out = go(**kw)
            ck(rc == 1 and all(w in out for w in words), f'**{why}を言わない**（{rc}）{out}')
        for why, kw in (('未確定の中の「確定」', {'req': f'未確定 {url}1-2'}), ('別のファイルのリンク', {'req': 'https://www.figma.com/design/OTHER/x?node-id=7-7'}),
                        ('似た ID', {'maps': '["11:3", "1:33", "1:3:4", "2024-1-3"]'}), ('名前の一部', {'led': with_(['screens', '1:1', 'formerNames'], ['トップ']), 'maps': '["トップページ"]'}),
                        ('比率', {'maps': '{"aspectRatio": "1:3", "比率": "1:3"}'}), ('ハイフンの日付や範囲', {'maps': '["2024-1-3", 1-3, "1-3-1"]'}),
                        ('退役だと書いてあるリンク', {'req': f'退役した画面: {url}1-3'}), ('退役を確定へ置き換える行', {'req': f'退役 {url}1-3 を {url}1-1 に置き換える'}),
                        ('残すと宣言した依頼', {'led': with_(['keep'], {'req.md': '過去の依頼'}), 'req': f'実装 {url}1-3'}),
                        ('確定の画面と同じ名前の、退役の画面', {'led': with_(['screens', '1:3', 'name'], 'ホーム'), 'live': live(n1_3=('ホーム', 'Archive', [], True)), 'maps': '["ホーム"]'}),
                        ('ID で残した参照', {'led': with_(['keep'], {'map.json#1:3': '過去の記録'}), 'maps': '["1:3"]'}), ('理由つきで残した参照', {'led': with_(['keep'], {'map.json': '過去の記録'}), 'maps': '["1:3"]'})):
            rc, out = go(**kw)
            ck(rc == 0, f'{why}で落ちた（{rc}）{out}')
        for why, kw in (('時間切れ', {'broken': True}), ('台帳が空', {'led': with_(['screens'], {})}), ('zones が無い', {'led': with_(['zones'], None)}),
                        ('確定の区画が無い', {'led': with_(['zones'], {'review': ['Design']})}), ('区画が2つの状態', {'led': with_(['zones', 'review'], ['Design'])}),
                        ('references が無い', {'led': with_(['references'], None)}), ('published が残っている', {'led': with_(['screens', '1:1', 'published'], True)}),
                        ('参照先が無い', {'led': with_(['references'], ['none'])}), ('参照先が空のフォルダ', {'led': with_(['references'], ['empty'])}),
                        ('状態の綴り', {'led': with_(['screens', '1:1', 'state'], 'done')}), ('退役に理由が無い', {'led': with_(['screens', '1:3', 'replacedBy'], None)}),
                        ('keep に理由が無い', {'led': with_(['keep'], {'map.json': ''})}), ('書き出しが空', {'frames': ()}),
                        ('ページが無い', {'live': {'1:1': ('ホーム', 'X', [], True), '1:2': live0['1:2'][:1] + ('X', [], True), '1:3': live0['1:3']}}),
                        ('直接読み取りの依頼が無い', {'more': ('--direct', '--state', str(root / 'none')), 'conf': {'screenLedger': 'ledger.json'}}),
                        ('直接読み取りに台帳を渡していない', {'more': ('--direct',)})):
            (root / 'empty').mkdir(exist_ok=True)
            rc, out = go(**kw)
            ck(rc == 2, f'**{why}のに 2 でない**（{rc}）{out}')
        # 落とさずに知らせる
        for why, kw, word in (('参照先が空', {'led': with_(['references'], [])}, '**見ていません**: 残っている参照'),
                              ('依頼が無い', {'led': with_(['requests'], None)}, '**見ていません**: 依頼の文'),
                              ('未確定へのリンク', {'req': f'実装してください {url}1-2'}, 'req.md:1: 検索（1:2）は、未確定の区画'),
                              ('どの区画にも当たらない画面', {'led': with_(['zones', 'confirmed'], ['Design/A']), 'live': live(n5_5=('新', 'Design', ['新しい区画'], True))}, 'zones のどれにも当たらない場所に 1 件'),
                              ('台帳に無い未確定の画面', {'live': live(n5_5=('新', 'Design', ['確認中'], True))}, '未確定の区画に 1 件'),
                              ('keep で残した退役へのリンク', {'led': with_(['keep'], {'req.md': '過去の依頼'}), 'req': f'実装 {url}1-3'}, 'にある画面です。keep の宣言で残しています'),
                              ('退役と同じ名前の参照', {'led': with_(['screens', '1:3', 'name'], 'ホーム'), 'live': live(n1_3=('ホーム', 'Archive', [], True)), 'maps': '["ホーム"]'}, '名前で書いた参照 1 か所'),
                              ('keep で残した', {'led': with_(['keep'], {'map.json#1:3': '過去の記録'}), 'maps': '["1:3"]'}, '残した参照: 1 件')):
            rc, out = go(**kw)
            ck(rc == 0 and word in out, f'**{why}ことを知らせない**（{rc}）{out}')
        rc, out = go(req=f'確定: {url}1-1')
        ck('知らせ' not in out and '見ていません' not in out and '残した参照' not in out, f'何も無いのに知らせた: {out}')
        rc, out = go(cmd='list', maps='["1:1"]')
        ck('| 1:1 | ホーム | Design/A | 確定 | してよい | ある |' in out and 'map.json:1' in out, f'一覧に所属と参照が出ない: {out}')
        rc, out = go(led=with_(['screens'], {}), cmd='init', more=('--write',))
        made = json.loads((root / 'ledger.json').read_text(encoding='utf-8'))['screens']
        ck(rc == 0 and made['1:1'] == {'name': 'ホーム', 'at': 'Design/A', 'state': 'confirmed'} and '1:3' not in made, f'init の中身が違う: {made}')
        ck(main(['check', '--config', str(root / 'none.json')]) == 2, '台帳が無いのに 2 でない')
    if old_token is not None:
        os.environ['FIGMA_TOKEN'] = old_token
    ck(main([]) == 2, '引数が無いのに 2 でない')
    for b in bad:
        print('NG:', b, file=sys.stderr)
    print('self-test:', 'OK' if not bad else f'NG {len(bad)} 件')
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
