"""段が見つけた**指摘を1件ずつ控えに出す**部品（各道具が import するだけ・#208）。

段の結果は「通過・不合格」しか残らないので、前から落ちている段では、今回増えた指摘が見えません。
段の実行役（`stage_run.py`）は、環境変数 `HARNESS_STAGE_FINDINGS` にファイルの場所を入れて段を起こします。
そこへ次の行を足すと、`stage_compare.py` が基準の版の一覧と1件ずつ比べます。

    finding<タブ>目印<タブ>説明      指摘1件。目印は、版が違っても同じ指摘なら同じになる文字（行番号・ポート・絶対パスを入れない）
    partial<タブ>理由               一覧が全部ではない（途中でやめた・読めない物があった）

段が直に起こした道具だけが書きます（シェルや別の道具をはさむと書かず、比べるときは「未判定」になります。増えていないとは言いません）。
段の合否は今までどおり終了コードで決まります。環境変数が無いとき（手で回したとき）は何もしません。
"""
import os
import re

ENV = 'HARNESS_STAGE_FINDINGS'
#: `段の実行役の番号<空白>控えの場所`。同じ場所に書くときだけ見る（試験が自分の控えに差し替えていれば、書く）。段が直に起こした道具だけが書く。試験の段が、違反の見本に当てた道具の指摘は、段の指摘ではない
PARENT = 'HARNESS_STAGE_PARENT'


def one_line(text, limit):
    return re.sub(r'\s+', ' ', str(text)).strip()[:limit]


def tell(rows, partial=()):
    """`rows` は (目印, 説明) か (目印, 説明, 件数)。書けたかを返す。"""
    path = os.environ.get(ENV)
    pid, _, own = os.environ.get(PARENT, '').partition(' ')
    if not path or own == path and pid != str(os.getppid()):
        return False
    lines = []
    for key, say, *n in rows:
        lines += [f'finding\t{one_line(key, 500)}\t{one_line(say, 300)}\n'] * (n[0] if n else 1)
    lines += [f'partial\t{one_line(why, 300) or "理由なし"}\n' for why in partial]
    with open(path, 'a', encoding='utf-8', newline='\n') as f:
        f.writelines(lines)
    return True
