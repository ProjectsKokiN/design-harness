#!/usr/bin/env python3
"""受信箱（MACHINE_TASKS.md）の節を、regex を手で書かずに足す・完了にする・対象の commit を確かめる
（2026-09-05 新設・#69 / #71）。

## なぜ要るか

- **#69**: 依頼を完了にしてアーカイブへ移す操作の副作用で、受信箱が 3 回 33 行まで削られた。
  3 台とも同じ形で壊した（節を編集する道具が無く、毎回 regex を手で書いていた）
- **#71**: 依頼に「どの commit に対するものか」が無く、直す前の版が 2 回配布された。
  受け取った機体は「いまの main」で作るしかなく、想定した版かを確かめる手段が無かった

## 使い方（案件のルートで）

    # 依頼を足す（見出し・索引・対象の commit を機械が書く）
    python3 tools/inbox_tool.py --add --to "Mac mini / Windows" --title "要件" --body 本文.md

    # 依頼を完了にしてアーカイブへ移す（見出しを [完了] にし、索引の行も消す。**消さずに移す**）
    python3 tools/inbox_tool.py --complete "要件の一部"

    # 受け取る側: 自分の HEAD が依頼の対象より古くないか（古ければ取り込んでから作る）
    python3 tools/inbox_tool.py --check-target
    python3 tools/inbox_tool.py --check-target --require-for "ビルド|APK|TestFlight|配布"   # ビルドの依頼に対象が無ければ落とす

## 書式（2通り）

**案件の受信箱**（依頼はその案件の話）:

    ## YYYY-MM-DD 宛先: <宛先> [未対応|完了] — 要件
    対象の commit: main@<sha>（この依頼を書いたときの main）
    …本文…

**横断の受信箱**（`machine-relay`。依頼は別のリポジトリの話・2026-09-06・#88）:

    ## YYYY-MM-DD 宛先: <宛先> [未対応|完了] — 要件
    対象: <リポジトリ名>@<sha>

後者は `~/dev/<リポジトリ名>` を探して**そちらの HEAD と比べます**。
**「いま居るリポジトリ」で比べると、受信箱自身の sha を見て黙って通ります**
（#71 と同じ穴が横断の受信箱で開いていた）。対象のリポジトリが手元に無ければ
**確かめられないので落とします**（黙って通さない）。

    ## 未対応の依頼（索引）
    - YYYY-MM-DD 宛先: <宛先> — **要件**（**着手できます**）

## 捕まえないもの

- 本文の中身が正しいか。ここは節の出し入れと対象の commit だけ
- 確かめた方法: --self-test（足す→対象を確かめる→完了にする、の往復と、古い HEAD で落ちること）
"""

import argparse
import datetime
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _utf8  # noqa: F401  出力の文字コードで死なない（tools/_utf8.py）

HEAD_RX = re.compile(r"^## (\d{4}-\d{2}-\d{2}) 宛先: (.+?) \[([^\]\n]+)\] — (.+?)\s*$", re.M)
#: **書式から外れた見出し**を見つけるための緩い形（2026-09-11・machine-relay で実害）。
#: `[未対応]` の角括弧を落とした見出しが1件あり、**`HEAD_RX` に当たらないので
#: どの道具からも見えていなかった**（3件あるのに「未対応 2 件」と数え、
#: `--complete` は「0 件当たりました」と返した）。**見えない節は片付かない。**
#: 「0件」が「無い」なのか「読めていない」なのかを、ここで分ける
LOOSE_HEAD_RX = re.compile(r"^## .*宛先:.*$", re.M)

INDEX_HEAD = "## 未対応の依頼（索引）"
#: 索引の見出しは案件で少し違う（FlashEnglish は「## 未対応の依頼」）。行頭の一致で探す
INDEX_HEAD_RX = re.compile(r"^## 未対応の依頼.*$", re.M)
TARGET_RX = re.compile(r"^対象の commit: (\w+)@([0-9a-f]{7,40})", re.M)
#: 横断の受信箱の書式（2026-09-06・#88）。`対象: <リポジトリ名>@<sha>`
#: 案件の受信箱は「いま居るリポジトリ」の話なので上の形。横断の受信箱は**別のリポジトリ**の話
CROSS_RX = re.compile(r"^対象: ([A-Za-z0-9._-]+)@([0-9a-f]{7,40})", re.M)
#: **横断の受信箱かどうかは、受信箱自身の書式の説明から導く**（2026-09-07・#89）。
#: ファイル名やパスで決め打ちにすると、置き場が増えたときに黙って案件の書式に戻ります
CROSS_DOC_RX = re.compile(r"^\s*対象: <リポジトリ名>@<sha>\s*$", re.M)

#: **申し送りの前提の書き方**（design-harness #141・FlashEnglish 2026-09-24）。
#:
#: 司令塔が「ライトは 1 画素も変わらないはずです（ゴールデンのバイト数が変わっていません）」と
#: 書き、**誤りでした**（画素差 2.21%）。バイト数は圧縮の効き方で、中身が違っても近い値に
#: なります。2 台とも実測したので捕まりましたが、**信じていたら誤報が受け入れ条件になって**
#: いました——正しい実装を不具合として報告する形です。
#:
#: 機械で見られるのは書き方だけです。**止めません。注意として出します。**
#:   (1) 「変わっていない／同じ」の根拠がバイト数・サイズ → blob（`git rev-parse <rev>:<path>`）を使う
#:   (2) 「〜のはず」に、確かめたコマンド（バッククォート）が同じ段落に無い → 併記する
BYTES_AS_IDENTITY_RX = re.compile(
    r"(変わ(?:って|ら)(?:い)?な|同じ|一致)[^\n。]{0,40}(バイト数|bytes|サイズ|容量)"
    r"|(バイト数|bytes|サイズ|容量)[^\n。]{0,40}(変わ(?:って|ら)(?:い)?な|同じ|一致)")
ASSUMPTION_RX = re.compile(r"[^\n。]*(?:はず|筈)(?:です|だ|で)[^\n。]*")


def assumption_warnings(body):
    """申し送りの本文から、前提の書き方の注意を返す（#141）。**落とさない。**"""
    out = []
    for m in BYTES_AS_IDENTITY_RX.finditer(body):
        line = body.count("\n", 0, m.start()) + 1
        out.append(f"{line} 行目: **「変わっていない」の根拠がバイト数です。**"
                   f"圧縮の効き方で中身が違っても近い値になります。"
                   f"blob（`git rev-parse <rev>:<path>`）か画素差で言ってください")
    for para in re.split(r"\n\s*\n", body):
        if not ASSUMPTION_RX.search(para):
            continue
        if "`" in para:
            continue                       # 確かめたコマンドが同じ段落にある
        first = ASSUMPTION_RX.search(para).group(0).strip()
        out.append(f"「{first[:50]}」— **確かめたコマンドが同じ段落にありません。**"
                   f"「〜のはず」は受け入れ条件になります。何を打って確かめたかを併記してください")
    return out
#: **文書そのものの見出し**（依頼の本文ではない）。節の終わりはここか、次の依頼か、索引。
#: 2026-09-07 まで「次の `## ` まで」で切っていたため、**本文が `## 小見出し` を使うと
#: そこで切れ、残りが受信箱に取り残されていた**（実測: 依頼2件なのに 5,097 行・
#: `## ` の見出し 309 個）。**移した行数を出す**ようにしたのも同じ日（下記）
STRUCT_RX = re.compile(
    r"^## (?:ビルドを頼むときの決まり|セッションログの書き方|完了した依頼の扱い|"
    r"見出しの書式|使い方|宛先|ここだけの決まり|なぜ案件と分けたか)", re.M)

#: 対象のリポジトリを探す場所
REPO_HOME = Path.home() / "dev"        # reachability-ok: ~/.claude ではなく開発の置き場


def find_repo(name):
    """対象のリポジトリの置き場を探す。

    ほとんどは `~/dev/<名前>` ですが、**スキルの置き場（`.claude`）はホーム直下**です
    （2026-09-06 に実際の依頼で当たった。`対象: .claude@8563a6a`）。
    見つからなければ None を返し、呼び出し側が落とします（黙って通さない）。
    """
    for d in (REPO_HOME / name, Path.home() / name):
        if (d / ".git").exists():
            return d
    return None
def is_cross(text):
    """横断の受信箱か。**宣言（ファイル名・パス）ではなく、受信箱が自分で説明している書式から導く。**

    machine-relay の `MACHINE_TASKS.md` は冒頭で `対象: <リポジトリ名>@<sha>` を要求しています。
    案件の受信箱（flash-compose / aub-familywalk）にはこの説明がありません。
    """
    return CROSS_DOC_RX.search(text) is not None


ARCHIVE_TITLE = "# マシン間の申し送り（完了ぶんの保管）"


def git(root, *args):
    r = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, encoding="utf-8", errors="replace")
    return r.returncode, r.stdout.strip()


def section_end(text, after: int) -> int:
    """節の終わり。**次の依頼の見出し・索引・文書の構造の見出し**のいちばん手前。

    **「次の `## `」で切ってはいけない。** 本文は `## 小見出し` を使うので、
    そこで切ると**残りが取り残される**（2026-09-07 に実際に起きた）。
    """
    ends = [len(text)]
    for rx in (HEAD_RX, INDEX_HEAD_RX, STRUCT_RX):
        m = rx.search(text, after)
        if m:
            ends.append(m.start())
    return min(ends)


def recipient_states(to, state):
    names = [n.strip() for n in to.split(' / ')]
    if state in ('未対応', '完了'):
        return {n: state for n in names}
    pairs = [p.rsplit(':', 1) for p in state.split(' / ')]
    if any(len(p) != 2 or p[1] not in ('未対応', '完了') for p in pairs):
        return None
    states = dict(pairs)
    return states if len(states) == len(pairs) and set(states) == set(names) else None


def sections(text):
    """[(start, end, date, to, state, title)] — 見出しから節の終わりまで。"""
    out = []
    for m in HEAD_RX.finditer(text):
        states = recipient_states(m.group(2), m.group(3))
        if states is None:
            continue
        state = '完了' if all(v == '完了' for v in states.values()) else '未対応'
        out.append((m.start(), section_end(text, m.end()), m.group(1), m.group(2),
                    state, m.group(4)))
    return out


def index_line(date, to, title):
    return f"- {date} 宛先: {to} — **{title}**（**着手できます**）\n"


def do_add(path, root, to, title, body, date, with_target, target_repo=None):
    text = path.read_text(encoding="utf-8")
    idx = INDEX_HEAD_RX.search(text)
    if not idx:
        print(f"{path.name} に「{INDEX_HEAD}」の節がありません。**索引が無いと受け取る側が探せません。**"
              f"（受信箱が削られた形。git で戻してください）", file=sys.stderr)
        return 1
    cross = is_cross(text)
    if cross and target_repo is None and with_target:
        # **黙って案件の書式を書かない。** 案件の書式（`対象の commit: main@<sha>`）は
        # --check-target が「いま居るリポジトリ」と比べるので、**横断の受信箱では
        # 受信箱自身の sha を見て通ります**（#71 と同じ穴。2026-09-07 に実際に踏んだ）
        print(f"{path.name} は**横断の受信箱**です（冒頭が `対象: <リポジトリ名>@<sha>` を要求）。\n"
              f"  どのリポジトリの話か道具には分かりません。`--target-repo <リポジトリ名>` を付けてください。\n"
              f"  例: --target-repo design-harness\n"
              f"  対象を書かないなら --no-target です（**--check-target は対象なしを数えません**）",
              file=sys.stderr)
        return 2
    target = ""
    if with_target:
        if cross:
            where = find_repo(target_repo)
            if where is None:
                print(f"対象のリポジトリ `{target_repo}` が {REPO_HOME}/ にも {Path.home()}/ にも"
                      f"ありません。**sha を確かめられないので書きません**", file=sys.stderr)
                return 2
            rc, sha = git(where, "rev-parse", "--short=7", "HEAD")
            if rc != 0:
                print(f"`{target_repo}` の HEAD が取れません", file=sys.stderr)
                return 2
            target = f"対象: {target_repo}@{sha}\n\n"
        else:
            rc, sha = git(root, "rev-parse", "--short=12", "origin/main")
            branch = "main"
            if rc != 0:
                rc, sha = git(root, "rev-parse", "--short=12", "HEAD")
                branch = "HEAD"
            if rc != 0:
                print("対象の commit が取れません（git リポジトリではない？）。--no-target で書けます",
                      file=sys.stderr)
                return 2
            target = (f"対象の commit: {branch}@{sha}（この依頼を書いたときの {branch}。"
                      f"取り込んだ main がこれより**古ければ、先に取り込む**。新しければそのまま進む）\n\n")
    names = to.split(' / ')
    state = ' / '.join(n + ':未対応' for n in names) if len(names) > 1 else '未対応'
    head = f"## {date} 宛先: {to} [{state}] — {title}\n\n"
    section = head + target + body.rstrip("\n") + "\n\n"
    secs = sections(text)
    if secs:
        pos = secs[0][0]                      # いちばん上の依頼の前（新しいものが上）
    else:
        m = STRUCT_RX.search(text)
        pos = m.start() if m else idx.start()
    text = text[:pos] + section + text[pos:]
    i = INDEX_HEAD_RX.search(text).end()
    nl = text.index("\n", i) + 1
    while nl < len(text) and text[nl] == "\n":
        nl += 1
    text = text[:nl] + index_line(date, to, title) + text[nl:]
    path.write_text(text, encoding="utf-8")
    print(f"足しました: {date} 宛先: {to} — {title}" + (f"（{target.splitlines()[0][:40]}…）" if target else ""))
    return 0


ARCHIVE_SECTION_RX = re.compile(r"^## (\d{4}-\d{2}-\d{2}) ", re.M)


def insert_archive(a, block):
    """アーカイブに節を足す。**案件の並び（新しい順か古い順か）に合わせる**（#183）。

    2026-11-03 まで、題が ARCHIVE_TITLE と一字一句同じときだけ先頭に入れ、違えば末尾に足していた。
    FlashEnglish は題が違い（「— アーカイブ（完了した依頼）」）、新しい順に並べているのに末尾へ足され、並びが混ざった。
    **題ではなく、すでにある日付つきの節の並びから決める。** 最初の節が最後の節より新しい（か同じ）なら新しい順。
    日付つきの節が無ければ、題の直後（新しい順）に入れる。
    """
    heads = list(ARCHIVE_SECTION_RX.finditer(a))
    if heads and heads[0].group(1) < heads[-1].group(1):
        return a.rstrip("\n") + "\n\n" + block           # 古い順 → 末尾
    if heads:
        at = heads[0].start()                              # 新しい順 → 最初の節の前
        return a[:at] + block.rstrip("\n") + "\n\n" + a[at:]
    nl = a.index("\n") + 1 if "\n" in a else len(a)
    while nl < len(a) and a[nl] == "\n":
        nl += 1
    return a[:nl] + ("\n" if nl == len(a) and not a.endswith("\n\n") else "") + block + a[nl:]


def do_complete(path, archive, query, recipient=None):
    """節を `[完了]` にしてアーカイブへ移す。

    **`[完了]` と書かれている節も動かせます**（#115・2026-09-11 PlantTalk）。
    それまでは `[未対応]` だけを対象にしていたので、すでに `[完了]` の節を渡すと
    「完了にする節が 0 件当たりました」と出て**何もしませんでした**。
    書式外の `[参考]` を `[完了]` に直した2件が受信箱に残り、**道具では動かせず**、
    結局スクリプトを書いて手で移すことになりました。これは
    **受信箱の出し入れは道具で行う（regex を手で書かない）**という決まりに反します。
    """
    text = path.read_text(encoding="utf-8")
    hits = [s for s in sections(text)
            if s[4] in ("未対応", "完了")
            and (query in s[5] or query in f"{s[2]} 宛先: {s[3]}")]
    if len(hits) != 1:
        print(f"完了にする節が {len(hits)} 件当たりました（1 件に絞ってください）: {query!r}\n"
              + "\n".join(f"  - {s[2]} 宛先: {s[3]} — {s[5]}" for s in hits), file=sys.stderr)
        return 1 if hits else 2
    s, e, date, to, s_state, title = hits[0]
    header = HEAD_RX.search(text[s:e])
    states = recipient_states(to, header.group(3))
    if len(states) > 1 and s_state != '完了':
        if recipient not in states:
            print(f"共同依頼は --to で完了する宛先を指定してください: {list(states)}", file=sys.stderr)
            return 2
        states[recipient] = '完了'
        state = ' / '.join(n + ':' + v for n, v in states.items())
        block = text[s:e].replace('[' + header.group(3) + ']', '[' + state + ']', 1)
        if any(v == '未対応' for v in states.values()):
            path.write_text(text[:s] + block + text[e:], encoding='utf-8')
            print(f"{recipient}のみ完了しました。ほかの宛先と索引を残します")
            return 0
    else:
        block = text[s:e].replace('[' + header.group(3) + ']', '[完了]', 1)
    block = block.rstrip("\n") + "\n\n"
    text = text[:s] + text[e:]
    # 索引の行を消す（日付と宛先で当てる。要件は書き換わることがある）
    lines = text.splitlines(keepends=True)
    keep, removed = [], 0
    for ln in lines:
        if ln.startswith(f"- {date} 宛先: {to} ") and (title in ln or removed == 0 and title[:12] in ln):
            removed += 1
            continue
        keep.append(ln)
    if removed != 1 and s_state == "未対応":
        print(f"注意: 索引の行が {removed} 件消えました（1 件のはず）。索引を目で確かめてください")
    path.write_text("".join(keep), encoding="utf-8")
    if archive.exists():
        a = insert_archive(archive.read_text(encoding="utf-8"), block)
    else:
        a = ARCHIVE_TITLE + "\n\n" + block
    archive.write_text(a, encoding="utf-8")
    moved = block.count("\n")
    print(f"完了にして {archive.name} へ移しました（**{moved} 行**）: {date} 宛先: {to} — {title}")
    if moved < 5:
        # **短すぎる移動は、切り方をまちがえた形。** 2026-09-07 に 200 行の節が
        # 8 行として移り、残りが受信箱に取り残された（誰も気づかなかった）
        print(f"注意: {moved} 行しか移っていません。**節の切り方を確かめてください**"
              f"（本文が `## 小見出し` を使っていると、そこで切れる形が過去にありました）")
    return 0


def malformed_heads(text):
    """**依頼の見出しに見えるが、書式から外れている**行を返す。

    `HEAD_RX` は厳しい形（`## <日付> 宛先: <宛先> [未対応|完了] — <要件>`）でしか
    当たりません。**当たらない見出しは、どの道具からも存在しないことになります。**

    2026-09-11 の実害（machine-relay）: `[未対応]` の角括弧を落とした見出しが
    1件あり、`--check-target` は「未対応 2 件」（実際は3件）と数え、
    `--complete` は「0 件当たりました」と返しました。**片付けようとしても
    片付けられない節**が、誰にも見えないまま 1 日残りました。
    """
    # **1行目だけで比べる。** `HEAD_RX` の末尾は `\s*$` で、`\s` は改行にも当たるため
    # 一致が次の行まで伸びることがある（そのまま比べると、正しい見出しまで
    # 「書式から外れている」と言ってしまう。2026-09-11 に実際に3件とも誤検出した）
    good = {m.group(0).splitlines()[0] for m in HEAD_RX.finditer(text)
            if recipient_states(m.group(2), m.group(3)) is not None}
    out = []
    for m in LOOSE_HEAD_RX.finditer(text):
        line = m.group(0)
        if line in good:
            continue
        if line.strip().startswith("##") and "宛先はファイル名ではなく" in line:
            continue                      # 書式の説明そのもの
        if "<宛先>" in line or "YYYY-MM-DD" in line:
            continue                      # 書式の見本
        out.append(line.strip())
    return out


def duplicated_sections(path, archive):
    """**受信箱とアーカイブの両方に在る節**を返す（#116・2026-09-11 PlantTalk）。

    受信箱とアーカイブは別ファイルで、検査は受信箱の中だけを見ていました。
    実害: MacBook Air が1件を完了にしてアーカイブへ移した直後、Windows が古い版から
    編集を重ねて push し、**同じ節が両方のファイルに在る状態**になりました
    （受信箱では `[未対応]`、アーカイブでは `[完了]`）。索引も 8 行 対 実体 5 件まで
    ずれましたが、**検査は両方とも素通りしました**（索引の数が合っていた瞬間があり、
    二重は元々見ていない）。**2台が同時に受信箱を触れば必ず起きます。**

    完了したはずの依頼が生き返るので、**受け取った機体は終わった仕事をやり直します。**

    同じ節かどうかは `日付 / 宛先 / 要件` で見ます（状態は違っていて当然）。
    """
    if not archive or not Path(archive).exists():
        return []
    try:
        a_text = Path(archive).read_text(encoding="utf-8")
    except OSError:
        return []
    inbox = {(s[2], s[3], s[5]) for s in sections(path.read_text(encoding="utf-8"))}
    arch = {(s[2], s[3], s[5]) for s in sections(a_text)}
    return sorted(inbox & arch)


def do_set_target(path, root, query, sha=None, target_repo=None):
    """依頼の「対象の commit」を、**いまの HEAD** に書き換える（#127）。

    **依頼を書いた commit 自身のハッシュは、書く時点では分かりません。**
    書いた時点の HEAD を入れて commit すると、`--check-target` が
    「いまの HEAD は依頼の対象より古い」で止まります（自分自身より古い）。
    `--amend` で直そうとするとハッシュがまた変わるので、堂々巡りになります。

    **だから、commit したあとにこれを打ちます。**依頼の節を1つだけ書き換えるので、
    もう1つ commit が増えますが、**そこで止まります**（対象がその1つ前の commit＝
    依頼を含む commit を指すため）。

    2026-09-18 に planttalk と planttalk-ios で同じ順番で踏みました。
    """
    text = path.read_text(encoding="utf-8", errors="replace")
    # sections() は (start, end, date, to, state, title)
    hits = [x for x in sections(text) if query in x[5]]
    if not hits:
        print(f"当たる依頼がありません: {query!r}")
        return 2
    if len(hits) > 1:
        print(f"{len(hits)} 件当たりました。要件をもっと絞ってください:")
        for x in hits:
            print(f"  {x[2]} 宛先: {x[3]} — {x[5][:70]}")
        return 2
    start, end, _d, _to, _st, head = hits[0]

    if not sha:
        rc, out = git(root, "rev-parse", "--short=12", "HEAD")
        if rc != 0 or not out:
            print("HEAD が読めません")
            return 2
        sha = out
    sha = sha[:40]

    sec = text[start:end]
    # **いまその依頼がどちらの書式で書かれているかを見て合わせる。**
    # 横断の受信箱は `対象: <リポジトリ名>@<sha>`、案件の受信箱は
    # `対象の commit: <ブランチ>@<sha>`。書式を取り違えると黙って当たらない
    cross = CROSS_RX.search(sec)
    if target_repo or cross:
        repo = target_repo or cross.group(1)
        new_line = f"対象: {repo}@{sha}"
        rx = CROSS_RX
    else:
        rc, out = git(root, "rev-parse", "--abbrev-ref", "HEAD")
        branch = (out or "main") if rc == 0 else "main"
        new_line = f"対象の commit: {branch}@{sha}"
        rx = TARGET_RX
    if not rx.search(sec):
        print(f"この依頼に対象の行がありません（`--no-target` で作った依頼です）: {head[:70]}")
        return 2
    sec2 = rx.sub(new_line, sec, count=1)
    if sec2 == sec:
        print(f"すでに同じ値です: {new_line}")
        return 0
    path.write_text(text[:start] + sec2 + text[end:], encoding="utf-8")
    print(f"書き換えました: {new_line}")
    print("**この書き換え自体を commit してください。**"
          "対象はその1つ前（依頼を含む commit）を指すので、これで止まります。")
    return 0


def do_check_target(path, root, require_for, archive=None):
    text = path.read_text(encoding="utf-8")
    # **数える前に、読めているかを見る。** 書式から外れた見出しは `HEAD_RX` に
    # 当たらず、**「未対応 0 件」と「読めていない」が区別できません**（2026-09-11）
    bad = malformed_heads(text)
    if bad:
        print(f"{path.name} の見出しが書式から外れています（**この節は道具から"
              f"見えません**。数え落とし・`--complete` の空振りになります）:",
              file=sys.stderr)
        for line in bad:
            print(f"  {line}", file=sys.stderr)
        print("  形: `## YYYY-MM-DD 宛先: <宛先> [未対応|完了] — 要件`"
              "（**角括弧まで**）", file=sys.stderr)
        return 1
    # **受信箱とアーカイブの二重**（#116）。数える前に見る
    dup = duplicated_sections(path, archive)
    if dup:
        print(f"**同じ節が受信箱とアーカイブの両方に在ります**（{len(dup)}件）。\n"
              f"  完了した依頼が生き返っています。**受け取った機体は"
              f"終わった仕事をやり直します。**\n"
              f"  2台が同時に受信箱を触ると起きます（古い版から編集を重ねて push）:",
              file=sys.stderr)
        for date, to, title in dup:
            print(f"  {date} 宛先: {to} — {title}", file=sys.stderr)
        print("  → **受信箱の側を消してください**（アーカイブが正です）。"
              "`--complete` で移し直すか、受信箱の節を落としてください", file=sys.stderr)
        return 1
    secs = [s for s in sections(text) if s[4] == "未対応"]
    if not secs:
        print("未対応の依頼はありません（対象の commit を確かめるものが無い）")
        return 0
    req = re.compile(require_for) if require_for else None
    crossing = is_cross(text)
    errs, warns, seen = [], [], 0
    for s, e, date, to, _, title in secs:
        body = text[s:e]
        # **前提の書き方**（#141）。落とさない。注意として並べる
        for w in assumption_warnings(body):
            warns.append(f"  {date} 宛先: {to} — {title}: {w}")
        m = TARGET_RX.search(body)
        cross = CROSS_RX.search(body)
        if not m and not cross:
            if req and req.search(title):
                errs.append(f"  {date} 宛先: {to} — {title}: **ビルドの依頼に対象の commit がありません。**"
                            f"受け取った機体は「いまの main」で作るしかなく、古い版を配ります（#71）")
            continue
        if crossing and m and not cross:
            # **案件の書式は、横断の受信箱では確かめられない。** `main@<sha>` の `main` は
            # リポジトリ名ではなく、下の else 側は「いま居るリポジトリ」と比べます。
            # つまり **受信箱自身の sha を見て黙って通ります**（#71 と同じ穴・#89）
            errs.append(f"  {date} 宛先: {to} — {title}: **横断の受信箱に案件の書式"
                        f"（`対象の commit: ...`）が書かれています。** ここの決まりは "
                        f"`対象: <リポジトリ名>@<sha>` です。このままだと"
                        f"**受信箱自身の sha と比べて黙って通ります**")
            continue
        seen += 1
        if cross:
            # **横断の受信箱**（#88）。対象は別のリポジトリなので、そちらの HEAD と比べる。
            # ここを「いま居るリポジトリ」で比べると、**受信箱自身の sha を見て黙って通る**
            name, sha = cross.group(1), cross.group(2)
            where = find_repo(name)
            if where is None:
                errs.append(f"  {date} 宛先: {to} — {title}: 対象のリポジトリ `{name}` が "
                            f"{REPO_HOME}/ にも {Path.home()}/ にもありません。"
                            f"**確かめられないので通しません**"
                            f"（黙って通すと #71 と同じ穴が開きます）")
                continue
            target_root, label = where, f"{name}@{sha}"
        else:
            sha = m.group(2)
            target_root, label = root, sha
        rc, _ = git(target_root, "cat-file", "-e", f"{sha}^{{commit}}")
        if rc != 0:
            warns.append(f"  {date} — {title}: 対象 {label} がこの手元にありません（**取り込んでいない**）。"
                         f"git fetch / pull してから作ってください")
            continue
        rc, _ = git(target_root, "merge-base", "--is-ancestor", sha, "HEAD")
        if rc != 0:
            errs.append(f"  {date} 宛先: {to} — {title}: **いまの HEAD は依頼の対象（{label}）より古い。**"
                        f"このまま作ると直す前の版を配ります（aub で 2 回起きた）。先に取り込んでください")
    for w in warns:
        print(f"注意: {w.strip()}")
    print(f"対象の commit: 未対応 {len(secs)} 件のうち対象あり {seen} 件")
    if errs:
        print("依頼の対象と手元がそろっていません:", file=sys.stderr)
        print("\n".join(errs), file=sys.stderr)
        return 1
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="受信箱の節を道具で出し入れする")
    ap.add_argument("--file", type=Path, default=Path("MACHINE_TASKS.md"))
    ap.add_argument("--archive", type=Path, default=Path("MACHINE_TASKS_ARCHIVE.md"))
    ap.add_argument("--root", type=Path, default=Path("."))
    ap.add_argument("--add", action="store_true", help="依頼を足す（--to --title --body）")
    ap.add_argument("--to", help="宛先（例: Mac mini / Windows）")
    ap.add_argument("--title", help="要件（見出しと索引に入る）")
    ap.add_argument("--body", type=Path, help="本文のファイル（Markdown）")
    ap.add_argument("--date", default=datetime.date.today().isoformat())
    ap.add_argument("--no-target", action="store_true", help="対象の commit を書かない")
    ap.add_argument("--target-repo", metavar="リポジトリ名",
                    help="横断の受信箱で `対象: <リポジトリ名>@<sha>` に書く対象（例: design-harness）")
    ap.add_argument("--complete", metavar="要件の一部", help="節を [完了] にしてアーカイブへ移す")
    ap.add_argument("--set-target", metavar="要件の一部",
                    help="その依頼の対象の commit を、いまの HEAD に書き換える（#127）")
    ap.add_argument("--sha", help="--set-target で使う値（既定は HEAD）")
    ap.add_argument("--check-target", action="store_true", help="HEAD が依頼の対象より古くないか")
    ap.add_argument("--require-for", metavar="正規表現",
                    help="--check-target で、要件がこれに当たる依頼には対象の commit を必須にする")
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args(argv)
    if args.self_test:
        return self_test()
    if not args.file.exists():
        print(f"受信箱がありません: {args.file}", file=sys.stderr)
        return 2
    if args.add:
        if not (args.to and args.title and args.body):
            print("--add には --to --title --body が要ります", file=sys.stderr)
            return 2
        if not args.body.exists():
            print(f"本文のファイルがありません: {args.body}", file=sys.stderr)
            return 2
        return do_add(args.file, args.root, args.to, args.title,
                      args.body.read_text(encoding="utf-8"), args.date, not args.no_target,
                      args.target_repo)
    if args.set_target:
        return do_set_target(args.file, args.root, args.set_target,
                             args.sha, args.target_repo)
    if args.complete:
        return do_complete(args.file, args.archive, args.complete, args.to)
    if args.check_target:
        return do_check_target(args.file, args.root, args.require_for,
                               archive=args.archive)
    ap.print_help()
    return 2


def self_test():
    from _gitenv import isolate
    isolate()                    # 作る一時のリポジトリを、外のリポジトリに向けない
    # ── **申し送りの前提の書き方**（#141）────────────────────────────
    _w = assumption_warnings("ライトは 1 画素も変わらないはずです（ゴールデンのバイト数が変わっていません）。\n")
    # **「根拠がバイト数」で見る。**「バイト数」だけだと、「はず」側の注意が元の文を
    # 引用していて当たってしまう（2026-09-24 に自分の試験で踏んだ）
    if not any("根拠がバイト数" in x for x in _w):
        print("self-test NG: **バイト数を根拠にした「変わっていない」を見逃しました**"); return 1
    if not any("確かめたコマンド" in x for x in _w):
        print("self-test NG: **コマンドの無い「はず」を見逃しました**"); return 1
    _w2 = assumption_warnings("ライトは変わらないはずです。`git rev-parse HEAD~1:a.png` と `HEAD:a.png` の blob が同じ。\n")
    if any("確かめたコマンド" in x for x in _w2):
        print("self-test NG: コマンドがあるのに「はず」を咎めました"); return 1
    if assumption_warnings("画素差は 0 でした（`compare` で実測）。\n"):
        print("self-test NG: 前提の無い文に注意を出しました"); return 1
    import contextlib
    import io
    import tempfile
    ok = True

    def check(cond, msg):
        nonlocal ok
        if not cond:
            print(f"self-test NG: {msg}"); ok = False

    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        subprocess.run(["git", "init", "-q", "-b", "main", str(root)], capture_output=True)
        for kv in (("user.email", "t@t"), ("user.name", "t")):
            subprocess.run(["git", "-C", str(root), "config", *kv])
        inbox = root / "MACHINE_TASKS.md"
        archive = root / "MACHINE_TASKS_ARCHIVE.md"
        inbox.write_text(
            "# マシン間の申し送り\n\n## 見出しの書式\n\n    ## YYYY-MM-DD 宛先: <宛先> [未対応|完了] — 要件\n\n"
            "## 2026-09-01 宛先: Windows [未対応] — 既存の依頼\n\n本文A\n\n"
            "## ビルドを頼むときの決まり（**全マシン共通**）\n\n決まり\n\n"
            "## セッションログの書き方\n\n書き方\n\n"
            "## 完了した依頼の扱い\n\n移す\n\n"
            f"{INDEX_HEAD}\n\n- 2026-09-01 宛先: Windows — **既存の依頼**（**着手できます**）\n",
            encoding="utf-8")
        (root / "a.txt").write_text("1\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(root), "add", "-A"], capture_output=True)
        subprocess.run(["git", "-C", str(root), "commit", "-qm", "1"], capture_output=True)
        body = root / "body.md"
        body.write_text("やること\n\n- 1つ目\n", encoding="utf-8")
        A = ["--file", str(inbox), "--archive", str(archive), "--root", str(root)]

        def run(*a):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
                rc = main(A + list(a))
            return rc, buf.getvalue()

        # 足す: 見出し・対象の commit・索引の 3 つが入る。既存の依頼の上に入る
        rc, out = run("--add", "--to", "Mac mini / Windows", "--title", "iOS と Android をビルド",
                      "--body", str(body), "--date", "2026-09-05")
        t = inbox.read_text(encoding="utf-8")
        check(rc == 0, f"足せなかった（{rc}）\n   {out}")
        check("## 2026-09-05 宛先: Mac mini / Windows [Mac mini:未対応 / Windows:未対応] — iOS と Android をビルド" in t, "見出しが無い")
        check(TARGET_RX.search(t) is not None, "対象の commit が無い")
        joint_states = recipient_states('Mac mini / Windows', 'Mac mini:未対応 / Windows:完了')
        check(joint_states == {'Mac mini': '未対応', 'Windows': '完了'}, '宛先ごとの状態を読めません')
        check(recipient_states('Mac mini / Windows', 'Windows:完了') is None, '片方の状態が欠けても通しました')
        check("- 2026-09-05 宛先: Mac mini / Windows — **iOS と Android をビルド**" in t, "索引の行が無い")
        check(t.index("2026-09-05 宛先") < t.index("2026-09-01 宛先"), "新しい依頼が上に入っていない")
        check("## セッションログの書き方" in t and "## ビルドを頼むときの決まり" in t, "**他の節を消した**")

        # 対象の確認: いまの HEAD は対象そのもの → 通る
        rc, out = run("--check-target")
        check(rc == 0 and "対象あり 1 件" in out, f"対象が HEAD なのに落ちた（{rc}）\n   {out}")
        # 対象を知らない sha にすり替える → 注意（取り込んでいない）で止めない
        t2 = TARGET_RX.sub("対象の commit: main@deadbeefcafe", t, count=1)
        inbox.write_text(t2, encoding="utf-8")
        rc, out = run("--check-target")
        check(rc == 0 and "取り込んでいない" in out, f"手元に無い対象を注意にしていない（{rc}）")
        inbox.write_text(t, encoding="utf-8")
        # HEAD を対象より古くする（別の枝で古い commit を指す）→ 落ちる
        rc_old, old = git(root, "rev-parse", "HEAD")
        (root / "a.txt").write_text("2\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(root), "add", "-A"], capture_output=True)
        subprocess.run(["git", "-C", str(root), "commit", "-qm", "2"], capture_output=True)
        rc_new, new = git(root, "rev-parse", "--short=12", "HEAD")
        inbox.write_text(TARGET_RX.sub(f"対象の commit: main@{new}", inbox.read_text(encoding="utf-8"), count=1),
                         encoding="utf-8")
        subprocess.run(["git", "-C", str(root), "add", "-A"], capture_output=True)
        subprocess.run(["git", "-C", str(root), "commit", "-qm", "3"], capture_output=True)
        subprocess.run(["git", "-C", str(root), "checkout", "-q", old], capture_output=True)
        # 古い HEAD には新しい受信箱が無いので、作業ツリーに置いて見る
        inbox.write_text(TARGET_RX.sub(f"対象の commit: main@{new}", t, count=1), encoding="utf-8")
        rc, out = run("--check-target")
        check(rc == 1 and "より古い" in out, f"HEAD が対象より古いのに落ちなかった（{rc}）\n   {out[:300]}")
        subprocess.run(["git", "-C", str(root), "checkout", "-q", "-f", "main"], capture_output=True)

        # ビルドの依頼に対象が無ければ落ちる（--require-for）
        body2 = root / "b2.md"; body2.write_text("x\n", encoding="utf-8")
        run("--add", "--to", "Windows", "--title", "APK を作り直す", "--body", str(body2),
            "--date", "2026-09-06", "--no-target")
        rc, out = run("--check-target", "--require-for", "ビルド|APK|TestFlight|配布")
        check(rc == 1 and "対象の commit がありません" in out, f"対象の無いビルド依頼を通した（{rc}）")
        rc, out = run("--check-target")
        check(rc == 0, "--require-for 無しで対象の無い依頼を落とした")

        # ─── **本文が `## 小見出し` を使う節を、まるごと移せるか**（2026-09-07）───
        # ここが抜けていたので、**依頼2件なのに受信箱が 5,097 行**まで膨らんだ。
        # 見出しだけ移って本文が取り残され、**司令塔がその先を読んでいなかった**
        body3 = root / "b3.md"
        body3.write_text("前置き\n\n## 実測しました\n\n表\n\n## 結論\n\n終わり\n",
                         encoding="utf-8")
        run("--add", "--to", "Windows", "--title", "小見出しのある依頼", "--body", str(body3),
            "--date", "2026-09-07", "--no-target")
        rc, out = run("--complete", "小見出しのある依頼")
        t = inbox.read_text(encoding="utf-8")
        a = archive.read_text(encoding="utf-8")
        check(rc == 0, f"小見出しのある節を完了にできなかった（{rc}）")
        for s in ("## 実測しました", "## 結論", "終わり"):
            check(s not in t, f"**本文が受信箱に取り残された**: {s!r}")
            check(s in a, f"**本文がアーカイブに入っていない**: {s!r}")
        check("## セッションログの書き方" in t and "## ビルドを頼むときの決まり" in t,
              "**文書の構造の見出しまで移した**（切りすぎ）")

        # アーカイブの並び（#183）: 題が違っても、既にある節の並びに合わせる
        new_first = "# 別の題\n\n説明\n\n## 2026-10-03 宛先: A [完了] — 新\n\nx\n\n## 2026-09-01 宛先: A [完了] — 古\n\ny\n"
        blk = "## 2026-11-03 宛先: A [完了] — 今日\n\nz\n"
        got = insert_archive(new_first, blk)
        check(got.index("今日") < got.index("— 新") and got.startswith("# 別の題\n\n説明"),
              f"**新しい順のアーカイブで先頭に入れない**（題が違うとき）:\n{got}")
        old_first = "# 別の題\n\n## 2026-09-01 宛先: A [完了] — 古\n\ny\n\n## 2026-10-03 宛先: A [完了] — 新\n\nx\n"
        got = insert_archive(old_first, blk)
        check(got.rstrip().endswith("z") and got.index("— 新") < got.index("今日"), f"**古い順のアーカイブで末尾に足さない**:\n{got}")
        got = insert_archive(ARCHIVE_TITLE + "\n\n", blk)
        check(got.startswith(ARCHIVE_TITLE) and "今日" in got, f"節の無いアーカイブに入れられない:\n{got}")

        # 曖昧な指定は止まる（3 件に当たる）
        rc, _ = run("--complete", "宛先:")
        check(rc == 1, f"複数に当たる指定を通した（{rc}）")

        # 完了にする: 節がアーカイブへ移り、索引の行が消え、他の節は残る
        rc, out = run("--complete", "APK を作り直す")
        t = inbox.read_text(encoding="utf-8")
        a = archive.read_text(encoding="utf-8")
        check(rc == 0, f"完了にできなかった（{rc}）\n   {out}")
        check("APK を作り直す" not in t, "完了した節が受信箱に残っている")
        check("## 2026-09-06 宛先: Windows [完了] — APK を作り直す" in a, "アーカイブに [完了] で入っていない")
        check(a.startswith(ARCHIVE_TITLE), "アーカイブの題が無い")
        check("- 2026-09-06 宛先: Windows" not in t, "索引の行が残っている")
        check("2026-09-05 宛先: Mac mini / Windows" in t and "2026-09-01 宛先: Windows" in t, "**別の依頼まで消した**")
        check("## セッションログの書き方" in t and INDEX_HEAD in t, "**必須の節を消した**（受信箱が削られる形）")
        rc, _ = run("--complete", "存在しない")
        check(rc == 2, f"当たらない指定で 2 で止まらなかった（{rc}）")
        # git の無い場所では対象の commit が取れない → 2（--no-target なら書ける）
        with tempfile.TemporaryDirectory() as td2:
            ib = Path(td2) / "MACHINE_TASKS.md"
            ib.write_text(f"# 受信箱\n\n{INDEX_HEAD}\n\n", encoding="utf-8")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
                rc = main(["--file", str(ib), "--root", td2, "--add", "--to", "Windows",
                           "--title", "x", "--body", str(body2)])
            check(rc == 2, f"git の無い場所で対象を取れないのに 2 で止まらなかった（{rc}）")
            with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
                rc = main(["--file", str(ib), "--root", td2, "--add", "--to", "Windows",
                           "--title", "x", "--body", str(body2), "--no-target"])
            check(rc == 0, f"--no-target なら git 無しでも足せるはず（{rc}）")

        # ─── 横断の受信箱（#88）: 対象は別のリポジトリ ───────────────
        cross = root / "cross.md"
        cross.write_text(
            f"# 横断の受信箱\n\n{INDEX_HEAD}\n\n"
            f"## 2026-09-06 宛先: Windows [未対応] — 別のリポジトリの話\n"
            f"対象: machine-relay-no-such-repo@{new}\n\n本文\n", encoding="utf-8")
        X = ["--file", str(cross), "--root", str(root)]
        b3 = io.StringIO()
        with contextlib.redirect_stdout(b3), contextlib.redirect_stderr(b3):
            rc = main(X + ["--check-target"])
        check(rc == 1 and "確かめられないので通しません" in b3.getvalue(),
              f"**対象のリポジトリが無いのに通した（{rc}）**\n   {b3.getvalue()[:200]}")
        # ホーム直下のリポジトリ（`.claude`）も探す（2026-09-06 に実際の依頼で当たった）
        check(find_repo("no-such-repo-anywhere") is None, "無いリポジトリを見つけたと言った")
        # 対象のリポジトリが手元にあれば、そちらの HEAD と比べる
        import machine_scope as _ms  # noqa: F401  （tools/ が sys.path に居ることの確認）
        global REPO_HOME
        keep_home = REPO_HOME
        REPO_HOME = root.parent
        try:
            cross.write_text(
                f"# 横断の受信箱\n\n{INDEX_HEAD}\n\n"
                f"## 2026-09-06 宛先: Windows [未対応] — 別のリポジトリの話\n"
                f"対象: {root.name}@{new}\n\n本文\n", encoding="utf-8")
            b4 = io.StringIO()
            with contextlib.redirect_stdout(b4), contextlib.redirect_stderr(b4):
                rc = main(X + ["--check-target"])
            check(rc == 0 and "対象あり 1 件" in b4.getvalue(),
                  f"対象のリポジトリの HEAD と比べられない（{rc}）\n   {b4.getvalue()[:250]}")
            # **受信箱自身の sha を見ていないこと。** 受信箱の HEAD には無い sha を対象にする
            cross.write_text(
                f"# 横断の受信箱\n\n{INDEX_HEAD}\n\n"
                f"## 2026-09-06 宛先: Windows [未対応] — 別のリポジトリの話\n"
                f"対象: {root.name}@deadbeefcafe1\n\n本文\n", encoding="utf-8")
            b5 = io.StringIO()
            with contextlib.redirect_stdout(b5), contextlib.redirect_stderr(b5):
                rc = main(X + ["--check-target"])
            check(rc == 0 and "取り込んでいない" in b5.getvalue(),
                  f"手元に無い対象を注意にしていない（{rc}）")
        finally:
            REPO_HOME = keep_home

        # ─── 横断の受信箱を**導く**（#89）: `--add` が案件の書式を書かないこと ─────
        # 2026-09-07 に実際に踏んだ。`--add` は横断の受信箱でも `対象の commit: main@<sha>`
        # を書き、`--check-target` はそれを**受信箱自身の sha と比べて黙って通していた**
        CROSS_DOC = ("# 横断の受信箱\n\n## 見出しの書式\n\n"
                     "    ## YYYY-MM-DD 宛先: <宛先> [未対応|完了] — 要件\n"
                     "    対象: <リポジトリ名>@<sha>\n\n")
        xbox = root / "xbox.md"
        Y = ["--file", str(xbox), "--root", str(root)]

        def yrun(*a):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
                rc = main(Y + list(a))
            return rc, buf.getvalue()

        # 書式の説明から導く。案件の受信箱（説明が無い）は False のまま
        check(is_cross(CROSS_DOC) is True, "横断の受信箱を横断と見なせない")
        check(is_cross(inbox.read_text(encoding="utf-8")) is False, "**案件の受信箱を横断と誤判定した**")

        # 仕込み: 横断の受信箱に案件の書式を置く → 落ちる（直す前は 0 で通った）
        xbox.write_text(CROSS_DOC + f"{INDEX_HEAD}\n\n"
                        f"## 2026-09-06 宛先: Windows [未対応] — 案件の書式が混ざった依頼\n\n"
                        f"対象の commit: main@{new}\n\n本文\n", encoding="utf-8")
        rc, out = yrun("--check-target")
        check(rc == 1 and "横断の受信箱に案件の書式" in out,
              f"**横断の受信箱で案件の書式を通した（{rc}）**\n   {out[:250]}")

        # --add: 対象のリポジトリを言わなければ書かない（黙って案件の書式にしない）
        xbox.write_text(CROSS_DOC + f"{INDEX_HEAD}\n\n", encoding="utf-8")
        rc, out = yrun("--add", "--to", "Windows", "--title", "x", "--body", str(body2),
                       "--date", "2026-09-06")
        check(rc == 2 and "--target-repo" in out,
              f"**横断の受信箱で対象なしのまま足した（{rc}）**\n   {out[:250]}")
        check("対象の commit:" not in xbox.read_text(encoding="utf-8"), "**案件の書式を書いてしまった**")

        # --add: 手元に無いリポジトリ名は書かない（sha を確かめられない）
        rc, out = yrun("--add", "--to", "Windows", "--title", "x", "--body", str(body2),
                       "--date", "2026-09-06", "--target-repo", "no-such-repo-anywhere")
        check(rc == 2 and "確かめられないので書きません" in out,
              f"無いリポジトリの対象を書いた（{rc}）\n   {out[:200]}")

        # --add: --no-target なら対象なしで足せる
        rc, _ = yrun("--add", "--to", "Windows", "--title", "対象なし", "--body", str(body2),
                     "--date", "2026-09-06", "--no-target")
        check(rc == 0, f"横断の受信箱に --no-target で足せない（{rc}）")

        # --add: --target-repo を渡すと横断の書式で書き、--check-target が通る
        REPO_HOME = root.parent
        try:
            xbox.write_text(CROSS_DOC + f"{INDEX_HEAD}\n\n", encoding="utf-8")
            rc, out = yrun("--add", "--to", "Windows", "--title", "対象あり", "--body", str(body2),
                           "--date", "2026-09-06", "--target-repo", root.name)
            tx = xbox.read_text(encoding="utf-8")
            check(rc == 0, f"--target-repo で足せない（{rc}）\n   {out[:250]}")
            check(CROSS_RX.search(tx) is not None, "**横断の書式（対象: <名前>@<sha>）で書いていない**")
            check("対象の commit:" not in tx, "**案件の書式も一緒に書いた**")
            rc, out = yrun("--check-target")
            check(rc == 0 and "対象あり 1 件" in out,
                  f"--add が書いた対象を --check-target が読めない（{rc}）\n   {out[:250]}")
        finally:
            REPO_HOME = keep_home

        # 索引の見出しが「## 未対応の依頼」だけの案件（FlashEnglish）でも足せる
        inbox.write_text(t.replace(INDEX_HEAD, "## 未対応の依頼"), encoding="utf-8")
        # **日付を渡す。** 渡さないと当日の日付で書かれ、下の照合（2026-09-05）と
        # 食い違う。**書いた日だけ通り、翌日から全機体で落ちる**（2026-09-06 に発生）。
        # 他の `--add` は全部 `--date` を渡していて、ここだけ抜けていた。
        rc, _ = run("--add", "--to", "Windows", "--title", "短い見出しの索引",
                    "--body", str(body2), "--date", "2026-09-05", "--no-target")
        t3 = inbox.read_text(encoding="utf-8")
        check(rc == 0 and "## 未対応の依頼\n\n- 2026-09-05 宛先: Windows — **短い見出しの索引**" in t3
              or rc == 0 and "- 2026-09-05 宛先: Windows — **短い見出しの索引**" in t3,
              f"短い索引の見出しに足せない（{rc}）")
        # ─── #115: `[完了]` 済みの節も道具で動かせる ────────────────────
        # PlantTalk（2026-09-11）: 書式外の `[参考]` を `[完了]` に直した2件が
        # 受信箱に残り、`--complete` は「0 件当たりました」で**何もしなかった**。
        # 結局スクリプトを書いて手で移すことになり、**受信箱の出し入れは道具で
        # 行う（regex を手で書かない）**という決まりに反した
        inbox.write_text(t.replace("## 2026-09-01 宛先: Windows [未対応] — 既存の依頼",
                                   "## 2026-09-01 宛先: Windows [完了] — 既存の依頼"),
                         encoding="utf-8")
        before = archive.read_text(encoding="utf-8") if archive.exists() else ""
        rc, out = run("--complete", "既存の依頼")
        check(rc == 0, f"**`[完了]` 済みの節を動かせない**（{rc}）: {out[:160]}")
        check("既存の依頼" not in inbox.read_text(encoding="utf-8"),
              "`[完了]` 済みの節が受信箱に残っている")
        check("既存の依頼" in archive.read_text(encoding="utf-8"),
              "`[完了]` 済みの節がアーカイブへ移っていない")
        inbox.write_text(t, encoding="utf-8")
        archive.write_text(before, encoding="utf-8")

        # ─── #116: 受信箱とアーカイブの二重 ─────────────────────────────
        # PlantTalk（2026-09-11）: 完了してアーカイブへ移した直後に、別の機体が
        # 古い版から編集を重ねて push し、**同じ節が両方のファイルに在る**状態に
        # なった。**検査は両方とも素通りした。** 完了した依頼が生き返るので、
        # 受け取った機体は終わった仕事をやり直す
        archive.write_text(
            "# マシン間の申し送り（完了ぶんの保管）\n\n"
            "## 2026-09-01 宛先: Windows [完了] — 既存の依頼\n\n本文A\n",
            encoding="utf-8")
        rc, out = run("--check-target")
        check(rc == 1, f"**受信箱とアーカイブの二重を素通りした**（{rc}）")
        check("生き返って" in out, f"何が起きるかを言っていない: {out[:200]}")
        archive.write_text(before, encoding="utf-8")
        rc, _ = run("--check-target")
        check(rc == 0, f"二重が無いのに落ちた（{rc}）")

        # 索引の節が無い受信箱には足せない（削られた形）
        inbox.write_text(t.replace(INDEX_HEAD, "## 索引ではない"), encoding="utf-8")
        rc, _ = run("--add", "--to", "Windows", "--title", "x", "--body", str(body2), "--no-target")
        check(rc == 1, f"索引の無い受信箱に足した（{rc}）")

        # ─── 書式から外れた見出し（2026-09-11・machine-relay の実害）────────
        # `[未対応]` の角括弧を落とした見出しは `HEAD_RX` に当たらず、
        # **どの道具からも見えない**。「未対応 0 件」と「読めていない」が
        # 区別できなくなる（実測: 3件あるのに「未対応 2 件」と数えた）
        inbox.write_text(t, encoding="utf-8")
        check(malformed_heads(inbox.read_text(encoding="utf-8")) == [],
              "正しい見出しを「書式から外れている」と言った")
        # **`\s*$` は改行にも当たる。** 1行目だけで比べないと、正しい見出しまで
        # 誤検出する（2026-09-11 に実際に3件とも誤検出した）
        broken = t.replace("[未対応] — 既存の依頼", "未対応 — 既存の依頼")
        inbox.write_text(broken, encoding="utf-8")
        bad = malformed_heads(broken)
        check(len(bad) == 1 and "既存の依頼" in bad[0],
              f"角括弧の無い見出しを見つけられない（{bad}）")
        rc, out = run("--check-target")
        check(rc == 1, f"書式から外れた見出しがあるのに通した（{rc}）")
        check("道具から見えません" in out, "見えないことを言っていない")
        # 書式の説明・見本は誤検出しない
        check(malformed_heads(
            "## 見出しの書式\n\n    ## YYYY-MM-DD 宛先: <宛先> [未対応|完了] — 要件\n"
            ) == [], "書式の見本を誤検出した")
        inbox.write_text(t, encoding="utf-8")


        # ---- --set-target（#127）。**依頼を含む commit 自身を対象にできる** ----
        run("--add", "--to", "Mac mini", "--title", "対象を直す試験",
            "--body", str(body))
        before = TARGET_RX.search(inbox.read_text(encoding="utf-8")).group(2)
        (root / "a.txt").write_text("2\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(root), "add", "-A"], capture_output=True)
        subprocess.run(["git", "-C", str(root), "commit", "-qm", "2"], capture_output=True)
        rc, _out = run("--set-target", "対象を直す試験")
        check(rc == 0, f"--set-target が落ちた: rc={rc}")
        after = TARGET_RX.search(inbox.read_text(encoding="utf-8")).group(2)
        check(after != before, "--set-target が書き換えていない")
        head_now = subprocess.run(["git", "-C", str(root), "rev-parse", "--short=12", "HEAD"],
                                  capture_output=True, text=True,
                                  encoding="utf-8", errors="replace").stdout.strip()
        check(after == head_now, f"いまの HEAD になっていない: {after} != {head_now}")

        # **当たらない要件では書き換えない**
        t_before = inbox.read_text(encoding="utf-8")
        rc, _out = run("--set-target", "存在しない要件ZZZ")
        check(rc == 2, f"当たらないのに 2 を返さなかった: rc={rc}")
        check(inbox.read_text(encoding="utf-8") == t_before, "当たらないのに書き換えた")
        rc, _ = run('--add', '--to', 'Mac mini / Windows', '--title', '共同の状態試験', '--body', str(body), '--no-target')
        check(rc == 0, '共同依頼を作れません')
        before = inbox.read_text(encoding='utf-8')
        rc, _ = run('--complete', '共同の状態試験')
        check(rc == 2 and inbox.read_text(encoding='utf-8') == before, '宛先を指定せずに共同依頼を完了しました')
        rc, _ = run('--complete', '共同の状態試験', '--to', 'Windows')
        check(rc == 0 and 'Mac mini:未対応 / Windows:完了' in inbox.read_text(encoding='utf-8'), '片方の完了で共同依頼が消えました')
        rc, _ = run('--complete', '共同の状態試験', '--to', 'Mac mini')
        check(rc == 0 and '共同の状態試験' not in inbox.read_text(encoding='utf-8'), '全員完了しても共同依頼が残ります')

    print("self-test:", "OK" if ok else "NG")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
