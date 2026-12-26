# Web案件のデザインハーネスを導入する

共有側は検査・書き出し器・導入手順を持ちます。案件側はFigmaの参照先、対応表、生成器、照合試験、既存トークンを持ちます。QnD固有のダーク禁止・廃止クラス名は、新しい案件へコピーしません。

## 1. 作業の基準を確認する

ブランチ、コミット、作業ツリー、案件のAGENTS.mdとDESIGN.mdを確認します。既存の変更を上書きせず、作業ブランチで進めます。Figmaの許可ページと既存トークン・部品の対応表を使います。

案件の `design/harness` はdesign-harnessのsubmoduleです。`design/design_check.py` は共有エンジンへ委譲するシムです。

## 1.5 見た目の正を選び、手順の済み・未済を並べる（#165）

始めに、見た目の正を1つ決めて `design/web-setup.json` に書きます。

| `source` | 正 | 違う所 |
|---|---|---|
| `figma` | 案件の Figma | 4〜7 で書き出し、生成物と画面をその値と照らします |
| `design-system` | 公開デザインシステムの配布物（npm のトークン・部品のリポジトリ） | 4〜6 の代わりに、下の `design/design-source.json` で版と中身を固定します。案件の画面の Figma もあるなら、8.6 で枠を照らします |

```json
{"source": "figma", "notNeeded": {}, "leftovers": [], "prototypes": []}
```

```sh
python3 design/harness/tools/web_setup_check.py
```

手順ごとに「済み・まだ」が出ます。1つでも「まだ」なら 1 で終わります。要らない手順は `notNeeded` に理由を書きます。
見るのは、ファイルがあることと、`design/verify.sh` に道具の名前があることまでです（`echo` の中の名前も、呼んでいると数えます）。push の前の検査は、このクローンで効いているかまで見ます。5 と 6 は要るときだけの手順なので、一覧に入れていません。中身の正しさは、それぞれの検査が見ます。

### 公開デザインシステムを正にするとき

```json
{
  "packages": [{"name": "@example/design-tokens", "files": ["dist/tokens.css"]}],
  "files": [{"path": "design/upstream/tokens.json", "from": "https://example.com/tokens.json（配布元の書き出し）"}],
  "copies": [{"path": "vendor/design-system", "from": "https://example.com/design-system", "localChanges": []}]
}
```

```sh
python3 design/harness/tools/design_source_check.py --record packages --why "1.2.3 を入れた（最初の記録）"
python3 design/harness/tools/design_source_check.py --record files --why "配布元から取った（最初の記録）"
python3 design/harness/tools/design_source_check.py --record vendor/design-system --from <写し元のフォルダ> --commit <写し元の版> --why "最初に写した記録"
python3 design/harness/tools/design_source_check.py
```

- `package.json` の版は、`^` や `~` を付けずに固定します。黙って上がると、見た目が変わった理由が分からなくなるためです
- 写した部品は、なるべく直しません。直したら `localChanges` に `file`・`why`・`date` を書きます。書いていない直し・足した物・消した物と、要らなくなった宣言は落とします
- 版を上げるときは、変わった点を読んでから `--record` で記録し直します
- **配布物の名前だけを使うことは、この検査では分かりません。**直値は 3 の禁止ルール、無いクラス名は 3.5 が見ます

## 2. 検査器を準備する

Python 3.12以降とNode 22以降を使います。React対象があるときは、ハーネスのディレクトリで実行します。

```sh
npm ci --ignore-scripts --no-audit --no-fund
npm run test:react
python3 tools/rules_selftest.py rules/web.json
python3 tools/seed_check.py --rules rules/web.json --seeds seeds/web
```

React対象が無い案件でも、共有側のReact試験を確認するときは依存が必要です。TSX/JSXのある案件でNode・解析器が不足した場合は、解析できなかったと報告して停止します。

## 3. 案件の禁止ルールを作る

`design/rules.json` は共通Webルールを継承し、案件固有の禁止だけを追加します。共通のルールIDを上書きしません。TSX/JSXは共通のReactルールの対象拡張子にも入るため、子の拡張子指定が古くてもReact検査は届きます。

```json
{
  "extends": ["harness/rules/web.json"],
  "rules": [],
  "exclude_paths": ["design/harness", "design/seeds", "node_modules", "dist"],
  "exclude_files": ["tokens.css", "tokens.json"],
  "ignore_reason_min": 10,
  "expected_rules": 20,
  "token_sources": ["site/tokens.css"]
}
```

`token_sources` に、トークン（CSS のカスタムプロパティ）を定義している**生成物**のファイルを書くと、違反の文に
**同じ値のトークンの名前と定義の場所**が出ます（例: `候補: 16px → var(--gap-m)（site/tokens.css:42）`）。
**同じ値が無いときは近い値を出さず、「近い値で代用しない」と出します。**読めないときは「探していません」と出します。

共通の Web ルールは 2026-11-03 に 13 本から 20 本になりました。足したのは画像の alt・寸法、`role="img"` の名前、
拡大の禁止、`target="_blank"` の noopener、`http://` の読み込み、div のクリックです（外部の実践例 Anti-Slop の、
機械で判定できるものだけ）。案件の `expected_rules` も実測に合わせて上げてください。

共通の `seeds/web/` を案件の `design/seeds/` に置き、案件固有のルールにも種を追加します。全体走査で実際の対象ファイル数を確認し、`expected_targets` に記録します。git が無視する物は数えません。減ったら落ち、増えたら知らせます。取得・生成した値だけを持つトークン定義は除外しますが、手書きの画面を丸ごと除外しません。

```sh
python3 design/design_check.py --all
python3 design/harness/tools/seed_check.py --rules design/rules.json --seeds design/seeds
```

TSX/JSXでは、色・余白・角丸を構文から読みます。解析できた数は合格件数ではありません。動的値、別の.tsへの参照、未知のスプレッド、構文エラーがあれば、場所・理由・未解析件数を出して停止します。

`*.module.css` を指す className（条件・配列・テンプレート・clsx などで組み立てた物も）と、部品が受けた props の className・style・スプレッドは、未解析にしません。クラスの中の値は CSS の側で、渡す値は渡す側の属性で検査するためです。CSS Modules のファイルが検査の対象に入っていないとき（`file_extensions`・`exclude_paths`・`exclude_files`・git が無視）と、そこに色・余白・角丸の直値を書いても error で止まらないときは通しません（#238）。**CSS に当たるルールが1つあるだけでは足りません。**直値の見本を当てて確かめます。CSS の中の `ignore_for_file` でそのルールを切っているときと、**理由の無い** `harness-ignore` で直値を外しているときも通しません。理由を書いた行の除外は、TSX に直接書いた値の除外と同じ扱いで通します。

`exclude_paths`・`exclude_files` で外した物には、代わりの検査の宣言が要ります（README「検査から除外したら、代わりの検査を宣言する」）。

受けた props を通すのは、部品の中で書き換えていないと分かるときだけです。別の名前に取る・`style` の中身を取り出す・関数に渡すなど、読むだけと言い切れない使い方が1つでもあれば未解析にします。渡す側は、JSX の属性のほかに `createElement`・`cloneElement`・部品を関数で呼ぶ形・`defaultProps` も見ます。受けた props を通す部品は、同じファイルの中での使われ方も見ます。JSX のタグ・`export`・`memo` などで包む・上の渡し方は通します。**表やほかの部品に入れる形**（`Card.Header = CardHeader`・`{ Root, Item }`・アイコンの表）は、取り出した先を追い、JSX のタグで使うだけなら通します。別のファイルの部品へ渡す（`as={Button}`）・別のファイルの関数で包む（`observer(Button)`）形も、props を一緒に渡していなければ通します。取り出して関数として呼ぶ・このファイルの関数に渡す・props と一緒に表に入れる形は、その場所を未解析にします。`styled(Button)`（CSS の中身を読めないため）と、`lazy(() => Promise.resolve({ default: Button }))` も未解析です。

**見ていないのは次の2つです**（「未検証範囲」に出ます）。

- 部品と**別のファイル**で、部品や `createElement` を別の名前・計算した名前・オブジェクトを通して使って渡す値
- `style` と別の名前の props が同じ物を指しているときに、部品の中でその別の名前から書き換える形（`props.self.style = …`）。ref を通した要素の書き換えと形で見分けられないため、止めません

意味付きTailwindクラスとトークンの対応、CSS変数の存在・用途・Figmaとの対応は、この検査では照合していません。クラスが在るかは 3.5、値の対応は対応表と数値照合で別に検証してください。React Native、字体・線幅など色・余白・角丸以外のReact属性は対応済みと扱いません。

## 3.5 書いたクラスが CSS に在るかを見る（#165）

Tailwind は、知らないクラス（綴りの誤り・テーマに無いトークンの名前）を何も言わずに捨てます。組み立てた CSS と照らします。

```json
{
  "css": [".next/static/**/*.css"],
  "sources": ["src/app", "src/components"],
  "exclude": ["src/components/vendor"],
  "allow": [{"class": "js-open", "why": "動きを付ける目印。見た目は無い"}]
}
```

`design/verify.sh` には、組み立ての段のあとに書きます（古い CSS と照らさないため）。

```sh
after "組み立て"
step "クラスの実在" python3 design/harness/tools/class_exists_check.py --config design/class-exists.json
```

変数・CSS Modules・`` `bg-${色}` `` のように組み立てる名前と、`buttonVariants({variant: "outline"})` のような知らない関数の中は見ていません。場所の数が毎回出ます。`.vue`・`.astro`・`.svelte` などのファイルも読めないので、あれば数と名前を出します。CSS に在るクラスの使い間違いも分かりません。

## 4. Figmaを機械で書き出す

- `exporters/export_variables.js` はVariablesの全モードとText/Effect/Color Stylesを読みます。コレクションを絞るときは `COLLECTION_SCOPE` に案件の名前を指定します。戻りの `collections` は名前をキーとする辞書です。既存生成器が配列形式を読む場合は読み取りの接続が必要です。1回の戻りに収まらないときは分かれて返るので、`tools/variables_join.py` でつなぎます（`exporters/README.md`）。
- `exporters/export_components.js` は部品の全変異を読みます。
- `exporters/export_frames.js` は画面のノード木、SLOTの差し込み、上書き、マスク、配置制約、線幅、箇条書き区間を読みます。
- `$meta.読めなかったもの` は案件側の限界宣言へ届けます。取得不能な字下げの描画実寸や、照合できない文字変数を推測で補いません。

文字区間は [FigmaのgetStyledTextSegments](https://developers.figma.com/docs/plugins/api/properties/TextNode-getstyledtextsegments/) のlistOptionsとindentationを使います。

再現性検査の設定に `frames_export` を指定すると、書き出しが報告した字下げ実寸の未検証を `check_render_gaps.py` が「△」として出します。パスは設定ファイルからの相対です。

書き出しはFigmaから返ったものを保存し、トークン・部品・画面の生成器の入力にします。対応表はID・名前と実装の接続だけを持ち、見た目の期待値を手で写しません。

## 5. 大きい画面を分割して取得する

`export_frames.js` の `TRANSFER_MODE` を `manifest` にすると、画面ID・名前・節・全行数・行ハッシュ・全体ハッシュを返します。`ONLY_IDS` で対象画面を絞れます。

次に `TRANSFER_MODE` を `rows` にし、`ROW_INDICES` に必要な行の番号を指定します。範囲が大きすぎる場合は、転送前に分割が必要だと説明します。古い書き出しと行ハッシュを照合し、変わった行だけ取得できます。

「読めなかったもの」は manifest と行の断片には件数とハッシュだけが載ります。本体は `TRANSFER_MODE` を `notread` にし、`NOT_READ_RANGE`（`[始め, 終わり)`）で分けて取り、`--chunks` に一緒に渡します（#182。毎回全部を返すと 1 画面 7〜10KB になり、取れる行が減っていました）。

```sh
python3 design/harness/tools/frame_io.py --manifest manifest.json --chunks rows-a.json rows-b.json notread-0.json --previous design/figma/frames.json
```

標準出力に復元した完全なJSONが出ます。欠けた行・異なる版・誤ったハッシュがある場合は停止します。成功した出力だけを案件の保存手順で保存します。部分取得をそのままframes.jsonとして扱いません。

画面の生成器は `frame_io.screen_mapping(frames, mapping, frame_id)` で対応表を引けます。IDを優先し、名前だけの照合で同名画面があれば停止します。古い部分一致の宣言は、案件側でIDまたは一意な名前へ移行します。

## 6. 改名と鮮度の更新を確認する

```sh
python3 design/harness/tools/figma_change_check.py --before old-components.json --after design/figma/components.json --references design/component-map.json design/screen-map.json site
```

同じノードIDの名前・種類の変更と古い参照候補を出します。候補は文字列検索で、意味の判定ではありません。IDが変わる再作成は自動で対応付けません。

線幅・マスク・固定位置をハッシュに含める変更で、以前の鮮度記録とハッシュが食い違います。まず書き出し本体と生成物を更新し、案件の `figma_freshness.py --update` で記録し直します。ハッシュ方式だけが変わったことを確認した場合に限り、既存手順の `--force` を使います。Figmaの未反映まで強制的に通しません。

文字スタイルをまとめて改名したときは、`--before`・`--after` に styles.json を渡します。**古い名前が別の段に付け直されている**と、古い名前の指示が消えずに別の段に当たるので、名指しします。

鍵（FIGMA_TOKEN）を使わない案件の鮮度の確かめと、画面の移動・退役の台帳は [figma-direct.md](figma-direct.md) に手順があります。

## 7. Webの照合検査を組む

色・寸法・ぼかし・変異の期待値は、variables.json・frames.jsonまたはそこから機械生成した出力を読みます。測定対象を生成する実装コードから期待値を作りません。

`design/expectations.json` では、測定スクリプトも検査対象として宣言します。

```json
{
  "dirs": ["scripts/measure"],
  "export_globs": ["design/figma/", "variables.json", "frames.json"],
  "check_web_literals": true
}
```

```sh
python3 design/harness/tools/expectation_source_check.py --config design/expectations.json
```

この追加検査はJavaScriptの比較式と、evaluateへ渡す文字列内の直書きを見ます。関数・ファイルをまたぐ期待値の出どころは追跡していません。未解析件数があれば、コード全体を検証済みと報告しません。

## 8. ChromiumとWebKitで操作と描画を見る

ハーネスのディレクトリでブラウザを用意します。**画面の検査は Linux では未検証です**（試験は Mac だけで回しています）。Linux で回すと、書体とマウスの扱いの違いで結果が変わることがあり、OS の依存も別に要ります。

```sh
npx --no-install playwright install chromium webkit
node --test attack/web_browser_test.mjs
```

**案件でも Playwright を使うなら、版をハーネスの `package.json` と同じ数字（いまは 1.63.0）に固定します。**版ごとに別のブラウザが要るので、違うと、片方だけ入れた機体で画面の段が落ちます。ハーネスのピンを上げたら、案件の版も見直します。`web_setup_check.py` が照らします。

案件側はローカルプレビューのURLと対象を `design/web-browser.json` に指定します。scrollとvectorsは両方必須です。ブラウザはホイール操作でスクロール位置が変わるか、VECTORを隠すと画素が変わるかを測ります。

```json
{
  "pages": [{
    "url": "http://127.0.0.1:8802/index.html",
    "scroll": ["[data-scroll-container]"],
    "vectors": ["[data-primary-vector]"]
  }]
}
```

```sh
node design/harness/engine/web_browser_check.mjs design/web-browser.json
```

### HTTP の番号と、JavaScript が無効のときの案内（#217）

404 の案内など、**スクリプトが動かなくても読めなければならない画面**を `responses` に書きます
（`pages` と一緒でも、これだけでも使えます）。

```json
{
  "responses": [
    {"url": "http://127.0.0.1:8802/no-such-page", "status": 404, "text": ["ページが見つかりません", "最初の画面へ"]},
    {"url": "http://127.0.0.1:8802/", "status": 200, "text": ["最初の画面"], "notText": ["見つかりません"]},
    {"url": "http://127.0.0.1:8802/app", "status": 200, "text": ["一覧"], "scriptOnly": "ログインの後にだけ使う画面"}
  ]
}
```

同じ URL を、JavaScript を有効にしたブラウザと無効にしたブラウザの両方（Chromium・WebKit）で開きます。
番号が違う（200 で返る見かけの404、404 で返るふつうの画面）・本文が空・`text` の文字が見えない・`notText` の
文字が見える、のどれでも不合格です。無効のときの画面は、サーバーが返した最初の HTML そのものです。
`text` の文字は、**あるかどうかだけでなく、読める所にあるか**を測ります。透明なまま（動きの始めの `opacity: 0`）・
動きの始めの位置のまま画面の外・読み込み中の幕の下・高さ 0 の枠の中・字の色が透明、のどれでも読めないとします。
下へスクロールすれば読める案内は通します。同じ文字が何か所かにあれば、1か所で読めれば通します。
`mask` を使った要素の中は、読めるかを測れないので終了コード2です。字と背景の色の差（白い背景の白い字）は見ません。
JavaScript が無効だと読めなくてよい画面は `scriptOnly` に理由を書きます（番号と `notText` は見ます）。
`responses` を書いていなければ、結果の `limits` に「見ていません」と出ます。

ブラウザが無ければ未検証として終了コード2で停止します。Safariの操作バー、iOS実機、指定外の画面・要素は未検証と出します。画像の印象による見た目の合否は判断しません。

配布版Chromiumを取得できず既存のChromeを使う場合は、設定に `chromiumChannel: "chrome"` を指定します。試験固定具では `HARNESS_TEST_CHROME_CHANNEL=chrome` を使います。結果には使用したchannelを出し、配布版Chromiumを試したことにはしません。

## 8.5 表示した画面を数値で点検する（2026-11-03）

`engine/web_render_check.mjs` は、**動きを有効にしたまま**（prefers-reduced-motion を付けずに）画面を開き、次を数えます。
画像の見比べはしません。要素の位置・計算済みのスタイル・当たり判定・アニメーションのイベントだけで判定します。

| 数えるもの | 中身 |
|---|---|
| clipped | 文字が、はみ出しを切る祖先（overflow: hidden・clip）に切られている |
| occluded | 文字の行の中心に、塗ってある別の要素（背景・画像・枠線・内側の影・疑似要素）が重なっている。または、字どうしが、字の塗られる範囲で重なっている（最初の画面だけ） |
| spill | 文字の要素の中身が、自分の枠からはみ出している |
| unitWrap | 数字と単位（円・%・px など）が別の行に分かれている |
| brokenImage | 読み込みに失敗した画像 |
| hidden | 読み込み直後・スクロールで現れた後・ホバーの後に、見えないままの画像と字 |
| flash | 一度見えてから消えた画像（一瞬消える）。画面の書き換えが遅い機械では、CSS と Web Animations の動きの間の濃さを計算して埋める。タイマーなどで消えて戻り、画面に出たか分からないときは、合格にせず「確かめられなかった」にする |
| cancel | 途中で打ち切られた動き（animationcancel・transitioncancel） |
| gap | 宣言した2つの要素の間隔が、Figma の値と違う |
| overlap | 重なってはいけない2つの要素が重なっている |
| unseen | `visible` に書いた要素が読めない（下） |
| status | 画面が 400 以上の番号を返した（中身は測らない）。その番号が正しい画面は、ページに `"status": 404` と書く |

**次は意図した作りなので、違反に数えません**（#233）。外した要素の数は結果の `passed`、名前は `passedNames` に型ごとに出ます（薄い飾りは相手と濃さ、hover・focus はどちらで出たかも付きます）。

| 型 | 外す条件 |
|---|---|
| 行の高さによる縦のはみ出し | 縦だけ（縦書きでは横だけ）のはみ出しで、量が「字の高さ − 行の高さ」の半分まで（それより大きければ spill）。**同じ文の行どうしの字が、高さの15%以上（2px 以上）重なるときは、量によらず spill** |
| スクロール枠の外 | 行の中心が、いまのスクロール枠の見える範囲の外にあり、**スクロールすれば字の1行が枠に入る**（潰れた枠・動かしても届かない位置の字は occluded）。送れる範囲は、実際に端まで送って測る（中央寄せ・右寄せの枠は、Chromium では左へ送れず、WebKit では送れる） |
| 枠に切られて描かれない行 | 行の中心が、`overflow: hidden` の枠の外にある（行数で切った文の続きなど。親の枠に切られた字は、別に clipped が数える） |
| 何も塗っていない物の下 | 上にある要素が、その字の所に、背景・画像・字・枠線・箱の外に引いた線（`outline`）・箇条書きの印・内側の影・入力値のどれも塗っていない（透明な入力欄・カード全体のリンク）。行の端だけを塗る疑似要素や中の要素も見る。SVG の絵は、描かれた線が字の範囲に入る大きさで見る。開いた shadow DOM の中も見る。**閉じた shadow DOM は中を見られないので、字の上にあれば通さず「中を見られない物が上にある」と止める**（下の `allow` の例） |
| 押せない薄い飾りの下 | 上が `pointer-events: none` で、濃さが半分より薄い（半分以上なら occluded）。**何枚も重なるときは、濃さを合わせて見る。字（疑似要素の字も）には使わない** |
| 押せる物の中の薄い色の下 | 上が、字と同じ `a`・`button`・`summary`・`label` か role の付いた押せる物の中にある、濃さが半分より薄い層（重ねたときの色など）。**外から覆う幕は、薄くても occluded** |
| hover・focus で出る物 | 見えている別の要素に重ねる・入れる要素に入ると、**計算済みの値で**不透明度 0.9 以上かつ visible になる |

字の下に引いた線（下線・罫線・真下の札の枠）は、重なりに数えません。字の並びの線（ベースライン）より下か、字の下の端の15%（2px 以上）までにだけかかる、
まっすぐな線だけです。字の真ん中を横切る線や、輪の弧がかかる形は occluded です。縦書きでは、左右の端に引いた線を同じに扱います
（字の列が行の真ん中からずれる書体では、ずれた分を引いて、実際の字の端から測ります）。

hover・focus は、規則が書いてあるかではなく、その状態の CSS を当てて測ります。次の物は、規則があっても `hidden` のままです:
style 属性の `opacity: 0` やもっと強い規則に負ける・重ねる相手が `pointer-events: none` か覆われている・
`:focus-within` の中に入れる要素が無い・**見えていない要素自身に重ねて出る**（`:focus-visible` を並べて書いても同じ。
壊れて隠れたボタンを通さないため）・`body:hover` のように画面全体に付けた規則で出る。自分に focus が入ったときだけ出る物は、**画面の中へのリンク（`href="#…"` の「本文へ」など）だけ**を通します。
ボタンや別の画面へのリンクは、隠れたまま壊れた物と見分けられないので `hidden` のままです。

許す型ごとの「止まる欠陥」と「通る作り」の一覧は、試験（`attack/web_render_test.mjs` の `ALLOWED`）が正です。

結果の `texts` には、見た字の数と、一度も画面に入らなかった（見ていない）字の数・名前が出ます。字も絵も1つも出ない画面は、合格ではなく「確かめられなかった」（2）です。

閉じた折りたたみ（`details`）の中など、描かれていない字は、どの検査でも数えません。

スクリプトで出し入れする説明は見分けられないので、これまでどおり `allow` に書きます。

案件側は `design/web-render.json` に書きます。**viewports には、同じ幅で高さだけを変えたものを2つ以上入れます**
（高さで位置が変わる配置は、1つの高さでは見つかりません）。間隔の値は Figma の書き出しから生成し、手で書きません。

```json
{
  "pages": [{
    "url": "http://127.0.0.1:8802/profile.html",
    "viewports": [{"width": 1440, "height": 960}, {"width": 1440, "height": 720}],
    "hover": ["[data-layout-id=\"card\"]"],
    "gaps": [{"a": "#title", "b": "#lead", "gap": 24}],
    "noOverlap": [["#row-text", "#gauge"]],
    "visible": [{"selector": "#source", "at": "load"}, {"selector": ".row-last", "at": "scroll"}],
    "allow": [{"check": "hidden", "selector": ".caption", "why": "ホバーで出す説明。止まっている間は隠す"}]
  }]
}
```

```sh
node design/harness/engine/web_render_check.mjs design/web-render.json
```

意図して隠しているもの・切っているものは `allow` に**理由（why）つき**で書きます。理由が無いと確かめずに止めます（終了コード2）。
`clipped` と `occluded` の `allow` には、**`by` に相手（切っている枠・上に重なっている要素）の selector** を書けます
（`{"check": "clipped", "selector": ".list p", "by": ".list", "why": "…"}`）。書くと、別の要素に切られた・隠れたときは
違反のまま残ります。相手は結果の `by` に出ます。列や一覧を丸ごと許す `allow` は、`by` を付けて絞ってください（#233）。
意図した取り消し線（値下げ前の値段など）を別の要素や親の `::after` で引くと、字の真ん中を横切る線として止まります。CSS の `text-decoration: line-through`
で引けば止まりません。引けないときと、閉じた shadow DOM の部品が字の上にあるときは、人が画面で確かめてから次のように外します。

```json
"allow": [
  {"check": "occluded", "selector": ".price-old", "by": ".price-old-line", "why": "値下げ前の値段の取り消し線"},
  {"check": "occluded", "selector": ".card p", "by": "x-badge", "why": "閉じた shadow DOM の印。字の右の余白だけを塗ることを画面で確かめた"}
]
```

下書きの組み立てにだけ出る要素（PREVIEW の帯など）は、`allow` ではなく `ignore` に書きます
（`"ignore": [{"selector": ".preview-banner", "why": "下書きだけに出る帯"}]`。ページごとか、設定の全体に書けます・#192）。
`ignore` の要素は、点検される側にも、上に重なる相手にもなりません（その下の要素が相手になります）。
`allow` は「その要素のその違反を許す」宣言なので、帯の下に入る本文ごとに書くと、本物の重なりまで隠れます。理由が無いと終了コード2です。
動きが落ち着かない・書体の読み込みが終わらない・記録が4枚に満たない・ブラウザが無いときも終了コード2です。

### 読めなければならない要素（#218）

スクロールすれば読める文字は、ふつうは指摘しません。**操作しなくても読めなければならない要素**は `visible` に書きます。

- `"at": "load"` … 最初の表示で、全部の行が、画面とすべての枠の見える範囲に入り、何にも覆われていない
- `"at": "scroll"` … 人が動かせる枠（`overflow: auto`・`scroll` と画面）を動かせば、1行ずつ読める。
  `overflow: hidden` の枠と `inert` の中は、人が動かせないので届いたことにしない

枠には**その要素自身の枠も入ります**。自分の `overflow: hidden` での省略（「…」）・行数の指定・1×1px の隠し方・
字の大きさ 0・`clip`・`clip-path`・透明な字の色も、読めないとします。中に読み上げ専用の字がある要素は、
見える字だけの要素を selector に書くか、その専用の字を `ignore` に書いてください（要素そのものを `ignore` に書いても、読めたことにはなりません）。`mask` を使った要素の中は、読めるかを測れないので終了コード2です。

要素が無ければ不合格です。`viewports` の全部で確かめるので、低い画面では読めなくてよい要素は、ページを分けて書きます。
画面の状態ごとに分けて書くときは、ページに `"name"`（結果に出る名前）を付けます。

### 画面が多いとき（#232）

```sh
node design/harness/engine/web_render_check.mjs --jobs 4 design/web-render.json
```

ブラウザ × 画面 × 幅と高さを1件として、束に分けて並べて測ります（設定に `"jobs": 4` と書いても同じ）。
最初に決めた予定の全件と、測り終えた件を突き合わせ、**欠けがあれば終了コード2**です（結果の `plan` に件数と一覧）。
段の実行役から回すと、時間切れのときも、測った件・違反のあった件・測っていない件が出ます。
並べる数を増やしすぎると、動きの記録が足りずに測れない件が出ます。そのときは減らしてください。

## 8.6 画面の枠を、承認された参照と照らす（#207・#234）

`engine/web_layout_check.mjs` は、画面の枠の位置と大きさを数値で照らします。照合をその場のスクリプトで書かず、
`design/web-layout.json` に宣言します。パスは、いま居る場所（`--root` で変えられる）からの相対です。

```json
{
  "references": {
    "figma": {"kind": "figma", "file": "design/figma/frames.json"},
    "公開版": {"kind": "approved", "file": "design/reference/dialog.json", "sha256": "…64桁…", "why": "この窓は Figma に無い",
            "approvedAt": "2026-12-01", "approvedWords": "この形でよいです"}
  },
  "screens": [{
    "name": "一覧・通常・1440", "url": "http://127.0.0.1:8802/list", "viewport": {"width": 1440, "height": 960},
    "steps": [{"click": "#filter"}],
    "parts": [
      {"name": "共通の部品", "reference": "figma", "frame": "12:34", "origin": "page",
       "nodes": {"12:40": "[data-figma=\"12:40\"]", "12:51": "#rows"},
       "skip": [{"node": "12:51", "dims": ["h"], "why": "実データの件数が違う", "undecided": "件数をそろえるか聞いている"}]},
      {"name": "絞り込みの窓", "reference": "公開版", "state": "絞り込み", "origin": "panel",
       "nodes": {"panel": "#panel", "ok": "#panel .ok"}}
    ]
  }],
  "exclude": [{"section": "旧版", "why": "公開しない"}, {"frame": "12:99", "why": "説明の絵"}],
  "lists": [{"name": "見やすさの検査", "file": "design/a11y.json", "at": "screens", "key": "url"}]
}
```

- **部位（parts）ごとに、参照・画面の ID・原点を書きます。**`origin` は `page`（画面の左上）か、原点にする枠の ID です。
  窓（モーダル）は、窓の枠を原点にすると、窓の中はその枠からの距離で照らします。**原点の枠そのものは、画面の中の位置で照らします。**
  開く場所が決まっていない窓は、原点の枠の `x`・`y` を `skip` に理由つきで書きます
- **書き出しの画面は、全部どこかに書きます。**状態や幅の違いも Figma では別の画面なので、同じ扱いです。載っていない画面は
  一覧で出て不合格です。照らさない画面は `exclude` に理由を書きます（書き出しに無い宣言も不合格）
- 照らすのは横・縦の位置、幅、高さです。**中身で高さが決まる枠（HUG）の高さも照らします。**照らせない寸法だけを `skip` に
  理由と、決定の引用（`decision`）か `undecided` を付けて書きます（8.9）。外した寸法も、実際のずれが結果に出ます。許す差は `tolerance`（既定 2px）です。広げるときは理由（`toleranceWhy`）が要り、結果の一番上（`warnings`）に、使った値と、2px なら違反になる寸法の名前が出ます。
  1つも照らしていない部位は「確かめられなかった」（2）です
- Figma の画面の幅と `viewport` の幅が違えば不合格です。窓だけを描いた画面など、外枠の無いものは部位に
  `"noFrame": "理由"` と書き、`origin` を枠の ID にします。参照に画面の中の位置が無いので、「原点の位置は照らしていません」と結果に出ます
- 画面に無い・見えていない・2つ以上に当たる枠は不合格です
- 開く前に通信を差し替えて、読み込み中・失敗の画面を作るときは、画面に `routes` を書きます（下）
- `lists` に、ほかの検査の対象の一覧を書くと、照らす画面がそこにも載っているかを見ます（載せない画面は `except` に理由）
- `nodes` に書いていない枠は、結果の `unmapped` と `notes` に**名前と ID** で出ます（落としません。全部書けば 0 件です）。
  中の枠を照らせない部品の数・照らしていない寸法と画面も `notes` に出ます
- 枠が続けて2回同じなら、落ち着いたと見て測ります。あとから高さが変わる画面は、`steps` に `{"waitFor": "…"}` を書いて待ってください
- ほかの物に覆われているかは見ません（8.5 の表示の点検の仕事です）
- `--jobs N`・途中経過・測り残しの扱いは、表示の点検（8.5）と同じです

**承認した時点の実測**は、画面に `"capture": {"panel": "#panel", "ok": "#panel .ok"}` を書いて作ります。

```sh
node design/harness/engine/web_layout_check.mjs --capture 絞り込み --out design/reference/dialog.json design/web-layout.json
```

作っただけでは承認になりません。**本人が承認してから**、出たハッシュと、承認した日
（`approvedAt`）・本人の言葉（`approvedWords`・原文）を `references` に書きます。中身が変わると止まります。承認した実測と照らした部位は、
理由・日・言葉つきで結果に出ます。**言葉が本物かは、機械では確かめられません。**
いまの実装をそのまま正解にしないでください（Figma にある枠は、Figma の書き出しを参照にします）。

### 通信の差し替えと、照らし方の宣言（#256）

中身の量で高さや位置が動く画面・画面幅から列を組む画面は、`skip` で外す前に、照らし方を変えて照らします。

```json
{"name": "一覧・取得に失敗", "url": "http://127.0.0.1:8802/list", "viewport": {"width": 1440, "height": 960},
 "routes": [{"url": "**/api/list", "status": 500, "body": "{}"}],
 "parts": [{"name": "本文", "reference": "figma", "frame": "12:34", "origin": "page",
   "nodes": {"12:40": "#intro", "12:51": "#rows", "12:60": "#main", "12:61": "#nav", "12:62": "#list"},
   "hugTolerance": {"why": "実データの量が違う", "undecided": "件数をそろえるか聞いている", "expectHeight": ["12:40"]},
   "relativeY": {"12:51": {"anchor": "12:40", "edge": "bottom", "why": "上の文の長さで動く"}},
   "responsiveGrid": {"container": "12:60", "first": "12:61", "rest": "12:62", "columns": 4, "why": "画面幅を4列に割って組む"}}]}
```

| 指定 | すること | 結果に出る物 |
|---|---|---|
| `routes`（画面） | 開く前に通信を差し替える。`status`（既定 200）・`body`・`contentType`（既定 JSON）を返すか、`"hang": true` で返さない（読み込み中のまま）。文字スタイル・対比の検査でも使える | **1回も起きなかった差し替えは不合格**（ふつうの画面を測って合格に見えるため） |
| `hugTolerance`（部位） | 中身で高さが決まる枠（HUG）の**高さだけ**を照らさない。`expectHeight` に書いた枠は照らす。理由と、`decision` か `undecided` が要る | 結果の一番上（`warnings`）に、外した枠の数・名前・実際のずれ |
| `relativeY`（部位） | 縦の位置を、基準の枠（`anchor`）の上端（`top`）か下端（`bottom`）からの距離で照らす | 画面の中の位置のずれと、基準の枠の名前（`notes`） |
| `responsiveGrid`（部位） | 左の枠（`first`）が1列、右の枠（`rest`）が残りの列を使う配置を、参照の外枠の幅と間隔から出した均等な列で照らす。画面の側の列の数・幅・間隔も見る | 直した列の幅と間隔（`notes`） |

- `relativeY` の基準は、`nodes` に書いた枠です。画面の側で ID を付けられない枠（区切りの線など）は、`"at": "hr:has(+ #rows)"` のように selector を書けば、基準にだけ使います。
  その枠は、高さだけを照らします。互いを基準にする宣言は受け付けません
- HUG かどうかは、書き出しの行（`sz=`・`layout=`）から決めます。親が Auto Layout でない字は、書き出しからは分からないので、高さも照らします

### 色と、認めた差（#236・#246）

参照に `"variables": "design/figma/variables.json"`（変数の書き出し）を足すと、照らす枠の**字の色と背景の色**も見ます。
Figma の色が見やすさの基準に届かなくても、実装で色を変えると落ちます（`DESIGN.md` の「Figma の値が基準に届かないとき」）。
不透明度は、自分と外側の枠の分を掛けて比べます。Figma で塗りの無い枠に実装で色を付けても落ちます。
絵・グラデーション・`filter`・重ね方（`mix-blend-mode`）・途中で色が変わる字・決まらないモードなど、照らせない色は `notes` に名前と理由で出ます。
疑似要素・影・上に重ねた別の要素で塗った色は見ていません。

参照と違うままにする所は、`skip` で外さずに、部位の `known` に**測った差**を書きます。

```json
"known": [
  {"node": "12:51", "measured": {"h": 16}, "why": "件数が違う", "decision": {"id": "140", "says": "帯の高さは、その場の値でよい"}},
  {"node": "12:60", "measured": {"color": "#595959"}, "why": "濃さを相談中", "undecided": "デザイナーに聞いている"}
]
```

差は「実装 − 参照」の px です。**差が無くなった・宣言と 2px を超えて違う・照らせなかったときは落ちます。**通ったときも、実測と宣言の両方が出ます。

## 8.7 文字スタイル表に無い字を止める（#224）

`engine/web_style_check.mjs` は、画面に見えている字の**大きさ・太さ・行の高さ・字間の組**が、文字スタイル表のどれかに当たるかを見ます。当たらなければ落ちます。

```json
{
  "styles": {"kind": "figma", "file": "design/figma/variables.json"},
  "decisions": ["design/DECISIONS.md"],
  "site": {"dir": "out", "url": "http://127.0.0.1:8802", "viewport": {"width": 1440, "height": 960},
           "exclude": [{"path": "/old/*", "why": "旧版"}]},
  "pages": [{"name": "絞り込みを開いた一覧", "url": "http://127.0.0.1:8802/list", "viewport": {"width": 390, "height": 844}, "steps": [{"click": "#filter"}]}],
  "ignore": [{"selector": ".draft-badge", "why": "下書きだけに出る"}],
  "known": [{"style": "15px/400/24px/0px", "measured": {"count": 12}, "why": "差し替え待ち", "undecided": "本人に聞いている"}]
}
```

- 表は、変数の書き出しの `textStyles`（変数に結んだ値はモードごとに展開）か、`{"kind": "table"}` で案件が書いた表です
- `site` を書くと、組み立てた出力の `.html` を全部開きます。**測らないページは `exclude` に理由を書きます**
- `known` の `style` は、結果に出る組をそのまま写します。件数が増えても減っても落ちます。`page` を書くと、そのページだけの宣言になります
- `ignore` で外した字は、件数と理由が毎回出ます。どのページでも当たらなくなった `ignore` は落ちます
- 開いた直後だけでなく、字が変わらなくなるまで待って測ります（`settleMs`・既定 5000。変わり続ければ 2）。まだ見えていない字の数は、結果の `hidden` に出ます
- 1行の入力欄と選ぶ欄の行の高さは、ブラウザが決めるので見ません（組には `-` と出ます）
- Figma の側で文字スタイルの付いていない文字を止めるには、`tools/figma_raw_values.py --kinds 文字 --known design/figma-raw-known.json` を段にします

## 8.8 文字以外の色の対比を知らせる（#230）

`engine/web_contrast_check.mjs` は、操作する部品の枠・フォーカスの印・選択の印が、隣の色に対して 3:1 あるかを見ます。
**`note` で呼び、止めません**（2026-12-23 ユーザー確定「いつも知らせるだけ」）。区切りの飾り線は対象外で、数だけ出ます。

```json
{
  "pages": [{"name": "一覧", "url": "http://127.0.0.1:8802/list", "viewport": {"width": 1440, "height": 960}}],
  "selected": [".nav .on"], "lines": [".meter"], "ignore": [{"selector": ".ad", "why": "外部の部品"}]
}
```

`selected` は選択の属性（`aria-selected` など）を持たない印、`lines` は飾りではない線を書く所です。
部品はあるのに1つも測れなかった画面は、確かめられなかった（2）です。iframe と shadow DOM の中は見ていません。
届かない色が Figma のとおりなら、実装で変えずに差し戻します。

## 8.9 例外の書き方は1つ（#236）

配置の `known` と `skip`・文字スタイルの `known`・Figma の直値の `--known` は、同じ形です。表示の点検の `allow` と Figma の点検の `allow` にも、同じ欄を足せます。

- `why`（理由）と `measured`（測った値か件数）
- `decision`: `{"id": "決定の番号か見出し", "says": "そこに書いてある文の一部（日付を除いて6文字以上・原文）"}`。設定の `decisions` に書いた記録に、
  その番号と文が**実際にあるか**を確かめます。無い・取り消された決定なら落ちます。
  番号は `137` でも `log:137` でも書けます。取り消しは、`supersedes: …` の行・その決定の「状態: 取り消し」・ほかの決定の「決定137 を取り消す」を読みます。
  見出しの中の番号つきの箇条書きは、その決定の文です（日付で始まる番号だけを、別の決定と読みます）
- まだ決まっていなければ、`decision` の代わりに `undecided`（誰に何を聞いているか）を書きます。通りますが、「本人の判断待ち」と毎回出ます。件数は、結果の一番上（`warnings`）か最後に1行で出ます
- 理由の文だけに「決定137 のとおり」と書くと、書き方の誤り（2）です。引用した文が例外の理由として合っているかは、機械では分かりません。監査で読みます

表示の点検の `allow` は、どのページでも当たらなくなったら落ちます（直ったなら消します）。`measured.count` を書いていない `allow` は、許した要素が増えても落ちないので、その数が `warnings` に出ます。

## 9. 関門へ接続する

`ci/verify.sh.template` を参照し、案件のverify入口と自動検査へ、禁止パターン、種まき、生成物一致、書き出しのハッシュ・鮮度、実装網羅、再現性、木の照合、期待値の出どころ、数値照合、WebKit、限界報告を接続します。

本番の関門はquickではなく全体検査です。`stage_check.py` で必要な段と終了コードが届いていることを確認します。まだ確認できない段は既存の期限付き宣言で理由を記録し、0件を合格に丸めません。

ブラウザで画面を読む段（8・8.5）は、検査用のサーバーのポートを固定しません。段の直前に `with_server '<サーバーを起こすコマンド @PORT@>'` と `server_config <設定.json>` を宣言し、段には `@CONFIG@` を渡します。検査ごとに空いているポートで起こし、段がどう終わっても止めます。段の途中でサーバーが止まるか入れ替わったら、段が 0 を返しても通過にしません（段の中からサーバーを止めないでください）。設定ファイルの `url`（上の例の `http://127.0.0.1:8802/…`）はそのままでよく、検査のときだけ、頭を差し替えた写しを読みます（README「環境が理由の中断を、不合格と分ける」）。

### push の前に検査する

```sh
mkdir -p .githooks
cp design/harness/ci/app-pre-push .githooks/pre-push
chmod +x .githooks/pre-push
git config core.hooksPath .githooks
bash design/verify.sh at HEAD
python3 design/harness/tools/hook_check.py
```

`core.hooksPath` は、クローンごとの設定です。リポジトリを配っても付いてこないので、**機体ごと・クローンごとに**設定します。
設定していないと、フックは1度も呼ばれず、検査なしで push されます。

push の前の検査は、押す版の写しで回します。依存や、git に入れない元データは、`design/checkout.json` に書いた物だけが写しに入ります
（書き方は README「用意する物は `design/checkout.json` に書く」）。git が無視していて、どこにも書いていない物があれば「準備不足」で止まり、書き方が出ます。

共通の「共有されているか」は案件外のレジストリを既定で読みません。隣接クローンを使う案件だけ、参照するパスを `--registry` で指定します。

## 10. 公開前にGitを確認する

deployとdeploy:textなど、すべての公開入口の先頭に接続します。

```sh
python3 design/harness/tools/deploy_check.py --root .
```

未コミット・未追跡・確認不能であれば公開を止めます。自動でadd・commit・pushはしません。ビルドが追跡ファイルを書き換える案件は、送信の直前にも確認します。Gitで無視されるビルド出力の正しさは、ビルドと生成物照合が担当します。

## 10.5 公開する成果物を選ぶ（#194・#211）

同じリポジトリに、配信していない旧版などがある案件だけが使います。`design/release-targets.json` が無ければ、何も変わりません。書き方の全体と限界は `tools/release_check.py` の冒頭にあります。

### 成果物と段

1. `design/release-targets.json` に、成果物（`targets`）と、材料（`inputs`）、**その成果物だけに要る段**（`stages`）を書きます。**どの成果物にも書いていない段は、全部の成果物に要ります。**新しい段を書き忘れても、黙って外れません
2. `bash design/verify.sh release app` で、app に要る段だけを回します。変更の無い作業ツリーで回します。回さなかった段は、名前と持ち主が毎回出ます
3. 公開の入口の先頭を、次の1行にします。`--target` を書かないと止まります

```sh
python3 design/harness/tools/deploy_check.py --root . --target app --env production --operation 公開
```

- push がきっかけで公開される案件は、操作に `"ref": "refs/heads/main"` と書きます。`ci/app-pre-push` が、押す先から成果物を決めます。公開の先でない push は、押す版の写しで全部を検査します（README「前からの不合格と、今回の分を見分ける」）
- CI でも同じ設定を使います。`bash design/verify.sh release app` のあと、組み立てる前に次を回します。**CI には会話の記録が無いので、承認は見ません**。承認は push の前（この機体）で見ます

```sh
python3 design/harness/tools/release_check.py judge --target app --expected-commit "$GITHUB_SHA"
```

- `design/stages.json` の「まだ測れない」と、失敗の予告は、公開の判定では効きません。確かめていない段が残っていれば止まります
- 自分で書いた `verify.sh` の案件は、段を `stage_run.py` で回して控えを残し、始めに `release_check.py plan`、終わりに `release_check.py record` を呼びます（雛形の `release` の所が見本です）。`step "名前"` の形で段を読めなければ、必須の段の名前を `allStages` に全部並べます
  - 段を足したら `allStages` にも足します。控えにあるのに設定に無い段は、**合格でも名指しして止めます**（報せの段と、ほかの成果物の段は除きます）。落とさない報せの段なら、`stage_run.py` に `--note` を付けて回します。付けていないと、報せの段だと分からずに止まります
  - `record` には、落ちた段の一覧も `--failed <ファイル>` で渡します（1行に `段の名前<タブ>終了コード`）。控えに結果が残らなかった失敗も拾うためです。**控えにも一覧にも残らない段は分かりません**

### 本人の承認

承認は、**成果物・出し先・操作・版が全部同じとき**だけ効きます。どれかが違えば、その操作だけが止まります。

1. `release_check.py ask --target app --env production --operation 公開` を回します。技術の残り（聞かずに直す物）と、本人に聞く文が分かれて出ます
2. 出た文を**そのまま**見せます。もう承認済みか、答えが届いていれば、そう出るので聞き直しません
3. 答えが来たら、同じ引数で `approve` を回します。**通るのは、返事の全部が承認の言い方のときだけです**（「はい」「OK」「進めてください」「お願いします」「公開して」など）。条件つき・別の話・知らない言い方・選んだ答えに付いた注記の条件は止まるので、言われたことに応えてから、もう一度聞きます。言葉は、会話の記録から取り出します。`design/release-approvals.json` だけを commit します（版が変わったとは数えません）

確かめられない段を、代わりの照合で進めたいときは、1 と 3 に `--instead '段の名前=代わりの照合の根拠=2027-01-31'` を足します。**補えるのは、未実施か中断の段だけです。**違反は補えません。補っても合格とは出ません。

毎回は聞かないと決まっている操作は、`approval` に `"ask"` ではなく、その決定を引用します（書き方は 8.9 と同じ）。

**AI が承認の記録を書いただけでは通りません**が、会話の記録や検査の控えはこの機体のファイルなので、作り替えまでは防げません。公開を AI だけで進められない形にしたいときは、GitHub の Environments の承認を使います。

## 10.6 既存の案件を Figma 正へ載せ替える（#165）

いまのコードの値を、正解として残しません。コードの骨格と処理は残し、見た目の値は Figma から作り直します。

1. **止める**: 作業の枝を作り、いまの全体の検査の結果を控えます（`bash design/verify.sh at HEAD`）。あとで `compare` の基準にします
2. **並べる**: `design/web-setup.json` の `source` を `figma` にし、`web_setup_check.py` で未済の手順を出します。消す物（手書きのトークン・古い部品・古い書き出し）を `leftovers` に書きます
3. **書き出す**: 4〜6 の手順で、変数・スタイル・部品・画面を書き出します
4. **つなぐ**: 対応表（Figma の部品と実装）を作り、トークンを生成物に替えます。**同じ値が無いとき、近い値で代用しません**
5. **置き換える**: 画面を1つずつ、直値と古いクラスを消して作り直し、8.6 で枠を照らします。1画面ごとに commit します
6. **消す**: `leftovers` の物を消します。残っていれば `web_setup_check.py` が落とします
7. **確かめる**: `bash design/verify.sh compare <1 の版>` で、前からの不合格と今回の分を見分けます。前からの分も直すまで、push は通りません

```json
{
  "source": "figma",
  "notNeeded": {"browser": "共通の部品だけの案件で、開くページが無い"},
  "leftovers": [
    {"what": "手書きのトークン", "paths": ["src/styles/tokens-old.css"]},
    {"what": "置き換え前の部品", "paths": ["src/components/legacy/**/*"]}
  ]
}
```

## 10.7 既存の案件に、ローカル試作を足す（#165）

本番の画面と同じリポジトリで試作するときは、**着手の前に**次を決めて `prototypes` に書きます。

```json
{
  "source": "figma",
  "prototypes": [{
    "path": "src/app/(proto)/list",
    "figma": "https://www.figma.com/design/<ファイル>?node-id=12-34",
    "parts": "design/component-map.json",
    "tokens": "src/styles/tokens.css",
    "data": "design/fixtures/list.json（実データから、個人の情報を除いた写し）",
    "checks": ["layout", "interaction"],
    "skip": {"accessibility": "文言が決まってから見る"},
    "build": "out",
    "absent": ["out/list*"]
  }]
}
```

| 項目 | 決めること |
|---|---|
| `figma` | 参照する画面。まだ無ければ「無い。本人の指示だけで作る」と書く |
| `parts`・`tokens` | 使い回す部品の対応表と、トークンの置き場。試作のために新しい値を作らない |
| `data` | 実データか見本か、どこから取ったか。見本のままの所を、実データのように見せない |
| `checks`・`skip` | 配置（`layout`・8.6）・操作（`interaction`・8）・アクセシビリティ（`accessibility`・8.5 の点検と 8.8）を見るか。見ない物には理由を書く |
| `build`・`absent` | 組み立てた出力の場所と、そこに在ってはいけない物 |

試作を公開から外すのは、案件の組み立ての設定です（書き出しの対象から外す・手元の環境変数があるときだけ画面を作る、など）。
`web_setup_check.py` は、組み立てたあとの出力に `absent` の物が無いかを見ます。出力が無ければ「未確認」（2）です。公開する成果物を
選ぶ案件（10.5）では、試作だけの段を、公開する成果物の `stages` に入れません。

試作を本番に上げるときは、試作で決めた値を正解にせず、10.6 の 4 と 5 をその画面に当てます。

## 11. 完了を報告する

検証できた範囲、未解析件数、未検証範囲、実行した試験と失敗、案件への取り込み状況を報告します。共有側の固定具が通っただけで、案件の本番・Figma実データ・iOS実機まで確認済みと報告しません。
