#!/usr/bin/env python3
"""実装網羅の検査 — **Figma にあるものが、すべて実装されているか。**

2026-08-29 ユーザー確定のハーネス規則:

> Figma にあるコンポーネントは文字どおり全部実装する。Variables に登録されている
> トークン、スタイルもすべて実装する。**機械的に行い、AI がどれを作る・作らないを
> 判断しない。**

これは既存の規則「Figma に無い値は生成しない」「勝手な視覚的発明をしない」の
裏返しで、対になる。片方（無いものを作らない）だけがあり、もう片方
（あるものは全部作る）が無かったため、**AI が「使わないから作らない」を
独断で決められる状態**が残っていた。

## この検査が捕まえるもの

- 書き出し（figma/components.json ＋ frames.json の枠）にあるのに、対応表
  （component-map.json）の `impl` が空、または対応表に行そのものが無いもの
- 対応表にあるのに書き出しに無い名前（幽霊。名前の取り違え・Figma 側の削除）
- **プラットフォームの標準で実装した**と対応表の `standard` に書いたのに、その書き方
  （`uses`）が実装に出てこないもの。`why` と `decided`（ユーザーの決定の置き場）も要る
  （2026-09-25。宣言だけでは数えない。`check_standards()` を参照）

## この検査が捕まえないもの

- **実装の中身が正しいか。**`impl` にクラス名が書いてあれば実装ありと数える。
  値が Figma と一致しているかは照合体制（参考）と値照合テストの領域
- **トークンとスタイルの網羅。**生成器（design/gen/）を持つ案件は、
  書き出しから機械生成しているので構造的に100%になる。生成器を持たない案件は
  `--tokens` を渡すとテーマコードの識別子で見る（弱い判定。名前が出るかしか見ない）
- 確かめた方法: 対応表から1行消して落ちること、`impl` を空にして落ちることを
  self-test で確認（--self-test）

## 使い方

    python3 <harness>/tools/impl_coverage_check.py --config impl-coverage.json

config（パスはすべて config からの相対）:

    {
      "export": "../case-a-design-system/figma/components.json",
      "frames_export": "../case-a-design-system/figma/frames.json",
      "component_map": "design/component-map.json",
      "tokens_export": "../case-a-design-system/figma/variables.json",
      "styles_export": "../case-a-design-system/figma/styles.json",
      "generated_by": "design/gen/",
      "theme_globs": ["lib/theme/*.dart"]
    }

- `generated_by` があれば、トークンとスタイルは生成器が保証しているものとして
  数え、名前の存在では見ない（生成器がある＝書き出しから作っているため）
- `theme_globs` は生成器が無い案件向けの弱い判定
"""

import argparse
import json
from datetime import datetime, timezone
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from figma_names import to_identifier   # noqa: E402  規則の唯一の正

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _utf8  # noqa: F401  出力の文字コードで死なない（tools/_utf8.py）
# **案件の拡張子を rules.json から導く**（tools/_source_ext.py）。
# 道具に *.dart を直書きすると、Swift の案件で「0 件」のまま通る
from _source_ext import rglob_sources, is_generated  # noqa: E402


def figma_names(export_paths):
    """書き出し（複数ファイル）から、実装すべき名前の集合を返す。

    component set と単体 component だけでなく、**枠（frames.json の surfaces）も
    数える**。Header / Footer / ナビの枠は component set を持たないが実装は要る。
    片方の書き出ししか見ないと、実装済みのものを「幽霊」と誤検出する
    （2026-08-29 実測: FlashEnglish で Header / Footer / BottomNavigation の3件）。
    """
    names, excluded = set(), set()
    for export_path in export_paths:
        if not export_path or not export_path.exists():
            continue
        doc = json.loads(export_path.read_text(encoding="utf-8"))
        for key in ("componentSets", "singleComponents", "surfaces", "frames"):
            v = doc.get(key)
            if isinstance(v, dict):
                names |= set(v.keys())
            elif isinstance(v, list):
                names |= {e.get("name") for e in v
                          if isinstance(e, dict) and e.get("name")}
        excluded |= set((doc.get("$meta", {}).get("excluded") or {}).keys())
    return names - excluded, excluded


def declared_problems(export_paths):
    """書き出しが**単体 component を数えたか**を見る（2026-09-02 新設）。

    実害: FlashEnglish / 414 の器が `COMPONENT_SET` しか集めておらず、
    単体4件（Header / Footer / BottomNavigation / EmptyStates）が書き出しに
    1件も入っていなかった。**条件7 の分母が4件小さいまま**、どの検査からも
    見えなかった（`$meta.declared` が同じ間違った分母を持つので、段0の
    受け入れ条件も通る）。

    **「0件」でも宣言は要ります。** 宣言が無いのと0件は別です——
    前者は「数えていない」、後者は「数えて0だった」。
    """
    out = []
    for export_path in export_paths:
        if not export_path or not export_path.exists():
            continue
        doc = json.loads(export_path.read_text(encoding="utf-8"))
        if "componentSets" not in doc:
            continue                      # 部品の書き出しでなければ関係ない
        declared = (doc.get("$meta") or {}).get("declared") or {}
        if "singleComponents" not in doc and "singleComponents" not in declared:
            out.append(
                f"{export_path.name}: 単体の component を数えていません。\n"
                f"    器が `COMPONENT_SET` しか集めていない可能性があります"
                f"（2026-09-02 の実害: 単体4件が書き出しに入らず、条件7 の分母が"
                f"4件小さいままだった）。\n"
                f"    ひな形: design/harness/exporters/_preamble.js の collect()。\n"
                f"    本当に0件なら `\"singleComponents\": {{}}` を書いてください"
                f"（宣言が無いのと0件は別です）")
    return out


#: `impl` が指す実装の定義。Dart のトップレベルの宣言
#: 言語ごとの「型を宣言する語」。**言語から導きます。**（design-harness #130）
#:
#: 実害（planttalk-ios・2026-09-19）: ここが Dart のまま
#: `("class", "mixin", "enum", "extension", "typedef")` だったため、
#: **SwiftUI の View（ほぼ全部 `struct`）が 3 件とも「定義がありません」**になりました。
#: 対応表は正しいのに、Swift の案件では**必ず落ちます**。
#: `_source_ext.py` は 2026-09-18 に Swift へ対応したのに、この定数だけ取り残されていました。
DEF_BY_EXT = {
    ".dart": ("class", "mixin", "enum", "extension", "typedef"),
    ".swift": ("struct", "class", "enum", "actor", "protocol", "extension", "typealias"),
    ".kt": ("class", "object", "interface", "enum"),
    ".kts": ("class", "object", "interface", "enum"),
    ".ts": ("class", "interface", "type", "enum", "function", "const"),
    ".tsx": ("class", "interface", "type", "enum", "function", "const"),
    ".js": ("class", "function", "const"),
    ".jsx": ("class", "function", "const"),
}

#: 知らない拡張子のときに使う語。**全部の言語の和集合**です。
#: 狭めると「対応表が正しいのに落ちる」（#130 と同じ形）ので、**広いほうに倒します。**
#: 見落とす側に倒るのは承知のうえで、**知らない言語で嘘の赤を出さない**ほうを取ります。
IMPL_DEF_ANY = tuple(sorted({w for ws in DEF_BY_EXT.values() for w in ws}))

#: 既定（拡張子が分からない場合）。**旧 IMPL_DEF の名前は残しません**——
#: 残すと「どちらが効いているか」が読めなくなります
def def_words(path=None):
    """そのファイルの言語で、型を宣言する語を返す。"""
    if path is not None:
        w = DEF_BY_EXT.get(Path(path).suffix)
        if w:
            return w
    return IMPL_DEF_ANY


def impl_targets(value):
    """`impl` の値から、指している先の一覧を作る。**書き方が案件で違う。**

    受ける形: `"lib/ui/x.dart#AppButton"` / `"AppButton"` / それらの配列 /
    `{"class": "AppButton", "file": "lib/ui/x.dart"}`。
    """
    def one(x):
        if isinstance(x, str):
            return x.strip()
        if isinstance(x, dict):
            f = x.get("file") or x.get("path")
            c = x.get("class") or x.get("name")
            return f"{f}#{c}" if f and c else (c or f or "")
        return ""
    vals = value if isinstance(value, list) else [value]
    return [s for s in (one(v) for v in vals) if s]


def repo_root_of(start):
    """設定の置き場からリポジトリの根を探す。

    設定は案件の根に置くことも `design/` に置くこともある（案件A は根、FlashEnglish は
    どちらでも拾う）。**`base.parent` と決め打ちすると片方で必ず外れる**（#64 と同じ形）。
    `.git` か `pubspec.yaml` を上へたどって探し、見つからなければ元の場所に倒す。
    """
    cur = Path(start).resolve()
    for d in [cur, *cur.parents]:
        if (d / ".git").exists() or (d / "pubspec.yaml").exists():
            return d
    return cur


def check_impl_targets(map_path, root, lib_dir="lib"):
    """`impl` が**実在する実装を指しているか**を見る（2026-09-06 新設）。

    それまで `bool(c.get("impl"))` で「文字が入っていれば実装あり」と数えていました。
    値は `lib/ui/widgets/chips.dart#ChipsDefault` のような**人が書き写したパスとクラス名**
    なのに、**それが実在するかを共有層の誰も見ていませんでした**。

    実害の形: クラスかファイルを1つ改名した瞬間に宣言が実体を指さなくなりますが、
    **赤くなりません**。関門の**条件7（実装網羅 100%）が改名1つで空振りの緑**に変わります。
    同じ失敗は FlashEnglish で先に起きていて、案件が自分で試験を書いて塞いでいました
    （`test/design/component_map_paths_test.dart` に改名後の古いパス5件の実測が残っている）。
    **その塞ぎが共有層に無い**ので、他の案件は無防備でした。

    **名前だけの宣言**（`{"class": "AppButton"}` のようにパスを持たない形）は
    `lib/` があるときだけ見ます。無い案件では見ていないことを呼び出し側が必ず言います
    （0件を「綺麗」と読ませないため）。

    戻り: (指した先の総数, [(figma 名, 指した先, 理由)], 見ていない名前だけの宣言の数)
    """
    try:
        doc = json.loads(map_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return 0, [], 0
    comps = None
    if isinstance(doc, dict) and isinstance(doc.get("components"), list):
        comps = doc["components"]
    elif isinstance(doc, list):
        comps = doc
    if comps is None:
        return 0, [], 0       # 辞書の形は名前だけで、指す先を持たない
    lib = Path(root) / lib_dir
    texts = {}
    if lib.exists():
        for f in rglob_sources(lib):
            try:
                texts[f] = f.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue

    def defined_in(text, name, path=None):
        return re.search(r"\b(?:" + "|".join(def_words(path)) + r")\s+"
                         + re.escape(name) + r"\b", text) is not None

    bad, n, skipped = [], 0, 0
    for c in comps:
        if not isinstance(c, dict):
            continue
        figma = c.get("figma") or c.get("name") or "?"
        for target in impl_targets(c.get("impl")):
            n += 1
            if "#" in target:
                rel, cls = target.split("#", 1)
                f = Path(root) / rel
                if not f.exists():
                    bad.append((figma, target, "そのファイルがありません"))
                    continue
                try:
                    body = f.read_text(encoding="utf-8", errors="ignore")
                except OSError as e:
                    bad.append((figma, target, f"読めません（{e}）"))
                    continue
                if not defined_in(body, cls, f):
                    bad.append((figma, target, "そのファイルに定義がありません"))
            elif not texts:
                skipped += 1          # lib/ が無い。名前だけの宣言は見られない
            elif not any(defined_in(x, target, k) for k, x in texts.items()):
                bad.append((figma, target, f"{lib_dir}/ のどこにも定義がありません"))
    return n, bad, skipped


#: 行コメント・ブロックコメント（標準の使用を数えるときに外す）
_COMMENT_RX = re.compile(r"//[^\n]*|/\*.*?\*/", re.S)


_LINE_REF_RX = re.compile(r"\.md:\d+")
_HEADING_RX = re.compile(r"^#{1,6}\s+(.+?)\s*#*\s*$")


def decided_problem(ref, root):
    """`decided`（決定の置き場）が読めないときの理由。読めれば None（2026-09-30）。

    形は「ファイル#見出し」。ファイルは案件の根から見たパス。見出しは `#` の行の文字と
    完全一致で探す（前後の空白と末尾の `#` は無視）。
    """
    ref = ref.strip()
    if _LINE_REF_RX.search(ref):
        return (f"`decided` が行番号で書かれています（{ref}）。**行番号は文書に1行足すと"
                f"黙って別の文を指します。**「ファイル#見出し」で書いてください")
    if "#" not in ref:
        return f"`decided` は「ファイル#見出し」で書きます（いまは {ref}）"
    rel, heading = ref.split("#", 1)
    heading = heading.strip()
    f = Path(root) / rel.strip()
    try:
        lines = f.read_text(encoding="utf-8").splitlines()
    except OSError:
        return f"`decided` のファイルがありません: {rel.strip()}"
    for line in lines:
        m = _HEADING_RX.match(line)
        if m and m.group(1).strip() == heading:
            return None
    return (f"`decided` の見出しが {rel.strip()} にありません: {heading}"
            f"（見出しを消したか、名前を変えた可能性）")


def check_standards(map_path, root, lib_dir="lib"):
    """**プラットフォームの標準で実装した**部品を、実装ありと数えてよいかを見る（2026-09-25）。

    PlantTalk の `Icon` は `Image(systemName:)`、`Lists` / `Lists/Subtle` は SwiftUI の
    `List` で実装すると**ユーザーが決めている**（案件の DECISIONS.md に表で残っている）。
    それまで対応表にそれを書く手段が無く、`impl` を空にするしかなかったので
    「未実装」に数えられていた。段4 で宣言は測定の代わりにならなくなったので、
    **宣言だけでは数えない**:

        {"figma": "Icon", "impl": [],
         "standard": {"uses": "Image(systemName:",
                      "why": "SF Symbols で描く。Figma の Icon は表示用の器",
                      "decided": "DECISIONS.md#アイコンは SF Symbols で描く"}}

    - `uses` の文字列が、`lib_dir` の実装（コメントを外したもの）に**実際に出ること**を測る
    - `why` と `decided`（ユーザーの決定がどこに書いてあるか）が無ければ数えない。
      **AI がどれを作る・作らないを判断しない**（2026-08-29 の規則）ので、決めた人の記録を要る
    - **`decided` は「ファイル#見出し」で書き、そのファイルと見出しが実在するかを見る**
      （2026-09-30 ユーザー確定「2はBでいい。」）。行番号（`DECISIONS.md:1596`）は、
      文書に1行足すだけで黙って別の文を指すので受けない

    戻り: ({figma 名: uses}, [(figma 名, 理由)])
    """
    try:
        doc = json.loads(map_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}, []
    comps = doc.get("components") if isinstance(doc, dict) else None
    if not isinstance(comps, list):
        return {}, []
    decl = [(c.get("figma") or "?", c["standard"]) for c in comps
            if isinstance(c, dict) and c.get("standard") is not None]
    if not decl:
        return {}, []
    lib = Path(root) / lib_dir
    code = []
    if lib.exists():
        for f in rglob_sources(lib):
            try:
                code.append(_COMMENT_RX.sub("", f.read_text(encoding="utf-8", errors="ignore")))
            except OSError:
                continue
    ok, bad = {}, []
    for figma, st in decl:
        if not isinstance(st, dict):
            bad.append((figma, "`standard` は {uses, why, decided} の形で書きます"))
            continue
        missing = [k for k in ("uses", "why", "decided")
                   if not (isinstance(st.get(k), str) and st[k].strip())]
        if missing:
            bad.append((figma, f"`standard` に {' / '.join(missing)} がありません"
                               f"（決めた人の記録が無い宣言は数えません）"))
            continue
        why_ref = decided_problem(st["decided"], root)
        if why_ref:
            bad.append((figma, why_ref))
            continue
        if not code:
            bad.append((figma, f"`{lib_dir}/` に実装が無いので、`{st['uses']}` を"
                               f"使っているか**見ていません**"))
            continue
        if not any(st["uses"] in t for t in code):
            bad.append((figma, f"`{st['uses']}` が `{lib_dir}/` の実装のどこにも出てきません"
                               f"（コメントは数えません）"))
            continue
        ok[figma] = st["uses"]
    return ok, bad


def mapped_impl(map_path):
    """対応表から name → 実装があるか の対応を返す。**3つの形を受けます。**

    2026-09-04 に形を増やしました（#34）。それまで (1) の形しか読めず、
    **qnd-database だけ条件7が一度も走っていませんでした**（第2便で指摘してから
    数日間）。橋渡しの生成器を書いて通していましたが、**案件ごとに同じ生成器を
    書くことになります。**

    受ける形:

    (1) 配列（Figma → 実装）

        {"components": [{"figma": "Buttons/L", "impl": ["AppButtonL"]}]}

    (2) **辞書（実装 → Figma）**。QnD の `class-to-figma.json` はこの向き

        {"AppButton": "Buttons/L", "AppChip": ["Chips/Default", "Chips/Plain"]}

    (3) 辞書（Figma → 実装）

        {"Buttons/L": ["AppButtonL"], "Chips/Default": "AppChip"}

    (2) と (3) は**どちらも辞書**なので、鍵と値のどちらが Figma 名かを
    見分ける必要があります。**書き出しにある名前と照らして決めます**
    （`--map-direction` で明示もできます）。名前の一覧は呼び出し側が渡します。
    """
    doc = json.loads(map_path.read_text(encoding="utf-8"))
    if isinstance(doc, dict) and isinstance(doc.get("components"), list):
        out = {}
        for c in doc["components"]:
            name = c.get("figma")
            if name:
                out[name] = bool(c.get("impl"))
        return out
    return None          # 辞書の形。向きを決めるために呼び出し側で解く


def mapped_impl_dict(map_path, figma_names_set, direction=None):
    """辞書の形の対応表を name → 実装があるか に直す。

    `direction` は `"figma-to-impl"` / `"impl-to-figma"`。省くと**書き出しの
    名前と照らして決めます**（多く当たったほうを Figma 側とみなす）。
    """
    doc = json.loads(map_path.read_text(encoding="utf-8"))
    if not isinstance(doc, dict):
        return {}, "対応表が辞書でも配列でもありません"
    rows = {k: v for k, v in doc.items() if not k.startswith("$")}
    if not rows:
        return {}, "対応表が空です"

    def flat(v):
        if isinstance(v, str):
            return [v]
        if isinstance(v, list):
            return [x for x in v if isinstance(x, str)]
        return []

    if direction is None:
        as_key = sum(1 for k in rows if k in figma_names_set)
        as_val = sum(1 for v in rows.values() for x in flat(v)
                     if x in figma_names_set)
        if as_key == 0 and as_val == 0:
            return {}, ("対応表の鍵も値も、書き出しの名前と1つも一致しません。\n"
                        "  **向きを決められません。** --map-direction で"
                        "指定してください。")
        direction = "figma-to-impl" if as_key >= as_val else "impl-to-figma"

    out = {}
    if direction == "figma-to-impl":
        for k, v in rows.items():
            out[k] = bool(flat(v))
    else:
        for k, v in rows.items():
            for name in flat(v):
                out[name] = out.get(name, False) or bool(k)
    return out, None


#: **識別子の規則は tools/figma_names.py が唯一の正**（2026-09-02 に統合）。
#: それまでここに別実装があり、文書の「唯一の正」と食い違っていた
#: （`Icon/XXL` → ここ `iconXXL` / 文書 `iconXxl`）。planttalk の実測では、
#: この差が誤検出164件のうち21件の原因だった。
identifier_of = to_identifier

#: テーマコードから識別子を拾う。**部分文字列で判定しない**（2026-09-02）。
#: それまで `identifier_of(n) not in source` で見ていたため、短い識別子が
#: 長い識別子に飲まれていた（planttalk 実測: `solidNeutral5` ⊂ `solidNeutral50`
#: など19対。**長い方だけ実装すると短い方が「実装済み」と誤判定される**）。
IDENT_RX = re.compile(r"\b[A-Za-z_][A-Za-z0-9_]*\b")

#: 例外の期限。exporter_check / expectation_source_check と同じ書式にそろえる。
DATE_RX = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def token_names(doc):
    """書き出しから、トークン・スタイルの Figma 名を集める。

    **コレクションの下に `tokens` / `styles` の段を持つ形も読む**（#151・2026-09-28）。
    PlantTalk の tokens.json は各コレクションが `{$modes, $count, $publish, $note, tokens: {...}}`、
    スタイルが `{$count, $note, styles: {...}}` の形で、それまでは 1 件も拾えず
    「0 件を照合」のまま通っていた（この案件では、トークンの網羅が最初から照らされていなかった）。
    """
    names = []
    for coll in doc.values():
        if not isinstance(coll, dict):
            continue
        for k, v in coll.items():
            if isinstance(v, dict) and "name" in v:
                names.append(v["name"])
            elif isinstance(k, str) and "/" in k:
                names.append(k)
        for layer in ("tokens", "styles"):
            inner = coll.get(layer)
            if isinstance(inner, dict):
                names += [k for k in inner if isinstance(k, str) and not k.startswith("$")]
    # collections 形式（案件A / 414 の variables.json）
    for c in doc.get("collections", []) if isinstance(doc.get("collections"), list) else []:
        for v in c.get("variables", []):
            if isinstance(v, dict) and v.get("name"):
                names.append(v["name"])
    for kind in ("text", "paint", "effect"):
        for s in doc.get(kind, []) if isinstance(doc.get(kind), list) else []:
            if isinstance(s, dict) and s.get("name"):
                names.append(s["name"])
    return names


def allowed_tokens(conf, today):
    """例外の宣言。**why と reviewBy が無ければ落とす**（宣言できない検査は無視される）。

    書式は exporter_check.py / expectation_source_check.py と同じ。

        "allow_tokens": [
          {"prefix": "Solid/", "why": "Primitive は公開しない方針", "reviewBy": "2026-11-30"},
          {"name": "Family/EN", "why": "...", "reviewBy": "..."}
        ]
    """
    exact, prefixes, problems = set(), [], []
    for i, e in enumerate(conf.get("allow_tokens", [])):
        where = f"allow_tokens[{i}]"
        if not isinstance(e, dict):
            problems.append(f"{where}: 形が違います（辞書が要ります）")
            continue
        why, review = e.get("why"), e.get("reviewBy")
        if not why or len(str(why)) < 8:
            problems.append(f"{where}: why が要ります（なぜ実装しないのか。8文字以上）")
        if not review or not DATE_RX.match(str(review)):
            problems.append(f"{where}: reviewBy が要ります（YYYY-MM-DD）")
        elif str(review) < today:
            problems.append(f"{where}: reviewBy {review} を過ぎています"
                            f"（{e.get('name') or e.get('prefix')}）。"
                            f"実装するか、期限を引き直して理由を書き直してください")
        if e.get("name"):
            exact.add(e["name"])
        elif e.get("prefix"):
            prefixes.append(e["prefix"])
        else:
            problems.append(f"{where}: name か prefix が要ります")
    return exact, prefixes, problems


def check_tokens(conf, base, today):
    """トークン・スタイルの網羅。

    **完全一致で判定する。** テーマコードから識別子を集めて集合にし、所属を見る。
    """
    notes, problems = [], []
    gen = conf.get("generated_by")
    if gen:
        # **生成器は自分を証明する**（2026-09-02）。それまで
        # `(base / gen).exists()` だけを見ていたため、`design/gen/` という
        # **空のディレクトリがあるだけでトークン網羅の検査が全部消えて**いた。
        # 確かめていなかったのは「生成器が回されたか」「生成物がいまの
        # 書き出しと一致するか」の2つ。gen_verify がそれを見る。
        if not (base / gen).exists():
            problems.append(f"generated_by が指す場所がありません: {gen}")
            return [], notes, problems
        man = base / (conf.get("generator_manifest") or f"{gen}/generators.json")
        if not man.exists():
            problems.append(
                f"生成器の台帳がありません: {man}\n"
                f"    **生成器があると宣言していますが、一覧が1か所にありません。**\n"
                f"    一覧が複数あると、足し忘れた生成器を誰も回さず、生成物だけが"
                f"古くなります（案件A の 2026-08-29 の実害）")
            return [], notes, problems
        r = subprocess.run(
            # **--root を渡さない。** gen_verify は台帳の場所からルートを決める（台帳の親の親の親）。
            # ここで設定の親（base）を渡すと、設定を design/ に置いた案件で base が <repo>/design
            # になり、生成物を <repo>/design/lib/... に探して「生成器が何も書いていません」と
            # 誤診する（FlashEnglish の CI で生成器8本すべて NG・#64）。生成器自身は __file__
            # からルートを求めて正しい場所に書いているので、終了コードは 0 のまま
            [sys.executable, str(Path(__file__).resolve().parent / "gen_verify.py"),
             "--manifest", str(man)],
            capture_output=True, text=True, encoding="utf-8", errors="replace")
        if r.returncode != 0:
            problems.append(
                f"生成物が書き出しと一致していません（gen_verify）:\n"
                + "\n".join("    " + l for l in
                             (r.stdout + r.stderr).strip().splitlines()[:8]))
            return [], notes, problems
        n = len([l for l in r.stdout.splitlines() if "変化なし" in l or "新規" in l])
        notes.append(f"トークン・スタイル: 生成器（{gen}）が書き出しから生成し、"
                     f"**生成し直しても差分が出ない**ことを確認済み（生成物 {n} ファイル）。"
                     f"名前の存在では見ない")
        return [], notes, []

    globs = conf.get("theme_globs")
    if not globs:
        notes.append("トークン・スタイル: 生成器も theme_globs も無いため未検査。"
                     "**網羅の保証がありません**")
        return [], notes, []

    idents, files = set(), 0
    for g in globs:
        for f in sorted(base.glob(g)):
            if f.is_file():
                files += 1
                idents |= set(IDENT_RX.findall(
                    f.read_text(encoding="utf-8", errors="ignore")))
    if files == 0:
        problems.append(f"theme_globs がどのファイルにも当たりません: {globs}\n"
                        f"    **『未実装0件』は『見ていない』という意味になります**")

    style = conf.get("identifier_style") or {}
    drop_first = set(style.get("dropFirstSegment") or [])
    exact_ok, prefix_ok, problems2 = allowed_tokens(conf, today)
    problems += problems2

    missing, checked = [], 0
    for path_key in ("tokens_export", "styles_export"):
        rel = conf.get(path_key)
        if not rel:
            continue
        doc = json.loads((base / rel).read_text(encoding="utf-8"))
        found = token_names(doc)
        if not found:
            # **1 件も拾えないのは「実装が 0 件足りない」ではなく「読めていない」**（#151）。
            # expected_tokens の宣言が無くても落とす（宣言が無い案件ほど気づけない）
            problems.append(f"{path_key}（{rel}）からトークン・スタイルの名前を 1 件も拾えません。\n"
                            f"    書き出しの形を読めていない可能性があります。"
                            f"**『0 件を照合』は『見ていない』という意味です**")
            continue
        for n in found:
            if n in exact_ok or any(n.startswith(pr) for pr in prefix_ok):
                continue
            checked += 1
            cands = {identifier_of(n)}
            # クラス名に階層を持つ流儀（`Motion.extraLong` と書く案件）。
            # 宣言したコレクションだけ、先頭の区切りを落とした形も認める
            head = re.split(r"[/&]", n)[0]
            if head in drop_first:
                tail = "/".join(re.split(r"[/&]", n)[1:])
                if tail:
                    cands.add(identifier_of(tail))
            if not (cands & idents):
                missing.append(f"{path_key}: {n}")

    # 分母のラチェット。書き出しが壊れて 223→0 になっても
    # 「0件が未実装」で緑になるのを止める（rules.json の expected_targets と同じ考え方）
    expected = conf.get("expected_tokens")
    if isinstance(expected, int) and checked < expected:
        problems.append(f"照合したトークン・スタイルが {checked} 件で、宣言"
                        f"（expected_tokens: {expected}）を下回りました。\n"
                        f"    書き出しか例外の宣言で分母が黙って減っています。\n"
                        f"    意図した減少なら expected_tokens を下げてください（差分が git に残ります）")
    elif isinstance(expected, int) and checked > expected:
        notes.append(f"トークンが {checked} 件に増えています。expected_tokens"
                     f"（{expected}）を上げてください")

    notes.append(f"トークン・スタイル: {checked} 件を完全一致で照合"
                 f"（テーマコード {files} ファイル・識別子 {len(idents)} 個）"
                 + (f"・例外 {len(exact_ok) + len(prefix_ok)} 宣言" if (exact_ok or prefix_ok) else ""))
    return missing, notes, problems


def main(argv=None):
    ap = argparse.ArgumentParser(description="Figma にあるものが全部実装されているか")
    ap.add_argument("--config", type=Path)
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args(argv)

    if args.self_test:
        return self_test()
    if not args.config:
        ap.error("--config が要ります（--self-test を除く）")

    try:
        conf = json.loads(args.config.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        print(f"設定が読めません: {args.config}: {e}", file=sys.stderr)
        return 2
    base = args.config.resolve().parent

    exports = [base / conf["export"]]
    for extra in ("frames_export", "styles_export_components"):
        if conf.get(extra):
            exports.append(base / conf[extra])
    cmap = base / conf["component_map"]
    for p in (exports[0], cmap):
        if not p.exists():
            print(f"ありません: {p}", file=sys.stderr)
            return 2

    targets, excluded = figma_names(exports)
    impl = mapped_impl(cmap)
    if impl is None:
        # 辞書の形（#34）。向きは書き出しの名前と照らして決める
        impl, why = mapped_impl_dict(cmap, set(targets) | set(excluded),
                                     conf.get("map_direction"))
        if why:
            print(f"対応表が読めません: {cmap}\n  {why}", file=sys.stderr)
            return 2
    export_problems = declared_problems(exports)
    # **標準で実装したもの**は、使っていることを測れたときだけ実装ありと数える
    std_ok, std_bad = check_standards(cmap, repo_root_of(base), conf.get("lib_dir", "lib"))
    for name in std_ok:
        impl[name] = True

    if not targets:
        print("NG: 書き出しに component set が0件です（書き出しが空の可能性）",
              file=sys.stderr)
        return 2

    # 突き合わせは**識別子に正規化して**行う。書き出しのファイルによって
    # 名前の書き方が違うため（2026-08-29 実測: 414 の frames.json は
    # surfaces を識別子（header / footer）で持つが、components.json と
    # 対応表は Figma 名（Header / Footer）で持つ。素で比べると実装済みの
    # 3件が「未実装」と「幽霊」の両方に出た）。
    impl_by_id = {}
    for name, has in impl.items():
        impl_by_id.setdefault(identifier_of(name), False)
        impl_by_id[identifier_of(name)] |= has
    target_ids = {identifier_of(n): n for n in targets}
    excluded_ids = {identifier_of(n) for n in excluded}

    unimplemented = sorted(orig for i, orig in target_ids.items()
                           if not impl_by_id.get(i))
    ghosts = sorted(n for n in impl
                    if identifier_of(n) not in target_ids
                    and identifier_of(n) not in excluded_ids)
    done = len(targets) - len(unimplemented)

    # **指した先が実在するか。** 「文字が入っていれば実装あり」だと、改名1つで
    # 条件7 が空振りの緑になる（2026-09-06 新設）
    n_targets, dangling, unchecked = check_impl_targets(
        cmap, repo_root_of(base), conf.get("lib_dir", "lib"))

    print(f"実装網羅: {done} / {len(targets)} 件")
    if n_targets:
        print(f"  対応表が指す実装: {n_targets} 件"
              + ("、すべて実在します" if not dangling
                 else f"、**実在しないもの {len(dangling)} 件**"))
        if unchecked:
            print(f"    うち {unchecked} 件は名前だけの宣言で、"
                  f"`{conf.get('lib_dir', 'lib')}/` が無いので**実在を見ていません**")
    if std_ok:
        print(f"  プラットフォームの標準で実装: {len(std_ok)} 件（"
              + " / ".join(f"{k} → `{v}`" for k, v in sorted(std_ok.items())) + "）")
    if excluded:
        print(f"  書き出しが除外している: {len(excluded)} 件"
              f"（{', '.join(sorted(excluded))}）")

    today = datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d")
    tok_missing, notes, tok_problems = check_tokens(conf, base, today)
    for n in notes:
        print(f"  {n}")

    rc = 0
    if export_problems:
        print(f"\n書き出しの分母が信用できません:", file=sys.stderr)
        for m in export_problems:
            print(f"  - {m}", file=sys.stderr)
        rc = 1
    if std_bad:
        print(f"\n標準で実装したという宣言を、実装で確かめられません（{len(std_bad)} 件）。"
              f"**未実装として数えています**:")
        for figma, why in std_bad:
            print(f"  - {figma}: {why}")
        rc = 1
    if unimplemented:
        print(f"\n未実装が {len(unimplemented)} 件あります"
              f"（Figma にあるものは全部実装する規則）:")
        for n in unimplemented:
            print(f"  - {n}")
        rc = 1
    if ghosts:
        print(f"\n対応表にあるのに書き出しに無い名前が {len(ghosts)} 件あります。"
              f"**まず書き出し器の取りこぼしを疑ってください**"
              f"（2026-09-02: 器が COMPONENT_SET しか集めず、単体の COMPONENT 4件が"
              f"書き出しに入らない案件があった。素直に読むと対応表を疑い、"
              f"**実装を削る方向へ誘導される**）。"
              f"次に名前の取り違え、最後に Figma 側の削除を疑います:")
        for n in ghosts:
            print(f"  - {n}")
        rc = 1
    if dangling:
        print(f"\n対応表の `impl` が**実在しない実装を指しています**"
              f"（{len(dangling)} 件）。\n"
              f"  **この状態でも「実装あり」と数えていました**"
              f"（文字が入っていれば実装ありとしていたため）。"
              f"改名したときに宣言を直し忘れると、関門の条件7 が空振りの緑になります:",
              file=sys.stderr)
        for figma, target, why in dangling:
            print(f"  - {figma}: `{target}` — {why}", file=sys.stderr)
        rc = 1
    if tok_problems:
        print(f"\nトークンの検査そのものが成り立っていません:", file=sys.stderr)
        for m in tok_problems:
            print(f"  - {m}", file=sys.stderr)
        rc = 1
    if tok_missing:
        print(f"\nテーマコードに見当たらないトークン・スタイルが"
              f" {len(tok_missing)} 件あります:")
        # **打ち切らない**（2026-09-02）。それまで20件で切り、切ったことも
        # 表示しなかったため、164件と言って20件しか出なかった。
        # 直すべきものを見るには道具を手で叩き直すしかなかった
        for n in tok_missing:
            print(f"  - {n}")
        print("  実装しないと決めたものは allow_tokens に why と reviewBy を"
              "書いて宣言してください（宣言できない検査は無視されるようになります）")
        rc = 1
    if rc == 0:
        print("OK: Figma にあるものはすべて実装されています。")
    return rc


def self_test():
    """落ちるケースを持つ（規律: 検査を足したら落ちるケースを1つ書く）。"""
    import tempfile
    ok = True

    # ── **型を宣言する語は、言語から導く**（#130・2026-09-24）────────────
    # 実害: ここが Dart のままで、**SwiftUI の View（struct）が 3 件とも
    # 「定義がありません」**になった。対応表は正しいのに必ず落ちる。
    _cases = [
        ("Swift の struct を読む", ".swift", "struct Chip: View {}", "Chip", True),
        ("Swift の actor を読む", ".swift", "actor Store {}", "Store", True),
        ("Dart の mixin を読む", ".dart", "mixin Sticky {}", "Sticky", True),
        ("**Dart では struct を型と読まない**", ".dart", "struct Chip {}", "Chip", False),
        ("知らない拡張子では広く読む", ".zig", "struct Chip {}", "Chip", True),
        ("名前が無ければ見つからない", ".swift", "struct Other {}", "Chip", False),
    ]
    for _name, _ext, _code, _want, _hit in _cases:
        _rx = re.search(r"\b(?:" + "|".join(def_words("x" + _ext)) + r")\s+"
                        + re.escape(_want) + r"\b", _code) is not None
        if _rx is not _hit:
            print(f"self-test NG: {_name}")
            ok = False
    with tempfile.TemporaryDirectory() as td:
        base = Path(td)
        (base / "export.json").write_text(json.dumps({
            "componentSets": {"Buttons/M": 1, "Chips": 1},
            "singleComponents": {"Header": 1},
        }), encoding="utf-8")

        # `impl` が指す先の実在も見るので、固定具に実装を置く（2026-09-06）
        (base / "lib").mkdir(exist_ok=True)
        (base / "lib" / "w.dart").write_text(
            "class A {}\nclass B {}\nclass C {}\nclass D {}\n", encoding="utf-8")

        def write_map(entries):
            (base / "map.json").write_text(json.dumps({"components": entries},
                                                      ensure_ascii=False),
                                           encoding="utf-8")

        (base / "cfg.json").write_text(json.dumps({
            "export": "export.json", "component_map": "map.json"}), encoding="utf-8")
        cfg = ["--config", str(base / "cfg.json")]

        write_map([{"figma": "Buttons/M", "impl": [{"class": "A"}]},
                   {"figma": "Chips", "impl": [{"class": "B"}]},
                   {"figma": "Header", "impl": [{"class": "C"}]}])
        if main(cfg) != 0:
            print("self-test NG: 全実装なのに落ちた"); ok = False

        write_map([{"figma": "Buttons/M", "impl": [{"class": "A"}]},
                   {"figma": "Chips", "impl": []},
                   {"figma": "Header", "impl": [{"class": "C"}]}])
        if main(cfg) != 1:
            print("self-test NG: impl が空でも落ちなかった"); ok = False

        write_map([{"figma": "Buttons/M", "impl": [{"class": "A"}]},
                   {"figma": "Header", "impl": [{"class": "C"}]}])
        if main(cfg) != 1:
            print("self-test NG: 対応表に行が無くても落ちなかった"); ok = False

        # ─── `impl` が指す先の実在（2026-09-06 新設）────────────────
        # それまで「文字が入っていれば実装あり」だった。**改名1つで条件7 が空振りの緑**
        (base / "lib" / "ui").mkdir(parents=True, exist_ok=True)
        (base / "lib" / "ui" / "widgets.dart").write_text(
            "class AppButton {}\nmixin Chippy {}\n", encoding="utf-8")
        write_map([{"figma": "Buttons/M", "impl": "lib/ui/widgets.dart#AppButton"},
                   {"figma": "Chips", "impl": "lib/ui/widgets.dart#Chippy"},
                   {"figma": "Header", "impl": [{"class": "C"}]}])
        if main(cfg) != 0:
            print("self-test NG: 実在する実装を指しているのに落ちた"); ok = False
        write_map([{"figma": "Buttons/M", "impl": "lib/ui/nope.dart#AppButton"},
                   {"figma": "Chips", "impl": "lib/ui/widgets.dart#Chippy"},
                   {"figma": "Header", "impl": [{"class": "C"}]}])
        if main(cfg) != 1:
            print("self-test NG: **ファイルが無い impl を通した**"); ok = False
        write_map([{"figma": "Buttons/M", "impl": "lib/ui/widgets.dart#ChangedName"},
                   {"figma": "Chips", "impl": "lib/ui/widgets.dart#Chippy"},
                   {"figma": "Header", "impl": [{"class": "C"}]}])
        if main(cfg) != 1:
            print("self-test NG: **改名でクラスが無くなった impl を通した**"); ok = False
        # 名前だけの宣言も lib/ があれば見る
        write_map([{"figma": "Buttons/M", "impl": [{"class": "AppButton"}]},
                   {"figma": "Chips", "impl": [{"class": "NoSuchClass"}]},
                   {"figma": "Header", "impl": [{"class": "C"}]}])
        if main(cfg) != 1:
            print("self-test NG: lib に無い名前だけの宣言を通した"); ok = False
        # lib/ が無ければ名前だけの宣言は見ない（見ていないことを言う）
        import shutil as _sh
        _sh.rmtree(base / "lib")
        write_map([{"figma": "Buttons/M", "impl": [{"class": "NoSuchClass"}]},
                   {"figma": "Chips", "impl": [{"class": "B"}]},
                   {"figma": "Header", "impl": [{"class": "C"}]}])
        if main(cfg) != 0:
            print("self-test NG: lib/ が無いのに名前だけの宣言で落ちた"); ok = False
        # **後の場面のために固定具を戻す**（状態を持ち越さない）
        (base / "lib").mkdir(exist_ok=True)
        (base / "lib" / "w.dart").write_text(
            "class A {}\nclass B {}\nclass C {}\nclass D {}\n", encoding="utf-8")

        # ─── プラットフォームの標準で実装（2026-09-25・PlantTalk）──────────
        # 宣言だけでは数えない。**使っていることを測る**。決めた人の記録も要る
        (base / "DECISIONS.md").write_text(
            "# 決定\n\n## アイコンは SF Symbols で描く\n\n本文\n", encoding="utf-8")
        std = {"uses": "Image(systemName:", "why": "SF Symbols で描く",
               "decided": "DECISIONS.md#アイコンは SF Symbols で描く"}
        (base / "lib" / "v.dart").write_text(
            "// Image(systemName: はコメントでは数えない\nclass V {}\n", encoding="utf-8")

        def std_map(st):
            write_map([{"figma": "Buttons/M", "impl": [{"class": "A"}]},
                       {"figma": "Chips", "impl": [], "standard": st},
                       {"figma": "Header", "impl": [{"class": "C"}]}])
        std_map(std)
        if main(cfg) != 1:
            print("self-test NG: **コメントにしか出てこない標準を、実装ありと数えた**"); ok = False
        (base / "lib" / "v.dart").write_text(
            "class V { var i = Image(systemName: \"leaf\") }\n", encoding="utf-8")
        if main(cfg) != 0:
            print("self-test NG: 標準を実際に使っているのに落ちた"); ok = False
        std_map({**std, "decided": ""})
        if main(cfg) != 1:
            print("self-test NG: **決めた人の記録が無い宣言を数えた**"); ok = False
        # **決定の置き場は見出しで参照し、実在を確かめる**（2026-09-30・「2はBでいい。」）
        (base / "lib" / "v.dart").write_text(
            "class V { var i = Image(systemName: \"leaf\") }\n", encoding="utf-8")
        for bad_ref, what in (("DECISIONS.md:3", "行番号"),
                              ("DECISIONS.md#消した見出し", "無い見出し"),
                              ("ない.md#アイコンは SF Symbols で描く", "無いファイル"),
                              ("DECISIONS.md（ユーザー決定）", "見出しの無い書き方")):
            std_map({**std, "decided": bad_ref})
            if main(cfg) != 1:
                print(f"self-test NG: **{what}の決定の参照を数えた**（{bad_ref}）"); ok = False
        # 行番号には「行番号で書かれている」と直し方を出す（ほかの判定に紛れさせない）
        if "行番号" not in (decided_problem("DECISIONS.md:3", base) or ""):
            print("self-test NG: 行番号の参照に、行番号だと言わない"); ok = False
        std_map({k: v for k, v in std.items() if k != "why"})
        if main(cfg) != 1:
            print("self-test NG: **理由の無い宣言を数えた**"); ok = False
        std_map({**std, "uses": "List("})
        if main(cfg) != 1:
            print("self-test NG: **使っていない標準を、実装ありと数えた**"); ok = False
        (base / "lib" / "v.dart").unlink()

        write_map([{"figma": "Buttons/M", "impl": [{"class": "A"}]},
                   {"figma": "Chips", "impl": [{"class": "B"}]},
                   {"figma": "Header", "impl": [{"class": "C"}]},
                   {"figma": "Ghost/Set", "impl": [{"class": "D"}]}])
        if main(cfg) != 1:
            print("self-test NG: 幽霊の名前で落ちなかった"); ok = False

    # --- 書き出しの分母（2026-09-02 新設）------------------------------------
    with tempfile.TemporaryDirectory() as td:
        base = Path(td)
        (base / "map.json").write_text(json.dumps(
            {"components": [{"figma": "Buttons/M", "impl": [{"class": "A"}]}]}),
            encoding="utf-8")
        (base / "c3.json").write_text(json.dumps(
            {"export": "export.json", "component_map": "map.json"}),
            encoding="utf-8")
        cfg3 = ["--config", str(base / "c3.json")]

        def export(doc):
            (base / "export.json").write_text(json.dumps(doc), encoding="utf-8")

        # 単体を数えていない＝器の取りこぼしの可能性。**落とす**
        export({"componentSets": {"Buttons/M": 1}})
        if main(cfg3) != 1:
            print("self-test NG: singleComponents を数えていないのに通した"); ok = False

        # 0件でも宣言があれば通る（「数えていない」と「数えて0」は別）
        export({"componentSets": {"Buttons/M": 1}, "singleComponents": {}})
        if main(cfg3) != 0:
            print("self-test NG: 単体0件の宣言があるのに落ちた"); ok = False

        # $meta.declared による宣言でも通る
        export({"componentSets": {"Buttons/M": 1},
                "$meta": {"declared": {"componentSets": 1, "singleComponents": 0}}})
        if main(cfg3) != 0:
            print("self-test NG: $meta.declared の宣言を認めなかった"); ok = False

    # --- generated_by が自分を証明するか（2026-09-02 新設）--------------------
    # それまで「ディレクトリが在るか」しか見ておらず、**空のディレクトリが
    # あるだけでトークン網羅の検査が全部消えて**いた
    with tempfile.TemporaryDirectory() as td:
        base = Path(td)
        (base / "export.json").write_text(json.dumps(
            {"componentSets": {"Buttons/M": 1}, "singleComponents": {}}),
            encoding="utf-8")
        (base / "map.json").write_text(json.dumps(
            {"components": [{"figma": "Buttons/M", "impl": [{"class": "A"}]}]}),
            encoding="utf-8")
        gen = base / "design" / "gen"
        gen.mkdir(parents=True)
        (base / "out").mkdir()

        def cfg4():
            (base / "c4.json").write_text(json.dumps(
                {"export": "export.json", "component_map": "map.json",
                 "generated_by": "design/gen"}), encoding="utf-8")
            return ["--config", str(base / "c4.json")]

        # 空のディレクトリだけ＝台帳が無い。**落とす**（この回の本体）
        if main(cfg4()) != 1:
            print("self-test NG: 空の design/gen で素通りした"); ok = False

        # 台帳と動く生成器がそろえば通る
        (gen / "gen_a.py").write_text(
            "from pathlib import Path\nPath('out/a.txt').write_text('X')\n",
            encoding="utf-8")
        (gen / "generators.json").write_text(json.dumps(
            {"generators": [{"file": "gen_a.py", "out": "out/a.txt"}]}),
            encoding="utf-8")
        if main(cfg4()) != 0:
            print("self-test NG: 生成器がそろっているのに落ちた"); ok = False

        # **設定を design/ に置いても誤診しない**（#64・FlashEnglish の CI の形）。
        # 設定の親を gen_verify の root に渡していたため、生成物を <repo>/design/out/ に探して
        # 「生成器が何も書いていません」と誤診した（生成器8本すべて NG・実際は正しく書いていた）
        (base / "design" / "impl-coverage.json").write_text(json.dumps(
            {"export": "../export.json", "component_map": "../map.json",
             "generated_by": "gen"}), encoding="utf-8")
        if main(["--config", str(base / "design" / "impl-coverage.json")]) != 0:
            print("self-test NG: 設定を design/ に置くと生成器の検査が誤診する（#64）"); ok = False

        # 生成物を手で直したら落ちる
        (base / "out" / "a.txt").write_text("手で直した", encoding="utf-8")
        if main(cfg4()) != 1:
            print("self-test NG: 生成物の手直しを通した"); ok = False

    # --- トークン照合の本体（2026-09-02 新設）--------------------------------
    # planttalk の実測: この分岐は 36 行のうち 7 行（2つの早期リターン）しか
    # self-test を通っておらず、**トークン照合の本体は1行も通っていなかった**。
    with tempfile.TemporaryDirectory() as td:
        base = Path(td)
        # singleComponents を宣言する（0件でも宣言は要る）
        (base / "export.json").write_text(json.dumps(
            {"componentSets": {"Buttons/M": 1}, "singleComponents": {}}),
            encoding="utf-8")
        (base / "map.json").write_text(json.dumps(
            {"components": [{"figma": "Buttons/M", "impl": [{"class": "A"}]}]}),
            encoding="utf-8")
        (base / "vars.json").write_text(json.dumps({"collections": [
            {"name": "ColorPrimitive", "variables": [
                {"name": "Solid/Neutral/5"}, {"name": "Solid/Neutral/50"},
                {"name": "Icon/XXL"}]}]}), encoding="utf-8")

        def theme(body):
            (base / "theme.dart").write_text(body, encoding="utf-8")

        def cfg(**extra):
            d = {"export": "export.json", "component_map": "map.json",
                 "tokens_export": "vars.json", "theme_globs": ["theme.dart"]}
            d.update(extra)
            (base / "c2.json").write_text(json.dumps(d, ensure_ascii=False),
                                          encoding="utf-8")
            return ["--config", str(base / "c2.json")]

        def expect(rc, argv, msg):
            nonlocal ok
            got = main(argv)
            if got != rc:
                print(f"self-test NG: {msg}（戻り値 {got}・期待 {rc}）"); ok = False

        theme("const solidNeutral5 = 1; const solidNeutral50 = 2; const iconXxl = 3;")
        expect(0, cfg(), "全部あるのに落ちた")

        # **部分文字列で飲まれないこと**（この回の本体）。
        # 長い方だけ実装したとき、短い方が「実装済み」と誤判定されてはいけない
        theme("const solidNeutral50 = 2; const iconXxl = 3;")
        expect(1, cfg(), "solidNeutral5 が solidNeutral50 に飲まれた")

        # 識別子の規則（Icon/XXL → iconXxl。iconXXL では当たらない）
        theme("const solidNeutral5 = 1; const solidNeutral50 = 2; const iconXXL = 3;")
        expect(1, cfg(), "iconXXL を iconXxl として通した")

        theme("const solidNeutral5 = 1; const solidNeutral50 = 2; const iconXxl = 3;")

        # theme_globs が当たらない＝「未実装0件」は「見ていない」の意味
        expect(1, cfg(theme_globs=["no_such_*.dart"]), "空振りなのに通した")

        # allow の宣言に why / reviewBy が無ければ落ちる
        expect(1, cfg(allow_tokens=[{"name": "Icon/XXL"}]),
               "why と reviewBy が無い allow を通した")
        expect(1, cfg(allow_tokens=[{"name": "Icon/XXL", "why": "使わない方針です",
                                     "reviewBy": "2020-01-01"}]),
               "reviewBy を過ぎた allow を通した")
        theme("const solidNeutral5 = 1; const solidNeutral50 = 2;")
        expect(0, cfg(allow_tokens=[{"name": "Icon/XXL", "why": "使わない方針です",
                                     "reviewBy": "2099-12-31"}]),
               "正しい allow で落ちた")

        # 分母のラチェット
        theme("const solidNeutral5 = 1; const solidNeutral50 = 2; const iconXxl = 3;")
        expect(1, cfg(expected_tokens=99), "分母が宣言を下回ったのに通した")
        expect(0, cfg(expected_tokens=3), "分母が宣言どおりなのに落ちた")

        # クラス名に階層を持つ流儀（Motion.extraLong）
        (base / "vars2.json").write_text(json.dumps({"collections": [
            {"name": "Duration", "variables": [{"name": "Duration/ExtraLong"}]}]}),
            encoding="utf-8")
        theme("class Motion { static const extraLong = 1; }")
        expect(1, cfg(tokens_export="vars2.json"),
               "宣言なしで先頭の区切りを落として通した")
        expect(0, cfg(tokens_export="vars2.json",
                      identifier_style={"dropFirstSegment": ["Duration"]}),
               "dropFirstSegment を宣言したのに落ちた")

        # ── #151: コレクションの下に tokens / styles の段を持つ形（PlantTalk の tokens.json）──
        (base / "vars3.json").write_text(json.dumps({
            "$meta": {"note": "x"},
            "Spacing": {"$count": 1, "$modes": ["Default"], "tokens": {"XL": {"value": 24}}},
            "TextStyles": {"$count": 1, "styles": {"Body/Regular": {"size": 17}}}}),
            encoding="utf-8")
        theme("const xl = 1; const bodyRegular = 2;")
        expect(0, cfg(tokens_export="vars3.json"), "tokens / styles の段の名前を拾えていない")
        theme("const xl = 1;")
        expect(1, cfg(tokens_export="vars3.json"),
               "**styles の段にあるスタイルが実装に無いのに通した**（段を読んでいない）")
        # **1 件も拾えない書き出しは「見ていない」として落とす**（宣言が無くても）
        (base / "vars4.json").write_text(json.dumps({"Spacing": {"items": {"XL": 24}}}),
                                         encoding="utf-8")
        theme("const xl = 1;")
        expect(1, cfg(tokens_export="vars4.json"),
               "**名前を 1 件も拾えないのに『0 件を照合』で通した**（#151 の実害の形）")

    # ─── #34: 対応表の形を3つ受ける ─────────────────────────────
    import tempfile as _tf
    NAMES = {"Buttons/L", "Chips/Default", "Chips/Plain"}
    with _tf.TemporaryDirectory() as td:
        d = Path(td)
        m = d / "map.json"

        # (1) 配列（Figma → 実装）。従来の形
        m.write_text(json.dumps({"components": [
            {"figma": "Buttons/L", "impl": ["AppButtonL"]},
            {"figma": "Chips/Default", "impl": []}]}), encoding="utf-8")
        r = mapped_impl(m)
        if r != {"Buttons/L": True, "Chips/Default": False}:
            print(f"self-test NG: 配列の形が読めない: {r}"); ok = False

        # (2) **辞書（実装 → Figma）**。QnD の class-to-figma.json の向き
        m.write_text(json.dumps({"AppButton": "Buttons/L",
                                 "AppChip": ["Chips/Default", "Chips/Plain"]}),
                     encoding="utf-8")
        if mapped_impl(m) is not None:
            print("self-test NG: 辞書を配列として読んだ"); ok = False
        r, why = mapped_impl_dict(m, NAMES)
        if why or r != {"Buttons/L": True, "Chips/Default": True,
                        "Chips/Plain": True}:
            print(f"self-test NG: 実装→Figma の向きが読めない: {r} / {why}")
            ok = False

        # (3) 辞書（Figma → 実装）
        m.write_text(json.dumps({"Buttons/L": ["AppButtonL"],
                                 "Chips/Default": []}), encoding="utf-8")
        r, why = mapped_impl_dict(m, NAMES)
        if why or r != {"Buttons/L": True, "Chips/Default": False}:
            print(f"self-test NG: Figma→実装 の向きが読めない: {r} / {why}")
            ok = False

        # **向きを明示できる**
        m.write_text(json.dumps({"AppButton": "Buttons/L"}), encoding="utf-8")
        r, _ = mapped_impl_dict(m, NAMES, "impl-to-figma")
        if r != {"Buttons/L": True}:
            print(f"self-test NG: 向きの指定が効かない: {r}"); ok = False

        # **どちらの向きでも当たらなければ、決めずに落とす**
        m.write_text(json.dumps({"なにか": "べつのなにか"}), encoding="utf-8")
        r, why = mapped_impl_dict(m, NAMES)
        if not why or "向きを決められません" not in why:
            print(f"self-test NG: 向きが分からないのに決めた: {r} / {why}")
            ok = False

    print("self-test:", "OK" if ok else "NG")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
