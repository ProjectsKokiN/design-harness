#!/usr/bin/env python3
"""Figma が書き出しより新しくなっていないかを見る（鮮度の検査・テンプレート）。

【テンプレートについて】FlashEnglish の実運用版のコピー（2026-08-28 回収）。
**コピーしないこと。**案件ごとの3定数は `--config <案件>/design/figma-freshness.json`
で外から渡す（`load_config`）。以前は「コピーが要る唯一の道具」と書いてあったが、
**コピーは本体の修正が案件へ届かない**。PlantTalk では、案件側にコピーが無いのに
verify.sh が `design/figma_freshness.py` を呼んでおり、しかも呼ばれる前に
FIGMA_TOKEN 不在で止まっていたため、**存在しないパスであることが2週間分からなかった**
（2026-09-19）。
本番リリースの合格条件4（鮮度）はこれで測る（references/production-gate.md）。
figma-fullexport.md が「Figma を触る作業の前に必ず回す」と書いていながら、
テンプレが無く新規案件に配られていなかった（2026-08-28 の監査での是正）。

**「Figma が変わった」をユーザーに言われて初めて気づく状態をやめるため**
（2026-08-21）。ボトムナビの色3件は、Figma で直された後もこちらは古い値の
まま生成していて、指摘されるまで分かりませんでした。

    source ~/.claude/.env            # FIGMA_TOKEN を読む
    python3 design/harness/tools/figma_freshness.py --config design/figma-freshness.json  # 変わったセットを名指しする
    python3 design/harness/tools/figma_freshness.py --config design/figma-freshness.json --update  # 書き出しを取り直した後にハッシュを更新
    python3 design/harness/tools/figma_freshness.py --config design/figma-freshness.json --direct  # 鍵を使わない案件（tools/figma_direct.py の読み取りで確かめる・#205）

## 仕組み

書き出し（`../design-systems/414/figma/components.json`）は Plugin API で
作りますが、**この検査は REST API だけで完結させます**。プラグインと REST の
値の差でぬか喜び・空振りを起こさないため、比べるのは
「REST で読んだハッシュ」対「REST で読んで保存したハッシュ」です。

ハッシュに入れる項目（[DIGEST_FIELDS]）は**色と余白と並び**に絞ります。
座標のような、Figma で並べ替えるだけで動く値は入れません。

## 3つの面を見ます

| 面 | 設定 | 無いときの表示 |
|---|---|---|
| 部品（component set / 単体 component） | `EXPORT`（必須） | — |
| スタイル | `stylesExport` + `descsExport` | 「**見ていません**」 |
| **画面（ページ直下の FRAME）** | `framesExport` | 「**見ていません**」 |

画面は 2026-09-04 に足しました（#25）。**それまで部品とスタイルしか見ておらず、
画面側の Figma の変更をこちらから知る手段が1つもありませんでした。**
aub-familywalk の実測（2026-09-02〜03）で、ユーザーが直した4件は全部
「修正しました」と口で言ってもらえたから助かっただけでした。

条件4 は「部品の仕様が動いたら気づく」ために作りました。画面は当初、変更の頻度が
低いと想定していました。**実際は逆で、部品は安定し、画面はフィードバックのたびに
動きます。**

画面は**1枚ごとにハッシュ**を持ちます。「どこかが変わった」では取り直す気になりませんが、
「ALBUM_ScrapBoard が変わった」なら、その画面の実装を見直す動機になります。

## 画面が動いたら、何が変わったかを名指しします（2026-09-28）

画面の名前には**ノード ID を添えます**（同じ名前の画面が並ぶため）。`--update` のときに
Figma の版を `$meta.restVersion` に記録し、画面が動いたらその版の画面を読み比べて、
**変わったノードの ID と性質**（`wh=28x36 → wh=23x36` など）を出します。

PlantTalk の実測: 書き出しは 1 行も違わないのにハッシュだけが変わり、人が版の履歴を
読み比べて、部品の中の記号の幅だけと分かりました（書き出しは部品の中まで降りません）。
記録した版で作り直したハッシュが記録と合わないときは、差分を出しません。
版を記録していない書き出しは、次の `--update` から効きます。
"""

import hashlib
import contextlib
import io
import json
import re
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _utf8  # noqa: F401  出力の文字コードで死なない（tools/_utf8.py）
import _figma_typings
from figma_names import original_name
import figma_http  # 鍵を付ける通信は、ここだけが行う（#221）

ROOT = Path(__file__).resolve().parent.parent
#: 設定と案件の根（--config を読むと差し替わる）。**関係の判定に使う**
CONFIG: dict = {}
#: Variables の書き出し（id つき）。設定の variablesExport（2026-11-03）
VARIABLES_EXPORT = None
PROJECT_ROOT = ROOT

# ---- 案件ごとに埋める（3つだけ）--------------------------------------------
#: 全量書き出しの components.json。レジストリ参照の案件はレジストリ側を指す
EXPORT = ROOT / '{{書き出しのパス。例: ../design-systems/<名前>/figma/components.json}}'
FILE_KEY = '{{Figma の fileKey}}'
#: 参照しないページ（書き出しと同じ。同名の component set を拾わないため）。
#: **PAGE_SCOPE があればそちらが優先。** 除外方式は残しているが弱い（下記）
#: 1 回の通信の上限（秒）。**上限が無いと、詰まった日に関門が帰ってこない**
NET_TIMEOUT = int(os.environ.get('HARNESS_NET_TIMEOUT', '30'))

SKIP_PAGES = ['{{下書きページ名}}', '{{AI出力ページ名}}']

#: 参照してよいページの宣言（`design/figma/page-scope.json` の `allowed`）。
#: **許可リスト方式**。2026-09-02 に aub-familywalk から回収した。
#:
#: 除外方式（SKIP_PAGES）だと **Figma に新しいページが増えたとき黙って対象に入る**。
#: しかも書き出し器は許可リスト方式なので、**器と鮮度検査が別のページを見る**状態に
#: なる（2026-09-02 に FlashEnglish で実際に起きた: 器は
#: ⚙️_Styles&Components だけ、鮮度は Sandbox / AI Output 以外の全ページ）。
#:
#: 案件の入口（シム）で `PAGE_SCOPE = Path(...)` を差し込む。無ければ
#: SKIP_PAGES に落ちるが、**弱い方式であることを毎回表示する。**
PAGE_SCOPE = None

#: スタイルの鮮度を見るための書き出し（2026-09-02 に aub から回収）。
#: 両方そろっているときだけスタイルを見る。無ければ component set だけを見て、
#: **見ていないことを表示する**（黙って飛ばさない）。
STYLES_EXPORT = None
DESCS_EXPORT = None
#: 画面のノード木の書き出し（`figma/frames.json`）。無ければ画面は見ない
FRAMES_EXPORT = None
# ---------------------------------------------------------------------------

#: ハッシュに入れる項目。**並べ替えで動く値（座標）は入れない。**
DIGEST_FIELDS = [
    'itemSpacing', 'paddingTop', 'paddingRight', 'paddingBottom', 'paddingLeft',
    'layoutMode', 'primaryAxisAlignItems', 'counterAxisAlignItems',
    'layoutSizingHorizontal', 'layoutSizingVertical',
    'textAlignHorizontal', 'textAlignVertical', 'layoutGrow', 'layoutAlign',
    'strokeWeight', 'strokeTopWeight', 'strokeRightWeight', 'strokeBottomWeight',
    'strokeLeftWeight', 'strokeAlign', 'isMask', 'layoutPositioning',
    'clipsContent', 'numberOfFixedChildren',
]


def get(url: str) -> dict:
    # **ここで見る。**FILE_KEY は URL を組むときにしか使わないので、
    # 通信しない経路（self-test は get を差し替える）では不足していてよい
    require_configured('FILE_KEY')
    token = os.environ.get('FIGMA_TOKEN')
    if not token:
        print('FIGMA_TOKEN がありません。`source ~/.claude/.env` を先に実行してください。\n'
              '  入ったかどうかは `--has-token` で確かめます。\n'
              '  **値を出力しないでください**（シェルで確かめようとして、'
              'トークンがセッションの記録に残った事故があります・2026-09-03）。\n'
              '  鍵を使わない案件は、figma_direct.py start で直接読み取り、--direct で確かめます（#205）。',
              file=sys.stderr)
        raise SystemExit(2)
    # **待ち時間の上限を必ず付ける。**（2026-09-20）
    # 付けていなかったため、通信が詰まった日に **`verify.sh` が止まったまま
    # 帰ってきませんでした**。押す前の関門がここに居るので、**押せなくなります。**
    # 落ちるのは構いません（2 で「確かめられなかった」と言えます）が、
    # **返ってこないのは関門として最悪**です。誰も何も判断できません。
    #
    # **通信は `figma_http.fetch_json()` だけが行います**（2026-12-23・#221）。
    # 転送の拒否・先の確認（https・api.figma.com・読み取りだけ）・鍵の値の検査はそこに入っています。
    # 失敗の文は部品が作ります。**元の例外の文は出しません**（鍵の値が入ることがあります）。
    try:
        return figma_http.fetch_json(url, token, NET_TIMEOUT)
    except figma_http.FigmaHttpError as e:
        if e.kind in ('timeout', 'network'):
            print(f'Figma に繋がりません: {e}', file=sys.stderr)
            print('  **鮮度を確かめられませんでした。**回線が戻ってから回し直してください。',
                  file=sys.stderr)
        elif e.status is not None and 500 <= e.status <= 599:     # 大きすぎる頼み方でも返ることがある。原因を言い切らない（#258）
            print(f'Figma を読めませんでした: {e}', file=sys.stderr)
            print('  **鮮度を確かめられませんでした。**Figma の側の障害かもしれません。時間を置いて回し直してください。'
                  '何度も同じなら、読む範囲（FILE_KEY・ページの宣言）が大きすぎないかを見てください。', file=sys.stderr)
        elif e.later:   # 途中で切れた応答・回数の制限（429）
            print(f'Figma を読めませんでした: {e}', file=sys.stderr)
            print('  **鮮度を確かめられませんでした。**設定の間違いではありません。時間を置いて回し直してください。',
                  file=sys.stderr)
        else:
            print(f'Figma を読めませんでした: {e}', file=sys.stderr)
            print('  **鮮度を確かめられませんでした。**回線の問題ではありません。上の理由を直してください。',
                  file=sys.stderr)
        raise SystemExit(2)


def node_digest(n: dict, names: dict | None = None) -> str:
    """1ノードぶんのハッシュのもと。子は名前と型とハッシュの並びだけ見る。

    **id ではなく名前でハッシュを作ります**（2026-08-22 の監査での是正）。
    それまで色は変数の id、スタイルはスタイルの id でハッシュにしていたため、
    **改名だけが起きたときに動きませんでした**（書き出しは名前を保存するので、
    書き出しの中身は間違いになるのに検査は黙って通る）。
    実際にレジストリの履歴に「エフェクトの改名を取り込む」があります。

    [names] は `id → 名前` の対応。スタイル名は REST の応答に入っています。
    変数名は `design/figma-raw/_varmap.json`（プラグインで取った対応表）から
    引きます。**対応表に無い id は id のままハッシュに入れます**（新しい変数が
    増えたときはハッシュが動くので、それで気づけます）。

    **作り方を変えると、全案件の記録が一斉に食い違います。**self-test に
    値を固定した例を置いてあります（2026-09-28）。
    """
    parts = node_parts(n, names)
    for c in (n.get('children') or []):
        parts.append(node_digest(c, names))
    return hashlib.sha256('|'.join(map(str, parts)).encode()).hexdigest()[:12]


def node_parts(n: dict, names: dict | None = None) -> list:
    """1ノードぶんの、**子を除いた**ハッシュのもと（名前・型・余白と並び・色・スタイル・大きさ）。

    `node_digest` はこれに子のハッシュを並べてハッシュにします。画面が動いたとき、
    記録した版と今とでこれをノードごとに比べると、**どのノードの何が変わったか**を
    名指しできます（`explain_frames`・2026-09-28）。比べるものとハッシュにするものを
    **同じ関数から作る**ので、ハッシュは動いたのに差分が出ない、ということが起きません。
    """
    names = names or {}
    parts = [n.get('name', ''), n['type']]
    for k in DIGEST_FIELDS:
        v = n.get(k, (n.get('style') or {}).get(k))
        if v is not None:
            parts.append(f'{k}={v}')
    for key in ('fills', 'strokes'):
        for pnt in (n.get(key) or []):
            bv = (pnt.get('boundVariables') or {}).get('color') or {}
            vid = bv.get('id')
            ref = names.get(vid, vid) if vid else pnt.get('color')
            parts.append(f'{key}={ref}')
    for k, sid in (n.get('styles') or {}).items():
        parts.append(f'style:{k}={names.get(sid, sid)}')
    box = n.get('absoluteBoundingBox') or {}
    if 'width' in box:
        parts.append(f'wh={round(box["width"])}x{round(box["height"])}')
    return parts


def pages_of(doc) -> tuple[list, str]:
    """参照するページと、その選び方の説明を返す。

    **許可リスト方式が本命。** PAGE_SCOPE があればそれを使う。
    無ければ SKIP_PAGES に落ちるが、弱い方式であることを毎回言う。
    """
    if PAGE_SCOPE is not None and Path(PAGE_SCOPE).exists():
        allow = json.loads(Path(PAGE_SCOPE).read_text(encoding='utf-8'))['allowed']
        pages = [p for p in doc['children'] if p['name'] in allow]
        if not pages:
            print(f'許可されたページが1枚も見つかりません: {allow}\n'
                  f'  Figma のページ: {[p["name"] for p in doc["children"]]}\n'
                  f'  **空のまま進めると「Figma が空」に見えます。**', file=sys.stderr)
            raise SystemExit(2)
        return pages, f'許可リスト {allow}'
    pages = [p for p in doc['children'] if p['name'] not in SKIP_PAGES]
    return pages, (f'除外リスト {SKIP_PAGES}（**弱い方式**。Figma に新しいページが'
                   f'増えたとき黙って対象に入る。page-scope.json を作って'
                   f'PAGE_SCOPE を差し込むと許可リストになる）')


def names_of(data: dict) -> dict:
    """**id → 名前の対応表。** スタイル名は REST の応答に入っている。

    変数名はプラグインで取った対応表（_varmap.json）から引く。部品・画面・
    記録した版の読み比べ（`explain_frames`）が**同じ作り方で**引くための入口。
    """
    names: dict[str, str] = {}
    # **案件の根から探す**（2026-09-28・FlashEnglish で判明）。`ROOT` は道具の置き場の
    # 1 つ上で、ハーネスを submodule で使うと `design/harness` を指す。そこには対応表が
    # 無いので、**色の変数が名前でなく ID のままハッシュに入り、同じ Figma なのに
    # 28 セットすべてが「変わった」と出た**。案件の中に写しを置いていた頃（`ROOT` が
    # 案件の根だった頃）の書き方が残っていた。`PROJECT_ROOT` は `--config` の置き場から
    # 決まり、設定を渡さなければ `ROOT` と同じ（案件の中の写しはそのまま動く）
    varmap = PROJECT_ROOT / 'design' / 'figma-raw' / '_varmap.json'
    if varmap.exists():
        names.update(json.loads(varmap.read_text(encoding='utf-8'))['map'])
    # **Variables の書き出し（export_variables.js・id つき）からも引く**（2026-11-03・FlashEnglish の依頼）。
    # 設定の variablesExport で渡す。_varmap.json はプラグインで別に取った写しで、古い書き出しを消すと一緒に消え、
    # 全部品が「変わった」と出た。id を持つ書き出しがあれば、写しは要らない
    if VARIABLES_EXPORT and Path(VARIABLES_EXPORT).exists():
        def walk_v(o):
            if isinstance(o, dict):
                if isinstance(o.get('id'), str) and isinstance(o.get('name'), str) and o['id'].startswith('VariableID:'):
                    names[o['id']] = o['name']
                for v in o.values():
                    walk_v(v)
            elif isinstance(o, list):
                for v in o:
                    walk_v(v)
        walk_v(json.loads(Path(VARIABLES_EXPORT).read_text(encoding='utf-8')))
    for entry in (data.get('nodes') or {}).values():
        for sid, meta in ((entry or {}).get('styles') or {}).items():
            if isinstance(meta, dict) and meta.get('name'):
                names[sid] = meta['name']
    return names


def read_sets(declared: dict | None = None) -> dict:
    """参照するページの component set を name → ハッシュ で返す。

    **同じ名前の部品は、書き出し器と同じ決まりで分ける**（#239・2026-12-24）。declared は書き出しの
    `$meta.同名の部品`（どれが正かの宣言が入る）。正の物は元の名前、宣言の無い物は `名前#ID`。
    それまでは同名があると全体が止まり、ほかの部品の変化まで1つも確かめられなかった。
    """
    doc = get(f'https://api.figma.com/v1/files/{FILE_KEY}?depth=1')['document']
    pages, how = pages_of(doc)
    print(f'ページの選び方: {how}')
    ids = ','.join(p['id'] for p in pages)
    data = get(f'https://api.figma.com/v1/files/{FILE_KEY}/nodes?ids={ids}')
    hits: dict[str, dict] = {}

    def walk(n, names, in_set=False):
        # 単体の COMPONENT も読む（planttalk 2026-08-28: COMPONENT_SET しか
        # 読まなかったため、Header / Footer など「全画面に出るのに単体」の部品が
        # 鮮度の対象外だった。414 に単体が0件だったため露出していなかった）。
        # COMPONENT_SET の子（バリアント）は親のハッシュに含まれるので数えない。
        if n['type'] == 'COMPONENT_SET' or (n['type'] == 'COMPONENT' and not in_set):
            same = hits.setdefault(n['name'], {})
            same[n.get('id') or f'ID なし {len(same) + 1}'] = node_digest(n, names)
            if n['type'] == 'COMPONENT_SET':
                return
            in_set = True   # COMPONENT の中に COMPONENT は無いが、念のため
        for c in (n.get('children') or []):
            walk(c, names, in_set or n['type'] == 'COMPONENT_SET')

    names = names_of(data)
    for nid, entry in data['nodes'].items():
        walk(entry['document'], names)
    found: dict[str, str] = {}
    for name, by_id in hits.items():
        right = ((declared or {}).get(name) or {}).get('正')
        if right and right not in by_id:
            print(f'**正と宣言した部品 {name}（{right}）が Figma にありません。**同じ名前で残っている {"・".join(sorted(by_id))} は、別の部品と見なします', file=sys.stderr)
            found.update({f'{name}#{i}': d for i, d in by_id.items()})
        elif len(by_id) == 1:
            found[name] = next(iter(by_id.values()))
        elif right in by_id:
            found[name] = by_id[right]
            print(f'同じ名前の部品: {name} は、正と宣言した {right} だけを見ます（ほか {"・".join(sorted(set(by_id) - {right}))}）')
        else:
            print(f'**同じ名前の部品が {len(by_id)} つあります: {name}（{"・".join(sorted(by_id))}）。**'
                  'どれが正かは、書き出し器の CANONICAL（REST は --canonical）で宣言してください', file=sys.stderr)
            found.update({f'{name}#{i}': d for i, d in by_id.items()})
    return found


#: 書き出しのファイル名に入ったノード ID（`screens-84-9595.json` → `84:9595`）
EXPORT_NAME_ID_RX = re.compile(r'[-_](\d+)-(\d+)\.json$')


def export_sources(path: Path, doc) -> list | None:
    """書き出しの出どころのノード ID。**宣言が先、無ければファイル名から導く。**

    宣言は `$meta.sourceNodes`（ノード ID の配列）。ファイル名は
    `screens-84-9595.json` の形（Figma の URL の node-id と同じ `-` 区切り）。
    どちらも無ければ None（**確かめられない**）。
    """
    meta = doc.get('$meta') if isinstance(doc, dict) else None
    declared = meta.get('sourceNodes') if isinstance(meta, dict) else None
    if isinstance(declared, list) and declared:
        return [str(x) for x in declared]
    m = EXPORT_NAME_ID_RX.search(path.name)
    return [f'{m.group(1)}:{m.group(2)}'] if m else None


def check_exports() -> dict | None:
    """`page-scope.json` の `exports` の各書き出しの出どころが、いまの Figma に在るか（#146）。

    `exports` は「照合に使ってよい書き出し」の一覧。**消えた節の書き出しが載っていると、
    古い写しが正として読まれる。**それまでどの検査もこれを見ていなかった
    （2026-09-25、PlantTalk で `screens-84-9595.json` が消えた節 84:9595 のまま載っていた）。

    返す値: gone（出どころが消えた）/ missing（載っているのにファイルが無い）/
    unknown（出どころを持たないので確かめられない）/ checked（確かめた数）。
    page-scope.json か exports が無ければ None。
    """
    if PAGE_SCOPE is None or not Path(PAGE_SCOPE).exists():
        return None
    scope = json.loads(Path(PAGE_SCOPE).read_text(encoding='utf-8'))
    exports = scope.get('exports')
    if not isinstance(exports, list) or not exports:
        return None
    base = Path(PAGE_SCOPE).parent
    want, missing, unknown = {}, [], []
    for rel in exports:
        f = base / rel
        if not f.exists():
            missing.append(rel)
            continue
        try:
            doc = json.loads(f.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            unknown.append(rel)
            continue
        ids = export_sources(f, doc)
        if ids is None:
            unknown.append(rel)
        else:
            want[rel] = ids
    gone = []
    if want:
        ids = ','.join(sorted({i for v in want.values() for i in v}))
        nodes = get(f'https://api.figma.com/v1/files/{FILE_KEY}/nodes?ids={ids}&depth=1'
                    ).get('nodes') or {}
        for rel, v in want.items():
            # **消えたノードは null で返る**（2026-09-25 に 84:9595 で実測）
            dead = [i for i in v if not nodes.get(i)]
            if dead:
                gone.append(f'{rel}（出どころ {", ".join(dead)} が Figma にありません）')
    return {'gone': gone, 'missing': missing, 'unknown': unknown, 'checked': len(want)}


#: 画面の ID → 表示名（SECTION 名/画面名）。read_frames が埋める（#143）
FRAME_NAMES: dict = {}
#: 画面の ID → いま読んだノード木。画面が動いたとき、記録した版と読み比べる（2026-09-28）
FRAME_NODES: dict = {}
#: いま読んだ応答の Figma の版（version）と、ハッシュに使った id → 名前 の対応
FRAME_SOURCE: dict = {}
ID_RX = re.compile(r'^\d+:\d+$')


def frames_export_problem() -> str | None:
    """framesExport を設定しているのに**画面の書き出しとして読めない**ときの理由（2026-09-28）。

    FlashEnglish の実測: framesExport に 414 の `frames.json` を渡していたが、あれは画面の
    書き出しではなく `surfaces`（3 つの面の色）の記録だった。名前が frames.json なので
    読み違えやすい。そのまま `--update` すると、**別の記録に画面のハッシュを書き込む。**
    画面の書き出しは `frames`（画面の ID → 行）を持つ（書き出し器 exporters/export_frames.js）。
    `frames` が無くても、画面のハッシュをもう記録してある（`$meta.restDigests`）ものは読む。
    設定していなければ None（見ていないことは呼び手が言う）。
    """
    if not FRAMES_EXPORT:
        return None
    path = Path(FRAMES_EXPORT)
    if not path.exists():
        return f'framesExport（{path.name}）がありません'
    try:
        doc = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return f'framesExport（{path.name}）を JSON として読めません'
    recorded = isinstance(doc, dict) and isinstance((doc.get('$meta') or {}).get('restDigests'), dict)
    if not isinstance(doc, dict) or not (isinstance(doc.get('frames'), (dict, list)) or recorded):
        top = [str(k) for k in doc if not str(k).startswith('$')] if isinstance(doc, dict) else []
        return (f'framesExport（{path.name}）は画面の書き出しに見えません'
                f'（`frames` がありません。中にあるのは: {", ".join(top) or "なし"}）')
    return None


def read_frames() -> dict | None:
    """参照するページの**画面**（トップレベルの FRAME）を 名前 → ハッシュ で返す。

    2026-09-04 新設（#25）。**それまで鮮度は部品とスタイルしか見ていなかった。**

    aub-familywalk の実測（2026-09-02〜03）: ユーザーが Figma で画面を直した
    4件（アルバムの行がフィル・カメラの正方形がフィル・シャッター 120・
    開始と終了の黒丸）を、**こちらから知る手段が1つも無かった**。
    毎回「修正しました」と口で言ってもらえたから助かっただけで、
    **言い忘れれば黙って古い値で実装し続ける。**

    条件4 は「部品の仕様が動いたら気づく」ために作った。画面は当初
    変更の頻度が低いと想定していたが、**実際は逆で、部品は安定し、
    画面はフィードバックのたびに動く。**

    画面ごとのハッシュにする。「どこかが変わった」では取り直す気にならないが、
    「ALBUM_ScrapBoard が変わった」なら、その画面の実装を見直す動機になる。

    FRAMES_EXPORT が無ければ None（見ない）。
    """
    if not (FRAMES_EXPORT and Path(FRAMES_EXPORT).exists()) or frames_export_problem():
        return None
    doc = get(f'https://api.figma.com/v1/files/{FILE_KEY}?depth=1')['document']
    pages, _ = pages_of(doc)
    ids = ','.join(p['id'] for p in pages)
    data = get(f'https://api.figma.com/v1/files/{FILE_KEY}/nodes?ids={ids}')
    names = names_of(data)
    found: dict[str, str] = {}
    FRAME_NAMES.clear()
    FRAME_NODES.clear()
    FRAME_SOURCE.clear()
    FRAME_SOURCE.update(version=data.get('version'), names=names)

    def walk(children, section=None):
        # **画面は FRAME。SECTION の中へは降りる**（design-harness #143・2026-09-25）。
        #
        # それまで**ページ直下の FRAME だけ**を数えていた。PlantTalk の `🎨_Designs` は
        # 画面が全部 SECTION の中にあるので 1 枚も数えられず、
        # 「画面の鮮度: 9 枚が一致」の 9 枚は `⚙️_Styles` の見本帳の枠だった。
        # **書き出しは 36 画面を持っているのに、1 枚も見ずに「一致」と言っていた。**
        #
        # 部品（COMPONENT / COMPONENT_SET）は今までどおり数えない（部品側の段が見る）。
        # FRAME や GROUP の中へは降りない（画面の中の枠を画面と数えないため）。
        for c in children or []:
            if c['type'] == 'FRAME':
                found[c['id']] = node_digest(c, names)
                FRAME_NAMES[c['id']] = f"{section}/{c['name']}" if section else c['name']
                FRAME_NODES[c['id']] = c
            elif c['type'] == 'SECTION':
                walk(c.get('children'), c['name'])

    for nid, entry in data['nodes'].items():
        walk(entry['document'].get('children'))
    # **キーはノード ID**（#143）。名前は重なる——PlantTalk では `Top` `FlowerDetail`
    # `PictureSelect` が複数の SECTION にある。名前をキーにすると**同名の画面が
    # 黙って上書きされ、見ていない画面が出る**。書き出し（frames.json）も ID で持つ
    return found


def export_frame_ids(doc: dict) -> dict:
    """書き出しが持つ画面の ID → 表示名。ID で持っていない書き出しなら空。"""
    fr = doc.get('frames') or {}
    if not isinstance(fr, dict):
        return {}
    out = {}
    for k, v in fr.items():
        if ID_RX.match(str(k)):
            name = v.get('name') if isinstance(v, dict) else None
            sec = v.get('section') if isinstance(v, dict) else None
            out[k] = f"{sec}/{name}" if sec and name else (name or k)
    return out


def unseen_frames(now: dict, doc: dict) -> list[str]:
    """**書き出しにあるのに、この検査が見ていない画面**（#143）。

    分母（書き出しの画面数）と、道具が見た数を突き合わせる。これが無いと、
    Figma の置き方が変わるたび（SECTION・GROUP・別のページ）に、
    **見ていないのに「一致」と言う**。
    """
    exp = export_frame_ids(doc)
    return [f"{exp[k]}（{k}）" for k in sorted(exp) if k not in now]


def compare_frames(now: dict) -> tuple[list, dict]:
    """保存してある画面ごとのハッシュと比べ、動いた画面を名指しする。"""
    doc = json.loads(Path(FRAMES_EXPORT).read_text(encoding='utf-8'))
    saved = (doc.get('$meta', {}).get('restDigests') or {})
    if not saved:
        return ['画面のハッシュがまだ記録されていません（--update で記録します）'], doc
    if not any(ID_RX.match(str(k)) for k in saved):
        # **記録が名前の形（2026-09-25 より前）。**比べると全部が「増えた・消えた」に
        # 見えて、どれが本当に動いたか読めない。取り直しを求める
        return ['画面のハッシュが古い形（名前で記録）です。**画面の ID で記録し直してください**'
                '（--update）。名前は SECTION をまたいで重なるので、名前では比べません'], doc
    def label(k):
        # **ID も出す**（PlantTalk の依頼・2026-09-28）。同じ SECTION に同じ名前の画面が
        # 並ぶと（FlowerDetail/FlowerDetail が 6 枚）、名前だけではどれが動いたか読めない
        name = FRAME_NAMES.get(k) or export_frame_ids(doc).get(k)
        return f'{name}（{k}）' if name and name != k else k
    msgs = []
    for k in sorted(set(now) - set(saved)):
        msgs.append(f'Figma にしか無い画面: {label(k)}')
    for k in sorted(set(saved) - set(now)):
        msgs.append(f'書き出しにしか無い画面: {label(k)}'
                    f'（消えた可能性。**推測で直さず確認する**）')
    moved = [k for k in sorted(set(saved) & set(now)) if saved[k] != now[k]]
    details = explain_frames(moved, doc) if moved else {}
    for k in moved:
        msgs.append(f'**画面が変わっています: {label(k)}**'
                    f' → この画面の書き出しを取り直して、実装を見直す'
                    + ''.join(f'\n      {line}' for line in details.get(k, [])))
    return msgs, doc


def read_version(ids: list, ver: str) -> dict | None:
    """記録した版の画面を読む。読めなければ None（理由は呼び手が書く）。

    `get` は読めないと「鮮度を確かめられませんでした」と言って 2 で止まりますが、
    ここは**確かめ終わった後の説明**です。説明が読めないだけで、
    確かめ終わった「画面が変わっています」（1）を 2 に薄めません。
    """
    url = (f'https://api.figma.com/v1/files/{FILE_KEY}/nodes'
           f'?ids={",".join(ids)}&version={ver}')
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            return get(url)
    except SystemExit:
        return None


def explain_frames(keys: list, doc: dict) -> dict:
    """動いた画面ごとに、**どのノードの何が変わったか**を行の並びで返す（2026-09-28）。

    PlantTalk の実測（2026-09-28）: FlowerDetail の 2 画面でハッシュだけが変わり、
    プラグインの書き出しは 1 行も違わなかった。Figma の版の履歴を人の手で読み比べて
    やっと、**部品の中の記号の幅（28 → 23）だけ**が変わったと分かった。
    書き出しは部品の中まで降りないので、部品の中で自動で決まる幅は書き出しに出ない。
    「画面が変わっています」だけでは、何を見直せばよいか決められない。

    `--update` のときに Figma の版（`$meta.restVersion`）を記録しておき、
    食い違ったらその版の画面を読む。**同じ作り方でハッシュを作り直し、記録と
    一致したときだけ**ノードごとに比べる。一致しなければ、その版は記録した時点の
    画面ではないので差分を出さない（推測で名指ししない）。
    """
    meta = doc.get('$meta') or {}
    saved = meta.get('restDigests') or {}
    ver = meta.get('restVersion')
    if not ver:
        why = ('何が変わったかは出せません: 記録に Figma の版（restVersion）がありません。'
               '--update で記録し直すと、次から変わったノードを名指しします')
        return {k: [why] for k in keys}
    old = read_version(keys, ver)
    if old is None:
        why = (f'何が変わったかは出せません: 記録した版（{ver}）を Figma から読めませんでした'
               '（版の履歴の保存期間を過ぎたか、回線の問題）')
        return {k: [why] for k in keys}
    old_names = names_of(old)
    out = {}
    for k in keys:
        root = ((old.get('nodes') or {}).get(k) or {}).get('document')
        if not root:
            out[k] = [f'何が変わったかは出せません: 記録した版（{ver}）にこの画面がありません']
        elif k not in FRAME_NODES:
            out[k] = ['何が変わったかは出せません: いまの画面のノード木を読めていません']
        elif node_digest(root, old_names) != saved.get(k):
            out[k] = [f'何が変わったかは出せません: 記録した版（{ver}）で作り直したハッシュが'
                      '記録と合いません（その版は記録した時点の画面ではありません）']
        else:
            out[k] = (diff_nodes(root, FRAME_NODES[k], old_names, FRAME_SOURCE.get('names'))
                      or ['何が変わったかを名指しできませんでした（道具の不具合です。報告してください）'])
    return out


def diff_nodes(old: dict, new: dict, old_names: dict, new_names: dict,
               limit: int = 8) -> list[str]:
    """2 つのノード木をノード ID で突き合わせ、変わったノードと性質を行にする。

    比べるのは `node_parts`（ハッシュにするものと同じ）と、子の並び。
    """
    def flat(root, names):
        out = {}

        def walk(n, path):
            out[n['id']] = (path or n.get('name', ''), node_parts(n, names),
                            [c['id'] for c in (n.get('children') or [])])
            for c in (n.get('children') or []):
                walk(c, f"{path}/{c.get('name', '')}" if path else c.get('name', ''))
        walk(root, '')
        return out

    def shown(parts):
        return [f'name={parts[0]}', f'type={parts[1]}'] + [str(p) for p in parts[2:]]

    def minus(xs, ys):
        rest, out = list(ys), []
        for x in xs:
            if x in rest:
                rest.remove(x)
            else:
                out.append(x)
        return out

    def where(path, k):
        path = path if len(path) <= 70 else '…' + path[-69:]
        return f'{path}（{k}）'

    a, b = flat(old, old_names), flat(new, new_names)
    lines = [f'足されたノード: {where(b[k][0], k)}' for k in b if k not in a]
    lines += [f'消えたノード: {where(a[k][0], k)}' for k in a if k not in b]
    for k in b:
        if k not in a:
            continue
        before, after = shown(a[k][1]), shown(b[k][1])
        if before != after:
            gone, came = minus(before, after), minus(after, before)
            if gone or came:
                lines.append(f'{where(b[k][0], k)}: {"、".join(gone) or "（なし）"}'
                             f' → {"、".join(came) or "（なし）"}')
            else:
                lines.append(f'{where(b[k][0], k)}: 性質の並び順が変わりました（塗りの重なり順など）')
        elif [c for c in a[k][2] if c in b] != [c for c in b[k][2] if c in a]:
            lines.append(f'{where(b[k][0], k)}: 子の並び順が変わりました')
    if len(lines) > limit:
        lines = lines[:limit] + [f'ほか {len(lines) - limit} 件']
    return lines


def read_styles() -> dict | None:
    """**そのページで使われている**スタイルを 名前 → (種類, 説明) で返す。

    2026-09-02 に aub-familywalk から回収した。

    REST の nodes 応答に入るのは「実際に当たっているスタイル」だけで、
    ファイルにある全量ではない（aub の実測: 42 件のうち 18 件）。
    **値も読めない。** それでも名前と説明のずれは拾える。
    全量と値は Plugin API 側（書き出し器）で見る。

    STYLES_EXPORT / DESCS_EXPORT がそろっていなければ None（見ない）。
    """
    if not (STYLES_EXPORT and DESCS_EXPORT
            and Path(STYLES_EXPORT).exists() and Path(DESCS_EXPORT).exists()):
        return None
    doc = get(f'https://api.figma.com/v1/files/{FILE_KEY}?depth=1')['document']
    pages, _ = pages_of(doc)
    ids = ','.join(p['id'] for p in pages)
    data = get(f'https://api.figma.com/v1/files/{FILE_KEY}/nodes?ids={ids}')
    out = {}
    for _, entry in data['nodes'].items():
        for _sid, meta in (entry.get('styles') or {}).items():
            if isinstance(meta, dict) and meta.get('name'):
                out[meta['name']] = (meta.get('styleType'),
                                     (meta.get('description') or '').strip())
    return out


def compare_styles(now: dict) -> list[str]:
    """スタイルの名前と説明のずれを返す。**値は見ない。**"""
    ng = []
    styles = json.loads(Path(STYLES_EXPORT).read_text(encoding='utf-8'))
    descs = json.loads(Path(DESCS_EXPORT).read_text(encoding='utf-8'))
    kind = {'TEXT': 'text', 'FILL': 'paint', 'EFFECT': 'effect'}
    aru = {k: {x['name'] for x in styles.get(k, [])}
           for k in ('text', 'paint', 'effect')}
    for name, (style_type, desc) in sorted(now.items()):
        k = kind.get(style_type)
        if k is None:
            ng.append(f'知らないスタイルの種類です: {style_type}（{name}）')
            continue
        if name not in aru[k]:
            ng.append(f'Figma で使われている {k} スタイル「{name}」が書き出しにありません')
            continue
        if k == 'text':
            kaita = (descs.get('textStyles') or {}).get(name, '')
            if desc != kaita:
                ng.append(f'{name} の説明が違います: Figma「{desc}」/ 書き出し「{kaita}」')
    return ng


def body_hash(doc: dict) -> str:
    """書き出し本体（componentSets）のハッシュ。

    **なぜ要るか**（2026-08-21 の監査）: `--update` は `restDigests` を今の
    Figma で上書きするだけで、書き出し本体を読みも比べもしていませんでした。
    そのため **Plugin API の取り直しを忘れて `--update` を先に打つ**と、以後の
    検査は永久に緑になり、表示は「Figma は書き出しと同じです」と断言します。
    本体のハッシュを並べて持ち、「Figma は動いたのに本体は動いていない」を拒みます。
    """
    # **単体 component も入れる**（2026-09-02 に aub から回収）。componentSets
    # だけを掛けていたので、Header / Footer / BottomNavigation / EmptyStates を
    # 取り直しても本体のハッシュが動かなかった——つまり「取り直し忘れの拒否」が
    # その4件については働いていなかった
    body = json.dumps({'componentSets': doc['componentSets'],
                       'singleComponents': doc.get('singleComponents') or {}},
                      ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(body.encode()).hexdigest()[:12]


def compare(saved: dict, now: dict, exported: set, excluded: set) -> dict:
    """**名前のずれと値のずれを別々に返す純粋関数。**

    切り出した理由（2026-08-21）: 名前の食い違いを報告した時点で `return 1` して
    いたため、**同じ回に変わっていた値を一度も比べていませんでした**。
    Waveform が増えた件で止まり、トグルのエフェクトスタイルの変更
    （Selected=True が `InnerShadow/Neutral/Subtle` へ）を検出できず、
    ユーザー指摘で気づいた。名前と値は別の話なので、両方を必ず出す。

    網（REST API）に触らないので `--selftest` で仕組みごと検査できる。
    """
    return {
        'onlyFigma': sorted(set(now) - exported),
        'onlyExport': sorted(exported - excluded - set(now)),
        'added': sorted(set(now) - set(saved)),
        'removed': sorted(set(saved) - set(now)),
        'changed': sorted(k for k in now if k in saved and now[k] != saved[k]),
    }


def self_test() -> int:
    """網に触らずに [compare] の振る舞いを確かめる。"""
    from _gitenv import isolate
    isolate()                    # 作る一時のリポジトリを、外のリポジトリに向けない
    original = {'type': 'RECTANGLE', 'name': 'stroke', 'strokeWeight': 4}
    if node_digest(original) == node_digest({**original, 'strokeWeight': 8}):
        print('selftest NG: 線の太さだけの変更を検出しません')
        return 1

    import os
    import tempfile
    cases = []

    # ── **通信が詰まったら 2 で諦める**（2026-09-20）──────────────────
    # 上限を付けていなかったため、通信が詰まった日に `verify.sh` が止まったまま
    # 帰ってきませんでした。**押す前の関門がここに居るので、押せなくなります。**
    # 落ちるのは構いません（「確かめられなかった」と言えます）が、
    # **返ってこないのは関門として最悪**です。誰も何も判断できません。
    _keep_tok = os.environ.get('FIGMA_TOKEN')
    _keep_open = figma_http.fetch_json
    # **FILE_KEY も埋める。**埋めないと `get()` の先頭の「未設定なら 2」が先に返り、
    # 通信の部品まで届きません（2026-09-20 に踏みました。SystemExit の値が 2 で
    # 同じなので、**通ったように見えます**）
    _keep_key = globals()['FILE_KEY']
    globals()['FILE_KEY'] = 'K'
    os.environ['FIGMA_TOKEN'] = 'x'

    _seen = {}

    def _stuck(url, token, timeout):
        # **上限が渡されたかも見る。**例外の扱いだけ見ていると、
        # 上限を外しても試験が通ります（2026-09-20 に自分で踏みました）。
        # 本当に返らない応答を時間切れにできるかは、figma_http.py の self-test が
        # にせのサーバーで見ています（2026-12-23・#221）
        _seen['timeout'] = timeout
        raise figma_http.FigmaHttpError('timeout', f'Figma の応答が {timeout} 秒で返りませんでした')

    figma_http.fetch_json = _stuck
    try:
        get('https://example.invalid/x')
        _rc = 0
    except SystemExit as e:
        _rc = e.code
    except Exception:
        _rc = 'そのまま上がった'
    finally:
        figma_http.fetch_json = _keep_open
        globals()['FILE_KEY'] = _keep_key
        if _keep_tok is None:
            os.environ.pop('FIGMA_TOKEN', None)
        else:
            os.environ['FIGMA_TOKEN'] = _keep_tok
    cases.append(('通信が詰まったら 2 で諦める（帰ってこないのが最悪）', _rc == 2))
    cases.append(('通信の部品に待ち時間の上限を渡している', _seen.get('timeout') == NET_TIMEOUT))

    # ── **変わったセットが、いまの作業と関係あるか**（#138・2026-09-24）─────
    # 実害: 作業と無関係な 4 セットで push が止まり、取り直しに約 25 分かかった。
    # **どれが無関係かが分かれば、いま直すか後回しにするかを選べる。**
    #
    # **2026-09-28 に作り直した。**9/24 の試験は、どの案件にも無い形の対応表を
    # 自分で作って試していたため通っていたが、FlashEnglish では 32 件すべてが「不明」
    # だった。**対応表は 3 案件の実物の形で作る。**触り方も 3 通り（作業ツリーで変更・
    # 新規・未 push のコミット）で試す（9/24 は新規ファイルでしか試していなかった）
    with tempfile.TemporaryDirectory() as _td:
        _r = Path(_td) / 'app'
        _remote = Path(_td) / 'remote.git'
        (_r / 'design').mkdir(parents=True)
        (_r / 'lib').mkdir()

        def _git(*a, cwd=_r):
            return subprocess.run(['git', '-C', str(cwd), '-c', 'user.email=t@t',
                                   '-c', 'user.name=t', '-c', 'commit.gpgsign=false', *a],
                                  capture_output=True, text=True, encoding='utf-8', errors='replace')
        subprocess.run(['git', 'init', '-q', '--bare', str(_remote)], capture_output=True)
        _git('init', '-q')
        for f in ('chip', 'tabs', 'card', 'tab'):
            (_r / 'lib' / f'{f}.dart').write_text(f'{f}\n', encoding='utf-8')
        _map = _r / 'design' / 'component-map.json'
        _map.write_text(json.dumps({'$meta': {}, 'components': [
            {'figma': 'Chips/Plain', 'impl': 'lib/chip.dart#Chip'},              # PlantTalk・aub の形
            {'figma': 'Tabs', 'impl': [{'package': None, 'path': 'lib/tabs.dart',
                                        'class': 'Tabs'}]},                     # FlashEnglish の形
            {'figma': 'Card', 'impl': 'lib/card.dart#Card'},
            {'figma': 'New', 'impl': [{'path': 'lib/new.dart', 'class': 'New'}]},
            {'figma': 'Toast', 'impl': ['ToastView']},                          # ひな形の形（パス無し）
            {'figma': 'Tab', 'impl': 'lib/tab.dart#Tab'},
        ]}, ensure_ascii=False), encoding='utf-8')
        _git('add', '-A'); _git('commit', '-q', '-m', 'x')
        _git('remote', 'add', 'origin', str(_remote)); _git('push', '-q', '-u', 'origin', 'HEAD')
        # **1 つのファイルに触り方を 1 つだけ**。重ねると、別の経路で「作業中」になり、
        # 片方の読み違いが隠れる（2026-09-28 に一度、そうなっていた）
        (_r / 'lib' / 'card.dart').write_text('card2\n', encoding='utf-8')
        _git('commit', '-q', '-m', 'y', '--', 'lib/card.dart')                  # 未 push のコミットだけ
        (_r / 'lib' / 'chip.dart').write_text('chip2\n', encoding='utf-8')     # 作業ツリーで変更だけ（` M`）
        (_r / 'lib' / 'new.dart').write_text('new\n', encoding='utf-8')        # 新規だけ（`??`）
        (_r / 'ab.dart').write_text('ab\n', encoding='utf-8')     # 根の別ファイル。lib/tab.dart と末尾が同じ
        _cfg = {'componentMap': 'design/component-map.json'}
        _names = ['Chips/Plain', 'Tabs', 'Card', 'New', 'Toast', 'Gone', 'Tab']
        _rel, _note = relatedness(_names, _cfg, _r)
        cases.append((f'**作業ツリーで変更したファイルのセットは「作業中」**: {_rel.get("Chips/Plain")}',
                      _rel.get('Chips/Plain') == '作業中'))
        cases.append((f'未 push のコミットで直したファイルのセットは「作業中」: {_rel.get("Card")}',
                      _rel.get('Card') == '作業中'))
        cases.append((f'新規ファイルのセットは「作業中」（FlashEnglish の形）: {_rel.get("New")}',
                      _rel.get('New') == '作業中'))
        cases.append((f'**触っていないセットは「無関係」**（FlashEnglish の形）: {_rel.get("Tabs")}',
                      _rel.get('Tabs') == '無関係' and _note is None))
        cases.append(('**実装のパスが無ければ「不明」**（クラス名だけ・無関係と決めつけない）',
                      _rel.get('Toast') == '不明'))
        cases.append(('対応表に無いセットは「不明」', _rel.get('Gone') == '不明'))
        cases.append((f'パスの区切りまで見る（末尾が同じ別ファイルを同じとみなさない）: {_rel.get("Tab")}',
                      _rel.get('Tab') == '無関係'))

        # 上流を設定していない作業用のブランチ（FlashEnglish の日常）でも、未 push の
        # コミットを見る。9/24 の版はここで黙って見落とし、全部を「無関係」にしていた
        _git('branch', '--unset-upstream')
        _rel, _note = relatedness(_names, _cfg, _r)
        cases.append((f'**上流を設定していなくても、未 push のコミットを見る**: {_rel.get("Card")}',
                      _rel.get('Card') == '作業中' and _rel.get('Tabs') == '無関係'
                      and _note is None))
        cases.append(('**同じ名前の部品（`名前#ID`）も、対応表の元の名前で引く**',
                      relatedness(['Card#1:11', 'Tabs#1:12'], _cfg, _r)[0] == {'Card#1:11': '作業中', 'Tabs#1:12': '無関係'}))
        # リモートが 1 つも無い → 全部のコミットが未 push → コミットしたファイルは「作業中」
        _git('remote', 'remove', 'origin')
        _rel, _note = relatedness(['Tabs'], _cfg, _r)
        cases.append((f'リモートが無ければ、コミットしたものは全部「作業中」: {_rel.get("Tabs")}',
                      _rel.get('Tabs') == '作業中'))

        # git が使えない場所 → 何も見えない → 全部「不明」
        _plain = Path(_td) / 'plain'
        (_plain / 'design').mkdir(parents=True)
        _map2 = _plain / 'design' / 'component-map.json'
        _map2.write_text(_map.read_text(encoding='utf-8'), encoding='utf-8')
        _rel, _note = relatedness(['Tabs'], _cfg, _plain)
        cases.append(('git が使えなければ「無関係」と言わない',
                      _rel == {'Tabs': '不明'} and _note is not None))

        # 対応表を読めない・形が違う → 黙らず、読めないと言う
        _rel, _note = relatedness(['Tabs'], {'componentMap': 'design/ない.json'}, _r)
        cases.append(('対応表が無ければ「読めません」と言う',
                      _rel == {'Tabs': '不明'} and '読めません' in (_note or '')))
        _map2.write_text('{壊れた', encoding='utf-8')
        _rel, _note = relatedness(['Tabs'], _cfg, _plain)
        cases.append(('対応表が壊れていれば言う', '壊れています' in (_note or '')))
        # 9/24 の版が前提にしていた形（どの案件にも無い）。**推測で読まない**
        _map2.write_text(json.dumps({'componentSets': {'Tabs': {'impl': 'lib/tabs.dart#Tabs'}}}),
                         encoding='utf-8')
        _rel, _note = relatedness(['Tabs'], _cfg, _plain)
        cases.append(('components の一覧が無い形は、読めないと言う',
                      _rel == {'Tabs': '不明'} and 'components の一覧がありません' in (_note or '')))
        cases.append(('対応表を設定していなければ何も言わない',
                      relatedness(['Tabs'], {}, _r) == ({}, None)))


    # 本題の退行: 名前がずれていても値のずれを隠さない
    r = compare(
        saved={'A': 'aaa', 'B': 'bbb'},
        now={'A': 'aaa', 'B': 'ZZZ', 'C': 'ccc'},
        exported={'A', 'B'},
        excluded=set(),
    )
    cases.append(('名前のずれが値のずれを隠さない',
                  r['onlyFigma'] == ['C'] and r['changed'] == ['B']))

    # 除外を宣言したセットは名前のずれに数えない（両側とも）
    r = compare(saved={'A': 'aaa'}, now={'A': 'aaa', 'Icons': 'x'},
                exported={'A', 'Icons'}, excluded={'Icons'})
    cases.append(('excluded は Figma 側のずれに数えない', r['onlyFigma'] == []))
    cases.append(('excluded は書き出し側のずれにも数えない',
                  r['onlyExport'] == []))

    # 消えたセットは removed と onlyExport の両方で分かる
    r = compare(saved={'A': 'aaa', 'B': 'bbb'}, now={'A': 'aaa'},
                exported={'A', 'B'}, excluded=set())
    cases.append(('消えたセットが両方に出る',
                  r['removed'] == ['B'] and r['onlyExport'] == ['B']))

    # **main() の配線も見る。** compare の答えの形だけを見ていると、
    # main が名前のずれで早期 return する形に戻っても selftest は通ります
    # （2026-08-21 の監査での指摘。まさに今回直した退行がすり抜ける）。
    src = Path(__file__).read_text(encoding='utf-8')
    body = src[src.index('def main('):]
    cases.append((
        'main が名前のずれで打ち切らない',
        'name_drift = True' in body and 'if not update:\n            return 1' not in body,
    ))
    cases.append((
        'main が名前と値の両方を出す',
        "d['added']" in body or 'd["added"]' in body,
    ))

    # --- 純粋な関数を実際に動かす（2026-09-02 新設）--------------------------
    # それまで self-test は `compare()` の1行しか通っておらず（実測 1/203 行）、
    # **main() の配線は「ソースを grep」して確かめていた**——コードが
    # そう見えるかを見ており、そう動くかは見ていなかった。
    # **条件4 の道具としては薄すぎる。**
    import tempfile as _tf

    # node_digest: 同じ木なら同じ値・1つ変えたら変わる
    n1 = {'name': 'A', 'type': 'FRAME', 'itemSpacing': 8,
          'children': [{'name': 'T', 'type': 'TEXT', 'children': []}]}
    n2 = json.loads(json.dumps(n1)); n2['itemSpacing'] = 12
    n3 = json.loads(json.dumps(n1)); n3['children'][0]['name'] = 'U'
    cases.append(('node_digest: 同じ木なら同じ値',
                  node_digest(n1) == node_digest(json.loads(json.dumps(n1)))))
    cases.append(('node_digest: 余白を変えたら変わる', node_digest(n1) != node_digest(n2)))
    cases.append(('node_digest: **子の名前を変えても変わる**',
                  node_digest(n1) != node_digest(n3)))
    # **作り方が変わると、全案件の記録が一斉に食い違う。**値を固定して見張る（2026-09-28）。
    # 下の 2 つの値は、node_parts に分ける前の作り方で計算したもの
    _bx = {'x': 5, 'y': 7, 'width': 120.4, 'height': 80.6}
    pin = {'id': '1:1', 'type': 'FRAME', 'name': 'Card', 'itemSpacing': 8,
           'layoutMode': 'VERTICAL', 'absoluteBoundingBox': _bx,
           'fills': [{'type': 'SOLID', 'color': {'r': 1, 'g': 1, 'b': 1, 'a': 1}},
                     {'type': 'SOLID', 'boundVariables': {'color': {'id': 'VariableID:1:2'}}}],
           'strokes': [{'type': 'SOLID', 'color': {'r': 0, 'g': 0, 'b': 0, 'a': 1}}],
           'styles': {'effect': 'S:3'},
           'children': [{'id': '1:2', 'type': 'TEXT', 'name': 'Title',
                         'style': {'textAlignHorizontal': 'LEFT'},
                         'absoluteBoundingBox': {**_bx, 'width': 100, 'height': 20}}]}
    cases.append(('node_digest: 作り方が変わっていない（固定した値と一致）',
                  node_digest(pin, {'VariableID:1:2': 'color/bg', 'S:3': 'Shadow/Card'})
                  == '22b80c8047ad' and node_digest(pin) == 'a841c03d967e'))

    # **変数の名前は、案件の対応表から引く**（2026-09-28・FlashEnglish）。
    # ハーネスの置き場（design/harness）を探していたため対応表が見つからず、
    # 同じ Figma で 28 セットすべてが「変わった」と出た
    import tempfile as _tf2
    _keep_cfg = {k: globals().get(k) for k in ('CONFIG', 'PROJECT_ROOT', 'EXPORT', 'FILE_KEY',
                                               'SKIP_PAGES', 'PAGE_SCOPE', 'STYLES_EXPORT',
                                               'DESCS_EXPORT', 'FRAMES_EXPORT', 'VARIABLES_EXPORT')}
    try:
        with _tf2.TemporaryDirectory() as _pd:
            _proj = Path(_pd) / 'app'
            (_proj / 'design' / 'figma-raw').mkdir(parents=True)
            (_proj / 'design' / 'figma-raw' / '_varmap.json').write_text(
                json.dumps({'map': {'VariableID:1:2': 'color/bg'}}), encoding='utf-8')
            (_proj / 'design' / 'figma-freshness.json').write_text(json.dumps({
                'export': 'x.json', 'fileKey': 'K', 'skipPages': []}), encoding='utf-8')
            load_config(_proj / 'design' / 'figma-freshness.json')
            _nm = names_of({'nodes': {}})
            _paint = {'id': '9:9', 'type': 'RECTANGLE', 'name': 'R',
                      'fills': [{'type': 'SOLID',
                                 'boundVariables': {'color': {'id': 'VariableID:1:2'}}}]}
            cases.append(('変数の名前は、--config で渡した案件の対応表から引く',
                          _nm.get('VariableID:1:2') == 'color/bg'
                          and 'fills=color/bg' in node_parts(_paint, _nm)))
            # 写し（_varmap.json）が無くても、Variables の書き出し（id つき）から引く
            (_proj / 'design' / 'figma-raw' / '_varmap.json').unlink()
            (_proj / 'design' / 'vars.json').write_text(json.dumps({'collections': {'色': {'variables': [
                {'id': 'VariableID:1:2', 'key': 'k', 'name': 'color/bg'}]}}}), encoding='utf-8')
            (_proj / 'design' / 'figma-freshness.json').write_text(json.dumps({
                'export': 'x.json', 'fileKey': 'K', 'skipPages': [], 'variablesExport': 'vars.json'}), encoding='utf-8')
            load_config(_proj / 'design' / 'figma-freshness.json')
            cases.append(('写しが無くても、variablesExport の書き出しから変数の名前を引く',
                          names_of({'nodes': {}}).get('VariableID:1:2') == 'color/bg'))
    finally:
        globals().update(_keep_cfg)

    # body_hash: componentSets が変われば変わる
    d1 = {'componentSets': {'A': {'x': 1}}}
    d2 = {'componentSets': {'A': {'x': 2}}}
    cases.append(('body_hash: 本体が変われば変わる', body_hash(d1) != body_hash(d2)))
    cases.append(('body_hash: 同じなら同じ', body_hash(d1) == body_hash(
        {'componentSets': {'A': {'x': 1}}})))

    # pages_of: 許可リストが除外リストより優先する
    doc = {'children': [{'id': '1', 'name': 'Sandbox'}, {'id': '2', 'name': 'Comp'},
                        {'id': '3', 'name': 'New'}]}
    g = globals()
    keep = (g['PAGE_SCOPE'], g['SKIP_PAGES'])
    with _tf.TemporaryDirectory() as td:
        scope = Path(td) / 'page-scope.json'
        scope.write_text(json.dumps({'allowed': ['Comp']}), encoding='utf-8')
        g['SKIP_PAGES'] = ['Sandbox']
        g['PAGE_SCOPE'] = None
        pages, how = pages_of(doc)
        cases.append(('除外リストだと**新しいページが黙って入る**',
                      {p['name'] for p in pages} == {'Comp', 'New'} and '弱い' in how))
        g['PAGE_SCOPE'] = scope
        pages, how = pages_of(doc)
        cases.append(('許可リストなら宣言したページだけ',
                      {p['name'] for p in pages} == {'Comp'} and '許可' in how))
        scope.write_text(json.dumps({'allowed': ['NoSuchPage']}), encoding='utf-8')
        try:
            pages_of(doc)
            cases.append(('許可ページが0枚なら止まる', False))
        except SystemExit:
            cases.append(('許可ページが0枚なら止まる', True))

        # compare_styles: 名前の欠落・説明のずれ・知らない種類
        g['STYLES_EXPORT'] = Path(td) / 'styles.json'
        g['DESCS_EXPORT'] = Path(td) / 'descriptions.json'
        g['STYLES_EXPORT'].write_text(json.dumps(
            {'text': [{'name': 'Body/M'}], 'paint': [], 'effect': []}),
            encoding='utf-8')
        g['DESCS_EXPORT'].write_text(json.dumps(
            {'textStyles': {'Body/M': '本文'}}), encoding='utf-8')
        cases.append(('スタイルが一致すれば何も出ない',
                      compare_styles({'Body/M': ('TEXT', '本文')}) == []))
        cases.append(('**説明のずれを拾う**',
                      len(compare_styles({'Body/M': ('TEXT', '違う説明')})) == 1))
        cases.append(('書き出しに無いスタイルを拾う',
                      len(compare_styles({'Title/L': ('TEXT', '')})) == 1))
        cases.append(('知らない種類を拾う',
                      len(compare_styles({'X': ('SHADOW', '')})) == 1))
        # 設定が無ければスタイルは見ない（黙って通さず None を返す）
        g['STYLES_EXPORT'] = None
        cases.append(('設定が無ければスタイルを見ない（None）', read_styles() is None))
    g['PAGE_SCOPE'], g['SKIP_PAGES'] = keep
    g['STYLES_EXPORT'] = g['DESCS_EXPORT'] = None

    # --- main() を**網に触らず実際に動かす**（2026-09-02 新設）---------------
    # それまで main の配線は「ソースを grep」して確かめており、そう動くかは
    # 見ていなかった。get() を差し替えれば網なしで全経路を通せる。
    with _tf.TemporaryDirectory() as td:
        d = Path(td)
        SETS = {'Buttons': {'type': 'COMPONENT_SET', 'name': 'Buttons',
                            'itemSpacing': 8, 'children': []},
                'Header': {'type': 'COMPONENT', 'name': 'Header',
                           'itemSpacing': 4, 'children': []}}

        def fake_get(url, _sets=SETS):
            if 'depth=1' in url:
                return {'document': {'children': [{'id': '1', 'name': 'Comp'}]}}
            return {'nodes': {'1': {'styles': {},
                                    'document': {'type': 'CANVAS', 'name': 'Comp',
                                                 'children': list(_sets.values())}}}}

        def run_main(export_doc, sets=None, argv=('x',)):
            (d / 'export.json').write_text(json.dumps(export_doc), encoding='utf-8')
            g2 = globals()
            keep2 = (g2['EXPORT'], g2['get'], g2['PAGE_SCOPE'], g2['SKIP_PAGES'],
                     sys.argv)
            g2['EXPORT'] = d / 'export.json'
            g2['SKIP_PAGES'] = []
            g2['PAGE_SCOPE'] = None
            g2['get'] = (lambda u: fake_get(u, sets)) if sets else fake_get
            sys.argv = list(argv)
            try:
                with contextlib.redirect_stdout(io.StringIO()):
                    return main()
            finally:
                (g2['EXPORT'], g2['get'], g2['PAGE_SCOPE'], g2['SKIP_PAGES'],
                 sys.argv) = keep2

        # いまの Figma でハッシュを作り、それを書き出しに入れれば「同じ」になる
        g3 = globals()
        keep3 = (g3['get'], g3['SKIP_PAGES'], g3['PAGE_SCOPE'])
        g3['get'], g3['SKIP_PAGES'], g3['PAGE_SCOPE'] = fake_get, [], None
        now = read_sets()
        g3['get'], g3['SKIP_PAGES'], g3['PAGE_SCOPE'] = keep3

        base = {'$meta': {'restDigests': dict(now)},
                'componentSets': {'Buttons': {}, 'Header': {}}}
        cases.append(('main: Figma と書き出しが同じなら 0', run_main(base) == 0))

        # **同名の部品**（#239）: ID で分けて続け、ほかの部品の変化も見る。正の宣言があればそれだけを見る
        TWIN = {'a': {**SETS['Buttons'], 'id': '7:1'}, 'b': {**SETS['Header'], 'id': '7:2'},
                'c': {**SETS['Header'], 'id': '7:3', 'itemSpacing': 9}}
        g3['get'], g3['SKIP_PAGES'], g3['PAGE_SCOPE'] = (lambda u: fake_get(u, TWIN)), [], None
        try:
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                loose, right = read_sets(), read_sets({'Header': {'正': '7:3'}})
        finally:
            g3['get'], g3['SKIP_PAGES'], g3['PAGE_SCOPE'] = keep3
        cases.append(('同名の部品: 宣言が無ければ ID で区別し、元の名前では持たない',
                      set(loose) == {'Buttons', 'Header#7:2', 'Header#7:3'}))
        cases.append(('同名の部品: 正と宣言した物を元の名前で見る',
                      set(right) == {'Buttons', 'Header'} and right['Header'] == loose['Header#7:3']))
        with contextlib.redirect_stderr(io.StringIO()):
            cases.append(('main: **同名が増えたら、宣言するまで落ちる**', run_main(base, TWIN) == 1))
            cases.append(('main: 正の宣言があり、中身が同じなら 0', run_main(
                {'$meta': {'restDigests': dict(right), '同名の部品': {'Header': {'ids': ['7:2', '7:3'], '正': '7:3'}}},
                 'componentSets': {'Buttons': {}, 'Header': {}}}, TWIN) == 0))

            # 正（7:3）が消えて、中身の同じ複製（7:2）だけが残った
            left = {'a': TWIN['a'], 'b': {**TWIN['c'], 'id': '7:2'}}
            cases.append(('main: **正と宣言した部品が消え、中身の同じ複製だけが残ったら落ちる**', run_main(
                {'$meta': {'restDigests': dict(right), '同名の部品': {'Header': {'ids': ['7:2', '7:3'], '正': '7:3'}}},
                 'componentSets': {'Buttons': {}, 'Header': {}}}, left) == 1))

        # **未設定は 2（確かめられなかった）で止まる**（2026-09-19 追加）。
        # それまでは `{{書き出しのパス…}}` という名前のファイルを開こうとして
        # FileNotFoundError の traceback になった。traceback は「確かめたうえで
        # 違反」にも「確かめられなかった」にも読めない。
        g5 = globals()
        keep5 = g5['EXPORT']
        g5['EXPORT'] = Path('{{書き出しのパス。例: ../design-systems/<名前>/figma/components.json}}')
        rc5 = None
        keep_argv = sys.argv
        sys.argv = ['x']          # --selftest が残っていると自分を呼び戻す
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                main()
        except SystemExit as e:
            rc5 = e.code
        except FileNotFoundError:
            rc5 = 'traceback'
        finally:
            sys.argv = keep_argv
        g5['EXPORT'] = keep5
        cases.append(('未設定の EXPORT は traceback ではなく 2 で止まる', rc5 == 2))

        # **使わない設定の不足では落ちない**（同日）。self-test は get を
        # 差し替えるので FILE_KEY を使わない。一律に見る確認だと、ここが落ちた
        g6 = globals()
        keep6 = g6['FILE_KEY']
        g6['FILE_KEY'] = '{{Figma の fileKey}}'
        ok6 = run_main(base) == 0
        g6['FILE_KEY'] = keep6
        cases.append(('通信しない経路では FILE_KEY が雛形のままでも通る', ok6))

        # **単体 component を書き出し側に数える**（2026-09-02 に aub から回収）。
        # componentSets だけを見ていたため、書き出しにある Header が
        # 「Figma にしか無い」と報告されていた
        split = {'$meta': {'restDigests': dict(now)},
                 'componentSets': {'Buttons': {}},
                 'singleComponents': {'Header': {}}}
        cases.append(('main: 単体は singleComponents に入っていてもよい',
                      run_main(split) == 0))

        # body_hash が単体の変化でも動くこと（取り直し忘れの拒否が効く）
        cases.append(('body_hash: 単体が変われば動く',
                      body_hash({'componentSets': {}, 'singleComponents': {'H': 1}})
                      != body_hash({'componentSets': {}, 'singleComponents': {'H': 2}})))

        # **単体 COMPONENT もハッシュの対象**（planttalk が 2026-08-28 に直した退行）
        cases.append(('main: 単体 COMPONENT も見ている', 'Header' in now))

        # 値が変わったら 1
        moved = json.loads(json.dumps(SETS)); moved['Buttons']['itemSpacing'] = 99
        cases.append(('main: 値が変わったら 1', run_main(base, moved) == 1))
        # **--notice は止めない**（#138）。9/24 の版は見出しの文言だけ変えて 1 を返していた
        # （FlashEnglish が 2026-09-28 に rc=1 を実測。試験が無かった）
        _rc = run_main(base, moved, argv=('x', '--notice'))
        cases.append((f'main: --notice なら、値が変わっても 0（rc={_rc}）', _rc == 0))

        # --update で「Figma は動いたのに本体は前回から変わっていない」→ 取り直し
        # 忘れとして 2。--force なら承知の上として通す
        # （変異試験 2026-09-05: この帰り道は自己検査で一度も通っていなかった）
        stale = {'$meta': {'restDigests': {k: 'old' for k in now}},
                 'componentSets': {'Buttons': {}, 'Header': {}}}
        stale['$meta']['bodyHash'] = body_hash(stale)
        cases.append(('main --update: 本体を取り直していなければ 2',
                      run_main(stale, argv=('x', '--update')) == 2))
        cases.append(('main --update --force: 承知の上なら 2 で止めない',
                      run_main(stale, argv=('x', '--update', '--force')) != 2))

        # ─── --vocab-check（#86・2026-09-06）────────────────────────
        # **分母に穴があると「読めていない0件」が嘘になる。** ハッシュの項目と突き合わせる
        import io as _io3, contextlib as _cx3, json as _js3
        keep_vocab = globals()['VOCAB']
        try:
            vf = Path(td) / 'vocab.json'
            globals()['VOCAB'] = vf

            def run_vc(doc):
                vf.write_text(_js3.dumps(doc, ensure_ascii=False), encoding='utf-8')
                b3 = _io3.StringIO()
                with _cx3.redirect_stdout(b3), _cx3.redirect_stderr(b3):
                    rc = vocab_check()
                return rc, b3.getvalue()

            official = {'$公式の型定義': {'properties': {**{n: '' for n in DIGEST_FIELDS}, 'layoutMode': 'NONE / GRID',
                                                       'id': ''}},
                        '$読まない': {'id': '骨組み'}}
            full = {'$meta': {'reviewBy': '2099-01-01'}, **official,
                    'layout': {n: {'figma': 'x'} for n in DIGEST_FIELDS}}
            full['layout']['layoutMode']['values'] = 'GRID / NONE'
            cases.append(('--vocab-check: 全部あれば 0', run_vc(full)[0] == 0))
            short = _js3.loads(_js3.dumps(full))
            short['layout'].pop(DIGEST_FIELDS[0])
            rc, out = run_vc(short)
            cases.append(('--vocab-check: **ハッシュにあって一覧に無いものを落とす**',
                          rc == 1 and DIGEST_FIELDS[0] in out))
            # api 欄で束ねている書き方も読む（padding → paddingLeft …）
            bundled = {'$meta': {'reviewBy': '2099-01-01'}, **official,
                       'layout': {'padding': {'figma': 'x', 'api': ' / '.join(DIGEST_FIELDS)}}}
            cases.append(('--vocab-check: api 欄の束ねを読む', run_vc(bundled)[0] == 0))
            no_by = _js3.loads(_js3.dumps(full)); no_by['$meta'] = {}
            cases.append(('--vocab-check: **棚卸しの期限が無ければ落とす**',
                          run_vc(no_by)[0] == 1))
            old = _js3.loads(_js3.dumps(full)); old['$meta']['reviewBy'] = '2020-01-01'
            cases.append(('--vocab-check: **期限切れは落とす**', run_vc(old)[0] == 1))
            cases.append(('--vocab-check: 一覧が空なら 2（0件は見ていない）',
                          run_vc({'$meta': {'reviewBy': '2099-01-01'}})[0] == 2))

            # ─── 公式の型定義との突き合わせ（2026-12-23）─────────────
            def broken(edit):
                x = _js3.loads(_js3.dumps(full))
                edit(x)
                return run_vc(x)
            for label, word, edit in (
                    ('公式にあって、どこにも無い物を名指しする', 'gridRowSpan',
                     lambda x: x['$公式の型定義']['properties'].update(gridRowSpan='')),
                    ('控えが無ければ落とす', '控え', lambda x: x.pop('$公式の型定義')),
                    ('両方に置いた物を落とす', '両方', lambda x: x['$読まない'].update(itemSpacing='理由')),
                    ('公式に無い「読まない」を落とす', 'oldName', lambda x: x['$読まない'].update(oldName='理由')),
                    ('理由の無い「読まない」を落とす', '理由が無い', lambda x: x['$読まない'].update(id=' ')),
                    ('公式に無いつづりを落とす', 'itemSpacin2', lambda x: x['layout'].update(itemSpacin2={'figma': 'x'})),
                    ('値があるのに控えが空の物を落とす', '控えが空', lambda x: x['$公式の型定義']['properties'].update(layoutMode='')),
                    ('古い値の一覧を落とす', '取りうる値', lambda x: x['layout']['layoutMode'].update(values='NONE'))):
                rc, out = broken(edit)
                cases.append((f'--vocab-check: **{label}**', rc == 1 and word in out))
            cases.append(('--vocab-check: source のある別の読み方は通す',
                          broken(lambda x: x['layout'].update(seg={'figma': 'x', 'source': '区間'}))[0] == 0))

            # 型定義の読み方: 継ぐ先・別名・混在・廃止の注釈・メソッド・空の中身
            nodes = ''.join(f'interface {n} extends Base {{}}\n' for n in _figma_typings.NODES[1:])
            ts = ("interface Base {\n  readonly id: string\n  /** @deprecated 'OLD' */\n  layoutMode: 'NONE' | 'GRID'\n"
                  "  wide:\n    | 'A_A'\n    | 'B'\n  move(x: number): void\n}\ntype Cap = 'ROUND' | 'NONE'\n"
                  "declare type Join =\n  | 'MITER'\n  | 'BEVEL'\nexport declare type Mirror = 'ANGLE'\n"
                  "interface FrameNode extends Base, Extra {\n  strokeCap: Cap | PluginAPI['mixed']\n  strokeJoin: Join\n  handleMirroring: Mirror | Extra\n  readonly type: 'FRAME'\n}\n"
                  "interface Extra {}\n" + nodes)
            want = {'id': [], 'layoutMode': ['GRID', 'NONE'], 'wide': ['A_A', 'B'], 'strokeCap': ['NONE', 'ROUND'], 'type': [],
                    'strokeJoin': ['BEVEL', 'MITER'], 'handleMirroring': ['ANGLE']}
            cases.append(('型定義: プロパティと値を読む', _figma_typings.node_properties(ts) == want))
            tf = Path(td) / 'plugin-api.d.ts'

            def run_ty(text, write=False):
                tf.write_text(text, encoding='utf-8')
                b3 = _io3.StringIO()
                with _cx3.redirect_stdout(b3), _cx3.redirect_stderr(b3):
                    rc = typings_check(tf, write)
                return rc, b3.getvalue()
            base_doc = {**full, '$公式の型定義': {'properties': {k: ' / '.join(v) for k, v in want.items()}}}
            run_vc(base_doc)
            cases.append(('--typings: 控えと同じなら 0', run_ty(ts)[0] == 0))
            rc, out = run_ty(ts.replace("'GRID'", "'GRID' | 'FLOW'").replace('  readonly id: string\n', '  gap: number\n'))
            cases.append(('--typings: **増えた・消えた・値が変わった物を名指しする**',
                          rc == 1 and all(w in out for w in ('増えた: gap', '消えた: id', '値が変わった: layoutMode'))))
            cases.append(('--typings: ノードが見つからない型定義は 2（欠けたまま比べない）',
                          run_ty(ts.replace('interface TextNode', 'interface TxtNode'))[0] == 2))
            rc, out = run_ty(ts.replace('type Join', 'typo Join'))
            cases.append(('--typings: **定義が見つからない型の名前があれば 2**（値が無いことにしない）', rc == 2 and 'Join' in out))
            rc, _ = run_ty(ts.replace("'GRID'", "'FLOW'"), write=True)
            cases.append(('--typings --write-official: 控えを新しくする',
                          rc == 0 and run_ty(ts.replace("'GRID'", "'FLOW'"))[0] == 0))
            keep_ty = sys.argv
            try:
                sys.argv = ['x', '--vocab-check', '--typings', str(tf)]
                with _cx3.redirect_stdout(_io3.StringIO()):
                    cases.append(('--typings: 入口から呼んでも比べる', _check() == 0))
                sys.argv = ['x', '--vocab-check', '--typings']
                with _cx3.redirect_stderr(_io3.StringIO()):
                    cases.append(('--typings: **場所を渡さなければ 2**（比べずに合格にしない）', _check() == 2))
            finally:
                sys.argv = keep_ty
            vf.unlink()
            cases.append(('--vocab-check: 一覧が無ければ 2', vocab_check() == 2))
        finally:
            globals()['VOCAB'] = keep_vocab

        # ─── --has-token（#15・2026-09-04）──────────────────────────
        # **値に触らない。長さも出さない。** ここが無いと AI がシェルを書き、
        # トークンがセッションの記録に残る（2026-09-03 の事故）
        keep_tok = os.environ.get('FIGMA_TOKEN')
        try:
            os.environ['FIGMA_TOKEN'] = 'secret-value-xyz'
            b = io.StringIO()
            with contextlib.redirect_stdout(b):
                rc = has_token()
            cases.append(('--has-token: 在れば 0 と「あり」',
                          rc == 0 and 'あり' in b.getvalue()))
            cases.append(('--has-token: **値を出さない**',
                          'secret-value-xyz' not in b.getvalue()))
            cases.append(('--has-token: 長さも出さない',
                          '16' not in b.getvalue()))
            os.environ['FIGMA_TOKEN'] = '   '
            b = io.StringIO()
            with contextlib.redirect_stdout(b):
                rc = has_token()
            cases.append(('--has-token: 空白だけなら「なし」',
                          rc == 1 and 'なし' in b.getvalue()))
            del os.environ['FIGMA_TOKEN']
            b = io.StringIO()
            with contextlib.redirect_stdout(b):
                rc = has_token()
            cases.append(('--has-token: 無ければ 1 と「なし」',
                          rc == 1 and 'なし' in b.getvalue()))
        finally:
            if keep_tok is None:
                os.environ.pop('FIGMA_TOKEN', None)
            else:
                os.environ['FIGMA_TOKEN'] = keep_tok

        # ─── 画面の鮮度（#25・2026-09-04）────────────────────────────
        # **画面はページ直下の FRAME。** 部品と切り分けられていることまで見る
        SCREENS = {'ALBUM_ScrapBoard': {'id': '10:1', 'type': 'FRAME',
                                        'name': 'ALBUM_ScrapBoard',
                                        'itemSpacing': 20, 'children': []},
                   'CAMERA': {'id': '10:2', 'type': 'FRAME', 'name': 'CAMERA',
                              'itemSpacing': 0, 'children': []}}

        def fake_all(url, _s=SETS, _f=SCREENS):
            if 'depth=1' in url:
                return {'document': {'children': [{'id': '1', 'name': 'Comp'}]}}
            return {'nodes': {'1': {'styles': {},
                                    'document': {'type': 'CANVAS', 'name': 'Comp',
                                                 'children': list(_s.values())
                                                 + list(_f.values())}}}}

        fp = d / 'frames.json'
        g5 = globals()

        def run_frames(frames_doc, screens=None, sets=None, no_config=False,
                       getter=None, argv=('x',), frames_path=None):
            """main() を回して**出力ごと**返す。

            run_main は内側で標準出力を飲むので、画面の報告が読めない。
            この段は「どの画面が動いたかを名指しする」のが本題なので、
            **文言まで見る**（名指ししないなら取り直す気にならない）。
            """
            if frames_doc is not None:
                fp.write_text(json.dumps(frames_doc, ensure_ascii=False),
                              encoding='utf-8')
            s = sets or SETS
            (d / 'export.json').write_text(json.dumps({
                '$meta': {'restDigests': dict(now)},
                'componentSets': {'Buttons': {}, 'Header': {}}}), encoding='utf-8')
            keep5 = (g5['get'], g5['FRAMES_EXPORT'], g5['SKIP_PAGES'],
                     g5['PAGE_SCOPE'], g5['EXPORT'], sys.argv)
            g5['FRAMES_EXPORT'] = None if no_config else str(frames_path or fp)
            g5['SKIP_PAGES'], g5['PAGE_SCOPE'] = [], None
            g5['EXPORT'] = d / 'export.json'
            g5['get'] = getter or (lambda u: fake_all(u, s, screens or SCREENS))
            sys.argv = list(argv)
            try:
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    rc = main()
                return rc, buf.getvalue()
            finally:
                (g5['get'], g5['FRAMES_EXPORT'], g5['SKIP_PAGES'],
                 g5['PAGE_SCOPE'], g5['EXPORT'], sys.argv) = keep5

        # いまの画面でハッシュを作る
        keep6 = (g5['get'], g5['FRAMES_EXPORT'], g5['SKIP_PAGES'], g5['PAGE_SCOPE'])
        fp.write_text('{"frames": {}}', encoding='utf-8')     # 画面の書き出しの形（中身は空）
        g5['get'], g5['FRAMES_EXPORT'] = (lambda u: fake_all(u)), str(fp)
        g5['SKIP_PAGES'], g5['PAGE_SCOPE'] = [], None
        fnow = read_frames()
        (g5['get'], g5['FRAMES_EXPORT'], g5['SKIP_PAGES'], g5['PAGE_SCOPE']) = keep6

        cases.append(('画面: ページ直下の FRAME を ID で拾う',
                      sorted(fnow) == ['10:1', '10:2']
                      and FRAME_NAMES.get('10:2') == 'CAMERA'))
        cases.append(('画面: 部品を画面に数えない',
                      'Buttons' not in fnow and 'Header' not in fnow))

        ok_doc = {'$meta': {'restDigests': dict(fnow)}}
        rc, out = run_frames(ok_doc)
        cases.append(('画面: 一致していれば 0', rc == 0 and '2 枚が一致' in out))

        # 1. ハッシュを1文字変える → 落ちる
        bad = {'$meta': {'restDigests': {**fnow, '10:2': 'x' + fnow['10:2'][1:]}}}
        rc, out = run_frames(bad)
        cases.append(('画面: ハッシュを変えたら落ちる',
                      rc == 1 and 'CAMERA' in out and '画面が変わっています' in out))

        # 2. Figma 側で画面の余白を変える → 落ちる（**ここが本番**）
        edited = json.loads(json.dumps(SCREENS))
        edited['ALBUM_ScrapBoard']['itemSpacing'] = 999
        rc, out = run_frames(ok_doc, screens=edited)
        cases.append(('画面: Figma で余白を変えたら、その画面を名指しで落ちる',
                      rc == 1 and 'ALBUM_ScrapBoard' in out))

        # 3. 部品だけ変える → 画面の段は通る（切り分けができている）
        movedsets = json.loads(json.dumps(SETS))
        movedsets['Buttons']['itemSpacing'] = 77
        rc, out = run_frames(ok_doc, sets=movedsets)
        cases.append(('画面: 部品だけ変わっても画面の段は通る',
                      '画面の鮮度: 2 枚が一致' in out))

        # 画面が増えた／消えた
        more = {**SCREENS, 'NEW': {'id': '10:9', 'type': 'FRAME', 'name': 'NEW',
                                   'children': []}}
        rc, out = run_frames(ok_doc, screens=more)
        cases.append(('画面: Figma に増えた画面を名指しする',
                      rc == 1 and 'Figma にしか無い画面: NEW' in out))
        rc, out = run_frames({'$meta': {'restDigests': {**fnow, '10:99': 'z'}},
                              'frames': {'10:99': {'section': 'S', 'name': 'GONE'}}})
        cases.append(('画面: 書き出しにしか無い画面を名指しする',
                      rc == 1 and '書き出しにしか無い画面: S/GONE' in out))

        # ── #143（2026-09-25）: SECTION の中・同名・見ていない画面 ──────────
        # PlantTalk は画面が全部 SECTION の中にあり、1 枚も見ずに「9 枚が一致」と
        # 言っていた（9 枚は見本帳の枠）。**ここが本題**
        inner = {'id': '20:5', 'type': 'FRAME', 'name': 'Inner', 'children': []}
        sec_screens = {
            **SCREENS,
            'SecA': {'id': '20:1', 'type': 'SECTION', 'name': 'Home', 'children': [
                {'id': '20:2', 'type': 'FRAME', 'name': 'Top', 'itemSpacing': 1,
                 'children': [inner]}]},
            'SecB': {'id': '20:3', 'type': 'SECTION', 'name': 'Detail', 'children': [
                {'id': '20:4', 'type': 'FRAME', 'name': 'Top', 'itemSpacing': 2,
                 'children': []}]}}
        keep7 = (g5['get'], g5['FRAMES_EXPORT'], g5['SKIP_PAGES'], g5['PAGE_SCOPE'])
        g5['get'] = lambda u: fake_all(u, SETS, sec_screens)
        g5['FRAMES_EXPORT'], g5['SKIP_PAGES'], g5['PAGE_SCOPE'] = str(fp), [], None
        snow = read_frames()
        (g5['get'], g5['FRAMES_EXPORT'], g5['SKIP_PAGES'], g5['PAGE_SCOPE']) = keep7
        cases.append(('画面: SECTION の中の画面を拾う',
                      '20:2' in snow and '20:4' in snow))
        cases.append(('画面: 同じ名前の画面を両方拾う（名前で上書きしない）',
                      FRAME_NAMES.get('20:2') == 'Home/Top'
                      and FRAME_NAMES.get('20:4') == 'Detail/Top'))
        cases.append(('画面: 画面の中の枠を画面と数えない', '20:5' not in snow))

        exp = {'10:1': {'name': 'ALBUM_ScrapBoard'}, '10:2': {'name': 'CAMERA'},
               '20:2': {'section': 'Home', 'name': 'Top'},
               '20:4': {'section': 'Detail', 'name': 'Top'}}
        sec_doc = {'$meta': {'restDigests': dict(snow)}, 'frames': exp}
        rc, out = run_frames(sec_doc, screens=sec_screens)
        cases.append(('画面: 書き出しの画面を全部見ていれば 0',
                      rc == 0 and '4 枚が一致' in out))

        # 書き出しに 4 枚あるのに、ページ直下の 2 枚しか見えない → **2**。「一致」と言わない
        rc, out = run_frames({'$meta': {'restDigests': dict(fnow)}, 'frames': exp})
        cases.append((f'画面: 見ていない画面があれば 2 で返す（rc={rc}）',
                      rc == 2 and '2 枚を、この検査は見ていません' in out
                      and 'Detail/Top' in out and '枚が一致' not in out))
        # --notice でも、確かめられなかった（2）は 2 のまま。**見ていないのに 0 と言わない**
        rc, out = run_frames({'$meta': {'restDigests': dict(fnow)}, 'frames': exp},
                             argv=('x', '--notice'))
        cases.append((f'--notice: 確かめられなかったら 2 のまま（rc={rc}）', rc == 2))

        # 見ていない画面があっても、見えた画面のずれは 1（2 に薄めない）
        rc, out = run_frames({'$meta': {'restDigests': {**fnow, '10:2': 'x'}},
                              'frames': exp})
        cases.append(('画面: 見ていない画面とずれが両方あれば 1',
                      rc == 1 and '画面が変わっています: CAMERA' in out))

        # ── 何が変わったかを名指しする（PlantTalk の依頼・2026-09-28）──────────
        # FlowerDetail の 2 画面でハッシュだけが変わり、書き出しは 1 行も違わなかった。
        # 版の履歴を人の手で読み比べて、部品の中の記号の幅（28 → 23）だけと分かった。
        # **ここが本題**: 画面の ID・変わったノードの ID・変わった性質を出す
        def detail(sym_w=28, gap=4, extra=None):
            sym = {'id': 'I30:2;5:2', 'type': 'TEXT', 'name': 'Symbol',
                   'absoluteBoundingBox': {'x': 0, 'y': 0, 'width': sym_w, 'height': 22}}
            return {'Sec': {'id': '30:0', 'type': 'SECTION', 'name': 'Detail', 'children': [
                {'id': '30:1', 'type': 'FRAME', 'name': 'Same', 'children': [
                    {'id': 'I30:2;5:1', 'type': 'INSTANCE', 'name': 'Button',
                     'children': [sym]}]},
                {'id': '30:4', 'type': 'FRAME', 'name': 'Same', 'itemSpacing': gap,
                 'children': [] if extra is None else [extra]}]}}

        def record(tree):
            keep = (g5['get'], g5['FRAMES_EXPORT'], g5['SKIP_PAGES'], g5['PAGE_SCOPE'])
            g5['get'] = lambda u: fake_all(u, SETS, tree)
            g5['FRAMES_EXPORT'], g5['SKIP_PAGES'], g5['PAGE_SCOPE'] = str(fp), [], None
            try:
                return read_frames()
            finally:
                (g5['get'], g5['FRAMES_EXPORT'], g5['SKIP_PAGES'], g5['PAGE_SCOPE']) = keep

        def versioned(current, old_tree=None, fail=False, ver='v2'):
            """いまの木は current。`version=` を付けた問い合わせには old_tree を返す"""
            frames = {}

            def pick(n):
                if n.get('type') == 'FRAME':
                    frames[n['id']] = n
                for c in (n.get('children') or []):
                    pick(c)
            for n in (old_tree or detail()).values():
                pick(n)

            def g(u):
                if 'version=' in u:
                    if fail:
                        # 本物の get は読めないと標準エラーに「鮮度を確かめられません
                        # でした」と書いてから止まる。**それを表に出さないこと**も見る
                        print('Figma に繋がりません', file=sys.stderr)
                        raise SystemExit(2)
                    ids = u.split('ids=')[1].split('&')[0].split(',')
                    return {'nodes': {i: ({'document': frames[i], 'styles': {}}
                                          if i in frames else None) for i in ids}}
                r = fake_all(u, SETS, current)
                if 'nodes' in r and ver:
                    r['version'] = ver
                return r
            return g

        vnow = record(detail())
        rec = {'$meta': {'restDigests': dict(vnow), 'restVersion': 'v1'}}
        rc, out = run_frames(rec, getter=versioned(detail(sym_w=23, gap=6)))
        cases.append(('名指し: 同じ名前の画面を ID で分けて出す',
                      rc == 1 and '画面が変わっています: Detail/Same（30:1）' in out
                      and '画面が変わっています: Detail/Same（30:4）' in out))
        cases.append(('名指し: 部品の中で変わったノードの ID と性質を出す',
                      'Button/Symbol（I30:2;5:2）: wh=28x22 → wh=23x22' in out))
        cases.append(('名指し: 画面そのものの性質の変化も出す',
                      'Same（30:4）: itemSpacing=4 → itemSpacing=6' in out))
        cases.append(('名指し: 変わっていないノードは出さない（子が動いただけの親も）',
                      'Button（I30:2;5:1）' not in out))

        rc, out = run_frames(rec, getter=versioned(
            detail(extra={'id': '30:9', 'type': 'TEXT', 'name': 'New'})))
        cases.append(('名指し: 足されたノードを出す',
                      rc == 1 and '足されたノード: New（30:9）' in out))
        with_new = detail(extra={'id': '30:9', 'type': 'TEXT', 'name': 'New'})
        rc, out = run_frames({'$meta': {'restDigests': dict(record(with_new)),
                                        'restVersion': 'v1'}},
                             getter=versioned(detail(), old_tree=with_new))
        cases.append(('名指し: 消えたノードを出す',
                      rc == 1 and '消えたノード: New（30:9）' in out))

        # 記録した版で作り直したハッシュが記録と合わない → 差分を出さない（推測で名指ししない）
        rc, out = run_frames({'$meta': {'restDigests': {**vnow, '30:1': 'x' * 12},
                                        'restVersion': 'v1'}},
                             getter=versioned(detail(sym_w=23)))
        cases.append(('名指し: 記録と合わない版では差分を出さない',
                      rc == 1 and '作り直したハッシュが記録と合いません' in out
                      and 'wh=28x22 → wh=23x22' not in out))

        # 記録した版が読めない → 1 のまま（2 に薄めない）。get の「確かめられません
        # でした」も出さない（確かめ終わっているので、嘘になる）
        err = io.StringIO()
        try:
            with contextlib.redirect_stderr(err):
                rc, out = run_frames(rec, getter=versioned(detail(sym_w=23), fail=True))
        except SystemExit as e:          # 2 に薄めると、ここへ抜けてくる
            rc, out = e.code, ''
        cases.append((f'名指し: 記録した版が読めなくても 1 のまま（rc={rc}）',
                      rc == 1 and '記録した版（v1）を Figma から読めませんでした' in out
                      and 'Figma に繋がりません' not in err.getvalue()))

        rc, out = run_frames({'$meta': {'restDigests': dict(vnow)}},
                             getter=versioned(detail(sym_w=23)))
        cases.append(('名指し: 版の記録が無ければ、無いと言う',
                      rc == 1 and '記録に Figma の版（restVersion）がありません' in out))

        # --update がハッシュと同じ応答の版を記録する。応答に版が無ければ消す
        rc, out = run_frames(rec, getter=versioned(detail(sym_w=23)),
                             argv=('x', '--update'))
        kept = json.loads(fp.read_text(encoding='utf-8'))['$meta']
        cases.append((f'名指し: --update が版を記録する（rc={rc}）',
                      rc == 0 and kept.get('restVersion') == 'v2'
                      and kept['restDigests'] == record(detail(sym_w=23))))
        rc, out = run_frames(rec, getter=versioned(detail(), ver=None),
                             argv=('x', '--update'))
        kept = json.loads(fp.read_text(encoding='utf-8'))['$meta']
        cases.append(('名指し: 応答に版が無ければ、古い版を新しいハッシュと組にしない',
                      rc == 0 and 'restVersion' not in kept))

        # ── #146（2026-09-25）: exports の出どころが消えていたら言う ──────────
        sd = d / 'scope'; sd.mkdir(exist_ok=True)
        (sd / 'screens-5-6.json').write_text('{}', encoding='utf-8')          # ファイル名から 5:6
        (sd / 'decl.json').write_text(json.dumps({'$meta': {'sourceNodes': ['7:8']}}),
                                      encoding='utf-8')                     # 宣言で 7:8
        (sd / 'tokens.json').write_text('{}', encoding='utf-8')             # 出どころ無し
        scope_file = sd / 'page-scope.json'

        def scope_run(exports, alive):
            scope_file.write_text(json.dumps({'allowed': ['Comp'], 'exports': exports}),
                                  encoding='utf-8')
            asked = []

            def g(u):
                if '&depth=1' in u and '/nodes?' in u:
                    asked.append(u)
                    ids = u.split('ids=')[1].split('&')[0].split(',')
                    return {'nodes': {i: ({'document': {}} if i in alive else None)
                                      for i in ids}}
                return fake_all(u)
            keep8 = (g5['get'], g5['PAGE_SCOPE'])
            g5['get'], g5['PAGE_SCOPE'] = g, str(scope_file)
            try:
                return check_exports(), asked
            finally:
                (g5['get'], g5['PAGE_SCOPE']) = keep8

        ex, asked = scope_run(['./screens-5-6.json', './decl.json', './tokens.json',
                               './ない.json'], alive={'7:8'})
        cases.append(('書き出し: ファイル名の ID が消えていたら名指しする',
                      len(ex['gone']) == 1 and 'screens-5-6.json' in ex['gone'][0]
                      and '5:6' in ex['gone'][0]))
        cases.append(('書き出し: $meta.sourceNodes の ID が在れば通す',
                      not any('decl.json' in x for x in ex['gone'])
                      and ex['checked'] == 2))
        cases.append(('書き出し: 出どころを持たないものは「確かめていない」に数える',
                      ex['unknown'] == ['./tokens.json']))
        cases.append(('書き出し: 載っているのにファイルが無いものを数える',
                      ex['missing'] == ['./ない.json']))
        ex, _ = scope_run(['./screens-5-6.json', './decl.json'], alive={'5:6', '7:8'})
        cases.append(('書き出し: 出どころが全部在れば食い違い 0',
                      ex['gone'] == [] and ex['missing'] == []))
        ex, asked = scope_run(['./tokens.json'], alive=set())
        cases.append(('書き出し: 確かめる対象が無ければ網に聞かない',
                      asked == [] and ex['checked'] == 0))
        g5['PAGE_SCOPE'] = None
        cases.append(('書き出し: page-scope.json が無ければ None（見ていないと言う側へ）',
                      check_exports() is None))

        # main まで通して、消えた出どころが 1 になること
        scope_file.write_text(json.dumps({'allowed': ['Comp'],
                                          'exports': ['./screens-5-6.json']}),
                              encoding='utf-8')
        fp.write_text(json.dumps({'$meta': {'restDigests': dict(fnow)}}), encoding='utf-8')
        (d / 'export.json').write_text(json.dumps({
            '$meta': {'restDigests': dict(now)},
            'componentSets': {'Buttons': {}, 'Header': {}}}), encoding='utf-8')
        keep9 = (g5['get'], g5['FRAMES_EXPORT'], g5['SKIP_PAGES'], g5['PAGE_SCOPE'],
                 g5['EXPORT'], sys.argv)
        g5['FRAMES_EXPORT'], g5['SKIP_PAGES'] = str(fp), []
        g5['PAGE_SCOPE'], g5['EXPORT'], sys.argv = str(scope_file), d / 'export.json', ['x']
        g5['get'] = lambda u: fake_all(u)          # nodes に 5:6 は無い → null 扱い
        try:
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = main()
            out = buf.getvalue()
        finally:
            (g5['get'], g5['FRAMES_EXPORT'], g5['SKIP_PAGES'], g5['PAGE_SCOPE'],
             g5['EXPORT'], sys.argv) = keep9
        cases.append((f'書き出し: 消えた節の書き出しが残っていれば main が 1（rc={rc}）',
                      rc == 1 and '消えた節の書き出しが exports に残っています' in out))

        # 名前で記録した古い書き出し → 比べずに取り直しを求める
        rc, out = run_frames({'$meta': {'restDigests': {'Brand colors': 'a',
                                                        'Effects': 'b'}}})
        cases.append(('画面: 名前で記録した古いハッシュは比べず、取り直しを求める',
                      rc == 1 and '古い形' in out and 'Figma にしか無い' not in out))

        # **画面の書き出しでないものを、画面の書き出しとして読まない**（2026-09-28・FlashEnglish）。
        # 414 の frames.json は `surfaces`（面の色）の記録で、名前だけが frames.json だった
        _surf = {'$meta': {'unit': 'px'}, 'surfaces': {'Header': {'fill': 'x'}}}
        rc, out = run_frames(_surf)
        cases.append((f'画面: 画面の書き出しでないものは読まずに 2（rc={rc}）',
                      rc == 2 and '画面の書き出しに見えません' in out and 'surfaces' in out))
        rc, out = run_frames(_surf, argv=('x', '--update'))
        _after = json.loads(fp.read_text(encoding='utf-8'))
        cases.append((f'画面: --update でも、画面の書き出しでないものには書かない（rc={rc}）',
                      rc == 2 and 'restDigests' not in (_after.get('$meta') or {})
                      and _after.get('surfaces') == _surf['surfaces']))
        rc, out = run_frames(None, frames_path=d / 'ない-frames.json')
        cases.append((f'画面: 設定した書き出しが無ければ 2（rc={rc}）',
                      rc == 2 and 'がありません' in out))

        # 4. framesExport を設定しない案件 → 飛ばす（既存案件を壊さない）。
        # **ただし「見ていません」と必ず言う**（黙って飛ばさない）
        rc, out = run_frames(None, no_config=True)
        cases.append(('画面: 設定が無ければ飛ばすが「見ていません」と言う',
                      rc == 0 and '画面の鮮度: **見ていません**' in out))

        # **名前のずれで打ち切らず、値のずれも出す**（2026-08-21 の退行）
        base2 = {'$meta': {'restDigests': dict(now)},
                 'componentSets': {'Buttons': {}}}          # Header が書き出しに無い
        cases.append(('main: 名前のずれがあっても値を比べる',
                      run_main(base2, moved) == 1))

        # 書き出しが空でも「同じ」と言わない
        cases.append(('main: 書き出しに無いセットがあれば 1',
                      run_main({'$meta': {'restDigests': {}},
                                'componentSets': {}}) == 1))

    # ── read_styles: **網に触らず**通す（ここが一番大きい未通過の塊）──────
    g4 = globals()
    keep4 = {k: g4.get(k) for k in ('get', 'STYLES_EXPORT', 'DESCS_EXPORT',
                                    'SKIP_PAGES', 'PAGE_SCOPE', 'FILE_KEY')}
    try:
        with tempfile.TemporaryDirectory() as td:
            se = Path(td) / 's.json'; de = Path(td) / 'd.json'
            se.write_text('{}', encoding='utf-8'); de.write_text('{}', encoding='utf-8')

            def styles_get(url):
                if 'depth=1' in url:
                    return {'document': {'children': [
                        {'id': '1:1', 'name': 'Comp', 'type': 'CANVAS'}]}}
                return {'nodes': {'1:1': {'styles': {
                    's1': {'name': 'Text/Body', 'styleType': 'TEXT',
                           'description': '  本文  '},
                    's2': {'name': 'Paint/Bg', 'styleType': 'FILL'},
                    's3': {'noName': True},          # 名前が無いものは落とす
                }}}}

            g4['get'] = styles_get
            g4['FILE_KEY'] = 'K'
            g4['SKIP_PAGES'] = []
            g4['PAGE_SCOPE'] = None

            # そろっていなければ **見ない**（None）
            g4['STYLES_EXPORT'] = None; g4['DESCS_EXPORT'] = None
            cases.append(('設定が無いのに読みに行った', read_styles() is None))
            g4['STYLES_EXPORT'] = str(se); g4['DESCS_EXPORT'] = str(Path(td) / 'ない.json')
            cases.append(('**片方が無いのに読みに行った**', read_styles() is None))

            g4['DESCS_EXPORT'] = str(de)
            got = read_styles()
            cases.append(('そろっているのに読まない', got is not None))
            cases.append((f'**説明の前後の空白を落としていない**: {got.get("Text/Body")!r}', got.get('Text/Body') == ('TEXT', '本文')))
            cases.append(('説明が無いスタイルを落とした', got.get('Paint/Bg') == ('FILL', '')))
            cases.append((f'**名前の無いスタイルを拾っている**: {sorted(got)}', len(got) == 2))
    finally:
        for k, v in keep4.items():
            g4[k] = v

    # ── get: トークンが無ければ **手順を出して** 落ちる ────────────────
    keep_tok = os.environ.pop('FIGMA_TOKEN', None)
    try:
        get('https://api.figma.com/v1/files/K')
        cases.append(('**FIGMA_TOKEN が無いのに読みに行った**', False))
    except SystemExit as e:
        cases.append((f'トークン無しの終了コードが 2 でない（{e.code}）', e.code == 2))
    finally:
        if keep_tok is not None:
            os.environ['FIGMA_TOKEN'] = keep_tok

    # ── 鍵を付ける通信の守り（#221）。**にせのサーバーと、にせの値だけ**で見る ──────
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer
    FAKE = 'FAKE-TOKEN-not-real-0003'
    hits = []

    class _Fake(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            hits.append(self.path)
            self.send_response(200)
            self.send_header('Content-Length', '2')
            self.end_headers()
            self.wfile.write(b'{}')

    srv = HTTPServer(('127.0.0.1', 0), _Fake)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    g5 = globals()
    keep5 = g5['FILE_KEY'], os.environ.get('FIGMA_TOKEN'), figma_http.fetch_json
    g5['FILE_KEY'] = 'K'

    def stopped(url):
        """get を呼んで（終了コード, 標準エラー）。例外がそのまま上がったら、その種類を返す。"""
        err = io.StringIO()
        try:
            with contextlib.redirect_stderr(err):
                get(url)
            return 0, err.getvalue()
        except SystemExit as e:
            return e.code, err.getvalue()
        except Exception as e:   # noqa: BLE001
            return f'そのまま上がった（{type(e).__name__}）', err.getvalue()

    # **この節の先は、どれもにせのサーバー（127.0.0.1）です。**守りが壊れていても
    # （get が自分で通信するようになっても）、にせの値が本物の Figma へ届かないようにするためです
    local = f'http://127.0.0.1:{srv.server_port}/v1/files/K'
    cases.append(('自己試験のあいだ、外への通信が塞がっている', figma_http.network_is_closed()))
    try:
        # 1) 通信は部品に渡す（先・鍵・待ち時間の上限）。自分では通信しない
        calls = []
        figma_http.fetch_json = lambda url, tok, timeout: calls.append((url, tok, timeout)) or {'ok': 1}
        os.environ['FIGMA_TOKEN'] = FAKE
        cases.append(('get が、先・鍵・待ち時間の上限を部品に渡している（自分では通信しない）',
                      get(local) == {'ok': 1} and calls == [(local, FAKE, NET_TIMEOUT)] and not hits))
        figma_http.fetch_json = keep5[2]

        # 2) 許可していない先（Figma でないサーバー）へは、鍵を送らない
        rc, text = stopped(local)
        cases.append((f'**許可していない先へ通信しない**（rc={rc}・通信 {len(hits)}）',
                      rc == 2 and not hits and FAKE not in text and '回線の問題ではありません' in text))

        # 3) 鍵の値がおかしいときは、通信の前に 2 で止まる。**値も長さも出さない**
        # 先はにせのサーバーに向ける（守りが壊れていても、にせの値が本物の Figma へ届かないように）
        for label, bad in (('改行', FAKE + '\nX-Evil: 1'), ('末尾の CR', FAKE + '\r'), ('空白', FAKE + ' ')):
            os.environ['FIGMA_TOKEN'] = bad
            rc, text = stopped(local)
            cases.append((f'鍵に{label}があれば、鍵の値が理由だと言って 2 で止まる（rc={rc}）',
                          rc == 2 and '鍵の値' in text))
            cases.append((f'**鍵に{label}があるときの文に、値・長さ・トレースバックを出さない**',
                          FAKE not in text and str(len(FAKE)) not in text and str(len(bad)) not in text
                          and 'Traceback' not in text))
        cases.append((f'鍵の値がおかしいときに通信しない（通信 {len(hits)}）', not hits))

        # 4) 部品の失敗は、どれも 2（確かめられなかった）で受ける
        os.environ['FIGMA_TOKEN'] = FAKE
        # 次にすることの文は3通り。**直せない物（回数の制限・Figma の側の障害・途中で切れた応答）に「直してください」と言わない**
        FIX, LATER, LINE = '上の理由を直してください', '時間を置いて回し直してください', '回線が戻ってから回し直してください'
        for kind, status, word, todo in (
                ('redirect', 302, '読めませんでした', FIX), ('http', 403, '読めませんでした', FIX),
                ('http', 404, '読めませんでした', FIX), ('http', 429, '読めませんでした', LATER),
                ('http', 500, '読めませんでした', LATER), ('http', 503, '読めませんでした', LATER),
                ('broken', None, '読めませんでした', LATER), ('body', None, '読めませんでした', FIX),
                ('request', None, '読めませんでした', FIX), ('unexpected', None, '読めませんでした', FIX),
                ('timeout', None, '繋がりません', LINE), ('network', None, '繋がりません', LINE)):
            def boom(url, tok, timeout, kind=kind, status=status):
                raise figma_http.FigmaHttpError(kind, f'にせの失敗（{kind}）', status=status)
            figma_http.fetch_json = boom
            rc, text = stopped(local)
            cases.append((f'部品の失敗（{kind}・{status}）で、次にすることを取り違えない',
                          [t for t in (FIX, LATER, LINE) if t in text] == [todo]))
            if status in (500, 503):        # 大きすぎる頼み方でも返る。原因を言い切らない（#258）
                cases.append((f'{status} の原因を言い切らない', '設定の間違いではありません' not in text and '大きすぎないか' in text))
            cases.append((f'部品の失敗（{kind}・{status}）を 2 で受ける（rc={rc}）',
                          rc == 2 and f'にせの失敗（{kind}）' in text and word in text and FAKE not in text
                          and not hits))
    finally:
        figma_http.fetch_json = keep5[2]
        g5['FILE_KEY'] = keep5[0]
        if keep5[1] is None:
            os.environ.pop('FIGMA_TOKEN', None)
        else:
            os.environ['FIGMA_TOKEN'] = keep5[1]
        srv.shutdown()
        srv.server_close()

    # **--direct は、直接読み取りの結果で決まる**（#205）。依頼が無い・設定が無いのに合格にしない
    import figma_direct
    keep6, keep_argv = figma_direct.main, sys.argv
    try:
        for want in (0, 1, 2):
            asked = []
            figma_direct.main = lambda argv, w=want: asked.append(argv) or w
            sys.argv = ['x', '--config', 'conf.json', '--direct']
            cases.append((f'--direct の終了コードをそのまま返す（{want}）',
                          _check() == want and asked == [['check', '--config', 'conf.json']]))
        for argv in (['x', '--direct'], ['x', '--direct', '--config']):
            sys.argv = argv
            with contextlib.redirect_stderr(io.StringIO()):
                cases.append(('--direct に --config が無ければ 2', _check() == 2))
    finally:
        figma_direct.main, sys.argv = keep6, keep_argv

    ng = [name for name, ok in cases if not ok]
    print(f'[figma_freshness] selftest {len(cases) - len(ng)}/{len(cases)} 件パス')
    for name in ng:
        print(f'  NG: {name}', file=sys.stderr)
    return 1 if ng else 0


#: 旧名。案件の入口が `selftest()` を呼んでいる場合のため残す（2026-09-02）。
#: 他の道具は self_test / --self-test なので、そちらへそろえた
#: （名前が違うせいで stage_check の網羅の測定から漏れていた）
selftest = self_test


def load_config(path) -> None:
    """設定ファイルから案件固有の値を入れる（2026-09-02 新設）。

    それまで案件の入口は**テンプレートのソースを文字列置換**して動かしていた。
    テンプレートの1行を直すと入口が黙って壊れる形なので、設定で渡せるようにした。
    **旧方式の入口はそのまま動く**（モジュール変数を直に差し替えているため）。

        {
          "export": "../design-systems/<名前>/figma/components.json",
          "fileKey": "...",
          "pageScope": "design/figma/page-scope.json",
          "stylesExport": "design/figma/styles.json",
          "descsExport": "design/figma/descriptions.json",
          "variablesExport": "../design-systems/<名前>/figma/variables.json"
        }
    """
    g = globals()
    conf = json.loads(Path(path).read_text(encoding='utf-8'))
    base = Path(path).resolve().parent
    # **設定と案件の根を覚えておく。**関係の判定（#138）で対応表を引くのに要る
    g['CONFIG'] = conf
    g['PROJECT_ROOT'] = base.parent
    if conf.get('export'):
        g['EXPORT'] = (base / conf['export']).resolve()
    if conf.get('fileKey'):
        g['FILE_KEY'] = conf['fileKey']
    if conf.get('skipPages') is not None:
        g['SKIP_PAGES'] = conf['skipPages']
    for key, var in (('pageScope', 'PAGE_SCOPE'), ('stylesExport', 'STYLES_EXPORT'),
                     ('descsExport', 'DESCS_EXPORT'), ('framesExport', 'FRAMES_EXPORT'),
                     ('variablesExport', 'VARIABLES_EXPORT')):
        if conf.get(key):
            g[var] = (base / conf[key]).resolve()
    require_configured()


def require_configured(*names: str) -> None:
    """**テンプレートのままなら 2 で止める**（2026-09-19・PlantTalk で踏んだ）。

    実害: `--config` を渡さずに呼ぶと、この確認を通らずに
    `EXPORT.read_text()` へ進み、`{{書き出しのパス…}}` という名前の
    ファイルを開こうとして **FileNotFoundError の traceback** になった。

    traceback は「確かめたうえで違反」にも「確かめられなかった」にも
    読めない。**未設定は 2（確かめられなかった）**であって、1 ではない。

    そのうえ、この段は「FIGMA_TOKEN が環境に無い」という**事実と違う理由**で
    保留されていた。トークンはあり、未設定だったのは道具のほうだった。
    設定漏れが設定漏れとして出ないと、理由が別のものにすり替わる。

    **使う変数だけを見る。**最初は一律に両方見たが、それだと self-test が
    落ちた（56/56 パス → 2）。self-test は `get` を差し替えるので
    `FILE_KEY` を使わず、雛形のまま `main()` を呼ぶのが正しい。
    一律に見る確認は、**使わない設定の不足で落ちる**。
    EXPORT は読む直前、FILE_KEY は実際に通信する `get()` で見る。
    """
    g = globals()
    pairs = (('EXPORT', 'export'), ('FILE_KEY', 'fileKey'))
    if names:
        pairs = tuple(x for x in pairs if x[0] in names)
    for var, label in pairs:
        v = str(g[var])
        if '{{' in v:
            print(f'設定に {label} がありません（テンプレートのままです）: {v}',
                  file=sys.stderr)
            print('  案件の設定ファイルを --config で渡してください。'
                  '例: --config design/figma-freshness.json', file=sys.stderr)
            raise SystemExit(2)


def has_token() -> int:
    """トークンが**在るかどうかだけ**を言う（2026-09-04 新設・#15）。

    実害（FlashEnglish・2026-09-03）: 「入れてから再実行してください」と
    言われた AI が、入ったかを確かめようとしてシェルを書きました。

        echo "${FIGMA_TOKEN:+あり}${FIGMA_TOKEN:-なし}"

    `:+` と `:-` を並べたので、**設定されているときは「あり」に続けて値そのものが
    出ます。** トークンがセッションの出力に残りました。

    **書き間違いですが、書かせているのは道具の案内です。** 確かめ方が用意されて
    いないので、その場でシェルを書きます。**ここが用意されていれば書きません。**

    値には触りません。長さも出しません。
    """
    v = os.environ.get('FIGMA_TOKEN')
    if v and v.strip():
        print('FIGMA_TOKEN: あり')
        return 0
    print('FIGMA_TOKEN: なし')
    print('  `source ~/.claude/.env` を実行してください。'
          '**値を出力しないでください。**')
    return 1


VOCAB = Path(__file__).resolve().parent.parent / "vocab" / "figma-properties.json"


def vocab_names(doc):
    """読むべきプロパティの一覧から、**API の名前**を全部拾う。

    分類ごとの入れ子で、`padding` のように1つの見出しが `api` 欄で
    `paddingLeft / paddingRight / …` を束ねていることがある。
    """
    out = set()
    for k, v in doc.items():
        if k.startswith('$') or not isinstance(v, dict):
            continue
        for name, body in v.items():
            if not isinstance(body, dict):   # 分類の説明（note）。プロパティではない
                continue
            out.add(name)
            if body.get('api'):
                out |= set(re.findall(r'[A-Za-z][A-Za-z0-9]*', str(body['api'])))
    return out


def official_problems(doc, names) -> list:
    """**一覧を、Figma の公式の型定義の控えと突き合わせる**（2026-12-23）。問題の文の一覧を返す。

    ハッシュの項目との突き合わせだけでは、**どちらにも無いプロパティは見えません。**実測で作った一覧には、
    案件が使っていない物（グリッドの配置・文字の飾り など）が載らず、「読めていない」の数にも入って
    いませんでした。公式の一覧にある物は、**読むべき一覧か「$読まない」（理由つき）のどちらかに必ず置きます。**
    """
    official = (doc.get('$公式の型定義') or {}).get('properties')
    if not isinstance(official, dict) or not official:
        return ['公式の型定義の控え（$公式の型定義 の properties）がありません。'
                '**一覧に穴が無いかを確かめられません**']
    skip = {k: v for k, v in (doc.get('$読まない') or {}).items() if not k.startswith('$')}
    out = []

    def say(names_, text):
        if names_:
            out.append(f'{text}: ' + ' / '.join(sorted(names_)))
    say(set(official) - names - set(skip), '**公式の型定義にあるのに、一覧にも「$読まない」にも無い**プロパティ')
    say(names & set(skip), '一覧と「$読まない」の両方にあるプロパティ（どちらかにしてください）')
    say(set(skip) - set(official), '「$読まない」にあるのに、公式の型定義に無いプロパティ（消えたか、つづりの違い）')
    say({k for k, v in skip.items() if not str(v or '').strip()}, '「$読まない」に理由が無いプロパティ')
    unknown, values, empty = set(), [], set()
    for group, body in doc.items():
        if group.startswith('$') or not isinstance(body, dict):
            continue
        for k, b in body.items():
            if not isinstance(b, dict):
                continue
            if k not in official and not b.get('api') and not b.get('source'):
                unknown.add(k)
            have = {x.strip() for x in str(b.get('values') or '').split('/')} - {''}
            want = {x.strip() for x in str(official.get(k) or '').split('/')} - {''}
            if want and have != want:
                values.append(f'{k}（公式: {" / ".join(sorted(want))}）')
            # 真偽と数（true / false・0 / 1）は、公式の側でも値の一覧にならない
            if k in official and not want and any(re.fullmatch(r'[A-Z][A-Z0-9_]*', x) for x in have):
                empty.add(k)
    say(unknown, '公式の型定義に無いプロパティ（消えたか、つづりの違い。別の読み方なら source に書く）')
    say(values, '取りうる値が公式の型定義と違うプロパティ')
    say(empty, '取りうる値があるのに、公式の型定義の控えが空のプロパティ（型定義を読めていないと、値が増えても気づけません）')
    return out


def typings_check(path, write=False) -> int:
    """取ってきた公式の型定義と、一覧に入っている控えを比べる（外への通信はしない）。"""
    try:
        doc = json.loads(VOCAB.read_text(encoding='utf-8'))
        now = {k: ' / '.join(v) for k, v in
               _figma_typings.node_properties(Path(path).read_text(encoding='utf-8')).items()}
    except (OSError, ValueError) as e:       # 壊れた JSON・読めない型定義も ValueError
        print(f'公式の型定義と比べられません: {e}', file=sys.stderr)
        return 2
    kept = (doc.get('$公式の型定義') or {}).get('properties') or {}
    diff = ([f'増えた: {k}' + (f'（{now[k]}）' if now[k] else '') for k in sorted(set(now) - set(kept))]
            + [f'消えた: {k}' for k in sorted(set(kept) - set(now))]
            + [f'値が変わった: {k}（{kept[k]} → {now[k]}）' for k in sorted(set(now) & set(kept)) if now[k] != kept[k]])
    print(f'公式の型定義のプロパティ: {len(now)} 個 / 控え {len(kept)} 個 / 違い {len(diff)} 件')
    for d in diff:
        print(f'  - {d}')
    if diff and write:
        doc.setdefault('$公式の型定義', {}).update(
            {'取った日': __import__('datetime').date.today().isoformat(),
             'sha256': hashlib.sha256(Path(path).read_bytes()).hexdigest(), 'properties': now})
        VOCAB.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
        print('  控えを新しくしました（version は手で書いてください）。--vocab-check が、振り分けの要る物を言います。')
        return 0
    return 1 if diff else 0


def vocab_check() -> int:
    """**2つの一覧を突き合わせる**（2026-09-06 新設・#86）。

    Figma のプロパティの一覧が2か所にあります——`vocab/figma-properties.json`
    （読むべきプロパティ）と、この道具の `DIGEST_FIELDS`（画面のハッシュに入れる項目）。
    **どちらも手書きで、突き合わせがありませんでした。**

    `gen_notcaptured.py` は「器が読んでいるキー」を器のソースから導きますが、
    その**分母（vocab の一覧）は 2026-08-20 の棚卸しで固定された手書き**です。
    一覧に穴があると「読めていない0件」が嘘になります（2026-09-04 に
    `itemReverseZIndex` で実際に起きた）。**ハッシュの項目が足りなくてもハッシュは計算できる**ので、
    鮮度検査は緑のまま穴が開きます。
    """
    if not VOCAB.exists():
        print(f'読むべきプロパティの一覧がありません: {VOCAB}', file=sys.stderr)
        return 2
    try:
        doc = json.loads(VOCAB.read_text(encoding='utf-8'))
    except (OSError, json.JSONDecodeError) as e:
        print(f'一覧が読めません: {VOCAB}: {e}', file=sys.stderr)
        return 2
    names = vocab_names(doc)
    if not names:
        print(f'一覧からプロパティを1つも読めません: {VOCAB}\n'
              f'  **0件は「穴なし」ではなく「見ていない」です。**', file=sys.stderr)
        return 2
    meta = doc.get('$meta') or {}
    problems = []
    by = str(meta.get('reviewBy') or '')
    if not by:
        problems.append('$meta に reviewBy がありません（**期限が無いと誰も棚卸しに戻りません**）')
    elif by < __import__('datetime').date.today().isoformat():
        problems.append(f'棚卸しの期限が過ぎています（reviewBy: {by}）。'
                        f'一覧に穴が無いか見直してください')
    only_digest = [x for x in DIGEST_FIELDS if x not in names]
    if only_digest:
        problems.append('**ハッシュに入れているのに、読むべき一覧に無い**プロパティ: '
                        + ' / '.join(only_digest)
                        + '\n    一覧が分母なので、ここに無いものは'
                          '「読めていない」の数にも入りません')
    problems += official_problems(doc, names)
    print(f'プロパティの一覧: {len(names)} 個 / ハッシュの項目 {len(DIGEST_FIELDS)} 個'
          f'（棚卸しの期限 {by or "なし"}）')
    if problems:
        print('読むべきプロパティの一覧に穴があります:', file=sys.stderr)
        for m in problems:
            print(f'  - {m}', file=sys.stderr)
        return 1
    print('  OK: ハッシュの項目と、公式の型定義のプロパティは、すべて一覧か「$読まない」にあります。')
    return 0



from _worktree import changed_files as _changed_files  # noqa: E402  共通の部品（#147 と同じ読み方）


def impl_paths(value) -> list:
    """対応表の `impl` から、実装ファイルのパスだけを取り出す。**書き方は案件で違う。**

    3 案件の component-map.json を読んで確かめた形（2026-09-28）:
      PlantTalk・aub: `"Sources/…/ChipsGroups.swift#ChipsGroups"`（パス＋クラス）
      FlashEnglish: `[{"path": "lib/…/app_scaffold_parts.dart", "class": "ButtonsMIcon"}]`
      ひな形: `["AppButtonL"]`（クラス名だけ。**パスが無いので、どのファイルか分からない**）
    """
    out = []
    for x in (value if isinstance(value, list) else [value]):
        if isinstance(x, dict):
            p = x.get('path') or x.get('file')
        elif isinstance(x, str) and '#' in x:
            p = x.split('#', 1)[0]
        elif isinstance(x, str) and '/' in x:
            p = x                 # パスだけ（クラス名は `/` を含まない）
        else:
            p = None
        if isinstance(p, str) and p.strip():
            out.append(p.strip())
    return out


def relatedness(names, cfg, root):
    """変わったセットが、**いまの作業と関係があるか**を返す。返り値は（分け方, 注記）。

    実害（FlashEnglish・2026-09-24・#138）: 作業を終えて push したら、
    **今回の作業と無関係な 4 セット**で止まりました。すでに 2 コミット積んだ後で、
    取り直し・生成し直し・カタログ作り直しに **約 25 分**かかっています。

    **「どれが無関係か」が分かれば、いま直すか後回しにするかを選べます。**
    対応表（component-map.json）でセット名から実装ファイルを引き、
    そのファイルにいま手を入れているかで分けます。

    **分からないものは「不明」と言います。**「無関係」と決めつけません。

    **2026-09-28 に作り直しました。**9/24 の版は、どの案件にも無い形の対応表
    （`componentSets: {名前: {impl}}`）を前提にしていたため、FlashEnglish では
    **32 件すべてが「不明」**でした（実物は `components: [{figma, impl}]` の一覧）。
    self-test も自分で作った同じ形で試していたので、通っていました。
    """
    mp = cfg.get('componentMap')
    if not mp:
        return {}, None
    path = Path(root) / mp
    unknown = {n: '不明' for n in names}
    try:
        table = json.loads(path.read_text(encoding='utf-8'))
    except OSError:
        return unknown, f'対応表（{mp}）を読めません。関係は分かりません'
    except ValueError:
        return unknown, f'対応表（{mp}）が JSON として壊れています。関係は分かりません'
    rows = table.get('components') if isinstance(table, dict) else None
    if not isinstance(rows, list):
        return unknown, (f'対応表（{mp}）に components の一覧がありません。'
                         '形が読めないので、関係は分かりません')
    by_name: dict = {}
    for row in rows:
        if isinstance(row, dict) and isinstance(row.get('figma'), str):
            by_name.setdefault(row['figma'], []).extend(impl_paths(row.get('impl')))
    touched, complete = _changed_files(root)
    out = {}
    for n in names:
        paths = by_name.get(n) or by_name.get(original_name(n)) or []     # 同じ名前の部品は `名前#ID`（#239）
        if not paths:
            out[n] = '不明'
        elif any(t == f or t.endswith('/' + f) or f.endswith('/' + t)
                 for f in paths for t in touched):
            # **パスの区切りまで見る**（2026-09-28）。末尾の文字だけで比べていたため、
            # 頭の欠けたパス（`ib/chip.dart`）でも一致してしまい、読み違いが隠れていた。
            # `t.endswith('/' + f)` は、案件が git の根より下にあるとき（QnD の site/）のため
            out[n] = '作業中'
        else:
            out[n] = '無関係' if complete else '不明'
    note = None if complete else ('いま手を入れているファイルを git で見られませんでした。'
                                  '触っていないように見えるものも「不明」にしています')
    return out, note


def print_relatedness(names, cfg, root):
    rel, note = relatedness(names, cfg, root)
    if not rel:
        return
    away = [n for n, v in rel.items() if v == '無関係']
    print()
    print('  いまの作業との関係:')
    for n in names:
        print(f'    {rel.get(n, "不明")}  {n}')
    if note:
        print(f'  {note}')
    if away:
        print(f'  **{len(away)} セットは、いま触っているファイルと関係がありません。**')
        print('  いま取り直すか、宣言して後回しにするかを選べます。')


def main() -> int:
    rc = _check()
    # **`--notice` は報せだけ**（#138）。確かめて見つかったずれ（1）を 0 にします。
    # 9/24 の版は見出しに「止めません」と書いただけで、**終了コードは 1 のまま**でした
    # （FlashEnglish が 2026-09-28 に rc=1 を実測して判明。試験がありませんでした）。
    # **確かめられなかった（2）は 2 のまま**です。0 は「確かめて通った」の意味なので、
    # 見ていないのに 0 は返しません
    if rc == 1 and '--notice' in sys.argv:
        return 0
    return rc


def _check() -> int:
    if '--selftest' in sys.argv or '--self-test' in sys.argv:
        with figma_http.closed_network():   # にせの鍵が、環境のプロキシへ向かわないように
            return self_test()
    if '--vocab-check' in sys.argv:
        if '--typings' in sys.argv:
            i = sys.argv.index('--typings') + 1
            if i >= len(sys.argv):
                print('--typings に、取ってきた plugin-api.d.ts の場所を渡してください', file=sys.stderr)
                return 2
            return typings_check(sys.argv[i], write='--write-official' in sys.argv)
        return vocab_check()
    if '--has-token' in sys.argv:
        return has_token()
    if '--direct' in sys.argv:
        # **鍵を使わない読み取りの結果で確かめる**（#205・2026-12-23）。版の番号は保証しない
        import figma_direct
        if '--config' not in sys.argv[:-1]:
            print('--direct には --config が要ります', file=sys.stderr)
            return 2
        return figma_direct.main(['check', '--config', sys.argv[sys.argv.index('--config') + 1]])
    if '--config' in sys.argv:
        load_config(sys.argv[sys.argv.index('--config') + 1])
    update = '--update' in sys.argv
    require_configured('EXPORT')
    doc = json.loads(EXPORT.read_text(encoding='utf-8'))
    saved = (doc['$meta'].get('restDigests') or {})
    now = read_sets(doc['$meta'].get('同名の部品'))

    # **名前の照合を先にする。** ハッシュだけ見ていると「書き出しに無いセット」を
    # 見落とす（2026-08-21 実測: 初回の実行で Slider が書き出しに無く、
    # ProgressCircular / ProgressLinear / Progress/Circular/BuildingBlocks は
    # Figma 側の名前が Charts/Pie / Progress / Charts/Pie/BuildingBlocks に
    # 変わっていた。書き出しの $meta は「全量 24 set」と言っていた）。
    excluded = set(doc['$meta'].get('excluded') or {})
    # **単体 component も書き出し側に数える**（2026-09-02 に aub から回収）。
    # componentSets だけを見ていたため、Header / Footer / BottomNavigation /
    # EmptyStates が書き出しにあるのに「Figma にしか無い」と報告されていた
    exported = (set(doc['componentSets'])
                | set(doc.get('singleComponents') or {}) | excluded)
    d = compare(saved, now, exported, excluded)
    only_figma, only_export = d['onlyFigma'], d['onlyExport']
    if only_figma or only_export:
        print('**書き出しと Figma でセットの名前が食い違っています。**')
        if only_figma:
            print(f'  Figma にしか無い: {", ".join(only_figma)}')
            print('    → 書き出しを取り直すか、$meta.excluded に理由つきで宣言する')
        if only_export:
            print(f'  書き出しにしか無い: {", ".join(only_export)}')
            print('    → Figma 側で名前が変わった／消えた可能性。**推測で直さず確認する**')
        print()
        # **ここで止めない。** 名前の食い違いを報告した時点で終わっていたため、
        # **値の変化まで一度も比べていませんでした**（2026-08-21 実測）。
        # Waveform が増えた件で止まり、同じ回に変わっていたトグルの
        # エフェクトスタイル（Selected=True が InnerShadow/Neutral/Subtle へ）を
        # 検出できず、ユーザー指摘で気づいた。名前と値は別の話。
        name_drift = True
    else:
        name_drift = False

    # **スタイルの鮮度**（2026-09-02 に aub-familywalk から回収）。
    # component set だけを見ていると、**スタイルの名前や説明が変わっても黙る**。
    # 設定が無ければ「見ていない」と表示する（黙って飛ばさない）。
    style_ng = []
    st = read_styles()
    if st is None:
        print('スタイルの鮮度: **見ていません**'
              '（STYLES_EXPORT / DESCS_EXPORT が設定されていません）')
    else:
        style_ng = compare_styles(st)
        if style_ng:
            print(f'**スタイルが書き出しと食い違っています（{len(style_ng)}件）:**')
            for m in style_ng:
                print(f'  - {m}')
            print()
        else:
            print(f'スタイルの鮮度: 使われている {len(st)} 件の名前と説明が一致')

    # **画面の鮮度**（2026-09-04 新設・#25）。部品は安定し、画面は動く。
    frame_ng, frame_unseen = [], []
    frame_problem = frames_export_problem()
    # **読めないと決まったら読まない**（判定を 1 か所にする。--update の書き込みも fr で決まる）
    fr = None if frame_problem else read_frames()
    if frame_problem:
        print(f'画面の鮮度: **見ていません**（{frame_problem}）。\n'
              '  画面の書き出しでなければ、設定から framesExport を外してください。'
              '**別の記録に画面のハッシュを書き込まないため、--update でも書きません**')
    elif fr is None:
        print('画面の鮮度: **見ていません**（framesExport が設定されていません）。\n'
              '  **画面側の Figma の変更を、こちらから知る手段がない状態です。**')
    else:
        frame_ng, fdoc = compare_frames(fr)
        frame_unseen = unseen_frames(fr, fdoc)
        if frame_ng:
            print(f'**画面が書き出しと食い違っています（{len(frame_ng)}件）:**')
            for m in frame_ng:
                print(f'  - {m}')
            print()
        if frame_unseen:
            # **見ていないのに「一致」と言わない**（#143）
            print(f'**書き出しにある画面のうち {len(frame_unseen)} 枚を、この検査は見ていません'
                  f'**（見えたのは {len(fr)} 枚）:')
            for m in frame_unseen[:8]:
                print(f'  - {m}')
            if len(frame_unseen) > 8:
                print(f'  ほか {len(frame_unseen) - 8} 枚')
            print('  Figma で画面が SECTION・GROUP の中や、参照してよいページの外に'
                  'あるかもしれません。**見ていない画面の鮮度は分かりません。**')
            print()
        elif not frame_ng:
            print(f'画面の鮮度: {len(fr)} 枚が一致')

    # **書き出しの出どころ**（#146・2026-09-25）。消えた節の書き出しを正として読まない
    export_ng = []
    ex = check_exports()
    if ex is None:
        print('書き出しの出どころ: **見ていません**（page-scope.json の exports がありません）')
    else:
        export_ng = ([f'消えた節の書き出しが exports に残っています: {g}' for g in ex['gone']]
                     + [f'exports に載っているのにファイルがありません: {m}'
                        for m in ex['missing']])
        if export_ng:
            print(f'**書き出しの一覧（exports）が Figma と食い違っています（{len(export_ng)}件）:**')
            for m in export_ng:
                print(f'  - {m}')
            print('  消えた節の書き出しは exports から外すか、取り直してください。'
                  '**古い写しを正として読まないため**')
            print()
        elif ex['checked']:
            print(f'書き出しの出どころ: {ex["checked"]} 件が Figma に在る')
        if ex['unknown']:
            # 黙って飛ばさない。ただし部品や色の書き出しはファイル全体が出どころなので、
            # ここで 2 にはしない（毎回 2 になり、誰も読まなくなる）
            print(f'書き出しの出どころ: {len(ex["unknown"])} 件は出どころのノードを持たないので'
                  f'確かめていません（{", ".join(ex["unknown"])}）。'
                  '節から取った書き出しなら $meta.sourceNodes に ID を書くと見ます')

    if update:
        # 画面のハッシュも同じときに記録する（**別々に更新すると片方だけ古くなる**）
        if fr is not None:
            fdoc.setdefault('$meta', {})['restDigests'] = dict(sorted(fr.items()))
            fdoc['$meta']['restDigests とは'] = (
                'REST API で読んだ**画面ごと**のハッシュ（tools/figma_freshness.py が'
                '計算・更新する）。画面が動いたことに気づくためだけの値で、'
                '内容の正は Plugin API の書き出し本体')
            # **ハッシュと同じ応答の版を記録する**（2026-09-28）。画面が動いたとき、
            # この版と読み比べて、どのノードの何が変わったかを名指しする。
            # 応答に版が無ければ消す（古い版を新しいハッシュと組にしない）
            if FRAME_SOURCE.get('version'):
                fdoc['$meta']['restVersion'] = FRAME_SOURCE['version']
                fdoc['$meta']['restVersion とは'] = (
                    'restDigests を計算したときの Figma の版（tools/figma_freshness.py が'
                    '記録する）。画面が動いたとき、この版の画面と読み比べて、'
                    'どのノードの何が変わったかを名指しする')
            else:
                fdoc['$meta'].pop('restVersion', None)
                fdoc['$meta'].pop('restVersion とは', None)
            Path(FRAMES_EXPORT).write_text(
                json.dumps(fdoc, ensure_ascii=False, indent=1) + '\n',
                encoding='utf-8')
            print(f'画面のハッシュを更新しました（{len(fr)} 枚）')

        # **取り直し忘れを拒む。** Figma が動いているのに書き出し本体が
        # 前回の --update から1バイトも変わっていないなら、Plugin API の
        # 取り直しを忘れています（2026-08-21 の監査）。
        moved = bool(d['added'] or d['removed'] or d['changed'])
        same_body = doc['$meta'].get('bodyHash') == body_hash(doc)
        if moved and same_body and '--force' not in sys.argv:
            print(
                '**書き出し本体を取り直していません。**\n'
                f'  Figma は動いています（変わった: {", ".join(d["changed"]) or "なし"}'
                f' / 増えた: {", ".join(d["added"]) or "なし"}'
                f' / 消えた: {", ".join(d["removed"]) or "なし"}）\n'
                '  なのに components.json の componentSets は前回の --update から'
                '変わっていません。\n'
                '  先に design/figma_export_components.js で書き出しを取り直し、'
                'design/figma_pack_components.py --write で差し込んでください。\n'
                '  次の場合だけ --force を付けます:\n'
                '    - 本体を変えなくてよいと分かっている\n'
                '    - **ハッシュの作り方（node_digest）を変えた**ので全件動いた\n'
                '      （2026-08-22 に id → 名前へ変えたときがこれ）',
                file=sys.stderr)
            return 2
        doc['$meta']['bodyHash'] = body_hash(doc)
        doc['$meta']['bodyHash とは'] = (
            '書き出し本体（componentSets）の sha256 の先頭12桁。'
            '**取り直し忘れを拒むためだけの値。** Figma が動いているのに'
            'ここが前回の --update から変わっていなければ、Plugin API の'
            '取り直しを忘れている（2026-08-21 の監査で追加）')
        doc['$meta']['restDigests'] = dict(sorted(now.items()))
        doc['$meta']['restDigests とは'] = (
            'REST API で読んだセットごとのハッシュ（design/figma_freshness.py が'
            '計算・更新する）。**Figma が変わったことに気づくためだけの値**で、'
            '内容の正は Plugin API の書き出し本体。'
            '色・余白・並び・文字の寄せを見て、座標は見ない')
        EXPORT.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + '\n',
                          encoding='utf-8')
        print(f'ハッシュを更新しました（{len(now)} セット）')
        if frame_problem:
            print(f'**画面のハッシュは記録していません**（{frame_problem}）', file=sys.stderr)
            return 2
        return 0

    if not saved:
        print('ハッシュがまだ記録されていません。'
              '書き出しを取り直した直後に --update を実行してください')
        return 1

    added, removed, changed = d['added'], d['removed'], d['changed']
    # **見えないものを毎回はっきり言う**（2026-08-22 の監査での是正）。
    # この検査は REST だけで完結させているので、**変数の値**は読めません
    # （`/variables/local` は Enterprise 限定）。今日、ユーザーが3つの変数の
    # 色を変えたのに「Figma は書き出しと同じです」と言ってしまいました。
    print('この検査が見ていないもの: **変数の値**'
          '（REST では読めません）。色やサイズの変数を変えたと言われたら、'
          'design/figma_export_variables.js を回して '
          'design/figma_pack_variables.py で差分を見てください')

    if not (added or removed or changed):
        if name_drift or style_ng or frame_ng or export_ng:
            what = []
            if name_drift:
                what.append('名前の食い違い')
            if style_ng:
                what.append(f'スタイルのずれ {len(style_ng)}件')
            if frame_ng:
                what.append(f'画面のずれ {len(frame_ng)}件')
            if export_ng:
                what.append(f'書き出しの一覧のずれ {len(export_ng)}件')
            print(f'値は書き出しと同じです（{len(now)} セット）。'
                  f'**{" と ".join(what)}が残っています**（上の報告を見る）')
            return 1
        if frame_unseen:
            print(f'部品は書き出しと同じです（{len(now)} セット）が、'
                  f'**画面 {len(frame_unseen)} 枚を見ていません。**確かめられなかったので 2 で返します')
            return 2
        if frame_problem:
            print(f'部品は書き出しと同じです（{len(now)} セット）が、'
                  f'**画面の書き出しを読めていません**（{frame_problem}）。2 で返します')
            return 2
        print(f'Figma は書き出しと同じです（{len(now)} セット'
              + (f' / スタイル {len(st)} 件' if st else '')
              + (f' / 画面 {len(fr)} 枚' if fr else '') + '）')
        return 0

    notice = '--notice' in sys.argv
    head = ('**Figma が書き出しより新しくなっています。**'
            + ('（**報せです。ここでは止めません**）' if notice else ''))
    print(head)
    for label, names in (('変わった', changed), ('増えた', added), ('消えた', removed)):
        if names:
            print(f'  {label}: {", ".join(names)}')
    print_relatedness(list(changed) + list(added) + list(removed), CONFIG, PROJECT_ROOT)
    print()
    print('取り直し方: ~/.claude/skills/mobile-harness-setup/references/'
          'figma-fullexport.md の手順で書き出し直し、')
    print('            そのあと python3 design/harness/tools/figma_freshness.py --config design/figma-freshness.json --update')
    return 1


if __name__ == '__main__':
    raise SystemExit(main())
