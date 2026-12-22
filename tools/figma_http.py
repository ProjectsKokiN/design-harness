#!/usr/bin/env python3
"""Figma の鍵を付けた読み取りを、許可した先・読み取りだけに限る（2026-12-23 新設・#221）。

## なぜ要るか

鍵（`X-Figma-Token`）を付けて通信する所が 2 か所あり、どちらも `urlopen` をそのまま
呼んでいました（`export_frames_rest.py` と `figma_freshness.py`）。にせのサーバーと
にせの値で確かめると、次が起きました（2026-12-23）。

| 起きたこと | なぜ困るか |
|---|---|
| 別の host:port への転送（302）の先にも、鍵が付いたまま送られた | 鍵が Figma でない相手に渡る |
| 鍵の値に改行があると、`ValueError` の文に**鍵の値がそのまま出た** | 鍵がログとセッションの記録に残る |
| 受ける例外が狭く、その文がトレースバックで表に出た | 同上 |

`.env` の行末が CRLF だと、値の末尾に改行が付きます。**珍しい入力ではありません。**

## 何をするか

鍵を付ける通信は、**この道具の `fetch_json()` だけ**が行います。

1. **鍵の値を先に見る。** 空・空白・改行・制御文字・ASCII でない文字があれば止める。
   止めるときの文に、**値も長さも出さない**
2. **通信の直前に先を見る。** `https`・許可したホスト（`api.figma.com`）・`/v1/` の下・
   読み取り（GET）だけ
3. **転送は全部拒否する。** 同じホストへの転送も追わない（鍵を付け直す先を、応答に決めさせない）
4. **例外の文をそのまま出さない。** 失敗は `FigmaHttpError` にまとめ、文には
   種類と HTTP の番号だけを書く。応答の本文も出さない

## 使い方

    figma_http.py --self-test                # にせのサーバー（127.0.0.1）と、にせの値だけで確かめる
    figma_http.py --check-url <URL>          # その先へ鍵を付けて読んでよいか（0=よい / 1=拒否）
    figma_http.py --check-callers            # 鍵を付ける通信が、この道具の外に無いか（0=無い / 1=ある）

## この検査が捕まえないもの

- **許可した先そのものが鍵を漏らすこと**（Figma の側の問題）
- プロキシ（環境変数 `https_proxy`）の先。https は中身を見られませんが、プロキシの設定は見ていません
- `--check-callers` は Python の構文で見ます。文字列を組み立てて呼ぶ書き方・Python 以外の道具は見ません
- 確かめた方法: --self-test（転送・異常な鍵・HTTP エラー・壊れた応答・時間切れで、鍵が出ないこと）
"""
import argparse
import ast
import http.client
import json
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _utf8  # noqa: F401  出力の文字コードで死なない（tools/_utf8.py）

HERE = Path(__file__).resolve().parent

#: 鍵を付けて読んでよいホスト。**足すときは、なぜ足すかをここに書くこと**
ALLOWED_HOSTS = ("api.figma.com",)
#: 読んでよいパスの頭（Figma の REST API）
ALLOWED_PREFIX = "/v1/"
#: 鍵を運ぶヘッダー（個人アクセストークンの方式）
HEADER = "X-Figma-Token"
#: `--check-callers` が見る場所（このリポジトリの根から）
CALLER_DIRS = ("tools", "engine", "shims")
#: この道具の外にあってはいけない名前（通信を自分で始める書き方）
NET_NAMES = ("urlopen", "build_opener", "OpenerDirector", "HTTPConnection", "HTTPSConnection")
#: この道具の外で持ち込んではいけない、通信の外部ライブラリ
NET_MODULES = ("requests", "httpx", "urllib3", "aiohttp")


class FigmaHttpError(RuntimeError):
    """鍵を付けた読み取りを止めた・失敗した。

    **文に、鍵の値・鍵の長さ・元の例外の文・応答の本文を入れません。**
    `kind` は token / refused / redirect / http / timeout / network / body / request / unexpected。
    """

    def __init__(self, kind, message, status=None):
        super().__init__(message)
        self.kind = kind
        self.status = status


class Policy:
    """通信してよい先。**本番は `PRODUCTION` だけ。**ほかは自己試験が、にせのサーバーに向けるために作ります。"""

    def __init__(self, scheme, hosts, ports, prefix, proxies=None):
        self.scheme, self.hosts, self.ports, self.prefix, self.proxies = scheme, tuple(hosts), tuple(ports), prefix, proxies


#: 本番の決まり。ポートは既定（書かない）か 443 だけ。プロキシは環境の設定のまま
PRODUCTION = Policy("https", ALLOWED_HOSTS, (None, 443), ALLOWED_PREFIX)


def check_token(token):
    """鍵の値を見る。だめなら FigmaHttpError（kind=token）。**文に値も長さも出さない。**"""
    if not isinstance(token, str) or not token:
        raise FigmaHttpError("token", "Figma の鍵がありません")
    if any(ch.isspace() or not ("\x21" <= ch <= "\x7e") for ch in token):
        raise FigmaHttpError(
            "token",
            "Figma の鍵の値に、使えない文字（空白・改行・制御文字・ASCII でない文字）があります。"
            "値は表示しません。環境変数を入れ直してください"
            "（`.env` の行末が CRLF だと、値の末尾に改行が付きます）")


def check_request(url, method="GET", policy=PRODUCTION):
    """通信の直前の確認。だめなら FigmaHttpError（kind=refused）。**通信はしません。**"""
    if method != "GET":
        raise FigmaHttpError("refused", "読み取り（GET）ではない要求には、鍵を付けません")
    if not isinstance(url, str) or not url:
        raise FigmaHttpError("refused", "URL がありません")
    if any(ch.isspace() or ch == "\\" or not ("\x21" <= ch <= "\x7e") for ch in url):
        raise FigmaHttpError("refused", "URL に空白・制御文字・ASCII でない文字・逆スラッシュがあります")
    try:
        parts = urllib.parse.urlsplit(url)
        port = parts.port
        host = (parts.hostname or "").lower()
    except ValueError:
        raise FigmaHttpError("refused", "URL が読めません（ホストかポートの書き方）") from None
    if parts.scheme != policy.scheme:
        raise FigmaHttpError("refused", f"{policy.scheme} ではない先には、鍵を付けません")
    if parts.username is not None or parts.password is not None:
        raise FigmaHttpError("refused", "URL に利用者名の欄（@ の前）があります。鍵を付けません")
    if host not in policy.hosts:
        raise FigmaHttpError("refused", f"許可していないホストです: {host or '（空）'}。鍵を付けません")
    if port not in policy.ports:
        raise FigmaHttpError("refused", "許可していないポートです。鍵を付けません")
    segs = parts.path.split("/")
    if not parts.path.startswith(policy.prefix) or ".." in segs or "." in segs or "%" in parts.path:
        raise FigmaHttpError("refused", f"読んでよい場所（{policy.prefix} の下）ではありません。鍵を付けません")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """転送を追わない。**同じホストへの転送も追いません**（行き先を応答に決めさせない）。"""

    def _refuse(self, req, fp, code, msg, headers):
        fp.close()
        raise FigmaHttpError("redirect", f"転送（HTTP {code}）を拒否しました。鍵を付けた要求は、転送先へ送りません",
                             status=code)

    http_error_301 = http_error_302 = http_error_303 = http_error_307 = http_error_308 = _refuse

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # 上の5つを通らない転送の番号が将来増えても、ここで止める
        raise FigmaHttpError("redirect", f"転送（HTTP {code}）を拒否しました。鍵を付けた要求は、転送先へ送りません",
                             status=code)


def _opener(policy):
    handlers = [_NoRedirect()]
    if policy.proxies is not None:
        handlers.append(urllib.request.ProxyHandler(policy.proxies))
    return urllib.request.build_opener(*handlers)


def fetch_json(url, token, timeout, method="GET", _policy=PRODUCTION):
    """鍵を付けて読み、JSON を返す。**鍵を付ける通信は、ここだけです。**

    失敗は全部 FigmaHttpError（RuntimeError の子）。文に鍵・元の例外の文・応答の本文は入りません。
    `_policy` は自己試験が、にせのサーバーへ向けるためだけに使います（`--check-callers` が外での使用を落とします）。
    """
    check_token(token)
    check_request(url, method, _policy)
    try:
        req = urllib.request.Request(url, headers={HEADER: token}, method="GET")
        with _opener(_policy).open(req, timeout=timeout) as r:
            if r.geturl() != url:
                raise FigmaHttpError("redirect", "応答が、頼んだ先と違う場所から返りました。読みません")
            return json.load(r)
    except FigmaHttpError:
        raise
    except urllib.error.HTTPError as e:
        e.close()
        raise FigmaHttpError("http", f"Figma の応答 {e.code}", status=e.code) from None
    except json.JSONDecodeError:
        raise FigmaHttpError("body", "Figma の応答が JSON として読めません（本文は表示しません）") from None
    except TimeoutError:
        raise FigmaHttpError("timeout", f"Figma の応答が {timeout} 秒で返りませんでした") from None
    except urllib.error.URLError as e:
        if isinstance(e.reason, TimeoutError):
            raise FigmaHttpError("timeout", f"Figma の応答が {timeout} 秒で返りませんでした") from None
        raise FigmaHttpError("network", f"Figma に繋がりません（種類: {type(e.reason).__name__}）") from None
    except OSError as e:
        raise FigmaHttpError("network", f"Figma に繋がりません（種類: {type(e).__name__}）") from None
    except (ValueError, http.client.HTTPException) as e:
        # 鍵の値や URL が通信の部品に弾かれた形。**元の文には値が入るので出さない**
        raise FigmaHttpError("request", f"要求を組み立てられません（種類: {type(e).__name__}）") from None
    except Exception as e:   # noqa: BLE001  思わぬ例外の文も、表に出さない
        raise FigmaHttpError("unexpected", f"読み取りに失敗しました（種類: {type(e).__name__}）") from None


def check_callers(root):
    """鍵を付ける通信が、この道具の外に無いかを見る。違反の一覧（[(場所, 行, 何が)]）を返す。"""
    found, seen = [], 0
    for d in CALLER_DIRS:
        for f in sorted((Path(root) / d).glob("*.py")):
            if f.name == Path(__file__).name:
                continue
            seen += 1
            try:
                tree = ast.parse(f.read_text(encoding="utf-8"))
            except (SyntaxError, UnicodeDecodeError):
                found.append((f"{d}/{f.name}", 0, "読めません（構文か文字コード）"))
                continue
            for n in ast.walk(tree):
                name = n.attr if isinstance(n, ast.Attribute) else n.id if isinstance(n, ast.Name) else None
                if name in NET_NAMES:
                    found.append((f"{d}/{f.name}", n.lineno, f"通信を自分で始めています（{name}）"))
                if isinstance(n, ast.alias):       # 別の名前で持ち込む形（import … as …）
                    mod = n.name.split(".")
                    if mod[-1] in NET_NAMES or mod[0] in NET_MODULES:
                        found.append((f"{d}/{f.name}", n.lineno, f"通信の部品を持ち込んでいます（{n.name}）"))
                if isinstance(n, ast.ImportFrom) and (n.module or "").split(".")[0] in NET_MODULES:
                    found.append((f"{d}/{f.name}", n.lineno, f"通信の部品を持ち込んでいます（{n.module}）"))
                if isinstance(n, ast.Constant) and isinstance(n.value, str) and n.value.strip().lower() == HEADER.lower():
                    found.append((f"{d}/{f.name}", n.lineno, f"鍵のヘッダー（{HEADER}）を自分で付けています"))
                if isinstance(n, ast.keyword) and n.arg == "_policy":
                    found.append((f"{d}/{f.name}", n.value.lineno, "通信してよい先の決まり（_policy）を差し替えています"))
    return found, seen


def main(argv=None):
    ap = argparse.ArgumentParser(description="Figma の鍵を付けた読み取りを、許可した先・読み取りだけに限る")
    ap.add_argument("--check-url", metavar="URL", help="その先へ鍵を付けて読んでよいか")
    ap.add_argument("--method", default="GET")
    ap.add_argument("--check-callers", action="store_true", help="鍵を付ける通信が、この道具の外に無いか")
    ap.add_argument("--root", type=Path, default=HERE.parent)
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args(argv)
    if a.self_test:
        return self_test()
    if a.check_url is not None:
        try:
            check_request(a.check_url, a.method)
        except FigmaHttpError as e:
            print(f"拒否: {e}", file=sys.stderr)
            return 1
        print("許可: この先へは、鍵を付けて読めます")
        return 0
    if a.check_callers:
        found, seen = check_callers(a.root)
        if not seen:
            print(f"見る道具が1つもありません: {a.root}", file=sys.stderr)
            return 2
        if found:
            print(f"**鍵を付ける通信が、tools/figma_http.py の外にあります: {len(found)} 件**", file=sys.stderr)
            for where, line, what in found:
                print(f"  {where}:{line}  {what}", file=sys.stderr)
            print("  `figma_http.fetch_json()` を通してください（転送の拒否・先の確認・鍵の値の検査が入ります）",
                  file=sys.stderr)
            return 1
        print(f"鍵を付ける通信は、tools/figma_http.py の中だけです（見た道具 {seen} 本）")
        return 0
    ap.print_help()
    return 2


def self_test():
    """**にせのサーバー（127.0.0.1）と、にせの値だけ**で確かめる。本物の鍵・本物の Figma には触りません。

    **通信する場合は、どれも 127.0.0.1 に向けています。**守りが壊れていても、届くのはにせのサーバーまでです
    （本番の先 `https://api.figma.com/…` を使うのは、通信しない `check_request` の場合だけ）。
    """
    import contextlib
    import io
    import tempfile
    import threading
    import time
    from http.server import BaseHTTPRequestHandler, HTTPServer

    FAKE = "FAKE-TOKEN-not-real-0001"      # にせの値。本物の鍵の形にしていません
    ok = True

    def ck(cond, msg):
        nonlocal ok
        if not cond:
            ok = False
            print(f"self-test NG: {msg}")

    def clean(text):
        """文に、にせの鍵の値（**一部でも**。4字つづきで見る）も、その長さも出ていないか。"""
        part = any(FAKE[i:i + 4] in text for i in range(len(FAKE) - 3))
        return not part and str(len(FAKE)) not in text

    def refused(fn, kind):
        try:
            fn()
        except FigmaHttpError as e:
            return e.kind == kind, str(e)
        except Exception as e:   # noqa: BLE001  ここへ来たら、受け方が狭い
            return False, f"そのまま上がった: {type(e).__name__}"
        return False, "止まらなかった"

    # ── 1. 鍵の値 ─────────────────────────────────────────────────────────
    try:
        check_token(FAKE)
    except FigmaHttpError:
        ck(False, "ふつうの鍵を止めた")
    for label, bad in (("空", ""), ("無い", None), ("文字列でない", 123)):
        hit, text = refused(lambda b=bad: check_token(b), "token")
        ck(hit, f"鍵が{label}のに止めない（{text}）")
    for label, bad in (("途中の空白", "FAKE TOKEN"), ("末尾の改行", FAKE + "\n"), ("末尾の CR", FAKE + "\r"),
                       ("改行とヘッダーの注入", FAKE + "\r\nX-Evil: 1"), ("タブ", FAKE + "\t"), ("先頭の空白", " " + FAKE),
                       ("NUL", FAKE + "\x00"), ("DEL", FAKE + "\x7f"), ("ASCII でない文字", FAKE + "あ"),
                       ("全角の空白", FAKE + "\u3000")):
        hit, text = refused(lambda b=bad: check_token(b), "token")
        ck(hit, f"鍵に{label}があるのに止めない（{text}）")
        # 長さは値ごとに違うので、**数字が1つも無いこと**で見る（長さ・位置・文字コードを出さない）
        ck(clean(text) and not any(c.isdigit() for c in text), f"**鍵に{label}があるときの文に、値か長さが出た**")

    # ── 2. 通信の直前の確認（本番の決まり。通信しない）──────────────────────
    for good in ("https://api.figma.com/v1/files/K?depth=1", "https://api.figma.com:443/v1/files/K/nodes?ids=1:2,3:4",
                 "https://API.FIGMA.COM/v1/files/K"):
        try:
            check_request(good)
        except FigmaHttpError as e:
            ck(False, f"正しい先を止めた: {good}（{e}）")
    for label, bad in (
            ("http", "http://api.figma.com/v1/files/K"), ("別のホスト", "https://evil.example/v1/files/K"),
            ("頭が同じ別のホスト", "https://api.figma.com.evil.example/v1/files/K"),
            ("尻が同じ別のホスト", "https://evilapi.figma.com/v1/files/K"),
            ("@ の前に本物の名前", "https://api.figma.com@evil.example/v1/files/K"),
            ("利用者名つき", "https://user:pw@api.figma.com/v1/files/K"), ("別のポート", "https://api.figma.com:8443/v1/files/K"),
            ("読めないポート", "https://api.figma.com:abc/v1/files/K"), ("/v1/ の外", "https://api.figma.com/v2/files/K"),
            ("上へ戻るパス", "https://api.figma.com/v1/../admin"), ("% で隠したパス", "https://api.figma.com/v1/%2e%2e/admin"),
            ("file", "file:///etc/hosts"), ("ftp", "ftp://api.figma.com/v1/files/K"), ("スキーム無し", "//api.figma.com/v1/files/K"),
            ("逆スラッシュ", "https://api.figma.com\\@evil.example/v1/files/K"), ("改行", "https://api.figma.com/v1/files/K\n"),
            ("空白", "https://api.figma.com/v1/files/K x"), ("IP アドレス", "https://127.0.0.1/v1/files/K"),
            ("壊れた IPv6", "https://[::1/v1/files/K"), ("空", ""), ("文字列でない", None)):
        hit, text = refused(lambda b=bad: check_request(b), "refused")
        ck(hit, f"{label}の先を止めない: {bad!r}（{text}）")
    for m in ("POST", "PUT", "PATCH", "DELETE", "HEAD", "get", ""):
        hit, text = refused(lambda m=m: check_request("https://api.figma.com/v1/files/K", m), "refused")
        ck(hit, f"読み取りでない要求（{m!r}）を止めない（{text}）")

    # ── 3. にせのサーバー ─────────────────────────────────────────────────
    seen = []          # (サーバーの名前, パス, にせの鍵が付いていたか)

    def serve(name, behave):
        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                seen.append((name, self.path, self.headers.get(HEADER) == FAKE))
                code, headers, body = behave(self.path)
                try:
                    self.send_response(code)
                    for k, v in headers.items():
                        self.send_header(k, v)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                except OSError:
                    pass       # 時間切れの試験では、相手が先に切る

            do_POST = do_GET
        s = HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=s.serve_forever, daemon=True).start()
        return s

    good_body = json.dumps({"document": {"name": "にせの応答"}}).encode("utf-8")
    other = serve("別の先", lambda p: (200, {}, good_body))
    target = {"code": 302, "to": None}

    def front_behave(path):
        if path.startswith("/v1/ok"):
            return 200, {}, good_body
        if path.startswith("/v1/redirect"):
            return target["code"], {"Location": target["to"]}, b""
        if path.startswith("/v1/echo"):            # 鍵を本文に書き返すサーバー（エラーの本文を出すと漏れる）
            return int(path.rsplit("/", 1)[1]), {}, ("error: token=" + FAKE).encode("utf-8")
        if path.startswith("/v1/broken"):
            return 200, {}, ("{not json " + FAKE).encode("utf-8")
        if path.startswith("/v1/slow"):
            time.sleep(1.5)
            return 200, {}, good_body
        return 404, {}, b""

    front = serve("Figma のふり", front_behave)
    base = f"http://127.0.0.1:{front.server_port}"
    away = f"http://127.0.0.1:{other.server_port}"
    test = Policy("http", ("127.0.0.1",), (front.server_port,), "/v1/", proxies={})

    try:
        # 3-1. 正常: 読める。鍵は頼んだ先にだけ付く
        seen.clear()
        got = fetch_json(base + "/v1/ok", FAKE, 5, _policy=test)
        ck(got == {"document": {"name": "にせの応答"}}, f"正常な応答が読めない: {got}")
        ck(seen == [("Figma のふり", "/v1/ok", True)], f"正常な読み取りの通信が違う: {seen}")

        # 3-2. 転送: 別の host:port へも、同じホストの別のパスへも、追わない
        for code in (301, 302, 303, 307, 308):
            for label, to in (("別の host:port", away + "/v1/stolen"), ("同じホスト", base + "/v1/ok"), ("相対", "/v1/ok")):
                target.update(code=code, to=to)
                seen.clear()
                hit, text = refused(lambda: fetch_json(base + "/v1/redirect", FAKE, 5, _policy=test), "redirect")
                ck(hit, f"転送（{code}・{label}）を拒否しない（{text}）")
                ck(seen == [("Figma のふり", "/v1/redirect", True)],
                   f"**転送（{code}・{label}）の先へ通信した**: {seen}")
                ck(clean(text), f"転送を拒否した文に、鍵が出た（{code}）")

        # 3-3. HTTP エラー: 番号だけ言う。**鍵を書き返す本文を出さない**
        for code in (400, 403, 404, 429, 500):
            hit, text = refused(lambda c=code: fetch_json(f"{base}/v1/echo/{c}", FAKE, 5, _policy=test), "http")
            ck(hit and str(code) in text, f"HTTP {code} を番号つきで言わない（{text}）")
            ck(FAKE not in text, f"**HTTP {code} の文に、応答の本文（鍵）が出た**")

        # 3-4. 壊れた応答: 本文を出さない
        hit, text = refused(lambda: fetch_json(base + "/v1/broken", FAKE, 5, _policy=test), "body")
        ck(hit, f"壊れた応答を body として止めない（{text}）")
        ck(FAKE not in text, "**壊れた応答の文に、本文（鍵）が出た**")

        # 3-5. 時間切れと、繋がらない先
        hit, text = refused(lambda: fetch_json(base + "/v1/slow", FAKE, 0.3, _policy=test), "timeout")
        ck(hit and "0.3" in text, f"返らない応答を時間切れにしない（{text}）")
        closed = HTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler)
        dead = closed.server_port
        closed.server_close()
        hit, text = refused(lambda: fetch_json(f"http://127.0.0.1:{dead}/v1/ok", FAKE, 5,
                                               _policy=Policy("http", ("127.0.0.1",), (dead,), "/v1/", proxies={})),
                            "network")
        ck(hit and clean(text), f"繋がらない先を network として止めない（{text}）")

        # 3-6. 決まりに合わない先・だめな鍵・読み取りでない要求は、**通信の前に**止まる
        seen.clear()
        hit, text = refused(lambda: fetch_json(away + "/v1/ok", FAKE, 5, _policy=test), "refused")
        ck(hit and not seen, f"許可していないポートへ通信した: {seen}（{text}）")
        hit, text = refused(lambda: fetch_json(base + "/v1/ok", FAKE, 5), "refused")
        ck(hit and not seen, f"**本番の決まりのまま、https でない先へ通信した**: {seen}（{text}）")
        hit, text = refused(lambda: fetch_json(base + "/v1/ok", FAKE + "\n", 5, _policy=test), "token")
        ck(hit and not seen and clean(text) and not any(c.isdigit() for c in text),
           f"だめな鍵のまま通信した・文に値か長さが出た: {seen}")
        hit, text = refused(lambda: fetch_json(base + "/v1/ok", FAKE, 5, method="POST", _policy=test), "refused")
        ck(hit and not seen, f"読み取りでない要求を通信した: {seen}（{text}）")

        # 3-7. 鍵の値の検査が外れても、例外の文に値を出さない（2段目の守り）
        g = globals()
        keep = g["check_token"]
        g["check_token"] = lambda t: None
        try:
            for label, bad in (("改行", FAKE + "\nX-Evil: 1"), ("末尾の CR", FAKE + "\r"), ("ASCII でない文字", FAKE + "あ")):
                seen.clear()
                err = io.StringIO()
                with contextlib.redirect_stderr(err):
                    hit, text = refused(lambda b=bad: fetch_json(base + "/v1/ok", b, 5, _policy=test), "request")
                ck(hit, f"通信の部品が弾いた鍵（{label}）を request として受けない（{text}）")
                ck(clean(text + err.getvalue()) and not any(c.isdigit() for c in text),
                   f"**通信の部品が弾いた鍵（{label}）の値・長さ・位置が、文に出た**")
        finally:
            g["check_token"] = keep
    finally:
        front.shutdown()
        front.server_close()
        other.shutdown()
        other.server_close()

    # ── 4. 入口（--check-url・--check-callers）───────────────────────────
    def run(args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = main(args)
        return rc, out.getvalue() + err.getvalue()

    ck(run(["--check-url", "https://api.figma.com/v1/files/K"])[0] == 0, "--check-url: 正しい先が 0 でない")
    rc, text = run(["--check-url", "https://evil.example/v1/files/K"])
    ck(rc == 1 and "拒否" in text and "evil.example" in text, f"--check-url: 別のホストが 1 でない（rc={rc}）")
    ck(run(["--check-url", "https://api.figma.com/v1/files/K", "--method", "POST"])[0] == 1, "--check-url: POST が 1 でない")
    ck(run([])[0] == 2, "引数なしが 2 でない")

    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        for d in CALLER_DIRS:
            (root / d).mkdir()
        ck(run(["--check-callers", "--root", str(root)])[0] == 2, "--check-callers: 見る道具が 0 本なのに 2 でない")
        (root / "tools" / "figma_http.py").write_text("import urllib.request\nurllib.request.urlopen\n", encoding="utf-8")
        (root / "tools" / "good.py").write_text(
            '"""X-Figma-Token を付ける通信は figma_http に任せる（urlopen は使わない）。"""\n'
            "import figma_http\n\n\ndef get(u, t):\n    return figma_http.fetch_json(u, t, 30)\n", encoding="utf-8")
        rc, text = run(["--check-callers", "--root", str(root)])
        ck(rc == 0 and "1 本" in text, f"--check-callers: 部品を通す道具を落とした・自分を数えた（rc={rc}）: {text}")
        for label, src, want in (
                ("urlopen を呼ぶ", "import urllib.request\n\n\ndef get(u):\n    return urllib.request.urlopen(u)\n", "urlopen"),
                ("from で持ち込む", "from urllib.request import urlopen\n\n\ndef get(u):\n    return urlopen(u)\n", "urlopen"),
                ("別の名前で持ち込む", "from urllib.request import urlopen as u\n\n\ndef get(x):\n    return u(x)\n", "urlopen"),
                ("外部ライブラリを持ち込む", "import requests as rq\n", "requests"),
                ("外部ライブラリから持ち込む", "from httpx import get\n", "httpx"),
                ("opener を作る", "import urllib.request as r\no = r.build_opener()\n", "build_opener"),
                ("http.client を使う", "import http.client\nc = http.client.HTTPSConnection('x')\n", "HTTPSConnection"),
                ("鍵のヘッダーを付ける", "H = {'x-figma-token': 't'}\n", HEADER),
                ("決まりを差し替える", "import figma_http\nfigma_http.fetch_json('u', 't', 3, _policy=None)\n", "_policy")):
            bad = root / "engine" / "bad.py"
            bad.write_text(src, encoding="utf-8")
            rc, text = run(["--check-callers", "--root", str(root)])
            ck(rc == 1 and want in text and "engine/bad.py" in text,
               f"--check-callers: 「{label}」を落とさない（rc={rc}）: {text}")
            bad.unlink()
        (root / "shims" / "broken.py").write_text("def (\n", encoding="utf-8")
        ck(run(["--check-callers", "--root", str(root)])[0] == 1, "--check-callers: 読めない道具を通した")

    print("self-test: " + ("OK" if ok else "NG"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
