# 鍵を使わない鮮度の確かめと、画面の台帳

2026-12-23 に足しました（#205・#206）。

## 1. 写しがいまの Figma と同じかを、鍵なしで確かめる

設定は REST の検査と同じ `design/figma-freshness.json` です（`fileKey`・`pageScope`・`framesExport`・`export`）。

```sh
python3 design/harness/tools/figma_direct.py start --config design/figma-freshness.json
```

書き出されたスクリプトを、**1本ずつ、中身を変えずに** use_figma の `code` に渡します。`fileKey` は表示された値です。
戻りを写したり保存したりする必要はありません。道具が会話の記録から読みます。渡し終わったら次を回します。

```sh
python3 design/harness/tools/figma_direct.py next --config design/figma-freshness.json
```

一覧が1回に収まらなかったときは、続きのスクリプトが出ます。そろうと結果が出ます。

| 終了コード | 意味 | 次にすること |
|---|---|---|
| 0 | 直接読み取りで、一致を確かめた | なし。`verify.sh` の「鮮度」の段も、上限の時間（既定 120 分）の間はこの読み取りで通る |
| 1 | 写しが古い（変わった画面・部品を名指しする） | 下の 2 |
| 2 | 確かめられなかった | 表示された理由を直す。古い・途中で動いたなら `start` から |

- **版の番号は保証しません。**読んだ時刻より後の Figma の変更と、変数の値も見ていません
- **見ていない所の件数が、必ず結果に出ます。**「読めなかったもの」（9段より深い子・引けない上書きなど）と「部品の中」（元の部品を
  この検査で比べていないインスタンス。別のファイルから配布された部品など）です。**そこだけが変わっても「一致しました」と出ます。**
  件数があるだけでは落としません。REST の検査は子を全部たどるので、気になるときは REST でも1回確かめます
- スクリプトが時間切れになるなら、`start --rows-per-call 700` のように1回の行を減らします
- `verify.sh` は同じ機体で回します（会話の記録は、その機体にしかありません）
- `verify.sh at`・`verify.sh snapshot`（写しで回す検査）は、**元の作業ツリーで済ませた読み取りをそのまま使います**（読むだけ）。
  先に元の作業ツリーで `start` → use_figma → `next` を済ませてください。写しの版に、元に無い画面があれば 2 になります
- 自分で作った別の作業ツリー（`git worktree add`）には引き継ぎません。その作業ツリーで `start` からやります
- 画面ではない枠が「Figma にしか無い画面」と出たら、設定の `framesExcluded` に `{"ID": "理由"}` で書きます

## 2. 変わった画面だけを取り直して、写しを差し替える

```sh
python3 design/harness/tools/figma_direct.py fetch --config design/figma-freshness.json
python3 design/harness/tools/figma_direct.py next  --config design/figma-freshness.json
python3 design/harness/tools/figma_direct.py apply --config design/figma-freshness.json
python3 design/harness/tools/figma_direct.py apply --config design/figma-freshness.json --write
```

`fetch` と `next` のたびに出るスクリプトを use_figma に渡します（スクリプトが出なくなるまで `next` をくり返す）。
同じ行は前の写しから使い、違う行だけを読みます。`apply` は `--write` を付けるまで書きません。**変わっていない画面には触りません。**

- 消えた画面は自動では外しません。確かめてから `apply --drop <ID> --write` で外します
- 差し替えるのは画面だけです。部品は `export_components.js` で取り直します
- `board`・`order`（図の上の置き場所）は前の値のままです
- 差し替えたら、生成物（写しから作る仕様・対応表・期待値）を作り直してから、検査を回します
- REST の検査も使う案件では、差し替えた画面の `restDigests` は古いままです。REST で `--update` すると直ります

## 高さか縦の位置だけが違うとき

Figma は、だれも触っていなくても、同じ画面の高さを読むたびに少し違う値で返すことがあります。高さか縦の位置だけが違う画面が見つかると、`next` が3回まで読み直します。

- 最後の読み取りが写しと同じなら、変わっていないと見なし、「揺れの可能性」と画面の名前を出します
- 何度読んでも写しの値が出なければ、違い（1）のままです。「どれも同じ値でした」と出たら、変わった可能性が高いので取り直します

取り直す途中で値が揺れたときも、同じ高さの行がそろうまで `next` が読み直します。別々の高さの行は混ぜません。

### REST で作った書き出しと比べると「変わっています」と出る形

Figma を変えていなくても、次の2つは行の書き方が違うので「変わっています」と出ます。**その画面を取り直せば、一致します。**

| 形 | REST で作った行 | use_figma で読んだ行 |
|---|---|---|
| 効果を上書きしたインスタンス | `effectStyleId` と `effects` の両方 | どちらか片方 |
| 消した変数を結んだままの層 | `fill=?` | 変数の名前 |

### 層に結んであるのに、変数の一覧に出ない変数

Figma で変数を消しても、層の結びつきは残ることがあります。`check` は、その変数を名指しします（注意だけで、合否は変わりません）。
`apply` で差し替えると、書き出しの `$meta.一覧に出ない変数` にも残ります。Figma で別の変数に結び直すと消えます。

## 3. 写しが古いかもしれないことを、先に知る

```sh
python3 design/harness/tools/figma_direct.py status --config design/figma-freshness.json
```

Figma は読まず、最後に確かめた日と、写しを最後に commit した日を言います。`verify.sh` は、鍵が無いときに始めにこれを出します。

## 4. 画面の台帳（確定・未確定・退役）

`design/screen-ledger.json` に、**公開してよい区画の名前**を宣言します（書き方は `tools/screen_ledger.py` の冒頭）。

```json
{
  "freshness": "figma-freshness.json",
  "zones": {"confirmed": ["Design"], "review": ["Design/確認中"], "retired": ["Archive"]},
  "screens": {},
  "references": ["component-map.json", "../web/src"],
  "requests": ["requests"]
}
```

**確定（`confirmed`）の区画にある画面は、それだけで公開してよい扱いです。**画面ごとの印は要りません（2026-12-23 の答え「区画で決める」）。

1. 鍵を使わないなら、`figma-freshness.json` に `"screenLedger": "screen-ledger.json"` を足し、1 の `start` → use_figma → `next` を済ませます
2. `screen_ledger.py init --config design/screen-ledger.json --write` で、いまある画面を足します
3. 台帳の画面が増えたので、鍵を使わないなら `start` からもう一度読みます
4. `verify.sh` の「画面の台帳」の段の頭の `#` を外します。**台帳があるのに外し忘れると落ちます**

`references` は要ります。探す所が無いなら `[]` と書きます（結果に「見ていません」と出ます）。
次は落とさずに「知らせ」に出します: 未確定の画面へのリンク・台帳に無い画面（未確定か退役の区画、どの区画にも当たらない場所）。

落ちたときは、台帳か参照のどちらかを直します。

| 出た文 | 直し方 |
|---|---|
| 「A」から「B」へ移っています | 本人が承認した移動なら、台帳の `at` を直す |
| 台帳では確定ですが、Figma では退役の区画 | `state` を `retired` にし、`replacedBy` か `why` を書いて、残っている参照を直す |
| Figma から消えています | 置き換え先を確かめて、`retired` と `replacedBy` を書く |
| 名前が変わっています | 台帳の `name` を直し、前の名前を `formerNames` に足す（残った参照を見つけ続ける） |
| 退役した画面を指しています（依頼） | 置き換え先のリンクに直す。退役の画面の話だと分かって書いているなら、同じ行に「退役」と書く |
| published は使えません | 台帳から消す。公開してよいかは区画で決まる |
| 直さない参照（過去の記録など） | `keep` に `{"パス#ID": "理由"}` で書く。パスだけにすると、そのファイル全体を探さなくなる |
