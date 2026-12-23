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

中断は `timeout`（時間切れ）です。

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
"""
import argparse
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import _utf8  # noqa: F401

DEFAULT_TIMEOUT = 600   # 秒。段ごとに --timeout か HARNESS_STAGE_TIMEOUT で変える
KILL_GRACE = 5          # 止める合図のあと、強制終了までに待つ秒数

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
}
NEED_JA = {'path': 'ファイルかフォルダ', 'dir': '中身のあるフォルダ', 'submodule': 'submodule',
           'env': '環境変数', 'envpath': '環境変数が指すパス', 'cmd': 'コマンド'}
RESULT_ENV = 'HARNESS_RESULT_FILE'
REPORT_ENV = 'HARNESS_STAGE_REPORT'
#: 段の申告の1行の先頭に書ける語（このどちらかだけ。大文字や別の語は読めない行として扱う）
REPORT_KINDS = ('not_run', '未実施')
#: **自己検査のあいだ外す環境変数**（呼び出し元の検査の物）。外さないと、自己検査の作り物の段
#: （止まる段・空・負・回数 など）が**本物の控えに書かれ**、全部通っている検査が落ちる
#: （2026-12-23 の監査で実測: 未実施 3・中断 1 が関門に届いた）
SELFTEST_ENV_DROP = (RESULT_ENV, REPORT_ENV, 'HARNESS_RUN_DIR')


def exit_code_of(status, rc):
    """状態から終了コードを決める。**未実施と中断は 2、不合格は段のコードのまま。**"""
    if status == 'pass':
        return 0
    if status == 'fail':
        return rc if rc not in (0, 2, None) else 1
    return 2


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


def _start(cmd, env=None):
    if os.name == 'nt':
        return subprocess.Popen(cmd, env=env, creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
    # 新しいセッションにして、段が起こした子のプロセスもまとめて止められるようにする
    return subprocess.Popen(cmd, env=env, start_new_session=True)


def _kill_tree(proc):
    if os.name == 'nt':
        taskkill = shutil.which('taskkill')
        if taskkill:
            subprocess.run([taskkill, '/T', '/F', '/PID', str(proc.pid)],
                           capture_output=True, text=True, encoding='utf-8', errors='replace')
        else:
            proc.kill()   # 子は残りうるが、少なくとも段そのものは止める
        return
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(proc.pid, sig)
        except ProcessLookupError:
            return
        except PermissionError:
            # macOS は組に終わった子（ゾンビ）しか残っていないと EPERM を返す。止める相手はもう居ない
            # （2026-11-03・CI の self-test が4回に1回この形で落ちた）
            proc.wait()
            return
        try:
            proc.wait(timeout=KILL_GRACE)
            # 親が終わっても、同じ組の子が残っていることがある。組が空になるまで合図を送る
            os.killpg(proc.pid, 0)
        except (subprocess.TimeoutExpired, ProcessLookupError, PermissionError):
            pass


def _run(name, cmd, timeout, env=None):
    """1回回して、(終了コード, 時間切れか, 始められたか) を返す。"""
    try:
        proc = _start(cmd, env)
    except OSError as e:
        print(f'段「{name}」を始められませんでした: {e}（確かめられなかった）', file=sys.stderr)
        return 2, False, False
    try:
        return proc.wait(timeout=timeout), False, True
    except subprocess.TimeoutExpired:
        _kill_tree(proc)
        print(f'時間切れ: 段「{name}」が {timeout:g} 秒で終わりませんでした。'
              f'止めました（確かめられなかった）', file=sys.stderr)
        return 2, True, True


def run_once(name, cmd, timeout, env=None):
    """1回回して、(終了コード, 時間切れか) を返す。"""
    rc, timed_out, _ = _run(name, cmd, timeout, env)
    return rc, timed_out


def run_repeat(name, cmd, timeout, times, env=None):
    failed = []
    for i in range(1, times + 1):
        rc, timed_out = run_once(name, cmd, timeout, env)
        if rc != 0:
            failed.append((i, rc, timed_out))
    if not failed:
        print(f'段「{name}」を {times} 回続けて回し、{times} 回とも通りました。')
        return 0
    print(f'段「{name}」を {times} 回回し、{len(failed)} 回落ちました'
          f'（中身を変えていないので、**たまに落ちる検査**です）:', file=sys.stderr)
    for i, rc, timed_out in failed:
        print(f'  {i} 回目: 終了コード {rc}' + ('（時間切れ）' if timed_out else ''), file=sys.stderr)
    if any(t for _, _, t in failed):
        return 2
    return 1


def read_report(path):
    """段が自分で書いた申告を読む。`(「確かめていない」の理由の一覧, 読めない行の一覧)`。

    読める形は `not_run<タブ>理由`（`未実施<タブ>理由` も可）だけです。**形の違う行は捨てずに
    返します。**捨てると、書き間違い1つで「確かめていない」が通過に紛れます（2026-12-23 の監査で
    実測: echo で書いた `\\t`・空白区切り・大文字・理由だけ・skipped の5通りが、どれも通過になった）。
    """
    try:
        lines = Path(path).read_text(encoding='utf-8', errors='replace').splitlines()
    except OSError:
        return [], []
    out, bad = [], []
    for line in lines:
        if not line.strip():
            continue
        kind, _, why = line.partition('\t')
        if kind.strip() in REPORT_KINDS:
            out.append(why.strip() or '（理由が書かれていません）')
        else:
            bad.append(line.strip()[:200])
    return out, bad


def classify(rc, timed_out, started, reports, bad_reports=()):
    """段の終わり方から (状態, 理由) を決める。"""
    if timed_out:
        return 'aborted', 'timeout'
    if not started:
        return 'not_run', 'cannot_start'
    if rc == 0:
        if reports:
            return 'not_run', 'self_reported'
        if bad_reports:
            return 'not_run', 'bad_report'
        return 'pass', 'passed'
    if rc == 2:
        return 'not_run', 'stage_said'
    return 'fail', 'violation'


def run_stage(name, cmd, timeout, repeat=1, needs=(), after=(), result_file=None,
              preflight=False, note=False):
    """段を1つ回して、結果を控え、終了コードを返す。"""
    rec = {'schema': SCHEMA, 'name': name, 'note': bool(note)}
    missing = check_needs(needs)
    blocked = check_after(after, result_file, preflight)

    if preflight:
        ready = not missing and not blocked
        rec.update(preflight=True, ready=ready, missing=missing, blocked_by=blocked,
                   declared=len(needs) + len(after))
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

    run_dir = os.environ.get('HARNESS_RUN_DIR') or ''
    fd, report = tempfile.mkstemp(prefix='harness_stage_report.', suffix='.txt',
                                  dir=run_dir if Path(run_dir).is_dir() and run_dir else None)
    os.close(fd)
    env = dict(os.environ)
    env[REPORT_ENV] = report
    start = time.monotonic()
    try:
        started = True
        if repeat > 1:
            rc = run_repeat(name, cmd, timeout, repeat, env)
            timed_out = (rc == 2)
        else:
            rc, timed_out, started = _run(name, cmd, timeout, env)
        reports, bad_reports = read_report(report)
    finally:
        try:
            os.unlink(report)
        except OSError:
            pass
    status, reason = classify(rc, timed_out, started, reports, bad_reports)
    code = exit_code_of(status, rc)
    rec.update(status=status, reason=reason, exit_code=code,
               seconds=round(time.monotonic() - start, 2), timeout=timeout)
    if repeat > 1:
        rec['repeat'] = repeat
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
        print("  読める形は「not_run<タブ>理由」だけです（bash なら printf 'not_run\\t理由\\n'）。"
              'echo は \\t をタブにしません。空白で区切った行・大文字・理由だけの行も読めません。',
              file=sys.stderr)
        if status == 'not_run':
            print('  **読めない行を捨てると、確かめていない所が通過に紛れます。通過に数えません。**',
                  file=sys.stderr)
    write_result(result_file, rec)
    return code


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
    return _self_test_body()


def _self_test_body():
    ok = True

    def check(cond, msg):
        nonlocal ok
        if not cond:
            print(f'self-test NG: {msg}')
            ok = False

    py = sys.executable
    check(run_once('通る', [py, '-c', 'pass'], 30) == (0, False), '通る段の終了コードを変えた')
    check(run_once('違反', [py, '-c', 'raise SystemExit(1)'], 30) == (1, False),
          '違反（1）をそのまま返していない')
    check(run_once('ほかのコード', [py, '-c', 'raise SystemExit(3)'], 30) == (3, False),
          '0・1・2 以外の終了コードを書き換えた')
    check(run_once('無いコマンド', ['この名前のコマンドは無い'], 30) == (2, False),
          '始められない段を確かめられなかった（2）にしていない')

    start = time.monotonic()
    rc, timed_out = run_once('止まる段', [py, '-c', 'import time; time.sleep(60)'], 1)
    check(rc == 2 and timed_out, f'時間切れを確かめられなかった（2）にしていない: {rc}')
    check(time.monotonic() - start < 20, '時間切れのあと、止まった段を待ち続けた')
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
            run_once('子を起こす段', [py, '-c', child], 2)
            time.sleep(0.5)
            alive = False
            try:
                os.kill(int(pidfile.read_text(encoding='utf-8')), 0)
                alive = True
            except (ProcessLookupError, ValueError, OSError):
                pass
            check(not alive, '時間切れのあと、段が起こした子のプロセスが残っている')

        # **たまに落ちる**: 3回に1回だけ落ちる段
        counter = Path(td) / 'count'
        flaky = ('from pathlib import Path\n'
                 f'p = Path({str(counter)!r})\n'
                 'n = int(p.read_text()) + 1 if p.exists() else 1\n'
                 'p.write_text(str(n))\n'
                 'raise SystemExit(1 if n % 3 == 0 else 0)\n')
        check(run_repeat('たまに落ちる段', [py, '-c', flaky], 30, 6) == 1,
              '6回中2回落ちる段を違反（1）にしていない')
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
        check(go('空の行だけ', cmd=report_cmd('\n  \n')) == 0 and last('空の行だけ').get('status') == 'pass',
              '空の行だけの申告を、読めない行として落とした')
        check(go('読めない行と違反', cmd=('-c', report_cmd('謎\n')[1] + 'raise SystemExit(1)\n')) == 1
              and last('読めない行と違反').get('status') == 'fail',
              '違反した段の申告に読めない行があったら、違反が消えた')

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
          and classify(2, True, True, []) == ('aborted', 'timeout'), '終わり方の分け方が変わった')
    check(parse_need('dir:a/b::npm ci') == ('dir', 'a/b', 'npm ci')
          and parse_need('path:C:/x') == ('path', 'C:/x', '')
          and parse_need('謎:a') is None and parse_need('dir:') is None, '--needs の読み方が変わった')
    check(need_missing('謎', 'x') is not None, '知らない種類の準備を「揃っている」にした')

    check(main(['--name', '空', '--']) == 2, 'コマンドが無いのに通した')
    check(main(['--name', '負', '--timeout', '0', '--', py, '-c', 'pass']) == 2,
          '時間切れが 0 秒以下なのに通した')
    check(main(['--name', '回数', '--repeat', '0', '--', py, '-c', 'pass']) == 2,
          '回数が 0 なのに通した（空振り）')
    return ok


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--self-test" in argv:
        return self_test()
    cmd = []
    if '--' in argv:
        i = argv.index('--')
        argv, cmd = argv[:i], argv[i + 1:]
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
    return run_stage(args.name, cmd, args.timeout, repeat=args.repeat, needs=needs,
                     after=args.after, result_file=args.result_file,
                     preflight=args.preflight, note=args.note)


if __name__ == '__main__':
    sys.exit(main())
