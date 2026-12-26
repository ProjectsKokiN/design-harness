"""道具のコードから、**読み込む部品**と**実際に呼ぶ道具**だけを読む（#243）。`source_permission_check.py` が使う。

名前が書いてあるだけ（案内の文・守るファイルの一覧・`git add`）では、呼んだことにしない。

- **呼ぶ**: `python3 x.py`・`./x.sh`・`source x.sh` の形。Python と JS では `['python3', 'x.py']` と `spawn('node', ['x.mjs'])` の形。
  道具の場所を変数に入れてから呼ぶ形は、変数に入れた字まで戻って読む
- **読み込む**: Python の `import`・`from . import part`・`from lib import real`、JS の `import`・`require`、シェルの `source`
- **読めない**: 呼ぶ道具が引数や設定で決まる形（`python3 "$1"`）。`dark` に書いてある字を入れて、使う側が名前を出す

- シェルの知らない語（`step "名前" …`・`retry 3 …`）の後ろは、回す語・変数（`"$PY"`）・道具の名前の順に探す。渡した物を回さない語は `HANDLES`

**限界**（読めない形）:

- `npm run x`・`make x` の先（package.json と Makefile は、使う側が入口として読む）、`python3 -c`・`node -e` に書いた字の中
- 自分で作った関数に道具の名前だけを渡す形（Python・JS の `run('x.py')`・`run('python3', 'x.py')`）
- Python の `shlex.split('python3 x.py')`・`f'{sys.executable} x.py'`、`src/` の部品の `from mypkg import real`
- シェルで、値がこのファイルに無い変数だけで回す形（`step "名前" "$TOOL"`）
- シェルの条件や否定の後ろを丸括弧で囲み、間に空白が無い形（`if (python3 x.py)`・`while (…)`・`! (…)`。`if ( python3 x.py )` は読める）

**`--run` の側を変数に入れた形も、通していると読む**（#257）: `RUN="… --run docs --"` と `$RUN python3 x.py`、Python の
`G + ['python3', 'x.py']`・`[*G, …]`・`[…, '--', *C]`、JS の `[...g, …]`・`['…', '--', ...c]`。
**その変数が空になる道・別の値になる道が1つでもあれば、数える**（`G = []` のあと条件つきで入れる・`… if x else []`・`RUN=`・`unset RUN`・`read RUN`・
`if` の中だけや `&&` の後ろで入れる・関数の引数で受け取る）。道具の並びをほかでも使うとき・コマンドを並べた一覧の中の別のコマンドも、数える。

**正しいのに「`--run` を通さずに」と数える形**: 配列に入れた `"${RUN[@]}" python3 x.py`、並びを関数の引数や戻り値で受け渡す形、`tuple([...])` で作った並び、`if` と `else` の両方で `RUN` に入れる形、
`RUN` に入れる行が使う関数より後ろにある形。`--run` は呼び出しの行に直接書く。

**`--run` を通していないのに、数えない形**: ほかのファイルが、この道具の並びの変数（`C`）を読み込んで直に回す形・関数の中で書き換えられて空になる `G`（`f(G)` の先の `clear()`）・`.` で読み込んだ先で空にする `RUN`。
"""
import ast
import bisect
import io
import json
import posixpath
import re
import tokenize
from pathlib import Path

EXTS = (".py", ".sh", ".mjs", ".cjs", ".js", ".ts", ".tsx", ".jsx", ".rb")
RUNNER = r"(?:python[\d.]*|pypy3?|py|node|bash|sh|zsh|ruby|tsx|ts-node|deno|bun)"
IS_RUNNER = re.compile(rf"(?:.*/)?{RUNNER}(?:\.exe)?$")
#: 前に付けても、後ろの物がそのまま回る語
WRAP = {"env", "exec", "time", "nohup", "caffeinate", "command", "npx", "uv", "poetry", "pipenv", "run", "nice", "sudo", "if", "then", "do", "else",
        "elif", "while", "until", "!", "{", "("}
#: 値を1つ取るオプション（値を道具と読み違えない）
VALUED = {"-X", "-W", "-r", "--require", "--import", "--loader", "--experimental-loader", "--tsconfig"}
#: 後ろの字は、読み上げるか、扱うだけ。回さない
TALK = re.compile(r"^\s*(?:echo|printf|cat|grep|rg|git|rm|cp|mv|ls|chmod|touch|test|\[|:|diff|head|tail|wc|sed|awk|read|export\s+-f)\b")
#: 知らない語のうち、渡された道具を回さないもの（調べる・整える・並べる）。ここに無い語は、回すと読む
HANDLES = re.compile(r"(?:\[\[?|for|case|select|in|set|unset|local|declare|typeset|readonly|export|return|exit|alias|shift|cd|pushd|mkdir|ln|install|tee|tar|zip|unzip|"
                     r"rsync|scp|find|xargs|sort|uniq|cmp|comm|cut|tr|jq|stat|file|less|more|open|code|vim?|nano|basename|dirname|realpath|readlink|md5|md5sum|"
                     r"shasum|sha\d+sum|curl|wget|shellcheck|shfmt|black|ruff|flake8|pylint|mypy|pyright|isort|eslint|prettier|biome|tsc|esbuild|.*:)$")
VAR = re.compile(r"\$\{?(\w+)\}?")
IS_SH = re.compile(r"(?:.*/)?(?:ba|z|da)?sh$")
SPAWNS = {"run", "Popen", "call", "check_call", "check_output", "getoutput", "getstatusoutput", "system", "popen", "run_path",
          "create_subprocess_exec", "create_subprocess_shell"}
GUARD = "source_permission_check.py"


def is_code(first, w):
    """first に付けたとき、後ろの字をコードとして回すオプションか（`-c`・`bash -lc`・`node -e`）。シェルの `-e` は「落ちたら止まる」。"""
    return bool(re.fullmatch(r"-(?:[A-Za-z]*c)?" if IS_SH.match(first) else r"-(?:[A-Za-z]*c|e|p|pe)?|--eval", w))


def reads_only(first, w):
    """first に付けたとき、構文を見るだけで回さないオプションか（`bash -n`・`node --check`）。"""
    return bool(IS_SH.match(first) and re.fullmatch(r"-[A-Za-z]*n[A-Za-z]*", w) or re.search(r"(?:^|/)node(?:\.exe)?$", first) and w == "--check")


def guards(texts):
    """字の並びが、`--run` を通す側か。"""
    return any(GUARD in t for t in texts) and any("--run" in t for t in texts)


def strip_comments(name, text):
    """説明の文を落とす。Python は字句どおり（説明だけの文字列も落とす。変数に入れた文字列は残す）。ほかは行ごと。"""
    if name.endswith(".py"):
        try:
            lines, cut = text.splitlines(keepends=True), []
            for t in tokenize.generate_tokens(io.StringIO(text).readline):
                if t.type == tokenize.COMMENT:
                    cut.append((t.start, t.end))
            for n in ast.walk(ast.parse(text)):
                if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and ast.get_docstring(n, clean=False) is not None:
                    d = n.body[0].value
                    at = [len(lines[row - 1].encode()[:col].decode()) for row, col in ((d.lineno, d.col_offset), (d.end_lineno, d.end_col_offset))]
                    cut.append(((d.lineno, at[0]), (d.end_lineno, at[1])))
            for (r1, c1), (r2, c2) in sorted(cut, reverse=True):
                keep = '""' if r1 != r2 or lines[r1 - 1][c1:c1 + 1] != "#" else ""
                head, tail = lines[r1 - 1][:c1], lines[r2 - 1][c2:]
                lines[r1 - 1:r2] = [head + keep + "\n" * (r2 - r1) + tail]
                lines[r1:r1] = [""] * (r2 - r1)               # 行の数を変えない（後ろから切るので、前の位置は動かない）
            return "".join(lines)
        except (SyntaxError, ValueError, tokenize.TokenError, IndentationError, RecursionError):
            pass
    return "\n".join("" if re.match(r"\s*(?:#(?!!)|//|\*(?!\S*\())", x) else x for x in text.splitlines())


class Found:
    """1つの道具が読み込む・呼ぶ物。calls は [(書いてある場所, 行)]。"""

    def __init__(self):
        self.loads, self.calls, self.dark = [], [], []


# ---- シェル ----

def words(cmd):
    return [re.sub(r"[\"']", "", w) for w in re.findall(r"(?:\"(?:\\.|[^\"\\])*\"|'[^']*'|\$\([^)]*\)|\$\{[^}]*\}|\\.|[^\s\"'\\])+", cmd)]


def is_script(w):
    return w.endswith(EXTS)


def target(ws):
    """回す物。("道具", 場所)・("部品", python -m の名前)・("変数", 字)・None（道具ではない）。"""
    i = 0
    while i < len(ws) and (ws[i] in WRAP or re.match(r"[A-Za-z_]\w*\+?=", ws[i]) or ws[i].startswith("-") and i and ws[0] in WRAP):
        i += 1
    if i < len(ws) and ws[i] in ("timeout", "gtimeout"):
        return target(ws[i + 2:])
    if i >= len(ws):
        return None
    first, rest = ws[i], ws[i + 1:]
    if first in ("source", "."):
        return ("道具", rest[0]) if rest else None
    if is_script(first):
        return ("道具", first)
    var = VAR.fullmatch(first)
    if not (IS_RUNNER.match(first) or var):
        return ("道具", first) if "/" in first and not first.startswith("$") else None
    j = 0
    while j < len(rest):
        w = rest[j]
        if w == "-m":
            return ("部品", rest[j + 1]) if j + 1 < len(rest) else None
        if is_code(first, w) or reads_only(first, w) or w.startswith("<"):
            return None
        if re.match(r"[\d&]?>", w):                                      # 出力の行き先。`> x` なら2語
            j += 1 if re.search(r"[^\d&>]", w) else 2
        elif w in VALUED or IS_SH.match(first) and re.fullmatch(r"[-+][a-z]*o", w):    # bash -euo pipefail x.sh
            j += 2
        elif w.startswith("-") or first.endswith(("deno", "bun")) and w == "run":
            j += 1
        else:
            return ("変数", w) if re.fullmatch(r"\$\{?[\w@*]+\}?", w) and not var else ("道具", w) if is_script(w) or not var else None
    return ("変数", first) if var else None


def sh_code(ws):
    """`sh -c '…'`・`bash -lc "…"` の中の字。無ければ None。"""
    for i, w in enumerate(ws):
        j = i + 1
        while IS_SH.match(w) and j < len(ws) and ws[j][:1] in ("-", "+"):
            if is_code(w, ws[j]):
                return ws[j + 1] if j + 1 < len(ws) else ""
            j += 2 if re.fullmatch(r"[-+][a-z]*o", ws[j]) else 1
    return None


def front(ws):
    """前に付ける語（`if`・`do`・`env`・`X=1`）を飛ばした、先頭の語の番号。"""
    return next((i for i, w in enumerate(ws) if w not in WRAP and not re.match(r"[A-Za-z_]\w*\+?=", w)), len(ws))


def later(ws, scripts_of):
    """先頭が知らない語のとき、その後ろで回る物（`step "名前" "$PY" x.py`・`retry 3 ./x.sh`）。scripts_of は、変数に入れた道具。"""
    head = front(ws)
    if head < len(ws) and (IS_RUNNER.match(ws[head]) or VAR.fullmatch(ws[head]) and is_code("python3", (ws[head + 1:] or ["x"])[0])):
        return []                                                      # `python3 -c "…" x.py` の x.py は、渡す字
    if head < len(ws) and HANDLES.match(ws[head]) and ws[head] != "xargs":
        head = len(ws)
    plain = []
    for i, w in enumerate(ws[1:], 1):
        if IS_RUNNER.match(w) or w == "source":
            return [target(ws[i:])]
        if i <= head or head == len(ws):
            continue
        if VAR.fullmatch(w):
            got = target(ws[i:])
            if got and (got[0] != "変数" or scripts_of(w)):
                return [got]
            if i + 1 < len(ws) and is_code("python3", ws[i + 1]):
                return []
        elif is_script(w) and " " not in re.sub(r"\$\(.*\)", "", w) and not re.match(r"-*[\w-]+=|[<>]", w) and not re.search(r"[<>]$", ws[i - 1]):
            plain.append((i, ("道具", w)))
    # すぐ後ろは、名前の札かもしれない（`step "fetch.py" ./x.sh`）。そのときは次も数える
    return [got for _, got in plain[:2 if plain and plain[0][0] == head + 1 else 1]]


def bare(cmd):
    """切り分けたあとに残る、対の無いかっこと ` を外す（`(cd a; python3 x.py)` の後ろ半分）。一覧の `F=(a.py b.py)` はそのまま。"""
    if cmd.count("`") % 2:
        cmd = cmd.replace("`", " ")
    m = re.match(r"\s*(?:(?:local|declare|readonly|export)\s+(?:-\w+\s+)*)?\w+\+?=\((.*)", cmd, re.S)
    if m:
        ws = words(m[1])
        if not ws or not (IS_RUNNER.match(ws[0]) or VAR.fullmatch(ws[0])):
            return cmd
        cmd = m[1]
    cmd = re.sub(r"^\s*\((?!\()", " ", cmd)
    while cmd.rstrip().endswith(")") and cmd.count(")") > cmd.count("(") and (len(cmd.split()) > 1 or cmd.strip()[0] in "./$"):   # 1語だけなら case の札
        cmd = cmd.rstrip()[:-1]
    return cmd


def lift(body):
    """引用符の外の `$( … | … )` の中を抜き出す。(中を `_` に替えた文, [(位置, 中の字)])。

    `|`・`||`・`&&`・`;` で切り分ける前に抜かないと、`N=$(grep -c U x.py | tr …)` の頭が `N=$(grep` になり、`grep` が見えない（#257）。
    """
    out, inner, i, quote = [], [], 0, ""
    while i < len(body):
        c = body[i]
        if c == "\\" and quote != "'":
            out.append(body[i:i + 2])
            i += 2
            continue
        if quote:
            quote = "" if c == quote else quote
        elif c in "\"'":
            quote = c
        elif body.startswith("$(", i) and not body.startswith("$((", i):
            j, depth, q = i + 2, 1, ""
            while j < len(body) and depth:
                d = body[j]
                if d == "\\" and q != "'":
                    j += 1
                elif q:
                    q = "" if d == q else q
                elif d in "\"'":
                    q = d
                else:
                    depth += {"(": 1, ")": -1}.get(d, 0)
                j += 1
            part = body[i + 2:j - 1]
            if not depth and re.search(r"[;&|\n]", part):
                inner.append((sum(map(len, out)), part))
                out.append("$(_" + "\x00" * (part.count("\n") + part.count("\x00")) + ")")     # 行の数は変えない
                i = j
                continue
        out.append(c)
        i += 1
    return "".join(out), inner


class Flow:
    """シェルの文の、どこがどの囲み（`if`・`case`・繰り返し・関数・かっこ）の中か。変数に必ず値が入っているかを見るのに使う（#257 の監査）。"""

    OPEN, CLOSE = {"if", "case", "for", "while", "until", "select", "{"}, {"fi", "esac", "done", "}"}
    HEAD = {"then", "do", "else", "elif", "if", "while", "until", "!", "{", "time"}      # この語の後ろは、また文の頭

    def __init__(self, body):
        # 引用符の中・説明の文を空白にした文。位置は変わらない
        self.body = body.replace("\x00", " ")
        self.plain = re.sub(r"\\[\s\S]|\"(?:\\[\s\S]|[^\"\\])*\"|'[^']*'|(?<![^\s;])#[^\n]*", lambda q: re.sub(r"[^\n]", "_" if q[0][0] != "#" else " ", q[0]), self.body)
        self.marks, stack, head, n = [(0, ())], [], True, 0
        for m in re.finditer(r"[\n;&|()]|[^\s;&|()]+", self.plain):
            t, n = m[0], n + 1
            top = stack[-1][0] if stack else ""
            if t == "(":
                stack.append(("(", n))
                head = True
            elif t == ")":
                if top == "(":
                    stack.pop()
                head = top != "(" or self.plain[m.start() - 1] == "("       # `case` の `a)` と、関数の `f()` の後ろは文の頭
            elif t in "\n;&|":
                if top == "case" and self.plain.startswith(";;", m.start()):   # `case` の枝ごとに、別の囲みと見る
                    stack[-1] = ("case", n)
                head = True
            elif head and t in self.CLOSE:
                if stack:
                    stack.pop()
                head = False
            else:
                if head and t in self.OPEN:
                    stack.append((t, n))
                elif head and t in ("else", "elif") and stack:
                    stack[-1] = ("if", n)
                head = head and t in self.HEAD
            self.marks.append((m.start(), tuple(stack)))

    def at(self, pos):
        return self.marks[bisect.bisect_right(self.marks, pos, key=lambda x: x[0]) - 1][1]

    def holds(self, name, pos, already):
        """pos の所で、name に `--run` を通す側が必ず入っているか。already は、外側で入っていたか。"""
        empty = rf"\b(?:unset|read|mapfile|readarray|getopts|printf\s+-v)\b[^\n;&|]*(?<![\w$]){name}\b|\b(?:local|declare|typeset)\b[^\n;&|]*\s{name}(?![\w=+])|\b(?:for|select)\s+{name}\b"
        if re.search(empty, self.plain):
            return False
        here, good = self.at(pos), already
        for m in re.finditer(rf"(?<![\w${{.-]){name}=(\"[^\"]*\"|'[^']*'|[^\s;&|)]*)", self.body):
            if self.plain[m.start()] == "_" and not self.plain.startswith(f"{name}=", m.start()):
                continue                                               # 引用符の中の字
            if not guards([m[1]]):
                return False
            before = re.sub(r"(?:\b(?:export|local|readonly|declare|typeset)(?:\s+-\w+)*\s*)$", "", self.plain[:m.start()].rstrip()).rstrip(" \t")
            own = self.at(m.start())
            # 必ず通る所か: 使う所を囲む囲みの中・手前・`&&` や `|` の後ろでない・`RUN=… 命令` の、その命令だけの値でない
            if m.start() < pos and here[:len(own)] == own and not before.endswith(("&&", "||", "|")) and re.match(r"[ \t]*(?:$|[\n;)}]|&&|\|\||(?<=\s)#)", self.plain[m.end():]):
                good = True
        return good


def shell(text, out, first_line=1, inner_text=False, outer=None, sure=frozenset()):
    """シェルの文から、回す物を読む。inner_text は、引用符の中の字（案内の文かもしれないので、頭から回す形だけを読む）。outer は、外側で変数に入れた値。"""
    kept, end = [], None
    for line in text.splitlines():                                     # ヒアドキュメントの中身は、回す文ではない
        if end is not None:
            kept.append("")
            end = None if line.strip() == end else end
            continue
        kept.append("" if re.match(r"\s*#", line) else line)
        m = re.search(r"<<-?\s*[\"']?(\w+)[\"']?", line)
        end = m[1] if m else None
    body = "\n".join(kept)
    body = re.sub(r"\\\n", lambda _: " \x00", body)                    # 続きの行。行の数は \x00 で覚える
    kept_vars = {k: list(v) for k, v in (outer or {}).items()}
    for name, value in re.findall(r"(?:^|[\s;(])(\w+)=(\"[^\"]*\"|'[^']*'|\([^)]*\)|[^\s;&|]+)", body):
        kept_vars.setdefault(name, []).append(value)
    for name, value in re.findall(r"\bfor\s+(\w+)\s+in\s+([^;\n]+)", body):
        kept_vars.setdefault(name, []).append(value)

    def scripts_of(w):
        return [x for v in kept_vars.get(re.sub(r"[${}]", "", w), []) for x in words(v.strip("()\"'")) if is_script(x)]

    def runner(w):
        """`PY="${PYTHON:-python3}"` のように、回す語を入れた変数なら、その語。"""
        m = VAR.fullmatch(w)
        for v in kept_vars.get(m[1], []) if m else [w] if w.startswith("${") else []:
            v = re.sub(r"^\$\{\w+:?[-=](.*)\}$", r"\1", v.strip("\"'")).strip("\"'")
            if v and IS_RUNNER.match(v.split()[0]):
                return v.split()[0]
        return w

    body, inner_parts = lift(body)
    flow = Flow(body) if GUARD in body or sure else None

    def through(name, pos):
        """pos の所で、変数 name に `--run` を通す側（`RUN="… --run docs --"`）が必ず入っているか。空になりうるなら偽。"""
        return flow is not None and flow.holds(name, pos, name in sure)

    def guarded(w, pos):
        v = VAR.fullmatch(w)
        return bool(v) and through(v[1], pos)

    def surely(pos):
        return {n for n in kept_vars if through(n, pos)}

    for pos, part in inner_parts:
        shell(part, out, first_line + body.count("\n", 0, pos) + body.count("\x00", 0, pos), inner_text, kept_vars, surely(pos))
    at = 0
    for m in re.finditer(r"(?:\"(?:\\.|[^\"\\])*\"|'[^']*'|[^\n;&|\"'])+", body):
        cmd, at = m[0], first_line + body.count("\n", 0, m.start()) + body.count("\x00", 0, m.start())
        cmd = cmd.replace("\x00", " ")
        for inner in re.findall(r"\$\(([^()]*(?:\([^()]*\)[^()]*)*)\)", cmd) + re.findall(r"\$\(([^()]*)$", cmd):        # $( … ) の中も回る
            shell(inner, out, at, outer=kept_vars, sure=surely(m.start()))
        cmd = re.sub(r"\s#.*$", "", cmd)
        for inner in re.findall(r"(?<!\\)`([^`\\]*)`", re.sub(r"(\"(?:\\.|[^\"\\])*\")|'[^']*'", lambda q: q[1] or "", cmd)) if not inner_text else ():       # `…` も同じ
            shell(inner, out, at, outer=kept_vars, sure=surely(m.start()))
        if TALK.match(cmd) or GUARD in cmd and "--run" in cmd:
            continue
        ws = words(bare(cmd))
        ws = [runner(w) for w in ws[:next((i for i, w in enumerate(ws) if guarded(w, m.start())), len(ws))]]     # `$RUN` の後ろは、`--run` を通している
        if TALK.match(" ".join(ws[front(ws):])):                       # `do echo "$t"`
            continue
        code, got = sh_code(ws), target(ws)
        todo = [got] if got else []
        if got is None and not inner_text:                             # `step "名前" python3 x.py`・`trap 'sh x.sh' EXIT`
            for w in ws[1:] if code is None else ():
                if IS_RUNNER.match(w) or w == "source":
                    break
                if " " in re.sub(r"\$\(.*\)", "", w):
                    shell(w, out, at, True)
            todo = [x for x in later(ws, scripts_of) if x]
        elif got and got[0] == "道具" and not inner_text:                # 道具に、回すコマンドを渡す形（`./lock.sh python3 x.py`）
            rest = ws[ws.index(got[1]) + 1:]
            todo += [x for x in (target(rest[i:]) for i, w in enumerate(rest) if IS_RUNNER.match(w)) if x and x[0] == "道具" and is_script(x[1])]
        if code is not None:
            shell(code, out, at)
        for kind, what in todo:
            if kind == "部品":
                out.loads.append((what, 0, ()))
                out.calls.append((what.replace(".", "/") + ".py", at))
            elif kind == "道具":
                out.calls.append((what, at))
            else:
                hits = scripts_of(what)
                out.calls += [(w, at) for w in hits]
                if not hits and what != (ws or [""])[0]:
                    out.dark.append(f"{' '.join(ws)[:60]}")


# ---- Python ----

def texts_in(node, env, deep=0):
    """式の中の字。場所の組み立て（`HERE / 'a' / 'b.py'`・`os.path.join`）は / でつなぐ。変数は、入れた値まで戻る。"""
    if isinstance(node, ast.Constant):
        return [node.value] if isinstance(node.value, str) else []
    if isinstance(node, ast.Name):
        if deep >= 4:
            return []
        kept = env.setdefault("", {})                                  # 同じ変数を何度もたどると、大きな道具で終わらない
        if (node.id, deep) not in kept:
            kept[node.id, deep] = list(dict.fromkeys(t for v in env.get(node.id, ()) for t in texts_in(v, env, deep + 1)))
        return kept[node.id, deep]
    if isinstance(node, ast.JoinedStr):
        return ["".join(v.value if isinstance(v, ast.Constant) else "{}" for v in node.values)]
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Div, ast.Add)):
        left, right = texts_in(node.left, env, deep), texts_in(node.right, env, deep)
        join = "/" if isinstance(node.op, ast.Div) else ""
        return [a.rstrip("/") + join + b if join else a + b for a in left or ["{}"] for b in right or ["{}"]][:50]
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        return [t for x in node.elts for t in texts_in(x, env, deep)]
    if isinstance(node, ast.Dict):
        return [t for x in [*node.keys, *node.values] if x is not None for t in texts_in(x, env, deep)]
    if isinstance(node, ast.Starred):
        return texts_in(node.value, env, deep)
    if isinstance(node, ast.Call):
        got = [texts_in(a, env, deep) for a in node.args]
        if isinstance(node.func, ast.Attribute) and node.func.attr in ("join", "joinpath"):
            return ["/".join(x[-1] for x in got if x)] if any(got) else []
        own = texts_in(node.func.value, env, deep) if isinstance(node.func, ast.Attribute) else []
        return [t for x in got for t in x] + own
    if isinstance(node, (ast.Attribute, ast.Subscript)):
        return texts_in(node.value, env, deep)
    if isinstance(node, ast.IfExp):
        return texts_in(node.body, env, deep) + texts_in(node.orelse, env, deep)
    return []


def is_runner(node, env):
    if isinstance(node, ast.Attribute) and node.attr == "executable":
        return True
    if isinstance(node, ast.Name) and any(is_runner(v, {}) for v in env.get(node.id, ())):
        return True
    return any(IS_RUNNER.match(t) for t in texts_in(node, env))


def python(text, out):
    tree, env = ast.parse(text), {}
    for n in ast.walk(tree):
        pairs = [(t, n.value) for t in n.targets] if isinstance(n, ast.Assign) else [(n.target, n.value)] if isinstance(n, ast.AnnAssign) and n.value else \
            [(n.target, n.iter)] if isinstance(n, (ast.For, ast.comprehension)) else []
        for t, v in pairs:
            for name in ast.walk(t):
                if isinstance(name, ast.Name):
                    env.setdefault(name.id, []).append(v)

    def listed(node, inside):
        """回すコマンドの並び。inside は、回す関数にそのまま渡しているか。"""
        elts = node.elts
        if not elts or id(node) in safe or any(GUARD in t for x in elts for t in texts_in(x, env)) and any("--run" in texts_in(x, env) for x in elts):
            if id(node) not in safe and any(isinstance(x, ast.Starred) for x in elts) and not all(map(any, zip(*(gives(x, True) for x in elts)))):
                rest = ast.copy_location(ast.List(elts=[x for x in elts if not isinstance(x, ast.Starred)], ctx=ast.Load()), node)
                listed(rest, inside)                                   # `[*G, …]` の G が空になりうる。G の無い形でも読む
            return
        i = 0
        if is_runner(elts[0], env):
            i = 1
            while i < len(elts):
                got = texts_in(elts[i], env)
                if got == ["-m"]:
                    for m in texts_in(elts[i + 1], env) if i + 1 < len(elts) else ():
                        out.loads.append((m, 0, ()))
                        out.calls.append((m.replace(".", "/") + ".py", node.lineno))
                    return
                if got and reads_only((texts_in(elts[0], env) or [""])[0], got[0]):
                    return
                if got and is_code((texts_in(elts[0], env) or [""])[0], got[0]):
                    if re.search(r"sh$", (texts_in(elts[0], env) or [""])[0]) and i + 1 < len(elts):
                        for t in texts_in(elts[i + 1], env):
                            shell(t, out, node.lineno)
                    return
                if got and got[0].startswith("-"):
                    i += 2 if got[0] in VALUED else 1
                    continue
                break
            if i >= len(elts):
                return
        elif not inside:
            return
        hits = [t for t in texts_in(elts[i], env) if is_script(t)]
        out.calls += [(t, node.lineno) for t in hits]
        if i and not hits and not (isinstance(elts[i], ast.Name) and elts[i].id == "__file__"):
            out.dark.append(ast.unparse(node)[:60])

    # **`--run` を通す側の後ろに付けた並び**（`G + ['python3', 'x.py']`・`[…, '--', *C]`・`G + C`・#257）。名前で付けた並び C は、
    # 使う所が全部その形のときだけ除く。1か所でもほかで使えば、`--run` を通さずに回しているかもしれない
    def chain(n):
        return [*chain(n.left), *chain(n.right)] if isinstance(n, ast.BinOp) and isinstance(n.op, ast.Add) else [n]

    bound = {}                                                         # 変数に入れる値の全部。何が入るか分からない入れ方（引数・繰り返し・取り出し）は None
    plainly = {id(t): n.value for n in ast.walk(tree) if isinstance(n, (ast.Assign, ast.AnnAssign)) for t in (n.targets if isinstance(n, ast.Assign) else [n.target]) if isinstance(t, ast.Name)}
    plainly.update({id(n.target): "足す" for n in ast.walk(tree) if isinstance(n, ast.AugAssign) and isinstance(n.op, ast.Add)})
    for n in ast.walk(tree):
        if isinstance(n, ast.Name) and not isinstance(n.ctx, ast.Load):
            if plainly.get(id(n)) != "足す":
                bound.setdefault(n.id, []).append(plainly.get(id(n)))
        elif isinstance(n, ast.arg):
            bound.setdefault(n.arg, []).append(None)
        elif isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.attr in ("clear", "pop", "remove") or isinstance(n, ast.Subscript) and isinstance(n.value, ast.Name) and not isinstance(n.ctx, ast.Load):
            bound.setdefault(n.value.id, []).append(None)

    def gives(x, one, deep=0):
        """x が必ず持っている物 (道具の名前, --run)。どの道を通っても持つ物だけを言う。one は、x が並びの中の1語か（並びそのものなら、別のコマンド）。"""
        if isinstance(x, ast.IfExp):
            ways = [x.body, x.orelse]
        elif isinstance(x, ast.Name):
            ways = bound.get(x.id) or [None]
        elif isinstance(x, ast.Starred):
            return gives(x.value, False, deep) if one else (False, False)
        elif isinstance(x, (ast.List, ast.Tuple)):
            got = [] if one else [gives(e, True, deep) for e in x.elts]
            return any(a for a, _ in got), any(b for _, b in got)
        elif not one:
            got = [gives(e, False, deep) for e in chain(x)] if isinstance(x, ast.BinOp) and isinstance(x.op, ast.Add) else []
            return any(a for a, _ in got), any(b for _, b in got)
        else:
            got = texts_in(x, env)
            return any(GUARD in t for t in got), "--run" in got
        got = [gives(v, one, deep + 1) if v is not None and deep < 4 else (False, False) for v in ways]
        return all(a for a, _ in got), all(b for _, b in got)

    safe, behind = set(), set()
    for n in ast.walk(tree) if GUARD in text else ():                  # 道具の名前が無いファイルでは、見る物が無い
        joined = isinstance(n, ast.BinOp)
        parts = chain(n) if joined else n.elts if isinstance(n, (ast.List, ast.Tuple)) else []
        tool = run = False                                             # 手前に、道具の名前と --run があったか
        for x in parts:
            if tool and run:
                safe.add(id(n))
                if joined or isinstance(x, ast.Starred):               # 展開しないで並べた物は、別のコマンド
                    x = x.value if isinstance(x, ast.Starred) else x
                    (behind if isinstance(x, ast.Name) else safe).add(id(x))
                continue
            a, b = gives(x, not joined)
            tool, run = tool or a, run or b
    loads = {}
    for n in ast.walk(tree):
        if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load):
            loads.setdefault(n.id, []).append(id(n) in behind)
    safe |= {id(v) for name, used in loads.items() if all(used) for v in env.get(name, ()) if isinstance(v, (ast.List, ast.Tuple))}

    given = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            out.loads += [(a.name, 0, ()) for a in n.names]
        elif isinstance(n, ast.ImportFrom):
            out.loads.append((n.module or "", n.level, tuple(a.name for a in n.names)))
        elif isinstance(n, ast.Call):
            name = n.func.attr if isinstance(n.func, ast.Attribute) else n.func.id if isinstance(n.func, ast.Name) else ""
            if name in ("import_module", "__import__") and n.args:
                out.loads += [(t.lstrip("."), 0, ()) for t in texts_in(n.args[0], env)]
            if name in ("spec_from_file_location", "SourceFileLoader"):   # 場所で読み込む部品。別に回すのではない
                out.loads += [(t, "場所", ()) for x in n.args[1:] for t in texts_in(x, env) if is_script(t)]
                continue
            if not (name in SPAWNS or re.match(r"(?:exec|spawn)[lv]", name)):
                continue
            for a in [*n.args, *(k.value for k in n.keywords if k.arg == "args")]:
                if isinstance(a, (ast.List, ast.Tuple)):
                    given.add(id(a))
                    listed(a, True)
            if n.args and not isinstance(n.args[0], (ast.List, ast.Tuple)) and id(n.args[0]) not in safe:
                for t in texts_in(n.args[0], env) if isinstance(n.args[0], (ast.Constant, ast.JoinedStr, ast.BinOp)) else ():
                    if name == "run_path" or " " not in t.strip():
                        out.calls += [(t, n.lineno)] if is_script(t) else []
                    else:
                        shell(t, out, n.lineno)
                if name == "run_path" or re.match(r"(?:exec|spawn)[lv]", name):
                    out.calls += [(t, n.lineno) for x in n.args for t in texts_in(x, env) if is_script(t)]
    for n in ast.walk(tree):                                           # 変数や、自分で作った関数に渡すコマンドの並び
        if isinstance(n, (ast.List, ast.Tuple)) and id(n) not in given and isinstance(getattr(n, "ctx", None), ast.Load):
            listed(n, False)


# ---- JS ----

STRING = r"\"(?:\\.|[^\"\\\n])*\"|'(?:\\.|[^'\\\n])*'|`(?:\\.|[^`\\])*`"


def elements(text):
    """かっこの中を、いちばん外の「,」で分ける。閉じかっこで終わる。"""
    out, depth, cur = [], 0, ""
    for t in re.findall(STRING + r"|[\s\S]", text):
        if t in "([{" and len(t) == 1:
            depth += 1
        elif t in ")]}" and len(t) == 1:
            if not depth:
                break
            depth -= 1
        if t == "," and not depth:
            out.append(cur)
            cur = ""
        else:
            cur += t
    return [x.strip() for x in [*out, cur] if x.strip()]


def script(text, out):
    env = {}
    for name, value in re.findall(r"\b(?:const|let|var)\s+(\w+)\s*(?::[^=\n]+)?=\s*([^;\n]+)", text):
        env.setdefault(name, []).append(value)
    for name, value in re.findall(r"\bfor\s*\(\s*(?:const|let|var)\s+(\w+)\s+of\s+([^\n]+?)\)\s*[\n{\w]", text):
        env.setdefault(name, []).append(value)

    kept = {}

    def held(w, deep):
        """変数 w に入れた字。1文字の変数を使い回す圧縮した JS では、覚えておかないと終わらない。"""
        if (w, deep) not in kept:
            kept[w, deep] = list(dict.fromkeys(s for v in dict.fromkeys(env[w]) for s in strings(v, deep)))
        return kept[w, deep]

    def strings(x, deep=0):
        got = [re.sub(r"\$\{[^}]*\}", "{}", s[1:-1]) for s in re.findall(STRING, x)]
        if re.search(r"\b(?:join|resolve)\(", x) and len(got) > 1:
            got = ["/".join(got)]
        for w in dict.fromkeys(re.findall(r"[A-Za-z_$][\w$]*", re.sub(STRING, "", x))) if deep < 4 else ():
            got += held(w, deep + 1) if w in env else []
        return got

    def runs(x):
        return "execPath" in x or any(IS_RUNNER.match(s) for s in strings(x))

    def command(first, args, line, inside):
        """first に args を渡して回す。"""
        if any(GUARD in s for a in args for s in strings(a)) and any("--run" in strings(a) for a in args):
            return
        if not runs(first):
            if inside:
                out.calls += [(s, line) for s in strings(first) if is_script(s)]
            return
        i = 0
        while i < len(args):
            got = strings(args[i])
            if got and reads_only("node" if "execPath" in first else next(iter(strings(first)), ""), got[0]):
                return
            if got and is_code(next(iter(strings(first)), ""), got[0]):
                if got[0].endswith("c") and i + 1 < len(args) and any(re.search(r"sh$", s) for s in strings(first)):
                    for s in strings(args[i + 1]):
                        shell(s, out, line)
                return
            if got == ["-m"]:
                for s in strings(args[i + 1]) if i + 1 < len(args) else ():
                    out.loads.append((s, 0, ()))
                    out.calls.append((s.replace(".", "/") + ".py", line))
                return
            if got and got[0].startswith("-"):
                i += 2 if got[0] in VALUED else 1
                continue
            break
        if i >= len(args):
            return
        hits = [s for s in strings(args[i]) if is_script(s)]
        out.calls += [(s, line) for s in hits]
        if not hits and not re.search(r"import\.meta|__filename", args[i]):
            out.dark.append(f"{first}, {args[i]}"[:60])

    plain = re.sub(STRING, lambda q: re.sub(r"[^\n]", " ", q[0]), text)       # 引用符の中を空白にした文。位置は変わらない

    def certain(e):
        """並びの中の1つが、必ず持っている字。そのままの字と、1回だけ `const` で入れた変数だけ。並びそのもの（別のコマンド）と、条件で変わる物は数えない。"""
        if re.fullmatch(STRING, e):
            return [e[1:-1]]
        m = re.fullmatch(r"(?:\.\.\.)?([A-Za-z_$][\w$]*)", e)
        once = m and re.findall(rf"(?<![\w$])(const|let|var)\s+{re.escape(m[1])}(?![\w$])", plain)
        if once != ["const"] or len(env.get(m[1], ())) != 1 or re.search(r"\?|&&|\|\|", re.sub(STRING, "", env[m[1]][0])) or e.startswith("...") != env[m[1]][0].lstrip().startswith("["):
            return []
        return strings(e)

    def behind(at):
        """at の `[` から始まる並びが、変数に入れてあり、使う所が全部「`--run` を通す側の後ろの `...名前`」か（#257）。"""
        m = re.search(r"\b(?:const|let|var)\s+(\w+)\s*(?::[^=\n]+)?=\s*$", text[max(0, at - 200):at])
        if not m or re.search(r"\bexport\s+$", text[max(0, at - 200):at][:m.start()]):          # 外から読み込まれる物は、どこで使うか分からない
            return False
        used = [u.start() for u in re.finditer(rf"(?<![\w$]){m[1]}(?![\w$])", plain) if not at - 200 <= u.start() < at]
        for u in used:
            depth, i = 0, u
            while i > 0 and depth >= 0:
                i -= 1
                depth += {"]": 1, "[": -1}.get(plain[i], 0)
            if not plain[:u].endswith("...") or depth >= 0 or not guards([s for e in elements(text[i + 1:u - 3]) for s in certain(e)]):
                return False
        return bool(used)

    out.loads += [(w, None, ()) for w in re.findall(r"(?:\bfrom|\bimport|\brequire)\s*\(?\s*[\"'`]([.@~][^\"'`$]*/[^\"'`$]+)[\"'`]", text)]
    for m in re.finditer(r"([\w$]+)\s*\(", text):
        inside = bool(re.match(r"(?:spawn|exec|fork|execa)\w*$|\$$", m[1]))
        if not inside and not re.match(rf"\s*(?:{STRING}|[\w.$]+)\s*,\s*\[", text[m.end():m.end() + 200]):
            continue
        args = elements(text[m.end():m.end() + 2000])
        line = text.count("\n", 0, m.start()) + 1
        if not args or m[1] in ("if", "for", "while", "function", "catch", "switch", "log", "error", "warn", "join", "resolve"):
            continue
        if len(args) > 1 and args[1].startswith("[") and (inside or runs(args[0])):
            command(args[0], elements(args[1][1:]), line, inside)
        elif m[1] == "fork" or inside and len(args) > 1 and args[1].startswith("["):
            out.calls += [(s, line) for s in strings(args[0]) if is_script(s)]
        elif inside:
            for s in strings(args[0]):
                if " " in s.strip():
                    shell(s, out, line)
                elif is_script(s):
                    out.calls.append((s, line))
    for m in re.finditer(r"(?<![\w$)\]])\[", text):                    # ['python3', 'x.py'] という並び
        args = elements(text[m.end():m.end() + 1000])
        if len(args) > 1 and re.match(STRING + r"|process\.execPath", args[0]) and runs(args[0]) and not behind(m.start()):
            command(args[0], args[1:], text.count("\n", 0, m.start()) + 1, False)
    for m in re.finditer(r"(?<![\w$])\$`((?:\\.|[^`\\])*)`", text):    # zx の $`…`
        shell(re.sub(r"\$\{[^}]*\}", "{}", m[1]), out, text.count("\n", 0, m.start()) + 1)


# ---- まとめ ----

def read(name, text):
    """name の中身から、読み込む部品と呼ぶ道具を読む。"""
    out, base = Found(), Path(name).name
    code = strip_comments(name, text)
    if base == "package.json":
        try:
            rows = json.loads(text).get("scripts") or {}
        except (ValueError, AttributeError):
            rows = {}
        for key, cmd in rows.items() if isinstance(rows, dict) else ():
            at = re.search(r"\"" + re.escape(key) + r"\"\s*:", text)
            shell(str(cmd), out, text.count("\n", 0, at.start()) + 1 if at else 1)
    elif name.endswith((".yml", ".yaml")):
        shell(re.sub(r"(?m)^(\s*)(?:- )?(?:run|entrypoint|script):\s*[|>]?[-+]?", r"\1", re.sub(r"(?m)^(\s*)- (?!run:)", r"\1", code)), out)
    elif base == "Makefile":
        shell(re.sub(r"(?m)^\s*[@-]+", "", re.sub(r"\$\((\w+)\)", r"${\1}", code)), out)
    elif name.endswith(".py") or re.match(r"#!.*python", text):
        try:
            python(text, out)
        except (SyntaxError, ValueError, RecursionError):
            out.dark.append("Python として読めないファイル")
    elif name.endswith((".mjs", ".cjs", ".js", ".ts", ".tsx", ".jsx")) or re.match(r"#!.*(?:node|bun|deno)", text):
        script(code, out)
    elif name.endswith(".rb"):
        for m in re.finditer(r"(?:\b(?:system|exec|spawn)\b\s*\(?\s*[\"']|`|%x[({])([^\"'`)}]+)", code):
            shell(m[1], out, code.count("\n", 0, m.start()) + 1)
    else:
        shell(code, out)
    out.calls, out.dark = list(dict.fromkeys(out.calls)), list(dict.fromkeys(out.dark))
    return out


def up(t):
    """`../` をそろえる。変数の後ろの `$HERE/../tools/x.py` は、案件の中のどこかの tools/x.py。"""
    return re.sub(r"^(?:\.\./)+", "", posixpath.normpath(t)) if t else t


def same(token, path):
    """書いてある場所 token が、案件の中の path を指しうるか。フォルダまで書いてあって違えば、別の同じ名前の物。"""
    t = re.sub(r"^(?:\.{1,2}/)+", "", token.replace("\\", "/"))
    if re.search(r"[${]", t):                                          # 変数の後ろの、決まっている所だけを比べる
        tail = up(re.split(r"[}$]\w*\)?/?|\$\([^)]*\)/?|\)/", t)[-1].lstrip("/"))
        return bool(tail) and (path == tail or path.endswith("/" + tail) or "/" not in tail and Path(path).name == tail)
    t = up(t)
    return path == t or path.endswith("/" + t) or t.endswith("/" + path)


def loaded(name, text, loads, files):
    """読み込む部品のうち、案件の中にあるファイル。"""
    here, got = posixpath.dirname(name), set()
    anywhere = re.search(r"sys\.path|PYTHONPATH|addsitedir", text)

    def add(stem, far):
        """stem という部品（stem.py か、stem/__init__.py）。far は、ほかのフォルダからも探すか。"""
        for tail in (stem + ".py", stem + "/__init__.py"):
            near = [p for p in (posixpath.normpath(posixpath.join(here, tail)), posixpath.normpath(tail)) if p in files]
            hit = near[:1] or ([p for p in files if p.endswith("/" + tail)] if far else [])
            if hit:
                got.update(hit)
                return True
        return False

    for mod, level, names in loads:
        if level == "場所":
            got.update(p for p in files if same(mod, p))
            continue
        if level is None:                                              # JS
            stems = [posixpath.normpath(posixpath.join(here, mod))] if mod.startswith(".") else \
                [posixpath.splitext(p)[0] for p in files if re.search(r"(?:^|/)" + re.escape(re.sub(r"^[@~]/", "", mod)) + r"(?:/index)?\.\w+$", p)] if mod[:2] in ("@/", "~/") else []
            for s in stems:
                bases = [s, re.sub(r"\.[cm]?jsx?$", "", s)]
                got.update(p for b in bases for x in ("", *EXTS) for p in (b + x, f"{b}/index{x}") if p in files)
            continue
        path = mod.replace(".", "/")
        if level:
            base = posixpath.normpath(posixpath.join(here, *[".."] * (level - 1)))
            path = posixpath.relpath(posixpath.join(base, path), here or ".")
        far = bool(anywhere) and not level
        parts = path.split("/")
        for i in range(1, len(parts)):                                 # 親のフォルダの __init__.py も動く
            for p in (posixpath.join(here, *parts[:i], "__init__.py"), posixpath.join(*parts[:i], "__init__.py")):
                got.update({posixpath.normpath(p)} & files.keys())
        if path not in ("", "."):
            add(path, far)
        for n in names:
            add(posixpath.join(path, n) if path else n, far)
    return got - {name}
