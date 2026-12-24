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
  書いてあれば、外していても落とします**
- **禁じられているときは、そのつど本人に聞く**（2026-12-23 ユーザー確定「そのつど本人に聞く」）。
  本人が行くと答えたら `answers` に日付と原文を書く。**効くのはその日だけ**

## 行き先の照らし方

道具のコードと、その道具が読み込む・呼ぶ案件の中の道具に書かれた `https://…` を、**点検でも `--run` でも**台帳と照らします。

- 書いてある情報源（`sources`）に無いサイトなら、点検は 1、`--run` は回さずに 2
- 台帳の `paths` の外なら、同じ。`/robots.txt` と、台帳に書いた規約の頁だけは別
- **場所までは読めないとき**（`BASE + path`・引数や設定から受け取る）は、「照らしていない」と道具の名前で出します。
  終了コードは変えないので、出ている名前は人が読んでください
- `--run` は、`--` の後のコマンドに書かれたアドレスも照らします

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
- 文字をつないで作った行き先・設定や引数から受け取る行き先（照らしていない道具として名前を出します）
- `https://` の無い行き先・取りに行った先からの転送・ページの中のリンクをたどる分
- 全部の部品の名前を変数で組んだ呼び出し（`"$TOOL"` だけ）。ファイル名が書いてあれば、`cd` の後や Python からでも見ます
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
from _submodules import is_inside, submodule_paths  # noqa: E402

LEDGER = "design/sources.json"
SCRIPTS = {".py", ".sh", ".mjs", ".cjs", ".js", ".ts", ".tsx", ".jsx", ".rb"}
# 通信する書き方。広めに取る（当たりすぎは notSources に理由を書いて外せる）
FETCH = re.compile(
    r"urllib\.request|urlopen\(|http\.client|\brequests\.(?:get|post|head|Session|request)|\bhttpx\b"
    r"|\baiohttp\b|\.goto\(|\bfetch\(|\baxios\b|\bgot\(|https?\.(?:get|request)\(|Net::HTTP|open-uri"
    r"|^\s*(?:from|import)\s+(?:requests|httpx|aiohttp|urllib3)\b|from\s+urllib\s+import\s.*\brequest\b"
    r"|(?:^|[\s'\"(;|&])(?:curl|wget)(?=[\s'\"])", re.M)
HOST = re.compile(r"https?://([A-Za-z0-9.-]+\.[A-Za-z]{2,})")
ADDRESS = re.compile(r"https?://([A-Za-z0-9.-]+\.[A-Za-z]{2,})(?::\d+)?([^\s\"'`<>\\]*)", re.I)
#: アドレスの中の、回すときに決まる部分
FILLED_LATER = re.compile(r"[{$*]|%[sd(]")
#: 行き先を外から受け取る書き方
GIVEN = re.compile(r"\bsys\.argv\b|\bargparse\b|\bprocess\.(?:argv|env)\b|\bos\.(?:environ|getenv)\b|\$[1@*{]")
CALLS = re.compile(r"\bsubprocess\b|\bos\.(?:system|exec|spawn|popen)|\bspawn(?:Sync)?\(|\bexec\w*\(|\bfork\(|\brunpy\b")
OLD_DAYS = 180
HERE = re.compile(r"\blocalhost\b|\b127\.0\.0\.1\b|\[::1\]")
LOCAL = re.compile(r"(?:^|\.)(?:localhost|local|test|invalid|example)$")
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


def code_only(text):
    """行ごとのコメントを落とす（説明の中の URL を行き先と数えないため）。"""
    return "\n".join(x for x in text.splitlines() if not re.match(r"\s*(?:#|//|\*(?!\S*\())", x))


def hosts_in(text):
    found = {h.lower() for h in HOST.findall(NAMESPACES.sub("", code_only(text)))}
    return {h for h in found if not LOCAL.search(h)}


def is_script(root, f):
    """道具か。拡張子が無くても、1行目に回し方（#!）があれば道具。"""
    if Path(f).suffix:
        return Path(f).suffix.lower() in SCRIPTS
    with open(root / f, "rb") as h:
        return h.read(2) == b"#!"


class Code:
    """案件の中の道具と、その道具が読み込む・呼ぶ道具。"""

    def __init__(self, root, files):
        self.root = root
        self.text = {f: (root / f).read_text(encoding="utf-8", errors="replace") for f in files if is_script(root, f)}
        self.code = {f: code_only(t) for f, t in self.text.items()}
        self.hosts = {f: hosts_in(t) for f, t in self.text.items()}
        self._uses, self.by_name = {}, {}
        for f in self.text:
            self.by_name.setdefault(Path(f).name, []).append(f)

    def uses(self, f):
        """f に名前が書いてある、ほかの道具。"""
        if f in self._uses:
            return self._uses[f]
        code, here = self.code.get(f) or code_only(self.text[f]), Path(f).parent
        out = {g for w in set(re.findall(r"[\w.-]+\.\w+", code)) & self.by_name.keys() for g in self.by_name[w] if same_file(code, w, g)}
        if f.endswith(".py"):
            mods = [m for a, b in re.findall(r"^\s*(?:from\s+([\w.]+)\s+import|import\s+([\w., ]+))", code, re.M)
                    for m in re.split(r"[,\s]+", a or b) if m]
            out |= {g for m in mods for g in ((here / (m.strip(".").replace(".", "/") + ".py")).as_posix(),) if g in self.text}
        else:                                    # 拡張子を書かない読み込み
            for w in re.findall(r"(?:from|import|require)\s*\(?\s*[\"'](\.[^\"']+)[\"']", code):
                stem = posixpath.normpath((here / w).as_posix())
                out |= {stem + x for x in SCRIPTS if stem + x in self.text}
        self._uses[f] = out - {f}
        return self._uses[f]

    def reach(self, f):
        """f と、f から届く道具。"""
        seen, todo = [], [f]
        while todo:
            g = todo.pop()
            if g in seen or g not in self.text or Path(g).name == Path(__file__).name:
                continue
            seen.append(g)
            todo += sorted(self.uses(g))
        return seen


def same_file(text, name, path):
    """text に書いてある name が、path を指しうるか。フォルダまで書いてあって違えば、別の同じ名前の物。"""
    for m in re.finditer(r"(?<![\w-])" + re.escape(name) + r"(?![\w-])", text):
        token = re.search(r"[^\s\"'`(),;=]*$", text[max(0, m.start() - 300):m.start()])[0] + name
        t = re.sub(r"^(?:\.{1,2}/)+", "", token)
        if "$" in t or "{" in t or path == t or path.endswith("/" + t) or t.endswith("/" + path):
            return True
    return False


def find_fetchers(code):
    """{道具: 行き先のホスト}・手元のサーバーだけへ行く道具を返す。"""
    out, near = {}, []
    for f in code.text:
        text = code.code[f]
        if FETCH.search(text):
            hosts = {h for g in code.reach(f) for h in code.hosts[g]}
            if not hosts and HERE.search(text):
                near.append(f + ("（行き先を外からも受け取る）" if GIVEN.search(text) else ""))
            else:
                out[f] = hosts
    return out, near


def astray(texts, sources, skip):
    """（台帳から外れた行き先, 照らせなかった行き先）。texts は {名前: 中身}、sources はその道具の情報源。"""
    bad, dim, read = [], [], False
    for name, text in texts.items():
        code = NAMESPACES.sub("", code_only(text))
        for host, rest in dict.fromkeys(ADDRESS.findall(code)):
            host = host.lower()
            if LOCAL.search(host) or host in skip:
                continue
            read = True
            mine = [s for s in sources if s["host"].lower() == host]
            if not mine:
                bad.append(f"{name} が、書いてある情報源に無いサイトへ行きます: {host}")
                continue
            cut = FILLED_LATER.search(rest)
            path = urllib.parse.unquote(re.split(r"[?#]", rest[:cut.start()] if cut else rest)[0].rstrip(").,;]"))
            if "/.." in path:
                path = posixpath.normpath(path)
            allow = [str(p) for s in mine for p in (s.get("paths") if isinstance(s.get("paths"), list) else [])]
            terms = {urllib.parse.urlsplit(str((s.get("terms") or {}).get("url") or "")).path for s in mine
                     if isinstance(s.get("terms"), dict)}
            if not allow or path == "/robots.txt" or (path and path in terms) or any(path.startswith(p) for p in allow):
                continue
            if any(p.startswith(path) for p in allow):   # `BASE = "https://…"` の後に足す形。どこへ行くかは読めない
                away = [w for w in dict.fromkeys(re.findall(r"[\"'`](/[^\s\"'`]*)", code))
                        if not any(w.startswith(p) or p.startswith(w) for p in allow)]
                dim.append(f"{name} の https://{host}{path} の先（paths は {', '.join(allow)}）"
                           + (f"。コードに paths の外の字があります: {', '.join(away[:5])}" if away else ""))
            else:
                bad.append(f"{name} が、{host} の paths（{', '.join(allow)}）の外へ行きます: {path}")
    if not read:
        dim.append(f"{next(iter(texts))} の行き先（アドレスがコードに書いてありません）")
    return list(dict.fromkeys(bad)), list(dict.fromkeys(dim))


def direct_calls(root, files, scripts, code):
    """検査の入口・CI・package.json・ほかの道具で、`--run` を通さずに取得の道具を呼ぶ行。"""
    out = []
    for f in files:
        p = Path(f)
        entry = (p.suffix == ".sh" or p.name in ("package.json", "Makefile")
                 or f.startswith(".github/workflows/") or f.startswith(".githooks/"))
        if not entry and not (f in code.text and CALLS.search(code.code[f])):
            continue
        text = (root / f).read_text(encoding="utf-8", errors="replace")
        for s in scripts:
            for m in re.finditer(r"(?<![\w-])" + re.escape(Path(s).name) + r"(?![\w-])", text) if f != s else ():
                start = text.rfind("\n", 0, m.start()) + 1
                end = text.find("\n", m.end())
                line = text[start:end if end >= 0 else len(text)]
                # 呼び出しが何行かに分かれていても、手前に --run があれば通している
                before = re.split(r"[;&|](?!\s*\\?\n)|\n\s*\n|(?<!\\)\n(?=\S)", text[max(0, m.start() - 400):m.start()])[-1]
                if line.lstrip().startswith(("#", "//", "*")) or not same_file(line, Path(s).name, s) \
                        or re.search(r"source_permission_check\.py[\s\S]*--run\b", before):
                    continue
                out.append(f"{f}:{text.count(chr(10), 0, m.start()) + 1} が {s} を --run を通さずに呼んでいます")
    return list(dict.fromkeys(out))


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
    (found, near), seen = find_fetchers(code), len(code.text)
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
            wrong, dark = astray({g: code.text[g] for g in code.reach(f)}, list(mine.values()), skip)
            bad += [w for w in wrong if "paths" in w or f not in found]    # 残りのサイトの違いは、下で言う
            dim += dark
        elif (root / f).is_file():
            dim.append(f"{f}（道具として読めないファイルです。git に無いか、拡張子を知りません）")
    for f, hosts in found.items():
        out = hosts - skip - {s["host"].lower() for s in declared.get(f, {}).values()}
        new = sorted(out - known)
        if new:
            bad.append(f"{f} が、台帳に無いサイトへ行きます: {', '.join(new)}")
        old = sorted(out & known)
        if old:
            bad.append(f"{f} が {', '.join(old)} へ行きますが、fetchers に載っていません" if f not in declared
                       else f"{f} が {', '.join(old)} へ行きますが、fetchers の sources に書いてありません")
        hit = [g for g in globs if fnmatch.fnmatch(f, g)] if not hosts else []
        for g in hit:
            globs[g] += 1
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
            print(f"行き先を読まない: {n['script']}（{globs[n['script']]} 本・{n['why']}）")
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
            if not any((root / c).resolve() == here for c in command):
                why.append(f"コマンドが、台帳の道具（{f['script']}）を呼んでいません")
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
                    code.text[f["script"]] = here.read_text(encoding="utf-8", errors="replace")
                wrong, dark = astray({g: code.text[g] for g in code.reach(f["script"])} or {f["script"]: ""}, mine, skip)
                more, _ = astray({"コマンド": " ".join(command)}, mine, skip)
                why += wrong + more
                for x in dark:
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
            ("呼んだ先の道具が、台帳に無いサイトへ行く", {**goes(docs, "R = 'lib/real.py'"), "lib/real.py": f"U = '{other}'\n"}, ["lib/real.py が、書いてある"]),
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
    base = goes("https://www.site-a.jp", "P = U + '/private/'")
    for kw, want in (({}, 0), ({"run": go}, 7)):
        case("場所を後から足す", want, ["**照らしていません**: get.py の https://www.site-a.jp の先", "外の字があります: /private/"], files=base, **kw)
        case("行き先を外から受け取る", want, ["**照らしていません**: get.py の行き先"], files={"get.py": "import requests, sys\nU = sys.argv[1:]\nsys.exit(7)\n"}, **kw)
    # 道具の見つけ方・呼び方
    for label, f, body in (("別の名前で読み込む", "b.py", f"import requests as rq\nrq.get('{other}')\n"), ("関数だけ読み込む", "b.py", f"from requests import get\nget('{other}')\n"),
                           ("拡張子の無い道具", "bin/b", f"#!/bin/sh\ncurl {other}\n")):
        case(label, 1, ["台帳に無いサイトへ行きます: www.site-b.jp"], files={f: body})
    case("手元の字があっても、外から受け取る", 0, ["m.mjs（行き先を外からも受け取る）"], files={"m.mjs": "const u = process.argv[2] ?? 'http://localhost:1'\nawait page.goto(u)\n"})
    deep = {**led, "fetchers": [{"name": "docs", "script": "t/get.py", "sources": ["ex"]}]}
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
    case("別の道具を回そうとした", 2, ["呼んでいません"], run=[sys.executable, "r.txt"], files=quiet)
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
