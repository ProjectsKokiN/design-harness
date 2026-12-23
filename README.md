# design-harness

**デザインハーネスの検査エンジンと道具の正本。** 全プロジェクト共通の仕組みは
ここに1本だけ置き、各プロジェクトには薄いシムと案件固有の記録だけを置く。

2026-08-28 に新設。それまで `design_check.py` は5案件に複製され、テンプレとの
差分が最大515行まで乖離していた（planttalk が `ignore_for_file` に対応しても
他の4本には届かない、という状態）。仕組みのアップデートを全プロジェクトへ
届けるため、置き場を上層に一本化した。

## 構成

| 場所 | 中身 |
|---|---|
| **`DESIGN.md`** | **全案件共通のデザイン憲法**（原則・品質フロア・検証の4段・語彙）。案件側はこれを参照し、写さない |
| `engine/design_check.py` | 禁止パターン検査エンジン（5案件の機能を統合した正本）。`token_sources` を書いた案件では、違反の文に同じ値のトークンの名前と定義の場所を出す（候補8） |
| `engine/react_web_check.py` | React構文解析の入口。Node・解析器が無いと未解析にする |
| `engine/react_web_check.mjs` | 固定版TypeScriptでTSX/JSXを解析し、生値と未解析件数を出す |
| `engine/web_render_check.mjs` | 動きを有効にしたまま画面を表示し、文字の切れ・隠れ・はみ出し・単位だけの改行・壊れた画像、隠れたままの画像と字・一瞬消える・打ち切られた動き、2つ以上の高さでの間隔と重なりを数値で数える（候補1・#176・#177）。下書きだけに出る要素は `ignore` で外す（#192） |
| `engine/web_browser_check.mjs` | Chromium・WebKitのスクロールとVECTORの画素を試す。実機Safariの限界も出す |
| `tools/frame_io.py` | 画面をIDで照合し、分割した行を件数・ハッシュで復元する |
| `tools/figma_change_check.py` | 同じノードIDでの改名・種類変更と古い参照候補を出す。名前が同じで key が変わった部品・変数（作り直し）も名指しする（候補6） |
| `tools/token_role_check.py` | 色のトークンを Figma の用途（scopes・役割の名前）と、Figma に実在する文字色 × 面の組み合わせで使っているか（CSS）。`--emit-flutter` で Flutter の用途の規則を Figma から生成し、`--check-flutter` で古くなっていないかを見る（候補3） |
| `tools/export_frames_rest.py` | 画面の書き出しを Figma の REST API から作る（`export_frames.js` と同じ行の形）。use_figma の1回の戻り（約18KB）を通らないので、大きい画面もファイルへ直接書ける。`--compare-hashes` で器の行と全行を照合する（#179） |
| `tools/export_components_rest.py` | 部品の書き出しを REST から作る（`export_components.js` と同じ形・セットの置き場所つき）。外したセットの置き場所も実測し、`--previous` から鮮度の記録（restDigests・bodyHash）を引き継ぐ（#185） |
| `tools/figma_http.py` | Figma の鍵を付けた読み取りを、許可した先（https・`api.figma.com`・`/v1/` の下）と読み取り（GET）だけに限る。転送は全部拒否し、鍵の値に空白・改行・制御文字があれば通信の前に止める。失敗の文に鍵・元の例外の文・応答の本文を出さない。`--check-callers` は、鍵を付ける通信がこの道具の外に無いかを見る（#221） |
| `tools/mode_consistency_check.py` | 画面の中で、同じ名前のモード（SP など）を持つコレクションどうしが別のモードになっている節点を報せる。書き出しの `modes=`（節点に明示したモード）を親から受け継いで見る（#191） |
| `tools/figma_raw_values.py` | Figma の中で変数・スタイルに結ばれていない色・角丸・余白・線の太さ・文字を並べる**報せ**（実装の合否には使わない）。意図した直値は Figma の節点の印（`harness`/`raw`）で外す（候補6） |
| `tools/design_coverage.py` | デザイナー本人が見た画面の割合。本人が会話で言ったら `--record` で記録し、見た目のファイルが変わると未判断に戻る（候補10） |
| `tools/stage_run.py` | 検査の段を時間切れつきで回す（止まったら子のプロセスごと止めて終了コード2）。`--repeat N` で同じ段を続けて回し、たまに落ちる検査を見つける（#174・#178） |
| `tools/deploy_check.py` | 公開前のGit状態を確認する。未コミット・未追跡・確認不能なら停止する |
| `docs/web-setup.md` | Web案件の導入・React・WebKit・期待値・公開前検査の接続手順 |
| `shims/design_check_shim.py` | 案件側に置く薄い入口のテンプレート |
| `tools/design_md_check.py` | 案件の DESIGN.md が共通の憲法を参照しているか・写していないか |
| **`rules/<stack>.json`** | **A層: スタック共通の禁止ルール**（生値の直書き。DS の値に依存しない） |
| **`tools/gen_rules.py`** | **B層の生成器**: 段の値が入るルールを tokens.json から作る（`--check` でズレを検出） |
| **`tools/gen_gate.py`** | **関門の合格条件の生成器**: `production-gate.md`（正本）から`gate/conditions.json` を作る（`--check` でズレを検出）。**条件が何件かを機械で持つ** |
| **`tools/seed_check.py`** | **種まき欠陥テスト**: ルールが実際に発火するか（ラチェットは対象数、これは発火件数） |
| **`tools/gen_notcaptured.py`** | **書き出しが読まなかったプロパティ**を一覧との差分から生成する。`gen_io.absent()` で問える |
| **`tools/shared_check.py`** | **「自分の機体だけ緑」を止める**: 既定ブランチとの衝突（CI が起動しない）／レジストリが枝に居る／受信箱が枝に取り残される／説明の裏取り |
| **`tools/platform_values_check.py`** | **複数ファイル・複数担当に散る1つの値**（表示名など）の一致を見る。「変えてはいけない値」も見る。ひな形は `templates/platform-values.json.template` |
| **`tools/decisions_check.py`** | **決定の取り消し**（`supersedes`）を機械で扱う。取り消された決定を実装が引用していたら落とす |
| **`tools/impl_duplication_check.py`** | **実装の中の重複**（同じ絵を2か所で組んでいる）。**分母が実装側**の唯一の道具 |
| **`tools/appicon_check.py`** | **アプリアイコン**が宣言どおりに揃っているか（iOS は `Contents.json`、Android は適応アイコンの3層）。**外周の切り落としは注意だけ**——載せ方はデザイナーの判断 |
| **`tools/interaction_check.py`** | **押した状態を試験が描いているか**（`tap` だけの試験を落とす）と、**Figma に無い変異の組み合わせ**の一覧 |
| **`tools/route_check.py`** | **画面をまたぐ矛盾**: どこからも行けない行き先・定義されていない行き先へ行こうとする箇所（2026-09-04 に aub から回収） |
| **`tools/export_sanity_check.py`** | **書き出しの中だけで見つかる矛盾**を実装の前に出す（子が親の中身より広い・余りが薄い）。並び順を仮定せず位置と幅で見る |
| **`tools/situations_check.py`** | **守る状況を機能から導く**（許可拒否・圏外・文字倍率…）。実機で確かめた記録を持ち、**関わる実装が変わったときだけ**再確認を求める |
| **`tools/impl_value_check.py`** | **実装の中だけの数値**を見つける（出どころが無い値）。`--components` は**部品が Figma 由来の数を持っていないか**を見る（名前付き定数でも逃げられない）。**`clamp` の係数はトークンから導く**（#104・2026-09-10。`N = トークン ÷ canvasWidth × 100`。版面幅は道具に埋め込まず案件の設定。上限が生値なら結びが切れるので名指し） |
| **`tools/screen_export_check.py`** | **画面のノード木が全部書き出されているか**（記録層を消せる前提条件）。「在る」と「足りている」を分ける |
| **`tools/hollow_check.py`** | **空振りの検査**: 例外を捨てる・期待値の自己参照・緩い finder・誰も見ていない文字。**検査は回っているのに中身が空**の形を見る。**Web（`*.test.mjs`）も歩く**（#106・2026-09-10）: CSS の規則を狙った物より広く拾う finder——括られていない選択・主語で見ていない判定——を見つける。スタックは検査の拡張子から導く |
| **`tools/privacy_check.py`** | **公開してよいものだけが入っているか**（ホーム下の絶対パス・メールアドレス）。**公開リポジトリなのに、手で書いた文書へ個人の情報が入った**（2026-09-06・ホーム下のパス 407 箇所。気づいたのは翌日）。`generated_check` は印を持つ生成物だけ、`portable_check` は文字コードとパス区切りが対象で、**手書きの文書に当たる入り口が無かった**。氏名と機体名は**伏せ字にできないので対象外**（検査に書くと本末転倒）と出力に明記する |
| **`tools/portable_check.py`** | **Windows でだけ落ちる書き方**（`encoding=` 抜け・素のコマンド名）と、cp932 で全道具を回して死なないか |
| **`tools/reachability_check.py`** | **共有層が `~/.claude` を実行時に読んでいないか**（CI と他人のクローンには無い）。落ちるか、黙って緑になる。理由つきの `# reachability-ok:` で除外 |
| **`tools/generated.py`** | **そのファイルは生成物か**を1か所で決める（生成器の書いた印から導出。一覧は宣言しない）。`machine_scope` と `generated_check` が共有 |
| **`tools/generated_check.py`** | **生成物に機体固有の文字列が入っていないか**（ホームの下の絶対パス・円記号の区切り）。生成物を `shared` にする前提の安全装置 |
| `tools/_utf8.py` | 出力の文字コードで死なないようにする（各道具が import するだけ。単体では回さない） |
| `tools/_worktree.py` | **いま手を入れているファイル**（作業ツリー＋どのリモートにも無いコミット）を集める（各道具が import するだけ）。`figma_freshness`（変わった部品が作業と関係あるか・#138）と `not_yet_check`（Figma の作り直し中に無関係な push を通すか・#147）が同じ読み方で使う |
| `tools/_submodules.py` | **submodule の置き場を `.gitmodules` から導く**（各道具が import するだけ。単体では回さない）。名前で `harness` を外していたため、ハーネス一式を `site/design/harness/` に置く案件では**案件のファイルまで全部外れて0 件**になっていた（#97 / #105） |
| `tools/issue_scan.py` | 前回まとめた日時以降のやりとりを取り出す（`/harness-issues` が使う） |
| **`seeds/<stack>/`** | 種のひな形（わざと違反させたコード）。案件の `design/seeds/` へコピーする |
| **`tools/gen_io.py`** | **生成器の入出力の基盤**（書き出しを読む・件数を照合・生成物を LF で書く・色の変換） |
| **`tools/issue_sync.py`** | **直せていない課題を GitHub の Issue に写す**（`--check` は網なし・`--inbox` は全リポジトリ一覧） |
| **`tools/duplication_check.py`** | **案件をまたぐ複製を見つける**（回収の候補を機械で出す）。設定は `duplication.json` |
| **`tools/gen_verify.py`** | **生成し直して差分が出たら落ちる**（台帳 `generators.json` が唯一の正）。案件ごとの複製を 2026-09-02 に共有化 |
| **`exporters/_preamble.js`** | 書き出し器のひな形（許可リスト・器が数える・同名で止まる） |
| **`tools/figma_names.py`** | **Figma 名 → 識別子の規則の正本**（2026-09-02 に aub から回収）。生成器も検査もここを import する |
| **`tools/machine_scope.py`** | **検査の段を、その失敗を起こせる機体に結び直す**（`--owns` で段を結び、`--check` で担当外の変更を落とす） |
| `templates/machine-scope.json` | 担当の宣言のひな形（案件の `design/` へコピーする） |
| **`tools/gap_report.py`** | **検査が見なかったものを機械が出す**（完了レポートの「限界」を自己申告にしない） |
| **`tools/expectation_source_check.py`** | 照合テストの期待値が書き出し由来か（手書きの期待値を禁じる） |
| **`tools/digest_check.py`** | **書き出しの中身のハッシュ**（`$meta.payloadDigest`）を、一覧を持たず `design/figma/*.json` 全部で照合する。ハッシュの無い書き出しを名指しする |
| **`tools/exporter_check.py`** | 書き出しを作った器が保存され、ハッシュが一致するか |
| **`tools/tree_test_check.py`** | 条件9 の網羅（状態・スロットを持つセットにテストがあるか） |
| **`tools/stage_check.py`** | **verify.sh の各段が「落ちるところを見た」道具か**（self-test の有無と結果） |
| **`tools/fingerprint_parity.py`** | ハッシュが JS と Python で同じ値になるか（非 ASCII の固定具で照合） |
| **`fingerprint/text_digest.{py,mjs}`** | テキストハッシュの正本（両言語）。**案件が自前で書かない** |
| `tools/staleness_check.py` | 下流が上流より古くないか（鮮度差） |
| `tools/impl_coverage_check.py` | **実装網羅（条件7）**: Figma にあるものが全部実装されているか。トークンは完全一致で照合 |
| `tools/check_render_gaps.py` | **再現性の判定（条件5）**: 値が合っても描画で別物になる指定と、判定の網羅 |
| `tools/page_scope_check.py` | 参照してよい Figma ページをフェーズで縛る |
| **`tools/pin_check.py`** | **submodule のピンが上流の既定ブランチから遅れていないか**。枝の途中を指していたら落とす。遅れの中に**この案件が使っている道具の変更**が含まれれば名指しする |
| `tools/ci_path_check.py` | 案内しているパスが実在するか / rules.json の extends が CI から解決できるか（`--rules`） |
| **`tools/readme_check.py`** | **この表がディスクと合っているか**（手で保守する一覧は古くなる） |
| `tools/figma_freshness.py` | 書き出しが Figma より古くないか（ハッシュ） |
| `tools/gen_input_check.py` | 生成器・照合の入力が書き出しだけか（記録層の廃止・2026-08-29） |
| `tools/coverage_check.py` | 照合体制（**参考**。条件2 は 2026-09-03 に廃止）: 照合相手が書き出しだけか |
| `ci/verify.sh.template` | 統合検査の入口の雛形（必須段を減らさない）。**`quick` は関門ではありません**。push 前の関門（`ci/app-pre-push`）は全体を回します。`quick` は走った段だけで判定し、落ちた段が「まだ測れない段の宣言」で覆われていれば 0 で抜けるので、関門に使うと**テストを走らせないまま通ります**（2026-09-28・FlashEnglish の指摘。3 案件とも関門は全体を回していることを確かめた） |
| `tools/harness_stats.py` | 発火ログを**箇所**で集計（任意の道具。2026-08-29 に「仕組改善層」としては廃止。2026-09-28 に落ちる不具合と数え方を直し、self-test を持った） |
| `tools/contact_sheet.py` | golden を1枚のタイルに |
| `tools/token_query.py` | 値からトークン名の逆引き |
| `vocab/_vocab.json` | status / blockedBy / origin の語彙の正本 |
| `attack/engine_attack_test.py` | エンジンの妨害テスト（全機能に「落ちるケース」を持つ） |
| `attack/figma_http_break_test.py` | **Figma の鍵の守りを1つずつ壊し、self-test が落ちることを見る**（#221）。壊し方の一覧を持つ。写しで行い、外への通信は塞ぐ。守りを変えたら、壊し方も足す |
| `attack/verify_template_test.py` | **統合検査の元ファイルを、道具を全部作り物にした案件で丸ごと回す**（2026-09-28）。段の判定・「これから直す段」の要約・出口を見る。それまで回す試験が無く、#139 の取り込みで 3 つ抜けていた（quick の出口で要約が出ない・名前の一部で予告扱い・合う段の無い予告を黙る） |
| `tools/figma_freshness.py --vocab-check` | **読むべきプロパティの一覧（分母）に穴が無いか**（#86。ハッシュの項目と突き合わせ、棚卸しの期限も見る。分母に穴があると「読めていない0件」が嘘になる） |
| `tools/machine_scope.py --check-paths` | **担当の宣言が実体を指しているか**（#80。改名でずれると静かに担当なしになる。これから作るものは `$これから作る` に理由つきで） |
| **`tools/hook_check.py`** | **押す前の関門が、この機体で実際に効いているか**（`core.hooksPath` はクローンごとのローカル設定で、リポジトリを配っても付いてこない。2026-09-07、未設定のクローンから `verify.sh` が赤いまま push が通った） |
| **`tools/artifact_provenance.py`** | **配った物から、どのコードで作ったかが分かるか**（名前の形は決めず、**この repo に実在するコミットが取り出せるか**だけを見る。iOS の `.ipa` には何も残っていなかった。**その名前は製品名なので案件ごとに違う**——決め打ちしない。配布物が0件なら `2`） |
| **`tools/spacing_owner_check.py`** | **余白・寸法のトークンを持つ実装要素が、対応表の Figma ノードに対応しているか**（#108。値は全部正しいのに積み上がりが 60px ずれた形。座標では解かず、**対応の無い要素が余白トークンを持っていたら赤**。追加クラスは別の要素・部品の中は部品の責任。2026-11-03 から、`componentCss` を書いた案件では**部品の中・部品の内側の余白を部品の CSS 以外から変えたら赤**（候補4・部品の余白は部品が持つ）） |
| `tools/handoff_check.py` | 引き継ぎの記録（`SESSION_LOG.md`）が、いまの作業から離れていないか（#114）。先頭のエントリに**宣言した節**があるか・**数は時点のものだと断る一文**があるか・**最後にログを直してからコミットを重ねすぎていないか**の3つを見る。**中身は読まない**<br>書式は案件が `design/handoff.json` に宣言する。それまでこの検査はハーネスに無く、**案件ごとに実装がバラバラ**だった（aub は Python・FlashEnglish は Dart・PlantTalk は無し）。aub の実害: 先頭のエントリが「12段・149件」のまま**64 コミット**入っていなかった（実際は 26 段・604 件） |
| `tools/inbox_tool.py` | 受信箱（MACHINE_TASKS.md）の節を**道具で**足す・完了にする・対象の commit を確かめる（#69: regex を手で書いて 3 台が同じ形で受信箱を削った / #71: 依頼に対象の commit が無く古い版が 2 回配られた / #89: 横断の受信箱で `--add` が案件の書式を書き、`--check-target` が**受信箱自身の sha と比べて黙って通していた**）<br>横断の受信箱（`対象: <リポジトリ名>@<sha>` を要求するもの）では `--add --target-repo <リポジトリ名>` が要ります。**どの受信箱かは受信箱自身の書式の説明から導きます**（ファイル名で決め打ちにしません） |
| `tools/swallow_check.py` | **溜めた指摘を早期 `return 0` で捨てている検査**を見つける（#69: aub の受信箱が 3 回削られ、2 回は緑だった形）。案件の `design/gen/*.py` にも当てる |
| **`attack/mutation_test.py`** | **変異試験**。各道具の「落とす」帰り道（`return 1` / `return 2`）を1本ずつ `return 0` に潰し、self-test が赤くなるかを見る。素通りは**その行の `# mutation-ok: 理由`** か `$patterns`（型）が無ければ落ちる。**要らなくなった印も落とす**（2026-09-05 の実測: 47% が素通りしていた。2026-09-06 に行番号の宣言を廃止・#79） |
| `tools/stage_check.py --min-coverage N` | **self-test が本体の N% を通ることを求める**（持っているだけでは何も証明していない） |
| `tools/stage_check.py --matrix <案件…>` | **段 × 案件の行列を導出する**（#76。どの案件でも走っていない段を名指しする。手で行列を組み直さない） |
| `tools/catalog_check.py` | 自作部品が、人の目で見られる場所（部品カタログ）に出ているか |
| `tools/config_schema_check.py` | 設定ファイルの**鍵と型だけ**を見る（#126） |
| `tools/doc_example_check.py` | 文書のコード例が、自分の禁止ルールに違反していないか |
| `tools/gate_summary.py` | 結果が **Figma との照合として何を保証しているか**を、関門の条件ごとに言う（判定は変えない。#135） |
| `tools/layout_check.py` | 画面の骨格が、書き出し（`frames.json`）のとおりに実装されているか（#133） |
| `tools/not_yet_check.py` | **まだ測れない段**を、理由と期限つきで宣言して関門だけ通す（中核の条件の違反は覆えない。#124・#134） |
| `tools/rules_selftest.py` | `rules.json` のルールが**本当に当たるか**を、同梱の仕込み（bad / good）で確かめる（#124） |
| `tools/save_hook_check.py` | 保存時のフックが、実際に違反を捕まえられるか（#125） |
| `tools/session_scope_check.py` | 1つのコミットが、2つの担当（セッション）にまたがっていないか |
| `tools/swift_symbol_check.py` | 実装が引いている名前（型・メンバ）が**実際に在るか**（型検査ではない） |
| `tools/syntax_check.py` | その言語として読めるか（構文）**だけ**を見る |
| `tools/_source_ext.py` | 案件のソースの拡張子を、宣言ではなく `design/rules.json` から導く（各道具が import するだけ。単体では回さない） |
| `ci/` | 各リポジトリへ配る workflow の雛形 |
| ~~`build/`~~ | **2026-09-07 に `machine-relay`（非公開）へ移しました。** ビルドの棚卸し・共有の規約・その検査は、**デザインの検査とは別の主題**で、さらに**機体のホームのパスや個人名が入る**ため、公開リポジトリに置きません（西川さん指示）。いまの置き場は `machine-relay` の `build/` と `analysis/` |

### 例外は「その行の印」で宣言する

一覧で例外を宣言すると、コードが動いたとき**赤くならずに死にます**（2026-09-06 の実測:
変異試験の除外11件のうち、効いていたのは3件だけで、2件は行が `return` ですらありませんでした・#79）。
だから例外は**その行に印を書きます**。書式は3本ともそろえています。

| 道具 | 印 | 何を許すか |
|---|---|---|
| `tools/swallow_check.py` | `# swallow-ok: 理由` | 溜めた指摘を見ないで帰る `return 0` |
| `tools/reachability_check.py` | `# reachability-ok: 理由` | 共有層が `~/.claude` を実行時に読む所 |
| `attack/mutation_test.py` | `# mutation-ok: 理由` | self-test で見られない「落とす」帰り道 |

**理由の無い印は落とします。** 印はコードと一緒に動くのでずれません。
`attack/mutation_test.py` は**要らなくなった印**（その行が落とす経路でないか、
self-test がすでに見ている）も落とします——一覧の宣言が黙って死ぬのと同じ形だからです。

## 憲法の分担（2026-08-29）

デザインの設計基準は**共通＋案件の変数**に分けます。検査エンジンを一本化したのと
同じ理由です——共通部分を各案件の DESIGN.md に手で写していたため、共通側を直しても
届きませんでした（FlashEnglish は156行のうち案件固有が4節だけ）。

| | 場所 | 中身 |
|---|---|---|
| 共通 | このリポジトリの `DESIGN.md` | 原則6つ・品質フロア（スタック別）・検証の4段・止まったときの区分・完了レポートの書式・モデルの使い分け |
| 案件 | `<案件>/DESIGN.md`（20〜40行） | 使うデザインシステム / スタック / 検証フェーズ / 承認済みの例外 / この案件だけの決まり |

案件側が共通の内容を写すと `tools/design_md_check.py` が落ちます。
案件側に必要な見出しは共通 `DESIGN.md` の ```required-sections``` 宣言が分母です。

## ルールの4層（2026-08-29）

`no-offscale-radius` の正規表現に角丸のスケールが**手で書き写されていた**。
Figma で段を変えた瞬間に静かに古くなる、という「手で写した層」だったので、
記録層・DESIGN.md と同じ処方（生成して、ズレを機械で見る）を当てた。

| 層 | 置き場 | 中身 | 誰が書くか |
|---|---|---|---|
| **A** | `design-harness/rules/<stack>.json` | 生値の直書き禁止。DS の値に依存しない | 手（ここ） |
| **B** | `<DS>/rules/<stack>.generated.json` | 段の値（角丸・ウェイトのスケール） | **`gen_rules.py` が生成** |
| **C** | `<DS>/rules/<stack>.json` | セマンティックの用途規約（`scope-*`）。DS の命名に依存 | 手（DS） |
| **D** | `<案件>/design/rules.json` | その案件だけの禁止 | 手（案件） |

**案件の rules.json が A・B・C を「並べて」継承する。入れ子にしない。**

```json
"extends": [
  "../../design-systems/<DS>/rules/flutter.json",            // C
  "../../design-systems/<DS>/rules/flutter.generated.json",  // B
  "../../design-harness/rules/flutter.json"                  // A
]
```

入れ子（案件 → DS → 共通）にすると、**extends を1段しか読まないエンジンで奥の層が
黙って落ちる**。2026-08-29 に FlashEnglish で実測: ルールが 12 → 7 に減り、
**それでも「違反なし」で exit 0** だった。submodule のピンが古いだけで起きる。

engine 側も再帰化した（循環検出・深さ上限つき）が、**並列に書くのが正しい**——
古いピンでも新しいエンジンでも同じ結果になるのは並列だけ。
同じ id が複数の層に載っても engine が1件に畳む（子が勝つ・上書きは注意を出す）。

### `expected_rules`（ルール数のラチェット）

```json
"expected_rules": 11
```

読み込めたルール数の下限。**上の 12→7 は `expected_targets`（ファイル数）を
素通りした。** 層が落ちる・パスを綴り間違える・ピンが古い、のどれでも件数が減るので、
数で止める。

### A 層に入れる基準

**生値の直書きを禁じるものだけ。** どの案件でも同じ答えになるものに限る。

- 入れない（建築上の好み）: import の層構造・命名・ファイル分割
  → `rules/<stack>-optional.json`（採用したい案件が extends する）
- 入れない（DS のトークン種に依存）: フォント・モーションのトークンが要るもの
  → その DS の C 層

**実例**: `no-direct-generated-import` を一度 A 層に上げたところ、FlashEnglish で
8件の違反が出た。aub の設計判断であって、FlashEnglish は意図的に逆の作りだった。

## 「検査が働いているか」を見る3つ

| 道具 | 数えるもの | 捕まえる失敗 |
|---|---|---|
| `attack/engine_attack_test.py` | エンジンの挙動 | エンジンが壊れた |
| `expected_targets`（engine） | 読んだファイル数 | 検査対象が黙って狭まった |
| `tools/seed_check.py` | **ルールごとの発火件数** | **ルールが黙って死んだ** |
| `attack/mutation_test.py` | **道具の「落とす」帰り道のうち self-test が見ている本数** | **道具の判定が黙って死んだ**（self-test はあるのに、その経路を試していない） |

`tools/gap_report.py` はこの3つの結果を合わせて「見なかったもの」を出す。
発火0のルールは、**種があれば「コードが綺麗」・無ければ「効いているか不明」**と
区別して報告する。

## 各プロジェクトへの導入

```bash
cd <プロジェクト>
git submodule add https://github.com/ProjectsKokiN/design-harness design/harness
cp design/harness/shims/design_check_shim.py design/design_check.py
# rules.json は従来どおり design/rules.json（互換）
```

hook・verify.sh・CI は従来どおり `design/design_check.py` を呼べばよい。
シムがエンジンへ委譲する。案件固有の判定（Figma に画面が無い対象の soften、
層の注意）はシムの `HOOKS` に書く。

エンジンの更新を取り込むには:

```bash
git -C design/harness pull origin main
```

## 「同じことを2か所に書かない」の適用先

| 何 | 正本 | 回収した日 |
|---|---|---|
| 検査エンジン | `engine/design_check.py` | 2026-08-28（5案件の複製・最大515行乖離） |
| デザインの憲法 | `DESIGN.md` | 2026-08-29（案件の DESIGN.md に手写し） |
| 段の値が入るルール | `tools/gen_rules.py` の生成物 | 2026-08-30（正規表現に手写し） |
| 関門の合格条件 | `tools/gen_gate.py` の生成物 | 2026-09-04（正本が ~/.claude にあり CI から読めない） |
| **識別子の規則** | **`tools/gen_io.py`** | **生成器の入出力の基盤**（書き出しを読む・件数を照合・生成物を LF で書く・色の変換） |
| **`tools/issue_sync.py`** | **直せていない課題を GitHub の Issue に写す**（`--check` は網なし・`--inbox` は全リポジトリ一覧） |
| **`tools/duplication_check.py`** | **案件をまたぐ複製を見つける**（回収の候補を機械で出す）。設定は `duplication.json` |
| **`tools/gen_verify.py`** | **生成し直して差分が出たら落ちる**（台帳 `generators.json` が唯一の正）。案件ごとの複製を 2026-09-02 に共有化 |
| **`exporters/_preamble.js`** | 書き出し器のひな形（許可リスト・器が数える・同名で止まる） |
| **`tools/figma_names.py`** | **2026-09-02**（`impl_coverage_check` が別実装を持ち、文書の「唯一の正」と食い違っていた） |

## 課題の流れ（2026-09-02 に決めた運用）

```
案件がハーネスで開発する
  → 課題が見つかる
  → 宣言する（allow / $warn_only / entries に why と期限）
  → issue_sync が Issue に写す（--apply）
  → **定期的に共有層のセッションがまとめて解く**（--inbox で一覧）
  → 直したら宣言を消す → Issue が閉じる（--apply）
```

| やること | コマンド |
|---|---|
| 溜まった課題を見る | `issue_sync.py --inbox` |
| 宣言を Issue に写す | `issue_sync.py --apply --root <案件>` |
| Issue の無い課題を知らせる（CI） | `issue_sync.py --check --root .` |
| 宣言する場所が無い課題を立てる | `issue_sync.py --new --title … --why … --closes-when …` |

**課題と「期限つきの決定」は期限で分けます。** 期限が遠い宣言は「いまは決着している」、
30日以内に近づいたら「やること」。手で印を付けないので、印の付け忘れが起きません。
実測（2026-09-02）: 宣言67件のうち、いま課題とするものは7件。

**Issue を立てる先は `blockedBy` で決まります。** 案件で見つかっても直す場所が
共有層なら、Issue は共有層に立ちます（`blockedBy: design-harness`）。
立てた URL は宣言に書き戻すので、同じ課題が二重に立ちません。

## 「この条件は、このスタックでは当てはまらない」を宣言する（2026-09-09・#102）

**関門の条件は全部満たす**のが正本の決まりです。ただし**スタックによっては
測る道具が回せない**ことがあります（条件5 の `check_render_gaps.py` は
`components.json` の flutter 判定を分母にしていて **Web では回せません**）。

**それまで宣言する置き場が無く、案件は「落ちたままか、黙って外すか」の二択**でした。
**黙って外すのは規律に反します。**

`<案件>/design/stages.json` に書きます。

```json
{
  "条件の適用外": {
    "5": {
      "why": "この案件は Web で、測る道具が Flutter の判定を分母にしている",
      "かわりに": "無い",
      "reviewBy": "2026-12-31"
    }
  }
}
```

**緩和（`緩和`）と同じ重さで扱います。**

- `why` と `reviewBy` が**要ります**。理由の無い宣言は受け付けません
- **期限を過ぎたら落ちます**（「まだこのスタックでは当てはまりませんか」）
- **正本に無い条件は宣言できません**（番号違い・廃止済みを弾く）
- **通ったときも件数を出します。** 要約は「すべて測っています」とは書かず、
  **「測っている N 件 / 当てはまらないと宣言 M 件」**と書き分けます——
  **測らないと決めたものを「測った」と言わないため**
- `かわりに` は任意ですが、**無いなら「無い」と書きます**。空欄だと
  「書き忘れ」と区別が付きません

**この宣言があるときだけ、その段の `measuredBy` を求めません**
（どこでも測らないのが、まさに言いたいことなので）。

## Figma の鍵を付ける通信は、1 か所だけ（2026-12-23・#221）

鍵（`X-Figma-Token`）を付けて通信するのは **`tools/figma_http.py` の `fetch_json()` だけ**です。
`export_frames_rest.py`・`export_components_rest.py`・`figma_freshness.py` は、そこを通して読みます。

**なぜ**: それまでは 2 か所が `urlopen` をそのまま呼んでいました。にせのサーバーとにせの値で確かめると、
別の host:port への転送（302）の先にも鍵が付いたまま送られ、鍵の値に改行があると
例外の文に**鍵の値がそのまま出ました**（`.env` の行末が CRLF だと、値の末尾に改行が付きます）。

| 守り | 中身 |
|---|---|
| 鍵の値の検査 | 空・空白・改行・制御文字・ASCII でない文字があれば、通信の前に止める。文に値も長さも出さない |
| 通信の直前の確認 | `https`・`api.figma.com`・`/v1/` の下・読み取り（GET）だけ |
| 転送の拒否 | 301・302・303・307・308 を全部拒否する。同じホストへの転送も追わない |
| 例外の受け方 | 失敗は `FigmaHttpError` にまとめ、種類と HTTP の番号だけを言う。元の例外の文・応答の本文は出さない |
| 次にすることの言い分け | 途中で切れた応答・429・500 番台は、使う人が直せない失敗（`FigmaHttpError.later`）。鮮度の道具は「時間を置いて回し直してください」と言う（終了コードは 2 のまま） |
| 自己試験のあいだの通信 | `closed_network()` が、127.0.0.1 のほかへの通信を塞ぐ。守りが壊れていても、にせの鍵が環境のプロキシや本物の Figma へ向かわない |

**道具を足すときは、自分で通信を始めないでください。** `python3 tools/figma_http.py --check-callers` が、
`tools/`・`engine/`・`shims/` の直下の `.py` にある `urlopen`・`http.client`・鍵のヘッダーの直書きを落とします（CI の段）。

**拾うのは、うっかり素直に書いた通信だけです。「0 件＝ほかに通信が無い」ではありません。** 拾えないもの:

- 見ない場所: 上の3つの下のフォルダ・`attack/`・`exporters/`・`ci/`・`fingerprint/`・案件の側の道具・`.mjs`・`.sh`
- `"X-Figma-Token: …"` のように値まで続けた文字列（curl の `-H`・f 文字列）と、`Authorization: Bearer`
- `subprocess`・`os.system` で呼ぶ curl、`urlretrieve`、`socket` と `ssl`
- `figma_http.py` の守りを外す書き方（`_policy` を位置引数や `**kw` で渡す・`check_request` の差し替え・`_opener` の直使い）

逆に、Figma と関係ない `urlopen` なども落とします。見逃してもらう印はありません。

読む先を足すときは `python3 tools/figma_http.py --check-url <URL>` で、許可されるかを先に確かめられます。

**いまの方式は個人アクセストークンだけです。** OAuth の読み取りは main にありません。

## ハーネスの中身を守る段は、**ハーネスの外に置く**（2026-09-09）

`ci/verify.sh.template` の先頭に、**`git` だけを使う段**があります。
**この段だけは、ハーネスの道具を1つも呼びません。**

**理由**: 道具を使うと、**その道具を書き換えれば無効化できます。**

**実測（2026-09-09・aub-familywalk）**: `design/harness/tools/machine_scope.py` の
`main` を `return 0` に書き換えて `design/verify.sh` を回したところ、
**結果は1文字も変わりませんでした**（攻撃あり rc=1・NG2 / 攻撃なし rc=1・**同じ NG2**）。
**書き換えは一切検知されていませんでした。**

**なぜ気づけないか**: 親リポジトリは submodule の **SHA しか記録しません**。
中身を書き換えてもコミットには残らないので、**書き換えたまま検査を通して push できます。**
`git status` には ` m design/harness` と出ますが、**それを見る検査がありませんでした。**

**段が見るもの**（4つとも落ちることを実測済み）:

| 攻撃 | 結果 |
|---|---|
| 道具を書き換える | **NG**（どのファイルかを名指し） |
| 道具を1本足す（未追跡） | **NG**（同上） |
| 違うコミットに切り替える | **NG**（いまと記録の SHA を並べる） |
| submodule を取り込んでいない | **NG（確かめられなかった）** |

**CI は毎回ピンから取り直すので、改ざんは CI には届きません。**
CI は最後の砦ですが、**気づくのが push のあと**になります。この段は手元で止めます。

## 機体で結果が変わる書き方（機械で見ていないもの）

`portable_check` が**見ている**のは、`str(Path)` の比較・`.replace("/", …)`・
`str(Path.relative_to(...))`・`encoding=` の欠落・外部コマンドの名前起動です。

**次のものは見ていません。決まりとして守ってください。**

| 書き方 | 何が起きるか |
|---|---|
| `write_text(..., encoding="utf-8")` で**改行を含む文字列**を書く | **Windows は `\n` を `\r\n` に変えます。** 改行そのものを試すコードでは、これが試験を壊します（2026-09-10 実測: CRLF 化のつもりで `replace(b"\n", b"\r\n")` を当てると `\r\r\n` ができ、ハッシュが一致しませんでした）。**`newline="\n"` を付けるか `write_bytes` を使ってください** |

**機械で見ていない理由**: 全部の `write_text` を咎めると**共有層で 185 件**出ました。
改行に敏感なファイルだけに絞っても **157 件**で、**実害は1件**でした。
**溢れる関門はまとめて宣言されて意味を失う**ので、入れていません
（Windows の薦め・確信度 中を、この実測を理由に採りませんでした）。

## self-test を持たない道具（意図的な例外）

「検査が働いているか」を見るのがこのリポジトリの主眼なので、**判定を出す道具は
必ず落ちるケースを持つ**。持たないものは、理由を明記した例外だけ。

| 道具 | 理由 |
|---|---|
| `contact_sheet` / `token_query` / `generated` | **合否を出さない**（人が見る道具・一覧を出すだけ）。`generated` の判定の側は `generated_check` が持ち、そちらは測っています |

**2026-09-28 に `harness_stats` をこの表から外しました。**`--self-test` を持ちました。合否を出さない道具でも、**自己検査が無いと壊れても気づけません**——案件のルートで説明どおりに呼ぶと `AttributeError` で落ちる状態が、誰にも気づかれずに続いていました（案件の入口のシムを読み、引数なしで `load_rules()` を呼んでいた）。

**2026-09-07 に、部品はこの表から要らなくなりました。** `_utf8` / `_submodules` / `figma_names` / `gen_io` は **`main()` を持たない共有の部品**で、単体で合否を出しません。`attack/mutation_test.py` が **`main()` の有無から導いて**分けるようにしたので、**一覧を宣言しなくてよくなりました**（宣言は古くなりますが、導出は古くなりません）。

**2026-09-06 に `pin_check` と `figma_freshness` をこの表から外しました。**
どちらも `--self-test` を持っています（ネットワークに触らない範囲を測る形になった）。
**表が古くなっていて、その道具の self-test が消えても例外として免除されるところでした。**
いま何が測られていないかは `python3 attack/mutation_test.py` が
「測れなかった道具」として毎回名前で出します（手で書いたこの表より新しい）。

**`figma_names` と `gen_io` は `def self_test` を持ちますが `--self-test` の旗がありません。**
`stage_check` からは「self-test あり」に見え、変異試験からは見えない二重帳簿です。
2026-09-06 に旗を足そうとしましたが、**`__main__` の引数の受け口は self-test から
実行できないので網羅が 52% → 48% に落ち、床（50%）を割りました**。
測れないコードを、grep を通すためだけに足すのはこの repo の規律に反するので**戻しました**。
どちらも落とす帰り道を持たないので、変異試験の対象になっても測るものはありません。

`design/design_check.py`（案件のシム → エンジン）は `--self-test` を持たないが、
**`attack/engine_attack_test.py` の39件がその役目**を果たす。`stage_check` からは
「外部の道具」として一覧に出る。

## 変えるときの決まり

- **段を足す前に、その道具が落ちるところを見る。** `--self-test` に落ちるケースを
  書き、`stage_check.py` が通ることを確かめる。文章の決まりでは守れなかった
  （aub 2026-08-29: 何も見ていない検査が緑で並び、1日に2回踏んだ）
- **エンジンを変えたら `python3 attack/engine_attack_test.py` を先に通す。**
  新機能には「落ちるケース」を必ず1つ足す（通ることの確認だけでは、
  何も見ていない可能性を排除できない）
- 案件で生まれた検査・語彙・治具は、ここへの回収を提案する
  （`mobile-implement-ui` の `references/feedback-rules.md`）
- 検査は対象を書き換えない（aub の verify.py の教訓: 上書きしてから比較すると
  同じコマンドが2つの答えを返す）

## 発火ログ（`.harness_log.jsonl`）の項目表

**書式が実装の中にしかなく、読むたびにキーを当てて外していました**（2026-09-04・#39）。
`rule_id` を想定して `None` が返り、キー一覧を出し直してから正しい名前が分かる、
という当て推量が起きます。**集計に問題が出たときは必ず生ログを読むので、そのたびに
同じことが起きます。**

1行 = 1件の観測（JSON Lines）。書いているのは `engine/design_check.py` の `note()`。

| キー | 型 | 意味 |
|---|---|---|
| `ts` | 文字列 | 観測した時刻（UTC の ISO 8601） |
| `rule` | 文字列 | ルールの id。**`rule_id` ではありません** |
| `severity` | 文字列 | `error` / `warn`（ルールの宣言のまま） |
| `file` | 文字列 | 案件のルートからの相対パス |
| `line` | 整数 | 行番号（1 始まり） |
| `kind` | 文字列 | 下の表を参照 |
| `ignored` | 真偽 | `kind == "ignored"` と同じ。**旧スキーマ互換なので新しく読まない** |
| `source` | 文字列 | どこから走ったか。環境変数 `HARNESS_SOURCE`（無ければ `QND_HARNESS_SOURCE`、既定 `hook`）。`test` のときはログを書かない |

`kind` の取りうる値:

| 値 | 意味 |
|---|---|
| `hit` | 違反として報告した |
| `ignored` | `harness-ignore` の印が有効で、見逃した |
| `ignored_no_reason` | 印はあるが**理由が短すぎる**ので見逃さなかった |
| `ignored_expired` | 印はあるが**期限切れ**なので見逃さなかった |
| `ignored_no_expiry` | 印はあるが**期限が無い**ので見逃さなかった |

**書式を変えたら、この表も同じコミットで直してください。**

**これは決まりではなく検査です。** `readme_check.py --log-schema` が
`engine/design_check.py` の `note()` が書くキーを読み取り、**この表に無いキーが
あれば落とします。** 表のほうを手で書き写す層にしないためです。

## 関係する正本

- ハーネスの手順・テンプレート: `~/.claude/skills/mobile-harness-setup/`
- 本番リリースの合格条件: **このリポジトリの `gate/production-gate.md`**（2026-09-06 に skills から移設。正本が repo の外にあると公開 CI で照合が空振りしていた）
- Web の参照実装: `qnd-database/site/design/harness/`
