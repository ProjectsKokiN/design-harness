#!/usr/bin/env python3
"""他マシンへの依頼（MACHINE_TASKS.md）が、ログの書き方まで届いているかを見る（2026-12-23 に案件から回収）。

## なぜ要るか

2026-08-30、依頼には「結果を `SESSION_LOG.md` に書き」としか書いておらず、何を書くかを一言も書いていませんでした。
書式を外したマシンが push できず、作業が止まりました（ユーザー指摘）。**依頼を受けたマシンは、書式の決まりを知りません。**

aub と planttalk が同じ中身の写しを持っていました（違いは置き場所が違うための階層の数と、説明の1行だけ）。

## 使い方（案件のルートで）

    python3 design/harness/tools/machine_tasks_check.py --inbox MACHINE_TASKS.md --person 依頼主さん

`--person` は作業を頼まない宛先（人）。その宛先だけの依頼には、ログの求めを要りません。

見るのは3つ。**中身を読んで判断しません。**

1. 索引の行数と、`[未対応]` の節の数が合っているか
2. マシン宛の `[未対応]` の節が、**ログの書き方に触れているか**
3. 書き方の規約そのものが、このファイルにあるか

案件の写しから変えた所: 宛先ごとの状態（`[Windows:未対応 / Mac mini:完了]`・#156）も未対応と数えます。人の宛先は
**宛先の欄だけ**で見ます（写しは見出しの全体で見ていて、要件に人の名前があるマシン宛の依頼も素通りしました）。

終了コード: 0 = 届いている / 1 = 届いていない / 2 = 依頼が1件も読めない・受信箱が読めない
"""
import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _utf8  # noqa: E402,F401  出力の文字コードで死なない（tools/_utf8.py）

#: 規約の見出し。ここが唯一の正で、各依頼はここを指すだけにする。
KIYAKU = '## セッションログの書き方'

#: 未対応の印。全体の `[未対応]` と、宛先ごとの `[Windows:未対応 / Mac mini:完了]` の両方
MITAIOU = re.compile(r'\[[^\]\n]*未対応[^\]\n]*\]')
#: 状態の欄と分かる印（`[完了]` など）
JOUTAI = re.compile(r'\[[^\]\n]*(?:未対応|完了|取り下げ|保留|確認済み)[^\]\n]*\]')

#: **依頼が1件も無いことの宣言。** 日付と理由つきで、人（AI）が書く。
NASHI = '## 依頼はありません'


def is_open(head: str) -> bool:
    """見出しの依頼が未対応か。**状態の欄（件名の前）だけを見る。**

    件名に「[未対応の画面]」とある完了した依頼を、未対応と数えていた（2026-12-23 の監査）。
    件名の前に状態と分かる印が無い見出しは、全体を見る（印の置き場所が違う依頼を、見落とさない）。
    """
    before = head.split('—', 1)[0]
    return bool(MITAIOU.search(before if JOUTAI.search(before) else head))


def recipients(head: str) -> list:
    """見出しの宛先（`宛先: Windows / Mac mini [未対応] — …` の Windows と Mac mini）。"""
    return [n.strip() for n in head.split('宛先:', 1)[1].split('[', 1)[0].split('—', 1)[0].split(' / ')]


def check(path: Path, people=()) -> int:
    if not path.is_file():
        print(f'[NG] 受信箱がありません: {path}。**依頼が無いのではなく、読めていません。**', file=sys.stderr)
        return 2
    s = path.read_text(encoding='utf-8')
    ng = []

    if KIYAKU not in s:
        ng.append(f'「{KIYAKU}」の節がありません。'
                  '**書き方をどこにも書かないと、受け取ったマシンは知らないままです**')

    idx = re.findall(r'^- (20\d\d-\d\d-\d\d 宛先: [^\n]+)$', s, re.M)
    secs = list(re.finditer(r'^## (20\d\d-\d\d-\d\d 宛先: [^\n]+)$', s, re.M))
    mitaiou = [m for m in secs if is_open(m.group(1))]

    if not secs:
        # **0件を黙って通さない。ただし「無い」と言えるようにする。**
        #
        # 2026-09-04、実機の確認が通って**依頼が本当に 0 件**になったとき、
        # ここが落ちました。無いものを作って投げれば通りますが、
        # **次に本当の依頼が来たとき埋もれます**（`~/.claude/CLAUDE.md`
        # 「勝手に足さない」）。
        #
        # 趣旨は「0件と、そもそも見ていないのは区別できない」なので、
        # **区別できるようにすれば足ります。** 日付と理由つきの宣言を求めます。
        # 書けば通り、**書かなければ落ちます。**
        # **理由の行は `#` で始まらない。** 2026-09-04、`\S` だけにしていたら
        # **次の見出し（`## ビルドを頼むときの決まり`）を理由として読み**、
        # 理由を消しても通りました。仕込みで見つけました。
        m = re.search(r'^' + re.escape(NASHI) +
                      r'（(20\d\d-\d\d-\d\d)）\n+([^#\s][^\n]*)', s, re.M)
        if not m:
            print(f'[NG] 依頼の節が1つもありません。'
                  f'**0件・問題なしは「何も見ていない」という意味です。**\n'
                  f'  本当に0件なら、日付と理由を書いて宣言してください:\n'
                  f'    {NASHI}（YYYY-MM-DD）\n'
                  f'    <なぜ0件なのかを1行で>', file=sys.stderr)
            return 2
        # **他の指摘は握りつぶしません。** 2026-09-04 に 0 件の宣言を足したとき、
        # ここで `return 0` して `ng` を捨てていました。その結果、
        # **Mac mini が MACHINE_TASKS.md を 187 行 → 33 行に削っても通りました**
        # （「## セッションログの書き方」も「ビルドを頼むときの決まり」も
        #  索引も消えたのに、0 件の宣言があるだけで緑）。2回続けて起きています。
        if ng:
            print('[NG] 依頼がログの書き方まで届いていません。', file=sys.stderr)
            for x in ng:
                print(f'  - {x}', file=sys.stderr)
            return 1
        print(f'他マシンへの依頼: **0件**（{m.group(1)} に宣言）。'
              f'理由: {m.group(2)[:60]}')
        return 0

    if len(idx) != len(mitaiou):
        ng.append(f'索引 {len(idx)} 行に対して `[未対応]` の節が {len(mitaiou)} 件です。'
                  '**片方だけ直すと、読む人が依頼を取りこぼします**')

    for i, m in enumerate(secs):
        if not is_open(m.group(1)):
            continue
        if all(n in people for n in recipients(m.group(1))):
            continue
        end = secs[i + 1].start() if i + 1 < len(secs) else len(s)
        body = s[m.start():end]
        if 'SESSION_LOG' not in body:
            ng.append(f'{m.group(1)[:56]}… に **SESSION_LOG の求めがありません**。'
                      f'「{KIYAKU}」を指す一文を足してください')

    if ng:
        print('[NG] 依頼がログの書き方まで届いていません。')
        for x in ng:
            print(f'  - {x}')
        return 1
    print(f'依頼の宛先: 通った（索引 {len(idx)} / 未対応 {len(mitaiou)} 件すべてが'
          'ログの書き方まで届いている）')
    return 0


def self_test() -> int:
    """**落ちるところを見る。**"""
    import tempfile
    ok = True
    good = (KIYAKU + '（規約）\n\n'
            '## 未対応の依頼（索引）\n\n'
            '- 2026-08-30 宛先: Windows — やること\n\n'
            '## 2026-08-30 宛先: Windows [未対応] — やること\n'
            '結果を SESSION_LOG.md に書く\n')
    with tempfile.TemporaryDirectory() as td:
        f = Path(td) / 'MACHINE_TASKS.md'

        f.write_text(good, encoding='utf-8')
        if check(f) != 0:
            print('self-test NG: そろっているのに落ちた'); ok = False

        f.write_text(good.replace('結果を SESSION_LOG.md に書く', 'やって'), encoding='utf-8')
        if check(f) != 1:
            print('self-test NG: ログの求めが無いのに落ちなかった'); ok = False

        f.write_text(good.replace(KIYAKU + '（規約）', '（規約なし）'), encoding='utf-8')
        if check(f) != 1:
            print('self-test NG: 規約が無いのに落ちなかった'); ok = False

        f.write_text(good.replace('- 2026-08-30 宛先: Windows — やること\n', ''), encoding='utf-8')
        if check(f) != 1:
            print('self-test NG: 索引と節の数が合わないのに落ちなかった'); ok = False

        f.write_text(KIYAKU + '\n（依頼なし）\n', encoding='utf-8')
        if check(f) != 2:
            print('self-test NG: 依頼0件を「問題なし」で通した'); ok = False

        # **0件の宣言が、他の指摘を握りつぶさないこと。**
        #
        # 2026-09-04 に宣言を足したとき、そこで `return 0` して `ng` を捨てて
        # いました。その結果 **Mac mini が MACHINE_TASKS.md を 187 行 → 33 行に
        # 削っても通りました**（「## セッションログの書き方」も
        # 「ビルドを頼むときの決まり」も索引も消えたのに緑）。
        # **2回続けて起きています**（ビルド10 と ビルド11 のとき）。
        f.write_text(f'# 申し送り\n\n{NASHI}（2026-09-05）\n\n配り終えたため。\n',
                     encoding='utf-8')
        if check(f) != 1:
            print('self-test NG: 0件の宣言だけで、書き方の節が無くても通した')
            ok = False

        # 宣言があり、書き方の節もあるなら通る（本来の0件）
        f.write_text(f'{KIYAKU}\n（規約）\n\n{NASHI}（2026-09-05）\n\n'
                     '配り終えたため。\n', encoding='utf-8')
        if check(f) != 0:
            print('self-test NG: 正しい0件の宣言で落ちた'); ok = False

        # 宣言に理由が無い（次の見出しを理由と読まない）
        f.write_text(f'{KIYAKU}\n（規約）\n\n{NASHI}（2026-09-05）\n\n## 次の見出し\n', encoding='utf-8')
        if check(f) != 2:
            print('self-test NG: 理由の無い0件の宣言を通した'); ok = False

        # 人の宛先は、宛先の欄だけで見る。宛先ごとの状態も未対応と数える（2026-12-23）
        bare = good.replace('結果を SESSION_LOG.md に書く', 'やって')
        for label, head, want in (
                ('人だけの宛先', '依頼主さん [未対応] — 見てください', 0),
                ('人とマシン', '依頼主さん / Windows [未対応] — やること', 1),
                ('要件に人の名前', 'Windows [未対応] — 依頼主さんのフィードバック', 1),
                ('宛先ごとの状態', 'Windows / Mac mini [Windows:未対応 / Mac mini:完了] — やること', 1)):
            f.write_text(bare.replace('Windows [未対応] — やること', head), encoding='utf-8')
            if check(f, ('依頼主さん',)) != want:
                print(f'self-test NG: {label} の判定が違う'); ok = False
        # **状態の欄だけで決める。** 件名の「[未対応の画面]」で、完了した依頼を未対応と数えない
        for head, want in (('Windows [完了] — [未対応の画面] を直す', False), ('Windows [取り下げ] — 一覧の [未対応] の行', False),
                           ('Windows [Windows:完了 / Mac mini:未対応] — [完了] の表示', True),
                           # 状態の印が件名の前に無い依頼は、見落とさない
                           ('Windows — [未対応] やること', True), ('Windows [至急] — [未対応] やること', True),
                           ('Windows [至急][未対応] — やること', True), ('Windows [未対応] やること', True)):
            if is_open('2026-12-23 宛先: ' + head) is not want:
                print(f'self-test NG: 未対応かどうかの判定が違う: {head}'); ok = False
        f.write_text(good + '\n## 2026-08-31 宛先: Windows [完了] — [未対応の画面] を直す\n\n済み\n', encoding='utf-8')
        if check(f) != 0:
            print('self-test NG: 完了した依頼の件名で、未対応と数えた'); ok = False
        if check(Path(td) / 'nai.md') != 2:
            print('self-test NG: 受信箱が無いのに通した'); ok = False
    print('self-test: ' + ('OK' if ok else 'NG'))
    return 0 if ok else 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description='他マシンへの依頼が、ログの書き方まで届いているかを見る')
    ap.add_argument('--inbox', type=Path, default=Path('MACHINE_TASKS.md'))
    ap.add_argument('--person', action='append', default=[], help='作業を頼まない宛先（人）。何度でも書ける')
    ap.add_argument('--self-test', action='store_true')
    args = ap.parse_args(argv)
    return self_test() if args.self_test else check(args.inbox, tuple(args.person))


if __name__ == '__main__':
    raise SystemExit(main())
