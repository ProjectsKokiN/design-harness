#!/usr/bin/env python3
"""**鍵（FIGMA_TOKEN）を使わずに、書き出しがいまの Figma と同じかを確かめる**（#205・2026-12-23）。

`figma_freshness.py` は REST だけで読むので、鍵を使わない決まりの案件では、写しが古くても
「確かめられなかった（2）」のまま直せませんでした（同じ止まり方が5回）。この道具は、サインイン済みの
use_figma（Figma の MCP）で読んだ結果を使います。**版の番号は取れないので保証しません。**

## 使い方

    figma_direct.py start  --config design/figma-freshness.json   # 読む物を決めて、スクリプトを書き出す
    （出てきたスクリプトを、書いてあるとおりに use_figma へ渡す。戻りは写さなくてよい）
    figma_direct.py next   --config …    # 足りない読み取りのスクリプトを足す。そろっていれば結果を出す
    figma_direct.py check  --config …    # 結果だけ（verify.sh の段はこれ）

写しが古いと出たら、**変わった画面だけ**を取り直して差し替えます。

    figma_direct.py fetch  --config …    # 変わった画面・増えた画面の、行のハッシュを読むスクリプト
    figma_direct.py next   --config …    # 続けて、違う行だけを読むスクリプト（出なくなるまでくり返す）
    figma_direct.py apply  --config … --write   # そろったら差し替える。ほかの画面には触らない

    figma_direct.py status --config …    # Figma は読まず、写しを最後に確かめたのがいつかだけ言う

## 戻りを、手で写させない

use_figma の呼び出しと戻りは、Claude Code が会話の記録（`~/.claude/projects/` の .jsonl）に自分で残します。
この道具は**そこから直接読みます。**使うのは次を全部満たす呼び出しだけです。

- 渡したコードが、この道具の書いたスクリプトと同じ（依頼ごとの番号が入っていて、使い回せない）
- 渡した fileKey が、設定の fileKey と同じ
- 記録の時刻が、依頼より後で、上限（既定 120 分。設定の `directMaxAgeMinutes`。最大 1440）より新しい
- 戻りが切れておらず、一覧の件数とハッシュが合う

**守れない範囲**: 会話の記録そのものを書き換えられたら見抜けません。読み取りのあとの Figma の変更も見えません
（結果に「いつ読んだか」を必ず書きます）。変数の値も見ません（REST の検査と同じ）。

**見ていない所**: 器は、深すぎる子・引けない上書きを行にせず「読めなかったもの」に残します。インスタンスの中にも降りません。
そこだけが変わっても一致と出るので、**件数を必ず結果に書きます**（あるだけでは落としません。どの案件にもあるため）。

## 高さが読むたびに違うとき

Figma は、同じ画面の高さを読むたびに少し違う値で返すことがあります（2026-12-25 に実測）。高さか縦の位置だけが写しと違う画面は、
`next` が3回まで読み直します。**最後の読み取りが写しと同じになったら**「変わっていない」と見なし、揺れの可能性として名指しします。
写しの値が出なければ、いままでどおり違い（1）です。高さのほかも違う画面は、読み直さずに違いと言います。

## 写しの中で回すとき（`verify.sh at`・`snapshot`）

依頼は作業ツリーごとに .git の中に置くので、写しの中にはありません。写しを作った `verify_copy.py` が教える元の作業ツリーの
依頼を、**読むだけ**で使います。比べるのは写しの中の書き出しで、読み取りの条件（時刻・ハッシュ・画面のそろい）は同じです。
自分で作った別の作業ツリー（`git worktree add`）には引き継ぎません。そこで `start` からやり直します。

## 設定（figma-freshness.json。REST の検査と同じファイル）

    fileKey・export・framesExport・pageScope・stylesExport・descsExport … いまのまま使う
    framesExcluded     {"12:34": "理由"}   画面ではないので書き出しに入れない枠
    screenLedger       画面の台帳（tools/screen_ledger.py）。書くと、台帳の ID の置き場所も一緒に読む
    directMaxAgeMinutes   読み取りを使ってよい時間（分）

## 終了コード

    0  直接読み取りで、一致を確かめた
    1  違う（写しが古い・画面が増えた／消えた）
    2  確かめられなかった（読み取りが足りない・空・途中で切れた・古い・別のファイル・途中で Figma が動いた）
"""
import argparse
import datetime as dt
import functools
import hashlib
import json
import os
import re
import secrets
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _snapshot  # noqa: E402
import _utf8  # noqa: E402,F401
from digest_check import payload_digest  # noqa: E402
from frame_io import frame_hash, merge  # noqa: E402

EXPORTERS = Path(__file__).resolve().parent.parent / 'exporters'
#: use_figma の1回に渡す画面の数と行の数。重い読み取りが時間切れになるなら --rows-per-call で下げる
UNITS_PER_CALL, ROWS_PER_CALL = 150, 1500
#: use_figma に渡せるコードの上限（50,000 字）より手前で止める
CODE_LIMIT = 48000
#: 1回の戻りに載せる行の大きさ（上限は約 20KB）
CHUNK_BYTES = 14000
MAX_AGE, MAX_AGE_LIMIT = 120, 1440
ID_RX = re.compile(r'^I?\d+:\d+(?:;\d+:\d+)*$')
TOOL_RX = re.compile(r'(?:^|__)use_figma$')
SAVED_RX = re.compile(r'Full output saved to: (.+?\.(?:txt|json))\s')
READ_ERRORS = (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError)
HOW = '直接読み取り（use_figma）で確認'
#: 写しの中で回すとき、`verify_copy.py` が元の作業ツリーの場所を入れる
SOURCE_ENV = 'HARNESS_COPY_OF'


class NotSure(Exception):
    """確かめられなかった。**合格にも違反にも読み替えない。**"""


def dumps(o):
    return json.dumps(o, ensure_ascii=False, separators=(',', ':'))


def h64(s):
    """`exporters/direct_read.js` の h64 と同じ値。"""
    a, b = 0x811c9dc5, 0xdab5307e
    for x in s.encode('utf-16-le', errors='surrogatepass'):
        a = ((a ^ x) * 0x01000193) & 0xffffffff
        b = ((b ^ x) * 0x85ebca6b) & 0xffffffff
    return f'{a:08x}{b:08x}'


def now():
    return dt.datetime.now(dt.timezone.utc)


def when(s):
    t = dt.datetime.fromisoformat(str(s).replace('Z', '+00:00'))
    if t.tzinfo is None:
        raise ValueError(f'時刻に時差がありません: {s}')
    return t


def local(t):
    return t.astimezone().strftime('%Y-%m-%d %H:%M')


def read_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


# ── 案件の設定と、保存してある書き出し ─────────────────────────────

def loosen(row):
    """行から、高さと縦の位置を外した形（direct_read.js の loosen と同じ）。**高さだけの違いを、ほかの変更と分けて言うためだけに使う。**"""
    row = re.sub(r'^([0-9]+\|[\s\S]*?\|[A-Z_]+\|[-0-9.a-z]+\|)[-0-9.a-z]+\|([-0-9.a-z]+)\|[-0-9.a-z]+(?=\||\Z)', r'\1~|\2|~', row, count=1)
    row = re.sub(r'\|override=([0-9.]+)x[0-9.]+->([0-9.]+)x[0-9.]+(?=\||\Z)', lambda m: '' if m[1] == m[2] else f'|override={m[1]}->{m[2]}', row, count=1)
    row = re.sub(r'\|at=([-0-9., ]+)(?=\||\Z)', lambda m: '|at=' + re.sub(r',[-0-9.]+', ',~', m[1]), row, count=1)
    return re.sub(r'\|ov=[^|]*', lambda m: re.sub(r'"height":-?[0-9.]+', '"height":~', m[0]), row)      # 部品が上書きした高さ


class Unit:
    """比べる1つ（画面か、部品の変異）。"""

    def __init__(self, kind, name, section, rows, ids):
        self.kind, self.name, self.section, self.ids = kind, name, section or '', ids
        self.rows = rows

    @functools.cached_property
    def hash(self):
        return h64('\n'.join([self.section, self.name, *self.rows]))

    @functools.cached_property
    def loose(self):
        return h64('\n'.join([self.section, self.name, *map(loosen, self.rows)]))

    @functools.cached_property
    def ids_hash(self):
        return h64(dumps(self.ids)) if self.ids is not None else None

    @property
    def label(self):
        return f'{self.section}/{self.name}' if self.section else self.name


class Case:
    """設定ファイルから、読む物と比べる物をそろえる。足りなければ NotSure。"""

    def __init__(self, path):
        self.path = Path(path).resolve()
        try:
            self.conf = read_json(self.path)
        except READ_ERRORS as e:
            raise NotSure(f'設定を読めません: {path}（{type(e).__name__}）') from e
        if not isinstance(self.conf, dict):
            raise NotSure(f'設定の形が違います: {path}')
        self.base = self.path.parent
        self.file_key = str(self.conf.get('fileKey') or '')
        if not self.file_key or '{{' in self.file_key:
            raise NotSure('設定に fileKey がありません')
        scope = self.file('pageScope')
        if scope is None:
            raise NotSure('設定に pageScope がありません（読んでよいページを許可リストで決めます）')
        doc = self.load(scope)
        self.pages = doc.get('allowed') if isinstance(doc, dict) else None
        if not isinstance(self.pages, list) or not self.pages or not all(isinstance(p, str) and p for p in self.pages):
            raise NotSure(f'{scope.name} の allowed（読んでよいページ）が空です')
        self.excluded = self.conf.get('framesExcluded') or {}
        if not isinstance(self.excluded, dict) or not all(isinstance(v, str) and v.strip() for v in self.excluded.values()):
            raise NotSure('framesExcluded は {"画面の ID": "理由"} の形で書いてください（理由の無い除外は認めません）')
        self.unseen = []      # 読めない・比べられない物（あれば合格にしない）
        self.frames_path = self.file('framesExport')
        self.frames_doc, self.units = None, {}
        self._frames()
        self._components()
        self.styles = self._styles()
        self.sources = self._sources(doc, scope)
        self.ledger_ids = self._ledger()
        self.max_age = self.conf.get('directMaxAgeMinutes', MAX_AGE)
        if isinstance(self.max_age, bool) or not isinstance(self.max_age, int) or not 0 < self.max_age <= MAX_AGE_LIMIT:
            raise NotSure(f'directMaxAgeMinutes は 1〜{MAX_AGE_LIMIT} の整数で書いてください')

    def file(self, key):
        v = self.conf.get(key)
        return (self.base / v).resolve() if v else None

    @staticmethod
    def load(path):
        try:
            return read_json(path)
        except READ_ERRORS as e:
            raise NotSure(f'{Path(path).name} を読めません（{type(e).__name__}）') from e

    def _frames(self):
        if self.frames_path is None:
            self.unseen.append('画面: 設定に framesExport がありません')
            return
        self.frames_doc = self.load(self.frames_path)
        frames = self.frames_doc.get('frames') if isinstance(self.frames_doc, dict) else None
        if not isinstance(frames, dict) or not frames:
            raise NotSure(f'{self.frames_path.name} に画面（frames）がありません。空の写しを「一致」とは言えません')
        for fid, f in frames.items():
            rows = f.get('rows') if isinstance(f, dict) else None
            if not ID_RX.match(fid) or not isinstance(rows, list) or not rows or not isinstance(f.get('name'), str):
                raise NotSure(f'{self.frames_path.name} の {fid} が読めません（ID・name・rows が要ります）')
            self.units[fid] = Unit('frame', f['name'], f.get('section'), rows, f.get('ids'))

    def _components(self):
        """部品。変異ごとの ID と行を持つ形（export_components.js）だけを比べる。"""
        path = self.file('export')
        self.has_components = path is not None
        self.component_excluded, self.no_rows, self.duplicates, self.compared = set(), set(), set(), set()
        if path is None:
            return
        doc = self.load(path)
        meta = doc.get('$meta') or {}
        self.component_excluded = set(meta.get('excluded') or {})
        # 同じ名前の部品（#239）。正と宣言した物のほかは、書き出しに入らない
        self.duplicates = {i for d in (meta.get('同名の部品') or {}).values() if d.get('正') for i in d['ids'] if i != d['正']}
        for name, s in {**(doc.get('componentSets') or {}), **(doc.get('singleComponents') or {})}.items():
            variants = s.get('variants') if isinstance(s, dict) else None
            ok = isinstance(variants, dict) and variants and all(
                isinstance(v, dict) and v.get('id') and v.get('rows') for v in variants.values())
            if not ok:
                self.no_rows.add(name)
                self.unseen.append(f'部品 {name}: 書き出しが変異ごとの行を持たない形なので、直接読み取りでは比べられません')
                continue
            for key, v in variants.items():
                base = name.removesuffix(f'#{s.get("id")}')     # 同名は `名前#ID` で書いてある。Figma の名前に戻す
                if not ((meta.get('同名の部品') or {}).get(base) or {}).get('正'):      # 正でないほうの部品は書き出しに無く、行の名前では区別できない
                    self.compared.add(base)
                full = base if s.get('kind') == 'single' or key == '-' else f'{base}/{key}'
                if v['id'] in self.units:
                    raise NotSure(f'ID が重なっています: {v["id"]}')
                self.units[v['id']] = Unit('component', full, '', v['rows'], v.get('ids'))

    def _styles(self):
        a, b = self.file('stylesExport'), self.file('descsExport')
        self.has_descs, self.half_styles = bool(a and b), bool(a) != bool(b)
        if not a:
            return None
        styles, descs = self.load(a), (self.load(b).get('textStyles') or {}) if b else {}
        out = {}
        for kind in ('text', 'paint', 'effect'):
            for s in styles.get(kind) or []:
                name = s.get('name') or s.get('n')
                if name:
                    out[(kind, name)] = h64((descs.get(name) or '').strip()) if kind == 'text' else None
        if not out:
            raise NotSure(f'{a.name} にスタイルが1つもありません')
        return out

    def _sources(self, scope_doc, scope):
        """page-scope.json の exports の出どころ（節の ID）。"""
        from figma_freshness import export_sources
        out = {}
        for rel in scope_doc.get('exports') or []:
            f = scope.parent / rel
            if not f.exists():
                self.unseen.append(f'exports の {rel}: ファイルがありません')
                continue
            for i in export_sources(f, self.load(f)) or []:
                out.setdefault(i, []).append(rel)
        return out

    def _ledger(self):
        path = self.file('screenLedger')
        if path is None:
            return []
        import screen_ledger
        try:
            return screen_ledger.ids_to_look_up(path)
        except screen_ledger.LedgerError as e:
            raise NotSure(str(e)) from e

    def inside(self):
        """中を見ていないインスタンスの行の数。元の部品を、この検査で比べていない物（別のファイルの部品・分からない物も）。"""
        n = 0
        for row in (x for u in self.units.values() for x in u.rows if '|INSTANCE|' in x):
            of = re.search(r'\|of=((?:[^|\\]|\\.)*)', row)
            known = of and '|remote=1' not in row and any(of[1] == c or of[1].startswith(c + '/') for c in self.compared)
            n += not known
        return n

    @property
    def lookup(self):
        return sorted(set(self.sources) | set(self.ledger_ids))

    def candidate(self):
        """いまの候補（commit と、書き出しのハッシュ）。結果に書く。"""
        files = [p for p in (self.frames_path, self.file('export')) if p]
        try:
            top = _snapshot.text(self.base, 'rev-parse', '--short', 'HEAD')
            dirty = _snapshot.text(self.base, 'status', '--porcelain', '--', *map(str, files)) if files else ''
        except _snapshot.SnapshotError:
            top, dirty = 'commit なし', ''
        marks = '・'.join(f'{p.name} {hashlib.sha256(p.read_bytes()).hexdigest()[:12]}' for p in files)
        return f'{top}{"（書き出しに未コミットの変更あり）" if dirty else ""}・{marks}'


# ── 依頼（読む物とスクリプト）──────────────────────────────────

def state_dir(case, given=None):
    if given:
        return Path(given).resolve()
    try:
        return place_of(case.base, case.path)
    except _snapshot.SnapshotError as e:
        raise NotSure(f'依頼の置き場を決められません（--state で渡せます）: {e}') from e


def place_of(base, path):
    rel = _snapshot.text(base, 'rev-parse', '--git-path', 'harness-figma-direct')
    return (base / rel).resolve() / hashlib.sha256(str(path).encode('utf-8')).hexdigest()[:12]


def read_dir(case, folder, given=None):
    """依頼を読む場所。写しの中に依頼が無ければ、元の作業ツリーの物（**読むだけ。書かない**）。"""
    source = os.environ.get(SOURCE_ENV)
    if given or not source or (Path(folder) / 'request.json').exists():
        return folder
    try:
        top = Path(_snapshot.text(case.base, 'rev-parse', '--show-toplevel')).resolve()
        source = Path(source).resolve()
        there = place_of(source, source / case.path.relative_to(top))
    except (_snapshot.SnapshotError, ValueError):
        return folder
    return there if (there / 'request.json').exists() else folder


def exporter_core():
    """export_frames.js の、行を作る部分。行だけの注釈と字下げは落とす（会話を通る量を減らす）。"""
    src = (EXPORTERS / 'export_frames.js').read_text(encoding='utf-8')
    return strip_js(src[src.index('function h('):src.index('const SECTIONS')])


def strip_js(src):
    out, inside = [], False
    for line in src.splitlines():
        s = line.strip()
        if inside:
            inside = '*/' not in s
            continue
        if s.startswith('/*'):
            inside = '*/' not in s
            continue
        if s and not s.startswith('//'):
            out.append(s)
    return '\n'.join(out)


class Request:
    def __init__(self, folder, data):
        self.dir, self.data = Path(folder), data

    @classmethod
    def open(cls, folder):
        p = Path(folder) / 'request.json'
        if not p.exists():
            raise NotSure('直接読み取りの依頼がありません。figma_direct.py start から始めてください')
        try:
            d = read_json(p)
            when(d['created'])
            if not d['nonce'] or not isinstance(d['scripts'], list):
                raise ValueError('形が違います')
        except READ_ERRORS as e:
            raise NotSure(f'依頼の記録を読めません（{type(e).__name__}）。start からやり直してください') from e
        return cls(folder, d)

    @classmethod
    def new(cls, folder, case, rows_per_call):
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        for old in folder.glob('[0-9][0-9][0-9]-*.js'):
            old.unlink()
        return cls(folder, {'nonce': secrets.token_hex(8), 'created': now().isoformat(), 'fileKey': case.file_key,
                            'pages': case.pages, 'rowsPerCall': rows_per_call, 'fetch': [], 'full': [], 'scripts': []})

    def save(self):
        (self.dir / 'request.json').write_text(json.dumps(self.data, ensure_ascii=False, indent=1) + '\n',
                                               encoding='utf-8', newline='\n')

    def add(self, case, mode, **args):
        seq = len(self.data['scripts']) + 1
        req = {'nonce': self.data['nonce'], 'seq': seq, 'mode': mode, 'pages': self.data['pages'], 'ids': [],
               'lookup': [], 'start': 0, 'components': case.has_components, 'styles': case.styles is not None, **args}
        core = '' if mode == 'inventory' else exporter_core() + '\n'
        tail = strip_js((EXPORTERS / 'direct_read.js').read_text(encoding='utf-8'))
        code = f'const REQ = {json.dumps(req, ensure_ascii=False)};\n{core}{tail}\n'
        if len(code) > CODE_LIMIT:
            raise NotSure(f'スクリプトが長すぎます（{len(code)} 字）。--rows-per-call を下げてください')
        name = f'{seq:03d}-{mode}.js'
        (self.dir / name).write_text(code, encoding='utf-8', newline='\n')
        self.data['scripts'].append({'seq': seq, 'mode': mode, 'file': name, 'sha': code_sha(code), 'args': args})

    def of(self, mode):
        return [s for s in self.data['scripts'] if s['mode'] == mode]

    def add_digests(self, case, ids, **more):
        batch, rows = [], 0
        for i in ids:
            n = len(case.units[i].rows) if i in case.units else 100
            if batch and (len(batch) >= UNITS_PER_CALL or rows + n > self.data['rowsPerCall']):
                self.add(case, 'digest', ids=batch, **more)
                batch, rows = [], 0
            batch.append(i)
            rows += n
        if batch:
            self.add(case, 'digest', ids=batch, **more)


def code_sha(code):
    return hashlib.sha256(code.replace('\r\n', '\n').strip().encode('utf-8', 'surrogatepass')).hexdigest()


# ── 会話の記録から、呼び出しと戻りを拾う ────────────────────────────

def transcript_files(roots, since):
    if not roots:
        roots = [Path(os.environ.get('CLAUDE_CONFIG_DIR') or Path.home() / '.claude') / 'projects']
    out = []
    for r in map(Path, roots):
        for f in ([r] if r.is_file() else sorted(r.rglob('*.jsonl'))):
            try:
                if f.stat().st_mtime >= since.timestamp() - 1:
                    out.append(f)
            except OSError:
                continue
    return out


def result_text(block, log):
    """戻りの文字。大きくて別のファイルに分けて残された物は、その会話のフォルダの中だけを読む。"""
    c = block.get('content')
    texts = [c] if isinstance(c, str) else [x.get('text', '') for x in c or [] if isinstance(x, dict)]
    m = SAVED_RX.search(texts[0][:2000]) if texts and texts[0].startswith('<persisted-output>') else None
    if m:
        p = Path(m.group(1)).resolve()
        homes = [log.with_suffix('').resolve(), log.parent.parent.resolve()]
        if p.parent.name != 'tool-results' or p.stem != block.get('tool_use_id') or p.parent.parent not in homes:
            return []
        texts = [p.read_text(encoding='utf-8')]
    return texts


def collect(req, roots=None):
    """{seq: {at, data | problem}}。同じスクリプトを何度か渡していれば、読めた中で最後の物。"""
    nonce, created = req.data['nonce'], when(req.data['created'])
    by_sha = {s['sha']: s for s in req.data['scripts']}
    got, notes = {}, []
    for log in transcript_files(roots, created):
        calls = {}
        with open(log, encoding='utf-8', errors='replace') as lines:
            for line in lines:
                if nonce not in line and not any(i in line for i in calls):
                    continue
                try:
                    d = json.loads(line)
                    blocks = d['message']['content']
                    at = when(d['timestamp'])
                except READ_ERRORS:
                    continue      # 書きかけの行・別の種類の行
                for b in blocks if isinstance(blocks, list) else []:
                    if not isinstance(b, dict):
                        continue
                    if d.get('type') == 'assistant' and b.get('type') == 'tool_use' and TOOL_RX.search(str(b.get('name'))):
                        given = b.get('input') or {}
                        if nonce not in str(given.get('code')):
                            continue
                        s = by_sha.get(code_sha(str(given['code'])))
                        if s is None:
                            notes.append('渡したコードが、書き出したスクリプトと違う呼び出しがあります（使いません）')
                        elif given.get('fileKey') != req.data['fileKey']:
                            notes.append(f'{s["file"]}: 別の Figma ファイルに渡しています（使いません）')
                        else:
                            calls[b['id']] = s
                    elif d.get('type') == 'user' and b.get('type') == 'tool_result' and b.get('tool_use_id') in calls:
                        s = calls[b['tool_use_id']]
                        one = read_result(b, log, s, nonce)
                        if at < created:
                            one = {'problem': '依頼より前の時刻です'}
                        old = got.get(s['seq'])
                        if old is None or 'data' not in old or ('data' in one and at >= old['at']):
                            got[s['seq']] = {'at': at, **one}
    return got, sorted(set(notes))


#: Figma が、時間のかかりすぎた1本を止めたときの文
LATE_RX = re.compile(r'deadline|timed?[ -]?out|time limit|took too long', re.I)


def read_result(block, log, script, nonce):
    if block.get('is_error'):
        c = block.get('content')
        said = ' '.join((c if isinstance(c, str) else ' '.join(str(x.get('text', '')) for x in c or [] if isinstance(x, dict))).split())
        return {'problem': 'use_figma が失敗しました' + (f': {said[:160]}' if said else ''), 'failed': True, 'late': bool(LATE_RX.search(said))}
    try:
        texts = result_text(block, log)
    except (OSError, ValueError):
        texts = []
    for t in texts:
        try:
            d = json.loads(t)
        except ValueError:
            continue
        if isinstance(d, dict) and d.get('nonce') == nonce and d.get('seq') == script['seq'] and d.get('mode') == script['mode']:
            return {'problem': str(d['error'])} if d.get('error') else {'data': d}
    return {'problem': '戻りを読めません（途中で切れたか、形が違います）'}


# ── そろっているかを見て、比べる ──────────────────────────────────

class Reading:
    """依頼1つぶんの読み取り。**そろっていなければ NotSure。**"""

    def __init__(self, case, req, roots=None):
        self.case, self.req = case, req
        if req.data['fileKey'] != case.file_key or req.data['pages'] != case.pages:
            raise NotSure('依頼のあとに設定（fileKey・読んでよいページ）が変わりました。start からやり直してください')
        self.got, self.notes = collect(req, roots)
        self.used = []

    def missing(self, modes=('inventory', 'digest')):
        out = []
        for s in self.req.data['scripts']:
            g = self.got.get(s['seq'])
            if s['mode'] in modes and (g is None or 'data' not in g):
                out.append(f'{s["file"]}（{g["problem"] if g else "まだ渡していません"}）')
        return out

    def need(self, modes):
        bad = self.missing(modes)
        if bad:
            raise NotSure(f'読み取りが {len(bad)} 件足りません: ' + '、'.join(bad[:8]) + (' ほか' if len(bad) > 8 else ''))

    def data(self, script):
        g = self.got[script['seq']]
        self.used.append(g['at'])
        return g['data']

    def inventory(self):
        """(一覧, 続きの始まり)。続きが無ければ None。"""
        parts, items, at, seen = self.req.of('inventory'), [], 0, set()
        for s in parts:
            d = self.data(s)
            if d['start'] != at or d['next'] - d['start'] != len(d['items']):
                raise NotSure('一覧の読み取りが続いていません。start からやり直してください')
            seen.add((d['listHash'], d['total']))
            items += d['items']
            at = d['next']
        if len(seen) != 1:
            raise NotSure('一覧を読んでいる途中で Figma が動きました。start からやり直してください')
        list_hash, total = seen.pop()
        if at < total:
            if not parts or not self.data(parts[-1])['items']:
                raise NotSure('一覧の1件が大きすぎて読めません')
            return items, at
        if h64(dumps(items)) != list_hash:
            raise NotSure('一覧のハッシュが合いません（戻りの一部が欠けています）')
        return items, None

    def digests(self):
        """画面ごとの [行の数, 行のハッシュ, ID のハッシュ, 読めなかった数, 高さを外したハッシュ]。読み直した物は、いちばん新しい値。"""
        return {i: v[-1] for i, v in self.history().items()}

    def history(self):
        """{ID: 読んだ値の全部（古い順）}"""
        out = {}
        for s in self.req.of('digest'):
            units = {u[0]: u[1:] for u in self.data(s)['units']}
            if set(units) != set(s['args']['ids']):
                raise NotSure(f'{s["file"]}: 頼んだ画面が全部は返っていません')
            for k, v in units.items():
                if v[0] is not None and (len(v) != 5 or not v[0]):
                    raise NotSure(f'{s["file"]}: {k} の行が空です')
                out.setdefault(k, []).append(v)
        return out

    def ghosts(self):
        """層に結んであるのに、変数の一覧に出ない変数（#239）: ({ID: 名前と場所}, 全部で何件か分からないか)。"""
        out, partial = {}, False
        for s in self.req.of('digest'):
            g = self.data(s).get('ghosts')
            if g is None:
                partial = True
                continue
            partial = partial or g['total'] > len(g['first'])
            for v in g['first']:
                out.setdefault(v['id'], v)
        return out, partial

    def check_age(self):
        first = min(self.used)
        age = (now() - first).total_seconds() / 60
        if age > self.case.max_age:
            raise NotSure(f'読み取りが古くなっています（{local(first)}・上限 {self.case.max_age} 分）。start からやり直してください')
        if age < -5:
            raise NotSure('読み取りの時刻が、いまより先です')
        return first


#: 高さだけが違う画面を、続けて読み直す回数。値が行き来しているなら、3回のうちに写しの値がほぼ必ず出る
REREADS = 3


def only_height(unit, v):
    """写しとの違いが、高さと縦の位置だけか。"""
    return v[0] is not None and v[1] != unit.hash and v[4] == unit.loose and unit.ids_hash in (None, v[2])


def evaluate(case, req, roots=None):
    """(違い, 見ていない物, 報告に使う値)。足りなければ NotSure。"""
    r = Reading(case, req, roots)
    r.need(('inventory', 'digest'))
    items, rest = r.inventory()
    if rest is not None:
        raise NotSure('一覧の続きがあります。figma_direct.py next で続きのスクリプトを出してください')
    history = r.history()
    now_units = {i: v[-1] for i, v in history.items()}
    lost = [i for i in case.units if i not in now_units]
    if lost:
        raise NotSure(f'依頼のあとに書き出しの画面が増えています（{len(lost)} 件）。start からやり直してください')
    placed = {x[1]: x[2:] for x in items if x[0] == 'at'}
    if set(case.lookup) - set(placed):
        raise NotSure('依頼のあとに、台帳か exports の ID が増えています。start からやり直してください')
    first = r.check_age()
    pages = {x[2] for x in items if x[0] == 'page'}
    gone_pages = [p for p in case.pages if p not in pages]
    if gone_pages:
        raise NotSure(f'許可したページが Figma にありません: {gone_pages}（改名されたかもしれません。いまのページ: {sorted(pages)}）')
    diff, new = {}, []
    frames = {x[1]: x for x in items if x[0] == 'frame'}
    parts = {x[1]: x for x in items if x[0] == 'component'}
    if case.units or case.frames_path:
        for fid, x in frames.items():
            if case.frames_path and fid not in case.units and fid not in case.excluded:
                new.append(fid)
                diff[fid] = f'Figma にしか無い画面: {"/".join([*x[4], x[2]])}（{fid}）'
    if case.has_components:
        for cid, x in parts.items():
            if cid not in case.units and x[2] not in case.component_excluded | case.no_rows:
                if len(x) > 4 and x[4] in case.duplicates:
                    continue      # 同名のうち、正でないと宣言した物
                diff[cid] = f'Figma にしか無い部品: {x[2]}{"/" + x[3] if x[3] else ""}（{cid}）'
    changed, shaky = [], []
    for i, u in case.units.items():
        inside = i in (frames if u.kind == 'frame' else parts)
        what = '画面' if u.kind == 'frame' else '部品'
        if now_units[i][0] is None:
            diff[i] = f'{what}が Figma から消えています: {u.label}（{i}）。推測で直さず、置き換え先を確かめてください'
        elif not inside:
            diff[i] = f'{what}が、読んでよいページの画面の置き場から外れています: {u.label}（{i}）'
        elif only_height(u, now_units[i]):
            changed.append(i)
            shaky.append(i)
            values = len({v[1] for v in history[i]})
            diff[i] = (f'**{what}の高さか縦の位置だけが違います: {u.label}（{i}）**。'
                       + (f'{len(history[i])} 回読んで {values} 通りの値が返りました。**揺れの可能性**があります（写しと同じ値は、最後の読み取りでは出ていません）' if values > 1 else
                          f'{len(history[i])} 回読んで、どれも同じ値でした。**変わった可能性が高い**です' if len(history[i]) > REREADS else
                          'Figma は同じ画面の高さを読むたびに少し違う値で返すことがあり、**揺れの可能性**と、変わったのとを区別できません。figma_direct.py next で読み直してください'))
        elif now_units[i][1] != u.hash:
            changed.append(i)
            diff[i] = f'**{what}が変わっています: {u.label}（{i}）**（行の数 {len(u.rows)} → {now_units[i][0]}）'
        elif u.ids_hash is not None and now_units[i][2] != u.ids_hash:
            changed.append(i)
            diff[i] = f'**{what}の見た目は同じですが、中のノードが作り直されています: {u.label}（{i}）**'
    for sid, rels in case.sources.items():
        if placed[sid][0] is None:
            diff[f'source {sid}'] = f'消えた節の書き出しが exports に残っています: {"、".join(rels)}（出どころ {sid}）'
    if case.styles is not None:
        live = {(x[1], x[2]): x[3] for x in items if x[0] == 'style'}
        for k in sorted(set(live) ^ set(case.styles)):
            diff[f'style {k}'] = f'{"Figma" if k in live else "書き出し"}にしか無いスタイル: {k[0]} {k[1]}'
        for k in sorted(set(live) & set(case.styles)):
            if case.has_descs and k[0] == 'text' and live[k] != case.styles[k]:
                diff[f'style {k}'] = f'スタイルの説明が違います: {k[1]}'
    unseen = list(case.unseen)
    if not case.units:
        unseen.append('比べる画面も部品もありません（0 件）')
    info = {'first': first, 'last': max(r.used), 'changed': changed, 'shaky': shaky, 'new': new,
            'shook': [i for i in case.units if i not in diff and len({v[1] for v in history[i]}) > 1], 'placed': placed, 'frames': frames,
            'unread': sum(v[3] for v in now_units.values() if v[0] is not None), 'inside': case.inside(), 'notes': r.notes, 'reading': r, 'no_ids': sum(u.ids is None for u in case.units.values()),
            'counts': {k: sum(u.kind == k for u in case.units.values()) for k in ('frame', 'component')},
            'excluded': [i for i in case.excluded if i in frames]}
    return diff, unseen, info


def report(case, req, folder, roots=None):
    try:
        diff, unseen, info = evaluate(case, req, roots)
    except NotSure as e:
        print(f'**直接読み取りで確かめられませんでした**: {e}', file=sys.stderr)
        for n in collect(req, roots)[1]:
            print(f'  - {n}', file=sys.stderr)
        return 2
    c = info['counts']
    print(f'{HOW}: 画面 {c["frame"]}・部品の変異 {c["component"]}（fileKey {case.file_key}・読んだ時刻 {local(info["first"])}〜{local(info["last"])}）')
    print(f'  比べた候補: {case.candidate()}')
    print('  **版の番号は取れないので保証しません。**このあとの Figma の変更と、変数の値は見ていません')
    print(f'  **見ていない所**: 器が読めなかったもの {info["unread"]} 件（深すぎる子・引けない上書きなど）・'
          f'部品の中 {info["inside"]} 件（元の部品を比べていないインスタンス）。ここだけが変わっていても分かりません')
    ghosts, partial = info['reading'].ghosts()
    if ghosts or partial:
        print(f'  注意: 層に結んであるのに、変数の一覧に出ない変数 {len(ghosts)} 件{"以上" if partial else ""}（消した変数の結びつきが残った物など。#239）')
        for v in ghosts.values():
            print(f'    {v["name"] or "（引けません）"}（{v["id"]}・例 {v["from"]}）')
    if info['no_ids']:
        print(f'  {info["no_ids"]} 件は、写しにノードの ID の一覧が無いので、行だけを比べました')
    for i in info['shook']:
        print(f'  **揺れの可能性**: {case.units[i].label}（{i}）は、読むたびに違う値が返りました。最後の読み取りが写しと同じなので、変わっていないと見なしました')
    if info['excluded']:
        print(f'  framesExcluded で外した枠: {len(info["excluded"])} 件')
    if case.styles is None:
        print('  スタイルの名前と説明は見ていません（stylesExport がありません）')
    elif not case.has_descs:
        print('  スタイルは名前だけを比べました。説明は見ていません（descsExport がありません）')
    rc = 1 if diff else 2 if unseen else 0
    for m in diff.values():
        print(f'  - {m}')
    for m in unseen:
        print(f'  - 見ていない: {m}')
    if diff:
        print(f'**写しが古くなっています（{len(diff)} 件）。**画面は figma_direct.py fetch → next → apply で、'
              '変わった物だけを差し替えられます')
    elif unseen:
        print('**見ていない物があるので、合格にしません**', file=sys.stderr)
    else:
        print('一致しました' + ('（上の「見ていない所」を除く）' if info['unread'] or info['inside'] or case.half_styles else ''))
    Path(folder).mkdir(parents=True, exist_ok=True)
    (Path(folder) / 'last.json').write_text(dumps({'at': info['first'].isoformat(), 'rc': rc, 'diff': len(diff)}) + '\n',
                                            encoding='utf-8', newline='\n')
    return rc


# ── 変わった画面だけを取り直す ─────────────────────────────────

def fetch(case, req, roots, only):
    diff, _, info = evaluate(case, req, roots)
    can = [i for i in info['changed'] if case.units[i].kind == 'frame'] + info['new']
    want = [i for i in only if i in can] if only else can
    if only and len(want) != len(set(only)):
        raise NotSure(f'変わった画面でも増えた画面でもない ID です: {sorted(set(only) - set(want))}')
    if not want:
        print('取り直す画面はありません' + ('（部品は、部品の書き出し器で取り直してください）' if diff else ''))
        return
    req.data['fetch'], req.data['full'] = want, []
    for k in range(0, len(want), 6):
        req.add(case, 'manifest', ids=want[k:k + 6])
    req.add_digests(case, [i for i in want if i in info['new']])
    req.save()
    print(f'{len(want)} 画面を取り直します')


def manifests(req, r):
    """最後に頼んだ取り直しの、画面ごとの行のハッシュ。"""
    out = {}
    for s in req.of('manifest'):
        if s['seq'] in r.got and 'data' in r.got[s['seq']]:
            out.update({i: (s['seq'], m) for i, m in r.data(s)['frames'].items() if i in req.data['fetch']})
    return out


def plan_rows(case, req, r):
    """違う行と「読めなかったもの」を、1回の戻りに収まる束にする。"""
    pieces = []
    for fid, (seq, m) in manifests(req, r).items():
        if m is None:
            raise NotSure(f'{fid} が Figma から消えています')
        old = case.units.get(fid)
        rows, ids = (old.rows, old.ids or []) if old and fid not in req.data['full'] else ([], [])
        for k in range(m['total']):
            if k >= len(rows) or k >= len(ids) or frame_hash(rows[k]) != m['hashes'][k]:
                pieces.append((fid, 'rows', k, m['bytes'][k] + 24))
        pieces += [(fid, 'unread', k, n + 4) for k, n in enumerate(m['unread'])]
    batch, used, out = {}, 0, []
    for fid, what, k, n in pieces:
        if n > CHUNK_BYTES:
            raise NotSure(f'{fid} の1行が大きすぎて、use_figma では取れません（{n} バイト）')
        if used + n > CHUNK_BYTES:
            out.append(batch)
            batch, used = {}, 0
        w = batch.setdefault(fid, {'rows': [], 'unread': [0, 0]})
        if what == 'rows':
            w['rows'].append(k)
        else:
            w['unread'] = [w['unread'][0] if w['unread'][1] else k, k + 1]
        used += n
    return out + ([batch] if batch else [])


def advance(case, req, roots):
    """次に要るスクリプトを足す。足したら True。"""
    r = Reading(case, req, roots)
    if r.missing(('inventory', 'digest', 'manifest', 'rows')):
        return False
    _, rest = r.inventory()
    if rest is not None:
        req.add(case, 'inventory', start=rest, lookup=case.lookup)
        req.save()
        return True
    if req.data['fetch'] and not [s for s in req.of('rows') if s['args'].get('round') == round_of(req)]:
        plans = plan_rows(case, req, r)
        for want in plans:
            req.add(case, 'rows', ids=list(want), want=want, round=round_of(req))
        req.save()
        return bool(plans)
    if req.data['fetch']:
        again = wobbled(req, r)
        for (of, fid), (s, _) in again.items():
            if s['args'].get('tries', 0) >= RETRIES:
                raise NotSure(wobble_text(again))
            req.add(case, 'rows', ids=[fid], want={fid: s['args']['want'][fid]}, round=round_of(req), of=of, tries=s['args'].get('tries', 0) + 1)
        req.save()
        return bool(again)
    # 高さだけが違う画面は、揺れかどうかを見るために読み直す（取り直したあとは、数え直す）
    since, now_units = len(req.of('manifest')), r.digests()
    shaky = [i for i, u in case.units.items() if i in now_units and only_height(u, now_units[i])]
    done = max([s['args']['again'] for s in req.of('digest') if s['args'].get('since') == since], default=0)
    if shaky and done < REREADS:
        print(f'高さか縦の位置だけが違う画面が {len(shaky)} 件あります。読むたびに値が変わる**揺れの可能性**があるので、読み直します（{done + 1}／{REREADS} 回目）')
        req.add_digests(case, shaky, again=done + 1, since=since)
        req.save()
        return True
    return False


#: 取り直しの途中で高さが揺れたとき、同じ行を読み直す回数
RETRIES = 6


def newest(req, r):
    """取り直した行の断片 {(初めのスクリプトの番号, 画面): (スクリプト, 中身)}。読み直した物は、新しいほう。"""
    out = {}
    for s in req.of('rows'):
        if s['args'].get('round') == round_of(req):
            for fid, d in r.data(s)['frames'].items():
                out[(s['args'].get('of', s['seq']), fid)] = (s, d)
    return out


def wobbled(req, r):
    """行のハッシュの一覧（manifest）と、高さだけが違うときに読んだ断片。**そのままつなぐと、別々の高さが混ざる。**"""
    got = manifests(req, r)
    return {k: x for k, x in newest(req, r).items() if x[1] and got[k[1]][1] and x[1]['frameHash'] != got[k[1]][1]['frameHash'] and x[1]['loose'] == got[k[1]][1]['loose']}


def wobble_text(again):
    return (f'{"、".join(sorted({fid for _, fid in again}))}: 高さが読むたびに違う値で返るので、1つの版にそろえられません（**揺れの可能性**）。'
            'fetch からやり直してください')


def round_of(req):
    return f'{req.of("manifest")[-1]["seq"]}-{len(req.data["full"])}'


def rebuilt(case, req, r):
    """取り直した画面。行・ID・全体のハッシュを全部照合してから返す。"""
    out, again = {}, []
    now_units = r.digests()
    if wobbled(req, r):
        raise NotSure(wobble_text(wobbled(req, r)) if any(s['args'].get('tries', 0) >= RETRIES for s, _ in wobbled(req, r).values()) else
                      '高さが揺れた行の読み直しが残っています。next で続きを出してください')
    chunks = [{fid: d} for (_, fid), (_, d) in newest(req, r).items()]
    got = manifests(req, r)
    if set(got) != set(req.data['fetch']):
        raise NotSure('取り直す画面の読み取りがそろっていません')
    for fid, (_, m) in got.items():
        meta = {'notReadCount': len(m['unread']), 'notReadHash': m['unreadHash']}
        head = {'mode': 'manifest', 'frames': {fid: m}, '$meta': meta}
        parts = []
        for c in chunks:
            if fid not in c:
                continue
            mine = {'notReadHash': c[fid]['unreadHash']}
            parts.append({'mode': 'rows', 'frames': {fid: c[fid]}, '$meta': mine})
            parts.append({'mode': 'notread', 'start': c[fid]['unreadStart'], 'items': c[fid]['unread'], '$meta': mine})
        old = case.units.get(fid)
        prev = {'frames': {fid: {'rows': old.rows, 'ids': old.ids}}} if old and fid not in req.data['full'] else None
        try:
            doc = merge(head, parts, prev)
        except ValueError as e:
            if prev is None:
                raise NotSure(f'取り直した行がそろいません: {e}') from e
            again.append(fid)        # 前の行を使い回せなかった（行は同じでも ID が違う）
            continue
        f = doc['frames'][fid]
        u = Unit('frame', f['name'], f['section'], f['rows'], f['ids'])
        if now_units[fid][1:3] != [u.hash, u.ids_hash] and not only_height(u, now_units[fid]):      # 高さだけなら、揺れの別の値
            raise NotSure(f'{fid}: 読み取りの途中で Figma が動きました。start からやり直してください')
        out[fid] = (f, doc['$meta']['読めなかったもの'])
    return out, again


def apply(case, req, roots, write, drop):
    r = Reading(case, req, roots)
    if not req.data['fetch'] and not drop:
        raise NotSure('取り直した画面がありません。figma_direct.py fetch から始めてください')
    r.need(('inventory', 'digest', 'manifest', 'rows'))
    now_units, new = r.digests(), {}
    if req.data['fetch']:
        if not [s for s in req.of('rows') if s['args'].get('round') == round_of(req)] and plan_rows(case, req, r):
            raise NotSure('行をまだ読んでいません。figma_direct.py next で続きを出してください')
        new, again = rebuilt(case, req, r)
        if again:
            req.data['full'] = sorted(set(req.data['full']) | set(again))
            req.save()
            raise NotSure(f'{"、".join(again)} は、中のノードが作り直されています。next で全部の行を読むスクリプトを出してください')
    r.check_age()
    for i in drop:
        if i not in case.units or now_units.get(i, [0])[0] is not None:
            raise NotSure(f'{i} は、Figma から消えた画面ではありません。外しません')
    text = case.frames_path.read_text(encoding='utf-8')
    doc = json.loads(text)
    frames, meta = doc['frames'], doc.setdefault('$meta', {})
    kept = {k: dumps(v) for k, v in frames.items() if k not in new and k not in drop}
    stale = set()
    for i in [*new, *drop]:
        stale |= {i, *flat((frames.get(i) or {}).get('ids') or [])}
    for fid, (f, _) in new.items():
        body = {**(frames.get(fid) or {}), **f}
        if not f['section']:
            body.pop('section', None)
        frames[fid] = body
    for i in drop:
        del frames[i]
    if any(dumps(frames[k]) != v for k, v in kept.items()) or len(frames) != len(kept) + len(new):
        raise NotSure('ほかの画面が変わってしまうので、書きません')
    old_unread = [x for x in meta.get('読めなかったもの') or []
                  if not (isinstance(x, dict) and str(x.get('instance')) in stale)]
    meta['読めなかったもの'] = old_unread + [x for _, u in new.values() for x in u]
    ghosts, partial = r.ghosts()
    fresh = {v['id']: v for s in req.of('manifest') for v in r.data(s).get('ghosts') or []} if req.data['fetch'] else {}
    if ghosts or fresh or '一覧に出ない変数' in meta:
        # 全部の画面を読んで分かった物だけを残す。数えきれなかったときは、前の物を消さない
        was = {v['id']: v for v in meta.get('一覧に出ない変数') or []}
        meta['一覧に出ない変数'] = [fresh.get(i) or was.get(i) or ghosts[i] for i in {**(was if partial else {}), **ghosts, **fresh}]
    if 'digest' in doc:
        body = dumps(frames)
        doc['digest'] = {'algo': 'FNV-1a 32bit', 'rows': len(frames), 'chars': len(body.encode('utf-16-le', 'surrogatepass')) // 2,
                         'value': frame_hash(body)}
    meta.setdefault('directUpdates', []).append(
        {'at': r.check_age().isoformat(), 'how': f'{HOW}。版の番号は保証しない', 'ids': sorted(new), 'dropped': sorted(drop)})
    if isinstance(meta.get('declared'), dict) and 'screens' in meta['declared']:
        meta['declared']['screens'] = len(frames)
    if 'payloadDigest' in meta:
        meta['payloadDigest'] = payload_digest(doc)
    print(f'差し替える画面 {len(new)}・外す画面 {len(drop)}・変えない画面 {len(kept)}')
    for i in [*new, *drop]:
        print(f'  - {i} {frames[i]["name"] if i in frames else "（外す）"}')
    if not write:
        print('まだ書いていません（--write で書きます）')
        return
    m = re.match(r'\{\n( +)', text)
    out = (json.dumps(doc, ensure_ascii=False, indent=len(m.group(1))) if m else dumps(doc)) + ('\n' if text.endswith('\n') else '')
    tmp = case.frames_path.with_name(case.frames_path.name + '.tmp')
    tmp.write_text(out, encoding='utf-8', newline='\n')
    os.replace(tmp, case.frames_path)
    req.data['fetch'] = []
    req.save()
    print(f'書きました: {case.frames_path.name}。生成物を作り直してから、もう一度 check を回してください')


def flat(ids):
    for i in ids:
        if isinstance(i, list):
            yield from i
        else:
            yield i


def status(case, folder):
    """**落ちる前に知らせる。**Figma は読まない。止めないので、いつも 0（設定を読めないときだけ 2）。"""
    last = None
    try:
        last = read_json(Path(folder) / 'last.json')
        at = when(last['at'])
        days = (now() - at).days
    except READ_ERRORS:
        last = None
    if last is None:
        print('Figma の写し: **この機体では、直接読み取りで確かめた記録がありません**（古いかどうか分かりません）')
    elif last.get('rc') == 1:
        print(f'Figma の写し: **最後に読んだとき（{local(at)}）は古くなっていました（{last.get("diff")} 件）。**その後に直したかは check で確かめます')
    elif last.get('rc') == 0:
        print(f'Figma の写し: 最後に一致を確かめたのは {local(at)}（{days} 日前）' + ('。**読み直してから作業を始めてください**' if days else ''))
    else:
        print(f'Figma の写し: 最後の読み取り（{local(at)}）では、全部は確かめられていません')
    try:
        made = _snapshot.text(case.base, 'log', '-1', '--format=%cs', '--', str(case.frames_path or case.path))
        print(f'  写しを最後に commit した日: {made or "まだ commit していません"}')
    except _snapshot.SnapshotError:
        print('  写しの commit の日は分かりません')
    print('  確かめ方: figma_direct.py start（鍵は要りません）')
    return 0


def show_scripts(req, r):
    todo = [s for s in req.data['scripts'] if 'data' not in r.got.get(s['seq'], {})]
    if not todo:
        return
    print(f'次の {len(todo)} 本を、**1本ずつ、中身を1字も変えずに** use_figma の code に渡してください'
          f'（fileKey は {req.data["fileKey"]}）。戻りを写す必要はありません:')
    for s in todo:
        print(f'  {req.dir / s["file"]}')
    print('渡し終わったら figma_direct.py next を回してください')


def run(a):
    case = Case(a.config)
    folder = state_dir(case, a.state)
    source = read_dir(case, folder, a.state)
    if a.cmd == 'status':
        return status(case, source)
    if a.cmd == 'start':
        if not case.units:
            raise NotSure('比べる画面も部品もありません（0 件）: ' + '、'.join(case.unseen))
        req = Request.new(folder, case, a.rows_per_call)
        req.add(case, 'inventory', lookup=case.lookup)
        req.add_digests(case, list(case.units))
        req.save()
        show_scripts(req, Reading(case, req, a.transcript))
        return 0
    if a.cmd == 'check':
        req = Request.open(source)
        if source != folder:
            print('依頼は、写しの元の作業ツリーの物を使います（書き込みはしません）')
        return report(case, req, folder, a.transcript)
    req = Request.open(folder)
    if a.cmd == 'fetch':
        fetch(case, req, a.transcript, a.ids)
    elif a.cmd == 'apply':
        apply(case, req, a.transcript, a.write, a.drop)
        return 0
    else:
        advance(case, req, a.transcript)
    r = Reading(case, req, a.transcript)
    if r.missing(('inventory', 'digest', 'manifest', 'rows')):
        for n in r.notes:
            print(f'注意: {n}')
        show_scripts(req, r)
        return 2 if a.cmd == 'next' else 0
    if req.data['fetch']:
        print('取り直す行がそろいました。figma_direct.py apply で中身を確かめ、--write で差し替えてください')
        return 0
    return report(case, req, folder, a.transcript)


def main(argv=None):
    ap = argparse.ArgumentParser(description='鍵を使わずに、書き出しがいまの Figma と同じかを確かめる')
    ap.add_argument('cmd', nargs='?', choices=('start', 'next', 'check', 'fetch', 'apply', 'status'))
    ap.add_argument('--config', type=Path)
    ap.add_argument('--state', type=Path, help='依頼の置き場（既定は .git の中）')
    ap.add_argument('--transcript', type=Path, action='append', help='会話の記録（既定は ~/.claude/projects）')
    ap.add_argument('--rows-per-call', type=int, default=ROWS_PER_CALL)
    ap.add_argument('--ids', nargs='*', default=[], help='fetch: この画面だけ')
    ap.add_argument('--drop', nargs='*', default=[], help='apply: Figma から消えた画面を写しから外す')
    ap.add_argument('--write', action='store_true')
    ap.add_argument('--self-test', action='store_true')
    a = ap.parse_args(argv)
    if a.self_test:
        return self_test()
    if not a.cmd or not a.config:
        print('start・next・check・fetch・apply・status のどれかと、--config が要ります', file=sys.stderr)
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
# 本物の器で行を作る試験は attack/figma_direct_test.mjs。ここは、戻りの照合と比べ方を見る

class FakeFigma:
    """見本の Figma。`run()` が direct_read.js と同じ形の戻りを作る。"""

    def __init__(self):
        self.units = {'1:1': ['frame', '最初', 'Home', ['0|最初|FRAME|300|400|0|0', '1|見出し😀|TEXT|10|20|0|0'], ['1:1', ['1:2', '1:3']]],
                      '1:9': ['frame', '次', 'Home', ['0|次|FRAME|300|400|0|0'], ['1:9']]}
        self.unread, self.parts, self.ghosts = 0, {}, []
        self.gone, self.pages = set(), ['Design', 'Archive']

    def run(self, req):
        base = {'nonce': req['nonce'], 'seq': req['seq'], 'mode': req['mode'], 'file': '見本'}
        live = {k: v for k, v in {**self.units, **self.parts}.items() if k not in self.gone}
        if req['mode'] == 'inventory':
            items = [['page', f'0:{k}', p] for k, p in enumerate(self.pages)]
            items += [['frame', k, v[1], 'Design', [v[2]], True] for k, v in live.items() if v[0] == 'frame']
            items += [['component', k, *v[1].rsplit('/', 1)] for k, v in live.items() if v[0] == 'component']
            items += [['at', i, *([live[i][1], 'Design', [live[i][2]], False, True, 'FRAME'] if i in live else [None])] for i in req['lookup']]
            end = min(len(items), req['start'] + 3)
            return {**base, 'total': len(items), 'start': req['start'], 'next': end, 'listHash': h64(dumps(items)), 'items': items[req['start']:end]}
        us = {i: live.get(i) for i in req['ids']}
        if req['mode'] == 'digest':
            return {**base, 'ghosts': {'total': len(self.ghosts), 'first': [{k: v for k, v in g.items() if k != 'values'} for g in self.ghosts[:10]]},
                    'units': [[i, len(u[3]), h64('\n'.join([u[2], u[1], *u[3]])), h64(dumps(u[4])), self.unread,
                               h64('\n'.join([u[2], u[1], *map(loosen, u[3])]))] if u else [i, None] for i, u in us.items()]}
        frames = {}
        for i, u in us.items():
            fh, unread = frame_hash(dumps([u[2], u[1], u[3]])), [{'instance': i, 'why': '見本'}]
            if req['mode'] == 'manifest':
                frames[i] = {'name': u[1], 'section': u[2], 'total': len(u[3]), 'hashes': [frame_hash(x) for x in u[3]], 'frameHash': fh, 'loose': h64('\n'.join([u[2], u[1], *map(loosen, u[3])])),
                             'idsHash': frame_hash(dumps(u[4])), 'bytes': [len(dumps([a, b]).encode()) for a, b in zip(u[3], u[4])],
                             'unread': [40], 'unreadHash': frame_hash(dumps(unread))}
            else:
                w = req['want'][i]
                frames[i] = {'frameHash': fh, 'loose': h64('\n'.join([u[2], u[1], *map(loosen, u[3])])), 'rows': {str(k): u[3][k] for k in w['rows']}, 'ids': {str(k): u[4][k] for k in w['rows']},
                             'unreadStart': w['unread'][0], 'unread': unread[slice(*w['unread'])], 'unreadHash': frame_hash(dumps(unread))}
        return {**base, 'frames': frames, **({'ghosts': self.ghosts} if req['mode'] == 'manifest' else {})}


def self_test():
    import contextlib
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
        fig, played = FakeFigma(), set()

        def frames(units):
            return {k: {'section': v[2], 'name': v[1], 'rows': list(v[3]), 'ids': v[4], 'board': 'そのまま'} for k, v in units.items()}

        def put(name, doc):
            (root / name).write_text(json.dumps(doc, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')

        def setup(**more):
            fig.__init__()
            for f in (root / 'log').iterdir():
                f.unlink()
            put('scope.json', {'allowed': ['Design']})
            put('frames.json', {'frames': frames(fig.units), '$meta': {'読めなかったもの': [{'instance': '1:1', 'why': '前'}, {'instance': '1:9', 'why': '残す'}]},
                                'digest': {}})
            put('conf.json', {'fileKey': 'KEY', 'framesExport': 'frames.json', 'pageScope': 'scope.json', **more})

        def cli(*args):
            out = io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                rc = main([args[0], '--config', str(root / 'conf.json'), '--state', str(root / 'state'),
                           '--transcript', str(root / 'log'), *args[1:]])
            return rc, out.getvalue()

        def play(key='KEY', state=root / 'state', tool='mcp__figma__use_figma', change=None, code=None, at=None, error=False, only=None, raw=None):
            """まだ渡していないスクリプトを全部渡し、アプリと同じ形で会話の記録に残す。"""
            req = Request.open(state)
            for s in req.data['scripts']:
                if s['sha'] in played or (only and s['mode'] != only):
                    continue
                played.add(s['sha'])
                text = (state / s['file']).read_text(encoding='utf-8')
                ans = fig.run(json.loads(text.split('\n')[0][len('const REQ = '):-1]))
                if change:
                    ans = change(ans)
                body = raw(dumps(ans)) if raw else dumps(ans)
                tid, t = secrets.token_hex(6), (at or now()).isoformat()
                rows = [{'type': 'assistant', 'timestamp': t, 'message': {'content': [
                            {'type': 'tool_use', 'id': tid, 'name': tool, 'input': {'fileKey': key, 'code': code(text) if code else text}}]}},
                        {'type': 'user', 'timestamp': t, 'message': {'content': [
                            {'type': 'tool_result', 'tool_use_id': tid, 'is_error': error, 'content': [{'type': 'text', 'text': body}]}]}}]
                with open(root / 'log' / 'a.jsonl', 'a', encoding='utf-8', newline='\n') as f:
                    f.write(''.join(dumps(x) + '\n' for x in rows))

        def full(**kw):
            """start から、続きが出なくなるまで。"""
            rc, out = cli('start')
            if rc:
                return rc, out
            for _ in range(4):
                play(**kw)
                rc, out = cli('next')
                if '渡し終わったら' not in out:
                    break
            return cli('check')

        setup()
        ck(cli('check')[0] == 2, '依頼が無いのに 2 でない')
        rc, out = full()
        ck(rc == 0 and HOW in out and '保証しません' in out, f'同じなのに 0 でない・保証の範囲を言わない: {rc} {out}')
        ck('最後に一致を確かめた' in cli('status')[1], 'status が最後の一致を言わない')
        ck('読めなかったもの 0 件' in out and '部品の中 0 件' in out and out.rstrip().endswith('一致しました'), f'見ていない所が無いことを言わない: {out}')
        # スタイルの設定が片方だけ: 名前は比べ、説明は見ていないと言う
        for key, name, rc_want, word in (('stylesExport', '本文', 1, 'にしか無いスタイル: text 本文'), ('descsExport', None, 0, '名前と説明は見ていません')):
            setup(**{key: 'half.json'})
            put('half.json', {'text': [{'name': name}]} if name else {'textStyles': {}})
            rc, out = full()
            ck(rc == rc_want and word in out and (rc or '（上の「見ていない所」を除く）' in out), f'**スタイルの設定が片方だけ（{key}）なのに、見たことにした**（{rc}）{out}')
        # 見ていない所の件数。あるだけでは落とさないが、必ず言う
        setup(export='comp.json')
        put('comp.json', {'componentSets': {'Btn/A': {'variants': {'Size=M': {'id': '6:1', 'rows': ['0|M|COMPONENT|1|1|0|0']}}}}})
        fig.units['1:9'][3] += ['1|a|INSTANCE|1|1|0|0|of=Btn/A/M', '1|b|INSTANCE|1|1|0|0|of=Btn/A/M|remote=1', '1|c|INSTANCE|1|1|0|0|of=?',
                                '1|d|INSTANCE|1|1|0|0|of=Btn/AB', '1|e|INSTANCE|1|1|0|0']
        put('frames.json', {'frames': frames(fig.units), '$meta': {}})
        fig.parts, fig.unread = {'6:1': ['component', 'Btn/A/Size=M', '', ['0|M|COMPONENT|1|1|0|0'], ['6:1']]}, 3
        rc, out = full()
        ck(rc == 0 and '読めなかったもの 9 件' in out and '部品の中 4 件' in out and '一致しました（上の「見ていない所」を除く）' in out,
           f'**見ていない所の件数を言わない**（{rc}）{out}')
        put('comp.json', {**read_json(root / 'comp.json'), '$meta': {'同名の部品': {'Btn/A': {'ids': ['6:0', '6:9'], '正': '6:0'}}}})
        ck('部品の中 5 件' in full()[1], '**同名の、正でないほうかもしれない部品を、見たと数えた**')
        # 写しの中では、元の作業ツリーの依頼を、読むだけで使う
        setup()
        made = {}
        for k in ('origin', 'copy', 'other'):
            d = root / k / 'design'
            d.mkdir(parents=True)
            _snapshot.git(root / k, 'init', '-q')
            for n in ('conf.json', 'frames.json', 'scope.json'):
                (d / n).write_bytes((root / n).read_bytes())
            made[k] = state_dir(Case(d / 'conf.json'))

        def at(k, cmd, **env):
            out = io.StringIO()
            was = os.environ.pop(SOURCE_ENV, None)
            os.environ.update(env)
            try:
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                    rc = main([cmd, '--config', str(root / k / 'design/conf.json'), '--transcript', str(root / 'log')])
            finally:
                os.environ.pop(SOURCE_ENV, None)
                if was is not None:
                    os.environ[SOURCE_ENV] = was
            return rc, out.getvalue()

        at('origin', 'start')
        for _ in range(3):
            play(state=made['origin'])
            at('origin', 'next')
        files = {p.name: p.read_bytes() for p in made['origin'].iterdir()}
        here = {SOURCE_ENV: str(root / 'origin')}
        rc, out = at('copy', 'check', **here)
        ck(rc == 0 and '元の作業ツリーの物' in out, f'写しの中で、元の依頼を使えない（{rc}）{out}')
        ck('最後に一致を確かめた' in at('copy', 'status', **here)[1], '写しの中の status が、元の記録を読まない')
        ck(at('copy', 'check')[0] == 2 and at('other', 'check')[0] == 2, '**教わっていないのに、別の作業ツリーの依頼を使った**')
        ck(at('copy', 'next', **here)[0] == 2 and at('copy', 'fetch', **here)[0] == 2, '**写しの中から、元の依頼を進めようとした**')
        old = read_json(root / 'copy/design/frames.json')
        old['frames']['1:9']['rows'] = ['0|古い|FRAME|1|1|0|0']
        (root / 'copy/design/frames.json').write_text(dumps(old), encoding='utf-8')
        rc, out = at('copy', 'check', **here)
        ck(rc == 1 and '次' in out, f'**写しの中の書き出しでなく、元の物と比べた**（{rc}）{out}')
        ck({p.name: p.read_bytes() for p in made['origin'].iterdir()} == files, '**写しの中の検査が、元の作業ツリーの依頼を書き換えた**')
        # 1件も渡していない・途中でやめた・別のファイル・別の道具・コードが違う・失敗・時刻
        said = {'渡していない': '件足りません', 'ハッシュの画面が欠けた': '頼んだ画面が全部は返っていません'}
        for why, kw in (('渡していない', None), ('一覧だけで止めた', {'only': 'inventory'}), ('別のファイル', {'key': 'OTHER'}),
                        ('別の道具（手で作った戻り）', {'tool': 'Bash'}), ('コードを書き換えた', {'code': lambda t: t + '//x'}),
                        ('失敗した', {'error': True}), ('途中で切れた', {'raw': lambda t: t[:len(t) // 2]}),
                        ('依頼より前', {'at': now() - dt.timedelta(minutes=5)}), ('未来', {'at': now() + dt.timedelta(minutes=30)}),
                        ('別の依頼の戻り', {'change': lambda a: {**a, 'nonce': 'x'}}),
                        ('大きすぎた', {'change': lambda a: {**a, 'error': '戻りが大きすぎます'}}),
                        ('一覧が欠けた', {'change': lambda a: {**a, 'items': a['items'][:-1], 'next': a['next'] - 1, 'total': a['next'] - 1} if 'items' in a else a}),
                        ('ハッシュの画面が欠けた', {'change': lambda a: {**a, 'units': a['units'][:1]} if 'units' in a else a}),
                        ('行が空', {'change': lambda a: {**a, 'units': [[u[0], 0, 'x', 'y', 0] for u in a['units']]} if 'units' in a else a})):
            setup()
            if kw is None:
                cli('start')
                rc, out = cli('check')
            else:
                rc, out = full(**kw)
            ck(rc == 2 and said.get(why, '') in out, f'**{why}: 2 でないか、理由が違う**（{rc}）{out}')
        # 古い読み取り
        setup()
        full()
        req = Request.open(root / 'state')
        req.data['created'] = (now() - dt.timedelta(hours=9)).isoformat()
        req.save()
        log = root / 'log' / 'a.jsonl'
        log.write_text(re.sub(r'"timestamp":"[^"]+"', f'"timestamp":"{(now() - dt.timedelta(hours=3)).isoformat()}"', log.read_text(encoding='utf-8')), encoding='utf-8')
        ck(cli('check')[0] == 2, '**3時間前の読み取りを通した**')
        put('conf.json', {'fileKey': 'KEY', 'framesExport': 'frames.json', 'pageScope': 'scope.json', 'directMaxAgeMinutes': 240})
        ck(cli('check')[0] == 0, '上限を 240 分にしたのに、3時間前を使えない')
        put('conf.json', {'fileKey': 'KEY', 'framesExport': 'frames.json', 'pageScope': 'scope.json', 'directMaxAgeMinutes': 99999})
        ck(cli('check')[0] == 2, '上限の上限を超えても通した')
        # 一覧の途中で Figma が動いた
        setup()
        cli('start')
        play()
        fig.units['1:9'][1] = '改名'
        cli('next')
        play()
        rc, out = cli('check')
        ck(rc == 2 and '途中で Figma が動きました' in out, f'**一覧の途中で動いたのに通した**（{rc}）{out}')
        # 一覧の続きを出していない（渡した分は全部そろっている）
        setup()
        cli('start')
        play()
        rc, out = cli('check')
        ck(rc == 2 and '一覧の続きがあります' in out, f'**一覧の途中までで答えた**（{rc}）{out}')
        # 依頼のあとに、写し・ページ・台帳の側が変わった
        for why, f in (('写しの画面が増えた', lambda: put('frames.json', {'frames': {**frames(fig.units), '7:7': frames(fig.units)['1:1']}})),
                       ('写しが空', lambda: put('frames.json', {'frames': {}})), ('写しの行が空', lambda: put('frames.json', {'frames': {'1:1': {'name': 'a', 'rows': []}}})),
                       ('ページが変わった', lambda: put('scope.json', {'allowed': ['Archive']})), ('ページが空', lambda: put('scope.json', {'allowed': []})),
                       ('除外に理由が無い', lambda: put('conf.json', {'fileKey': 'KEY', 'framesExport': 'frames.json', 'pageScope': 'scope.json', 'framesExcluded': {'1:1': ''}}))):
            setup()
            full()
            f()
            rc, out = cli('check')
            ck(rc == 2 and (why != '写しの画面が増えた' or '画面が増えています' in out), f'**{why}のに 2 でないか、理由が違う**（{rc}）{out}')
        # 違い（1）
        def edit(f):
            setup()
            f()
            return full()
        for why, f, word in (('行が変わった', lambda: fig.units['1:1'][3].__setitem__(1, '1|見出し|TEXT|99|20|0|0'), '画面が変わっています'),
                             ('ID だけ変わった', lambda: fig.units['1:1'].__setitem__(4, ['1:1', ['1:2', '1:8']]), '作り直されています'),
                             ('名前が変わった', lambda: fig.units['1:1'].__setitem__(1, '改名'), '画面が変わっています'),
                             ('消えた', lambda: fig.gone.add('1:9'), '消えています'),
                             ('増えた', lambda: fig.units.__setitem__('5:5', ['frame', '新', 'Home', ['0|新'], ['5:5']]), 'Figma にしか無い画面')):
            rc, out = edit(f)
            ck(rc == 1 and word in out, f'**{why}のに 1 でない**（{rc}）{out}')
        setup(framesExcluded={'5:5': '見本の枠'})
        fig.units['5:5'] = ['frame', '枠', 'Home', ['0|枠'], ['5:5']]
        ck(full()[0] == 0, '理由つきで外した枠で落ちた')
        # 部品: 行を持たない書き出しは、見ていないと言って合格にしない
        setup(export='comp.json')
        put('comp.json', {'componentSets': {'Button': {'variants': 3}}})
        rc, out = full()
        ck(rc == 2 and '見ていない' in out, f'**行の無い部品を合格にした**（{rc}）{out}')
        # 消えた節の書き出し
        setup()
        put('scope.json', {'allowed': ['Design'], 'exports': ['old-8-8.json']})
        put('old-8-8.json', {})
        rc, out = full()
        ck(rc == 1 and '8:8' in out, f'**消えた節の書き出しを言わない**（{rc}）{out}')

        # 変わった画面だけを取り直して差し替える
        def refresh():
            cli('fetch')
            for _ in range(4):
                play()
                rc, out = cli('next')
                if rc == 0:
                    break
            return rc, out
        setup()
        fig.units['1:1'][3][1] = '1|見出し|TEXT|99|20|0|0'
        fig.units['5:5'] = ['frame', '新', 'Home', ['0|新'], ['5:5']]
        before = read_json(root / 'frames.json')
        full()
        ck(cli('apply')[0] == 2, '取り直していないのに差し替えようとした')
        rc, out = refresh()
        ck(rc == 0, f'取り直しがそろわない: {rc} {out}')
        ck(cli('apply')[0] == 0 and read_json(root / 'frames.json') == before, '--write が無いのに書いた')
        rc, out = cli('apply', '--write')
        after = read_json(root / 'frames.json')
        ck(rc == 0 and after['frames']['1:9'] == before['frames']['1:9'], f'変わっていない画面を変えた: {out}')
        ck(after['frames']['1:1']['rows'] == fig.units['1:1'][3] and after['frames']['1:1']['board'] == 'そのまま' and '5:5' in after['frames'], '差し替えた中身が違う')
        ck(sorted(x['why'] for x in after['$meta']['読めなかったもの']) == ['残す', '見本', '見本'], '「読めなかったもの」の入れ替えが違う')
        ck(after['digest']['value'] == frame_hash(dumps(after['frames'])) and after['$meta']['directUpdates'][0]['ids'] == ['1:1', '5:5'], 'ハッシュか記録が古いまま')
        ck(cli('check')[0] == 0, '差し替えたのに一致しない')
        # 結んであるのに、変数の一覧に出ない変数（#239）。名指しし、差し替えで書き出しにも残す
        setup()
        rc, out = full()
        ck('変数の一覧に出ない変数' not in out, f'無いのに言った: {out}')
        setup()
        fig.units['1:1'][3][1] = '1|変えた'
        fig.ghosts = [{'id': f'VariableID:1:{k}', 'name': f'消した変数{k}', 'values': {'m': '#ff0000'}, 'from': '1:1'} for k in range(12)]
        rc, out = full()
        ck('変数の一覧に出ない変数 10 件以上' in out and '消した変数3（VariableID:1:3・例 1:1）' in out, f'**一覧に出ない変数を名指ししない**: {out}')
        refresh()
        ck(cli('apply', '--write')[0] == 0 and read_json(root / 'frames.json')['$meta']['一覧に出ない変数'] == fig.ghosts, '書き出しに、一覧に出ない変数を残していない')
        # 行は同じで、中のノードだけ作り直された → 前の行を使い回さず、全部読む
        setup()
        fig.units['1:1'][4] = ['1:1', ['1:2', '1:8']]
        full()
        refresh()
        ck(cli('apply', '--write')[0] == 2, 'ID が違うのに、前の行を使い回した')
        cli('next')
        play()
        ck(cli('apply', '--write')[0] == 0 and cli('check')[0] == 0, '全部の行を読み直しても直らない')
        # 取り直しの途中で動いた
        setup()
        fig.units['1:1'][3][1] = '1|a'
        full()
        fig.units['1:1'][3][1] = '1|b'
        refresh()
        ck(cli('apply', '--write')[0] == 2, '**取り直しの途中で動いたのに書いた**')
        # 消えた画面は、名指ししたときだけ外す
        setup()
        fig.gone.add('1:9')
        full()
        ck(cli('apply', '--write', '--drop', '1:1')[0] == 2, '**残っている画面を外した**')
        ck(cli('apply', '--write', '--drop', '1:9')[0] == 0 and cli('check')[0] == 0, '消えた画面を外せない')
        # 大きい戻りは別のファイルに残る。その会話のフォルダの外は読まない
        setup()
        cli('start')
        play()
        lines = log.read_text(encoding='utf-8').splitlines()
        for where, want in ((root / 'log' / 'a' / 'tool-results', 0), (root / 'elsewhere' / 'tool-results', 2)):
            where.mkdir(parents=True, exist_ok=True)
            new = []
            for ln in lines:
                d = json.loads(ln)
                b = d['message']['content'][0]
                if b['type'] == 'tool_result':
                    (where / f'{b["tool_use_id"]}.txt').write_text(b['content'][0]['text'], encoding='utf-8')
                    b['content'] = f'<persisted-output>\nOutput too large (53KB). Full output saved to: {(where / (b["tool_use_id"] + ".txt")).resolve()}\n\nPreview'
                new.append(dumps(d))
            log.write_text('\n'.join(new) + '\n', encoding='utf-8')
            cli('next')
            req = Request.open(root / 'state')
            ck(('data' in collect(req, [root / 'log'])[0].get(1, {})) == (want == 0), f'分けて残された戻りの読み方が違う（{want}）')
    ck(strip_js("/* a\n b */\n  // c\n  const x = 'u // v';\n") == "const x = 'u // v';", '注釈の落とし方が違う')
    ck(main([]) == 2, '引数が無いのに 2 でない')
    for b in bad:
        print('NG:', b, file=sys.stderr)
    print('self-test:', 'OK' if not bad else f'NG {len(bad)} 件')
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
