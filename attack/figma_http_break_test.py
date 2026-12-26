#!/usr/bin/env python3
"""Figma の鍵を付ける通信の守りを1つずつ壊し、自己試験が落ちることを見る（2026-12-23・#221）。

## なぜ要るか

`mutation_test.py` が潰すのは「落とす」帰り道（`return 1` / `return 2`）だけです。鍵の守りは例外・文の中身・
許可する先の表で出来ているので、そこには映りません。最初の版は、監査が選んだ38通りのうち6通りで
自己試験が落ちませんでした（許可するホストを足す・元の例外の文を出す、など）。
**壊し方の一覧をここに残し、守りを変えたときに同じものを回せるようにします。**

## 使い方

    python3 attack/figma_http_break_test.py              # 全部（写しで行う。このフォルダは変えない）
    python3 attack/figma_http_break_test.py ホスト 転送   # 名前にその字を含むものだけ
    JOBS=8 python3 attack/figma_http_break_test.py       # 並べる数（既定は CPU の数。上限 8）

終了コード: 0=全部落ちた / 1=落ちなかった壊し方がある / 2=壊せない（元の文が1か所でない・壊した文が Python として読めない）・元のままで落ちる

**外への通信は塞いでから回します**（https を、誰も聞いていない 127.0.0.1 へ向ける）。値はどれもにせものです。
「道具が自分で通信する」壊し方で、にせの値が本物の `api.figma.com` に2回届いたことがあります（2026-12-23）。

## この検査が捕まえないもの

- **ここに書いていない壊し方。** 守りを足したら、壊し方も足してください
- 本物の Figma での読み取り（通信しません）
"""
import os
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "tools"))
import _utf8  # noqa: F401,E402  出力の文字コードで死なない（tools/_utf8.py）

H, F, C, R = "figma_http", "export_frames_rest", "export_components_rest", "figma_freshness"
#: 写しに要るフォルダ（`--check-callers` が見る場所と、道具が読むもの）
COPY = ("tools", "engine", "shims", "templates")

REQUEST = 'raise FigmaHttpError("request", f"要求を組み立てられません（種類: {type(e).__name__}）") from None'
BROKEN = 'raise FigmaHttpError("broken", f"Figma の応答が途中で切れたか、壊れています（種類: {type(e).__name__}）") from None'
UNEXPECTED = 'raise FigmaHttpError("unexpected", f"読み取りに失敗しました（種類: {type(e).__name__}）") from None'
NETWORK = 'raise FigmaHttpError("network", f"Figma に繋がりません（種類: {type(e.reason).__name__}）") from None'
NETWORK_OS = 'raise FigmaHttpError("network", f"Figma に繋がりません（種類: {type(e).__name__}）") from None'
HTTP = '        e.close()\n        raise FigmaHttpError("http", f"Figma の応答 {e.code}", status=e.code) from None'
BODY = ('        except ValueError:      # JSON でない・文字コードが違う（UnicodeDecodeError も ValueError の子）\n'
        '            raise FigmaHttpError("body", "Figma の応答が JSON として読めません（本文は表示しません）") from None')
KEY_TEXT = '            "Figma の鍵の値に、使えない文字（空白・改行・制御文字・ASCII でない文字）があります。"'
KEY_TEST = '    if any(ch.isspace() or not ("\\x21" <= ch <= "\\x7e") for ch in token):'
CHECKS = "    check_token(token)\n    check_request(url, method, _policy)\n"
HOST = "    if host not in policy.hosts:"
REDIRECTS = "    http_error_301 = http_error_302 = http_error_303 = http_error_307 = http_error_308 = _refuse\n"
PATHS = '    if not parts.path.startswith(policy.prefix) or ".." in segs or "." in segs or "%" in parts.path:'
LATER = ('        return self.kind in ("timeout", "network", "broken") or (\n'
         '            self.kind == "http" and self.status is not None and (self.status == 429 or 500 <= self.status <= 599))')
FRAMES_GET = "        return figma_http.fetch_json(url, tok or token(), NET_TIMEOUT)"
FRESH_GET = "        return figma_http.fetch_json(url, token, NET_TIMEOUT)"
FRESH_FIX = ("            print('  **鮮度を確かめられませんでした。**回線の問題ではありません。上の理由を直してください。',\n"
             "                  file=sys.stderr)\n        raise SystemExit(2)")
CLOSED = "        with figma_http.closed_network():   # にせの鍵が、環境のプロキシへ向かわないように\n            return self_test()\n"
OPEN = "        return self_test()\n"

#: (名前, 壊す道具, 元の文, 壊した文)。元の文は**1か所だけ**に当たること
CASES = [
    # ── 鍵の値
    ("鍵の値: 検査しない", H, KEY_TEST, "    if False:"),
    ("鍵の値: 空白だけ見る", H, KEY_TEST, "    if any(ch.isspace() for ch in token):"),
    ("鍵の値: 空を通す", H, "    if not isinstance(token, str) or not token:", "    if False:"),
    ("鍵の値: 文に長さを出す", H, KEY_TEXT, KEY_TEXT.replace('"Figma の鍵の値', 'f"Figma の鍵の値（{len(token)} 字）')),
    ("鍵の値: 文に先頭の4字を出す", H, KEY_TEXT, KEY_TEXT.replace('"Figma の鍵の値', 'f"Figma の鍵の値（{token[:4]}…）')),
    ("鍵の値: 読む前に検査を呼ばない", H, CHECKS, "    check_request(url, method, _policy)\n"),
    # ── 通信してよい先
    ("先: 読む前に確かめを呼ばない", H, CHECKS, "    check_token(token)\n"),
    ("先: 確かめを丸ごと外す", H, '    if method != "GET":\n', '    return\n    if method != "GET":\n'),
    ("先: 読み取り（GET）以外も通す", H, '    if method != "GET":\n', "    if False:\n"),
    ("先: 空白・逆スラッシュを通す", H, '    if any(ch.isspace() or ch == "\\\\" or not ("\\x21" <= ch <= "\\x7e") for ch in url):', "    if False:"),
    ("先: https でなくても通す", H, "    if parts.scheme != policy.scheme:", "    if False:"),
    ("先: 利用者名の欄を見ない", H, "    if parts.username is not None or parts.password is not None:", "    if False:"),
    ("先: ホストを見ない", H, HOST, "    if False:"),
    ("先: ホストを頭の一致で見る", H, HOST, "    if not any(host.startswith(h) for h in policy.hosts):"),
    ("先: ホストを末尾の一致で見る", H, HOST, "    if not any(host.endswith(h) for h in policy.hosts):"),
    ("先: 許可するホストに www.figma.com を足す", H, 'ALLOWED_HOSTS = ("api.figma.com",)', 'ALLOWED_HOSTS = ("api.figma.com", "www.figma.com")'),
    ("先: 許可するホストに figma.com を足す", H, 'ALLOWED_HOSTS = ("api.figma.com",)', 'ALLOWED_HOSTS = ("api.figma.com", "figma.com")'),
    ("先: ポートを見ない", H, "    if port not in policy.ports:", "    if False:"),
    ("先: 本番でも 8443 番を許す", H, "ALLOWED_HOSTS, (None, 443), ALLOWED_PREFIX)", "ALLOWED_HOSTS, (None, 443, 8443), ALLOWED_PREFIX)"),
    ("先: /v1/ の外も通す", H, PATHS, PATHS.replace("not parts.path.startswith(policy.prefix) or ", "")),
    ("先: 上へ戻るパスを通す", H, PATHS, PATHS.replace(' or ".." in segs or "." in segs', "")),
    ("先: % で隠したパスを通す", H, PATHS, PATHS.replace(' or "%" in parts.path', "")),
    # ── 転送・プロキシ・待ち時間
    ("転送: 追う", H, "    handlers = [_NoRedirect()]", "    handlers = []"),
    ("転送: 307・308 だけ追う", H, REDIRECTS + "\n    def redirect_request(self, req, fp, code, msg, headers, newurl):\n",
     "    http_error_301 = http_error_302 = http_error_303 = _refuse\n\n"
     "    def redirect_request(self, req, fp, code, msg, headers, newurl):\n        if code in (307, 308):\n"
     "            return super().redirect_request(req, fp, code, msg, headers, newurl)\n"),
    ("転送: 応答の場所が頼んだ先と同じかを見ない", H, "            if r.geturl() != url:", "            if False:"),
    ("プロキシ: 本番で環境の設定を使わない", H, "    if policy.proxies is not None:\n        handlers.append(urllib.request.ProxyHandler(policy.proxies))",
     "    handlers.append(urllib.request.ProxyHandler(policy.proxies or {}))"),
    ("プロキシ: 自己試験の決まりでも環境の設定を使う", H, "    if policy.proxies is not None:", "    if False:"),
    ("待ち時間: 上限を通信に渡さない", H, ".open(req, timeout=timeout) as r:", ".open(req) as r:"),
    # ── 失敗の文
    ("文: HTTP エラーの本文を出す", H, HTTP, HTTP.replace("        e.close()\n", "").replace('{e.code}"', '{e.code}: {e.read()}"')),
    ("文: HTTP エラーの元の文を出す", H, HTTP, HTTP.replace('{e.code}"', '{e.code}: {e}"')),
    ("文: HTTP エラーの元の例外を隠さない", H, HTTP, HTTP.replace(" from None", " from e")),
    ("文: 壊れた応答の本文を出す", H, BODY, BODY.replace('"Figma の応答が JSON として読めません（本文は表示しません）"', 'f"Figma の応答が JSON として読めません: {body}"')),
    ("文: 文字コードの違う応答を body として受けない", H, BODY, BODY.replace("except ValueError:", "except json.JSONDecodeError:")),
    ("文: 時間切れの元の例外を隠さない", H, '    except TimeoutError:\n        raise FigmaHttpError("timeout", f"Figma の応答が {timeout} 秒で返りませんでした") from None',
     '    except TimeoutError as e:\n        raise FigmaHttpError("timeout", f"Figma の応答が {timeout} 秒で返りませんでした") from e'),
    ("文: 繋がらないときに元の文を出す", H, NETWORK, NETWORK.replace("（種類: {type(e.reason).__name__}）", ": {e}")),
    ("文: 繋がらないときの元の例外を隠さない", H, NETWORK, NETWORK.replace(" from None", " from e")),
    ("文: 切られたときに元の文を出す", H, NETWORK_OS, NETWORK_OS.replace("（種類: {type(e).__name__}）", ": {e}")),
    ("文: 切られたときの元の例外を隠さない", H, NETWORK_OS, NETWORK_OS.replace(" from None", " from e")),
    ("文: 要求の失敗に元の文を出す", H, REQUEST, REQUEST.replace("（種類: {type(e).__name__}）", ": {e}")),
    ("文: 要求の失敗の元の例外を隠さない", H, REQUEST, REQUEST.replace(" from None", " from e")),
    ("文: 要求の失敗を受けない", H, "    except (ValueError, http.client.InvalidURL) as e:", "    except http.client.InvalidURL as e:"),
    ("文: 途中で切れた応答に元の文を出す", H, BROKEN, BROKEN.replace("（種類: {type(e).__name__}）", ": {e.args}")),
    ("文: 途中で切れた応答の元の例外を隠さない", H, BROKEN, BROKEN.replace(" from None", " from e")),
    ("文: 途中で切れた応答を、要求のせいにする", H, "    except (ValueError, http.client.InvalidURL) as e:", "    except (ValueError, http.client.HTTPException) as e:"),
    ("文: 思わぬ例外の元の文を出す", H, UNEXPECTED, UNEXPECTED.replace("（種類: {type(e).__name__}）", ": {e}")),
    ("文: 思わぬ例外の元の例外を隠さない", H, UNEXPECTED, UNEXPECTED.replace(" from None", " from e")),
    ("文: 途中で切れた応答を「直せる失敗」と言う", H, LATER, LATER.replace(', "broken"', "")),
    ("文: 回数の制限（429）を「直せる失敗」と言う", H, LATER, LATER.replace("self.status == 429 or ", "")),
    ("文: 500 番台を「直せる失敗」と言う", H, LATER, LATER.replace(" or 500 <= self.status <= 599", "")),
    ("文: 404 も「時間を置けば通る」と言う", H, LATER, LATER.replace("500 <= ", "404 <= ")),
    # ── 自己試験のあいだ、外を塞ぐ
    ("塞ぐ: 環境のプロキシを外さない", H, "        for k in keep:\n            del os.environ[k]\n        os.environ.update(http_proxy=DEAD_PROXY, https_proxy=DEAD_PROXY, no_proxy=\"127.0.0.1\")\n", ""),
    ("塞ぐ: 127.0.0.1 もプロキシへ向ける", H, ', no_proxy="127.0.0.1")', ")"),
    ("塞ぐ: 外をどこも塞がない", H, 'http_proxy=DEAD_PROXY, https_proxy=DEAD_PROXY, no_proxy="127.0.0.1"', 'no_proxy="*"'),
    ("塞ぐ: 終わっても環境変数を戻さない", H, "            del os.environ[k]\n        os.environ.update(keep)\n\n\ndef network_is_closed", "            pass\n\n\ndef network_is_closed"),
    ("塞ぐ: 画面の書き出しの自己試験で塞がない", F, CLOSED, OPEN),
    ("塞ぐ: 部品の書き出しの自己試験で塞がない", C, CLOSED, OPEN),
    ("塞ぐ: 鮮度の自己試験で塞がない", R, CLOSED, OPEN),
    # ── --check-callers
    ("外の通信の検査: urlopen などの名前を見ない", H, "                if name in NET_NAMES:", "                if False:"),
    ("外の通信の検査: 別の名前での持ち込みを見ない", H, "                    if mod[-1] in NET_NAMES or mod[0] in NET_MODULES:", "                    if mod[0] in NET_MODULES:"),
    ("外の通信の検査: 外部ライブラリを見ない", H, "                    if mod[-1] in NET_NAMES or mod[0] in NET_MODULES:", "                    if mod[-1] in NET_NAMES:"),
    ("外の通信の検査: 鍵のヘッダーを見ない", H, "n.value.strip().lower() == HEADER.lower():", "False:"),
    ("外の通信の検査: 決まりの差し替えを見ない", H, '                if isinstance(n, ast.keyword) and n.arg == "_policy":', "                if False:"),
    # ── 使う側
    ("画面の書き出し: 待ち時間の上限を渡さない", F, FRAMES_GET, FRAMES_GET.replace("NET_TIMEOUT", "None")),
    ("画面の書き出し: 自分で通信する", F, FRAMES_GET, "        import urllib.request as _u\n        return json.load(_u.urlopen(_u.Request(url, headers={'X-Figma-Token': tok or token()}), timeout=5))"),
    ("画面の書き出し: 失敗の文に鍵を足す", F, '        raise RuntimeError(f"{e}: {path}") from None', '        raise RuntimeError(f"{e}: {path} {tok or token()}") from None'),
    ("部品の書き出し: 入口が失敗を受けない", C, "    except (RuntimeError, OSError, json.JSONDecodeError, KeyError) as e:", "    except (OSError, json.JSONDecodeError, KeyError) as e:"),
    ("鮮度: 待ち時間の上限を渡さない", R, FRESH_GET, FRESH_GET.replace("NET_TIMEOUT", "None")),
    ("鮮度: 自分で通信する", R, FRESH_GET, "        import urllib.request as _u\n        return json.load(_u.urlopen(_u.Request(url, headers={'X-Figma-Token': token}), timeout=5))"),
    ("鮮度: 失敗を 2 で止めない", R, FRESH_FIX, FRESH_FIX.replace("raise SystemExit(2)", "return {}")),
    ("鮮度: 失敗の文に鍵を足す", R, "            print(f'Figma を読めませんでした: {e}', file=sys.stderr)\n            print('  **鮮度を確かめられませんでした。**回線の問題",
     "            print(f'Figma を読めませんでした: {e} {token}', file=sys.stderr)\n            print('  **鮮度を確かめられませんでした。**回線の問題"),
    ("鮮度: 直せない失敗に「直してください」と言う", R, "        elif e.later:", "        elif False:"),
]
#: 壊した道具ごとに回す自己試験（部品を壊したら、使う側も見る）
TESTS = {H: (H, F, C, R), F: (F, C), C: (C,), R: (R,)}


def closed_env():
    """外への通信を塞いだ環境。鍵は渡さない。"""
    env = {k: v for k, v in os.environ.items()
           if not k.lower().endswith("_proxy") and k not in ("FIGMA_TOKEN", "FIGMA_API_TOKEN")}
    return dict(env, https_proxy="http://127.0.0.1:9", PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")


def try_out(box, tests):
    """(落ちた理由 か None)。最初に落ちた所で止める。"""
    runs = [[f"tools/{t}.py", "--self-test"] for t in tests] + [["tools/figma_http.py", "--check-callers"]]
    for cmd in runs:
        try:
            r = subprocess.run([sys.executable, *cmd], cwd=str(box), env=closed_env(), capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=120)
        except subprocess.TimeoutExpired:
            return f"{cmd[0]}: 120 秒で返らない"
        if r.returncode:
            lines = [x.strip() for x in (r.stdout + r.stderr).splitlines() if x.strip()]
            hit = [x for x in lines if ("NG" in x or "✗" in x or "NG:" in x) and x != "self-test: NG"] or lines[-1:] or ["（出力なし）"]
            return f"{cmd[0]} {cmd[1]}: {hit[0][:110]}"
    return None


def one(case, tmp, i):
    name, tool, old, new = case
    box = Path(tmp) / str(i)
    for d in COPY:
        if (ROOT / d).is_dir():
            shutil.copytree(ROOT / d, box / d, ignore=shutil.ignore_patterns("__pycache__", "node_modules"))
    if old is not None:
        p = box / "tools" / f"{tool}.py"
        src = p.read_text(encoding="utf-8")
        if src.count(old) != 1 or old == new:
            return name, None, f"元の文が {src.count(old)} か所に当たる" if old != new else "壊した文が元と同じ"
        # **構文の誤りで落ちたのは、守りが効いたからではない**（#258）
        try:
            compile(src.replace(old, new), p.name, "exec")
        except SyntaxError as e:
            shutil.rmtree(box, ignore_errors=True)
            return name, None, f"壊した文が Python として読めない（{e.msg}）"
        p.write_text(src.replace(old, new), encoding="utf-8", newline="\n")
    why = try_out(box, TESTS[tool])
    shutil.rmtree(box, ignore_errors=True)
    return name, why is not None, why


def main():
    want = sys.argv[1:]
    cases = [c for c in CASES if not want or any(w in c[0] for w in want)]
    if not cases:
        print(f"当てはまる壊し方がありません: {want}", file=sys.stderr)
        return 2
    jobs = int(os.environ.get("JOBS") or min(8, os.cpu_count() or 2))
    with tempfile.TemporaryDirectory() as tmp:
        _, fell, why = one(("元のまま", H, None, None), tmp, "base")
        if fell:
            print(f"**元のままで自己試験が落ちます。壊す前に直してください**: {why}", file=sys.stderr)
            return 2
        if one(("構文の誤り", H, HOST, "    if ("), tmp, "syntax")[1] is not None:
            print("**構文の誤りを「落ちた（守れている）」と数えます。**この道具の数え方を直してください", file=sys.stderr)
            return 2
        with ThreadPoolExecutor(jobs) as ex:
            results = list(ex.map(lambda t: one(t[1], tmp, t[0]), enumerate(cases)))
    stuck = [(n, w) for n, fell, w in results if fell is None]
    missed = [n for n, fell, _ in results if fell is False]
    for name, fell, why in results:
        print(f"  {'壊せない' if fell is None else '落ちた' if fell else '**落ちなかった**'} | {name} | {why or ''}")
    print(f"鍵の守りを {len(results)} 通り壊しました: 落ちた {len(results) - len(stuck) - len(missed)}"
          f" / 落ちなかった {len(missed)} / 壊せない {len(stuck)}")
    if stuck:
        print("**壊せない壊し方があります。**道具の文が変わったら、この一覧も直してください", file=sys.stderr)
        return 2
    return 1 if missed else 0


if __name__ == "__main__":
    sys.exit(main())
