# Figma 側の点検

2026-12-24 に足しました（#227・#228）。実装ではなく、**Figma のファイルそのもの**を点検します。読むだけで、Figma は変えません。

## 1. 設定を書く

`design/figma-audit.json` を置きます。`pageScope` は、読んでよいページの許可リストです。

```json
{
  "fileKey": "{{Figma の fileKey}}",
  "pageScope": "figma/page-scope.json",
  "placeholders": ["Label", "Text"],
  "allow": []
}
```

- `placeholders` は、画面に残っていたら止める仮の文字です。書かなければ Figma の初期値の `Label`・`Text` だけを見ます。案件の部品の初期値を足すときは、この2つも書きます
- 状態（Loading・Error など）を列に並べている案件は、`stateColumns` を書きます。`header` は、列の見出しの札を並べた枠の名前です

```json
"stateColumns": { "header": "見出しの枠の名前", "ideal": "Ideal", "states": ["Loading", "Error", "Empty"] }
```

- 読み上げ名を層の名前に書いている案件は `labelMarker` に印の文字列を、外部のライブラリを使う案件は `libraries` に名前の始まりを書きます

## 2. 読む

鍵を使わない案件は、use_figma で読みます。

```sh
python3 design/harness/tools/figma_audit.py start --config design/figma-audit.json
```

書き出されたスクリプトを、**1本ずつ、中身を変えずに** use_figma の `code` に渡します。戻りは写さなくてかまいません。
渡し終わったら次を回します。続きのスクリプトが出なくなるまでくり返します。

```sh
python3 design/harness/tools/figma_audit.py next --config design/figma-audit.json
```

時間切れになるなら、`start --nodes-per-call 3000` のように1回に読む層を減らします。減らしても数は変わりません。

REST の応答を保存してある案件は、それを渡すだけです。ページごとに分けて保存したなら、`--input` をくり返します。

```sh
python3 design/harness/tools/figma_audit.py rest --config design/figma-audit.json --input design/figma/rest/file.json
```

どちらも、結果を `design/figma-audit-result.json` に保存します。これを commit すると、`verify.sh` の段（`check`）が Figma を読まずに判定できます。

## 3. 結果を読む

件数は4つに分かれます: 直接・見える／直接・隠れている／部品の中・見える／部品の中・隠れている。
「部品の中」は、インスタンスの中の層です。部品の本体を直せば、まとめて減ります。

**止める物は4つだけ**です。直すか、`allow` に理由つきで宣言します。当たる物の無くなった宣言も落とすので、直したら消します。

```json
{ "kind": "状態の列", "id": "*", "name": "Progress/Circular", "why": "読み込み中にだけ出す部品" }
```

| 種類 | id | name |
|---|---|---|
| 主部品がページに無い | 主部品の ID | 主部品の名前 |
| 結ばれていない切り替え | 部品の ID | 切り替えの名前 |
| 仮の文字 | 画面の ID | 文字 |
| 状態の列 | 画面の ID | 部品の名前 |

`id` に `"*"` と書くと、その名前の物を全部まとめて宣言します。

そのほかの件数は、報せるだけで止めません。意図したはみ出しや、わざと結んでいない値があるためです。

## 4. 見ていない物

結果の最後に、読んでいないページと、数で決められない層の数が出ます。省略記号で切る設定の文字は、切れているかどうかが Figma の数からは分かりません。
保存した結果は、読んだあとの Figma の変更を知りません。いつ読んだかを見て、必要なら読み直してください（`maxAgeDays` を書くと、古くなったら止まります）。
