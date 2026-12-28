"""公開しない案件の名前と置き場を、このリポジトリの**外**から読む（2026-12-28 新設）。

このリポジトリは公開です。お客さんの案件の名前は書きません（「案件A」のような仮の名前で書く）。
名前の一覧そのものを置いても、ハッシュにして置いても、短い名前は総当たりで読めるので、**一覧は外にだけ**あります。

読む順番:

1. 環境変数 `HARNESS_PRIVATE_NAMES`（中身そのもの。CI の secret 用）
2. 環境変数 `HARNESS_PRIVATE_NAMES_FILE`（ファイルのパス）
3. `~/.config/design-harness/private-names.txt`

書き方（1行に1つ。`#` から始まる行は注釈）:

    ある名前                  # 語。大文字小文字・全角半角・間の空白や - _ . / を無視して探す
    word:abc                  # 短い英字の語。前後に英字が続くときは数えない（別の単語の一部を拾わない）
    issue:ある名前            # Issue とコメントに書く文でだけ止める語（issue:word:abc も可）。ファイルと commit では止めない
    alias:case-a=~/dev/xxx    # 仮の名前の、実在の置き場（duplication.json が使う。探す語には数えない）
"""

import os
import re
import unicodedata
from pathlib import Path
from urllib.parse import unquote

ENV, ENV_FILE = "HARNESS_PRIVATE_NAMES", "HARNESS_PRIVATE_NAMES_FILE"
DEFAULT = "~/.config/design-harness/private-names.txt"
HOWTO = (f"  この機体では {DEFAULT} に、CI では secret の {ENV} に、語の一覧を置いてください\n"
         "  （書き方は tools/_private.py の先頭。**一覧をこのリポジトリに入れてはいけません**）")
#: 語の字の間にあっても無視する物（分かち書き・ファイル名・URL の区切り。見えない字も）
GAP = r"[\s\-_./・\u200b\u200c\u200d\u2060\ufeff]*"


class Unreadable(Exception):
    """一覧が読めない。**「名前は無かった」と読み替えてはいけない。**"""


def _norm(s):
    return unicodedata.normalize("NFKC", s)


def _raw():
    if os.environ.get(ENV, "").strip():
        return os.environ[ENV]
    p = Path(os.environ.get(ENV_FILE) or DEFAULT).expanduser()
    try:
        return p.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as e:
        raise Unreadable(f"公開しない名前の一覧が読めません（{type(e).__name__}）") from e


def pattern(s, whole=False):
    w = re.sub(GAP, "", _norm(s).strip())
    if len(w) < (2 if whole or not w.isascii() else 4):
        return None
    return re.compile(rf"(?<![a-z]){re.escape(w)}(?![a-z])" if whole else GAP.join(map(re.escape, w)), re.I)


def load(issue=False):
    """`(探す形の一覧, {仮の名前: 置き場})`。語が1つも無ければ Unreadable。

    `issue=True` は、Issue とコメントに書く文を見るとき。`issue:` の語も、番号を続けて後ろに足す。
    （2026-12-28 ユーザー確定。原文: 「今後もハーネスのイシューに記表する場合は案件名を書かないような運用にしてください。」）
    """
    words, only, aliases = [], [], {}
    for n, line in enumerate(_raw().splitlines(), 1):
        line = _norm(line).strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("alias:"):
            k, sep, v = line[6:].partition("=")
            if not (k.strip() and sep and v.strip()):
                raise Unreadable(f"一覧の {n} 行目が読めません（alias:仮の名前=置き場 の形で書きます）")
            aliases[k.strip()] = Path(v.strip()).expanduser()
            continue
        to = only if line.startswith("issue:") else words
        line = line.removeprefix("issue:").strip()
        whole = line.startswith("word:")
        rx = pattern(line.removeprefix("word:"), whole)
        if rx is None:
            raise Unreadable(f"一覧の {n} 行目は短すぎます（英字3字以下は word: を付けます）")
        to.append(rx)
    if not words:
        raise Unreadable("公開しない名前の一覧に、語が1つもありません")
    if issue and not only:
        raise Unreadable("公開しない名前の一覧に、Issue で止める語（issue:）が1つもありません")
    return words + (only if issue else []), aliases


def hits(text, words):
    """`[(行, 語の番号)]`。**語そのものは返さない**（出力に書くと、そこから公開される）。"""
    out = set()
    for t in {_norm(text), _norm(unquote(text))}:
        for i, rx in enumerate(words, 1):
            out |= {(t.count("\n", 0, m.start()) + 1, i) for m in rx.finditer(t)}
    return sorted(out)


def mask(text, words):
    """出力してよい形にする（パスや題に名前が入っているとき）。"""
    t = _norm(text)
    if hits(t, words) and not any(rx.search(t) for rx in words):
        return "<伏せました>"            # URL の書き方（%E6…）の中にあった
    for rx in words:
        t = rx.sub("<伏せました>", t)
    return t


def problem(*texts, issue=False, here=()):
    """外に出す文に名前があるか。None = 無い / 文 = 出してはいけない理由。**一覧が読めないときも理由を返す。**

    `here` は、いま居る案件の名前（一覧に足し忘れた案件でも止めるため）。"""
    try:
        words, _ = load(issue)
    except Unreadable as e:
        return f"{e}。名前が無いことを確かめられないので、書きません。\n{HOWTO}"
    words += [rx for rx in map(pattern, here) if rx]
    bad = [f"{k}つ目の文の {ln} 行目（一覧の {i} 番目の語）" for k, t in enumerate(texts, 1) for ln, i in hits(t or "", words)]
    if not bad:
        return None
    return ("公開しない案件の名前が入っています: " + "、".join(bad[:5]) + (f" ほか {len(bad) - 5} 件" if len(bad) > 5 else "")
            + "\n  「ある案件」「案件A」のように書き直してください。どの案件かは、非公開の側に残します")
