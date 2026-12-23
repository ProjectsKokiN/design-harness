#!/usr/bin/env python3
"""検査を回す環境（空き容量・ポートとサーバー・作業フォルダ）を見る（#248・#247）。

使い方:
    stage_env.py free --min-free 2G [--min-free 500M@web/.next]   # 空きが足りるか（0 / 2）
    stage_env.py mark <フォルダ> [--pid 持ち主の PID]              # 持ち主の印を付ける（0 / 2）
    stage_env.py reap [--parent <置き場>] [--dry-run]              # 持ち主の居ない物を回収（0 / 2）
    stage_env.py --self-test

段を回す道具（`stage_run.py`）が、ここの部品を使います。検査の入口（verify.sh）は、
始めに `mark` と `reap`、案件が `HARNESS_MIN_FREE` を宣言していれば `free` を呼びます。

## 空き容量（#247）

実害（2026-12-14〜17・文科省の案件）: 検査の一時フォルダ（1個 約1.7GB）が17個残り、空きが
117MB になった。別の日は空きが尽きて画面の段が3つ落ち、**空きを作ると通った**。どれも
「通常の不合格」として出たので、コードの問題かどうかを人が切り分けた。

**しきい値は案件が宣言します。宣言が無ければ見ません。**`大きさ[@パス]` の形で、大きさは
`500M`・`2G`・`1.5G`（K・M・G・T。1024 倍）か、バイト数です。パスを省くと、今のフォルダと
一時フォルダの置き場を見ます。パスがまだ無いときは、在る所まで上にたどって測ります。
**親のフォルダも無いときは、書き間違いかもしれないので、そう言います**（結果は変えません）。

## ポートとサーバー（#248）

実害（2026-12-10・12-16・文科省の案件）: 親・制作・監査が同じポート（5311・5320・5322）で
検査を並べて回し、互いのサーバーを止め合った。残った古いサーバーの画面を読んで2段が落ち、
別の日はポートがぶつかって4段が落ちた（**回し直すと通った**）。

`Server` は、空いているポートを取り、サーバーを起こし、答えるまで待ちます。起こすコマンドの
`@PORT@` を取ったポートに置き換えます（環境変数 `HARNESS_PORT`・`PORT` にも入れます）。
**サーバーが起きる前に終わったときは、別のポートでやり直します**（取ってから起こすまでの
あいだに、ほかの検査が同じポートを取ることがあるため）。

**答えたのが自分の起こしたサーバーかも見ます。**起こす前にそのポートが答えていないこと、
答えたあとも起こしたプロセスが生きていること、`lsof` が在る機体では、そのポートで聞いている
プロセスが起こしたサーバーの組に居ることを確かめます。どれかが外れたら「環境の衝突」です。
同じポートを、片方が全部の宛先（0.0.0.0）、片方が 127.0.0.1 だけで聞いていることもあるので、
**その宛先で実際に答える側**（宛先を名指ししているほう）が自分の物かを見ます。

**段が終わったあとにも `lost()` で同じことを見ます。**段の途中で自分のサーバーが死に、ほかの検査の
サーバーが同じポートを取ると、段は別の物を読んだまま通ることがあるためです。`npm run …` のように
サーバーを子として起こす形では、起こしたプロセスだけが生き残ることもあるので、聞いている相手まで見ます。

**残っている穴**: `lsof` の無い機体で、取ったポートが塞がっていると自分で別のポートへずれる
サーバー（Vite など）は、ずれたことを道具が知れません。`--strictPort` のように、ずれない指定で
起こしてください。サーバーは前面で動くものだけを扱います（自分で裏へ回るものは扱いません）。

設定ファイルに書いた URL は、`rewrite_config()` が実行のときのものに差し替えた写しを作ります。
JSON の文字列の値のうち、手元の機体を指す URL（127.0.0.1・localhost・[::1]）の頭だけを
替えます。**1つも替えなかったときは失敗にします**（替えずに回すと、固定のポートを読むため）。

## 作業フォルダの回収（#247）

検査の作業フォルダは、検査が終われば消えます。消えないのは、検査が強制終了（SIGKILL・
電源断）されたときです。**回収するのは、次の全部に当てはまる物だけです。**

  1. 置き場のすぐ下にある、本物のフォルダ（リンクは見ません）
  2. 中に持ち主の印（`.harness-owner.json`）があり、この道具が書いた形をしている
  3. 印に書いてある場所が、今ある場所と同じ（写した物・動かした物は回収しません）
  4. 印の機体の名前と、フォルダの持ち主（uid）が、今と同じ
  5. 印の持ち主のプロセスが、もう居ない
  6. **中で動いているものが無い**（2026-12-23）。検査の入口だけが強制終了されても、段はしばらく
     動いています。段ごとの一時フォルダの印（中の1階層）の持ち主と、印に控えた段・サーバーの
     プロセス（`workers`）が、どれも居ないことを見ます

**消すときは、印を最後に消します。**途中で消しきれなかった物が「印の無い物」になって、次から
回収も注意もされなくなるのを防ぐためです。書き込めないフォルダは、書き込めるようにしてから消します。

**印の無い物には触りません。**案件が自分で残している作業フォルダやディスクイメージは、
案件の運用が持ちます（#213 の整理）。回収してほしい作業フォルダは、案件の入口が作った
ときに `mark` で印を付けます。

通信は 127.0.0.1 と ::1 だけで、外へは出ません。
"""
import argparse
import json
import os
import re
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import _utf8  # noqa: F401  出力の文字コードで死なない（tools/_utf8.py）

OWNER_FILE = '.harness-owner.json'
OWNER_TOOL = 'design-harness'
OWNER_SCHEMA = 1
MIN_FREE_ENV = 'HARNESS_MIN_FREE'
SERVER_TRIES = 3        # サーバーが起きる前に終わったとき、別のポートでやり直す回数
READY_TIMEOUT = 60      # 秒。サーバーが答えるまで待つ上限
UNITS = {'': 1, 'B': 1, 'K': 1024, 'M': 1024 ** 2, 'G': 1024 ** 3, 'T': 1024 ** 4}
LOCAL_URL = re.compile(r'^(https?)://(127\.0\.0\.1|localhost|\[::1\])(:\d+)?(?=[/?#]|$)', re.I)


# ── 空き容量 ─────────────────────────────────────────────────────────

def parse_size(text):
    """`500M`・`2G`・`1.5G`・`1048576` をバイト数にする。読めなければ None。"""
    m = re.fullmatch(r'\s*(\d+(?:\.\d+)?)\s*([KMGT]?)(?:I?B)?\s*', str(text), re.I)
    if not m:
        return None
    n = float(m.group(1)) * UNITS[m.group(2).upper()]
    return int(n) if n > 0 else None


def parse_min_free(text):
    """`大きさ[@パス]` を (バイト数, パスか None) にする。読めなければ None。"""
    size, sep, path = str(text).partition('@')
    n = parse_size(size)
    if n is None or (sep and not path.strip()):
        return None
    return n, (path.strip() or None)


def split_decls(text):
    """環境変数の値（カンマ区切り）を宣言の一覧にする。"""
    return [t.strip() for t in str(text or '').split(',') if t.strip()]


def fmt_size(n):
    for unit, size in (('GB', 1024 ** 3), ('MB', 1024 ** 2), ('KB', 1024)):
        if n >= size:
            return f'{n / size:.1f}{unit}'
    return f'{n}B'


def existing_parent(path) -> Path:
    """そのパスか、まだ無ければ、在る所まで上にたどった先。"""
    p = Path(path).absolute()
    while not p.exists() and p != p.parent:
        p = p.parent
    return p


def free_bytes(path):
    """そのパスが載っている所の空き。パスがまだ無ければ、在る所まで上にたどる。"""
    return shutil.disk_usage(existing_parent(path)).free


def default_free_paths():
    paths = [os.getcwd(), tempfile.gettempdir()]
    run_dir = os.environ.get('HARNESS_RUN_DIR') or ''
    if run_dir and Path(run_dir).is_dir():
        paths.append(run_dir)
    return paths


def check_free(decls, paths=None):
    """宣言ごとに空きを測り、足りない所の一覧を返す。decls は (バイト数, パスか None) の並び。"""
    short = []
    seen = set()
    for need, path in decls:
        for p in ([path] if path else (paths or default_free_paths())):
            try:
                free = free_bytes(p)
            except OSError as e:
                short.append({'path': str(p), 'need': need, 'free': None, 'why': type(e).__name__})
                continue
            if free < need and (str(p), need) not in seen:
                seen.add((str(p), need))
                short.append({'path': str(p), 'need': need, 'free': free})
    return short


def odd_paths(decls):
    """宣言のパスのうち、親のフォルダも無いもの（書き間違いの見込み）。まだ無い出力先は数えない。"""
    return [p for _, p in decls if p and not Path(p).exists() and not Path(p).absolute().parent.exists()]


def say_odd(decls, out=None):
    for p in odd_paths(decls):
        print(f'注意: 空き容量の宣言のパス {p} は、親のフォルダもありません（書き間違いではありませんか）。'
              f'在る所まで上にたどった {existing_parent(p)} で測っています。', file=out or sys.stderr)


def say_short(short, out=None):
    out = out or sys.stderr
    for s in short:
        if s.get('free') is None:
            print(f'  - {s["path"]}: 空きを測れませんでした（{s.get("why")}）', file=out)
        else:
            print(f'  - {s["path"]}: 空き {fmt_size(s["free"])} / 必要 {fmt_size(s["need"])}', file=out)


# ── ポートとサーバー ─────────────────────────────────────────────────

def free_port(host='127.0.0.1'):
    """いま空いているポートを1つ取る。**取った直後に放すので、起こすまでに取られることはある。**"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind((host, 0))
        return s.getsockname()[1]


def probe(port, path='/', timeout=1.0):
    """そのポートが HTTP で答えるか。答えた相手の書き方（`127.0.0.1` か `[::1]`）を返す。"""
    for family, host, shown in ((socket.AF_INET, '127.0.0.1', '127.0.0.1'),
                                (socket.AF_INET6, '::1', '[::1]')):
        try:
            with socket.socket(family, socket.SOCK_STREAM) as s:
                s.settimeout(timeout)
                s.connect((host, port))
                s.sendall(f'GET {path} HTTP/1.0\r\nHost: {shown}:{port}\r\n\r\n'.encode('ascii'))
                if s.recv(16).startswith(b'HTTP/'):
                    return shown
        except (OSError, UnicodeError):
            continue
    return None


def parse_listeners(text):
    """`lsof -F pnt` の出力を (PID, IPv4 か IPv6, 宛先) の並びにする。"""
    rows, pid, family = [], None, ''
    for line in text.splitlines():
        key, value = line[:1], line[1:]
        if key == 'p':
            pid = int(value) if value.isdigit() else None
        elif key == 't':
            family = value
        elif key == 'n' and pid is not None:
            rows.append((pid, family, value.rpartition(':')[0]))
    return rows


def answering(rows, host='127.0.0.1'):
    """その宛先に来た接続へ答える PID の集まり。

    同じポートを何人かが聞いているときは、**宛先を名指ししている側が答えます**（0.0.0.0 で聞いている
    自分が居ても、127.0.0.1 で聞いているほかの誰かが答える）。
    """
    order = ([('IPv6', '[::1]'), ('IPv6', '*')] if host in ('::1', '[::1]')
             else [('IPv4', '127.0.0.1'), ('IPv4', '*'), ('IPv6', '*')])
    for want in order:
        pids = {pid for pid, family, addr in rows if (family, addr) == want}
        if pids:
            return pids
    return set()


def listener_pids(port, host='127.0.0.1'):
    """そのポートで答えるプロセスの PID の集まり。**分からないときは None。**"""
    lsof = shutil.which('lsof') if os.name != 'nt' else None
    if not lsof:
        return None
    try:
        r = subprocess.run([lsof, '-nP', f'-iTCP:{port}', '-sTCP:LISTEN', '-F', 'pnt'], capture_output=True,
                           text=True, encoding='utf-8', errors='replace', timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    return answering(parse_listeners(r.stdout), host) or None


def owns_port(proc, port, host='127.0.0.1'):
    """そのポートで答えるのが、起こしたサーバーの組か。**分からないときは True。**"""
    pids = listener_pids(port, host)
    if pids is None:
        return True
    for pid in pids:
        try:
            if os.getpgid(pid) == proc.pid:
                return True
        except (ProcessLookupError, PermissionError):
            continue
    return False


def connects(port, host='127.0.0.1', seconds=2.0):
    """そのポートで誰かが聞いているか。段の直後は混んでいることがあるので、少しのあいだ試す。"""
    end = time.monotonic() + seconds
    while True:
        try:
            with socket.create_connection((host.strip('[]'), port), timeout=1.0):
                return True
        except OSError:
            if time.monotonic() >= end:
                return False
            time.sleep(0.1)


def fill(text, values):
    """`@PORT@`・`@URL@`・`@CONFIG1@` などを置き換える。"""
    for key, value in values.items():
        text = text.replace(f'@{key}@', str(value))
    return text


def rewrite_config(src, dst, origin, only=None):
    """設定（JSON）の中の、手元の機体を指す URL の頭を origin に替えた写しを書く。替えた数を返す。

    only を渡すと、その頭（`http://127.0.0.1:5311` など）の URL だけを替える。
    """
    doc = json.loads(Path(src).read_text(encoding='utf-8'))
    count = 0
    only = only.rstrip('/').lower() if only else None

    def walk(v):
        nonlocal count
        if isinstance(v, dict):
            return {k: walk(x) for k, x in v.items()}
        if isinstance(v, list):
            return [walk(x) for x in v]
        if isinstance(v, str):
            m = LOCAL_URL.match(v)
            if m and (only is None or m.group(0).lower() == only):
                count += 1
                return origin + v[m.end():]
        return v

    out = walk(doc)
    Path(dst).write_text(json.dumps(out, ensure_ascii=False, indent=2) + '\n',
                         encoding='utf-8', newline='\n')
    return count


class Server:
    """検査用のサーバーを、空いているポートで起こして、答えるまで待つ。

    start() は理由の名前を返す（起きたら None）。
        port_conflict     取ったポートで、ほかの誰かが答えている（環境の衝突）
        server_failed     サーバーが、答える前に終わった
        server_not_ready  待っても答えない
        interrupted       待っているあいだに、止める合図が来た
    """

    def __init__(self, command, ready_path='/', ready_timeout=READY_TIMEOUT, log=None,
                 tries=SERVER_TRIES, stopped=lambda: False, pick_port=None):
        self.command = command
        self.ready_path = ready_path
        self.ready_timeout = ready_timeout
        self.log = log
        self.tries = tries
        self.stopped = stopped
        self.pick_port = pick_port
        self.proc = None
        self.port = None
        self.host = '127.0.0.1'
        self.url = None
        self.attempts = 0
        self.on_spawn = None    # 起こした直後に呼ぶ（作業フォルダの印に控えるため）

    def _spawn(self, port, env):
        args = [fill(a, {'PORT': port, 'URL': f'http://127.0.0.1:{port}'})
                for a in shlex.split(self.command, posix=(os.name != 'nt'))]
        env = dict(env if env is not None else os.environ)
        env.update(HARNESS_PORT=str(port), PORT=str(port), HARNESS_URL=f'http://127.0.0.1:{port}')
        out = open(self.log, 'ab') if self.log else subprocess.DEVNULL
        try:
            if os.name == 'nt':
                return subprocess.Popen(args, env=env, stdin=subprocess.DEVNULL, stdout=out,
                                        stderr=subprocess.STDOUT,
                                        creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
            return subprocess.Popen(args, env=env, stdin=subprocess.DEVNULL, stdout=out,
                                    stderr=subprocess.STDOUT, start_new_session=True)
        finally:
            if self.log:
                out.close()

    def start(self, kill, env=None):
        reason = 'server_failed'
        for _ in range(self.tries):
            if self.stopped():
                return 'interrupted'
            self.attempts += 1
            port = (self.pick_port or free_port)()
            if probe(port, self.ready_path):
                reason = 'port_conflict'    # 起こす前から、ほかの誰かが答えている
                continue
            try:
                proc = self._spawn(port, env)
            except (OSError, ValueError):
                return 'server_failed'
            self.proc = proc
            if self.on_spawn:
                self.on_spawn(proc)
            deadline = time.monotonic() + self.ready_timeout
            reason = 'server_not_ready'
            while time.monotonic() < deadline:
                if self.stopped():
                    self.stop(kill)
                    return 'interrupted'
                if proc.poll() is not None:
                    # 答える前に終わった。ポートで誰かが答えていれば、ぶつかった相手が居る
                    reason = 'port_conflict' if probe(port, self.ready_path) else 'server_failed'
                    break
                host = probe(port, self.ready_path)
                if host:
                    time.sleep(0.2)     # ポートを取れずに終わるサーバーが、終わるのを少し待つ
                    if proc.poll() is None and owns_port(proc, port, host):
                        self.port, self.host, self.url = port, host, f'http://{host}:{port}'
                        return None
                    reason = 'port_conflict'    # 答えているのは、起こしたサーバーではない
                    break
                time.sleep(0.1)
            self.stop(kill)
            if reason == 'server_not_ready':
                return reason       # 待ち切ったときは、やり直さない（待つ時間が倍になるだけ）
        return reason

    def alive(self):
        return self.proc is not None and self.proc.poll() is None

    def lost(self):
        """起こしたサーバーが、もう自分の物として答えていないなら理由。答えていれば None。

            exited         起こしたプロセスが終わった
            replaced       同じポートで、ほかの誰かが答えている
            not_listening  起こしたプロセスは居るが、誰も聞いていない
        """
        if not self.alive():
            return 'exited'
        if not owns_port(self.proc, self.port, self.host):
            return 'replaced'
        return None if connects(self.port, self.host) else 'not_listening'

    def stop(self, kill):
        """止める。**何回呼んでもよい。**"""
        proc, self.proc = self.proc, None
        if proc is not None:
            kill(proc)

    def log_tail(self, lines=15):
        try:
            text = Path(self.log).read_text(encoding='utf-8', errors='replace')
        except (OSError, TypeError):
            return []
        return text.splitlines()[-lines:]


# ── 持ち主の印と、作業フォルダの回収 ─────────────────────────────────

def pid_alive(pid):
    if os.name == 'nt':
        tasklist = shutil.which('tasklist')
        if not tasklist:
            return True                     # 確かめられないときは「居る」に倒す（消さない側）
        out = subprocess.run([tasklist, '/FI', f'PID eq {pid}', '/NH'], capture_output=True,
                             text=True, encoding='utf-8', errors='replace').stdout
        return str(pid) in out
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def proc_started(pid):
    """プロセスが始まった時刻の文字列。**PID の使い回しを見分けるため。**取れなければ None。

    印を付けた側と、回収する側で、言語や時間帯の設定が違っても同じ文字列になるようにする
    （違うと、動いている持ち主を「別のプロセス」と読んで、使用中の物を回収してしまう）。
    """
    if os.name == 'nt':
        return None
    ps = shutil.which('ps')
    if not ps:
        return None
    try:
        r = subprocess.run([ps, '-o', 'lstart=', '-p', str(pid)], capture_output=True, text=True,
                           encoding='utf-8', errors='replace', timeout=10,
                           env={**os.environ, 'LC_ALL': 'C', 'TZ': 'UTC'})
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout.strip() or None


def _put_mark(folder, mark):
    """印を書く。**書きかけの印を読まれない**ように、別の名前で書いてから置き換える。"""
    path = Path(folder) / OWNER_FILE
    part = path.with_name(f'{OWNER_FILE}.{os.getpid()}')
    part.write_text(json.dumps(mark, ensure_ascii=False) + '\n', encoding='utf-8', newline='\n')
    os.replace(part, path)


def write_mark(folder, pid=None, kind='run'):
    """フォルダに持ち主の印を書く。"""
    folder = Path(folder)
    pid = int(pid if pid is not None else os.getpid())
    mark = {'schema': OWNER_SCHEMA, 'tool': OWNER_TOOL, 'kind': kind, 'pid': pid,
            'started': proc_started(pid), 'host': socket.gethostname(),
            'path': os.path.realpath(folder), 'project': os.getcwd(),
            'created': round(time.time(), 2)}
    _put_mark(folder, mark)
    return mark


def add_worker(folder, pid):
    """そのフォルダを使って動いているプロセス（段・サーバー）を、印に控える。

    段は持ち主とは別の組で動くので、持ち主が強制終了されても残ることがある。控えておくと、
    次の検査が「使用中」と分かる。書けなくても、段は回す（回収の守りが1つ減るだけ）。
    """
    mark = read_mark(folder)
    if mark is None:
        return False
    mark['workers'] = [*(mark.get('workers') or []), {'pid': pid, 'started': proc_started(pid)}]
    try:
        _put_mark(folder, mark)
    except OSError:
        return False
    return True


def read_mark(folder):
    try:
        mark = json.loads((Path(folder) / OWNER_FILE).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    return mark if isinstance(mark, dict) else None


def owner_gone(mark):
    """印の持ち主が、もう居ないか。"""
    pid = mark.get('pid')
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return False                    # 読めない印は、居るものとして扱う（消さない側に倒す）
    if not pid_alive(pid):
        return True
    was = mark.get('started')
    now = proc_started(pid) if was else None
    return bool(was and now and was != now)     # 同じ PID の別のプロセス（使い回し）


def worker_alive(worker):
    """印に控えた段・サーバーか、その組に残った子が、まだ動いているか。"""
    pid = worker.get('pid') if isinstance(worker, dict) else None
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return True                     # 読めない控えは、動いているものとして扱う（消さない側に倒す）
    if not owner_gone(worker):
        return True
    if os.name == 'nt' or pid_alive(pid):
        return False                    # 居ないか、同じ PID の別のプロセス（その番号の組はもう無い）
    try:
        os.killpg(pid, 0)               # 段は終わっていても、段が起こした子が残っていることがある
    except (ProcessLookupError, PermissionError):
        return False
    return True


def folder_busy(folder, mark):
    """持ち主が居なくても、中で段かサーバーがまだ動いているか。"""
    marks = [mark]
    for child in Path(folder).iterdir():
        if child.is_dir() and not child.is_symlink():
            inner = read_mark(child)
            if inner is not None and inner.get('tool') == OWNER_TOOL:
                if not owner_gone(inner):
                    return True
                marks.append(inner)
    for m in marks:
        workers = m.get('workers') or []
        if not isinstance(workers, list) or any(worker_alive(w) for w in workers):
            return True
    return False


def _open_dirs(folder):
    """中の、書き込めないフォルダを書き込めるようにする（消せるように）。リンクはたどらない。"""
    for root, dirs, _ in os.walk(folder):
        for d in dirs:
            p = os.path.join(root, d)
            try:
                if not os.path.islink(p) and (os.lstat(p).st_mode & 0o700) != 0o700:
                    os.chmod(p, 0o700)
            except OSError:
                pass


def _remove(path):
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path, ignore_errors=True)
    else:
        try:
            path.unlink()
        except OSError:
            pass


def remove_folder(folder):
    """作業フォルダを消す。消しきれたら True。**印は最後に消す**（残れば、次の検査がまた試す）。"""
    folder = Path(folder)
    if folder.is_symlink() or not folder.is_dir():
        return not os.path.lexists(folder)
    try:
        if (folder.stat().st_mode & 0o700) != 0o700:
            folder.chmod(0o700)
        _open_dirs(folder)
        for entry in list(folder.iterdir()):
            if entry.name != OWNER_FILE:
                _remove(entry)
        if any(e.name != OWNER_FILE for e in folder.iterdir()):
            return False
        (folder / OWNER_FILE).unlink(missing_ok=True)
        folder.rmdir()
    except OSError:
        return not folder.exists()
    return True


def classify_folder(folder, parent_real):
    """回収してよいかを決める。返すのは 'reap' か、回収しない理由。"""
    folder = Path(folder)
    if folder.is_symlink() or not folder.is_dir():
        return 'not_dir'
    mark = read_mark(folder)
    if mark is None:
        return 'no_mark'
    if mark.get('tool') != OWNER_TOOL or mark.get('schema') != OWNER_SCHEMA:
        return 'foreign_mark'
    real = os.path.realpath(folder)
    if mark.get('path') != real or os.path.dirname(real) != parent_real:
        return 'moved'
    if mark.get('host') != socket.gethostname():
        return 'other_host'
    if os.name != 'nt' and folder.stat().st_uid != os.getuid():
        return 'other_user'
    if not owner_gone(mark) or folder_busy(folder, mark):
        return 'in_use'
    return 'reap'


def reap(parent, dry_run=False):
    """置き場のすぐ下で、持ち主の居ない作業フォルダを回収する。"""
    parent_real = os.path.realpath(parent)
    result = {'reaped': [], 'in_use': [], 'failed': []}
    for entry in sorted(Path(parent_real).iterdir()):
        try:
            verdict = classify_folder(entry, parent_real)
        except OSError:
            continue
        if verdict == 'in_use':
            result['in_use'].append(str(entry))
        if verdict != 'reap':
            continue
        if not dry_run:
            if not remove_folder(entry):
                result['failed'].append(str(entry))
                continue
        result['reaped'].append(str(entry))
    return result


# ── 自己検査 ─────────────────────────────────────────────────────────

def until(cond, seconds=30.0):
    """そうなるまで、上限つきで待つ（自己検査用）。なったかどうかを返す。

    止めたプロセスは、止める合図のすぐあとには、まだ見えることがあります（2026-12-23 の監査の実測で
    240回中5回・最大 218 ミリ秒）。**待たずに見ると、機体が混んだときだけ落ちる試験になります。**
    """
    end = time.monotonic() + seconds
    while not cond():
        if time.monotonic() >= end:
            return bool(cond())
        time.sleep(0.02)
    return True


def self_test():
    ok = True

    def check(cond, msg):
        nonlocal ok
        if not cond:
            print(f'self-test NG: {msg}')
            ok = False

    def quiet(argv):
        import contextlib
        import io
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = main(argv)
        return rc, out.getvalue(), err.getvalue()

    def kill(proc):
        proc.kill()
        proc.wait()

    py = sys.executable

    # ── 大きさと宣言の読み方
    check(parse_size('500M') == 500 * 1024 ** 2 and parse_size('2G') == 2 * 1024 ** 3
          and parse_size('1.5g') == int(1.5 * 1024 ** 3) and parse_size('1048576') == 1048576
          and parse_size('64KB') == 64 * 1024 and parse_size('1GiB') == 1024 ** 3,
          '大きさの読み方が変わった')
    for bad in ('', 'G', '-1G', '0', '2X', '1 2G', '2G@', None):
        check(parse_size(bad) is None, f'読めない大きさ {bad!r} を読んだ')
    check(parse_min_free('2G') == (2 * 1024 ** 3, None)
          and parse_min_free('500M@web/.next') == (500 * 1024 ** 2, 'web/.next'),
          '宣言の読み方が変わった')
    check(parse_min_free('2G@') is None and parse_min_free('@web') is None
          and parse_min_free('たくさん') is None, '読めない宣言を読んだ')
    check(split_decls(' 2G , 500M@a ,, ') == ['2G', '500M@a'] and split_decls(None) == [],
          'カンマ区切りの宣言の読み方が変わった')
    check(fmt_size(117 * 1024 ** 2) == '117.0MB' and fmt_size(int(1.7 * 1024 ** 3)) == '1.7GB'
          and fmt_size(900) == '900B', '大きさの言い方が変わった')

    with tempfile.TemporaryDirectory() as td:
        t = Path(td)
        # ── 空き
        # 空きは、ほかのプロセスが書くたびに動く。**2回測った値を比べない**（たまに落ちる試験になる）
        check(free_bytes(t) > 0 and free_bytes(t / 'まだ' / '無い') > 0
              and existing_parent(t / 'まだ' / '無い') == t.absolute() and existing_parent(t) == t.absolute(),
              'まだ無いパスの空きを、在る所まで上にたどって測っていない')
        here = free_bytes(t)
        check(check_free([(1, str(t))]) == [], '空きが足りているのに足りないと言った')
        short = check_free([(here * 1000, str(t))])
        check(len(short) == 1 and short[0]['free'] < short[0]['need'] and short[0]['path'] == str(t),
              '空きが足りないのに足りると言った')
        check(len(check_free([(here * 1000, None)], paths=[str(t), str(t)])) == 1,
              '同じ所の不足を2回数えた')
        check(check_free([(1, None)], paths=[str(t)]) == [], 'パスを省いた宣言で足りないと言った')
        rc, out, err = quiet(['free', '--min-free', f'1@{t}'])
        check(rc == 0 and '足りています' in out, f'free が足りているときに 0 を返さない: {rc}')
        rc, out, err = quiet(['free', '--min-free', f'{here * 1000}@{t}'])
        check(rc == 2 and '環境不足' in err and '必要' in err and str(t) in err,
              f'free が足りないときに 2 と理由を返さない: {rc} {err!r}')
        rc, out, err = quiet(['free', '--min-free', f'1@{t},{here * 1000}@{t}'])
        check(rc == 2, 'カンマで並べた宣言の2つ目を見ていない')
        rc, out, err = quiet(['free', '--min-free', 'たくさん'])
        check(rc == 2 and '書き方' in err, f'読めない宣言で 2 を返さない: {rc}')
        rc, out, err = quiet(['free'])
        check(rc == 0 and '宣言がありません' in out, f'宣言が無いときに 0 と断りを返さない: {rc}')
        keep = os.environ.pop(MIN_FREE_ENV, None)
        try:
            os.environ[MIN_FREE_ENV] = f'{here * 1000}@{t}'
            check(quiet(['free'])[0] == 2, f'環境変数 {MIN_FREE_ENV} の宣言を読んでいない')
        finally:
            os.environ.pop(MIN_FREE_ENV, None)
            if keep is not None:
                os.environ[MIN_FREE_ENV] = keep

        # 空きを測れない所は、**足りることにしない**
        keep_free = free_bytes

        def cannot(path):
            raise PermissionError('測れない')
        try:
            globals()['free_bytes'] = cannot
            short = check_free([(1, str(t))])
            rc, out, err = quiet(['free', '--min-free', f'1@{t}'])
        finally:
            globals()['free_bytes'] = keep_free
        check(len(short) == 1 and short[0]['free'] is None and rc == 2 and '測れませんでした' in err,
              f'**空きを測れないのに、足りることにした**: {short} rc={rc}')
        # 宣言のパスの書き間違い: 親も無いパスだけ、そう言う（まだ無い出力先は言わない）
        rc, out, err = quiet(['free', '--min-free', f'1@{t / "wbe" / ".next"}'])
        check(rc == 0 and '書き間違い' in err and str(t) in err, f'親も無いパスの宣言で、何も言わない: {err!r}')
        rc, out, err = quiet(['free', '--min-free', f'1@{t / "まだ無い出力先"},1'])
        check(rc == 0 and err == '', f'まだ無い出力先の宣言を、書き間違いと言った: {err!r}')

        # ── 置き換えと、設定の差し替え
        check(fill('serve out @PORT@ @URL@/x', {'PORT': 5, 'URL': 'http://h:5'})
              == 'serve out 5 http://h:5/x', '@PORT@・@URL@ を置き換えていない')
        check(fill('echo ${PORT} $URL', {'PORT': 5, 'URL': 'u'}) == 'echo ${PORT} $URL',
              'shell の変数の書き方まで置き換えた')
        src, dst = t / 'web.json', t / 'web.out.json'
        src.write_text(json.dumps({
            'pages': [{'url': 'http://127.0.0.1:8802/index.html', 'scroll': ['#a']},
                      {'url': 'http://localhost:8802/profile.html?x=1'},
                      {'url': 'http://[::1]:8802'}],
            'note': '外の URL は替えない https://example.invalid/ と http://127.0.0.1.example.invalid/',
            'docs': 'https://example.invalid/a', 'near': 'http://127.0.0.10:1/x',
            'other': 'http://127.0.0.1:9999/y', 'n': 3}, ensure_ascii=False), encoding='utf-8')
        n = rewrite_config(src, dst, 'http://127.0.0.1:40001')
        got = json.loads(dst.read_text(encoding='utf-8'))
        check(n == 4 and got['pages'][0]['url'] == 'http://127.0.0.1:40001/index.html'
              and got['pages'][1]['url'] == 'http://127.0.0.1:40001/profile.html?x=1'
              and got['pages'][2]['url'] == 'http://127.0.0.1:40001'
              and got['other'] == 'http://127.0.0.1:40001/y',
              f'手元の URL の頭を差し替えていない: {n} {got}')
        check(got['docs'] == 'https://example.invalid/a' and got['near'] == 'http://127.0.0.10:1/x'
              and 'example.invalid' in got['note'] and got['n'] == 3
              and got['pages'][0]['scroll'] == ['#a'],
              '外の URL か、URL でない値まで書き換えた')
        check(json.loads(src.read_text(encoding='utf-8'))['pages'][0]['url'].endswith(':8802/index.html'),
              '元の設定を書き換えた')
        n = rewrite_config(src, dst, 'http://127.0.0.1:40001', only='http://127.0.0.1:8802/')
        got = json.loads(dst.read_text(encoding='utf-8'))
        check(n == 1 and got['other'] == 'http://127.0.0.1:9999/y'
              and got['pages'][1]['url'].startswith('http://localhost:8802'),
              f'頭を名指ししたのに、ほかの URL まで替えた: {n}')
        (t / 'no.json').write_text('{"pages": [{"url": "https://example.invalid/"}]}', encoding='utf-8')
        check(rewrite_config(t / 'no.json', dst, 'http://127.0.0.1:1') == 0,
              '替える URL が無い設定で、0 を返していない')

        # ── ポートとサーバー
        p1, p2 = free_port(), free_port()
        check(1024 < p1 < 65536 and 1024 < p2 < 65536, '取ったポートが範囲の外')
        check(probe(p1) is None, '誰も聞いていないポートが答えたことにした')
        site = t / 'site'
        site.mkdir()
        (site / 'index.html').write_text('HELLO', encoding='utf-8')
        serve = f'"{py}" -m http.server @PORT@ --bind 127.0.0.1 --directory "{site}"'
        a = Server(serve, log=str(t / 'a.log'))
        b = Server(serve, log=str(t / 'b.log'))
        try:
            check(a.start(kill) is None and b.start(kill) is None, 'サーバーを2つ並べて起こせない')
            check(a.port and b.port and a.port != b.port, '並べた2つのサーバーが同じポートになった')
            check(a.url == f'http://127.0.0.1:{a.port}' and probe(a.port) == '127.0.0.1'
                  and a.alive(), '起きたサーバーの URL が違うか、答えない')
            pa = a.proc.pid
        finally:
            a.stop(kill)
            b.stop(kill)
        a.stop(kill)    # 2回呼んでも落ちない
        check(not a.alive() and not pid_alive(pa) and probe(a.port) is None,
              '止めたサーバーが残っている')

        # 起きる前に終わるサーバー: やり直してから、起きなかったと言う
        bad = Server(f'"{py}" -c "raise SystemExit(3)"', ready_timeout=10)
        check(bad.start(kill) == 'server_failed' and bad.attempts == SERVER_TRIES and not bad.alive(),
              f'起きる前に終わるサーバーを {SERVER_TRIES} 回試していないか、理由が違う: {bad.attempts}')
        # 最初の1回だけ落ちるサーバー: 別のポートでやり直して起きる
        flag = t / 'first'
        flaky = (f'"{py}" -c "import os,sys,subprocess; f={str(flag)!r}; '
                 f'sys.exit(3) if not os.path.exists(f) and not open(f,\'w\').close() else '
                 f'os.execv(sys.executable,[sys.executable,\'-m\',\'http.server\',\'@PORT@\','
                 f'\'--bind\',\'127.0.0.1\',\'--directory\',{str(site)!r}])"')
        fl = Server(flaky, ready_timeout=20)
        try:
            check(fl.start(kill) is None and fl.attempts == 2, f'1回落ちたあと、やり直して起こしていない: {fl.attempts}')
        finally:
            fl.stop(kill)
        # 答えないサーバー: 待ち切って、やり直さない
        slow = Server(f'"{py}" -c "import time; time.sleep(60)"', ready_timeout=1)
        start = time.monotonic()
        check(slow.start(kill) == 'server_not_ready' and slow.attempts == 1 and not slow.alive(),
              '答えないサーバーを「待っても答えない」にしていないか、やり直した')
        check(time.monotonic() - start < 15, '答えないサーバーを待ち続けた')
        # ほかの誰かがそのポートで答えている: 環境の衝突
        other = Server(serve)
        try:
            check(other.start(kill) is None, '相手役のサーバーを起こせない')
            taken = other.port
            clash = Server(serve, ready_timeout=10, pick_port=lambda: taken)
            check(clash.start(kill) == 'port_conflict' and not clash.alive(),
                  'ポートがぶつかったのに、環境の衝突にしていない')
            check(clash.attempts == SERVER_TRIES and other.alive() and probe(taken) == '127.0.0.1',
                  'ぶつかったあとにやり直していないか、ぶつかった相手のサーバーを止めた')
            # 起こす前から答えている相手が居るなら、**サーバーを起こさない**
            spawned = []
            early = Server(serve, ready_timeout=10, pick_port=lambda: taken)
            early.on_spawn = spawned.append
            check(early.start(kill) == 'port_conflict' and spawned == [],
                  'ほかの誰かが答えているポートで、サーバーを起こした')
        finally:
            other.stop(kill)
        # 取ってから起こすまでのあいだに、ほかの誰かがそのポートで聞き始めた（自分のサーバーは
        # 生きているが、聞いていない）。聞いているプロセスを調べられる機体でだけ見分けられる
        check(listener_pids(free_port()) is None, '誰も聞いていないポートに、聞き手が居ることにした')
        if listener_pids(a.port or 0) is None and shutil.which('lsof') and os.name != 'nt':
            late_port = free_port()
            sleeper = f'"{py}" -c "import time; time.sleep(60)"'
            stranger = {}

            def pick_late():
                stranger['p'] = subprocess.Popen(
                    [py, '-m', 'http.server', str(late_port), '--bind', '127.0.0.1', '--directory', str(site)],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return late_port
            late = Server(sleeper, ready_timeout=20, tries=1, pick_port=lambda: late_port)
            late_spawn = late._spawn

            def spawn_then_stranger(port, env):
                proc = late_spawn(port, env)
                pick_late()
                return proc
            late._spawn = spawn_then_stranger
            try:
                check(late.start(kill) == 'port_conflict' and not late.alive(),
                      '答えているのが自分のサーバーでないのに、起きたことにした')
                check(listener_pids(late_port) == {stranger['p'].pid}, '聞いているプロセスの調べ方が変わった')
            finally:
                late.stop(kill)
                if stranger.get('p'):
                    kill(stranger['p'])
        # 同じポートを、片方が全部の宛先で、片方が名指しで聞いているとき、答えるのは名指しの側
        text = ('p100\nf3\ntIPv4\nn*:5000\np200\nf4\ntIPv4\nn127.0.0.1:5000\n'
                'p300\nf5\ntIPv6\nn*:5000\np400\nf6\ntIPv6\nn[::1]:5000\n')
        rows = parse_listeners(text)
        check(rows == [(100, 'IPv4', '*'), (200, 'IPv4', '127.0.0.1'), (300, 'IPv6', '*'), (400, 'IPv6', '[::1]')],
              f'聞いているプロセスの一覧の読み方が変わった: {rows}')
        check(answering(rows) == {200} and answering(rows, '[::1]') == {400}
              and answering([r for r in rows if r[0] != 200]) == {100}
              and answering([r for r in rows if r[0] == 300]) == {300}
              and answering([(1, 'IPv4', '192.0.2.1')]) == set(),
              '**宛先を名指しで聞いている相手が答えるのに、全部の宛先で聞いている側を答える側にした**')

        # 段の途中で、サーバーが居なくなった・入れ替わった・聞くのをやめた
        srv = Server(serve)
        try:
            check(srv.start(kill) is None and srv.lost() is None, '答えているサーバーを、居なくなったと言った')
            keep_port = srv.port
            srv.port = free_port()
            check(srv.lost() == 'not_listening', f'誰も聞いていないのに、答えていることにした: {srv.lost()}')
            srv.port = keep_port
            kill(srv.proc)
            check(srv.lost() == 'exited', f'止まったサーバーを、答えていることにした: {srv.lost()}')
        finally:
            srv.stop(kill)
        if shutil.which('lsof') and os.name != 'nt':
            one, two = Server(serve), Server(serve)
            try:
                check(one.start(kill) is None and two.start(kill) is None, 'サーバーを2つ起こせない')
                one.port = two.port     # 自分のプロセスは生きているが、そのポートで答えるのは別のサーバー
                check(one.lost() == 'replaced', f'**別のサーバーが答えているのに、自分の物にした**: {one.lost()}')
            finally:
                one.stop(kill)
                two.stop(kill)

        # 止める合図: 待っているあいだに来たら、起こしたサーバーを止めて抜ける
        calls = {'n': 0}

        def stopped():
            calls['n'] += 1
            return calls['n'] > 3
        st = Server(f'"{py}" -c "import time; time.sleep(60)"', ready_timeout=30, stopped=stopped)
        check(st.start(kill) == 'interrupted' and not st.alive(), '止める合図で、サーバーを止めて抜けていない')
        check(Server('"この名前のコマンドは無い" @PORT@').start(kill) == 'server_failed',
              '無いコマンドのサーバーを「起きない」にしていない')
        lg = Server(f'"{py}" -c "print(\'boot-log-line\'); raise SystemExit(3)"', log=str(t / 'l.log'),
                    ready_timeout=10, tries=1)
        lg.start(kill)
        # サーバーの出力の文字コードは機体で変わる（Windows は cp932）。**試験の目印は ASCII にする**
        check(any('boot-log-line' in line for line in lg.log_tail()), 'サーバーの出力を控えていない')
        check(Server('x').log_tail() == [], '控えの無いサーバーの出力で落ちた')

        # ── 持ち主の印と回収
        tmp = t / 'tmp'
        tmp.mkdir()
        parent_real = os.path.realpath(tmp)

        def folder(name, **mark):
            d = tmp / name
            d.mkdir()
            (d / 'big.bin').write_bytes(b'x' * 10)
            if mark.pop('marked', True):
                m = write_mark(d, **{k: mark.pop(k) for k in ('pid', 'kind') if k in mark})
                if mark:
                    m.update(mark)
                    (d / OWNER_FILE).write_text(json.dumps(m), encoding='utf-8')
            return d

        gone = subprocess.Popen([py, '-c', 'pass'])
        gone.wait()
        dead = folder('harness_run.dead', pid=gone.pid)
        mine = folder('harness_run.live')                       # 持ち主はこのプロセス（生きている）
        plain = folder('mext-web-verify.AAAA', marked=False)    # 案件が残した物（印が無い）
        other_tool = folder('harness_run.tool', pid=gone.pid, tool='別の道具')
        other_schema = folder('harness_run.schema', pid=gone.pid, schema=99)
        other_host = folder('harness_run.host', pid=gone.pid, host='別の機体.invalid')
        moved = folder('harness_run.moved', pid=gone.pid, path=str(tmp / 'どこか別の所'))
        bad_pid = folder('harness_run.badpid', pid=gone.pid)
        m = read_mark(bad_pid)
        m['pid'] = '文字'
        (bad_pid / OWNER_FILE).write_text(json.dumps(m), encoding='utf-8')
        broken = folder('harness_run.broken', marked=False)
        (broken / OWNER_FILE).write_text('{壊れた印', encoding='utf-8')
        listed = folder('harness_run.list', marked=False)
        (listed / OWNER_FILE).write_text('[1, 2]', encoding='utf-8')
        reused = folder('harness_run.reused', started='Thu Jan  1 00:00:00 1970')   # PID は生きているが別のプロセス
        outside = t / 'outside'
        outside.mkdir()
        (outside / 'keep.txt').write_text('消してはいけない', encoding='utf-8')
        write_mark(outside, pid=gone.pid)
        (tmp / 'harness_file').write_text('ファイル', encoding='utf-8')
        link_ok = hasattr(os, 'symlink')
        if link_ok:
            try:
                os.symlink(outside, tmp / 'harness_run.link')
                os.symlink(outside / 'keep.txt', dead / 'link-to-outside')
            except OSError:
                link_ok = False

        check(read_mark(dead)['pid'] == gone.pid and read_mark(dead)['path'] == os.path.realpath(dead)
              and read_mark(dead)['tool'] == OWNER_TOOL and read_mark(plain) is None
              and read_mark(broken) is None and read_mark(listed) is None, '印の読み書きが変わった')
        expect = {dead: 'reap', mine: 'in_use', plain: 'no_mark', other_tool: 'foreign_mark',
                  other_schema: 'foreign_mark', other_host: 'other_host', moved: 'moved',
                  bad_pid: 'in_use', broken: 'no_mark', listed: 'no_mark',
                  tmp / 'harness_file': 'not_dir'}
        if proc_started(os.getpid()):
            expect[reused] = 'reap'
            # 印を付けた側と回収する側で、言語や時間帯の設定が違っても、動いている持ち主は「使用中」のまま
            keep_env = {k: os.environ.get(k) for k in ('TZ', 'LC_ALL', 'LANG')}
            try:
                seen = set()
                for tz, lang in (('UTC', 'C'), ('Asia/Tokyo', 'ja_JP.UTF-8'), ('America/New_York', 'en_US.UTF-8')):
                    os.environ.update(TZ=tz, LC_ALL=lang, LANG=lang)
                    seen.add(proc_started(os.getpid()))
                    check(classify_folder(mine, parent_real) == 'in_use',
                          f'**設定（{tz}・{lang}）が違うだけで、使用中の物を回収の対象にした**')
                check(len(seen) == 1, f'始まった時刻の文字列が、設定で変わる: {sorted(map(str, seen))}')
            finally:
                for k, v in keep_env.items():
                    if v is None:
                        os.environ.pop(k, None)
                    else:
                        os.environ[k] = v
        if link_ok:
            expect[tmp / 'harness_run.link'] = 'not_dir'
        for d, want in expect.items():
            got = classify_folder(d, parent_real)
            check(got == want, f'{d.name}: 回収の判定が {got}（{want} のはず）')
        check(classify_folder(outside, parent_real) == 'moved', '置き場の外のフォルダを回収の対象にした')

        dry = reap(tmp, dry_run=True)
        check(str(Path(parent_real) / dead.name) in dry['reaped'] and dead.exists(),
              '--dry-run で消したか、対象を挙げていない')
        rc, out, err = quiet(['reap', '--parent', str(tmp), '--dry-run'])
        check(rc == 0 and dead.exists() and '回収できます' in out, f'reap --dry-run の入口が違う: {rc} {out!r}')
        rc, out, err = quiet(['reap', '--parent', str(tmp)])
        check(rc == 0 and not dead.exists() and '回収しました' in out, f'持ち主の居ない作業フォルダを回収していない: {rc}')
        for d in (mine, plain, other_tool, other_schema, other_host, moved, bad_pid, broken, listed):
            check(d.exists() and (d / 'big.bin').exists(), f'回収してはいけない物を消した: {d.name}')
        check((outside / 'keep.txt').read_text(encoding='utf-8') == '消してはいけない',
              'リンクの先（置き場の外）を消した')
        check('使用中の物は残しています: 2 個' in out, f'使用中の物の数を言っていない: {out!r}')
        rc, out, err = quiet(['reap', '--parent', str(tmp)])
        check(rc == 0 and out.count('回収しました') == 0, '回収する物が無いのに、回収したと言った')
        rc, out, err = quiet(['reap', '--parent', str(t / '無い置き場')])
        check(rc == 2 and '置き場' in err, f'無い置き場で 2 を返さない: {rc}')

        # 消せなかったときは、そう言って 2。**印は残し、次の検査がまた試す**
        stuck = folder('harness_run.stuck', pid=gone.pid)
        keep_remove = _remove
        globals()['_remove'] = lambda path: None
        try:
            rc, out, err = quiet(['reap', '--parent', str(tmp)])
        finally:
            globals()['_remove'] = keep_remove
        check(rc == 2 and '消せませんでした' in err and stuck.exists(),
              f'消せなかった作業フォルダを、回収したことにした: {rc}')
        check(classify_folder(stuck, parent_real) == 'reap',
              '**消しきれなかった物の印が先に消え、次から回収も注意もされない**')
        rc, out, err = quiet(['reap', '--parent', str(tmp)])
        check(rc == 0 and not stuck.exists(), f'消しきれなかった物を、次の回で回収していない: {rc}')

        # 中に書き込めないフォルダがあっても、消しきる（外を指すリンクの先は変えない）
        if os.name != 'nt':
            locked = folder('harness_run.locked', pid=gone.pid)
            deep = locked / 'a' / 'b'
            deep.mkdir(parents=True)
            (deep / 'x').write_text('x', encoding='utf-8')
            outside.chmod(0o500)
            os.symlink(outside, locked / 'a' / 'out')
            deep.chmod(0o500)
            (locked / 'a').chmod(0o000)
            rc, out, err = quiet(['reap', '--parent', str(tmp)])
            check(rc == 0 and not locked.exists(), f'書き込めないフォルダのある作業フォルダを、消しきれない: {rc} {err!r}')
            check(outside.stat().st_mode & 0o777 == 0o500 and (outside / 'keep.txt').exists(),
                  'リンクの先（置き場の外）の設定を変えたか、中身を消した')
            outside.chmod(0o700)
            if locked.exists():
                (locked / 'a').chmod(0o700)

        # **持ち主が居なくても、中で段かサーバーが動いていれば使用中**
        busy = folder('harness_run.busy', pid=gone.pid)
        sleeper = subprocess.Popen([py, '-c', 'import time; time.sleep(120)'])
        try:
            inner = busy / 'harness_stage.x'
            inner.mkdir()
            write_mark(inner, pid=os.getpid(), kind='stage')
            check(classify_folder(busy, parent_real) == 'in_use', '**段を回す道具が動いている作業フォルダを、回収の対象にした**')
            write_mark(inner, pid=gone.pid, kind='stage')
            check(classify_folder(busy, parent_real) == 'reap', '中の持ち主も居ないのに、使用中にした')
            check(add_worker(inner, sleeper.pid) and classify_folder(busy, parent_real) == 'in_use',
                  '**段だけが動いている作業フォルダを、回収の対象にした**')
            rc, out, err = quiet(['reap', '--parent', str(tmp)])
            check(rc == 0 and (busy / 'big.bin').exists(), '**段が使用中の作業フォルダを消した**')
        finally:
            kill(sleeper)
        check(classify_folder(busy, parent_real) == 'reap', '段が終わったのに、使用中のままにした')
        add_worker(busy, os.getpid())
        check(classify_folder(busy, parent_real) == 'in_use', '印に直に控えたプロセスを見ていない')
        m = read_mark(busy)
        m['workers'][0]['started'] = 'Thu Jan  1 00:00:00 1970'
        _put_mark(busy, m)
        if proc_started(os.getpid()):
            check(classify_folder(busy, parent_real) == 'reap', '同じ PID の別のプロセスを、段と見なした')
        for odd in ('なにか', ['なにか'], [{'pid': '文字'}]):
            m['workers'] = odd
            _put_mark(busy, m)
            check(classify_folder(busy, parent_real) == 'in_use', f'読めない控え {odd!r} で、回収の対象にした')
        if os.name != 'nt':
            # 段は終わったが、段が起こした子が同じ組に残っている
            lead = subprocess.Popen([py, '-c', 'import subprocess, sys\n'
                                               'subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])\n'],
                                    start_new_session=True)
            lead.wait()
            m['workers'] = [{'pid': lead.pid, 'started': None}]
            _put_mark(busy, m)
            check(classify_folder(busy, parent_real) == 'in_use', '段が起こした子が残っているのに、回収の対象にした')
            os.killpg(lead.pid, 9)
            check(until(lambda: classify_folder(busy, parent_real) == 'reap'), '子も居なくなったのに、使用中のままにした')
        check(add_worker(t / '無いフォルダ', 1) is False, '印の無いフォルダに、控えたことにした')
        check(remove_folder(busy) and not busy.exists() and remove_folder(busy), '作業フォルダを消せないか、2回目で落ちた')
        if link_ok:
            check(remove_folder(tmp / 'harness_run.link') is False and (outside / 'keep.txt').exists(),
                  'リンクを、フォルダとして消した')

        # mark の入口
        made = t / 'made'
        made.mkdir()
        rc, out, err = quiet(['mark', str(made), '--pid', str(gone.pid)])
        check(rc == 0 and read_mark(made)['pid'] == gone.pid and read_mark(made)['kind'] == 'run',
              f'mark が印を書いていない: {rc}')
        rc, out, err = quiet(['mark', str(made)])
        check(rc == 0 and read_mark(made)['pid'] == os.getpid(), 'PID を省いた mark が、自分を持ち主にしていない')
        rc, out, err = quiet(['mark', str(t / '無いフォルダ')])
        check(rc == 2 and '印を付けられません' in err, f'無いフォルダへの mark で 2 を返さない: {rc}')
        rc, out, err = quiet(['mark', str(made), '--pid', '0'])
        check(rc == 2 and 'PID' in err, f'PID が 0 の mark で 2 を返さない: {rc}')

    check(pid_alive(os.getpid()) and not pid_alive(gone.pid), 'プロセスが居るかの見分けが変わった')
    # **始まった時刻を読めないときは、居るものとして扱う**（使用中の物を回収しない側に倒す）
    keep_started = proc_started
    globals()['proc_started'] = lambda pid: None
    try:
        check(not owner_gone({'pid': os.getpid(), 'started': 'Mon Dec 21 00:00:00 2026'}),
              '**始まった時刻を読めないだけで、動いている持ち主を居ないことにした**')
    finally:
        globals()['proc_started'] = keep_started
    check(owner_gone({'pid': gone.pid}) and not owner_gone({'pid': os.getpid()})
          and not owner_gone({'pid': True}) and not owner_gone({'pid': -5}) and not owner_gone({}),
          '持ち主が居るかの見分けが変わった')
    rc, out, err = quiet([])
    check(rc == 2 and '使い方' in err, f'引数なしで 2 を返さない: {rc}')
    rc, out, err = quiet(['知らない入口'])
    check(rc == 2, f'知らない入口で 2 を返さない: {rc}')

    print('self-test: OK' if ok else 'self-test: NG')
    return 0 if ok else 1


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--self-test" in argv:
        return self_test()
    if not argv or argv[0] not in ('free', 'mark', 'reap'):
        print('使い方: stage_env.py free --min-free 大きさ[@パス] | mark <フォルダ> [--pid N] | '
              'reap [--parent 置き場] [--dry-run] | --self-test', file=sys.stderr)
        return 2
    cmd, rest = argv[0], argv[1:]
    ap = argparse.ArgumentParser(prog=f'stage_env.py {cmd}', description=__doc__.splitlines()[0])

    if cmd == 'free':
        ap.add_argument('--min-free', action='append', default=[], metavar='大きさ[@パス]',
                        help=f'要る空き（カンマで並べられる。無ければ環境変数 {MIN_FREE_ENV}）')
        args = ap.parse_args(rest)
        texts = [t for value in args.min_free for t in split_decls(value)] \
            or split_decls(os.environ.get(MIN_FREE_ENV))
        if not texts:
            print('空き容量の宣言がありません（見ていません）。')
            return 0
        decls = []
        for text in texts:
            d = parse_min_free(text)
            if d is None:
                print(f'空き容量の宣言の書き方が違います: {text!r}（大きさ[@パス]。大きさは 500M・2G など）。'
                      f'確かめていません。', file=sys.stderr)
                return 2
            decls.append(d)
        say_odd(decls)
        short = check_free(decls)
        if short:
            print('環境不足: 空き容量が、案件の宣言より少ないです。', file=sys.stderr)
            say_short(short)
            print('  **これは検査の失敗ではありません。空きを作ってから回し直してください。**', file=sys.stderr)
            return 2
        print('空き容量は足りています。')
        return 0

    if cmd == 'mark':
        ap.add_argument('folder')
        ap.add_argument('--pid', type=int, default=None, help='持ち主の PID（既定はこのプロセス）')
        ap.add_argument('--kind', default='run')
        args = ap.parse_args(rest)
        if args.pid is not None and args.pid <= 0:
            print(f'持ち主の PID が {args.pid} です。1 以上にしてください。', file=sys.stderr)
            return 2
        try:
            write_mark(args.folder, pid=args.pid, kind=args.kind)
        except OSError as e:
            print(f'持ち主の印を付けられません（{args.folder}）: {type(e).__name__}', file=sys.stderr)
            return 2
        return 0

    ap.add_argument('--parent', default=tempfile.gettempdir(), help='作業フォルダの置き場（既定は一時フォルダ）')
    ap.add_argument('--dry-run', action='store_true', help='消さずに、回収できる物を挙げる')
    args = ap.parse_args(rest)
    if not Path(args.parent).is_dir():
        print(f'作業フォルダの置き場がありません: {args.parent}', file=sys.stderr)
        return 2
    result = reap(args.parent, dry_run=args.dry_run)
    if result['reaped']:
        did = '回収できます' if args.dry_run else '回収しました'
        print(f'持ち主の居ない検査の作業フォルダを {len(result["reaped"])} 個{did}'
              f'（使用中の物は残しています: {len(result["in_use"])} 個）。')
        for path in result['reaped']:
            print(f'  - {path}')
    if result['failed']:
        print(f'持ち主の居ない作業フォルダを {len(result["failed"])} 個、消せませんでした:', file=sys.stderr)
        for path in result['failed']:
            print(f'  - {path}', file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    sys.exit(main())
