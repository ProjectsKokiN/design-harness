#!/usr/bin/env python3
"""検査の段を、時間切れつきで回す（#174）。同じ段を続けて回して、たまに落ちるかも見る（#178）。
段の結果を「通過・不合格・未実施・中断」の4つに分けて控える（#240・#225）。

使い方:
    stage_run.py --name <段の名前> [--timeout 秒] -- <コマンド...>
    stage_run.py --name <段の名前> --repeat 20 [--timeout 秒] -- <コマンド...>
    stage_run.py --name <段の名前> --needs dir:web/node_modules::"cd web && npm ci" \\
                 --after "組み立て" --result-file <控え> -- <コマンド...>
    stage_run.py --name <段の名前> --preflight --needs ... -- <コマンド...>   # 回さずに準備だけ見る

**時間切れは「確かめられなかった（2）」です。** 止まった段は何も確かめていないので、
違反（1）とは分けます。止めるときは、段が起こした子のプロセスもまとめて止めます
（窓を出さない Chrome が残ると、次の段や次の push まで巻き込むため）。

実害（2026-10-24・portfolio）: 画面を測る段が 20 分以上止まり、verify.sh に時間切れが
無かったので、push も公開も黙って止まった。呼ぶ側を perl の alarm で包んで逃げていた。

--repeat は「たまに落ちる」を見つける。**1回でも落ちたら違反（1）**として、何回目に
落ちたかを出す。たまに落ちる検査は、本当の失敗を「またか」で見過ごさせる（#178）。

## 結果の4つの区別（#240・#225・2026-12-23）

実害（2026-12-16〜17・文科省の案件）: 原本の PDF を使う段が、置き場の環境変数が無いと
echo だけで終わり、**通った段と同じ表示・同じ終了コード0**になった。合流前の確認から
黙って抜けていた。別の日には、検査用のコピーに node_modules が無くて組み立てが落ち、
**そこから先の18段が全部落ちた**（コードの問題かどうか判断できず、30分回し直した）。

    状態      意味                                    終了コード
    pass      通過（確かめて合格）                    0
    fail      不合格（確かめて違反。コード上の問題）  段が返したコードのまま（1 など）
    not_run   未実施（確かめていない）                2
    aborted   中断（環境が理由で途中で止めた）        2

**終了コードの約束（0・1・2）は変えていません。**未実施と中断はどちらも 2 のままなので、
終了コードを読む呼び出し元（verify.sh の step・not_yet_check.py）は今までどおり動きます。
4つの区別と理由は、`--result-file`（無ければ環境変数 HARNESS_RESULT_FILE）に、1段1行の
JSON で控えます。控えを読んでまとめるのは `stage_result.py` です。

未実施になるのは次のときです（控えの `reason`）。

    missing        準備不足。`--needs` に書いた物が無い。**コマンドは回しません**
    blocked        前提の段（`--after`）が通っていない。**コマンドは回しません**
    stage_said     段が自分で「確かめられなかった（2）」を返した
    self_reported  段が終了コード 0 で終わったが、一部を確かめていないと自分で書いた（下）
    bad_report     段が終了コード 0 で終わったが、申告のファイルに読めない行があった（下）
    cannot_start   コマンドを始められなかった（入っていない・実行できない）
    bad_args       この道具の呼び方が違う（回すコマンドが無い など）

中断になるのは次のときです（#248・#247・2026-12-23）。**どれも環境が理由で、コードの問題とは
数えません。**

    timeout        時間切れ
    interrupted    止める合図（SIGTERM・SIGINT・SIGHUP）を受けた。呼び出し元が居なくなった
    disk_low       空き容量が、案件の宣言より少ない。**コマンドは回しません**
    disk_full      段が「確かめられなかった（2）」で終わったあと、空き容量が宣言を下回っていた
    port_conflict  検査用のサーバーのポートで、ほかの誰かが答えている。**コマンドは回しません**
    server_died    段の途中で、検査用のサーバーが自分の物として答えなくなった（落ちた・止められた・
                   同じポートをほかの誰かが取った）。**段が 0 を返しても、通過にしません**
    env_reported   段が自分で「環境の理由で止めた」と書いた（下）
    killed         段が、外からの合図（SIGTERM・SIGINT・SIGHUP・SIGKILL）で止まったか、シェル越しの同じ番号
                   （128 + 番号）で終わった。後の方は、段が自分で返した番号かもしれない。止まる前に違反を書いていれば
                   不合格のまま。段の中身の異常終了（SEGV・ABRT など）は、ここに入れない。
                   **終了コードは 2 にせず段のまま**（宣言で関門を通さないため）

**段が違反（1 など、0 と 2 以外。上の `killed` を除く）を返したら、環境に何があっても不合格のままです**（2026-12-23）。
サーバーが止まっていた・空きが宣言を下回っていた・段が環境の理由も書いた、は添え書きにします
（控えの `env_notes`）。違反を中断（2）に変えると、期限つきの宣言（`not_yet_check.py`）が
「確かめられなかった」と読んで、**本当の違反のまま関門を通る**ためです。関門の側も、中核の段
（名前に「条件N」）を宣言で通すのは 2 のときだけで、0 と 2 以外は全部、違反と同じに扱います。

検査用のサーバーが起きない（`server_failed`）・待っても答えない（`server_not_ready`）は
未実施です。**コマンドは回しません。**

`--needs` の書き方は `種類:値` で、後ろに `::直し方` を付けられます。

    path:<パス>        ファイルかフォルダが在る
    dir:<パス>         フォルダが在って、中身が1つ以上ある（node_modules など）
    submodule:<パス>   submodule として取り込まれている（<パス>/.git が在る）
    env:<名前>         環境変数が入っている
    envpath:<名前>     環境変数が入っていて、その値のパスが在る（原本の置き場など）
    cmd:<名前>         コマンドが PATH に在る

### 段が「一部を確かめていない」と自分で言う

段のコマンドには環境変数 `HARNESS_STAGE_REPORT`（ファイルのパス）を渡します。
段がそこへ `not_run<TAB>理由` の行を書くと、終了コードが 0 でも**未実施**として扱います
（原本が無いので3件中1件を飛ばした、など）。**echo だけで飛ばして 0 で終わらない**ための口です。

    [ -d "$PDF_DIR" ] || printf 'not_run\\t原本の PDF がありません\\n' >> "$HARNESS_STAGE_REPORT"

`aborted<TAB>理由` の行を書くと、終了コードが 0 か 2 なら**中断**として扱います（容量が尽きた・
ほかの検査とぶつかった、を段が自分で見分けたとき）。違反（1 など）を返したら不合格のままです。

### 途中経過を書く（時間切れのとき、どこまで測ったかを出す・#232）

段のコマンドには環境変数 `HARNESS_STAGE_PROGRESS`（ファイルのパス）も渡します。数の多い段は、
始めに測る予定を全部書き、1件終わるごとに1行足します。書かなくても、今までどおり動きます。

    plan<TAB>名前      測る予定の1件（**測り始める前に、全件を書く**）
    done<TAB>名前      測り終えた（違反なし）
    failed<TAB>名前    測り終えて、違反があった

  - **時間切れのとき**、測った件数・違反のあった件・測っていない件の一覧を出します。
    測り終えた中に違反があれば、**時間切れでも不合格（1）**です（違反を「確かめられなかった」に
    紛れさせないため）
  - 終了コードが 0 でも、**予定にあって測っていない件が1つでもあれば未実施**です（束に分けて
    回したときに、1つの束が抜けても通過にしない）。`failed` があるのに 0 で終わったとき・
    予定に無い名前を測ったと書いたとき・読めない行があるときも同じです

### 指摘を1件ずつ書く（前からの分と、今回増えた分を分けるため・#208）

`HARNESS_STAGE_FINDINGS`（ファイルのパス）に `finding<TAB>目印<TAB>説明` を1件1行で書くと、控えの `findings` に
残り、`stage_compare.py` が基準の版と1件ずつ比べます。目印には、行番号・ポート・絶対パスのように版や場所で変わる物を
入れません。全部を挙げられなかったら `partial<TAB>理由` も書きます。書かなくても、段の合否は変わりません
（python なら `_findings.tell()`、画面の検査は `engine/web_findings.mjs`。この2つは、段が直に起こしたときだけ書きます。
試験の段の中で、違反の見本に当てた道具の指摘を、段の指摘にしないためです）。**指摘を書いたのに 0 で終わった段は、未実施です。**

**申告のファイルは消さないでください。**段のあとに読めなければ、何か書いてあったかもしれないので、
終了コードが 0 でも未実施（bad_report）にします。

## 止め方と後始末（#248・#247・2026-12-23）

実測（変更前）: この道具に SIGTERM・SIGINT・SIGHUP を送ると、道具だけが終わり、**段のプロセスは
動き続けた**（段は別の組で起こすので、端末の Ctrl-C も届かない）。控えには何も残らなかった。
段が裏で起こしたまま終わった子（サーバーなど）も、そのまま残った。

  - **止める合図を受けたら**、段が起こしたプロセスの組と、検査用のサーバーを止めてから、
    「中断（interrupted）」と控えます。SIGINT のときは、後始末のあと SIGINT で終わります
    （呼び出し元の shell が、次の段へ進まずに止まるため）。ほかは 2 で終わります
  - **呼び出し元が居なくなったら**（検査の入口が強制終了された など）、同じように止めます
  - **段が普通に終わったあとも**、同じ組に残ったプロセスを止めます（残っていたら、そう言います）
  - 合図が始めから無視されているとき（`nohup` など）は、無視のままにします
  - 止める合図を無視する段は、しばらく待ってから強制終了します。**この道具の中で、また
    この道具が段を回しているとき**は、内側ほど待つ時間を短くします（外側が内側を強制終了する
    前に、内側が自分の段を止め終えるように）

段には、段ごとの一時フォルダ `HARNESS_STAGE_TMP` を渡します。**段がどう終わっても消します。**

## 空き容量（#247）

    stage_run.py --name 組み立て --min-free 2G --min-free 500M@web/.next -- npm run build

`--min-free 大きさ[@パス]`（無ければ環境変数 `HARNESS_MIN_FREE`。カンマで並べられる）を
**宣言したときだけ**見ます。始める前に足りなければ回さずに「中断（disk_low）」、段が
「確かめられなかった（2）」で終わったあとに足りなければ「中断（disk_full）」です。違反（1 など）は
不合格のままで、空きの不足は添え書きにします。宣言が無ければ、何も見ません。
**`--min-free` を書いた段では、環境変数の宣言は見ません**（足し合わせず、置き換えます）。

## 検査用のサーバー（#248）

    stage_run.py --name 表示の点検 --serve 'node design/checks/serve.mjs out @PORT@' \\
                 --serve-config design/web-render.json -- \\
                 node engine/web_render_check.mjs @CONFIG@

空いているポートを取り、`--serve` のコマンドを起こし、答えるまで待ってから段を回し、
**段がどう終わっても止めます。**ポートは実行ごとに違うので、並べて回してもぶつかりません。
段のあとに、まだ自分のサーバーが答えているかを見ます。**段の中からサーバーを止めないでください**
（途中で死んだのと見分けがつかないので、通過になりません）。

    @PORT@ / @URL@        取ったポートと、その URL（`http://127.0.0.1:<ポート>`）。
                          `--serve` と段のコマンドの中で置き換えます
    HARNESS_PORT / HARNESS_URL   同じものを、環境変数でも渡します（サーバーには PORT も）
    @CONFIG@（@CONFIG1@・@CONFIG2@ …）   `--serve-config` の設定（JSON）の、手元の機体を指す
                          URL の頭を実行のときのものに差し替えた写しのパス。環境変数は
                          HARNESS_CONFIG（HARNESS_CONFIG1 …）

**`--serve-config` を書いたら、段のコマンドにその写しを渡してください**（`@CONFIG@` か
`$HARNESS_CONFIG`）。渡していなければ回しません（元の設定のまま回すと、固定のポートを読むため）。
"""
import argparse
import contextlib
import errno
import io
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import _utf8  # noqa: F401
import _findings
import stage_env

DEFAULT_TIMEOUT = 600   # 秒。段ごとに --timeout か HARNESS_STAGE_TIMEOUT で変える
KILL_GRACE = 5          # 止める合図のあと、強制終了までに待つ秒数（入れ子の内側ほど短い。grace()）
KILL_WAIT = 2           # 強制終了のあと、居なくなるのを待つ上限の秒数
POLL = 0.2              # 秒。段を待つあいだ、止める合図と呼び出し元を見る間隔

SCHEMA = 1
#: 状態（機械が読む名前）と、人に見せる言い方。**stage_result.py と gate_summary.py が同じ表を読む**
STATUS_JA = {'pass': '通過', 'fail': '不合格', 'not_run': '未実施', 'aborted': '中断'}
REASON_JA = {
    'passed': '確かめて合格',
    'violation': '確かめて違反',
    'missing': '準備不足',
    'blocked': '前提の段が通っていない',
    'stage_said': '段が確かめられなかったと返した',
    'self_reported': '段が一部を確かめていないと書いた',
    'bad_report': '段の申告に読めない行がある',
    'cannot_start': 'コマンドを始められない',
    'bad_args': '呼び方が違う',
    'timeout': '時間切れ',
    'uncalled': 'この回に呼ばれなかった',
    # ── 環境が理由のもの（#248・#247）
    'interrupted': '止める合図を受けた',
    'disk_low': '環境不足（空き容量が足りない）',
    'disk_full': '環境不足（空き容量が尽きた）',
    'port_conflict': '環境の衝突（ポート）',
    'server_died': '環境の衝突（検査用のサーバーが途中で止まった）',
    'env_reported': '段が環境の理由で止めたと書いた',
    'killed': '段が外から止められたか、同じ番号で終わった',
    'server_failed': '検査用のサーバーが起きない',
    'server_not_ready': '検査用のサーバーが答えない',
}
#: 中断（環境が理由）の理由と、未実施のうちサーバーが理由のもの。**stage_result.py が同じ並びで出す**
ABORT_REASONS = ('timeout', 'interrupted', 'disk_low', 'disk_full', 'port_conflict',
                 'server_died', 'env_reported', 'killed')
SERVER_NOT_RUN = ('server_failed', 'server_not_ready')
NEED_JA = {'path': 'ファイルかフォルダ', 'dir': '中身のあるフォルダ', 'submodule': 'submodule',
           'env': '環境変数', 'envpath': '環境変数が指すパス', 'cmd': 'コマンド', 'free': '空き容量'}
RESULT_ENV = 'HARNESS_RESULT_FILE'
#: 検査の対象（commit と、未コミットの分のハッシュ）。入っていれば、控えの各行に `target` として書く（#244）
TARGET_ENV = 'HARNESS_TARGET'
REPORT_ENV = 'HARNESS_STAGE_REPORT'
STAGE_TMP_ENV = 'HARNESS_STAGE_TMP'
PROGRESS_ENV = 'HARNESS_STAGE_PROGRESS'
FINDINGS_ENV = _findings.ENV
DEPTH_ENV = 'HARNESS_STAGE_DEPTH'      # この道具の中で、また この道具が段を回している深さ
#: 段の申告の1行の先頭に書ける語（一部を確かめていない / 環境の理由で止めた）。
#: **この語だけ。**大文字や別の語は、読めない行として扱う
REPORT_KINDS = ('not_run', '未実施')
ABORT_KINDS = ('aborted', '中断')
#: この機体では見ない段（担当の機体が見る）。**止めないが、「確かめた」とも言わない**（書くのは machine_scope.py --owns）
ELSE_KINDS = ('elsewhere', '担当外')
#: 控えの `elsewhere` を言葉にしたもの（stage_result・gate_summary・release_check が使う）
ELSE_JA = 'この機体では見ていません'
#: **自己検査のあいだ外す環境変数**（呼び出し元の検査の物）。外さないと、自己検査の作り物の段
#: （止まる段・空・負・回数 など）が**本物の控えに書かれ**、全部通っている検査が落ちる
#: （2026-12-23 の監査で実測: 未実施 3・中断 1 が関門に届いた）
SELFTEST_ENV_DROP = (RESULT_ENV, REPORT_ENV, PROGRESS_ENV, FINDINGS_ENV, _findings.PARENT, 'HARNESS_RUN_DIR', STAGE_TMP_ENV, DEPTH_ENV, TARGET_ENV)


#: 外から止める合図。**異常終了の合図（SEGV・ABRT など）は入れない**——段の中身の不具合なので、不合格のまま
KILL_SIGNALS = {1: 'SIGHUP', 2: 'SIGINT', 9: 'SIGKILL', 15: 'SIGTERM'}


def killed_by(rc):
    """段が外からの合図で終わっていれば、その名前。じかに起こした段は負の番号、シェル越しは 128 + 番号で届く。"""
    if not isinstance(rc, int):
        return None
    return KILL_SIGNALS.get(-rc if rc < 0 else rc - 128)


def killed_ja(rc):
    """外からの合図で終わった段の言い方。**シェル越しの番号（128 + 番号）では、止められたとは言い切らない**——
    段が自分でその番号を返すこともある（git は使い方の間違いを 129 で返し、件数を終了コードにする道具もある）。
    """
    if isinstance(rc, int) and rc < 0:
        return f'外からの合図（{killed_by(rc)}）で止まりました（終了コード {rc}）'
    return f'終了コード {rc} で終わりました。外からの合図（{killed_by(rc)}）で止められたか、段が自分でこの番号を返したかは、番号だけでは分かりません'


def exit_code_of(status, rc):
    """状態から終了コードを決める。**未実施と中断は 2、不合格は段のコードのまま。**

    外から止められた段だけは、中断でも段のコードのまま返す。2 にすると、「まだ測れない」の宣言がある中核の段が、
    止められただけで関門を通る（止まる前に違反があったかは、分からない）。
    """
    if status == 'pass':
        return 0
    if status == 'fail':
        return rc if rc not in (0, 2, None) and not killed_by(rc) else 1
    return rc if killed_by(rc) else 2


def parse_need(text):
    """`種類:値::直し方` を (種類, 値, 直し方) に。読めなければ None。"""
    spec, _, how = str(text).partition('::')
    kind, sep, value = spec.partition(':')
    kind, value = kind.strip(), value.strip()
    if not sep or kind not in NEED_JA or not value:
        return None
    return kind, value, how.strip()


def need_missing(kind, value, env=None):
    """その準備が足りないなら、足りない理由（1行）。揃っていれば None。"""
    env = os.environ if env is None else env
    if kind == 'path':
        return None if Path(value).exists() else 'ありません'
    if kind == 'dir':
        p = Path(value)
        if not p.is_dir():
            return 'ありません'
        try:
            return None if any(p.iterdir()) else '空です'
        except OSError as e:
            return f'読めません（{e.__class__.__name__}）'
    if kind == 'submodule':
        p = Path(value)
        if not p.is_dir():
            return 'ありません'
        return None if (p / '.git').exists() else '取り込まれていません（.git がありません）'
    if kind == 'env':
        return None if str(env.get(value, '')).strip() else '入っていません'
    if kind == 'envpath':
        v = str(env.get(value, '')).strip()
        if not v:
            return '入っていません'
        return None if Path(v).exists() else 'が指すパスがありません'
    if kind == 'cmd':
        return None if shutil.which(value) else 'PATH にありません'
    return '種類が分かりません'


def check_needs(needs, env=None):
    """足りない準備の一覧。`[{kind, value, why, how}]`"""
    out = []
    for kind, value, how in needs:
        why = need_missing(kind, value, env)
        if why:
            out.append({'kind': kind, 'value': value, 'why': why, 'how': how})
    return out


def read_results(path):
    """控えを読む。**読めない行があれば例外**（0件として読むと、未実施が見えなくなる）。"""
    rows = []
    for i, line in enumerate(Path(path).read_text(encoding='utf-8', errors='replace').splitlines(), 1):
        if not line.strip():
            continue
        try:
            d = json.loads(line)
        except ValueError as e:
            raise ValueError(f'{i} 行目が JSON として読めません') from e
        if not isinstance(d, dict) or 'name' not in d:
            raise ValueError(f'{i} 行目に段の名前（name）がありません')
        rows.append(d)
    return rows


def check_after(after, result_file, preflight=False):
    """通っていない前提の段の一覧。`[{name, status}]`（結果が無い段は status が None）。"""
    if not after:
        return []
    last = {}
    if result_file and Path(result_file).is_file():
        try:
            rows = read_results(result_file)
        except (OSError, ValueError):
            rows = []
        for d in rows:
            if bool(d.get('preflight')) == bool(preflight):
                last[str(d.get('name'))] = d
    out = []
    for name in after:
        d = last.get(name)
        if d is None:
            out.append({'name': name, 'status': None})
        elif preflight:
            if not d.get('ready'):
                out.append({'name': name, 'status': 'not_run'})
        elif d.get('status') != 'pass':
            out.append({'name': name, 'status': d.get('status')})
    return out


def write_result(result_file, rec):
    """控えに1行足す。書けなくても段の結果は変えない（その旨は言う）。"""
    if not result_file:
        return True
    try:
        with open(result_file, 'a', encoding='utf-8', newline='\n') as f:
            f.write(json.dumps(rec, ensure_ascii=False) + '\n')
        return True
    except OSError as e:
        print(f'注意: 段の結果の控えに書けませんでした（{result_file}）: {e}', file=sys.stderr)
        return False


def say_missing(name, missing, blocked, preflight=False):
    did = '準備が足りません' if preflight else '実行していません'
    if missing:
        print(f'未実施（準備不足）: 段「{name}」は{did}。次が足りません:', file=sys.stderr)
        for m in missing:
            how = f'（直し方: {m["how"]}）' if m.get('how') else ''
            print(f'  - {NEED_JA.get(m["kind"], m["kind"])} {m["value"]} — {m["why"]}{how}', file=sys.stderr)
    if blocked:
        print(f'未実施（前提の段が通っていない）: 段「{name}」は{did}。', file=sys.stderr)
        for b in blocked:
            st = STATUS_JA.get(b['status'], 'この回に結果がありません（名前の書き間違いか、まだ走っていない段）')
            print(f'  - 前提の段「{b["name"]}」: {st}', file=sys.stderr)
    print('  **これは検査の失敗ではありません。確かめていません。**', file=sys.stderr)


def _start(cmd, env=None, cwd=None):
    if os.name == 'nt':
        return subprocess.Popen(cmd, env=env, cwd=cwd, creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
    # 新しいセッションにして、段が起こした子のプロセスもまとめて止められるようにする
    return subprocess.Popen(cmd, env=env, cwd=cwd, start_new_session=True)


def _kill_tree(proc):
    if os.name == 'nt':
        taskkill = shutil.which('taskkill')
        if taskkill:
            subprocess.run([taskkill, '/T', '/F', '/PID', str(proc.pid)],
                           capture_output=True, text=True, encoding='utf-8', errors='replace')
        else:
            proc.kill()   # 子は残りうるが、少なくとも段そのものは止める
        return
    for sig, wait in ((signal.SIGTERM, grace()), (signal.SIGKILL, KILL_WAIT)):
        try:
            os.killpg(proc.pid, sig)
        except ProcessLookupError:
            return
        except PermissionError:
            # macOS は組に終わった子（ゾンビ）しか残っていないと EPERM を返す。止める相手はもう居ない
            # （2026-11-03・CI の self-test が4回に1回この形で落ちた）
            proc.wait()
            return
        end = time.monotonic() + wait
        try:
            proc.wait(timeout=wait)
        except subprocess.TimeoutExpired:
            continue
        # 親が終わっても、同じ組の子が残っていることがある。組が空になるまで待ち、残れば次の合図を送る
        if _group_empty(proc.pid, end):
            return


def _group_empty(pgid, end):
    """その組が空になるまで、end まで待つ。空になったかを返す。"""
    while True:
        try:
            os.killpg(pgid, 0)
        except (ProcessLookupError, PermissionError):
            return True         # macOS は、終わった子しか居ないと EPERM を返す
        if time.monotonic() >= end:
            return False
        time.sleep(0.02)


def stage_depth():
    """この道具の中で回っている深さ（外側が 0）。"""
    text = os.environ.get(DEPTH_ENV, '')
    return int(text) if text.isdigit() else 0


def grace():
    """止める合図のあと、強制終了までに待つ秒数。

    内側が外側と同じだけ待つと、外側が内側を強制終了するほうが先になり、内側が別の組で起こした
    段だけが残る。内側は、段とサーバーの両方を止めても、外側が待つ時間に収まるようにする。
    """
    return KILL_GRACE / 3 ** min(stage_depth(), 3)


def _sweep_group(proc):
    """段が終わったあと、同じ組に残ったプロセスを止める。残っていたら True。

    段のプロセスはもう終わっているので、組の番号（＝段の PID）を持つのは残った子だけです。
    終わった直後に見るので、その番号が別のプロセスに使い回されていることは、まずありません。
    """
    if os.name == 'nt':
        return False        # 親が終わったあとの子は、taskkill /T で辿れない
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        return False        # 誰も残っていない（macOS は、終わった子しか居ないと EPERM を返す）
    if _group_empty(proc.pid, time.monotonic() + grace()):
        return True
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        return True
    _group_empty(proc.pid, time.monotonic() + KILL_WAIT)
    return True


class _Stopped(Exception):
    """止める合図を受けたか、呼び出し元が居なくなったので、段を止めた。"""


class _Stop:
    """止める合図（SIGTERM・SIGINT・SIGHUP）と、呼び出し元が居なくなったことを見る。

    合図の受け口は**印を付けるだけ**です（待っている側が POLL 秒ごとに見ます）。受け口から例外を
    投げると、後始末の途中にも飛び込んで、止め損ねた子が残るためです。
    """
    NAMES = ('SIGTERM', 'SIGINT', 'SIGHUP', 'SIGBREAK')

    def __init__(self):
        self.signum = None
        self.orphaned = False
        self._old = {}
        self._ppid = os.getppid()

    def __enter__(self):
        for name in self.NAMES:
            sig = getattr(signal, name, None)
            if sig is None:
                continue
            try:
                old = signal.signal(sig, self._on)
            except (ValueError, OSError):
                continue                    # 主スレッドでない など。その合図は見ない
            if old == signal.SIG_IGN:
                signal.signal(sig, old)     # 始めから無視されている合図（nohup など）は、無視のまま
                continue
            self._old[sig] = old
        return self

    def __exit__(self, *exc):
        for sig, old in self._old.items():
            try:
                signal.signal(sig, signal.SIG_DFL if old is None else old)
            except (ValueError, OSError):
                pass
        self._old = {}
        return False

    def _on(self, signum, frame):
        if self.signum is None:
            self.signum = signum

    def __call__(self):
        """止めるべきか。"""
        if self.signum is not None or self.orphaned:
            return True
        if os.name != 'nt' and self._ppid > 1 and os.getppid() != self._ppid:
            self.orphaned = True
        return self.orphaned

    def why(self):
        if self.signum is not None:
            return signal.Signals(self.signum).name
        return 'parent_gone'


def _never():
    return False


def _run(name, cmd, timeout, env=None, stop=_never, info=None):
    """1回回して、(終了コード, 時間切れか, 始められたか) を返す。止められたら _Stopped を投げる。"""
    if stop():
        raise _Stopped()
    try:
        proc = _start(cmd, env)
    except OSError as e:
        print(f'段「{name}」を始められませんでした: {e}（確かめられなかった）', file=sys.stderr)
        return 2, False, False
    if info is not None and info.get('on_start'):
        info['on_start'](proc.pid)
    deadline = time.monotonic() + timeout
    while True:
        left = deadline - time.monotonic()
        if left <= 0:
            _kill_tree(proc)
            print(f'時間切れ: 段「{name}」が {timeout:g} 秒で終わりませんでした。'
                  f'止めました（確かめられなかった）', file=sys.stderr)
            return 2, True, True
        try:
            rc = proc.wait(timeout=min(left, POLL))
            break
        except subprocess.TimeoutExpired:
            if stop():
                _kill_tree(proc)
                raise _Stopped() from None
    if _sweep_group(proc):
        print(f'注意: 段「{name}」が終わったあとに、段が起こしたプロセスが残っていました。止めました。',
              file=sys.stderr)
        if info is not None:
            info['leftover'] = True
    return rc, False, True


def run_once(name, cmd, timeout, env=None, stop=_never, info=None):
    """1回回して、(終了コード, 時間切れか) を返す。"""
    rc, timed_out, _ = _run(name, cmd, timeout, env, stop, info)
    return rc, timed_out


def run_repeat(name, cmd, timeout, times, env=None, stop=_never, info=None):
    failed = []
    for i in range(1, times + 1):
        if info is not None and info.get('before_each'):
            info['before_each']()
        rc, timed_out = run_once(name, cmd, timeout, env, stop, info)
        if rc != 0:
            failed.append((i, rc, timed_out))
    if not failed:
        print(f'段「{name}」を {times} 回続けて回し、{times} 回とも通りました。')
        return 0
    print(f'段「{name}」を {times} 回回し、{len(failed)} 回落ちました'
          f'（中身を変えていないので、**たまに落ちる検査**です）:', file=sys.stderr)
    for i, rc, timed_out in failed:
        print(f'  {i} 回目: 終了コード {rc}' + ('（時間切れ）' if timed_out else ''), file=sys.stderr)
    if any(rc not in (0, 2) and not killed_by(rc) for _, rc, _ in failed):
        return 1            # 1回でも違反したら違反。ほかの回の時間切れで隠さない
    if any(t for _, _, t in failed) and not any(killed_by(rc) for _, rc, _ in failed):
        return 2
    if all(killed_by(rc) for _, rc, _ in failed):
        return failed[0][1]     # 落ちたのは、外から止められた回だけ
    return 1


def read_report(path, kinds=REPORT_KINDS):
    """段が自分で書いた申告を読む。`(kinds の行の理由の一覧, 読めない行の一覧)`。

    読める形は `not_run<タブ>理由` と `aborted<タブ>理由`（`未実施`・`中断` も可）だけです。
    **形の違う行は捨てずに返します。**捨てると、書き間違い1つで「確かめていない」が通過に紛れます
    （2026-12-23 の監査で実測: echo で書いた `\\t`・空白区切り・大文字・理由だけ・skipped の
    5通りが、どれも通過になった）。
    """
    try:
        lines = Path(path).read_text(encoding='utf-8', errors='replace').splitlines()
    except OSError as e:
        # 段が消した・読めなくした。何か書いてあったかもしれないので、「書いていない」とは読まない
        return [], [f'（申告のファイルを読めません: {type(e).__name__}）']
    out, bad = [], []
    for line in lines:
        if not line.strip():
            continue
        kind, _, why = line.partition('\t')
        if kind.strip() in kinds:
            out.append(why.strip() or '（理由が書かれていません）')
        elif kind.strip() not in REPORT_KINDS + ABORT_KINDS + ELSE_KINDS:
            bad.append(line.strip()[:200])
    return out, bad


def _empty(path):
    """次の回のために空にする。段が一時フォルダごと消していれば、作り直す（#258）。消えたことは、読むときに控える。"""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        (path.parent / 'tmp').mkdir(exist_ok=True)
        path.write_text('', encoding='utf-8')
    except OSError:
        pass                    # 書けなければ、次に読むときに「読めない」と控える


class Progress:
    """段が書く途中経過（plan・done・failed の行）。続けて回すときは、1回ずつ足し合わせる。"""

    def __init__(self, path):
        self.path, self.used, self.bad = Path(path), False, []
        self.total, self.done, self.failed, self.left = 0, 0, [], []

    def reset(self):
        """1回分を読んで控え、次の回のために空にする。"""
        self.collect()
        _empty(self.path)

    def collect(self):
        try:
            lines = self.path.read_text(encoding='utf-8', errors='replace').splitlines()
        except OSError as e:
            self.bad.append(f'（途中経過のファイルを読めません: {type(e).__name__}）')
            return
        # 1つの段で同じ設定を2回回すと、同じ名前が2回並ぶ。名前の有無ではなく回数で突き合わせる
        plan, done, failed = Counter(), Counter(), Counter()
        for line in lines:
            kind, tab, name = line.partition('\t')
            if not line.strip():
                continue
            if not tab or not name.strip() or kind not in ('plan', 'done', 'failed'):
                self.bad.append(line.strip()[:200])
            elif kind == 'plan':
                plan[name.strip()] += 1
            else:
                (done if kind == 'done' else failed)[name.strip()] += 1
        if not (plan or done or failed):
            return
        self.used = True
        self.bad += [f'（予定に無い物を測ったと書いています: {n[:160]}）' for n in sorted((set(done) | set(failed)) - set(plan))]
        measured = {n: min(c, done[n] + failed[n]) for n, c in plan.items()}
        self.total, self.done = sum(plan.values()), sum(measured.values())
        self.failed += [n for n in plan if n in failed and n not in self.failed]
        self.left += [n for n in plan if measured[n] < plan[n] and n not in self.left]

    def record(self):
        return {'total': self.total, 'measured': self.done, 'failed': self.failed, 'left': self.left}

    def say(self, limit=20):
        if not self.used:
            print('  どこまで測ったかは分かりません（段が途中経過を書いていません）。', file=sys.stderr)
            return
        print(f'  測った {self.done} 件・未測定 {len(self.left)} 件（予定 {self.total} 件）', file=sys.stderr)
        for label, names in (('違反があった', self.failed), ('測っていない', self.left)):
            for n in names[:limit]:
                print(f'  - {label}: {n}', file=sys.stderr)
            if len(names) > limit:
                print(f'  - {label}: ほか {len(names) - limit} 件（全部は控えの progress にあります）', file=sys.stderr)


class Findings:
    """段が書く指摘の一覧（finding・partial の行・#208）。続けて回すときは、1回分の件数の多いほうを採る。"""

    def __init__(self, path):
        self.path, self.used, self.items, self.say, self.partial = Path(path), False, {}, {}, []

    def reset(self):
        self.collect()
        _empty(self.path)

    def collect(self):
        try:
            lines = self.path.read_text(encoding='utf-8', errors='replace').splitlines()
        except OSError as e:
            self.used = True
            self.partial.append(f'指摘の一覧を読めません（{type(e).__name__}）')
            return
        seen = Counter()
        for line in filter(str.strip, lines):
            self.used = True
            kind, _, rest = line.partition('\t')
            key, _, say = rest.partition('\t')
            if kind == 'finding' and key.strip():
                seen[key.strip()] += 1
                self.say.setdefault(key.strip(), say.strip())
            elif kind == 'partial' and rest.strip():
                self.partial.append(rest.strip())
            else:       # 捨てると、増えた指摘が「前からの分だけ」に見える
                self.partial.append(f'読めない行があります: {line.strip()[:120]!r}')
        for key, n in seen.items():
            self.items[key] = max(n, self.items.get(key, 0))

    def record(self):
        return {'items': [{'id': k, 'n': n, 'say': self.say[k]} for k, n in self.items.items()], 'partial': self.partial}


def read_aborts(path):
    """段が自分で書いた「環境の理由で止めた」の理由の一覧。"""
    return read_report(path, ABORT_KINDS)[0]


def read_elsewhere(path):
    """段が「担当でない機体なので見ていない」と書いた理由の一覧。"""
    return read_report(path, ELSE_KINDS)[0]


def _free_as_missing(short):
    """空きの不足を、準備の不足と同じ形（preflight の表示）にする。"""
    out = []
    for s in short:
        why = ('空きを測れません' if s.get('free') is None else
               f'空き {stage_env.fmt_size(s["free"])} / 必要 {stage_env.fmt_size(s["need"])}')
        out.append({'kind': 'free', 'value': s['path'], 'why': why, 'how': '空きを作る'})
    return out


def _die_by(signum):
    """後始末のあと、受けた合図で終わる（呼び出し元の shell が、次へ進まずに止まるため）。"""
    sys.stdout.flush()
    sys.stderr.flush()
    signal.signal(signum, signal.SIG_DFL)
    os.kill(os.getpid(), signum)
    time.sleep(5)       # 合図が届くまで。届かなければ、呼んだ側が 2 を返す


def classify(rc, timed_out, started, reports, bad_reports=(), aborts=(), lost=None, failed=()):
    """段の終わり方から (状態, 理由) を決める。

    **違反（0 と 2 以外。外から止める合図を除く）が最初です。**環境に何があっても、違反を中断や未実施に変えません。
    """
    if timed_out:
        # 時間切れでも、測り終えた中に違反があれば違反（途中経過に書いてあるときだけ分かる・#232）
        return ('fail', 'violation') if failed else ('aborted', 'timeout')
    if not started:
        return 'not_run', 'cannot_start'
    if killed_by(rc):
        # 止めた合図は、違反でも合格でもない。書き残した違反があれば違反
        return ('fail', 'violation') if failed else ('aborted', 'killed')
    if rc not in (0, 2):
        return 'fail', 'violation'
    if aborts:
        return 'aborted', 'env_reported'
    if lost:
        return 'aborted', 'server_died'
    if rc == 0:
        if reports:
            return 'not_run', 'self_reported'
        if bad_reports:
            return 'not_run', 'bad_report'
        return 'pass', 'passed'
    return 'not_run', 'stage_said'


LOST_JA = {'exited': '検査用のサーバーが止まっていました',
           'replaced': '検査用のサーバーのポートで、ほかの誰かが答えていました',
           'not_listening': '検査用のサーバーのポートで、誰も聞いていませんでした'}


def _say_env(name, status, reason, rc, aborts, again, lost, rec):
    """環境の話を出す。違反なら添え書き、中断なら理由として。"""
    if status == 'fail':
        notes = [f'段が「環境の理由で止めた」と書いています: {a}' for a in aborts]
        if lost:
            notes.append(f'段が終わったとき、{LOST_JA[lost]}')
        if again:
            notes.append('段が終わったあと、空き容量が案件の宣言を下回っていました')
        if notes:
            rec['env_notes'] = notes
            print(f'添え書き: 段「{name}」は不合格です（終了コード {rc}）。環境にも次のことがありました:',
                  file=sys.stderr)
            for n in notes:
                print(f'  - {n}', file=sys.stderr)
            stage_env.say_short(again)
            print('  **違反は違反のまま数えます。**環境を直して回し直し、違反が消えるかを見てください。',
                  file=sys.stderr)
    elif reason == 'env_reported':
        print(f'中断（{REASON_JA[reason]}）: 段「{name}」', file=sys.stderr)
        for a in aborts:
            print(f'  - {a}', file=sys.stderr)
    elif reason == 'server_died':
        print(f'中断（{REASON_JA[reason]}）: 段「{name}」が終わったとき、{LOST_JA[lost]}。', file=sys.stderr)
        did = '**終了コードは 0 でしたが、別の物を読んだかもしれないので通過に数えません。**' if rc == 0 else ''
        print(f'  {did}ほかの検査が止めたか、サーバーが落ちました。回し直してください。', file=sys.stderr)
    elif reason == 'disk_full':
        print(f'中断（{REASON_JA[reason]}）: 段「{name}」が「確かめられなかった（2）」で終わったあと、'
              f'空き容量が案件の宣言を下回っていました。', file=sys.stderr)
        stage_env.say_short(again)
        print('  空きを作ってから回し直してください。', file=sys.stderr)


def run_stage(name, cmd, timeout, repeat=1, needs=(), after=(), result_file=None,
              preflight=False, note=False, min_free=(), serve=None, serve_ready='/',
              serve_timeout=stage_env.READY_TIMEOUT, serve_configs=(), serve_from=None):
    """段を1つ回して、結果を控え、終了コードを返す。"""
    rec = {'schema': SCHEMA, 'name': name, 'note': bool(note)}
    if os.environ.get(TARGET_ENV):
        rec['target'] = os.environ[TARGET_ENV]
    missing = check_needs(needs)
    blocked = check_after(after, result_file, preflight)
    short = stage_env.check_free(min_free) if min_free else []

    if preflight:
        missing = missing + _free_as_missing(short)
        ready = not missing and not blocked
        rec.update(preflight=True, ready=ready, missing=missing, blocked_by=blocked,
                   declared=len(needs) + len(after) + len(min_free))
        write_result(result_file, rec)
        if ready:
            print('準備あり' if rec['declared'] else '準備の宣言なし（足りない物は、回したときに分かります）')
            return 0
        say_missing(name, missing, blocked, preflight=True)
        return 2

    if missing or blocked:
        say_missing(name, missing, blocked)
        reason = 'missing' if missing else 'blocked'
        rec.update(status='not_run', reason=reason, exit_code=2, missing=missing,
                   blocked_by=blocked, seconds=0.0)
        write_result(result_file, rec)
        return 2

    def stop_here(status, reason, lines, **extra):
        """コマンドを回さずに終える（環境が理由）。"""
        label = STATUS_JA[status]
        print(f'{label}（{REASON_JA[reason]}）: 段「{name}」は実行していません。', file=sys.stderr)
        for line in lines:
            print(f'  {line}', file=sys.stderr)
        print('  **これは検査の失敗ではありません。確かめていません。**', file=sys.stderr)
        rec.update(status=status, reason=reason, exit_code=2, seconds=0.0, **extra)
        write_result(result_file, rec)
        return 2

    if short:
        stage_env.say_odd(min_free)
        print(f'中断（{REASON_JA["disk_low"]}）: 段「{name}」は実行していません。'
              f'空き容量が、案件の宣言より少ないです。', file=sys.stderr)
        stage_env.say_short(short)
        print('  **これは検査の失敗ではありません。空きを作ってから回し直してください。**', file=sys.stderr)
        rec.update(status='aborted', reason='disk_low', exit_code=2, seconds=0.0, free=short)
        write_result(result_file, rec)
        return 2

    with _Stop() as stop:
        code, sig = _run_guarded(name, cmd, timeout, repeat, result_file, rec, stop, stop_here,
                                 min_free, serve, serve_ready, serve_timeout, serve_configs, serve_from)
    if sig is not None and os.name != 'nt' and sig == signal.SIGINT:
        _die_by(sig)
    return code


def _run_guarded(name, cmd, timeout, repeat, result_file, rec, stop, stop_here,
                 min_free, serve, serve_ready, serve_timeout, serve_configs, serve_from):
    """段ごとの一時フォルダとサーバーを用意して回し、どう終わっても片づける。(終了コード, 合図) を返す。"""
    run_dir = os.environ.get('HARNESS_RUN_DIR') or ''
    try:
        work = Path(tempfile.mkdtemp(prefix='harness_stage.',
                                     dir=run_dir if run_dir and Path(run_dir).is_dir() else None))
        stage_env.write_mark(work, kind='stage')
        (work / 'tmp').mkdir()
        report = work / 'report.txt'
        report.write_text('', encoding='utf-8')
        progress = Progress(work / 'progress.txt')
        progress.path.write_text('', encoding='utf-8')
        found = Findings(work / 'findings.txt')
        found.path.write_text('', encoding='utf-8')
    except OSError as e:
        full = e.errno == errno.ENOSPC
        return stop_here('aborted' if full else 'not_run', 'disk_full' if full else 'cannot_start',
                         [f'段ごとの一時フォルダを作れませんでした（{type(e).__name__}）']), None

    env = dict(os.environ)
    env[REPORT_ENV] = str(report)
    env[STAGE_TMP_ENV] = str(work / 'tmp')
    env[PROGRESS_ENV] = str(progress.path)
    env[FINDINGS_ENV] = str(found.path)
    env[_findings.PARENT] = f'{os.getpid()} {found.path}'
    env[DEPTH_ENV] = str(stage_depth() + 1)
    server = None
    # 段とサーバーのプロセスを、一時フォルダの印に控える。この道具が強制終了されて段だけが残っても、
    # 次の検査が「使用中」と分かり、段が使っている作業フォルダを回収しない
    info = {'on_start': lambda pid: stage_env.add_worker(work, pid), 'before_each': lambda: (progress.reset(), found.reset())}
    stopped = False
    lost = None
    start = time.monotonic()
    rc, timed_out, started, reports, bad_reports, aborts, away = 2, False, True, [], [], [], []
    try:
        if serve:
            server = stage_env.Server(serve, ready_path=serve_ready, ready_timeout=serve_timeout,
                                      log=str(work / 'server.log'), stopped=stop)
            server.on_spawn = lambda proc: stage_env.add_worker(work, proc.pid)
            why = server.start(_kill_tree, env)
            if why == 'interrupted':
                raise _Stopped()
            if why:
                lines = {'port_conflict': [f'取ったポートで、ほかのサーバーが答えています（{server.attempts} 回試しました）。',
                                           'ほかの検査が同じ時に走っています。少し置いて回し直してください。'],
                         'server_failed': [f'サーバーが、答える前に終わりました（{server.attempts} 回試しました）: {serve}'],
                         'server_not_ready': [f'サーバーが {serve_timeout:g} 秒待っても答えません: {serve}',
                                              '起こすコマンドに @PORT@ を渡しているか、見てください。'],
                         }[why]
                lines += [f'| {line}' for line in server.log_tail()]
                status = 'aborted' if why == 'port_conflict' else 'not_run'
                return stop_here(status, why, lines, server={'tries': server.attempts}), None
            values = {'PORT': server.port, 'URL': server.url}
            env.update(HARNESS_PORT=str(server.port), HARNESS_URL=server.url)
            for i, src in enumerate(serve_configs, 1):
                dst = work / f'config{i}{Path(src).suffix or ".json"}'
                try:
                    n = stage_env.rewrite_config(src, dst, server.url, only=serve_from)
                except (OSError, ValueError) as e:
                    return stop_here('not_run', 'bad_args',
                                     [f'設定を読めませんでした（{src}）: {type(e).__name__}'],
                                     detail=f'設定を読めません: {src}'), None
                if n == 0:
                    return stop_here('not_run', 'bad_args',
                                     [f'設定（{src}）に、差し替える URL がありません。',
                                      '手元の機体を指す URL（http://127.0.0.1:… など）を書いた設定を渡してください。'],
                                     detail=f'差し替える URL がありません: {src}'), None
                values[f'CONFIG{i}'] = dst
                env[f'HARNESS_CONFIG{i}'] = str(dst)
                if i == 1:
                    values['CONFIG'] = dst
                    env['HARNESS_CONFIG'] = str(dst)
            cmd = [stage_env.fill(a, values) for a in cmd]
            rec['server'] = {'port': server.port, 'url': server.url, 'tries': server.attempts}
        if repeat > 1:
            rc = run_repeat(name, cmd, timeout, repeat, env, stop, info)
            timed_out = (rc == 2)       # 続けて回して 2 になるのは、違反が無く、時間切れがあったとき
        else:
            rc, timed_out, started = _run(name, cmd, timeout, env, stop, info)
        if server is not None and started and not timed_out:
            lost = server.lost()
        reports, bad_reports = read_report(report)
        if (timed_out or killed_by(rc)) and not Path(report).exists():
            bad_reports = []        # 止められたときに一時フォルダごと消えただけ。段の書き間違いではない
        aborts, away = read_aborts(report), read_elsewhere(report)
    except _Stopped:
        stopped = True
    finally:
        if server is not None:
            server.stop(_kill_tree)
        progress.collect()
        found.collect()
        stage_env.remove_folder(work)

    seconds = round(time.monotonic() - start, 2)
    if progress.used:
        rec['progress'] = progress.record()
    if found.used:
        rec['findings'] = found.record()
    if stopped:
        why = stop.why()
        said = '呼び出し元が居なくなりました' if why == 'parent_gone' else f'止める合図（{why}）を受けました'
        print(f'中断: {said}。段「{name}」と、段が起こしたプロセスを止めました（確かめられなかった）',
              file=sys.stderr)
        if progress.used:
            progress.say()
        rec.update(status='aborted', reason='interrupted', exit_code=2, seconds=seconds,
                   timeout=timeout, signal=why)
        write_result(result_file, rec)
        return 2, stop.signum

    if timed_out:
        progress.say()
        if progress.failed:
            print('  **測り終えた中に違反があるので、時間切れでも不合格にします。**', file=sys.stderr)
    elif rc == 0:
        if progress.left:
            reports = reports + [f'予定 {progress.total} 件のうち {len(progress.left)} 件を測っていません: '
                                 + '、'.join(progress.left[:5]) + (' ほか' if len(progress.left) > 5 else '')]
        if progress.failed:
            reports = reports + [f'終了コードは 0 なのに、違反があったと書いた件が {len(progress.failed)} 件あります: '
                                 + '、'.join(progress.failed[:5])]
        if found.items:
            reports = reports + [f'終了コードは 0 なのに、指摘を {sum(found.items.values())} 件書いています: '
                                 + '、'.join(list(found.items)[:3])]
        if progress.bad:
            reports = reports + [f'途中経過に読めない行が {len(progress.bad)} 行あります: {progress.bad[0]!r}']
    status, reason = classify(rc, timed_out, started, reports, bad_reports, aborts, lost, progress.failed or (list(found.items) if killed_by(rc) else []))
    again = (stage_env.check_free(min_free) if min_free and started and not timed_out and status != 'pass'
             else [])
    if again and reason == 'stage_said':
        status, reason = 'aborted', 'disk_full'
    if killed_by(rc) and not timed_out:
        rec['signal'] = killed_by(rc)
        print(f'段「{name}」は、{killed_ja(rc)}。'
              + ('**書き残した違反があるので、不合格にします。**' if status == 'fail' else '違反かどうかは分かりません。**関門は通しません。**' + ('回し直してください' if rc < 0 else '回し直しても同じ番号なら、段の出力を見てください')),
              file=sys.stderr)
    if aborts:
        rec['aborts'] = aborts
    if again:
        rec['free'] = again
    if lost:
        rec['server_lost'] = lost
    _say_env(name, status, reason, rc, aborts, again, lost, rec)
    code = exit_code_of(status, rc)
    rec.update(status=status, reason=reason, exit_code=code, seconds=seconds, timeout=timeout)
    if away:
        # 終了コードは変えない（担当外の機体で止めると、push できない機体ができる）。読む側が「確かめた」と言わないための印
        rec['elsewhere'] = away
    if repeat > 1:
        rec['repeat'] = repeat
    if info.get('leftover'):
        rec['leftover_stopped'] = True
    if reports:
        rec['reports'] = reports
        print(f'未実施（段が一部を確かめていないと書いた）: 段「{name}」', file=sys.stderr)
        for r in reports:
            print(f'  - {r}', file=sys.stderr)
        if status == 'not_run':
            print('  **終了コードは 0 でしたが、確かめていない所があるので通過に数えません。**',
                  file=sys.stderr)
    if bad_reports:
        rec['bad_reports'] = bad_reports
        print(f'段「{name}」の申告（${REPORT_ENV}）に、読めない行が {len(bad_reports)} 行あります:',
              file=sys.stderr)
        for r in bad_reports:
            print(f'  - {r!r}', file=sys.stderr)
        print("  読める形は「not_run<タブ>理由」と「aborted<タブ>理由」だけです（bash なら printf 'not_run\\t理由\\n'）。"
              'echo は \\t をタブにしません。空白で区切った行・大文字・理由だけの行も読めません。',
              file=sys.stderr)
        if status == 'not_run':
            print('  **読めない行を捨てると、確かめていない所が通過に紛れます。通過に数えません。**',
                  file=sys.stderr)
    write_result(result_file, rec)
    return code, None


def self_test():
    """自己検査。**呼び出し元の検査の環境変数を外して回します**（SELFTEST_ENV_DROP の説明）。

    外したことを確かめるために、先に「本物の検査の中から呼ばれた形」（控えの置き場が環境変数に
    入っている形）を作り、終わったあとでその控えに1行も書かれていないことを見ます。
    """
    saved = {k: os.environ.get(k) for k in SELFTEST_ENV_DROP}
    with tempfile.TemporaryDirectory() as probe:
        outer = Path(probe) / 'outer-results.jsonl'
        os.environ[RESULT_ENV] = str(outer)
        os.environ['HARNESS_RUN_DIR'] = probe
        try:
            ok = _self_test_isolated()
        finally:
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
        leaked = outer.read_text(encoding='utf-8', errors='replace') if outer.exists() else ''
        left = sorted(x.name for x in Path(probe).iterdir() if x != outer)
    if leaked.strip():
        print('self-test NG: **自己検査の作り物の段が、呼び出し元の控えに書かれた**'
              f'（{len(leaked.splitlines())} 行）。全部通っている検査が落ちます')
        ok = False
    if left:
        print(f'self-test NG: 自己検査が、呼び出し元の作業フォルダに物を残した: {left}')
        ok = False
    print('self-test: ' + ('OK' if ok else 'NG'))
    return 0 if ok else 1


def _self_test_isolated():
    """呼び出し元の検査の環境変数を外してから、自己検査の本体を回す。通ったかどうかを返す。"""
    for k in SELFTEST_ENV_DROP:
        os.environ.pop(k, None)
    held = unignore_signals()
    try:
        return _self_test_body()
    finally:
        for sig, old in held.items():
            signal.signal(sig, old)


def unignore_signals():
    """無視されている合図を、既定に戻す（自己検査用）。戻す前の状態を返す。

    shell の `&` は SIGINT を、nohup は SIGHUP を「無視」にして起こし、子に引き継がれます。
    この道具は無視を尊重するので、そのまま回すと**合図の自己検査だけが落ちます**
    （2026-12-23 に実測。`bash design/verify.sh &` と打っただけで「段の健全性」が落ちる形）。
    """
    held = {}
    for name in ('SIGINT', 'SIGHUP', 'SIGTERM'):
        sig = getattr(signal, name, None)
        if sig is not None and signal.getsignal(sig) == signal.SIG_IGN:
            held[sig] = signal.signal(sig, signal.default_int_handler if name == 'SIGINT' else signal.SIG_DFL)
    return held


def _self_test_body():
    ok = True

    def check(cond, msg):
        nonlocal ok
        if not cond:
            print(f'self-test NG: {msg}')
            ok = False

    until = stage_env.until

    def alive(pid):
        try:
            os.kill(int(pid), 0)
        except (ProcessLookupError, ValueError, TypeError):
            return False
        except PermissionError:
            return True
        return True

    def gone(*pids, seconds=30):
        """その全部が居なくなるまで、上限つきで待つ（止めたすぐあとは、まだ見えることがある）。"""
        return until(lambda: not any(alive(p) for p in pids), seconds)

    def closed(port, seconds=30):
        """そのポートで誰も答えなくなるまで、上限つきで待つ。"""
        return until(lambda: stage_env.probe(int(port)) is None, seconds)

    py = sys.executable
    check(run_once('通る', [py, '-c', 'pass'], 30) == (0, False), '通る段の終了コードを変えた')
    check(run_once('違反', [py, '-c', 'raise SystemExit(1)'], 30) == (1, False),
          '違反（1）をそのまま返していない')
    check(run_once('ほかのコード', [py, '-c', 'raise SystemExit(3)'], 30) == (3, False),
          '0・1・2 以外の終了コードを書き換えた')
    # **段のコマンドの中の --self-test は、段の物**（#251）。先に拾うと、段を回さずに自分の自己試験で 0 を返す
    mine, globals()['self_test'] = self_test, lambda: 99
    try:
        rc = main(['--name', 'x', '--', py, '-c', 'import sys; sys.exit(7 if "--self-test" in sys.argv else 8)', '--self-test'])
    finally:
        globals()['self_test'] = mine
    check(rc == 7, f'**段のコマンドの --self-test を、自分の旗と読んで段を回さなかった**: {rc}')
    check(run_once('無いコマンド', ['この名前のコマンドは無い'], 30) == (2, False),
          '始められない段を確かめられなかった（2）にしていない')

    start = time.monotonic()
    rc, timed_out = run_once('止まる段', [py, '-c', 'import time; time.sleep(60)'], 1)
    check(rc == 2 and timed_out, f'時間切れを確かめられなかった（2）にしていない: {rc}')
    check(time.monotonic() - start < 45, '時間切れのあと、止まった段を待ち続けた')
    check(main(['--name', '止まる段', '--timeout', '1', '--',
                py, '-c', 'import time; time.sleep(60)']) == 2, 'main が時間切れで 2 を返さない')

    with tempfile.TemporaryDirectory() as td:
        if os.name != 'nt':
            # **子のプロセスまで止める**（窓を出さない Chrome が残る実害）
            pidfile = Path(td) / 'child.pid'
            child = ('import subprocess, sys, time\n'
                     f'p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])\n'
                     f'open({str(pidfile)!r}, "w").write(str(p.pid))\n'
                     'time.sleep(60)\n')
            for limit in (1, 20):       # 機体が混んでいて子を起こす前に時間切れになったら、長くしてもう1回
                run_once('子を起こす段', [py, '-c', child], limit)
                if pidfile.exists() and pidfile.read_text(encoding='utf-8'):
                    break
            pid = pidfile.read_text(encoding='utf-8') if pidfile.exists() else ''
            check(pid and gone(pid), f'時間切れのあと、段が起こした子のプロセスが残っている（{pid or "子が起きていない"}）')

            # **止める合図を無視する段と子も、強制終了まで進んで止める**（3つの止め方で）
            stubborn = Path(td) / 'stubborn.py'
            stubborn.write_text(
                'import os, signal, subprocess, sys, time\n'
                'signal.signal(signal.SIGTERM, signal.SIG_IGN)\n'
                'if sys.argv[2] != "-":\n'
                '    subprocess.Popen([sys.executable, sys.argv[0], sys.argv[2], "-", "120"])\n'
                '    while not os.path.exists(sys.argv[2]):\n'
                '        time.sleep(0.02)\n'
                'with open(sys.argv[1] + ".part", "w") as f:\n'
                '    f.write(str(os.getpid()))\n'
                'os.replace(sys.argv[1] + ".part", sys.argv[1])\n'
                'time.sleep(float(sys.argv[3]))\n', encoding='utf-8')
            keep_grace = globals()['KILL_GRACE']
            globals()['KILL_GRACE'] = 0.5       # 待つ長さそのものは、この試験では見ない
            try:
                for label, stay, limits in (('時間切れ', '120', (1, 20)), ('段が普通に終わったあと', '0', (60,))):
                    for limit in limits:
                        one, two = Path(td) / f'{label}.1', Path(td) / f'{label}.2'
                        one.unlink(missing_ok=True)
                        two.unlink(missing_ok=True)
                        run_once(f'合図を無視する段（{label}）', [py, str(stubborn), str(one), str(two), stay], limit)
                        if one.exists():
                            break
                    pids = [x.read_text(encoding='utf-8') for x in (one, two) if x.exists()]
                    check(len(pids) == 2 and gone(*pids, seconds=8),
                          f'**{label}: 止める合図を無視する段か、その子が残っている**: {pids}')
                    for x in pids:
                        if alive(x):
                            os.kill(int(x), signal.SIGKILL)
            finally:
                globals()['KILL_GRACE'] = keep_grace

            # **入れ子で回した段が合図を無視しても、外側の時間切れのあとに残らない**
            for limit in (1.5, 20):
                one = Path(td) / 'nested.1'
                one.unlink(missing_ok=True)
                main(['--name', '入れ子', '--timeout', str(limit), '--',
                      py, str(Path(__file__).resolve()), '--name', '内側', '--',
                      py, str(stubborn), str(one), '-', '120'])
                if one.exists():
                    break
            pid = one.read_text(encoding='utf-8') if one.exists() else ''
            check(pid and gone(pid, seconds=8), f'**入れ子の内側の段が、外側の時間切れのあとも残っている**: {pid}')
            if pid and alive(pid):
                os.kill(int(pid), signal.SIGKILL)

        # **たまに落ちる**: 3回に1回だけ落ちる段
        counter = Path(td) / 'count'
        flaky = ('from pathlib import Path\n'
                 f'p = Path({str(counter)!r})\n'
                 'n = int(p.read_text()) + 1 if p.exists() else 1\n'
                 'p.write_text(str(n))\n'
                 'raise SystemExit(1 if n % 3 == 0 else 0)\n')
        check(run_repeat('たまに落ちる段', [py, '-c', flaky], 30, 6) == 1,
              '6回中2回落ちる段を違反（1）にしていない')
        # 違反と時間切れが混ざったら、違反（時間切れの 2 で違反を隠さない）
        rows = iter([(1, False), (2, True)])
        keep_once = run_once
        globals()['run_once'] = lambda *a, **k: next(rows)
        try:
            check(run_repeat('違反と時間切れ', [], 1, 2) == 1, '**続けて回した中の違反が、ほかの回の時間切れに隠れた**')
        finally:
            globals()['run_once'] = keep_once
        check(run_repeat('続けて2を返す段', [py, '-c', 'raise SystemExit(2)'], 30, 2) == 1,
              '続けて回して、時間切れでない 2 だけのときに 1 でない（1回でも通らなければ 1）')
        check(main(['--name', '毎回通る段', '--repeat', '5', '--', py, '-c', 'pass']) == 0,
              '毎回通る段を通していない')
        check(run_repeat('ときどき止まる段',
                         [py, '-c', 'import time; time.sleep(60)'], 1, 1) == 2,
              '続けて回す中の時間切れを確かめられなかった（2）にしていない')

        # ── 結果の4つの区別と控え（#240・#225）────────────────────────
        t = Path(td)
        res = t / 'results.jsonl'

        def go(name, *opts, cmd=('-c', 'pass')):
            return main(['--name', name, '--result-file', str(res), *opts, '--', py, *cmd])

        def last(name):
            rows = [d for d in read_results(res) if d['name'] == name]
            return rows[-1] if rows else {}

        check(go('通過') == 0 and last('通過').get('status') == 'pass',
              '通った段を pass と控えていない')
        check(go('違反', cmd=('-c', 'raise SystemExit(1)')) == 1
              and last('違反').get('status') == 'fail', '違反を fail と控えていない')
        check(go('ほかのコード', cmd=('-c', 'raise SystemExit(3)')) == 3
              and last('ほかのコード').get('status') == 'fail', '0・1・2 以外のコードを fail のまま返していない')
        check(go('段が2', cmd=('-c', 'raise SystemExit(2)')) == 2
              and last('段が2').get('reason') == 'stage_said',
              '段が返した 2 を未実施（stage_said）と控えていない')
        check(go('止まる', '--timeout', '1', cmd=('-c', 'import time; time.sleep(60)')) == 2
              and last('止まる').get('status') == 'aborted' and last('止まる').get('reason') == 'timeout',
              '時間切れを中断（aborted）と控えていない')
        check(main(['--name', '無いコマンド', '--result-file', str(res), '--',
                    'この名前のコマンドは無い']) == 2
              and last('無いコマンド').get('reason') == 'cannot_start',
              '始められないコマンドを未実施（cannot_start）と控えていない')

        # 途中経過（#232）: 時間切れで、測った物と測っていない物を出す
        def told(nm, lines, tail='', *argv):
            code = ('import os, time\n'
                    'with open(os.environ["HARNESS_STAGE_PROGRESS"], "a", encoding="utf-8") as f:\n'
                    f'    f.write({lines!r})\n{tail}')
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                rc = go(nm, *argv, cmd=('-c', code))
            return rc, last(nm), err.getvalue()
        plan = ''.join(f'plan\t画面{i}\n' for i in range(1, 5))
        hang = 'time.sleep(60)\n'
        for limit in ('3', '30'):       # 混んでいて書く前に切れたら、長くしてもう1回
            rc, d, err = told('途中', plan + 'done\t画面1\ndone\t画面3\n', hang, '--timeout', limit)
            if d.get('progress'):
                break
        check(rc == 2 and d.get('reason') == 'timeout' and d.get('progress') == {
            'total': 4, 'measured': 2, 'failed': [], 'left': ['画面2', '画面4']}
            and '測った 2 件・未測定 2 件（予定 4 件）' in err and '測っていない: 画面2' in err,
            f'時間切れで、測った件と測っていない件を出していない: {rc} {d} {err}')
        for limit in ('3', '30'):
            rc, d, err = told('途中・違反', plan + 'failed\t画面1\n', hang, '--timeout', limit)
            if d.get('progress'):
                break
        check(rc == 1 and d.get('status') == 'fail' and '違反があった: 画面1' in err,
              f'**測り終えた中の違反が、時間切れに隠れた**: {rc} {d} {err}')
        rc, d, err = told('途中を書かない', '', hang, '--timeout', '1')
        check(rc == 2 and 'progress' not in d and 'どこまで測ったかは分かりません' in err,
              f'途中経過の無い時間切れで、分からないと言っていない: {rc} {d} {err}')
        full = plan + ''.join(f'done\t画面{i}\n' for i in range(1, 5))
        rc, d, _ = told('全部測った', full)
        check(rc == 0 and d.get('status') == 'pass' and d['progress']['left'] == [], f'全部測った段が通らない: {rc} {d}')
        rc, d, _ = told('同じ設定を2回・2回目が欠ける', full + plan + 'done\t画面1\n')
        check(rc == 2 and d['progress']['total'] == 8 and d['progress']['measured'] == 5 and len(d['progress']['left']) == 3,
              f'同じ名前の2回目の測り残しが、1回目に隠れた: {rc} {d}')
        rc, d, _ = told('同じ設定を2回・全部測った', full + full)
        check(rc == 0 and d['progress']['left'] == [], f'同じ設定を2回とも測った段が通らない: {rc} {d}')
        for nm, lines, part in (('束が欠けた', plan + 'done\t画面1\n', '4 件のうち 3 件を測っていません'),
                                ('違反なのに 0', plan + full[len(plan):].replace('done\t画面2', 'failed\t画面2'), '終了コードは 0 なのに'),
                                ('予定に無い', full + 'done\t画面9\n', '予定に無い物'), ('読めない', full + 'done 画面1\n', '読めない行')):
            rc, d, _ = told(nm, lines)
            check(rc == 2 and d.get('reason') == 'self_reported' and part in d['reports'][0], f'{nm}: 通過にした: {rc} {d}')
        rc, d, _ = told('違反のまま', plan, 'raise SystemExit(1)\n')
        check(rc == 1 and d.get('status') == 'fail', f'測り残しで、違反が未実施に変わった: {rc} {d}')
        flag = t / 'second.txt'
        rc, d, _ = told('続けて・1回目だけ欠ける', plan, f'import pathlib\np = pathlib.Path({str(flag)!r})\n'
                        'if p.exists():\n    open(os.environ["HARNESS_STAGE_PROGRESS"], "a", encoding="utf-8").write('
                        f'{full[len(plan):]!r})\np.write_text("x")\n', '--repeat', '2')
        check(rc == 2 and len(d['progress']['left']) == 4, f'続けて回した1回目の測り残しが、2回目に隠れた: {rc} {d}')

        # 準備不足: 回さずに未実施にして、何が無いかを控える
        marker = t / 'ran.txt'
        touch = ('-c', f'open({str(marker)!r}, "w").write("x")')
        rc = go('準備不足', '--needs', f'dir:{t / "node_modules"}::npm ci', cmd=touch)
        d = last('準備不足')
        check(rc == 2 and d.get('status') == 'not_run' and d.get('reason') == 'missing',
              f'無いフォルダを準備不足にしていない: rc={rc} {d}')
        check(not marker.exists(), '**準備不足なのに、段のコマンドを回した**')
        check(d.get('missing') and d['missing'][0]['how'] == 'npm ci', '足りない物と直し方を控えていない')
        (t / 'node_modules').mkdir()
        check(go('空のフォルダ', '--needs', f'dir:{t / "node_modules"}') == 2,
              '空のフォルダを「在る」と数えた（空の node_modules で段が回る）')
        (t / 'node_modules' / 'x').write_text('x', encoding='utf-8')
        check(go('揃った', '--needs', f'dir:{t / "node_modules"}', '--needs', f'path:{t}') == 0,
              '準備が揃っているのに回さない')
        check(go('submodule', '--needs', f'submodule:{t / "node_modules"}') == 2,
              '.git の無いフォルダを submodule として数えた')
        (t / 'node_modules' / '.git').write_text('gitdir: x', encoding='utf-8')
        check(go('submodule ok', '--needs', f'submodule:{t / "node_modules"}') == 0,
              '取り込まれた submodule で回さない')
        check(go('無いコマンドの準備', '--needs', 'cmd:この名前のコマンドは無い') == 2,
              'PATH に無いコマンドを準備不足にしていない')
        check(go('在るパス', '--needs', f'path:{t / "無い"}') == 2, '無いパスを準備不足にしていない')
        # 環境変数（この道具の中で読むので、os.environ を一時的に変える）
        key = 'HARNESS_SELFTEST_NEED'
        os.environ.pop(key, None)
        check(go('環境変数なし', '--needs', f'env:{key}') == 2, '入っていない環境変数を準備不足にしていない')
        check(go('環境変数のパスなし', '--needs', f'envpath:{key}') == 2,
              '入っていない環境変数（パス）を準備不足にしていない')
        os.environ[key] = str(t / '無い')
        check(go('環境変数あり', '--needs', f'env:{key}') == 0, '入っている環境変数で回さない')
        check(go('指す先が無い', '--needs', f'envpath:{key}') == 2,
              '環境変数が指すパスが無いのに回した（原本の置き場が空振り）')
        os.environ[key] = str(t)
        check(go('指す先が在る', '--needs', f'envpath:{key}') == 0, '環境変数が指すパスが在るのに回さない')
        os.environ.pop(key, None)
        check(go('書き方が違う', '--needs', 'なにか') == 2 and last('書き方が違う').get('reason') == 'bad_args',
              '読めない --needs を黙って通した')

        # 前提の段: 通っていなければ、後ろの段は回さずに未実施
        marker.unlink(missing_ok=True)
        rc = go('後ろの段', '--after', '違反', cmd=touch)
        d = last('後ろの段')
        check(rc == 2 and d.get('reason') == 'blocked' and d['blocked_by'][0]['status'] == 'fail',
              f'前提の段が不合格なのに、後ろの段を未実施（blocked）にしていない: rc={rc} {d}')
        check(not marker.exists(), '**前提の段が落ちているのに、後ろの段のコマンドを回した**')
        check(go('通った段のあと', '--after', '通過') == 0, '前提の段が通っているのに回さない')
        check(go('孫の段', '--after', '後ろの段') == 2, '未実施の段を前提にした段を回した（連鎖が切れる）')
        check(go('時間切れのあと', '--after', '止まる') == 2, '中断した段を前提にした段を回した')
        check(go('無い段のあと', '--after', '走っていない段') == 2
              and last('無い段のあと')['blocked_by'][0]['status'] is None,
              '結果の無い段を前提にした段を回した（名前の書き間違いが通る）')

        # 段が自分で「一部を確かめていない」と書く（終了コード 0 でも通過にしない）
        say = ('-c', 'import os\n'
                     f'open(os.environ[{REPORT_ENV!r}], "a", encoding="utf-8")'
                     '.write("not_run\\t原本の PDF がありません\\n")\n')
        rc = go('自分で言う段', cmd=say)
        d = last('自分で言う段')
        check(rc == 2 and d.get('status') == 'not_run' and d.get('reason') == 'self_reported'
              and d.get('reports') == ['原本の PDF がありません'],
              f'**確かめていないと書いた段を、終了コード 0 のまま通過にした**: rc={rc} {d}')
        check(go('言って落ちる段', cmd=('-c', say[1] + 'raise SystemExit(1)\n')) == 1
              and last('言って落ちる段').get('status') == 'fail',
              '違反した段が「一部を確かめていない」と書いたら、違反が消えた')
        check(not list(t.glob('harness_stage_report.*')), '段の申告のファイルを消していない')

        # **申告の書き間違いを、黙って通過にしない**（監査で通過になった5通りと、空の行）
        def report_cmd(text):
            return ('-c', 'import os\n'
                          f'open(os.environ[{REPORT_ENV!r}], "a", encoding="utf-8").write({text!r})\n')
        for label, text in (('echo の \\t', 'not_run\\t原本がありません\n'),
                            ('空白で区切る', 'not_run 原本がありません\n'),
                            ('大文字', 'NOT_RUN\t原本がありません\n'),
                            ('理由だけ', '原本がありません\n'),
                            ('別の語', 'skipped\t原本がありません\n')):
            rc = go(f'書き間違い（{label}）', cmd=report_cmd(text))
            d = last(f'書き間違い（{label}）')
            check(rc == 2 and d.get('status') == 'not_run' and d.get('reason') == 'bad_report'
                  and d.get('bad_reports') == [text.strip()],
                  f'**申告の書き間違い（{label}）を、黙って通過にした**: rc={rc} {d}')
        rc = go('正しい行と読めない行', cmd=report_cmd('not_run\t原本がありません\nたぶん大丈夫\n'))
        d = last('正しい行と読めない行')
        check(rc == 2 and d.get('reason') == 'self_reported' and d.get('reports') == ['原本がありません']
              and d.get('bad_reports') == ['たぶん大丈夫'],
              f'正しい行と読めない行が混ざった申告の控えが違う: rc={rc} {d}')
        two = t / 'two.txt'
        two.write_text('aborted\tポート\nnot_run\t原本\nABORTED\t謎\n', encoding='utf-8')
        check(read_report(two) == (['原本'], ['ABORTED\t謎']) and read_aborts(two) == ['ポート'],
              '「中断」の正しい行を読めない行にした、または大文字の行を拾った')
        rc = go('担当でない機体', cmd=report_cmd('elsewhere\t担当は Mac mini\n'))
        d = last('担当でない機体')
        check(rc == 0 and d.get('status') == 'pass' and d.get('elsewhere') == ['担当は Mac mini'],
              f'担当でない機体で飛ばした段を止めた、または見ていない印を控えに残していない: rc={rc} {d}')
        check(go('空の行だけ', cmd=report_cmd('\n  \n')) == 0 and last('空の行だけ').get('status') == 'pass',
              '空の行だけの申告を、読めない行として落とした')
        check(go('読めない行と違反', cmd=('-c', report_cmd('謎\n')[1] + 'raise SystemExit(1)\n')) == 1
              and last('読めない行と違反').get('status') == 'fail',
              '違反した段の申告に読めない行があったら、違反が消えた')

        # 指摘の一覧（#208）: 同じ目印は数え、途中までなら印を付ける。合否は変えない。書いたのに 0 なら未実施
        def tell_cmd(body, code):
            return ('-c', f'import os\nopen(os.environ[{FINDINGS_ENV!r}], "a", encoding="utf-8").write({body!r})\nraise SystemExit({code})\n')
        rows = 'finding\tx\tX 1\nfinding\tx\tX 2\nfinding\ty\tY\n'
        rc = go('指摘を書く段', cmd=tell_cmd(rows, 1))
        d = last('指摘を書く段')
        check(rc == 1 and d.get('findings') == {'items': [{'id': 'x', 'n': 2, 'say': 'X 1'}, {'id': 'y', 'n': 1, 'say': 'Y'}], 'partial': []},
              f'指摘の一覧を控えていない: rc={rc} {d}')
        check(go('指摘は途中まで', cmd=tell_cmd(rows + 'partial\t読めない物\n謎\n', 1)) == 1
              and len(last('指摘は途中まで')['findings']['partial']) == 2, '途中までの印か、読めない行を落とした')
        check(go('指摘を書いて 0', cmd=tell_cmd(rows, 0)) == 2 and last('指摘を書いて 0').get('status') == 'not_run', '指摘を書いた段を、通過にした')
        check(go('指摘なし') == 0 and 'findings' not in last('指摘なし'), '何も書かない段に、空の一覧を付けた')
        # 試験の段が、違反の見本に道具を当てる形。中の道具の指摘は、段の指摘ではない。段が直に起こした道具の指摘は残す
        inner = f'import sys; sys.path.insert(0, {str(Path(__file__).resolve().parent)!r}); import _findings; _findings.tell([("k", "K")])'
        check(go('違反の見本を使う試験', cmd=('-c', f'import subprocess, sys; subprocess.run([sys.executable, "-c", {inner!r}], check=True)')) == 0
              and 'findings' not in last('違反の見本を使う試験'), '見本の違反を、段の指摘に数えた')
        check(go('直に起こした道具', cmd=('-c', inner + '; raise SystemExit(1)')) == 1 and last('直に起こした道具')['findings']['items'][0]['id'] == 'k', '直に起こした道具の指摘を控えていない')
        go('続けて指摘', '--repeat', '2', cmd=tell_cmd(rows, 1))
        check([i['n'] for i in last('続けて指摘')['findings']['items']] == [2, 1], '続けて回すと、指摘が回数ぶん増える')

        # 報せの段（note）と、続けて回す段
        check(go('報せ', '--note') == 0 and last('報せ').get('note') is True, '報せの段の印を控えていない')
        check(go('続けて回す', '--repeat', '3') == 0 and last('続けて回す').get('repeat') == 3,
              '続けて回した回数を控えていない')

        # 回さずに準備だけ見る
        marker.unlink(missing_ok=True)
        pre = t / 'pre.jsonl'

        def pf(name, *opts):
            return main(['--name', name, '--result-file', str(pre), '--preflight', *opts,
                         '--', py, *touch])

        check(pf('宣言なし') == 0 and pf('揃い', '--needs', f'path:{t}') == 0, '準備が揃っているのに 0 でない')
        check(pf('不足', '--needs', f'path:{t / "無い"}') == 2, '準備の不足を 2 で返さない')
        check(pf('不足のあと', '--after', '不足') == 2, '準備が足りない段を前提にした段を「準備あり」にした')
        check(pf('揃いのあと', '--after', '揃い') == 0, '準備が揃った段を前提にした段を止めた')
        check(not marker.exists(), '**準備だけ見るはずが、段のコマンドを回した**')
        rows = read_results(pre)
        check(all(r.get('preflight') and 'status' not in r for r in rows),
              '準備の確かめを、段の結果（通過・不合格）として控えた')

        # 控えが壊れているとき
        bad = t / 'bad.jsonl'
        bad.write_text('{壊れた\n', encoding='utf-8')
        try:
            read_results(bad)
            check(False, '壊れた控えを 0 件として読んだ')
        except ValueError:
            pass
        check(check_after(['通過'], str(bad)) and check_after([], str(bad)) == [],
              '壊れた控えで、前提の段を通ったことにした')
        check(write_result(str(t / '無いフォルダ' / 'r.jsonl'), {'name': 'x'}) is False,
              '控えに書けないのに、書けたことにした')
        check(write_result(None, {'name': 'x'}) is True, '控えの指定が無いときに失敗にした')

    check(exit_code_of('pass', 0) == 0 and exit_code_of('fail', 3) == 3
          and exit_code_of('fail', 2) == 1 and exit_code_of('not_run', 0) == 2
          and exit_code_of('aborted', 2) == 2, '状態と終了コードの対応が変わった')
    check(classify(0, False, True, []) == ('pass', 'passed')
          and classify(1, False, True, ['x']) == ('fail', 'violation')
          and classify(0, False, True, ['x']) == ('not_run', 'self_reported')
          and classify(0, False, True, [], ['謎']) == ('not_run', 'bad_report')
          and classify(0, False, True, ['x'], ['謎']) == ('not_run', 'self_reported')
          and classify(1, False, True, [], ['謎']) == ('fail', 'violation')
          and classify(2, True, True, []) == ('aborted', 'timeout')
          and classify(2, False, True, []) == ('not_run', 'stage_said')
          and classify(2, False, False, [], (), (), 'exited') == ('not_run', 'cannot_start'), '終わり方の分け方が変わった')
    for code in (-15, -9, -1, -2, 143, 137, 129, 130):
        check(classify(code, False, True, [], ['謎']) == ('aborted', 'killed'), f'**外から止められた段（{code}）を、違反と言った**')
        check(exit_code_of('aborted', code) == code, f'**外から止められた段（{code}）を 2 にした。宣言で関門を通ってしまう**')
        check(classify(code, False, True, [], failed=['違反']) == ('fail', 'violation') and exit_code_of('fail', code) == 1,
              f'**止められる前に書いた違反（{code}）が消えた**')
    check('で止まりました' in killed_ja(-15) and 'SIGTERM' in killed_ja(-15), 'じかに止められた段を、止められたと言わない')
    for code in (129, 130, 137, 143):
        check('分かりません' in killed_ja(code) and '止まりました' not in killed_ja(code) and str(code) in killed_ja(code),
              f'**段が自分で返したかもしれない番号（{code}）を、止められたと言い切った**')
    for code in (-11, -6, 139, 134, 128, 126):
        check(classify(code, False, True, []) == ('fail', 'violation'), f'段の中身の異常終了（{code}）を、外から止めたことにした')
    for code in (1, 3, 127):
        check(classify(code, False, True, ['x'], ['謎'], ['容量'], 'exited') == ('fail', 'violation'),
              f'**環境に何かあると、違反（{code}）が消える**')
    for code in (0, 2):
        check(classify(code, False, True, [], [], ['容量'], 'exited') == ('aborted', 'env_reported')
              and classify(code, False, True, ['x'], ['謎'], [], 'exited') == ('aborted', 'server_died'),
              f'終了コード {code} の段の、環境の理由の分け方が変わった')
    keep_depth = os.environ.get(DEPTH_ENV)
    try:
        waits = []
        for depth in ('', '1', '2', '99', 'なにか'):
            os.environ[DEPTH_ENV] = depth
            waits.append(grace())
        check(waits[0] == KILL_GRACE and waits[1] * 2 < waits[0] and waits[2] * 2 < waits[1]
              and waits[3] > 0 and waits[4] == KILL_GRACE, f'入れ子の内側の待ち方が変わった: {waits}')
    finally:
        os.environ.pop(DEPTH_ENV, None)
        if keep_depth is not None:
            os.environ[DEPTH_ENV] = keep_depth
    check(parse_need('dir:a/b::npm ci') == ('dir', 'a/b', 'npm ci')
          and parse_need('path:C:/x') == ('path', 'C:/x', '')
          and parse_need('謎:a') is None and parse_need('dir:') is None, '--needs の読み方が変わった')
    check(need_missing('謎', 'x') is not None, '知らない種類の準備を「揃っている」にした')

    check(main(['--name', '空', '--']) == 2, 'コマンドが無いのに通した')
    check(main(['--name', '負', '--timeout', '0', '--', py, '-c', 'pass']) == 2,
          '時間切れが 0 秒以下なのに通した')
    check(main(['--name', '回数', '--repeat', '0', '--', py, '-c', 'pass']) == 2,
          '回数が 0 なのに通した（空振り）')

    # ── 止め方・後始末・サーバー・空き容量（#248・#247）────────────────
    check(_has_bare('x $HARNESS_CONFIG y', 'HARNESS_CONFIG') and not _has_bare('$HARNESS_CONFIG2', 'HARNESS_CONFIG')
          and _has_bare('$HARNESS_CONFIG2 $HARNESS_CONFIG', 'HARNESS_CONFIG') and not _has_bare('', 'HARNESS_CONFIG'),
          '設定の名前の見分け（後ろに数字があるか）が変わった')
    check(set(ABORT_REASONS) | set(SERVER_NOT_RUN) <= set(REASON_JA), '理由の名前に、言い方の無いものがある')

    with tempfile.TemporaryDirectory() as td2:
        t = Path(td2)
        res = t / 'results.jsonl'
        me = str(Path(__file__).resolve())

        def last(name):
            rows = [d for d in read_results(res) if d['name'] == name]
            return rows[-1] if rows else {}

        def wait_text(path, seconds=60):
            end = time.monotonic() + seconds
            while time.monotonic() < end:
                try:
                    text = Path(path).read_text(encoding='utf-8')
                except OSError:
                    text = ''
                if text.endswith('\n'):
                    return text.split()
                time.sleep(0.05)
            return []

        # 段の役: 孫を起こし、自分・孫の PID と、渡された一時フォルダ・ポートを書いてから待つ
        kid = t / 'kid.py'
        kid.write_text(
            'import os, subprocess, sys, time\n'
            'p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])\n'
            'tmp = os.environ.get("HARNESS_STAGE_TMP", "")\n'
            'if tmp:\n'
            '    open(os.path.join(tmp, "big.bin"), "w").write("x")\n'
            'with open(sys.argv[1], "w", encoding="utf-8") as f:\n'
            '    f.write(" ".join([str(os.getpid()), str(p.pid), tmp or "-", os.environ.get("HARNESS_PORT", "-")]) + "\\n")\n'
            'time.sleep(float(sys.argv[2]) if len(sys.argv) > 2 else 60)\n'
            'sys.exit(int(sys.argv[3]) if len(sys.argv) > 3 else 0)\n', encoding='utf-8')
        site = t / 'site'
        site.mkdir()
        (site / 'index.html').write_text('HELLO', encoding='utf-8')
        serve = f'"{py}" -m http.server @PORT@ --bind 127.0.0.1 --directory "{site}"'
        # 段の役: 渡された URL を読んで、中身が合えば 0
        fetch = t / 'fetch.py'
        fetch.write_text(
            'import socket, sys, urllib.parse\n'
            'u = urllib.parse.urlsplit(sys.argv[1])\n'
            'c = socket.create_connection((u.hostname, u.port), timeout=10)\n'
            'c.sendall(("GET " + (u.path or "/") + " HTTP/1.0\\r\\n\\r\\n").encode())\n'
            'data = b""\n'
            'while True:\n'
            '    part = c.recv(4096)\n'
            '    if not part:\n'
            '        break\n'
            '    data += part\n'
            'sys.exit(0 if data.endswith(sys.argv[2].encode()) else 1)\n', encoding='utf-8')

        if os.name != 'nt':
            # **止める合図**: 段・孫・サーバーを止め、一時フォルダを消し、中断と控える
            for sig, want in ((signal.SIGTERM, 2), (signal.SIGHUP, 2), (signal.SIGINT, -signal.SIGINT)):
                nm = f'止める段 {sig.name}'
                out = t / f'pids.{sig.name}'
                p = subprocess.Popen([py, me, '--name', nm, '--result-file', str(res), '--serve', serve,
                                      '--', py, str(kid), str(out)],
                                     stderr=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                     start_new_session=True)
                got = wait_text(out)
                check(len(got) == 4, f'{sig.name}: 段が始まらない')
                if len(got) != 4:
                    p.kill()
                    continue
                stage_pid, grand_pid, stage_tmp, port = got
                check(Path(stage_tmp).is_dir() and stage_env.probe(int(port)) is not None,
                      f'{sig.name}: 段ごとの一時フォルダか、サーバーが用意されていない')
                p.send_signal(sig)
                try:
                    rc = p.wait(timeout=30)
                except subprocess.TimeoutExpired:
                    p.kill()
                    rc = None
                check(rc == want, f'{sig.name}: 終わり方が {rc}（{want} のはず）')
                check(gone(stage_pid, grand_pid),
                      f'{sig.name}: 止める合図のあと、段か、段が起こした子が残っている')
                check(closed(port), f'{sig.name}: 止める合図のあと、検査用のサーバーが残っている')
                check(not Path(stage_tmp).exists() and not Path(stage_tmp).parent.exists(),
                      f'{sig.name}: 止める合図のあと、段ごとの一時フォルダが残っている')
                r = last(nm)
                check(r.get('status') == 'aborted' and r.get('reason') == 'interrupted'
                      and r.get('signal') == sig.name and r.get('exit_code') == 2,
                      f'{sig.name}: 中断と控えていない: {r}')

            # **端末の Ctrl-C の形**: 前面の組（shell とこの道具）に SIGINT。次の段へ進まない
            out, mark = t / 'pids.ctrlc', t / 'next'
            script = (f'"{py}" "{me}" --name 段1 -- "{py}" "{kid}" "{out}"; echo 次 > "{mark}"')
            shell = shutil.which('bash') or shutil.which('sh')
            p = subprocess.Popen([shell, '-c', script], stderr=subprocess.DEVNULL, start_new_session=True)
            got = wait_text(out)
            if len(got) == 4:
                os.killpg(p.pid, signal.SIGINT)
                p.wait(timeout=30)
                check(gone(got[0], got[1]), 'Ctrl-C のあと、段か、段が起こした子が残っている')
                check(not mark.exists(), 'Ctrl-C のあと、shell が次の段へ進んだ')
            else:
                p.kill()
                check(False, 'Ctrl-C の形: 段が始まらない')

            # **呼び出し元が居なくなった**（検査の入口が強制終了された）: 段を止める
            out = t / 'pids.orphan'
            mid = subprocess.Popen(
                [py, '-c', 'import subprocess, sys, time\n'
                           'subprocess.Popen(sys.argv[1:], stderr=subprocess.DEVNULL)\n'
                           'time.sleep(60)\n',
                 py, me, '--name', '親が消える段', '--result-file', str(res), '--', py, str(kid), str(out)])
            got = wait_text(out)
            if len(got) == 4:
                mid.kill()
                mid.wait()
                check(gone(got[0], got[1]),
                      '呼び出し元が居なくなったあと、段か、段が起こした子が残っている')
                until(lambda: res.exists() and last('親が消える段'))
                r = last('親が消える段')
                check(r.get('reason') == 'interrupted' and r.get('signal') == 'parent_gone',
                      f'呼び出し元が居なくなったことを控えていない: {r}')
            else:
                mid.kill()
                check(False, '呼び出し元が居なくなる形: 段が始まらない')

            # **始めから無視されている合図**（nohup など）は、無視のまま
            out = t / 'pids.ignored'
            p = subprocess.Popen([py, '-c', 'import signal, subprocess, sys\n'
                                            'signal.signal(signal.SIGHUP, signal.SIG_IGN)\n'
                                            'sys.exit(subprocess.call(sys.argv[1:]))\n',
                                  py, me, '--name', '無視', '--result-file', str(res), '--',
                                  py, str(kid), str(out), '1.5'],
                                 stderr=subprocess.DEVNULL, start_new_session=True)
            got = wait_text(out)
            if len(got) == 4:
                try:
                    os.killpg(p.pid, signal.SIGHUP)
                except (ProcessLookupError, PermissionError):
                    pass            # 機体が混んでいて、合図を送る前に段が終わった
            check(p.wait(timeout=30) == 0 and last('無視').get('status') == 'pass',
                  f'始めから無視されている合図で、段を止めた: {last("無視")}')

            # **段が普通に終わったあと**に残った子も止める（結果は変えない）
            out = t / 'pids.left'
            rc = main(['--name', '子を残す段', '--result-file', str(res), '--', py, str(kid), str(out), '0.2'])
            got = wait_text(out)
            check(rc == 0 and len(got) == 4 and gone(got[1]), '段が終わったあと、段が起こした子が残っている')
            check(last('子を残す段').get('status') == 'pass' and last('子を残す段').get('leftover_stopped') is True,
                  f'子を残した段の控えが違う: {last("子を残す段")}')
            check('leftover_stopped' not in last('通る段') and main(
                ['--name', '通る段', '--result-file', str(res), '--', py, '-c', 'pass']) == 0
                and 'leftover_stopped' not in last('通る段'), '子を残していない段を、残したことにした')

        # **段ごとの一時フォルダ**: 通っても・落ちても・時間切れでも消す。検査の作業フォルダの下に作る
        run_dir = t / 'run'
        run_dir.mkdir()
        keep_run = os.environ.get('HARNESS_RUN_DIR')
        os.environ['HARNESS_RUN_DIR'] = str(run_dir)
        try:
            for nm, argv, want in (('一時・通る', ['0', '0'], 0), ('一時・落ちる', ['0', '1'], 1),
                                   ('一時・止まる', ['60'], 2)):
                out = t / f'pids.{nm}'
                for limit in (('1', '30') if want == 2 else ('60',)):   # 混んでいて始まる前に切れたら、もう1回
                    rc = main(['--name', nm, '--result-file', str(res), '--timeout', limit,
                               '--', py, str(kid), str(out), *argv])
                    got = wait_text(out, 1)
                    if got:
                        break
                check(rc == want and len(got) == 4 and got[2] != '-', f'{nm}: 終了コードが {rc}')
                if len(got) == 4:
                    check(str(Path(got[2]).resolve()).startswith(str(run_dir.resolve())),
                          f'{nm}: 一時フォルダが、検査の作業フォルダの下に無い')
                    check(not Path(got[2]).exists(), f'{nm}: 段ごとの一時フォルダが残っている')
                    check(os.name == 'nt' or gone(got[1]), f'{nm}: 段が起こした子が残っている')
            check(list(run_dir.iterdir()) == [], f'検査の作業フォルダに、段の物が残っている: {list(run_dir.iterdir())}')
        finally:
            os.environ.pop('HARNESS_RUN_DIR', None)
            if keep_run is not None:
                os.environ['HARNESS_RUN_DIR'] = keep_run

        # 検査の作業フォルダが無いとき（この道具だけで回したとき）は、一時フォルダの置き場に作り、
        # **持ち主の印を付ける**（この道具が強制終了されても、次の検査の始めに回収できるように）
        seen = t / 'seen.json'
        peek = ('import json, os, shutil, sys\n'
                'top = os.path.dirname(os.environ["HARNESS_STAGE_TMP"])\n'
                'shutil.copy(os.path.join(top, ".harness-owner.json"), sys.argv[1])\n'
                'open(sys.argv[1] + ".dir", "w", encoding="utf-8").write(top)\n')
        keep_run = os.environ.pop('HARNESS_RUN_DIR', None)
        try:
            rc = main(['--name', '印', '--result-file', str(res), '--', py, '-c', peek, str(seen)])
        finally:
            if keep_run is not None:
                os.environ['HARNESS_RUN_DIR'] = keep_run
        try:
            mark = json.loads(seen.read_text(encoding='utf-8'))
            top = Path(str(seen) + '.dir').read_text(encoding='utf-8')
        except (OSError, ValueError):
            mark, top = {}, ''
        check(rc == 0 and mark.get('pid') == os.getpid() and mark.get('kind') == 'stage'
              and mark.get('tool') == stage_env.OWNER_TOOL and mark.get('path') == os.path.realpath(top)
              and os.path.dirname(os.path.realpath(top)) == os.path.realpath(tempfile.gettempdir())
              and not Path(top).exists(),
              f'段ごとの一時フォルダに、持ち主の印が無いか、置き場が違う: {mark} {top}')

        # 一時フォルダを作れない: 容量が尽きていれば中断、ほかは未実施。どちらもコマンドは回さない
        ran = t / 'ran'
        keep_mk = tempfile.mkdtemp
        for no, want in ((errno.ENOSPC, ('aborted', 'disk_full')), (errno.EACCES, ('not_run', 'cannot_start'))):
            def boom(*a, _no=no, **k):
                raise OSError(_no, '作れない')
            tempfile.mkdtemp = boom
            try:
                rc = main(['--name', f'作れない {no}', '--result-file', str(res), '--',
                           py, '-c', f'open({str(ran)!r}, "w").close()'])
            finally:
                tempfile.mkdtemp = keep_mk
            r = last(f'作れない {no}')
            check(rc == 2 and (r.get('status'), r.get('reason')) == want and not ran.exists(),
                  f'一時フォルダを作れないときの分け方が違う: {r}')

        # ── 空き容量: 宣言したときだけ見る
        huge = f'{10 ** 9}G'
        rc = main(['--name', '空きが無い', '--result-file', str(res), '--min-free', huge, '--',
                   py, '-c', f'open({str(ran)!r}, "w").close()'])
        r = last('空きが無い')
        check(rc == 2 and r.get('status') == 'aborted' and r.get('reason') == 'disk_low'
              and r.get('free') and not ran.exists(), f'空きが足りないのに、回したか中断にしていない: {r}')
        keep_env = os.environ.pop(stage_env.MIN_FREE_ENV, None)
        try:
            check(main(['--name', '宣言なし', '--result-file', str(res), '--', py, '-c', 'pass']) == 0,
                  '宣言が無いのに、空き容量で止めた')
            os.environ[stage_env.MIN_FREE_ENV] = f'1,{huge}@{t}'
            check(main(['--name', '環境変数', '--result-file', str(res), '--', py, '-c', 'pass']) == 2
                  and last('環境変数').get('reason') == 'disk_low', '環境変数の宣言（カンマ区切り）を読んでいない')
            check(main(['--name', '引数が先', '--result-file', str(res), '--min-free', '1', '--',
                        py, '-c', 'pass']) == 0, '引数の宣言より、環境変数の宣言を先に読んだ')
        finally:
            os.environ.pop(stage_env.MIN_FREE_ENV, None)
            if keep_env is not None:
                os.environ[stage_env.MIN_FREE_ENV] = keep_env
        check(main(['--name', '足りる', '--result-file', str(res), '--min-free', f'1@{t}', '--',
                    py, '-c', 'pass']) == 0 and last('足りる').get('status') == 'pass',
              '空きが足りているのに止めた')
        check(main(['--name', '書き方', '--result-file', str(res), '--min-free', 'たくさん', '--',
                    py, '-c', 'pass']) == 2 and last('書き方').get('reason') == 'bad_args',
              '読めない空き容量の宣言で、呼び方の違いにしていない')
        rc = main(['--name', '準備・空き', '--result-file', str(res), '--preflight', '--min-free', huge,
                   '--', py, '-c', 'pass'])
        r = last('準備・空き')
        check(rc == 2 and r.get('ready') is False and r.get('declared') == 1
              and [m.get('kind') for m in r.get('missing', [])] and r['missing'][0]['kind'] == 'free',
              f'準備だけ見る入口が、空きの不足を言わない: {r}')
        check(main(['--name', '準備・空きあり', '--result-file', str(res), '--preflight', '--min-free', '1',
                    '--', py, '-c', 'pass']) == 0, '準備だけ見る入口が、足りている空きで止めた')

        # 段のあとに空きが足りない: 「確かめられなかった（2）」なら中断。**違反は不合格のまま**、通った段は通過のまま
        keep_free = stage_env.free_bytes
        calls = {'n': 0}

        def shrinking(path):
            calls['n'] += 1
            return 10 ** 12 if calls['n'] <= 1 else 5
        try:
            for nm, code, want in (('尽きた・落ちる', 1, ('fail', 'violation', 1)),
                                   ('尽きた・ほか', 3, ('fail', 'violation', 3)),
                                   ('尽きた・2', 2, ('aborted', 'disk_full', 2)),
                                   ('尽きた・通る', 0, ('pass', 'passed', 0))):
                calls['n'] = 0
                stage_env.free_bytes = shrinking
                rc = main(['--name', nm, '--result-file', str(res), '--min-free', f'100@{t}', '--',
                           py, '-c', f'raise SystemExit({code})'])
                r = last(nm)
                check((r.get('status'), r.get('reason'), rc) == want,
                      f'{nm}: 落ちたあとの空きの見方が違う: {r} rc={rc}')
            check(all(last(nm).get('free') for nm in ('尽きた・落ちる', '尽きた・2')), '尽きた空きを控えていない')
            check('空き容量' in ''.join(last('尽きた・落ちる').get('env_notes') or [])
                  and 'env_notes' not in last('尽きた・2'), f'違反の添え書きに、空きの話が無い: {last("尽きた・落ちる")}')
            stage_env.free_bytes = lambda path: 10 ** 12
            check(main(['--name', '空きあり・落ちる', '--result-file', str(res), '--min-free', f'100@{t}', '--',
                        py, '-c', 'raise SystemExit(1)']) == 1
                  and last('空きあり・落ちる').get('status') == 'fail',
                  '空きが足りているのに、落ちた段を中断にした（本物の不合格が消える）')
        finally:
            stage_env.free_bytes = keep_free

        # 段が自分で「環境の理由で止めた」と書いた
        said = ('import os, sys\n'
                'open(os.environ["HARNESS_STAGE_REPORT"], "a", encoding="utf-8").write("aborted\\t容量が尽きた\\n")\n'
                'sys.exit(int(sys.argv[1]))\n')
        rc = main(['--name', '自分で中断・違反', '--result-file', str(res), '--', py, '-c', said, '1'])
        r = last('自分で中断・違反')
        check(rc == 1 and r.get('status') == 'fail' and r.get('aborts') == ['容量が尽きた']
              and '容量が尽きた' in ''.join(r.get('env_notes') or []),
              f'**違反した段が「環境の理由」とも書いたら、違反が消えた**: rc={rc} {r}')
        for code in (2, 0):
            nm = f'自分で中断 {code}'
            rc = main(['--name', nm, '--result-file', str(res), '--', py, '-c', said, str(code)])
            r = last(nm)
            check(rc == 2 and r.get('status') == 'aborted' and r.get('reason') == 'env_reported'
                  and r.get('aborts') == ['容量が尽きた'], f'{nm}: 段が書いた中断を読んでいない: {r}')
        check(read_aborts(t / '無い') == [], '無い控えを読んで落ちた')
        # 段が申告のファイルを消した・読めなくした・フォルダに変えた: 黙って通過にしない
        for nm, how in (('申告を消す', 'os.unlink(p)'), ('申告をフォルダに', 'os.unlink(p); os.mkdir(p)')):
            for code, want in ((0, ('not_run', 'bad_report', 2)), (1, ('fail', 'violation', 1))):
                rc = main(['--name', nm, '--result-file', str(res), '--', py, '-c',
                           f'import os, sys; p = os.environ["HARNESS_STAGE_REPORT"]; {how}; sys.exit({code})'])
                r = last(nm)
                check((r.get('status'), r.get('reason'), rc) == want,
                      f'**{nm}（{code}）: 申告を読めないのに、黙って通過にした**: {r}')

        # 段が外から止められた: 違反ではなく中断。一時フォルダごと消えていても、申告の書き間違いとは言わない
        if os.name != 'nt':
            gone = 'import os, shutil, signal; shutil.rmtree(os.path.dirname(os.environ["HARNESS_STAGE_REPORT"])); '
            for nm, cmd, want in (
                    ('止められた', [py, '-c', gone + 'os.kill(os.getpid(), signal.SIGTERM)'], ('aborted', 'killed', -15)),
                    ('シェル越しに止められた', [py, '-c', 'import sys; sys.exit(143)'], ('aborted', 'killed', 143)),
                    ('異常終了', [py, '-c', 'import os, signal; os.kill(os.getpid(), signal.SIGABRT)'], ('fail', 'violation', -6)),
                    ('違反を書いてから止められた', [py, '-c', 'import os, signal, json; '
                     'open(os.environ["HARNESS_STAGE_PROGRESS"], "a").write("plan\\t画面A\\nfailed\\t画面A\\n"); '
                     'os.kill(os.getpid(), signal.SIGTERM)'], ('fail', 'violation', 1))):
                for more in ([], ['--repeat', '2']):     # 一時フォルダが消えても、続けて回す分は作り直す（#258）
                    err = io.StringIO()
                    with contextlib.redirect_stderr(err):
                        rc = main(['--name', nm, '--result-file', str(res), *more, '--', *cmd])
                    r = last(nm)
                    if more and nm == '異常終了':
                        want = ('fail', 'violation', 1)
                    check((r.get('status'), r.get('reason'), rc) == want and not r.get('bad_reports')
                          and '申告のファイルを読めません' not in err.getvalue(), f'**{nm}{more}: 止められた段の言い方が違う**: {rc} {r} {err.getvalue()}')

            # **通った回が一時フォルダごと消したら、例外で止まらず、確かめられなかったとする**（#258）
            for more in ([], ['--repeat', '3']):
                rc = main(['--name', '消して通る', '--result-file', str(res), *more, '--', py, '-c', gone + 'pass'])
                r = last('消して通る')
                check((r.get('status'), rc) == ('not_run', 2), f'**一時フォルダごと消した段{more}を、確かめられなかったとしていない**: {rc} {r}')

            # 止められた回と、2 で終わった回が混ざったら、今までどおり不合格（たまに落ちる検査）
            seen = t / '混ざる'
            rc = main(['--name', '混ざる', '--result-file', str(res), '--repeat', '2', '--', py, '-c', 'import pathlib, sys; '
                       f'p = pathlib.Path({str(seen)!r}); n = p.exists(); p.touch(); sys.exit(2 if n else 143)'])
            r = last('混ざる')
            check((r.get('status'), r.get('reason'), rc) == ('fail', 'violation', 1), f'止められた回で、ほかの回の落ち方を隠した: {rc} {r}')

        # ── 検査用のサーバー
        rc = main(['--name', '画面', '--result-file', str(res), '--serve', serve, '--',
                   py, str(fetch), '@URL@/index.html', 'HELLO'])
        r = last('画面')
        check(rc == 0 and r.get('status') == 'pass' and r.get('server', {}).get('port')
              and r['server'].get('url') == f'http://127.0.0.1:{r["server"]["port"]}',
              f'サーバーを起こして段を通していない: {r}')
        if r.get('server', {}).get('port'):
            check(closed(r['server']['port']), '段が終わったあと、検査用のサーバーが残っている')
        check(main(['--name', '画面・違う', '--result-file', str(res), '--serve', serve, '--',
                    py, str(fetch), '@URL@/index.html', 'べつの中身']) == 1
              and last('画面・違う').get('status') == 'fail', 'サーバーつきの段の不合格を、不合格にしていない')
        check(main(['--name', '画面・環境変数', '--result-file', str(res), '--serve', serve, '--', py, '-c',
                    'import os, subprocess, sys; sys.exit(subprocess.call([sys.executable, sys.argv[1], '
                    'os.environ["HARNESS_URL"] + "/index.html", "HELLO"]) or '
                    'int(os.environ["HARNESS_URL"] != "http://127.0.0.1:" + os.environ["HARNESS_PORT"]))',
                    str(fetch)]) == 0, 'URL とポートを、環境変数で段に渡していない')
        check(main(['--name', '画面・続けて', '--result-file', str(res), '--repeat', '2', '--serve', serve, '--',
                    py, str(fetch), '@URL@/index.html', 'HELLO']) == 0, 'サーバーつきの段を続けて回せない')

        # **2本を同時に回す**: ポートがぶつからず、それぞれ自分のサーバーを読む
        procs = []
        for who in ('甲', '乙'):
            d = t / f'site-{who}'
            d.mkdir()
            (d / 'index.html').write_text(f'SITE-{who}', encoding='utf-8')
            for i in range(3):
                nm = f'同時 {who}{i}'
                procs.append((nm, subprocess.Popen(
                    [py, me, '--name', nm, '--result-file', str(t / f'{nm}.jsonl'), '--serve',
                     f'"{py}" -m http.server @PORT@ --bind 127.0.0.1 --directory "{d}"', '--', py, '-c',
                     'import subprocess, sys, time; time.sleep(1); '
                     'sys.exit(subprocess.call([sys.executable, sys.argv[1], sys.argv[2], sys.argv[3]]))',
                     str(fetch), '@URL@/index.html', f'SITE-{who}'],
                    stderr=subprocess.DEVNULL, stdout=subprocess.DEVNULL)))
        ports = []
        for nm, p in procs:
            rc = p.wait(timeout=120)
            rows = read_results(t / f'{nm}.jsonl')
            check(rc == 0 and rows and rows[-1].get('status') == 'pass',
                  f'{nm}: 同時に回すと通らない: rc={rc} {rows[-1] if rows else None}')
            if rows and rows[-1].get('server'):
                ports.append(rows[-1]['server']['port'])
        check(len(ports) == 6 and len(set(ports)) == 6, f'同時に回した段のポートが重なった: {ports}')
        check(all(closed(port) for port in ports), '同時に回したあと、サーバーが残っている')

        # 設定の URL を、実行のときのものに差し替えて渡す
        conf = t / 'web.json'
        conf.write_text(json.dumps({'pages': [{'url': 'http://127.0.0.1:8802/index.html'}],
                                    'other': 'http://localhost:9999/x'}), encoding='utf-8')
        see = ('import json, os, sys\n'
               'd = json.load(open(sys.argv[1], encoding="utf-8"))\n'
               'u = os.environ["HARNESS_URL"]\n'
               'ok = d["pages"][0]["url"] == u + "/index.html" and sys.argv[1] != sys.argv[2] \\\n'
               '    and (d["other"] == u + "/x") == (sys.argv[3] == "all")\n'
               'sys.exit(0 if ok else 1)\n')
        check(main(['--name', '設定', '--result-file', str(res), '--serve', serve, '--serve-config', str(conf),
                    '--', py, '-c', see, '@CONFIG@', str(conf), 'all']) == 0,
              '設定の URL を差し替えた写しを、段に渡していない')
        check(main(['--name', '設定・名指し', '--result-file', str(res), '--serve', serve,
                    '--serve-config', str(conf), '--serve-from', 'http://127.0.0.1:8802', '--',
                    py, '-c', see, '@CONFIG1@', str(conf), 'one']) == 0,
              '頭を名指ししたのに、ほかの URL まで差し替えた')
        check(main(['--name', '設定・環境変数', '--result-file', str(res), '--serve', serve,
                    '--serve-config', str(conf), '--', 'bash' if os.name != 'nt' else py,
                    *(['-c', f'"{py}" -c \'{see}\' "$HARNESS_CONFIG" "{conf}" all'] if os.name != 'nt'
                      else ['-c', 'import os; assert os.environ["HARNESS_CONFIG"]  # HARNESS_CONFIG'])]) == 0,
              '差し替えた設定を、環境変数で段に渡していない')
        check(json.loads(conf.read_text(encoding='utf-8'))['pages'][0]['url'].endswith(':8802/index.html'),
              '元の設定を書き換えた')
        for nm, extra, cmd in (
                ('設定・渡し忘れ', ['--serve', serve, '--serve-config', str(conf)], [py, '-c', 'pass', str(conf)]),
                ('設定・2つ目を渡し忘れ', ['--serve', serve, '--serve-config', str(conf), '--serve-config', str(conf)],
                 [py, '-c', 'pass', '@CONFIG@']),
                ('設定・サーバーなし', ['--serve-config', str(conf)], [py, '-c', 'pass', '@CONFIG@']),
                ('頭・サーバーなし', ['--serve-from', 'http://127.0.0.1:1'], [py, '-c', 'pass']),
                ('待つ秒数', ['--serve', serve, '--serve-timeout', '0'], [py, '-c', 'pass']),
                ('空のサーバー', ['--serve', '  '], [py, '-c', 'pass'])):
            ran.unlink(missing_ok=True)
            rc = main(['--name', nm, '--result-file', str(res), *extra, '--', *cmd])
            check(rc == 2 and last(nm).get('reason') == 'bad_args', f'{nm}: 呼び方の違いで止めていない: {last(nm)}')
        nourl = t / 'nourl.json'
        nourl.write_text('{"pages": [{"url": "https://example.invalid/"}]}', encoding='utf-8')
        broken = t / 'broken.json'
        broken.write_text('{壊れた', encoding='utf-8')
        for nm, path in (('設定・URL なし', nourl), ('設定・壊れた', broken), ('設定・無い', t / '無い.json')):
            ran.unlink(missing_ok=True)
            rc = main(['--name', nm, '--result-file', str(res), '--serve', serve, '--serve-config', str(path),
                       '--', py, '-c', f'open({str(ran)!r}, "w").close()', '@CONFIG@'])
            r = last(nm)
            check(rc == 2 and r.get('status') == 'not_run' and r.get('reason') == 'bad_args' and not ran.exists(),
                  f'{nm}: 差し替えられない設定のまま回した: {r}')

        # サーバーが起きない・答えない: 未実施。コマンドは回さない
        for nm, cmd_s, tmo, want in (
                ('起きない', f'"{py}" -c "print(\'起動の失敗\'); raise SystemExit(3)"', '10', 'server_failed'),
                ('答えない', f'"{py}" -c "import time; time.sleep(60)"', '1', 'server_not_ready')):
            ran.unlink(missing_ok=True)
            rc = main(['--name', nm, '--result-file', str(res), '--serve', cmd_s, '--serve-timeout', tmo, '--',
                       py, '-c', f'open({str(ran)!r}, "w").close()'])
            r = last(nm)
            check(rc == 2 and r.get('status') == 'not_run' and r.get('reason') == want and not ran.exists(),
                  f'{nm}: サーバーが使えないのに回したか、理由が違う: {r}')

        # ポートがぶつかった: 環境の衝突（中断）。コマンドは回さない
        other = stage_env.Server(serve)

        def hard_kill(proc):
            proc.kill()
            proc.wait()
        keep_port = stage_env.free_port
        try:
            check(other.start(hard_kill) is None, '相手役のサーバーを起こせない')
            stage_env.free_port = lambda host='127.0.0.1': other.port
            ran.unlink(missing_ok=True)
            rc = main(['--name', 'ぶつかる', '--result-file', str(res), '--serve', serve, '--',
                       py, '-c', f'open({str(ran)!r}, "w").close()'])
            r = last('ぶつかる')
            check(rc == 2 and r.get('status') == 'aborted' and r.get('reason') == 'port_conflict'
                  and not ran.exists(), f'ポートがぶつかったのに、環境の衝突にしていない: {r}')
            check(other.alive(), 'ぶつかった相手のサーバーを止めた')
        finally:
            stage_env.free_port = keep_port
            other.stop(hard_kill)

        # **段の途中で、サーバーが止まった・入れ替わった**: 段が 0 でも通過にしない。違反は違反のまま。
        # サーバーは、段が印のファイルを作ると終わる（秒数で決めると、混んだ機体で結果が変わる）。
        # wrap は、起こしたプロセスが生きたまま、子のサーバーだけが止まる形（npm run … の形）
        serving = t / 'serving.py'
        serving.write_text(
            'import http.server, os, subprocess, sys, threading, time\n'
            'port, flag, how = int(sys.argv[1]), sys.argv[2], sys.argv[3]\n'
            'if how == "wrap":\n'
            '    subprocess.call([sys.executable, sys.argv[0], str(port), flag, "plain"])\n'
            '    time.sleep(120)\n'
            's = http.server.HTTPServer(("127.0.0.1", port), http.server.SimpleHTTPRequestHandler)\n'
            'threading.Thread(target=s.serve_forever, daemon=True).start()\n'
            'while not os.path.exists(flag):\n'
            '    time.sleep(0.02)\n', encoding='utf-8')
        # 段の役: サーバーを止めさせ、閉じるのを待ち、頼まれれば同じポートで別のサーバーを起こす
        breaker = t / 'breaker.py'
        breaker.write_text(
            'import os, socket, subprocess, sys, time\n'
            'flag, take, code, site, pidfile = sys.argv[1:6]\n'
            'port = int(os.environ["HARNESS_PORT"])\n'
            'def up():\n'
            '    try:\n'
            '        socket.create_connection(("127.0.0.1", port), timeout=1).close()\n'
            '        return True\n'
            '    except OSError:\n'
            '        return False\n'
            'open(flag, "w").close()\n'
            'while up():\n'
            '    time.sleep(0.02)\n'
            'if take == "take":\n'
            '    p = subprocess.Popen([sys.executable, "-m", "http.server", str(port), "--bind", "127.0.0.1",\n'
            '                          "--directory", site], start_new_session=True,\n'
            '                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n'
            '    open(pidfile, "w").write(str(p.pid))\n'
            '    while not up():\n'
            '        time.sleep(0.02)\n'
            'sys.exit(int(code))\n', encoding='utf-8')
        died, bad_one = ('aborted', 'server_died', 2), ('fail', 'violation', 1)
        # 起こしたプロセスだけが生き残る形で、入れ替わりまで見分けるには lsof が要る
        can_tell = bool(shutil.which('lsof')) and os.name != 'nt'
        for nm, how, take, code, want in (
                ('止まった・落ちる', 'plain', '-', 1, bad_one), ('止まった・2', 'plain', '-', 2, died),
                ('止まった・通る', 'plain', '-', 0, died), ('入れ替わった・通る', 'plain', 'take', 0, died),
                ('入れ替わった・落ちる', 'plain', 'take', 1, bad_one), ('子だけ止まった・通る', 'wrap', '-', 0, died),
                *([('子だけ入れ替わった・通る', 'wrap', 'take', 0, died)] if can_tell else [])):
            flag, pidfile = t / f'{nm}.flag', t / f'{nm}.pid'
            rc = main(['--name', nm, '--result-file', str(res), '--serve',
                       f'"{py}" "{serving}" @PORT@ "{flag}" {how}', '--',
                       py, str(breaker), str(flag), take, str(code), str(site), str(pidfile)])
            r = last(nm)
            check((r.get('status'), r.get('reason'), rc) == want,
                  f'**{nm}: 途中でサーバーが居なくなったときの分け方が違う**: {r} rc={rc}')
            check(r.get('server_lost') and bool(r.get('env_notes')) == (code == 1),
                  f'{nm}: サーバーが居なくなったことを控えていないか、違反の添え書きが無い: {r}')
            if pidfile.exists():
                other_pid = int(pidfile.read_text(encoding='utf-8'))
                check(alive(other_pid), f'{nm}: 入れ替わった相手のサーバーまで止めた')
                if alive(other_pid):
                    os.kill(other_pid, signal.SIGTERM)
        # 時間切れでも、サーバーを止める
        rc = main(['--name', '止まる・サーバー', '--result-file', str(res), '--timeout', '2', '--serve', serve, '--',
                   py, '-c', 'import time; time.sleep(60)'])
        r = last('止まる・サーバー')
        check(rc == 2 and r.get('reason') == 'timeout' and r.get('server', {}).get('port')
              and closed(r['server']['port']), f'時間切れのあと、サーバーが残っている: {r}')

    stop = _Stop()
    check(not stop() and stop.why() == 'parent_gone', '何も起きていないのに、止めることにした')
    stop._on(signal.SIGTERM, None)
    stop._on(signal.SIGINT, None)
    check(stop() and stop.why() == 'SIGTERM', '最初に受けた合図を覚えていない')
    gone = _Stop()
    gone._ppid = 2 ** 22 + 7      # 今の呼び出し元とは違う番号（呼び出し元が替わった形）
    check((gone() and gone.why() == 'parent_gone') or os.name == 'nt', '呼び出し元が替わったのに、止めることにしていない')
    first = _Stop()
    if hasattr(signal, 'SIGHUP'):    # 無視で引き継がれた合図を既定に戻し、終わったら元に戻せること
        was = signal.signal(signal.SIGHUP, signal.SIG_IGN)
        got = unignore_signals()
        check(signal.getsignal(signal.SIGHUP) != signal.SIG_IGN and got.get(signal.SIGHUP) == signal.SIG_IGN,
              '無視で引き継がれた合図を、自己検査の前に既定へ戻していない（`&` や nohup で回すと落ちる）')
        signal.signal(signal.SIGHUP, was)
    first._ppid = 1               # 始めから init の子（launchd が直に起こした など）
    check(not first(), '始めから呼び出し元が init なのに、止めることにした')
    with tempfile.TemporaryDirectory() as td:
        ran = Path(td) / 'ran'
        try:
            _run('止められた段', [py, '-c', 'import sys; open(sys.argv[1], "w").close()', str(ran)], 30,
                 stop=lambda: True)
            check(False, '始める前に止められているのに、段を回した')
        except _Stopped:
            pass
        time.sleep(0.5)
        check(not ran.exists(), '**始める前に止められているのに、段のコマンドを起こした**')

    return ok


def _has_bare(text, name):
    """name が、後ろに数字を伴わない形で text に在るか（HARNESS_CONFIG と HARNESS_CONFIG2 を分ける）。"""
    i = text.find(name)
    while i != -1:
        after = text[i + len(name):i + len(name) + 1]
        if not after.isdigit():
            return True
        i = text.find(name, i + 1)
    return False


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    cmd = []
    if '--' in argv:
        i = argv.index('--')
        argv, cmd = argv[:i], argv[i + 1:]
    # **`--` の後ろは段のコマンド**（#251）。先に見ると、`-- python3 x.py --self-test` の段を回さず、自分の自己試験で 0 を返す
    if "--self-test" in argv:
        return self_test()
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('--name', required=True, help='段の名前（時間切れの表示に使う）')
    ap.add_argument('--timeout', type=float,
                    default=float(os.environ.get('HARNESS_STAGE_TIMEOUT', DEFAULT_TIMEOUT)),
                    help=f'秒（既定 {DEFAULT_TIMEOUT}。HARNESS_STAGE_TIMEOUT でも変えられる）')
    ap.add_argument('--repeat', type=int, default=1, help='続けて回す回数（たまに落ちるかを見る）')
    ap.add_argument('--needs', action='append', default=[], metavar='種類:値[::直し方]',
                    help='この段の準備（path・dir・submodule・env・envpath・cmd）。無ければ回さず未実施')
    ap.add_argument('--after', action='append', default=[], metavar='段の名前',
                    help='前提の段。通っていなければ回さず未実施')
    ap.add_argument('--result-file', default=os.environ.get(RESULT_ENV) or None,
                    help=f'段の結果を1行ずつ足す控え（既定は環境変数 {RESULT_ENV}）')
    ap.add_argument('--preflight', action='store_true', help='回さずに、準備が揃っているかだけ見る')
    ap.add_argument('--note', action='store_true', help='報せの段（落とさない段）として控える')
    ap.add_argument('--min-free', action='append', default=[], metavar='大きさ[@パス]',
                    help=f'要る空き容量（無ければ環境変数 {stage_env.MIN_FREE_ENV}）。足りなければ回さず中断')
    ap.add_argument('--serve', default=None, metavar='コマンド',
                    help='検査用のサーバーを起こすコマンド（@PORT@ が取ったポートになる）')
    ap.add_argument('--serve-ready', default='/', metavar='パス', help='サーバーが答えるかを見るパス（既定 /）')
    ap.add_argument('--serve-timeout', type=float, default=stage_env.READY_TIMEOUT,
                    help=f'サーバーが答えるまで待つ秒数（既定 {stage_env.READY_TIMEOUT}）')
    ap.add_argument('--serve-config', action='append', default=[], metavar='設定.json',
                    help='URL を実行のときのものに差し替える設定（写しを @CONFIG@ で渡す）')
    ap.add_argument('--serve-from', default=None, metavar='URL の頭',
                    help='差し替える URL の頭を名指しする（既定は、手元の機体を指す URL の全部）')
    args = ap.parse_args(argv)

    def refuse(msg):
        print(msg, file=sys.stderr)
        if not args.preflight:
            write_result(args.result_file, {'schema': SCHEMA, 'name': args.name, 'note': args.note,
                                            'status': 'not_run', 'reason': 'bad_args',
                                            'exit_code': 2, 'detail': msg})
        return 2

    if not cmd:
        return refuse('回すコマンドがありません（-- のあとに書いてください）。確かめていません。')
    if args.timeout <= 0:
        return refuse(f'時間切れの秒数が {args.timeout:g} です。0 より大きくしてください。確かめていません。')
    if args.repeat < 1:
        return refuse(f'回数が {args.repeat} です。1 以上にしてください。確かめていません。')
    needs = []
    for text in args.needs:
        n = parse_need(text)
        if n is None:
            return refuse(f'--needs の書き方が違います: {text!r}（種類:値。種類は '
                          f'{"・".join(NEED_JA)}）。確かめていません。')
        needs.append(n)
    min_free = []
    for text in ([t for v in args.min_free for t in stage_env.split_decls(v)]
                 or stage_env.split_decls(os.environ.get(stage_env.MIN_FREE_ENV))):
        d = stage_env.parse_min_free(text)
        if d is None:
            return refuse(f'空き容量の宣言の書き方が違います: {text!r}（大きさ[@パス]。大きさは 500M・2G など）。'
                          f'確かめていません。')
        min_free.append(d)
    if not args.serve and (args.serve_config or args.serve_from):
        return refuse('--serve-config・--serve-from は、--serve と一緒に書いてください。確かめていません。')
    if args.serve_timeout <= 0:
        return refuse(f'サーバーを待つ秒数が {args.serve_timeout:g} です。0 より大きくしてください。確かめていません。')
    if args.serve and not args.serve.strip():
        return refuse('--serve のコマンドが空です。確かめていません。')
    joined = '\n'.join(cmd)
    for i, src in enumerate(args.serve_config, 1):
        names = [f'@CONFIG{i}@', f'HARNESS_CONFIG{i}'] + (['@CONFIG@', 'HARNESS_CONFIG'] if i == 1 else [])
        # HARNESS_CONFIG は HARNESS_CONFIG2 の頭にも合うので、後ろが数字でないことまで見る
        used = any(n in joined and (not n.endswith('CONFIG') or _has_bare(joined, n)) for n in names)
        if not used:
            return refuse(f'--serve-config {src} の写しを、段のコマンドに渡していません'
                          f'（@CONFIG{i}@ か $HARNESS_CONFIG{i} を書いてください）。'
                          f'元の設定のまま回すと固定のポートを読むので、確かめていません。')
    return run_stage(args.name, cmd, args.timeout, repeat=args.repeat, needs=needs,
                     after=args.after, result_file=args.result_file,
                     preflight=args.preflight, note=args.note, min_free=min_free,
                     serve=args.serve, serve_ready=args.serve_ready,
                     serve_timeout=args.serve_timeout, serve_configs=args.serve_config,
                     serve_from=args.serve_from)


if __name__ == '__main__':
    sys.exit(main())
