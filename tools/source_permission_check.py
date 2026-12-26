#!/usr/bin/env python3
"""外のサイトから取る前に、取ってよいかの確認が台帳にあるかを見る（#243・2026-12-24 新設）。

## なぜ要るか

調査で、あるサイトのページを機械で読ませて一覧を集めた後に、そのサイトが robots.txt で
AI の巡回を禁じ、規約で AI 目的の収集を禁じていると分かった。**確かめる前に道具を作って
回せたことが原因**なので、確認の記録が無い情報源には、取得の段を回さない。

## 使い方

    python3 tools/source_permission_check.py                         台帳と取得の道具を照らす
    python3 tools/source_permission_check.py --run <道具の名前> -- <コマンド>
                                                                     確認が済んでいるときだけ回す

`design/sources.json`:

    {"sources": [{
       "id": "example",
       "host": "www.example.com",           1つの情報源に1つ（robots.txt はホストごとにある）
       "paths": ["/docs/"],                 取りに行く場所の先頭。**道具がこの外へ行くと落とす**
       "userAgent": "ClaudeBot",            取りに行くときに名乗る名前
       "robots": {"checkedAt": "2026-12-24", "status": 200, "file": "design/sources/example.robots.txt"},
       "terms":  {"checkedAt": "2026-12-24", "url": "https://www.example.com/terms",
                  "result": "allowed", "quote": "規約の該当する文"},
       "answers": [{"date": "2026-12-24", "go": true, "quote": "本人の答えの原文"}]
     }],
     "fetchers": [{"name": "docs", "script": "tools/fetch_docs.py", "sources": ["example"]}],
     "notSources": [{"host": "api.example.com", "why": "契約している公式の API"},
                    {"script": "design/checks/*", "why": "手元で組み立てた画面を開く計測"}]}

- `robots.status` は、取りに行ったときの番号。200 なら本文を `file` に保存する（**判定は
  この道具が本文から行う**）。404・410 は「robots.txt が無い」。ほかの番号は確認になりません
- `terms.result` は `allowed`（よい）・`forbidden`（禁じている）・`none`（決まりが書かれていない）。
  規約の頁が無いときは `url` のかわりに `why`
- `notSources` の `script` は、行き先の読めない道具を外すだけです。**台帳に無いサイトの名前が
  書いてあれば、外していても落とします**。自分にはアドレスが無く、読み込む部品にだけある道具
  （リンクを表示するだけの画面など）も外せます。部品に書いてあるサイトの名前は毎回出します
- **禁じられているときは、そのつど本人に聞く**（2026-12-23 ユーザー確定「そのつど本人に聞く」）。
  本人が行くと答えたら `answers` に日付と原文を書く。**効くのはその日だけ**

## 行き先の照らし方

道具のコードと、その道具が**読み込む部品・実際に呼ぶ道具**（`_calls.py`）に書かれた `https://…` を、**点検でも `--run` でも**台帳と照らします。
名前が書いてあるだけの道具（案内の文・ファイルの一覧）と、`--run` を通して呼ぶ道具の行き先は足しません。

呼ぶ道具は、その道具か部品が通信するときだけ足します。台帳に載っている道具を呼ぶ入口は、点検ではその道具の側で照らします
（`--run` を通さない呼び出しは、別の違反として出ます）。

- 書いてある情報源（`sources`）に無いサイトなら、点検は 1、`--run` は回さずに 2
- 台帳の `paths` の外なら、同じ。`/robots.txt` と、台帳に書いた規約の頁だけは別
- **照らしたアドレスは、道具ごとに毎回出します。**行き先を外から受け取る書き方（引数・環境変数・ファイル・標準入力・`urljoin`）があれば、
  正しいアドレスが書いてあっても「**照らしていません**」と名前を出します。終了コードは変えないので、出ている名前は人が読んでください
- 場所までは読めないとき、コードに `paths` の外の字（`/private/`）があり、**そこを robots.txt が禁じていれば、`--run` は回しません**
- `--run` は、**実際に回る道具が台帳の道具でなければ回しません**（`python3 別の道具.py 台帳の道具.py`・`sh -c '…'`）。
  コマンドの引数も照らし、照らせない引数は名前を出します

## 終了コード

- 0: 全部の取得の道具が台帳に載り、確認も済んでいる（禁じられている情報源は名前を出す）。
  取得の道具が1本も無いときも 0（見た本数を出す）
- 1: 台帳と道具が食い違う（台帳に無いサイト・`paths` の外・無い道具・`--run` を通らない呼び出し）
- 2: 確かめられなかった（台帳が無い・確認が無い・行き先の読めない道具がある）。
  `--run` では、**確認が無いか、禁じられていて今日の答えが無いので、回さなかった**
- `--run` で回したときは、そのコマンドの終了コードをそのまま返す

## この検査が捕まえないもの

- **道具を使わない読み方**（ブラウザで開いて読む・検索の結果を読む）と、`--run` を通さず手で回した分。
  決まりの本体は DESIGN.md の「外のサイトから取る前に」です
- 文字をつないで作った行き先・設定や引数から受け取る行き先（**どこかで受け取っていることだけ**を、道具の名前と書き方で出します）
- 取りに行った先からの転送・ページの中のリンクをたどる分・手元のネットワークの IP アドレス
- 名乗りに書いた自分のサイト（`(+https://…)`）と、説明の文の中のアドレスは、行き先に数えません
- 全部を変数で組んだ呼び出し・`npm run` の先・自分で作った関数に道具の名前を渡す形（`run('python3', 'x.py')`）・`shlex.split('python3 x.py')`・
  `f'{sys.executable} x.py'` など（一覧は `_calls.py` の冒頭）
- 逆に、`--run` までを配列に入れて `"${RUN[@]}"` で使う正しい呼び出しは「`--run` を通さずに」と出ます。`--run` は呼び出しの行に直接書いてください
- 知らない名前の AI だけを禁じるサイト（禁止に数えず、「ほかの名前に禁じている」と名前を出します）
- 規約の読み違い・台帳の答えが本当に本人のものか（`quote` を人が読みます）
- アプリの中の通信（Dart・Swift・Kotlin など）
"""
import argparse
import datetime
import fnmatch
import json
import posixpath
import re
import subprocess
import sys
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _utf8  # noqa: E402,F401
import _calls  # noqa: E402
from _submodules import is_inside, submodule_paths  # noqa: E402

LEDGER = "design/sources.json"
SCRIPTS = {".py", ".sh", ".mjs", ".cjs", ".js", ".ts", ".tsx", ".jsx", ".rb"}
# 通信する書き方。広めに取る（当たりすぎは notSources に理由を書いて外せる）
FETCH = re.compile(
    r"urllib\.request|urlopen\(|http\.client|\brequests\.(?:get|post|head|Session|request)|\bhttpx\b"
    r"|\baiohttp\b|\.goto\(|\bfetch\(|\baxios\b|\bgot\(|https?\.(?:get|request)\(|Net::HTTP|open-uri"
    r"|^\s*(?:from|import)\s+(?:requests|httpx|aiohttp|urllib3)\b|from\s+urllib\s+import\s.*\brequest\b"
    r"|(?:^|[\s'\"(;|&])(?:curl|wget|yt-dlp|youtube-dl)(?=[\s'\"])|\bgit['\",\s]+clone\b|\bselenium\b|\.read_html\(", re.M)
#: アドレス。`https:` を別につなぐ形（`"//www.…"`）と IP アドレスも読む。`(+https://…)` は、名乗りに書いた自分のサイト
ADDRESS = re.compile(r"(?<!\(\+)(?:https?:|(?<=[\"'`]))//((?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,}|\d{1,3}(?:\.\d{1,3}){3})(?![\w.-]*@)(?::\d+)?([^\s\"'`<>\\]*)", re.I)
#: アドレスの中の、回すときに決まる部分
FILLED_LATER = re.compile(r"[{$*]|%[sd(]")
#: 行き先を外から受け取る書き方
GIVEN = (("引数", re.compile(r"\bsys\.argv\b|\bargparse\b|\bclick\b|\bprocess\.argv\b|\bparseArgs\b|\$[1@*]|\$\{[1@*]|\bgetopts\b|\bARGV\b")),
         ("環境変数", re.compile(r"\bprocess\.env\b|\bos\.(?:environ|getenv)\b|\bENV\[")),
         ("ファイル", re.compile(r"\bopen\(|\.read_text\(|\breadFile(?:Sync)?\(|\bjson\.load\(|\bread_csv\(|\brequire\([^)]*\.json|\bjq\b|\$\((?:cat\b|<)|\bcat\s|\bread\s+(?:-r\s+)?\w+|(?:curl|wget)[^\n]*\s(?:-K|-i|--config|--input-file)\b")),
         ("標準入力", re.compile(r"\bsys\.stdin\b|\binput\(|\bprocess\.stdin\b|\bxargs\b")),
         ("urljoin など、つないで作る形", re.compile(r"\burljoin\(|\bnew URL\([^()]*,")))
OLD_DAYS = 180
HERE = re.compile(r"\blocalhost\b|\b127\.0\.0\.1\b|\[::1\]")
LOCAL = re.compile(r"(?:^|\.)(?:localhost|local|test|invalid|example)$|^(?:0|10|127|192\.168|172\.(?:1[6-9]|2\d|3[01])|169\.254)\.[\d.]+$")
#: `https://` の無い行き先と読む引数（`www.example.com/x`）
SITE = re.compile(r"(?:[\w-]+\.)+(?:com|net|org|jp|io|dev|app|co|ai|gov|edu|info|biz|me|tv|uk|us|eu|de|fr|cn|kr|tw)(?::\d+)?(?:/\S*)?$", re.I)
NAMESPACES = re.compile(r"https?://www\.w3\.org/(?:19|20)\d\d/[A-Za-z0-9/#._-]*")
# 名乗る名前のほかに必ず見る名前。**どれかが禁じられていれば「AI の収集を禁じている」と読む**
AI_AGENTS = ("ClaudeBot", "Claude-User", "Claude-SearchBot", "Claude-Web", "anthropic-ai",
             "GPTBot", "ChatGPT-User", "OAI-SearchBot", "Google-Extended", "Google-CloudVertexBot", "CCBot",
             "PerplexityBot", "Perplexity-User", "Applebot-Extended", "Bytespider", "meta-externalagent",
             "meta-externalfetcher", "Amazonbot", "cohere-ai", "MistralAI-User", "DuckAssistBot", "Diffbot", "AI2Bot")


# ---- robots.txt（RFC 9309。標準の robotparser は * と $ と「長いほうが勝つ」を読まない）----

def plain(name):
    """名乗りから版などを落とした名前。`ClaudeBot/1.0` と書いて禁じるサイトも、ClaudeBot への禁止と読む。"""
    return re.split(r"[/\s;(]", name.strip().lower())[0]


def parse_robots(text):
    """{名前の小文字: [(許すか, 規則)]} を返す。"""
    groups, names, in_rules = {}, [], False
    for raw in text.lstrip("\ufeff").splitlines():
        line = raw.split("#", 1)[0].strip()
        if ":" not in line:
            continue
        key, value = (x.strip() for x in line.split(":", 1))
        key = key.lower()
        if key == "user-agent":
            if in_rules:
                names, in_rules = [], False
            for n in filter(None, map(plain, value.split(","))):
                names.append(n)
                groups.setdefault(n, [])
        elif key in ("allow", "disallow"):
            in_rules = True
            if value:
                for n in names:
                    groups[n].append((key == "allow", value))
    return groups


def rules_for(groups, agent):
    """その名前に当たる規則。名前の組が無ければ `*` の組。"""
    a = plain(agent)
    return groups[a] if a in groups else groups.get("*", [])


def allowed(rules, path):
    best = (-1, True)
    for ok, rule in rules:
        end = rule.endswith("$")
        body = "".join(".*" if c == "*" else re.escape(c) for c in (rule[:-1] if end else rule))
        if re.match(body + ("$" if end else ""), path):
            best = max(best, (len(rule), ok))
    return best[1]


def forbids(src, root, path):
    """robots.txt の写しが、path を禁じている名前（名乗る名前・`*`・AI の名前）。`paths` にもう当たっている禁止は除く。"""
    robots = src.get("robots") if isinstance(src.get("robots"), dict) else {}
    f = root / str(robots.get("file") or "")
    if robots.get("status") != 200 or not f.is_file():
        return []
    groups = parse_robots(f.read_text(encoding="utf-8", errors="replace"))
    mine = [str(p) for p in src.get("paths") or []] if isinstance(src.get("paths"), list) else []
    return [w for w in dict.fromkeys([str(src.get("userAgent") or "*"), "*", *AI_AGENTS]) if (w == src.get("userAgent") or plain(w) in groups)
            and not allowed(rules_for(groups, w), path) and all(allowed(rules_for(groups, w), p) for p in mine)]


def blocks_below(rules, path):
    """取りに行く場所の**下**にある禁止。場所そのものは許されていても、下の一部が禁じられている形。"""
    return [r for ok, r in rules if not ok and r.startswith(path) and r != path]


# ---- 情報源の確認 ----

def day(value):
    try:
        return datetime.date.fromisoformat(str(value))
    except ValueError:
        return None


def judge(src, root, today):
    """（確認が無い理由, 禁じている理由, 知らせ）を返す。"""
    unsure, forbidden, notes = [], [], []
    paths, agent = src.get("paths"), src.get("userAgent")
    if not isinstance(paths, list) or not paths or not all(isinstance(p, str) and p[:1] == "/" for p in paths):
        unsure.append("paths（取りに行く場所。/ で始まる）がありません")
        paths = []
    if not agent:
        unsure.append("userAgent（名乗る名前）がありません")
    for key, label in (("robots", "robots.txt"), ("terms", "利用規約")):
        rec = src.get(key)
        d = day(rec.get("checkedAt")) if isinstance(rec, dict) else None
        if d is None or d > today:
            unsure.append(f"{label} を確かめた記録（checkedAt）がありません")
        elif (today - d).days > OLD_DAYS:
            notes.append(f"{label} を確かめたのは {(today - d).days} 日前です（{d}）。変わっていないかを見てください")
    robots = src.get("robots") if isinstance(src.get("robots"), dict) else {}
    if robots.get("status") == 200:
        f = root / str(robots.get("file") or "")
        text = f.read_text(encoding="utf-8", errors="replace") if f.is_file() else None
        groups = parse_robots(text) if text is not None else {}
        if text is None:
            unsure.append("robots.txt の写し（file）がありません")
        elif not groups:
            unsure.append(f"robots.txt の写しに規則が1つもありません（別の頁を保存した形）: {robots['file']}")
        else:
            # 自分の組が無い名前は `*` と同じ答えなので、`*` で1回だけ言う。同じ答えの名前は1行にまとめる
            me = str(agent or "*")
            ours = [w for w in dict.fromkeys([me, "*", *AI_AGENTS]) if w == me or plain(w) in groups]
            if plain(me) not in groups and "*" in ours and me != "*":
                ours.remove("*")
            others = [g for g in groups if g != "*" and g not in {plain(w) for w in ours}]
            stops, parts, rest = {}, {}, []
            for who in [*ours, *others]:
                rules = rules_for(groups, who)
                stop = tuple(str(p) for p in paths if not allowed(rules, str(p)))
                part = tuple(sorted({b for p in paths for b in blocks_below(rules, str(p))}))
                if who in others:
                    rest += [who] if stop else []
                elif stop:
                    stops.setdefault(stop, []).append(who)
                elif part:
                    parts.setdefault(part, []).append(who)
            forbidden += [f"robots.txt が {'・'.join(w)} に禁じています: {', '.join(s)}" for s, w in stops.items()]
            notes += [f"取りに行く場所の下に、{'・'.join(w)} に禁じている所があります: {', '.join(p[:5])}"
                      + (f" ほか {len(p) - 5}" if len(p) > 5 else "") for p, w in parts.items()]
            if rest:
                notes.append(f"robots.txt は、ほかの名前にも禁じています（AI の名前かどうかは見分けていません）: {', '.join(rest)}")
            signal = [x for x in text.lower().splitlines() if x.strip().startswith("content-signal")]
            if any(re.search(r"ai-input\s*=\s*no", x) for x in signal):
                forbidden.append("robots.txt の Content-Signal が、AI への入力を禁じています")
            elif any(re.search(r"ai-train\s*=\s*no", x) for x in signal):
                notes.append("robots.txt の Content-Signal が、AI の学習を禁じています")
    elif robots and robots.get("status") not in (404, 410):
        unsure.append(f"robots.txt の結果が確認になりません（status: {robots.get('status')}）")
    terms = src.get("terms") if isinstance(src.get("terms"), dict) else {}
    if terms:
        if not (terms.get("url") or terms.get("why")):
            unsure.append("利用規約の url（頁が無いときは why）がありません")
        if terms.get("result") == "forbidden":
            forbidden.append(f"利用規約が禁じています: {terms.get('quote') or '（該当する文の記録なし）'}")
        elif terms.get("result") == "allowed" and not terms.get("quote"):
            unsure.append("利用規約を allowed とした根拠の文（quote）がありません")
        elif terms.get("result") not in ("allowed", "none"):
            unsure.append(f"利用規約の result が読めません: {terms.get('result')}")
    return unsure, forbidden, notes


def answer_today(src, today):
    """今日の本人の答え。無ければ None。同じ日に2つあれば後のほう。"""
    got = [a for a in src.get("answers") or []
           if isinstance(a, dict) and day(a.get("date")) == today and str(a.get("quote") or "").strip()]
    return got[-1] if got else None


# ---- 道具を探す ----

def tracked(root):
    """git が見ているファイルと、まだ add していないファイル（無視する物は除く）。"""
    r = subprocess.run(["git", "ls-files", "-z", "-co", "--exclude-standard"], cwd=str(root),
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        return None
    subs, _ = submodule_paths(root)
    return sorted({f for f in r.stdout.split("\0") if f and not is_inside(Path(f), subs)
                   and "node_modules/" not in f and (Path(root) / f).is_file()})


def hosts_in(code):
    return {h.lower() for h, _ in ADDRESS.findall(NAMESPACES.sub("", code)) if not LOCAL.search(h)}


def is_script(root, f):
    """道具か。拡張子が無くても、1行目に回し方（#!）があれば道具。"""
    if Path(f).suffix:
        return Path(f).suffix.lower() in SCRIPTS
    with open(root / f, "rb") as h:
        return h.read(2) == b"#!"


class Code:
    """案件の中の道具と、その道具が読み込む部品・実際に呼ぶ道具。"""

    def __init__(self, root, files):
        self.root, self.text, self.code, self.hosts, self._found, self._uses, self._talks = root, {}, {}, {}, {}, {}, {}
        for f in files:
            if is_script(root, f):
                self.add(f, (root / f).read_text(encoding="utf-8", errors="replace"))

    def add(self, f, text):
        self.text[f] = text
        self.code[f] = _calls.strip_comments(f, text)
        self.hosts[f] = hosts_in(self.code[f])

    def found(self, f):
        if f not in self._found:
            self._found[f] = _calls.read(f, self.text[f])
        return self._found[f]

    def uses(self, f):
        """f が（読み込む部品, `--run` を通さずに呼ぶ道具）。"""
        if f not in self._uses:
            got = self.found(f)
            self._uses[f] = (_calls.loaded(f, self.code[f], got.loads, self.text) - {f}, {g for w, _ in got.calls for g in self.text if _calls.same(w, g)} - {f})
        return self._uses[f]

    def walk(self, f, calls=True, apart=()):
        seen, todo = [], [f]
        while todo:
            g = todo.pop()
            if g in seen or g not in self.text or Path(g).name == Path(__file__).name:
                continue
            seen.append(g)
            loads, run = self.uses(g)
            # 別に回る道具は、その道具か、その先のどこかが通信するときだけ。読み込む部品は、行き先の一覧だけの物も数える
            todo += sorted(loads | {x for x in run if x not in apart and self.talks(x)}) if calls else sorted(loads | run)
        return seen

    def talks(self, f):
        if f not in self._talks:
            self._talks[f] = any(FETCH.search(self.code[g]) for g in self.walk(f, calls=False))
        return self._talks[f]

    def reach(self, f, apart=()):
        """f と、f から届く道具。apart は、別に照らすので足さない道具（台帳に載っている物）。"""
        return self.walk(f, apart=apart)


def given(code):
    """行き先を外から受け取っているかもしれない書き方。"""
    return [name for name, rx in GIVEN if rx.search(code)]


def find_fetchers(code, apart=()):
    """{道具: 行き先のホスト}・手元のサーバーだけへ行く道具を返す。"""
    out, near = {}, []
    for f in code.text:
        text = code.code[f]
        if FETCH.search(text):
            hosts = {h for g in code.reach(f, apart) for h in code.hosts[g]}
            if not hosts and HERE.search(text):
                near.append(f + ("（行き先を外からも受け取る）" if given(text) else ""))
            else:
                out[f] = hosts
    return out, near


def astray(texts, sources, skip, root, dark=()):
    """（台帳から外れた行き先, 照らせなかった行き先, 照らしたアドレス, 回してはいけない訳）。texts は {名前: 説明の文を落とした中身}。"""
    bad, dim, seen, stop = [], [], [], []
    terms = {(u.netloc.lower(), u.path) for s in sources if isinstance(s.get("terms"), dict) for u in (urllib.parse.urlsplit(str(s["terms"].get("url") or "")),)}
    every = [urllib.parse.unquote(str(p)) for s in sources for p in (s.get("paths") if isinstance(s.get("paths"), list) else [])]

    def outside(code):
        """paths の外の字。robots.txt が禁じている所は、回さない訳にも足す。"""
        away = [w for w in dict.fromkeys(re.findall(r"[\"'`](/[^\s\"'`/][^\s\"'`]*)", code)) if every and not any(w.startswith(p) or p.startswith(w) for p in every)]
        no = {w: names for w in away for names in ([n for s in sources for n in forbids(s, root, w)],) if names}
        return away, no

    for name, text in texts.items():
        code, open_ = NAMESPACES.sub("", text), []
        for host, rest in dict.fromkeys(ADDRESS.findall(code)):
            host = host.lower()
            if LOCAL.search(host) or host in skip:
                continue
            cut = FILLED_LATER.search(rest)
            path = urllib.parse.unquote(re.split(r"[?#]", rest[:cut.start()] if cut else rest)[0].rstrip(").,;]"))
            if (host, path) in terms:
                continue
            seen.append(f"https://{host}{path}")
            mine = [s for s in sources if s["host"].lower() == host]
            if not mine:
                bad.append(f"{name} が、書いてある情報源に無いサイトへ行きます: {host}")
                continue
            if "/.." in path:
                path = posixpath.normpath(path)
            allow = [urllib.parse.unquote(str(p)) for s in mine for p in (s.get("paths") if isinstance(s.get("paths"), list) else [])]
            if not allow or path == "/robots.txt" or any(path.startswith(p) for p in allow):
                continue
            if any(p.startswith(path) for p in allow):   # `BASE = "https://…"` の後に足す形。どこへ行くかは読めない
                open_.append(f"https://{host}{path} の先（paths は {', '.join(allow)}）")
            else:
                bad.append(f"{name} が、{host} の paths（{', '.join(allow)}）の外へ行きます: {path}")
        how = given(code) if FETCH.search(code) or name == next(iter(texts)) else []
        why = open_ + ([f"行き先のうち、{'・'.join(how)}から受け取る分"] if how else [])
        if why:
            away, no = outside(code)
            dim.append(f"{name} の " + "、".join(why) + (f"。コードに paths の外の字があります: {', '.join(away[:5])}" if away else "")
                       + "".join(f"。**{w} は、robots.txt が {'・'.join(dict.fromkeys(n))} に禁じています**" for w, n in list(no.items())[:5]))
            stop += [f"{name} に、robots.txt が禁じている場所の字があり、そこへ行かないことを確かめられません: {w}" for w in no]
    if not seen:
        dim.append(f"{next(iter(texts))} の行き先（アドレスがコードに書いてありません）")
    dim += [f"{next(iter(texts))} が呼ぶ道具（名前が決まりません）: {x}" for x in dark]
    return [list(dict.fromkeys(x)) for x in (bad, dim, seen, stop)]


def only_terms(code, f, terms):
    """規約の頁のサイトのうち、コードに規約の頁そのものしか書いていないか。"""
    u = urllib.parse.urlsplit(str(terms.get("url") or ""))
    at = {urllib.parse.unquote(re.split(r"[?#]", rest)[0].rstrip(").,;]")) for g in code.reach(f) for h, rest in ADDRESS.findall(code.code[g]) if h.lower() == u.netloc.lower()}
    return at == {u.path}


def look(code, f, sources, skip):
    """f から届く道具を、まとめて照らす。"""
    near = code.reach(f)
    return astray({g: code.code[g] for g in near} or {f: ""}, sources, skip, code.root, [x for g in near for x in code.found(g).dark])


def tell(name, seen):
    if seen:
        print(f"照らした行き先（{name}）: {', '.join(seen[:8])}" + (f" ほか {len(seen) - 8} 件" if len(seen) > 8 else ""))


def direct_calls(root, files, scripts, code):
    """検査の入口・CI・package.json・ほかの道具で、`--run` を通さずに取得の道具を呼ぶ行。"""
    out = []
    for f in files:
        p = Path(f)
        if f in code.text:
            calls = code.found(f).calls
        elif p.name in ("package.json", "Makefile") or f.startswith((".github/workflows/", ".githooks/")):
            calls = _calls.read(f, (root / f).read_text(encoding="utf-8", errors="replace")).calls
        else:
            continue
        out += [f"{f}:{line} が {s} を --run を通さずに呼んでいます" for w, line in calls for s in scripts if f != s and _calls.same(w, s)]
    return list(dict.fromkeys(out))


def what_runs(root, command, script):
    """（回る物が台帳の道具か, その後ろの引数）。"""
    here = (root / script).resolve()
    for i, w in enumerate(command):
        got = _calls.target(command[:i + 1])
        if got is None:
            continue
        path = got[1].replace(".", "/") + ".py" if got[0] == "部品" else got[1]
        # 途中までで道具に見えても、`python3 -X dev x.py` のように後ろで変わらないかを、全体でも確かめる
        return got == _calls.target(command) and got[0] != "変数" and (root / path).resolve() == here, command[i + 1:]
    return False, []


def arguments(rest, sources, skip, root):
    """コマンドの引数。（台帳から外れた行き先, 照らせなかった引数, 照らしたアドレス, 回してはいけない訳）。"""
    values = [v for w in rest for v in ([w.split("=", 1)[1]] if re.match(r"--?[\w-]+=", w) else [w])]
    full = [v if "//" in v else "https://" + v if SITE.match(v) and not (root / v).exists() else "" for v in values]
    bad, _, seen, _ = astray({"コマンド": " ".join(f'"{x}"' for x in full if x)}, sources, skip, root)
    stop = [f"コマンドの引数 {v} は、robots.txt が {'・'.join(n)} に禁じています" for v in values if v.startswith("/")
            for n in ([a for s in sources for a in forbids(s, root, v)],) if n]
    dim = [v for v, x in zip(values, full) if not x and not (v.startswith("-") and len(v) > 1)]
    return bad, [f"コマンドの引数 {' '.join(dim)}"] if dim else [], seen, stop


# ---- 動き ----

def load(root):
    """（台帳, 書き方の間違い）。台帳が無ければ (None, [])。"""
    path = root / LEDGER
    if not path.is_file():
        return None, []
    try:
        led = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return None, [f"{LEDGER} を読めません（{type(e).__name__}）"]
    wrong = []
    if not isinstance(led, dict):
        return None, [f"{LEDGER} の形が違います"]
    for key, need in (("sources", ("id", "host")), ("fetchers", ("name", "script", "sources")),
                      ("notSources", ("why",))):
        rows = led.setdefault(key, [])
        if not isinstance(rows, list):
            return None, [f"{key} が一覧ではありません"]
        for n, row in enumerate(rows, 1):
            if not isinstance(row, dict) or not all(row.get(k) for k in need):
                wrong.append(f"{key} の {n} 番目に {'・'.join(need)} のどれかがありません")
    wrong += [f"notSources の {n} 番目に、host か script のどちらか1つがありません"
              for n, row in enumerate(led["notSources"], 1)
              if isinstance(row, dict) and bool(row.get("host")) == bool(row.get("script"))]
    for key, field in (("sources", "id"), ("fetchers", "name")):
        ids = [r.get(field) for r in led[key] if isinstance(r, dict)]
        wrong += [f"{key} に同じ {field} が2つあります: {i}" for i in sorted({str(i) for i in ids if ids.count(i) > 1})]
    return (None, wrong) if wrong else (led, [])


def check(root, today):
    root = Path(root)
    files = tracked(root)
    if files is None:
        print("確かめていません: git の一覧を読めません（リポジトリの中で回してください）")
        return 2
    led, wrong = load(root)
    if wrong:
        for w in wrong:
            print(f"確かめていません: {w}")
        return 2
    code = Code(root, files)
    # 台帳の道具を呼ぶだけの入口には、呼んだ先の行き先を足さない（その道具は自分の項で照らし、--run を通さない呼び出しは別に止める）
    listed = {f["script"] for f in led["fetchers"]} if led else set()
    (found, near), seen = find_fetchers(code, listed), len(code.text)
    if near:
        print(f"手元のサーバーだけを開く道具 {len(near)} 本: {', '.join(near[:10])}"
              + (f" ほか {len(near) - 10} 本" if len(near) > 10 else ""))
    if led is None:
        if found:
            print(f"確かめていません: 通信する道具が {len(found)} 本ありますが、{LEDGER} がありません")
            for f, h in found.items():
                print(f"    {f} → {', '.join(sorted(h)) or '行き先が読めない'}")
            print("情報源ごとに robots.txt と利用規約を確かめて、台帳に書いてください（書き方はこの道具の説明）")
            return 2
        print(f"通信する道具はありません（スクリプト {seen} 本を見ました・台帳なし）")
        return 0
    bad, unsure = [], []
    sources = {s["id"]: s for s in led["sources"]}
    skip = {n["host"].lower() for n in led["notSources"] if n.get("host")}
    globs = {n["script"]: 0 for n in led["notSources"] if n.get("script")}
    known = {s["host"].lower() for s in led["sources"]}
    declared = {}
    for f in led["fetchers"]:
        if not (root / f["script"]).is_file():
            bad.append(f"取得の道具がありません: {f['name']}（{f['script']}）")
        lost = [s for s in f["sources"] if s not in sources]
        if lost:
            bad.append(f"{f['name']} の情報源が台帳にありません: {', '.join(lost)}")
        declared.setdefault(f["script"], {}).update({s: sources[s] for s in f["sources"] if s in sources})
    dim = []
    for f, mine in declared.items():
        if f in code.text:
            wrong, dark, seen_at, _ = look(code, f, list(mine.values()), skip)
            tell(f, seen_at)
            bad += [w for w in wrong if "paths" in w or f not in found]    # 残りのサイトの違いは、下で言う
            dim += dark
        elif (root / f).is_file():
            dim.append(f"{f}（道具として読めないファイルです。git に無いか、拡張子を知りません）")
    parts = {g: set() for g in globs}                                 # 外した道具の、部品に書いてあったサイト
    for f, hosts in found.items():
        hit = [g for g in globs if fnmatch.fnmatch(f, g)] if not code.hosts[f] and hosts <= known else []
        for g in hit:
            globs[g] += 1
            parts[g] |= hosts
        if hit and f not in declared:
            continue
        mine = declared.get(f, {}).values()
        out = hosts - skip - {s["host"].lower() for s in mine} - {urllib.parse.urlsplit(str(s["terms"].get("url") or "")).netloc.lower() for s in mine
                                                                 if isinstance(s.get("terms"), dict) and only_terms(code, f, s["terms"])}
        new = sorted(out - known)
        if new:
            bad.append(f"{f} が、台帳に無いサイトへ行きます: {', '.join(new)}")
        old = sorted(out & known)
        if old:
            bad.append(f"{f} が {', '.join(old)} へ行きますが、fetchers に載っていません" if f not in declared
                       else f"{f} が {', '.join(old)} へ行きますが、fetchers の sources に書いてありません")
        if not hosts and not hit and f not in declared:
            unsure.append(f"{f} は通信しますが、行き先が読めません。fetchers に載せて sources を書いてください")
    bad += direct_calls(root, files, sorted(declared), code)
    for s in led["sources"]:
        u, no, notes = judge(s, root, today)
        unsure += [f"{s['id']}（{s['host']}）: {x}" for x in u]
        for x in no:
            print(f"禁止: {s['id']}（{s['host']}）: {x}。取りに行く前に、そのつど本人に聞きます")
        for x in notes:
            print(f"注意: {s['id']}（{s['host']}）: {x}")
    for n in led["notSources"]:
        if n.get("host"):
            print(f"情報源に数えない: {n['host']}（{n['why']}）")
        elif globs[n["script"]]:
            print(f"行き先を読まない: {n['script']}（{globs[n['script']]} 本・{n['why']}）"
                  + (f"。**部品に書いてあるサイト: {', '.join(sorted(parts[n['script']]))}**" if parts[n["script"]] else ""))
        else:
            bad.append(f"notSources の {n['script']} が、行き先の読めない道具のどれにも当たりません")
    for x in dim:
        print(f"**照らしていません**: {x}")
    print(f"スクリプト {seen} 本・通信する道具 {len(found)} 本・台帳の道具 {len(led['fetchers'])} 本・"
          f"情報源 {len(led['sources'])} 件")
    for b in bad:
        print(f"違反: {b}")
    for u in unsure:
        print(f"確かめていません: {u}")
    if bad:
        return 1
    if unsure:
        return 2
    return 0


def guarded_run(root, name, command, today):
    root = Path(root)
    led, wrong = load(root)
    why = list(wrong)
    if led is None and not wrong:
        why = [f"{LEDGER} がありません"]
    if led:
        f = next((x for x in led["fetchers"] if x["name"] == name), None)
        if f is None:
            why.append(f"「{name}」が fetchers にありません")
        else:
            here = (root / f["script"]).resolve()
            runs, rest = what_runs(root, command, f["script"])
            if not runs:
                why.append(f"実際に回る道具が、台帳の道具（{f['script']}）ではありません。`-- python3 {f['script']} 引数` の形で書いてください: {' '.join(command)[:80]}")
                rest = command                                 # 書いてあるアドレスは、それでも照らして名前を出す
            sources = {s["id"]: s for s in led["sources"]}
            mine = [sources[s] for s in f["sources"] if s in sources]
            skip = {n["host"].lower() for n in led["notSources"] if n.get("host")}
            files = tracked(root)
            if files is None:
                why.append("git の一覧を読めないので、道具の行き先を照らせません")
            else:
                # まだ git が見ていない道具（無視する設定の物）でも、いま回す物は必ず読む
                code = Code(root, files)
                if here.is_file() and f["script"] not in code.text:
                    code.add(f["script"], here.read_text(encoding="utf-8", errors="replace"))
                wrong, dark, seen, stop = look(code, f["script"], mine, skip)
                more, dark2, seen2, stop2 = arguments(rest, mine, skip, root)
                why += wrong + more + stop + stop2
                tell(name, list(dict.fromkeys(seen + seen2)))
                for x in dark + dark2:
                    print(f"**照らしていません**: {x}")
            for sid in f["sources"]:
                if sid not in sources:
                    why.append(f"情報源が台帳にありません: {sid}")
                    continue
                unsure, no, notes = judge(sources[sid], root, today)
                why += [f"{sid}: {x}" for x in unsure]
                for x in notes:
                    print(f"注意: {sid}: {x}")
                if no:
                    a = answer_today(sources[sid], today)
                    if a and a.get("go") is True:
                        print(f"{sid} は禁じられていますが、今日の本人の答えで行きます: 「{a['quote']}」")
                    else:
                        why += [f"{sid}: {x}" for x in no]
                        why.append(f"{sid}: 今日（{today}）の本人の答えが、"
                                   + ("「行かない」です" if a else "ありません。行くかどうかを本人に聞いてください"))
    if why:
        print(f"回していません（{name}）:")
        for w in why:
            print(f"    {w}")
        return 2
    return subprocess.run(command, cwd=str(root)).returncode


def self_test():
    import contextlib
    import io
    import tempfile
    from _gitenv import isolate
    isolate()
    today = datetime.date(2026, 12, 24)
    fails = []
    ok_robots = "User-agent: *\nDisallow: /private/\nAllow: /docs/\n"
    good = {"id": "ex", "host": "www.site-a.jp", "paths": ["/docs/"], "userAgent": "my-tool",
            "robots": {"checkedAt": "2026-12-24", "status": 200, "file": "r.txt"},
            "terms": {"checkedAt": "2026-12-20", "url": "u", "result": "allowed", "quote": "ご自由に"}}
    led = {"sources": [good], "fetchers": [{"name": "docs", "script": "get.py", "sources": ["ex"]}]}
    get = "import urllib.request\nurllib.request.urlopen('https://www.site-a.jp/docs/1')\n"

    def case(label, want, words, ledger=led, robots=ok_robots, files=None, run=None, name="docs",
             git=True, src=None):
        if src is not None:
            ledger = {**led, "sources": [{**good, **src}]}
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            if git:
                subprocess.run(["git", "init", "-q"], cwd=d, check=True)
            (d / "design").mkdir()
            if ledger is not None:
                (d / LEDGER).write_text(ledger if isinstance(ledger, str) else json.dumps(ledger),
                                        encoding="utf-8")
            if robots is not None:
                (d / "r.txt").write_text(robots, encoding="utf-8")
            for f, body in {"get.py": get, **(files or {})}.items():
                if body is not None:
                    (d / f).parent.mkdir(parents=True, exist_ok=True)
                    (d / f).write_text(body, encoding="utf-8")
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc = guarded_run(d, name, run, today) if run else check(d, today)
        lost = [w for w in words if w not in out.getvalue()]
        if rc != want or lost:
            fails.append(f"{label}: {rc}（{want} のはず）{lost}\n{out.getvalue()}")

    case("そろっている", 0, ["情報源 1 件", "通信する道具 1 本"])
    case("台帳が無く、道具がある", 2, ["1 本ありますが", "www.site-a.jp"], ledger=None)
    case("台帳も道具も無い", 0, ["通信する道具はありません"], ledger=None, files={"get.py": "print(1)\n"})
    case("台帳が壊れている", 2, ["読めません"], ledger="{")
    case("台帳の形", 2, ["形が違います"], ledger="[]")
    case("一覧ではない", 2, ["一覧ではありません"], ledger={"sources": {}})
    case("host が無い", 2, ["id・host"], ledger={"sources": [{"id": "a"}]})
    case("同じ id", 2, ["同じ id"], ledger={**led, "sources": [good, good]})
    case("git の外", 2, ["git の一覧"], git=False)
    case("台帳に無いサイト", 1, ["台帳に無いサイトへ行きます: www.site-b.jp"],
         files={"b.sh": "curl -s https://www.site-b.jp/x\n"})
    case("数えないサイト", 0, ["情報源に数えない: www.site-b.jp"],
         ledger={**led, "notSources": [{"host": "www.site-b.jp", "why": "契約した API"}]},
         files={"b.sh": "curl -s https://www.site-b.jp/x\n"})
    case("載っていない道具", 1, ["fetchers に載っていません"], files={"c.mjs": "await page.goto('https://www.site-a.jp/')\n"})
    case("行き先が読めない", 2, ["行き先が読めません"], files={"c.py": "import requests\nrequests.get(url)\n"})
    unread = {"m/c.py": "import requests\nrequests.get(url)\n"}
    off = {**led, "notSources": [{"script": "m/*", "why": "手元の計測"}]}
    case("行き先の読めない道具を外す", 0, ["行き先を読まない: m/*（1 本"], ledger=off, files=unread)
    case("外しても、台帳に無いサイトは落とす", 1, ["行きます: www.site-b.jp"], ledger=off,
         files={**unread, "m/d.py": "import requests\nrequests.get('https://www.site-b.jp')\n"})
    case("当たらない外し方", 1, ["どれにも当たりません"], ledger=off)
    case("外し方の書き方", 2, ["host か script"], ledger={**led, "notSources": [{"why": "x"}]})
    case("手元のサーバーだけ", 0, ["だけを開く道具 11 本", "ほか 1 本"],
         files={f"m/{i}.mjs": "await page.goto('http://localhost:3000/')\n" for i in range(11)})
    case("手元と外の両方", 1, ["www.site-b.jp"],
         files={"m/a.mjs": "page.goto('http://localhost:1')\npage.goto('https://www.site-b.jp')\n"})
    case("説明の中の URL は数えない", 0, [], files={"c.py": "# https://www.site-b.jp\nprint(1)\n",
                                          "d.sh": "# curl https://www.site-b.jp\necho 1\n"})
    case("道具が消えた", 1, ["取得の道具がありません"], files={"get.py": None})
    case("情報源の名前違い", 1, ["情報源が台帳にありません: zz"],
         ledger={**led, "fetchers": [{"name": "docs", "script": "get.py", "sources": ["ex", "zz"]}]})
    case("直接呼ぶ", 1, ["design/verify.sh:1 が get.py を --run を通さずに"],
         files={"design/verify.sh": "python3 get.py\n"})
    case("--run を通して呼ぶ", 0, [],
         files={"design/verify.sh": "python3 design/harness/tools/source_permission_check.py --run docs -- \\\n  python3 get.py\n"})
    # 確認の中身
    case("robots の記録が無い", 2, ["robots.txt を確かめた記録"], src={"robots": None})
    case("規約の記録が無い", 2, ["利用規約 を確かめた記録"], src={"terms": None})
    case("先の日付", 2, ["robots.txt を確かめた記録"], src={"robots": {**good["robots"], "checkedAt": "2026-12-25"}})
    case("写しが無い", 2, ["写し（file）がありません"], robots=None)
    case("別の頁を保存した", 2, ["規則が1つもありません"], robots="<html>404</html>")
    case("robots.txt が無いサイト", 0, [], src={"robots": {"checkedAt": "2026-12-24", "status": 404}})
    case("拒まれた", 2, ["status: 403"], src={"robots": {"checkedAt": "2026-12-24", "status": 403}})
    case("paths が無い", 2, ["paths（"], src={"paths": []})
    case("名乗りが無い", 2, ["userAgent（"], src={"userAgent": ""})
    case("規約の url が無い", 2, ["url（頁が無い"], src={"terms": {**good["terms"], "url": ""}})
    case("根拠の文が無い", 2, ["（quote）"], src={"terms": {**good["terms"], "quote": ""}})
    case("規約の結果が読めない", 2, ["result が読めません"], src={"terms": {**good["terms"], "result": "たぶん"}})
    # 回す・回さない
    go = [sys.executable, "get.py"]
    quiet = {"get.py": "import sys\nsys.exit(7)\n"}
    ai = "User-agent: *\nAllow: /\n\nUser-agent: ClaudeBot\nUser-agent: GPTBot\nDisallow: /\n"
    case("回して、番号をそのまま返す", 7, [], run=go, files=quiet)
    case("AI だけ禁じるサイト（点検）", 0, ["禁止: ex", "ClaudeBot・GPTBot に禁じています", "本人に聞きます"], robots=ai)
    case("AI だけ禁じるサイト（回さない）", 2, ["回していません", "ありません。行くかどうかを本人に"],
         run=go, files=quiet, robots=ai)
    yes = {"answers": [{"date": "2026-12-24", "go": True, "quote": "行ってください"}]}
    case("今日の答えで行く", 7, ["今日の本人の答えで行きます"], run=go, files=quiet, robots=ai, src=yes)
    for label, ans in (("昨日の答え", {"date": "2026-12-23", "go": True, "quote": "行って"}),
                       ("原文が無い答え", {"date": "2026-12-24", "go": True})):
        case(label, 2, ["本人の答えが、ありません"], run=go, files=quiet, robots=ai, src={"answers": [ans]})
    case("行かないという答え", 2, ["「行かない」です"], run=go, files=quiet, robots=ai,
         src={"answers": yes["answers"] + [{"date": "2026-12-24", "go": False, "quote": "やめて"}]})
    case("答えがあっても、確認が無ければ回さない", 2, ["規約 を確かめた記録"], run=go, files=quiet,
         robots=ai, src={**yes, "terms": None})
    case("規約が禁じる", 2, ["利用規約が禁じています: 複製禁止"], run=go, files=quiet,
         src={"terms": {**good["terms"], "result": "forbidden", "quote": "複製禁止"}})
    case("AI への入力を禁じる印", 2, ["AI への入力"], run=go, files=quiet,
         robots=ok_robots + "Content-Signal: ai-input=no\n")
    case("学習を禁じる印は知らせる", 0, ["AI の学習"], robots=ok_robots + "Content-Signal: ai-train=no\n")
    case("下の一部が禁じられている", 0, ["下に、my-tool に禁じている所があります: /docs/x"],
         robots="User-agent: *\nDisallow: /docs/x\n")
    case("下の禁止が多い", 0, ["ほか 1"], run=None,
         robots="User-agent: *\n" + "".join(f"Disallow: /docs/{i}\n" for i in range(6)))
    case("回すときも、下の禁止を知らせる", 7, ["注意: ex"], run=go, files=quiet,
         robots="User-agent: *\nDisallow: /docs/x\n")
    # 行き先を、回す前にも照らす
    def goes(url, more=""):
        return {"get.py": f"import urllib.request, sys\nU = '{url}'\n{more}\nsys.exit(7)\n"}
    docs, other = "https://www.site-a.jp/docs/1", "https://www.site-b.jp/x"
    two = {**led, "sources": [good, {**good, "id": "b", "host": "www.site-b.jp", "paths": ["/x"]}]}
    for label, body, words in (
            ("台帳に無いサイトへも行く", goes(docs, f"V = '{other}'"), ["回していません", "情報源に無いサイトへ行きます: www.site-b.jp"]),
            ("paths の外へ行く", goes("https://www.site-a.jp/private/1"), ["回していません", "の外へ行きます: /private/1"]),
            ("上のフォルダへ戻って外へ行く", goes("https://www.site-a.jp/docs/../private/1"), ["の外へ行きます: /private/1"]),
            ("決まらない部分の手前で、もう外", goes("https://www.site-a.jp/private/{n}"), ["の外へ行きます: /private/"]),
            ("呼んだ先の道具が、台帳に無いサイトへ行く", {**goes(docs, "import subprocess\nif 0: subprocess.run([sys.executable, 'lib/real.py'])"), "lib/real.py": f"import urllib.request\nU = '{other}'\n"}, ["lib/real.py が、書いてある"]),
            ("読み込んだ部品が、paths の外へ行く", {**goes(docs, "import part"), "part.py": "U = 'https://www.site-a.jp/private/'\n"}, ["part.py が、www.site-a.jp の paths"])):
        case(label + "（回さない）", 2, words, run=go, files=body)
        case(label + "（点検）", 1, words[-1:] if "paths" in label or "外" in label else ["www.site-b.jp"], files=body)
    case("台帳の別の情報源なのに、この道具に書いていない（回さない）", 2, ["無いサイトへ行きます: www.site-b.jp"], run=go, ledger=two, files=goes(docs, f"V = '{other}'"))
    case("台帳の別の情報源なのに、この道具に書いていない（点検）", 1, ["fetchers の sources に書いてありません"], ledger=two, files=goes(docs, f"V = '{other}'"))
    case("コマンドに書いた行き先", 2, ["コマンド が、書いてある"], run=[*go, other], files=goes(docs))
    case("コマンドに書いた場所", 2, ["の外へ行きます: /private/"], run=[*go, "https://www.site-a.jp/private/"], files=goes(docs))
    for more in ("robots.txt", "u"):                      # robots.txt と規約の頁は、paths の外でもよい
        case("確認の頁: " + more, 7, [], run=go, files=goes(docs, f"V = 'https://www.site-a.jp/{more}'"),
             src={"terms": {**good["terms"], "url": "https://www.site-a.jp/u"}})
    case("数えないサイトへも行く", 7, [], run=go, files=goes(docs, f"V = '{other}'"),
         ledger={**led, "notSources": [{"host": "www.site-b.jp", "why": "契約した API"}]})
    case("git が見ない道具も、回すなら読む", 2, ["の外へ行きます"], run=go, files={**goes("https://www.site-a.jp/private/"), ".gitignore": "get.py\n"})
    # 場所までは読めないとき。**名前を出す**
    base = goes("https://www.site-a.jp", "P = U + '/other/'")
    for kw, want in (({}, 0), ({"run": go}, 7)):
        case("場所を後から足す", want, ["**照らしていません**: get.py の https://www.site-a.jp の先", "外の字があります: /other/"], files=base, **kw)
        case("行き先を外から受け取る", want, ["**照らしていません**: get.py の行き先"], files={"get.py": "import sys, urllib.request\nU = sys.argv[1:]\nsys.exit(7)\n"}, **kw)
    # 外から受け取る書き方があれば、正しいアドレスが書いてあっても名前を出す。照らしたアドレスは毎回出す
    lit = f"照らした行き先（{{}}）: {docs}"
    case("照らしたアドレスを毎回出す（点検）", 0, [lit.format("get.py")])
    case("照らしたアドレスを毎回出す（回す）", 7, [lit.format("docs")], run=go, files=goes(docs))
    for how, more in (("引数", "V = sys.argv[1:]"), ("環境変数", "import os\nV = os.environ.get('X')"), ("ファイル", "V = open('get.py').read()"),
                      ("標準入力", "V = sys.stdin"), ("urljoin", "from urllib.parse import urljoin\nV = urljoin(U, 'x')")):
        for kw, want in (({}, 0), ({"run": go}, 7)):
            case(f"正しいアドレスのほかに、{how}から受け取る", want, ["**照らしていません**: get.py の 行き先のうち", how], files=goes(docs, more), **kw)
    for label, body in (("つないで作る", goes("https://www.site-a.jp", "P = U + '/private/1'")), ("urljoin で足す", goes(docs, "from urllib.parse import urljoin\nP = urljoin(U, '/private/1')"))):
        case(label + "先を robots.txt が禁じている（回さない）", 2, ["禁じている場所の字があり", "/private/1"], run=go, files=body)
        case(label + "先を robots.txt が禁じている（点検は名前を出す）", 0, ["**/private/1 は、robots.txt が my-tool"], files=body)
    case("AI だけに禁じている場所の字", 2, ["GPTBot に禁じています", "回していません"], run=go, files=goes("https://www.site-a.jp", "P = U + '/ai/1'"),
         robots="User-agent: GPTBot\nDisallow: /ai/\n\nUser-agent: *\nAllow: /\n")
    case("サイトの全部を禁じていて、本人が行くと答えた", 7, ["外の字があります: /tmp/x"], run=go, files=goes("https://www.site-a.jp", "P = '/tmp/x'"), robots="User-agent: *\nDisallow: /\n", src=yes)
    # 読み込む部品と、実際に呼ぶ道具だけを足す
    site = {"p/real.py": f"import urllib.request\nV = '{other}'\n", "p/__init__.py": ""}
    for label, more, extra in (
            ("from p import real", "from p import real", site), ("import p.real", "import p.real", site), ("from p.real import V", "from p.real import V", site),
            ("from . import part", "if 0:\n  from . import part", {"part.py": f"V = '{other}'\n"}), ("__init__.py の中", "import p", {"p/__init__.py": f"V = '{other}'\n"}),
            ("親の __init__.py の中", "import p.sub", {"p/__init__.py": f"V = '{other}'\n", "p/sub.py": ""}),
            ("別のフォルダから", "sys.path.insert(0, 'shared')\nimport real", {"shared/real.py": f"V = '{other}'\n"}),
            ("場所で読み込む", "import importlib.util\nif 0: importlib.util.spec_from_file_location('r', 'p/real.py')", site),
            ("名前で読み込む", "import importlib\nimportlib.import_module('p.real')", site),
            ("呼ぶ", "import subprocess\nif 0: subprocess.run(['python3', 'p/real.py'])", site), ("変数に入れて呼ぶ", "import subprocess\nT = 'p/real.py'\nif 0: subprocess.run([sys.executable, T])", site),  # path-check-ignore（自己試験の見本）
            ("自分の関数で呼ぶ", "def sh(c): pass\nsh(['python3', '-X', 'dev', 'p/real.py'])", site), ("字で呼ぶ", "import os\nif 0: os.system('cd p && python3 real.py')", site),  # path-check-ignore（自己試験の見本）
            ("-m で呼ぶ", "import subprocess\nif 0: subprocess.run([sys.executable, '-m', 'p.real'])", site)):
        case(f"{label}（回さない）", 2, ["real.py が、書いてある" if "real" in "".join(extra) and "__init__" not in label else ".py が、書いてある"], run=go, files={**goes(docs, more), **extra})
        case(f"{label}（点検）", 1, ["www.site-b.jp"], files={**goes(docs, more), **extra})
    for label, more in (("案内の文", "print('次は python3 p/real.py を回してください')"), ("一覧", "KEEP = ['p/real.py', 'get.py']"), ("説明の文", "# python3 p/real.py"),  # path-check-ignore（自己試験の見本）
                        ("扱うだけ", "import subprocess\nif 0: subprocess.run(['git', 'add', 'p/real.py'])"),
                        ("--run を通して呼ぶ", "import subprocess\nif 0: subprocess.run([sys.executable, 'source_permission_check.py', '--run', 'x', '--', 'python3', 'p/real.py'])")):  # path-check-ignore（自己試験の見本）
        case(f"名前が書いてあるだけ: {label}（回す）", 7, [], run=go, files={**goes(docs, more), **site})
    # 通信しない道具を呼ぶだけなら、その中のアドレスは行き先ではない。台帳の道具を呼ぶ入口は、その道具の側で照らす
    calm = {"p/calm.py": f"V = '{other}'\n"}
    case("通信しない道具を呼ぶ（回す）", 7, [], run=go, files={**goes(docs, "import subprocess\nif 0: subprocess.run(['python3', 'p/calm.py'])"), **calm})
    case("通信しない道具を呼ぶ（点検）", 0, [], files={**goes(docs, "import subprocess\nif 0: subprocess.run(['python3', 'p/calm.py'])"), **calm})
    case("手元を開く入口が、台帳の道具を直接呼ぶ", 1, ["get.py を --run を通さずに", "手元のサーバーだけを開く道具 1 本: v.sh"], files={"v.sh": "curl -s http://localhost:3000\npython3 get.py\n"})
    # 自分にはアドレスが無く、部品にだけある道具は、理由を書けば外せる（サイトの名前は出す）。台帳に無いサイトなら外せない
    calls = {"v.mjs": "import { V } from './v-data.mjs'\nfetch(V)\n"}
    off2 = {**led, "notSources": [{"script": "v.mjs", "why": "リンクを表示するだけ"}]}
    case("部品にだけアドレスがある道具", 1, ["v.mjs が www.site-a.jp へ行きますが"], files={**calls, "v-data.mjs": f"export const V = '{docs}'\n"})
    case("部品にだけアドレスがある道具を外す", 0, ["部品に書いてあるサイト: www.site-a.jp"], files={**calls, "v-data.mjs": f"export const V = '{docs}'\n"}, ledger=off2)
    case("部品に台帳に無いサイトがあれば外せない", 1, ["v.mjs が、台帳に無いサイトへ行きます: www.site-b.jp"], files={**calls, "v-data.mjs": f"export const V = '{other}'\n"}, ledger=off2)
    case("自分にアドレスがあれば外せない", 1, ["v.mjs が www.site-a.jp へ行きますが"], files={"v.mjs": f"fetch('{docs}')\n"}, ledger=off2)
    case("呼ぶ道具が決まらない", 7, ["get.py が呼ぶ道具（名前が決まりません）"], run=go, files=goes(docs, "import subprocess\nif 0: subprocess.run([sys.executable, sys.argv[1]])"))
    guard = "python3 design/harness/tools/source_permission_check.py --run docs -- python3 get.py\n"
    for f, body in (("design/verify.sh", "curl -s http://localhost:3000 >/dev/null\n" + guard), (".github/workflows/a.yml", "jobs:\n  a:\n    steps:\n      - run: " + guard),
                    ("step.sh", "curl -s http://localhost:3000\nstep '取得' " + guard), ("a.py", "import subprocess\nsubprocess.run(['nice', 'python3', 'source_permission_check.py', '--run', 'docs', '--', 'python3', 'get.py'])\n"),
                    ("all.mjs", "await page.goto('http://localhost:3000')\nspawnSync('python3', ['source_permission_check.py', '--run', 'docs', '--', 'python3', 'get.py'])\n"),
                    ("s.sh", "git add get.py\npython3 -m py_compile get.py\necho '次は python3 get.py'\ncat <<EOF\npython3 get.py\nEOF\n")):
        case("正しい入口: " + f, 0, [], files={f: body})
    # `--run` を通していても、知らない語の後ろ・並びを変数に入れた形では、除く守りが要る（ひな形の `step` と同じ書き方）
    through = '"$HARNESS/tools/source_permission_check.py" --run docs -- python3 get.py'
    given = "'source_permission_check.py', '--run', 'docs', '--', 'python3', 'get.py'"
    for f, body in (("v.sh", f'step "取得" "$PY" {through}'), ("v.sh", f'step "取得" \\\n  "$PY" {through}'), ("v.sh", f'retry 3 "$PY" {through}'), ("v.sh", f'step "取得" {through}'),
                    ("a.py", f"import subprocess, sys\nc = [{given}]\nsubprocess.run([sys.executable, *c])"), ("a.py", f"import subprocess, sys\nc = ['python3', {given}]\nsubprocess.run(c)")):
        case(f"--run を通して呼ぶ: {body[:60]!r}", 0, [], files={f: body + "\n"})
    # 名前が書いてあるだけで、回さない書き方
    for body in ("[ -f get.py ] || exit 1", "if [ -f get.py ]; then :; fi", "shellcheck get.py", "export T=get.py", "F=(a.py get.py)", "F=(get.py a.py)", "X=$(basename get.py)", "note --file=x/get.py", "note > get.py",
                 "case x in\n  get.py)\n  ;;\nesac", "note 'x `python3 get.py` y'", '"$PY" -c "x" get.py', "python3 -c 'x' get.py", "for t in a.py get.py; do echo \"$t\"; done",
                 "if :; then echo 'python3 get.py を回してください'; fi", 'F="a.py get.py"\nfor t in $F; do git add "$t"; done'):
        case(f"回さない: {body[:40]!r}", 0, [], files={"v.sh": body + "\n"})
    # 読むだけ・構文を見るだけ（#257）。`$( … )` の中を `|`・`||`・`&&` で切ると、頭の `grep` が見えなくなっていた
    for f, body in (("v.sh", "N=$(grep -c U get.py | tr -d ' ')"), ("v.sh", "N=$(grep -c U get.py || echo 0)"), ("v.sh", "X=$(git log get.py && stat get.py)"), ("v.sh", "bash -n get.py"), ("v.sh", 'step "構文" bash -n get.py'),
                    ("v.sh", "node --check get.py"), ("a.py", "import subprocess\nsubprocess.run(['bash', '-n', 'get.py'])"), ("a.mjs", "spawnSync(process.execPath, ['--check', 'get.py'])")):
        case(f"読むだけ: {f} {body[-40:]!r}", 0, [], files={f: body + "\n"})
    # `--run` の側・道具の側を変数に入れた、正しい呼び出し（#257）と、そう見えて通していない呼び出し
    g, tool = "['python3', 'source_permission_check.py', '--run', 'docs', '--']", "['python3', 'get.py']"
    var, py_ = 'RUN="python3 source_permission_check.py --run docs --"\n', "import subprocess\n"
    for want, f, body in ((0, "v.sh", var + "$RUN python3 get.py"), (0, "v.sh", var + 'step "取得" $RUN python3 get.py'), (0, "a.py", f"{py_}G = {g}\nsubprocess.run(G + {tool})"), (0, "a.py", f"{py_}G = {g}\nsubprocess.run([*G, 'python3', 'get.py'])"),
                          (0, "a.py", f"{py_}C = {tool}\nsubprocess.run([{g[1:-1]}, *C])"), (0, "a.py", f"{py_}G = {g}\nC = {tool}\nsubprocess.run(G + C)"), (0, "a.mjs", f"const c = {tool};\nspawnSync('python3', [{g[12:-1]}, ...c]);"),
                          (1, "v.sh", var + '[ -z "$X" ] || RUN=""\n$RUN python3 get.py'), (1, "v.sh", var + "python3 get.py $RUN"), (1, "v.sh", 'RUN="nice"\n$RUN python3 get.py'), (1, "a.py", f"{py_}G = {g}\nsubprocess.run({tool} + G)"),
                          (1, "a.py", f"{py_}C = {tool}\nsubprocess.run([{g[1:-1]}, *C])\nsubprocess.run(C)"), (1, "a.py", f"{py_}H = ['nice']\nsubprocess.run(H + {tool})"), (1, "a.mjs", f"const c = {tool};\nspawnSync('python3', [{g[12:-1]}, ...c]);\nspawnSync(c[0], c.slice(1));"),
                          (1, "v.sh", "N=$(python3 get.py | tr -d ' ')"), (1, "v.sh", "N=$(grep x y || python3 get.py)"), (1, "v.sh", 'T=get.py\nN=$(python3 "$T" | cat)'), (1, "v.sh", "N=$(echo $(python3 get.py | cat) | wc)"), (1, "v.sh", "bash -n get.py && bash get.py"),
                          (1, "v.sh", "bash get.py -n"),
                          # 空になる道がある変数・コマンドを並べた一覧（#257 の監査）
                          *((1, "v.sh", x + "\n$RUN python3 get.py") for x in (var + "RUN=", var + '[ -z "$X" ] || RUN=', var + "unset RUN", var + "read RUN", f'[ -n "$X" ] && {var}', f'if [ -n "$X" ]; then\n  {var}fi', f'case "$X" in\n  a) {var};;\nesac',
                                                                                 f"f() {{\n  {var}}}", f"({var})", var.strip() + " true", f"while read x; do\n  {var}done", f"for i in a; do {var.strip()}; done")),
                          (1, "v.sh", var + 'if [ "$X" ]; then RUN=; fi\nN=$($RUN python3 get.py | tail -1)'), (1, "v.sh", "$RUN python3 get.py\n" + var), (1, "v.sh", var + "f() { local RUN; $RUN python3 get.py; }"),
                          *((0, "v.sh", x) for x in (f'f() {{\n  local {var}  if [ "$X" ]; then $RUN python3 get.py; fi\n}}', f'if [ "$X" ]; then\n  {var}  $RUN python3 get.py\nfi', var + 'echo "${X}" done fi\nN=$($RUN python3 get.py | tail -1)', f"export {var}" + 'f() {\n  echo "unset RUN"; $RUN python3 get.py\n}',
                                                     var + "# RUN= は空\n$RUN python3 get.py", 'if [ "$X" ]; then echo "${X}"; fi  # don\'t\n' + var + "$RUN python3 get.py")),
                          *((1, "a.py", py_ + x) for x in (f"for c in [{g}, {tool}]:\n    subprocess.run(c)", f"for c in ({g}, {tool}):\n    subprocess.run(c)", f"A = {g} + ['true']\nB = {tool}\nfor c in [A, B]:\n    subprocess.run(c)", f"for n, c in [('a', {g}), ('b', {tool})]:\n    subprocess.run(c)", f"S = ['source_permission_check.py', '--run', {tool}]\nsubprocess.run(S[2])", f"C = {tool}\nS = [{g}, *C]\nsubprocess.run(S[1:])",
                                                           f"G = []\nif x: G = {g}\nsubprocess.run(G + {tool})", f"G = {g} if x else []\nsubprocess.run(G + {tool})", f"G = {g}\nif x: G = []\nsubprocess.run([*G, *{tool}])", f"G = {g}\nif x: G = []\nsubprocess.run([*G, 'python3', 'get.py'])", f"G = {g}\nG.clear()\nsubprocess.run(G + {tool})",
                                                           f"def f(G):\n    subprocess.run(G + {tool})\nG = {g}\nf([])", f"subprocess.run(({g} if x else []) + {tool})", f"G = []\nC = {tool}\nif x: G = {g}\nsubprocess.run(G + C)")),
                          *((0, "a.py", py_ + x) for x in (f"for c in [{g} + {tool}, ['true']]:\n    subprocess.run(c)", f"T = 'source_permission_check.py'\nsubprocess.run(['python3', T, '--run', 'docs', '--', *{tool}])", f"G = {g}\nG += ['nice']\nsubprocess.run(G + {tool})")),
                          *((1, "a.mjs", x) for x in (f"export const c = {tool};\nspawnSync('python3', [{g[12:-1]}, ...c]);", f"let g = [];\nif (x) g = [{g[12:-1]}];\nconst c = {tool};\nspawnSync('python3', [...g, ...c]);", f"const g = x ? [{g[12:-1]}] : [];\nconst c = {tool};\nspawnSync('python3', [...g, ...c]);",
                                                      f"const c = {tool};\nconst all = [{g}, ...c];")),
                          (0, "a.mjs", f"const g = [{g[12:-1]}];\nconst c = {tool};\nspawnSync('python3', [...g, ...c]);")):
        case(f"変数に入れた形: {f} {body[-60:]!r}", want, ["get.py を --run を通さずに"] if want else [], files={f: body + "\n"})
    case("場所で読み込むのは、呼び出しではない", 0, [], files={"a.py": "import importlib.util\nif 0: importlib.util.spec_from_file_location('g', 'get.py')\n"})
    for f, body in (("v.sh", "if ! python3 -u get.py; then exit 1; fi\n"), ("v.sh", "T=get.py\npython3 \"$T\"\n"), ("v.sh", "for t in a.py get.py; do python3 \"$t\"; done\n"), ("v.sh", "step '名前' python3 get.py\n"),
                    ("v.sh", "X=$(python3 get.py)\n"), ("v.sh", "trap 'python3 get.py' EXIT\n"), ("v.sh", "sh -c 'python3 get.py'\n"), ("v.sh", guard.strip() + "; python3 get.py\n"), ("v.sh", "./get.py\n"),
                    ("package.json", '{"scripts": {"x": "FOO=1 python3 get.py"}}'), ("Makefile", "x:\n\t@python3 get.py\n"), (".github/workflows/a.yml", "jobs:\n  a:\n    steps:\n      - run: |\n          python3 get.py\n"),
                    ("a.mjs", "import { spawnSync } from 'node:child_process'\nspawnSync('python3', ['get.py'])\n"), ("a.mjs", "const T = 'get.py'\nrun(process.execPath, [T])\nrun('python3', ['-u', T])\n"),
                    ("a.mjs", "execSync(`python3 get.py`)\n"), ("a.py", "import subprocess\nfor t in ['get.py']:\n    subprocess.run(['python3', t])\n")):
        case(f"--run を通さずに呼ぶ: {f} {body[:40]!r}", 1, ["get.py を --run を通さずに"], files={f: body})
    deep = {**led, "fetchers": [{"name": "docs", "script": "t/get.py", "sources": ["ex"]}]}
    # シェルの呼び方。知らない語（step・retry）の後ろの変数・道具だけの名前・`../`・かっこ
    py = 'PY="${PYTHON:-python3}"\n'
    for body in (py + 'step "取得" "$PY" t/get.py', py + 'step "取得" \\\n  "$PY" t/get.py --all', 'step "取得" "$PY" t/get.py', 'step "取得" "$PY" -u t/get.py', 'step "取得" t/get.py', 'step "取得" ./t/get.py',
                 'step "取得" python3 t/get.py', '"$PY" t/get.py', 'step "a.py" ./t/get.py', 'step "a.py" "$PY" t/get.py', 'step x "$PY" "$ROOT/t/get.py"', 'retry 3 "$PY" t/get.py', py + 'T=t/get.py\nstep x "$PY" "$T"', 'T=t/get.py\nstep x "$T"',  # path-check-ignore（自己試験の見本）
                 'python3 "$(dirname "$0")/../t/get.py"', 'python3 "$HERE/../t/get.py"', 'python3 "$(cd "$(dirname "$0")/.." && pwd)/t/get.py"', "(cd t; python3 get.py)", "(python3 t/get.py)", "X=`python3 t/get.py`", "echo $(python3 t/get.py; date)",  # path-check-ignore（自己試験の見本）
                 'bash -lc "python3 t/get.py"', 'step x bash -lc "cd t && python3 get.py"', 'bash -euo pipefail -c "python3 t/get.py"', 'bash -euo pipefail -c "step x ./t/get.py"', "bash -e t/get.py", "bash -e -c 'python3 t/get.py'", py + './lock.sh "$PY" t/get.py', "CMD=(python3 t/get.py)", "./lock.sh python3 t/get.py", "ls | xargs ./t/get.py"):  # path-check-ignore（自己試験の見本）
        case(f"シェルの呼び方: {body[-50:]!r}", 1, ["v.sh:", "t/get.py を --run を通さずに"], ledger=deep, files={"get.py": None, "t/get.py": get, "v.sh": body + "\n"})
        case(f"シェルで別の道具を呼ぶ: {body[-50:]!r}", 2, ["www.site-b.jp"], ledger={**led, "fetchers": [{"name": "docs", "script": "x.sh", "sources": ["ex"]}]}, run=["sh", "x.sh"],
             files={"get.py": None, "t/get.py": f"import urllib.request\nV = '{other}'\n", "x.sh": f"curl -s {docs} >/dev/null\n{body}\n"})
    for f, body in (("a.mjs", "spawnSync('python3', [`${__dirname}/../t/get.py`])"), ("a.mjs", "spawnSync('bash', ['-lc', 'python3 t/get.py'])"),  # path-check-ignore（自己試験の見本）
                    ("a.py", "import subprocess, sys\nsubprocess.run([sys.executable, HERE / '..' / 't' / 'get.py'])"), ("a.py", "import subprocess\nsubprocess.run(['bash', '-e', 't/get.py'])"), ("a.py", "import subprocess\nsubprocess.run(['bash', '-lc', 'python3 t/get.py'])")):  # path-check-ignore（自己試験の見本）
        case(f"別の書き方で呼ぶ: {body[-50:]!r}", 1, [f"{f}:", "t/get.py を --run を通さずに"], ledger=deep, files={"get.py": None, "t/get.py": get, f: body + "\n"})
    # 圧縮した JS（1文字の変数の使い回し）。同じ変数を何度もたどると終わらない
    short = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
    small = "var a='get.py';" + "".join(f"var {x}={'+'.join(short)}+{n};\n" for n in range(20) for x in short) + "spawnSync('python3',[c])\n"
    try:
        read = subprocess.run([sys.executable, "-c", "import sys; sys.path.insert(0, sys.argv[1]); import _calls; print(_calls.read('x.js', sys.stdin.read()).calls)", str(Path(__file__).resolve().parent)],
                              input=small, capture_output=True, text=True, encoding="utf-8", timeout=30).stdout
    except subprocess.TimeoutExpired:
        read = "30秒で終わらない"
    if "'get.py'" not in read:
        fails.append(f"圧縮した JS: {read[:200]}")
    # 実際に回る道具
    deny = f"U = '{other}'\nprint('別が走った')\n"
    for cmd in ([sys.executable, "o.py", "get.py"], ["sh", "-c", "python3 get.py"], [sys.executable, "-c", "1", "get.py"], ["env", "A=1", sys.executable, "o.py", "get.py"], [sys.executable], ["o.py", "get.py"]):
        case(f"実際に回るのは別の道具: {cmd[1:]}", 2, ["実際に回る道具が、台帳の道具"], run=cmd, files={**quiet, "o.py": deny})
    for cmd in ([sys.executable, "-X", "utf8", "get.py"], ["env", "A=1", sys.executable, "get.py"], [sys.executable, "-m", "get"], [sys.executable, "./get.py"]):
        case(f"前に付ける語: {cmd}", 7, [], run=cmd, files=quiet)
    for arg, want, words in (("www.site-b.jp/x", 2, ["無いサイトへ行きます: www.site-b.jp"]), ("--url=www.site-b.jp", 2, ["www.site-b.jp"]), ("/private/", 2, ["コマンドの引数 /private/ は、robots.txt"]),
                             ("--path=/private/", 2, ["コマンドの引数 /private/"]), ("other/1", 7, ["**照らしていません**: コマンドの引数 other/1"]), (docs, 7, [lit.format("docs")])):
        case(f"コマンドの引数 {arg}", want, words, run=[*go, arg], files=goes(docs))
    # アドレスの書き方
    for label, url in (("大文字", "HTTPS://WWW.SITE-B.JP/x"), ("IP アドレス", "http://93.184.216.34/x"), ("https: を別につなぐ", "//www.site-b.jp/x")):
        case(f"{label}（点検）", 1, ["台帳に無いサイト"], files=goes(docs, f"V = '{url}'"))
        case(f"{label}（回さない）", 2, ["無いサイトへ行きます"], run=go, files=goes(docs, f"V = '{url}'"))
    case("変数に入れた長い文字列の中", 1, ["www.site-b.jp"], files=goes(docs, f'L = """\n# {other}\n* {other}\n"""'))
    case("名乗りに書いた自分のサイト・説明の文・規約の頁・手元の IP", 7, [], run=go, files={"get.py": f'"""説明 {other}\n2行目 {other}"""\nimport urllib.request, sys\nH = "my-tool (+{other})"\nU = "{docs}"  # {other}\n'
         "T = 'https://rules.site-a.jp/terms'\nN = 'http://192.168.0.2/x'\nsys.exit(7)\n"}, src={"terms": {**good["terms"], "url": "https://rules.site-a.jp/terms"}})
    for p, u in (("/%E6%96%87/", "/%E6%96%87/1"), ("/文/", "/%E6%96%87/1"), ("/%E6%96%87/", "/文/1")):
        case(f"% で書いた場所: {p} と {u}", 7, [], run=go, files=goes("https://www.site-a.jp" + u), src={"paths": [p]})
    for body in ("from selenium import webdriver\nd.get(u)\n", "import pandas as pd\npd.read_html(u)\n", "import subprocess\nsubprocess.run(['yt-dlp', u])\n", "import subprocess\nsubprocess.run(['git', 'clone', u])\n"):
        case(f"通信する書き方: {body[:30]!r}", 2, ["通信する道具 2 本", "行き先が読めません"], files={"c.py": body})
    # 道具の見つけ方・呼び方
    for label, f, body in (("別の名前で読み込む", "b.py", f"import requests as rq\nrq.get('{other}')\n"), ("関数だけ読み込む", "b.py", f"from requests import get\nget('{other}')\n"),
                           ("拡張子の無い道具", "bin/b", f"#!/bin/sh\ncurl {other}\n")):
        case(label, 1, ["台帳に無いサイトへ行きます: www.site-b.jp"], files={f: body})
    case("手元の字があっても、外から受け取る", 0, ["m.mjs（行き先を外からも受け取る）"], files={"m.mjs": "const u = process.argv[2] ?? 'http://localhost:1'\nawait page.goto(u)\n"})
    for label, f, body in (("Python から", "all.py", "import subprocess\nsubprocess.run(['python3', 't/get.py'])\n"), ("cd してから", "v.sh", "cd t && python3 get.py\n"), ("変数のフォルダで", "v.sh", 'python3 "$T/get.py"\n')):
        case(label + "直接呼ぶ", 1, [f"{f}:", "t/get.py を --run を通さずに"], ledger=deep, files={"get.py": None, "t/get.py": get, f: body})
    case("別のフォルダの同じ名前", 0, [], ledger=deep, files={"get.py": None, "t/get.py": get, "u/get.py": "print(1)\n", "v.sh": "python3 " + "u/get.py\n"})
    case("何行かに分けて --run を通す", 0, [], files={"all.py": "import subprocess\nsubprocess.run(['python3', 'source_permission_check.py',\n    '--run', 'docs', '--',\n    'python3', 'get.py'])\n"})
    # 禁止の読み方
    case("版まで書いた禁止", 2, ["ClaudeBot に禁じています"], run=go, files=quiet, robots="User-agent: ClaudeBot/1.0\nDisallow: /\n\nUser-agent: *\nAllow: /\n")
    case("ほかの AI の名前だけの禁止", 2, ["OAI-SearchBot・Bytespider に禁じています"], run=go, files=quiet, robots="User-agent: Bytespider\nUser-agent: OAI-SearchBot\nDisallow: /\n")
    case("AI かどうか分からない名前の禁止", 0, ["ほかの名前にも禁じています", "somebot"], robots="User-agent: SomeBot\nDisallow: /\n")
    case("AI の名前にだけ、下の一部を禁じる", 0, ["GPTBot に禁じている所があります: /docs/a/"], robots="User-agent: GPTBot\nDisallow: /docs/a/\n\nUser-agent: *\nAllow: /\n")
    case("古い確認", 0, ["robots.txt を確かめたのは 722 日前"], src={"robots": {**good["robots"], "checkedAt": "2025-01-01"}})
    case("台帳が無ければ回さない", 2, [f"{LEDGER} がありません"], run=go, files=quiet, ledger=None)
    case("壊れた台帳なら回さない", 2, ["読めません"], run=go, files=quiet, ledger="{")
    case("名前が無い", 2, ["fetchers にありません"], run=go, files=quiet, name="zz")
    case("別の道具を回そうとした", 2, ["実際に回る道具が"], run=[sys.executable, "r.txt"], files=quiet)
    case("回すとき情報源が無い", 2, ["台帳にありません: zz"], run=go, files=quiet,
         ledger={**led, "fetchers": [{"name": "docs", "script": "get.py", "sources": ["zz"]}]})
    # robots.txt の読み方
    for text, agent, path, want in (
            ("User-agent: *\nDisallow: /\nAllow: /docs/", "x", "/docs/a", True),
            ("User-agent: *\nDisallow: /\nAllow: /docs/", "x", "/a", False),
            ("User-agent: *\nAllow: /docs/\nDisallow: /", "x", "/docs/a", True),
            ("User-agent: *\nDisallow: /*.pdf$", "x", "/a/b.pdf", False),
            ("User-agent: *\nDisallow: /*.pdf$", "x", "/a/b.pdf?x", True),
            ("User-agent: *\nDisallow:", "x", "/a", True),
            ("User-agent: *\nDisallow: /\n\nUser-agent: ClaudeBot\nAllow: /", "ClaudeBot/1.0", "/a", True),
            ("User-agent: a\nUser-agent: b\nDisallow: /", "a", "/x", False),
            ("User-agent: *\nDisallow: /a\nAllow: /a", "x", "/a", True)):
        if allowed(rules_for(parse_robots(text), agent), path) != want:
            fails.append(f"robots の読み方: {text!r} {agent} {path}")
    for f in fails:
        print("NG", f)
    print("self-test:", "NG" if fails else "OK")
    return 1 if fails else 0


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    command = []
    if "--" in argv:
        at = argv.index("--")
        argv, command = argv[:at], argv[at + 1:]
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", default=".", help="案件の一番上")
    ap.add_argument("--run", metavar="名前", help="fetchers の名前。確認が済んでいるときだけ -- の後を回す")
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args(argv)
    if a.self_test:
        return self_test()
    today = datetime.date.today()
    if a.run:
        if not command:
            ap.error("--run には -- と、回すコマンドが要ります")
        return guarded_run(a.root, a.run, command, today)
    return check(a.root, today)


if __name__ == "__main__":
    sys.exit(main())
