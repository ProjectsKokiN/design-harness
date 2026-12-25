#!/usr/bin/env python3
"""デザインハーネスの禁止パターン検査エンジン（全案件共通の正本）。

2026-08-28 に、5案件へ複製されていた design_check.py（テンプレとの差分が
最大515行まで乖離していた）を1本に統合したもの。各案件が実害から足した
機能をすべて取り込んである。案件側にはこのエンジンを呼ぶ薄いシムだけを置く
（shims/design_check_shim.py を参照）。

取り込んだ機能と出どころ:
  - extends の解決・--all・fail-closed・per-rule paths・発火ログ …… テンプレ
  - Bash 経由の編集の全走査（書き込みの気配で判定）……………………… テンプレ 2026-08-28
  - cp932 でも落ちない出力・壊れた正規表現の検出・読めないファイルの
    名指し・違反報告への相対パス・exclude_paths が paths を潰す検出 … FlashEnglish
  - ignore_for_file の解釈（lint との二重回答の解消）…………………… planttalk
  - exclude_files・理由つき harness-ignore・per-rule extensions・
    発火ログの source/kind・exit 4（対象外の区別）・
    Figma に画面が無いときは値ルールを警告に落とす（soften）………… qnd-database
  - require-near（不在検査）の実装 ……………………………………………… 新規。
    SKILL.md と rules-flutter.json が仕様として謳っていたのに実装が
    どこにも無く、aub の require-semantics-on-tappable が一度も
    走っていなかった（2026-08-28 の統合監査で発見）

終了コード:
  0 = 通過（hook では対象外・読めないも 0。Claude に余計なエラーを出さない）
  2 = 違反あり / 設定が壊れている（fail-closed）
  3 = 走査（scan）で読めないファイルがあった
  4 = 走査（scan）で対象外だった
  「呼んだ回数」と「中身を読んだ回数」を呼び出し側が区別するための区分
  （2026-08-25 QnD の Windows 追試: 97ファイル全部が素通りでも OK と出ていた）

環境変数:
  HARNESS_SOURCE = hook | scan | test（既定 hook）。test は発火ログに書かない。
  旧名 QND_HARNESS_SOURCE も後方互換で読む。
"""

import argparse
import fnmatch
import json
import re
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
_TOOLS = str(Path(__file__).resolve().parent.parent / 'tools')
sys.path.insert(0, _TOOLS)
try:
    import _utf8  # noqa: F401  既存の出力設定との互換を保つ
finally:
    sys.path.remove(_TOOLS)   # 案件から部品として読まれても、読み込んだ側の検索パスを汚さない（#186）


def _harness_sibling(name, folder):
    """ハーネスの兄弟の部品を、**別名で・ファイルの場所から**読む（#186）。

    案件がこの道具を部品として読み込むと、`sys.path` の先頭にハーネスの置き場所が残り、案件の同じ名前の部品
    （aub の design/gen/digest_check.py・FlashEnglish の figma_names.py など）を隠していた。
    `sys.modules` も名前で共有されるので、検索パスを戻すだけでは、先に読まれた案件の部品を拾う。別名なら混ざらない
    """
    import importlib.util
    key = "_harness_" + name
    if key not in sys.modules:
        spec = importlib.util.spec_from_file_location(key, Path(folder) / (name + ".py"))
        mod = importlib.util.module_from_spec(spec)
        sys.modules[key] = mod
        spec.loader.exec_module(mod)
    return sys.modules[key]


react_web_check = _harness_sibling("react_web_check", Path(__file__).resolve().parent)
_gitenv = _harness_sibling("_gitenv", _TOOLS)
_findings = _harness_sibling("_findings", _TOOLS)

# Windows の cp932 端末でも、UnicodeEncodeError で検査ごと落ちない・
# 日本語が「?」に潰れない、の両方を満たす（FlashEnglish 2026-08-24 ＋
# Windows 受け入れテスト 2026-08-28: errors=replace だけでは日本語出力が化け、
# PYTHONUTF8=1 を毎回付ける前提は配布できない）
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError, OSError):
        try:
            _stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass

#: 解けなかった extends の控え。**続けずに入口で 2 を返すため**（#132）
UNRESOLVED = "$未解決の extends"

IGNORE_MARK = "harness-ignore"

LOG_SOURCE = os.environ.get(
    "HARNESS_SOURCE", os.environ.get("QND_HARNESS_SOURCE", "hook"))

SKIP_CODE_TARGET = 4   # 走査時: 対象外
SKIP_CODE_UNREAD = 3   # 走査時: 読めなかった

#: 全走査で降りないディレクトリ（.rglob が node_modules に潜ると空振り検知が
#: 意味を成さないほど遅くなる）
SKIP_DIRS = {".git", "node_modules", "build", "dist", "dist-preview",
             ".dart_tool", ".idea", ".vscode", "archive", ".obsidian",
             "__pycache__", "Pods", ".gradle"}

#: Bash のコマンド文字列に書き込みの気配があるか。
#: 判定は控えめにし、読み取りと確信できるときだけ検査を省く
#: （見逃すくらいなら広めに検査する。全走査は実測 0.1〜0.3 秒級）
WRITE_HINTS = re.compile(
    r"(>>?|\btee\b|\bsed\b[^|;&]*-i|\bcp\b|\bmv\b|\btouch\b"
    r"|\bpatch\b|\bgit\s+apply\b|\bdd\b|<<|write_text|\.write\()")


# --------------------------------------------------------------------------
# 設定の読み込み
# --------------------------------------------------------------------------

def find_project_root(rules_path, config):
    """検査対象の起点。config の project_root（rules.json からの相対）が最優先。

    無ければ .git を上に探し、それも無ければ rules.json の親の親
    （<プロジェクト>/design/rules.json の慣例）。案件によって rules.json の
    深さが違うため（QnD は site/design/harness/）、固定段数にしない。
    """
    rel = (config or {}).get("project_root")
    if rel:
        return (rules_path.parent / rel).resolve()
    for parent in rules_path.resolve().parents:
        if (parent / ".git").exists():
            return parent
    return rules_path.resolve().parent.parent


def load_rules(rules_path, _seen=None):
    """rules.json を読み、extends を解決して1つの設定に合成する。

    合成の規則: extends（親）を先に読み、rules は 親→子 の順に連結する。
    file_extensions / exclude_paths / exclude_files は子に定義があれば子を使う。

    **extends は再帰的にたどる**（2026-08-29 に修正。それまで1段しか読まず、
    親の extends が黙って無視されていた——A層（スタック共通）→ B層（tokens から
    生成）→ C層（DS の命名）→ 案件、という鎖を組んだ時点で発覚し、A層の
    no-raw-color / no-raw-fontsize が消えた）。循環と深すぎる鎖は打ち切る。
    """
    if not rules_path.exists():
        return None
    try:
        child = json.loads(rules_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None

    if _seen is None:
        _seen = set()
    here = rules_path.resolve()
    if here in _seen:
        print(f"デザインハーネス注意: extends が循環しています: {here}\n"
              f"  この輪をたどるのをやめます。", file=sys.stderr)
        return {"file_extensions": [], "exclude_paths": [],
                "exclude_files": [], "rules": []}
    _seen = _seen | {here}
    if len(_seen) > MAX_EXTENDS_DEPTH:
        print(f"デザインハーネス異常: extends の鎖が {MAX_EXTENDS_DEPTH} 段を"
              f"超えました: {here}", file=sys.stderr)
        return {"file_extensions": [], "exclude_paths": [],
                "exclude_files": [], "rules": []}

    merged = {"file_extensions": [], "exclude_paths": [],
              "exclude_files": [], "rules": [], UNRESOLVED: []}
    for rel in child.get("extends", []):
        parent_path = (rules_path.parent / rel).resolve()
        if not parent_path.exists():
            # **続けません**（design-harness #132・2026-09-24）。
            #
            # それまでは「注意」を一行出して**共通ルール抜きで検査を続けて**いました。
            # 結果 rules が 0 件になり、seed_check が
            # 「expected.json にあるが rules.json に無いルールです」を 9 件並べます。
            # **読んだ人は案件の設定が壊れていると判断します**（実際そう報告が来た）。
            # 原因は環境（隣のレジストリが古い）で、**案件の設定は正しい。**
            # planttalk で Mac mini が丸一日止まりました。
            #
            # ここでは持ち上げるだけにして、入口が 2（確かめられなかった）で止めます。
            merged[UNRESOLVED].append(str(parent_path))
            continue
        parent = load_rules(parent_path, _seen)   # 再帰: 親の extends もたどる
        if parent is None:
            merged[UNRESOLVED].append(f"{parent_path}（読み込みに失敗）")
            continue
        for key in ("file_extensions", "exclude_paths", "exclude_files"):
            if not merged[key]:
                merged[key] = parent.get(key, [])
        merged["rules"].extend(parent.get("rules", []))
        merged[UNRESOLVED].extend(parent.get(UNRESOLVED, []))   # 孫の未解決も持ち上げる

    for key in ("file_extensions", "exclude_paths", "exclude_files"):
        if child.get(key):
            merged[key] = child[key]
    merged["rules"].extend(child.get("rules", []))

    # 同じ id は後勝ち（子が親を上書き）。**上書きは黙って起こさない**
    # （2026-08-29。案件が A/B/C 層を並べて継承する形にしたため、同じ id が
    # 複数回載りうる。重複したまま走ると同じ違反が二重に報告される）
    seen_ids, deduped = {}, []
    for rule in merged["rules"]:
        rid = rule.get("id")
        if rid is None:
            deduped.append(rule)
            continue
        if rid in seen_ids:
            prev = deduped[seen_ids[rid]]
            if prev != rule:
                print(f"デザインハーネス注意: ルール '{rid}' が複数の層で定義され、"
                      f"後の定義で上書きしました（{rules_path}）。\n"
                      f"  同じ内容なら片方を消してください。違う内容なら、"
                      f"どちらが正かを決めてください。", file=sys.stderr)
            deduped[seen_ids[rid]] = rule
        else:
            seen_ids[rid] = len(deduped)
            deduped.append(rule)
    merged["rules"] = deduped

    # 案件側の追加設定はそのまま通す
    for key in ("ignore_reason_min", "project_root", "expected_targets",
                "expected_rules", "ignore_requires_expiry"):
        if key in child:
            merged[key] = child[key]
    # **概念の対**（design-harness #142）は層をまたいで集める。親→子、同じ概念は子が勝つ
    pairs = {}
    for rel in child.get("extends", []):
        pp = (rules_path.parent / rel).resolve()
        if pp.exists():
            try:
                pairs.update(json.loads(pp.read_text(encoding="utf-8")).get(SIBLINGS, {}) or {})
            except Exception:
                pass
    pairs.update(child.get(SIBLINGS, {}) or {})
    if pairs:
        merged[SIBLINGS] = pairs
    return merged


#: extends の鎖の上限（A層→B層→C層→案件で4段。余裕をみて8）
MAX_EXTENDS_DEPTH = 8

KNOWN_RULE_TYPES = {"require-near", "react-web"}
#: **同じ概念の別の型**（design-harness #142・FlashEnglish 2026-09-24）。
#:
#:     "概念の対": {"影": ["BoxShadow", "InnerShadowSpec"]}
#:
#: 落ち影を自前で組んでいた 5 か所を見つけて `\bBoxShadow\s*\(` の規則を足したが、
#: **内側シャドウ（InnerShadowSpec）には規則が 1 本も無いまま**で、翌日手組みが 1 件
#: そのまま通った（ユーザーの指摘で発覚）。種は「その規則が発火するか」しか見ず、
#: **隣に穴が開いていることは見ない。**gap_report は「発火 0 だが種で確認済み（コードが綺麗）」
#: と言ったが、**綺麗なのではなく、見ていない側に落ちていた。**
#:
#: 対を宣言すると、**対のどれかに規則が 1 本も無ければ落とす。**宣言したときだけ効く。
#: 対を機械で列挙できるかは未検証なので、ここでは宣言に留める。
SIBLINGS = "概念の対"


def unrunnable_rules(config):
    """実行できない形のルールを返す（aub 2026-08-28・最優先の指摘）。

    「12 → 13 とルール件数だけ増え、検査は1つも増えていない」を止める。
    require-semantics-on-tappable が実装の無いまま rules.json に載って
    一度も走らなかった病（幽霊ルール）と同じもので、統合で1件は動き出したが、
    type の綴りを1字間違えるだけで再発する状態だった。
    """
    out = []
    for rule in config.get("rules", []):
        rid = rule.get("id", "unknown")
        rtype = rule.get("type")
        if rtype is not None and rtype not in KNOWN_RULE_TYPES:
            out.append(f"  {rid}: type '{rtype}' をエンジンは知りません"
                       f"（知っているのは {sorted(KNOWN_RULE_TYPES)}）")
        elif rtype == "require-near":
            if not rule.get("trigger") or not rule.get("require"):
                out.append(f"  {rid}: require-near に trigger / require がありません")
        elif rtype != "react-web" and not rule.get("pattern"):
            out.append(f"  {rid}: pattern がありません（このルールは一度も走りません）")
    return out


def uncovered_siblings(config):
    """宣言した「概念の対」のうち、**規則が 1 本も当たらない型**を返す（#142）。

    当たるかは、その型名を含む最小の断片（`InnerShadowSpec(`）に規則の pattern が
    当たるかで見る。**pattern を読んで推測しない。実際に当てる。**
    """
    out = []
    pairs = config.get(SIBLINGS) or {}
    if not isinstance(pairs, dict):
        return [f"  {SIBLINGS} は {{概念: [型, 型, …]}} の形で書いてください"]
    rules = [r for r in config.get("rules", []) if r.get("pattern")]
    for concept, types in pairs.items():
        if not isinstance(types, list) or len(types) < 2:
            out.append(f"  {concept}: 対は 2 つ以上書いてください（1 つでは「対」になりません）")
            continue
        for t in types:
            # **型名の後ろに来る形を何通りか当てる。**`BoxShadow(`（呼び出し）、
            # `Prim.`（メンバ参照）、裸の名前。1 通りだと、書き方の違いで
            # 「規則が無い」と言ってしまう（2026-09-24 に `Prim\.` で踏んだ）
            probes = (f"{t}(", f"{t}.", f"{t} ", str(t))
            hit = None
            for r in rules:
                flags = re.DOTALL if r.get("multiline") else 0
                try:
                    if any(re.search(r["pattern"], pr, flags) for pr in probes):
                        hit = r.get("id"); break
                except re.error:
                    continue
            if hit is None:
                others = [x for x in types if x != t]
                out.append(f"  {concept}: **`{t}` に当たる規則が 1 本もありません**"
                           f"（対の {', '.join(map(str, others))} には有る／宣言している）。"
                           f"同じ穴が隣に開いています")
    return out


def broken_patterns(config):
    """壊れた正規表現を持つルールを返す。壊れたルールは一度も走らないため、
    黙って続けると「検査しているつもりで何も見ていない」になる（FlashEnglish）。"""
    out = []
    for rule in config.get("rules", []):
        for key in ("pattern", "trigger", "require"):
            pat = rule.get(key)
            if not pat:
                continue
            try:
                re.compile(pat, re.DOTALL if rule.get("multiline") else 0)
            except re.error as e:
                out.append(f"  {rule.get('id', 'unknown')} の {key}: {e}")
    return out


def crushed_scopes(config):
    """exclude_paths がルールの paths を潰していないかを調べる。

    戻り値: (全部潰されたルールの一覧, 一部潰されたルールの注意文)。
    全部潰し＝そのルールは一度も走らないので error に格上げする
    （FlashEnglish 要望7・2026-08-28。「注意のまま通る」は
    緑なのに何も検査していないの一種）。
    """
    dead, notes = [], []
    excludes = [e.strip("/") for e in config.get("exclude_paths", [])]
    for rule in config.get("rules", []):
        scopes = rule.get("paths")
        if not scopes:
            continue
        alive = [s for s in scopes
                 if not any(("/" + e + "/") in ("/" + s.strip("/") + "/")
                            for e in excludes)]
        crushed = [s for s in scopes if s not in alive]
        if not alive:
            dead.append(f"  {rule.get('id', 'unknown')}: paths {scopes} が"
                        f" exclude_paths に全部潰されて一度も走りません")
        elif crushed:
            notes.append(f"  {rule.get('id', 'unknown')}: paths のうち {crushed} は"
                         f" exclude_paths に潰されています（走るのは {alive}）")
    return dead, notes


# --------------------------------------------------------------------------
# harness-ignore（行単位の除外）と ignore_for_file（ファイル単位の除外）
# --------------------------------------------------------------------------

def ignore_reason(line):
    """harness-ignore の行から、コメントとして書かれた理由だけを取り出す。

    コード自体を理由と数えないよう、コメントの中身に限る（qnd-database）。
    """
    text = None
    m = re.search(r"/\*(.*?)\*/", line, re.DOTALL)
    if m and IGNORE_MARK in m.group(0):
        text = m.group(1)
    if text is None:
        m = re.search(r"<!--(.*?)-->", line, re.DOTALL)
        if m and IGNORE_MARK in m.group(0):
            text = m.group(1)
    if text is None:
        m = re.search(r"//(.*)$", line)
        if m and IGNORE_MARK in m.group(0):
            text = m.group(1)
    if text is None:
        m = re.search(r"#(.*)$", line)
        if m and IGNORE_MARK in m.group(0):
            text = m.group(1)
    if text is None and "*/" in line and "/*" not in line:
        text = line.split("*/")[0]
    if text is None and "/*" in line and "*/" not in line:
        text = line.split("/*", 1)[1]
    if text is None:
        rest = line.replace(IGNORE_MARK, " ")
        if any(ch in rest for ch in "{};:"):
            return ""
        text = rest
    return text.replace(IGNORE_MARK, " ").strip(" \t*#-")


EXPIRES_RX = re.compile(r"(?:expires|期限)\s*[=:]\s*(\d{4}-\d{2}-\d{2})")


def is_ignored(lines, lineno, reason_min, require_expiry=False):
    """該当行または直前の行に harness-ignore があるか（lineno は1始まり）。

    戻り値は (除外するか, 拒否の種類)。拒否の種類:
      None = 拒否なし / "no_reason" = 理由不足 / "expired" = 期限切れ /
      "no_expiry" = 期限なし（require_expiry の案件のみ）

    期限（2026-08-29・aub の実害から）: `album.goal.height = 96` が
    harness-ignore で検査から外され、「あとで測る」のまま放置された。
    測れば分かる数（44 + 51.6）だった。**「あとで」が永久に有効な状態をやめる。**
    理由に `expires=YYYY-MM-DD` を書くと、その日を過ぎた除外は無効になる。
    config の `ignore_requires_expiry: true` で期限を必須にできる。
    """
    for n in (lineno, lineno - 1):
        if 1 <= n <= len(lines) and IGNORE_MARK in lines[n - 1]:
            line = lines[n - 1]
            reason = ignore_reason(line)
            if reason_min > 0 and len(reason) < reason_min:
                return False, "no_reason"
            m = EXPIRES_RX.search(line)
            if m:
                from datetime import date
                if date.fromisoformat(m.group(1)) < date.today():
                    return False, "expired"
            elif require_expiry:
                return False, "no_expiry"
            return True, None
    return False, None


def ignored_rule_ids(content):
    """ファイル全体で無効化されている規約の id を集める（planttalk 発）。

    lint（// ignore_for_file: avoid_raw_color）と rules.json の id
    （no-raw-color）は綴りが違うため、両方の形を受け取る。
    行単位の // ignore: は扱わない——このスクリプトの行対応は近似なので、
    「その行だけ除外したつもり」が効かない嘘を作らないため（planttalk の判断）。
    """
    ids = set()
    for line in content.splitlines():
        stripped = line.strip()
        if not (stripped.startswith("//") or stripped.startswith("/*")
                or stripped.startswith("#") or stripped.startswith("<!--")):
            continue
        if "ignore_for_file:" not in stripped:
            continue
        names = stripped.split("ignore_for_file:", 1)[1]
        names = names.split("*/")[0].split("-->")[0]
        for name in names.replace(" ", "").split(","):
            if not name:
                continue
            ids.add(name)
            ids.add(name.replace("_", "-"))
            ids.add("no-" + name.replace("avoid_", "").replace("_", "-"))
    return ids


# --------------------------------------------------------------------------
# スキャン
# --------------------------------------------------------------------------

#: 直値を取り出す形（代わりのトークンを探すため・候補8・2026-11-03）
RAW_VALUE_RX = re.compile(r"#[0-9a-fA-F]{3,8}\b|-?\d+(?:\.\d+)?(?:px|rem|em|%)?(?![\w-])")
#: CSS のカスタムプロパティの定義
CUSTOM_PROP_RX = re.compile(r"(--[\w-]+)\s*:\s*([^;{}]+);")
_TOKEN_INDEX = {}


def _norm_value(v):
    v = " ".join(v.strip().lower().split())
    if re.fullmatch(r"#[0-9a-f]{3}", v):
        v = "#" + "".join(c * 2 for c in v[1:])
    return v


def token_index(config, project_root):
    """`token_sources`（案件が書く・トークンを定義している CSS）から、値 → [(名前, 場所)] を作る。

    **同じ値だけを結ぶ。近い値は候補にしない**（近い値で代用させると Figma と別の値が入る）。
    書いていなければ None（候補を出さない。これまでの代替の文だけ）。
    """
    srcs = config.get("token_sources")
    if not srcs:
        return None
    key = (str(project_root), tuple(srcs))
    if key in _TOKEN_INDEX:
        return _TOKEN_INDEX[key]
    index, missing = {}, []
    for rel in srcs:
        f = Path(project_root) / rel
        try:
            text = f.read_text(encoding="utf-8")
        except OSError:
            missing.append(rel)
            continue
        for m in CUSTOM_PROP_RX.finditer(text):
            line = text[:m.start()].count("\n") + 1
            index.setdefault(_norm_value(m.group(2)), []).append((m.group(1), f"{rel}:{line}"))
    _TOKEN_INDEX[key] = (index, missing)
    return _TOKEN_INDEX[key]


def suggest_tokens(snippet, tindex):
    """行の中の直値ごとに、同じ値のトークンを探して案内の行を返す。"""
    if tindex is None:
        return []
    index, missing = tindex
    out = []
    if missing:
        out.append(f"    候補: トークンの定義が読めません（{', '.join(missing)}）。代わりを探していません")
        return out
    seen = set()
    for m in RAW_VALUE_RX.finditer(snippet):
        v = _norm_value(m.group(0))
        if v in seen or v in ("0", "0px"):
            continue
        seen.add(v)
        hits = index.get(v)
        if hits:
            out.append(f"    候補: {m.group(0)} → " + " / ".join(f"var({n})（{where}）" for n, where in hits[:3]))
    if not out and seen:
        out.append("    候補: 同じ値のトークンはありません。**近い値で代用しない**（Figma の値を確かめる）")
    return out


def scan(content, config, path, project_root, soften=False):
    """全ルールを適用し (errors, warns, observations) を返す。

    soften=True のとき、soften_without_figma を持つルール（値のルール）は
    error でも warn に落とす。Figma に画面が無いものを作るとき、段に無い値が
    実在するため（QnD の MAP 線幅 1.5 等）。**書き方のルールは落ちない。**
    2026-08-28 ユーザー確定で全案件共通の仕様（違反は伝えるが、止めない）。
    """
    lines = content.splitlines()
    # **コメントを潰した写しで当てる**（2026-09-21）。行と桁は保つので行番号はずれない。
    # **`harness-ignore` と `ignore_for_file` は元の文（コメント）から読む。**
    # 順番を逆にすると、除外の宣言そのものが消えます。
    _scan = strip_comments(content, COMMENT_STYLE.get(path.suffix, ""))
    _scan_lines = _scan.splitlines()
    errors, warns, observations = [], [], []
    tindex = token_index(config, project_root)
    reason_min = int(config.get("ignore_reason_min", 0))
    require_expiry = bool(config.get("ignore_requires_expiry", False))
    file_ignored = ignored_rule_ids(content)
    default_exts = config.get("file_extensions", [])
    try:
        where = path.resolve().relative_to(project_root)
    except ValueError:
        where = path

    def note(rule, lineno, kind):
        observations.append({
            "ts": datetime.now(timezone.utc).isoformat(),
            "rule": rule.get("id", "unknown"),
            "severity": rule.get("severity", "error"),
            "file": str(where),
            "line": lineno,
            "kind": kind,                      # hit | ignored | ignored_no_reason
            "ignored": kind == "ignored",      # 旧スキーマ互換
            "source": LOG_SOURCE,
        })

    def report(rule, lineno, snippet, softened):
        entry = (
            f"- [{rule.get('id', 'unknown')}] {where} 行{lineno}\n"
            f"    禁止: {rule.get('forbidden', '')}\n"
            f"    代替: {rule.get('instead', '')}\n"
            f"    該当: {snippet.strip()[:120]}"
        )
        hints = suggest_tokens(snippet, tindex)
        if hints:
            entry += "\n" + "\n".join(hints)
        if rule.get("severity", "error") == "error" and not softened:
            errors.append(entry)
        else:
            warns.append(entry)

    def hit(rule, lineno, snippet):
        skip, rejected = is_ignored(lines, lineno, reason_min, require_expiry)
        if skip:
            note(rule, lineno, "ignored")
            return
        kind = {"no_reason": "ignored_no_reason",
                "expired": "ignored_expired",
                "no_expiry": "ignored_no_expiry"}.get(rejected, "hit")
        note(rule, lineno, kind)
        report(rule, lineno, snippet,
               softened=soften and rule.get("soften_without_figma"))

    for rule in config.get("rules", []):
        if rule.get("id") in file_ignored:
            note(rule, 0, "ignored")
            continue
        scopes = rule.get("paths")
        if scopes:
            rel = str(path).replace("\\", "/")
            if not any(scope in rel for scope in scopes):
                continue
        only = rule.get("extensions") or default_exts
        if only and path.suffix not in only:
            continue

        if rule.get("type") == "react-web":
            result = react_web_check.analyze(content, path.name)
            observations.append({"kind": "react-analysis", "file": str(where), **result})
            for finding in result["violations"]:
                i = finding["line"]
                hit(rule, i, lines[i - 1] if i <= len(lines) else finding["value"])
            if result["unparsed"]:
                errors.append(f"- [React未解析] {where}: {result['unparsed']}件。検証できていません")
            errors.extend(css_module_gaps(result.get("cssModules") or [], path, where, config, project_root))
            continue

        # Reactの生値は構文解析で属性だけを見る。説明文字列を旧CSSパターンで拾わない。
        if path.suffix in (".tsx", ".jsx") and rule.get("id", "").startswith("no-") and any(
                r.get("type") == "react-web" for r in config.get("rules", [])):
            if rule.get("id") in {"no-raw-hex", "no-raw-font-size", "no-raw-spacing",
                    "no-raw-border-width", "no-raw-radius", "no-inline-style-values",
                    "no-raw-color-function", "no-js-style-values", "no-raw-offset",
                    "no-raw-stroke-width", "no-raw-font-weight", "no-non-token-color"}:
                continue

        if rule.get("type") == "require-near":
            # 不在検査: trigger に当たった行の前後 within 行以内に require が
            # 無ければ違反。2026-08-28 まで実装がどこにも無く、この型のルールは
            # 一度も走っていなかった（aub の require-semantics-on-tappable）。
            trig = rule.get("trigger")
            req = rule.get("require")
            within = int(rule.get("within", 10))
            if not trig or not req:
                continue
            try:
                trig_rx, req_rx = re.compile(trig), re.compile(req)
            except re.error:
                continue
            _src = lines if rule.get("コメントも見る") else _scan_lines
            for i, line in enumerate(_src, start=1):
                if not trig_rx.search(line):
                    continue
                lo = max(0, i - 1 - within)
                hi = min(len(_src), i + within)
                if any(req_rx.search(l) for l in _src[lo:hi]):
                    continue
                hit(rule, i, lines[i - 1] if i - 1 < len(lines) else line)
            continue

        pattern = rule.get("pattern")
        if not pattern:
            continue  # unrunnable_rules() が読み込み時に落とすため、ここには来ない
        if rule.get("multiline"):
            try:
                rx = re.compile(pattern, re.DOTALL)
            except re.error:
                continue
            _body = content if rule.get("コメントも見る") else _scan
            for m in rx.finditer(_body):
                lineno = _body.count("\n", 0, m.start()) + 1
                hit(rule, lineno, lines[lineno - 1] if lineno - 1 < len(lines)
                    else m.group(0).splitlines()[0])
        else:
            try:
                rx = re.compile(pattern)
            except re.error:
                continue
            # **注記も見たいルールは宣言する。**既定はコードだけ
            _src = lines if rule.get("コメントも見る") else _scan_lines
            for i, line in enumerate(_src, start=1):
                if rx.search(line):
                    # **出すのは元の行。**潰した写しを出すと空白になります
                    hit(rule, i, lines[i - 1] if i - 1 < len(lines) else line)
    return errors, warns, observations



# --------------------------------------------------------------------------
# コメントを潰す（2026-09-21 新設）
# --------------------------------------------------------------------------
#: 拡張子 → コメントの書き方。`#` 系と `//` `/* */` 系だけ。
COMMENT_STYLE = {
    ".swift": "c", ".dart": "c", ".kt": "c", ".kts": "c", ".java": "c",
    ".js": "c", ".ts": "c", ".jsx": "c", ".tsx": "c", ".metal": "c",
    ".c": "c", ".h": "c", ".cc": "c", ".cpp": "c", ".m": "c", ".mm": "c",
    ".py": "hash", ".sh": "hash", ".bash": "hash", ".zsh": "hash",
    ".yml": "hash", ".yaml": "hash", ".rb": "hash", ".toml": "hash",
}


def strip_comments(text, style):
    """**コメントだけ**を空白に潰す。文字列は残す。行と桁は保つ。

    なぜ要るか（2026-09-21・PlantTalk で実測）: 注記の中に書いた
    `` `Prim.mbtiAnalysts20` `` が `no-primitive-in-ui` に当たりました。
    **コードではなく、なぜ画面から Prim を使わないかの説明**です。
    ルールの理由を注記に書こうとすると、その注記自体が違反になります。

    **文字列は潰しません。**`Color(hex: "#34c759")` のように、
    **文字列の中に値がある**書き方を捕まえるためです。
    `_selftest` の `bad` にも文字列が入っています。

    逆向きの実害も出ています（`layout_check.py`・2026-09-19）: コメントに書いた
    書き出しの値を「実装の値」として数え、**実装を壊しても緑のまま**でした。
    **コメントは、数えても数えなくても間違えます。どちらなのかを決めて書くこと。**
    """
    if style not in ("c", "hash"):
        return text
    out, i, n, depth = [], 0, len(text), 0
    while i < n:
        c = text[i]
        if depth:                                   # /* … */ の中
            if text.startswith("/*", i):
                depth += 1; out.append("  "); i += 2; continue
            if text.startswith("*/", i):
                depth -= 1; out.append("  "); i += 2; continue
            out.append("\n" if c == "\n" else " "); i += 1; continue
        if c in "\"'":                               # 文字列は**そのまま**残す
            q = c
            if style == "c" and text.startswith('"""', i):
                j = text.find('"""', i + 3); j = n if j < 0 else j + 3
            else:
                j = i + 1
                while j < n and text[j] != q:
                    if text[j] == "\\":
                        j += 1
                    if text[j:j + 1] == "\n":       # 行をまたぐ文字列は打ち切る
                        break
                    j += 1
                j = min(j + 1, n)
            out.append(text[i:j]); i = j; continue
        if style == "hash" and c == "#":
            j = text.find("\n", i); j = n if j < 0 else j
            out.append(" " * (j - i)); i = j; continue
        if style == "c" and text.startswith("//", i):
            j = text.find("\n", i); j = n if j < 0 else j
            out.append(" " * (j - i)); i = j; continue
        if style == "c" and text.startswith("/*", i):
            depth = 1; out.append("  "); i += 2; continue
        out.append(c); i += 1
    return "".join(out)


# --------------------------------------------------------------------------
# 対象判定と走査
# --------------------------------------------------------------------------

def target_suffixes(config):
    exts = set(config.get("file_extensions", []))
    for rule in config.get("rules", []):
        exts.update(rule.get("extensions", []))
    return exts


def excluded_file(name, patterns):
    """除外ファイルの照合。完全一致 / 接尾辞 / glob の3通り。

    - `"design_check.py"` … 完全一致（従来どおり）
    - `".g.dart"`         … 接尾辞（`tokens.g.dart` に当たる）
    - `"harness-update-*.md"` … glob
    """
    for pat in patterns:
        if name == pat:
            return True
        if pat.startswith(".") and "*" not in pat and name.endswith(pat):
            return True
        if ("*" in pat or "?" in pat or "[" in pat) and fnmatch.fnmatch(name, pat):
            return True
    return False


def is_target(path, config, project_root):
    """対象拡張子・除外パス・除外ファイルの判定。

    `exclude_files` は**完全一致・接尾辞・glob** の3通りで当てる（2026-08-29 に修正）。
    それまで完全一致だけだったため、テンプレートが配っていた `".g.dart"` /
    `".freezed.dart"` が**1件も効いていなかった**。FlashEnglish と aub では
    `exclude_paths` の `lib/theme/` が生成物を覆っていて表に出ず、
    「生成物は除外できている」と誤解されたまま全案件に配られていた。

    除外は **project_root からの相対パス**に当てる（qnd 2026-08-28:
    絶対パスに当てていたため、"harness" が site/design/harness/ 配下の
    実ファイル19件まで食い、"archive" がクローン先のフォルダ名にまで
    当たって対象0件になった）。
    """
    if path.suffix not in target_suffixes(config):
        return False
    if excluded_file(path.name, config.get("exclude_files", [])):
        return False
    try:
        rel = path.resolve().relative_to(project_root).as_posix()
    except ValueError:
        rel = path.as_posix()
    posix = "/" + rel.strip("/") + "/"
    return not any(
        "/" + excluded.strip("/") + "/" in posix
        for excluded in config.get("exclude_paths", [])
    )


def scan_path(path, config, project_root, hooks):
    """1ファイルを走査する。戻りは (errors, warns, observations, 状態)。

    状態: True=読んだ / None=対象外 / str=読めなかった理由。
    読めないファイルを黙って握りつぶさない（FlashEnglish 2026-08-24。
    権限や文字コードで読めないファイルが検査されず痕跡も残らなかった）。
    """
    if not path.exists() or not path.is_file() or not is_target(path, config, project_root):
        return [], [], [], None
    try:
        content = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        return [], [], [], f"{path}: {e.__class__.__name__}"
    soften = bool(hooks.get("soften") and hooks["soften"](path, project_root))
    errors, warns, obs = scan(content, config, path, project_root, soften)
    return errors, warns, obs, True


#: git が無視している物（1回の検査で git に聞くのは1度だけ）。`{案件の場所: 相対パスの集まり}`
_IGNORED = {}


def ignored_by_git(project_root) -> set:
    """git が無視している物。**聞けなければ空**（多めに見る側に倒す）。リポジトリなのに聞けないときは言う。"""
    root = Path(project_root).resolve()
    if root not in _IGNORED:
        got = _gitenv.ignored_paths(root)
        if got is None and any((d / ".git" / "HEAD").is_file() or (d / ".git").is_file() for d in (root, *root.parents)):
            print("デザインハーネス注意: git に無視の一覧を聞けませんでした。無視している物も数えています。",
                  file=sys.stderr)
        _IGNORED[root] = got or set()
    return _IGNORED[root]


def project_files(config, project_root):
    """全体の検査で見るファイルと、git が無視しているので見ない対象（相対パス）を返す。

    **design_check と gap_report の両方がここを呼ぶ**（数え方が2つあると、件数が食い違う）。

    git が無視する物は数えない（#226・2026-12-23）。書き出し先（`.vercel/` など）の有無で件数が揺れ、
    同じ版でも作業ツリーと写しで合わなかった。追跡している物は、無視の決まりに当たっても見る。
    まだ git に入れていないだけの物も見る（新しい画面かもしれない）。
    """
    ig = ignored_by_git(project_root)
    files, ignored = [], []
    for path in sorted(project_root.rglob("*")):
        rel = path.relative_to(project_root)
        if set(rel.parts) & SKIP_DIRS:
            continue
        if ig and _gitenv.in_paths(rel.as_posix(), ig):
            if path.is_file() and is_target(path, config, project_root):
                ignored.append(rel.as_posix())
            continue
        files.append(path)
    return files, ignored


#: CSS Modules の側で止まるべき直値の見本。**TSX の側が見る物（色・余白・角丸）と同じ範囲**
CSS_SAMPLES = {
    "色": ("color: #ff0000;", "background-color: rgb(255, 0, 0);"),
    "余白": ("padding: 16px;", "margin-top: 1rem;", "gap: 8px;"),
    "角丸": ("border-radius: 8px;",),
}


def unseen_in_css(css, config, project_root, disabled=()) -> list:
    """この CSS に直値を書いても止まらない種類（`CSS_SAMPLES` の名前）。`disabled` は、無いものとして扱うルールの id。

    **ルールの有無ではなく、見本を当てて止まるかで決める**（2026-12-23 の監査）。CSS に当たるルールが1つでもあれば
    よいとしていたので、`file_extensions` に `.css` が無くても、拡張子を自分で名指しする別のルールがあるだけで
    「検査される」とみなし、余白と角丸の直値が誰にも見られないまま合格していた。
    """
    conf = {**config, "rules": [r for r in config.get("rules", []) if r.get("type") != "react-web"
                                 and r.get("id") not in disabled]}
    return [kind for kind, samples in CSS_SAMPLES.items()
            if not all(scan(".harness-sample {\n  " + s + "\n}\n", conf, css, project_root)[0] for s in samples)]


def marks_in_css(css, config, project_root):
    """CSS の中の除外の印が、代わりの検査を消していないか。消していれば、その説明（#238）。

    TSX の側は「中身は CSS の側で検査する」として通す。**その CSS が自分で検査を切っていれば、どこも見ていない。**

    - `ignore_for_file:` で直値を止めるルールを無効にした → 通さない（行を特定しない除外なので、代わりが無い）
    - 行の `harness-ignore` → **理由が書いてあれば通す**（TSX に直接書いた値の除外と同じ扱い）。理由が無ければ通さない
    """
    try:
        content = css.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        return f"を読めません（{type(e).__name__}）。中身を検査できているか確かめられません"
    off = ignored_rule_ids(content)
    lost = unseen_in_css(css, config, project_root, off) if off else []
    if lost:
        return (f"は、ファイルの中の ignore_for_file で{'・'.join(lost)}の検査を無効にしています。クラスの中を誰も見ていないので、"
                "外して、残す値の行にだけ理由つきの harness-ignore を書いてください")
    if IGNORE_MARK not in content:
        return None
    conf = {**config, "rules": [r for r in config.get("rules", []) if r.get("type") != "react-web"]}
    lines = content.splitlines()

    def reasoned(n):        # 記号だけの理由（`harness-ignore:` など）は、理由に数えない
        return any(IGNORE_MARK in x and re.search(r"\w", ignore_reason(x)) for x in lines[max(0, n - 2):n])
    bare = sorted({o["line"] for o in scan(content, conf, css, project_root)[2]
                   if o["kind"] == "ignored" and o["line"] and not reasoned(o["line"])})
    if bare:
        return (f"の {'・'.join(map(str, bare))} 行目は、理由の無い harness-ignore で検査から外れています。"
                "誰も見ていない値なので、理由を書くか、トークンに直してください")
    return None


def css_module_gaps(modules, path, where, config, project_root) -> list:
    """className が指す CSS Modules のファイルが、**この検査の対象に入っているか**（#238・2026-12-23）。

    TSX の側では「中身は .module.css の側で検査する」として通す。そのファイルが対象の外（拡張子に無い・
    exclude_paths で外れている・CSS に当たるルールが無い）なら、**直値がどこでも見られない**ので、通さない。
    """
    out = []
    for m in modules:
        spec = m["from"]
        if spec.startswith("."):
            found = [path.parent / spec]
        else:       # `@/components/a.module.css` のような別名。設定は読まず、上のフォルダから実物を探す
            tail = spec.split("/", 1)[-1]
            ups = [d for d in path.resolve().parents if d == project_root.resolve() or project_root.resolve() in d.parents]
            found = [f for d in ups for f in (d / tail, d / "src" / tail) if f.is_file()][:1]
        line = f"- [React未解析] {where}:{m['line']}: CSS Modules の {spec} "
        if not found or not found[0].is_file():
            out.append(line + "が見つかりません。中身を検査できているか確かめられません")
            continue
        css = found[0].resolve()
        ig = ignored_by_git(project_root)
        if css.is_relative_to(project_root.resolve()) and _gitenv.in_paths(
                css.relative_to(project_root.resolve()).as_posix(), ig):
            out.append(line + "は git が無視しているので、全体の検査で見ていません。"
                       "クラスの中の直値を誰も見ていないので、git に入れてください")
        elif css.is_relative_to(project_root.resolve()) and (
                skipped := sorted(set(css.relative_to(project_root.resolve()).parts) & SKIP_DIRS)):
            out.append(line + f"は、全体の検査でいつも読み飛ばすフォルダ（{'・'.join(skipped)}）の中にあります。"
                       "クラスの中の直値を誰も見ていないので、フォルダの外へ移してください")
        elif not is_target(css, config, project_root):
            out.append(line + "が検査の対象に入っていません。クラスの中の直値を誰も見ていないので、"
                       "file_extensions・exclude_paths・exclude_files を直してください")
        else:
            unseen = unseen_in_css(css, config, project_root)
            if unseen:
                out.append(line + f"に{'・'.join(unseen)}の直値を書いても止まりません。クラスの中を誰も見ていないので、"
                           f"file_extensions に {css.suffix} を足すか、それを止める（error の）ルールを足してください")
                continue
            why = marks_in_css(css, config, project_root)
            if why:
                out.append(line + why)
    return out


#: 記録を書かなかった場所（1回の検査で git に聞くのは1度だけ）。`{場所: 書くと作業ツリーが汚れるか}`
_LOG_DIRTIES = {}


def write_observations(log_path, observations):
    """発火ログ（仕組改善層）。マシンごとの記録なので git 管理しない。
    書けなくても検査は止めない。test 実行では書かない（QnD 2026-08-25:
    ログの77%が attack_test の一時ファイルで埋まり棚卸しが読めなかった）。

    **git が追跡している（または無視していない）なら書きません**（#245・2026-12-23）。検査を回すだけで
    作業ツリーが汚れ、記録が commit に混ざるためです（文科省の案件で1回に 16,514 行）。
    書かなかったことは、全体の検査の最後に言います（`log_note`）。"""
    if not observations or LOG_SOURCE == "test":
        return
    if log_path not in _LOG_DIRTIES:
        _LOG_DIRTIES[log_path] = _gitenv.dirties_tree(log_path)
    if _LOG_DIRTIES[log_path]:
        return
    try:
        with log_path.open("a", encoding="utf-8") as f:
            for o in observations:
                if o.get("kind") == "react-analysis":
                    continue  # 今回の解析結果は集計ログに混ぜない
                f.write(json.dumps(o, ensure_ascii=False) + "\n")
    except OSError:
        pass


def log_note(log_path):
    """記録を書かなかったら、直し方を言う。**黙って止めると、集計が古いまま気づけない。**"""
    if _LOG_DIRTIES.get(log_path):
        print(f"デザインハーネス注意: 発火ログ（{log_path.name}）に記録していません。\n"
              "  git が追跡しているか、無視していないので、書くと検査のたびに作業ツリーが汚れます。\n"
              f"  .gitignore に {log_path.name} を足し、追跡していれば git rm --cached で外してください。",
              file=sys.stderr)


# --------------------------------------------------------------------------
# 入口
# --------------------------------------------------------------------------

def fail_config(rules_path):
    print(
        f"デザインハーネス異常: {rules_path} が読めません。"
        "検査が働いていないので、先に rules.json を直してください。",
        file=sys.stderr,
    )
    return 2


#: **ルール数**の宣言と実測のずれを、どこまで注意で許すか（2026-09-06・#82）。対象のファイル数には使わない（#226）。
#: **増えた側を放置すると、その差ぶんは黙って減っても捕まりません**（減少検知の
#: 有効幅が、宣言を上げ忘れた分だけ静かに削れる）。少しの増加は日常なので注意にとどめ、
#: 離れたら落とす。**0 にすると部品を1つ足すたびに宣言の更新が要る**ので、幅を持たせた
RATCHET_SLACK = 5


def declared_count(config, key):
    """件数の宣言を読む。(数, None) / 宣言なし (None, None) / 読めない (None, 理由)。

    **0・負・空・真偽値・文字は、床が無いのと同じ**なので通さない（`true` は数の 1 として読めてしまう）。
    """
    if key not in config:
        return None, None
    v = config[key]
    if type(v) is int and v > 0:
        return v, None
    return None, (f"デザインハーネス異常: rules.json の {key} が {json.dumps(v, ensure_ascii=False)} です。\n"
                  f"  1 以上の数を書いてください（これでは、減っても気づけません）。")


def growth_note(files, project_root):
    """対象が増えたとき、**何が増えたかを見分ける材料**を出す（対象外のはずの物が黙って混ざらないように）。"""
    rels = [f.relative_to(project_root) for f in files]
    dirs = {}
    for r in rels:
        d = "/".join(r.parts[:-1][:2]) or "（直下）"
        dirs[d] = dirs.get(d, 0) + 1
    top = sorted(dirs.items(), key=lambda kv: (-kv[1], kv[0]))
    lines = ["  いまの内訳: " + " / ".join(f"{d} {n}" for d, n in top[:12])
             + (f" / ほか {len(top) - 12} か所" if len(top) > 12 else "")]
    new = _gitenv.untracked_paths(project_root) or set()
    new = [r.as_posix() for r in rels if _gitenv.in_paths(r.as_posix(), new)]
    if new:
        lines.append(f"  まだ git に入れていない物（{len(new)} 件）: " + " / ".join(new[:10])
                     + (f" / ほか {len(new) - 10} 件" if len(new) > 10 else ""))
    return "\n".join(lines)


def ratchet(config, scanned=None):
    """宣言（expected_rules / expected_targets）を下回っていないかを見る。

    **design_check と gap_report の両方がここを呼ぶ。** 判定を2か所に書くと
    片方だけ直る（このリポジトリが何度も踏んだ形）。

    実害（2026-08-29・FlashEnglish）: 414 のルールを A/B/C 層に分けたところ、
    extends を1段しか読まない古い submodule のピンでは奥の層が届かず、ルールが
    12 → 7 に静かに減った。**それでも「違反なし」で exit 0 だった。**
    対象数のラチェット（expected_targets）はファイル数しか見ないので素通りする。

    実害（2026-09-03・FlashEnglish）: 同じ壊れた設定で design_check は落ちたのに、
    **gap_report は報告を出し続けた。** ルールが 5/11 しか読めないと exclude_paths も
    一緒に落ちるので、CI では走査 190 件・**発火 119 件（全部まちがい）**を出した。
    この道具の出力は完了レポートの冒頭にそのまま貼る決まりなので、
    **限界の報告書そのものが壊れた数字を出していた。**

    **対象のファイルが増えたら知らせるだけ、減ったら落とす**（#226・2026-12-23 ユーザー確定。
    原文: 「増えたら知らせる」）。宣言を上げないままだと、その差ぶんは減っても気づけないので、毎回言う。

    scanned に None を渡すと、ルール数だけを見る（走査の前に呼ぶため）。
    戻り値は (異常の文言, 注意の文言)。
    """
    errs, warns = [], []
    exp_rules, bad = declared_count(config, "expected_rules")
    if bad:
        errs.append(bad)
    if exp_rules is not None:
        n = len(config.get("rules", []))
        if n < exp_rules:
            errs.append(f"デザインハーネス異常: 読み込めたルールが {n} 件で、"
                        f"宣言（expected_rules: {exp_rules}）を下回りました。\n"
                        f"  extends の参照先・submodule のピン・パスの綴りを"
                        f"確かめてください（届かない層は黙って落ちます）。\n"
                        f"  ルールが欠けると除外（exclude_paths）も一緒に落ちるので、"
                        f"この状態で出した件数は信用できません。\n"
                        f"  意図した減少なら rules.json の expected_rules を"
                        f"下げてください（差分が git に残ります）。")
        elif n > exp_rules:
            # **増えた側も見る**（2026-09-06・#82）。宣言が実測より低いまま放置されると、
            # その差ぶんは黙って減っても捕まらない（減少検知の有効幅が静かに削れる）
            gap = n - exp_rules
            msg = (f"ルールが {n} 件に増えています。"
                   f"rules.json の expected_rules（{exp_rules}）を上げてください。")
            if gap > RATCHET_SLACK:
                errs.append(f"デザインハーネス: {msg}\n"
                              f"  **宣言と実測が {gap} 件離れています**"
                              f"（許すのは {RATCHET_SLACK} 件まで）。"
                              f"その差ぶんは黙って減っても捕まりません。")
            else:
                warns.append(f"デザインハーネス注意: {msg}")

    expected, bad = declared_count(config, "expected_targets")
    if bad:
        errs.append(bad)
    elif expected is None:
        # **宣言が無いのは床が無いのと同じ**（2026-09-06・#82）。走査対象が静かに
        # 減っても捕まりません。落とすと既存の案件が止まるので、まず名指しします
        warns.append(f"デザインハーネス注意: rules.json に expected_targets がありません"
                     f"（いま {scanned} 件）。**床が無いので、走査対象が静かに減っても"
                     f"捕まりません。** いまの値を書いてください")
    if expected is not None and scanned is not None:
        if scanned < expected:
            errs.append(f"デザインハーネス異常: 中身を読んだファイルが {scanned} 件で、"
                        f"宣言（expected_targets: {expected}）を下回りました。\n"
                        f"  除外の書き方などで検査対象が黙って減っています"
                        f"（qnd 2026-08-28: 除外1語で19ファイル減っても緑だった）。\n"
                        f"  git が無視する物は数えません（.gitignore に足した・git に入れ忘れた物も減ります）。\n"
                        f"  意図した減少なら rules.json の expected_targets を"
                        f"下げてください（差分が git に残ります）。")
        elif scanned > expected:
            warns.append(f"デザインハーネス注意: 対象が {scanned} 件に増えています"
                         f"（宣言 {expected}・{scanned - expected} 件多い）。\n"
                         f"  見る物が増えたのなら、rules.json の expected_targets を上げてください。"
                         f"上げるまで、その差ぶんは減っても気づけません。\n"
                         f"  対象外のはずの物が混ざったのなら、exclude_paths に足してください。")
    return errs, warns


def finding_of(entry, project_root):
    """違反の文1つから (目印, 説明, 件数)（#208）。**行番号は目印に入れない**（上に1行足すだけで、別の指摘になる）。"""
    text = entry.replace(str(Path(project_root).resolve()) + os.sep, "").replace(str(project_root) + os.sep, "")
    head = text.splitlines()[0]
    line = re.search(r" 行(\d+)$", head)
    hit = re.search(r"^ *該当: (.*)$", text, re.M)
    many = re.search(r": (\d+)件", head)
    key = re.sub(r" 行\d+$|(?<=: )\d+件.*$", "", head).removeprefix("- ") + (f" {hit[1]}" if hit else "")
    return key, (f"行{line[1]}" if line else head.removeprefix("- ")), int(many[1]) if many else 1


def run_all(config, rules_path, project_root, hooks, log_path):
    """全走査。読んだ数と対象外の数を必ず出す（空振り検知・QnD）。

    **件数の異常・読めないファイル・走らないルールがあっても、中身の違反まで全部出してから落ちる**
    （#226。それまでは件数の異常だけを出して止まり、違反が隠れていた）。例外は**ルールが足りないとき**だけ。
    除外も一緒に欠けていて、出る違反が全部まちがいになりうるため（2026-09-03・FlashEnglish で 119 件）。
    """
    errors_total, warns_total = [], []
    read, skipped, unread = [], 0, []
    analysis = []
    files, ignored = project_files(config, project_root)
    for path in files:
        errs, warns, obs, state = scan_path(path, config, project_root, hooks)
        if state is None:
            skipped += 1
            continue
        if isinstance(state, str):
            unread.append(state)
            continue
        read.append(path)
        errors_total.extend(errs)
        warns_total.extend(warns)
        analysis.extend(o for o in obs if o.get("kind") == "react-analysis")
        write_observations(log_path, obs)
    log_note(log_path)

    for line in react_web_check.summary(analysis):
        print(line)

    scanned = len(read)
    errs, warns = ratchet(config, scanned)
    for w in warns:
        print(w, file=sys.stderr)
    expected = declared_count(config, "expected_targets")[0]
    grown = scanned - expected if expected is not None else 0
    if grown > 0:
        print(growth_note(read, project_root), file=sys.stderr)
    if errs:
        print("\n".join(errs), file=sys.stderr)
        # 件数の異常も指摘の1つ（件数は説明のほうに入れる）。違反の一覧は、このあと全部出る
        _findings.tell([(re.sub(r"\d+", "N", e.strip().splitlines()[0]), e.strip().splitlines()[0]) for e in errs])
        if len(config.get("rules", [])) < (declared_count(config, "expected_rules")[0] or 0):
            _findings.tell([], ["ルールが足りないので、違反を出していません"])
            return 2
    broken = bool(errs)      # 検査の土台の異常。違反を出し終えてから落とす

    if scanned == 0:
        print("デザインハーネス異常: 中身を読んだファイルが 0 です。"
              "走査が空振りしています（対象外 "
              f"{skipped} 件 / git が無視 {len(ignored)} 件）。file_extensions と project_root を確認してください。",
              file=sys.stderr)
        broken = True
    if unread:
        print("デザインハーネス異常: 読めないファイルがあります（検査されていません）:",
              file=sys.stderr)
        print("\n".join(f"  {u}" for u in unread), file=sys.stderr)
        broken = True

    dead, notes = crushed_scopes(config)
    if notes:
        print("デザインハーネス注意:", file=sys.stderr)
        print("\n".join(notes), file=sys.stderr)
    if dead:
        print("デザインハーネス異常: 一度も走らないルールがあります:", file=sys.stderr)
        print("\n".join(dead), file=sys.stderr)
        broken = True

    _findings.tell([finding_of(e, project_root) for e in errors_total],
                   ["読んだファイルが 0 件か、読めないファイルか、走らないルールがあります"]
                   if unread or dead or not scanned else [])
    counts = f"対象外 {skipped} ファイル"
    if ignored:
        counts += f" / git が無視しているので見ていない {len(ignored)} ファイル: " + "、".join(ignored[:5]) \
                  + (f" ほか {len(ignored) - 5} 件" if len(ignored) > 5 else "")
    if errors_total:
        print("デザインハーネス違反を検出しました。代替案に従って修正してください。",
              file=sys.stderr)
        print("\n".join(errors_total), file=sys.stderr)
        if warns_total:
            print("\n注意（warn）:", file=sys.stderr)
            print("\n".join(warns_total), file=sys.stderr)
        print(f"\n（中身を読んだ {scanned} ファイル / {counts}）", file=sys.stderr)
        return 2
    if warns_total:
        print("デザインハーネス注意（warn）:", file=sys.stderr)
        print("\n".join(warns_total), file=sys.stderr)
    if broken:
        print(f"デザインハーネス: 読めた {scanned} ファイルに違反はありませんが、上の異常があるので合格にしません。"
              f"（{counts}）", file=sys.stderr)
        return 2
    rule_n = len(config.get("rules", []))
    print(f"デザインハーネス: {scanned} ファイルを {rule_n} ルールで検査。違反なし。"
          f"（{counts} / warn {len(warns_total)} 件）"
          + (f" 対象は宣言より {grown} 件多いです。" if grown > 0 else ""))
    return 0


def run_single(file_path, config, rules_path, project_root, hooks, log_path):
    """hook からの単一ファイル検査。"""
    path = Path(file_path)
    if hooks.get("notice"):
        hooks["notice"](path, project_root)

    scanning = LOG_SOURCE == "scan"
    if not is_target(path, config, project_root):
        return SKIP_CODE_TARGET if scanning else 0
    if not path.exists():
        # hook では消したファイルで来ることがあるので静かに通す。
        # 走査で読めないのは異常（QnD の Windows 追試: /c/... を C:\c\... と
        # 解釈して97ファイル全部が exists()=False で素通りしていた）
        if scanning:
            print(f"検査できませんでした（ファイルが見つかりません）: {file_path}",
                  file=sys.stderr)
            return SKIP_CODE_UNREAD
        return 0
    try:
        content = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return SKIP_CODE_UNREAD if scanning else 0

    soften = bool(hooks.get("soften") and hooks["soften"](path, project_root))
    errors, warns, obs = scan(content, config, path, project_root, soften)
    for line in react_web_check.summary(obs):
        print(line)
    write_observations(log_path, obs)

    if any(o.get("kind") == "ignored_expired" for o in obs):
        print(f"注意: 期限の切れた {IGNORE_MARK} を無効にしました（{path.name}）。\n"
              f"  直すか、理由と新しい期限（expires=YYYY-MM-DD）を書き直してください。",
              file=sys.stderr)
    if any(o.get("kind") == "ignored_no_expiry" for o in obs):
        print(f"注意: 期限の無い {IGNORE_MARK} は、この案件では無効です（{path.name}）。\n"
              f"  理由に expires=YYYY-MM-DD を添えてください。", file=sys.stderr)
    reason_min = int(config.get("ignore_reason_min", 0))
    if reason_min > 0 and any(o.get("kind") == "ignored_no_reason" for o in obs):
        print(f"注意: 理由の書かれていない {IGNORE_MARK} は無視しました（{path.name}）。\n"
              f"  「なぜその直値が要るのか」を同じ行か直前の行に"
              f" {reason_min} 文字以上で書いてください。", file=sys.stderr)

    if errors:
        print(f"デザインハーネス違反を検出しました（{path.name}）。"
              "代替案に従って修正してください。", file=sys.stderr)
        print("\n".join(errors), file=sys.stderr)
        if warns:
            print("\n注意（warn）:", file=sys.stderr)
            print("\n".join(warns), file=sys.stderr)
        return 2
    if warns:
        if soften:
            print(f"デザインハーネス注意（{path.name}・Figma に画面が無い対象）: "
                  f"{len(warns)} 件\n"
                  f"  値のルールは止めません。ただし直値のままだと Figma を直しても"
                  f"追従しません。Figma に足せる値なら足すのが本筋です。",
                  file=sys.stderr)
        else:
            print(f"デザインハーネス注意（warn・{path.name}）:", file=sys.stderr)
        print("\n".join(warns), file=sys.stderr)
    return 0



def self_test() -> int:
    """**落ちるところを見る。**（2026-09-21 新設）

    それまでこのエンジンに self-test が無く、`段の健全性` は
    「自己検査なし（外部の道具）: 禁止パターン」と毎回言っていました。
    **コメントを潰す変更を入れたので、意味が変わったところを試験にします。**
    """
    import tempfile
    ok = True
    rule = {"id": "no-prim", "pattern": r"Prim\.", "severity": "error",
            "forbidden": "画面から Prim を使わない", "instead": "Brand を使う"}
    cfg = {"rules": [rule], "file_extensions": [".swift"]}

    def run(code, r=None, name="A.swift"):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            f = root / name
            f.write_text(code, encoding="utf-8")
            c = dict(cfg)
            c["rules"] = [r or rule]
            e, w, _ = scan(code, c, f, root)
            return e, w

    cases = []

    e, _ = run("let a = Prim.accent40\n")
    cases.append(("コードの Prim. は捕まる", len(e) == 1))

    e, _ = run("// `Prim.accent40` になると全部同じ色になります\nlet a = 1\n")
    cases.append(("**注記の中の Prim. は捕まらない**", len(e) == 0))

    e, _ = run("/* Prim.accent40 の説明 */\nlet a = 1\n")
    cases.append(("**囲みコメントの中も捕まらない**", len(e) == 0))

    e, _ = run('let a = "Prim.accent40"\n')
    cases.append(("**文字列の中は捕まる**（潰してはいけない）", len(e) == 1))

    # **文字列の中の `//` をコメントと読まない。**読むと、そこから行末までが消え、
    # **その先の違反が見えなくなります**
    e, _ = run('let u = "https://example.com"\nlet a = Prim.x\n')
    cases.append(("文字列の中の `//` から後ろを消さない", len(e) == 1))
    e, _ = run('let u = "https://x/Prim.accent40"\n')
    cases.append(("**文字列の中の `//` の後ろも捕まる**", len(e) == 1))

    e, _ = run("let a = 1\nlet b = 2\nlet c = Prim.x\n")
    cases.append(("行番号がずれない", bool(e) and "行3" in e[0]))
    # **該当として出すのは元の行。**潰した写しを出すと注記が消え、読む人に伝わらない。
    # **注記が付いた行で試す**——付いていない行だと、潰しても同じ文になり差が出ない
    e2, _ = run("let c = Prim.x  // 生成物からの引き写しです\n")
    cases.append(("該当に元の行がそのまま出る（注記も残る）",
                  bool(e2) and "生成物からの引き写し" in e2[0]))

    e, _ = run("let a = Prim.x  // harness-ignore: 生成物なので許す\n")
    cases.append(("**harness-ignore は注記から読む**（潰す前に読む）", len(e) == 0))

    r2 = dict(rule); r2["コメントも見る"] = True
    e, _ = run("// Prim.x のこと\n", r2)
    cases.append(("宣言すれば注記も見る", len(e) == 1))

    e, _ = run("# Prim.x のこと\nx = 1\n", name="a.py")
    cases.append(("`#` のコメントも潰す", len(e) == 0))

    # ── **共通ルールが解けないときは 2 で止まる**（#132・2026-09-24）─────
    # それまでは「注意」を一行出して**ルール 0 件のまま検査を続け**、
    # seed_check が「rules.json に無いルール」を並べて**案件のせいに見せて**いた。
    # planttalk で Mac mini が丸一日止まった。
    with tempfile.TemporaryDirectory() as _td:
        _r = Path(_td)
        _rules = _r / "rules.json"
        _rules.write_text(json.dumps({"extends": ["../nowhere/swift.json"],
                                      "rules": [], "file_extensions": [".swift"]},
                                     ensure_ascii=False), encoding="utf-8")
        _cfg = load_rules(_rules)
        cases.append(("解けない extends を持ち上げる", bool(_cfg.get(UNRESOLVED))))

        # **代わりのトークンを、同じ値のときだけ名前と場所つきで案内する**（候補8・2026-11-03）
        (_r / "tokens.css").write_text(":root{\n  --gap-m: 16px;\n  --text-neutral-default: #222222;\n}\n",
                                       encoding="utf-8")
        _sp = {"id": "no-raw-spacing", "pattern": r"padding\s*:\s*\d", "severity": "error",
               "forbidden": "余白の直値", "instead": "tokens.css の変数"}
        _c = {"rules": [_sp], "file_extensions": [".css"], "token_sources": ["tokens.css"]}
        _e, _, _ = scan("a{padding:16px}\n", _c, _r / "x.css", _r)
        cases.append(("同じ値のトークンを名前と定義の場所で案内する",
                      len(_e) == 1 and "var(--gap-m)" in _e[0] and "tokens.css:2" in _e[0]))
        _e, _, _ = scan("a{padding:15px}\n", _c, _r / "x.css", _r)
        cases.append(("**同じ値が無ければ近い値を出さず、代用しないと言う**",
                      len(_e) == 1 and "近い値で代用しない" in _e[0] and "var(" not in _e[0]))
        _hx = {"id": "no-raw-hex", "pattern": r"#[0-9a-fA-F]{3,8}\b", "severity": "error",
               "forbidden": "色の直値", "instead": "tokens.css の変数"}
        _e, _, _ = scan("a{color:#222}\n", {**_c, "rules": [_hx]}, _r / "x.css", _r)
        cases.append(("3桁の hex も6桁と同じ値として引く",
                      len(_e) == 1 and "var(--text-neutral-default)" in _e[0]))
        _e, _, _ = scan("a{padding:16px}\n", {**_c, "token_sources": ["nothing.css"]}, _r / "x.css", _r)
        cases.append(("定義が読めないときは、探していないと言う",
                      len(_e) == 1 and "探していません" in _e[0]))
        _e, _, _ = scan("a{padding:16px}\n", {k: v for k, v in _c.items() if k != "token_sources"},
                        _r / "x.css", _r)
        cases.append(("token_sources が無ければ候補を出さない（これまでどおり）",
                      len(_e) == 1 and "候補:" not in _e[0]))
        (_r / "a.swift").write_text("let a = 1\n", encoding="utf-8")
        _rc = main(["--all", "--rules", str(_rules)], rules_path=_rules)
        cases.append(("**解けないときは 2（確かめられなかった）で止まる**", _rc == 2))

        # **解けるときは止めない**
        (_r / "reg").mkdir()
        (_r / "reg" / "swift.json").write_text(json.dumps(
            {"rules": [{"id": "x", "pattern": "ZZZ", "severity": "error",
                        "forbidden": "", "instead": ""}]}, ensure_ascii=False),
            encoding="utf-8")
        _rules.write_text(json.dumps({"extends": ["reg/swift.json"], "rules": [],
                                      "file_extensions": [".swift"]},
                                     ensure_ascii=False), encoding="utf-8")
        cases.append(("解けるときは持ち上げない",
                      not load_rules(_rules).get(UNRESOLVED)))

    # ── **概念の対**（#142）────────────────────────────────────────
    _cfg_pair = {"rules": [rule], SIBLINGS: {"Prim": ["Prim", "Brand"]}}
    cases.append(("**対の片方に規則が無ければ言う**",
                  any("Brand" in x for x in uncovered_siblings(_cfg_pair))))
    _cfg_ok = {"rules": [rule, {"id": "no-brand", "pattern": r"Brand\.", "severity": "error",
                                "forbidden": "", "instead": ""}],
               SIBLINGS: {"Prim": ["Prim", "Brand"]}}
    cases.append(("対の両方に規則があれば言わない", uncovered_siblings(_cfg_ok) == []))
    cases.append(("宣言が無ければ何も言わない", uncovered_siblings({"rules": [rule]}) == []))
    cases.append(("対が 1 つだけなら「対になりません」と言う",
                  any("2 つ以上" in x for x in uncovered_siblings(
                      {"rules": [rule], SIBLINGS: {"Prim": ["Prim"]}}))))

    for name, good in cases:
        if not good:
            print(f"self-test NG: {name}")
            ok = False
    print(f"[design_check] selftest {sum(1 for _, g in cases if g)}/{len(cases)} 件パス")
    return 0 if ok else 1


def main(argv=None, *, rules_path=None, hooks=None, log_path=None):
    """エンジンの入口。シムから rules_path と案件固有の hooks を渡して呼ぶ。

    hooks（すべて任意）:
      soften(path, project_root) -> bool
          そのファイルが「Figma に画面が無い対象」なら True（値ルールを warn に）
      notice(path, project_root) -> None
          層の注意など、検査の前に出す案件固有の表示
    """
    parser = argparse.ArgumentParser(
        description="デザインハーネスの禁止パターンを検査する")
    parser.add_argument("--self-test", "--selftest", dest="self_test",
                        action="store_true",
                        help="落ちるところを見る（網にもファイルにも触らない）")
    parser.add_argument("--all", action="store_true",
                        help="プロジェクト内の対象ファイルをすべて検査する")
    parser.add_argument("--rules", type=Path, default=None,
                        help="rules.json の場所（シムが指定する）")
    args = parser.parse_args(argv)
    if args.self_test:
        return self_test()

    rules_path = args.rules or rules_path
    if rules_path is None:
        rules_path = Path.cwd() / "design" / "rules.json"
    rules_path = Path(rules_path)
    hooks = hooks or {}

    config = load_rules(rules_path)
    # **共通ルールが解けていないなら、検査した気にならない**（#132）。
    # 0 件のルールで緑にも赤にもしない。**確かめられなかった（2）**で止める。
    if config and config.get(UNRESOLVED):
        print("デザインハーネス: **共通ルールが読めていません。検査していません。**",
              file=sys.stderr)
        for u in config[UNRESOLVED]:
            print(f"  解けなかった extends: {u}", file=sys.stderr)
        print("  **案件の設定は壊れていません。**隣のレジストリが無いか古いだけです。",
              file=sys.stderr)
        print("  design-systems を ~/dev に隣接クローンし、pull してから回してください。",
              file=sys.stderr)
        return 2
    if config is None:
        # fail-closed（テンプレ 2026-08-20 の是正。QnD 版は fail-open のままだった）
        return fail_config(rules_path)

    unrunnable = unrunnable_rules(config)
    if unrunnable:
        print("デザインハーネス異常: 実行できない形のルールがあります。"
              "件数に入るのに検査されないので、先に直してください。", file=sys.stderr)
        print("\n".join(unrunnable), file=sys.stderr)
        return 2

    broken = broken_patterns(config)
    if broken:
        print("デザインハーネス異常: 正規表現が壊れているルールがあります。"
              "そのルールは一度も走らないので、先に直してください。", file=sys.stderr)
        print("\n".join(broken), file=sys.stderr)
        return 2

    # **同じ概念の別の型に、規則が無い**（#142）。宣言したときだけ効く
    sib = uncovered_siblings(config)
    if sib:
        print("デザインハーネス異常: 宣言した「概念の対」に、規則の無い型があります。"
              "**種は隣の穴を見ません。**先に規則を足すか、対から外して理由を書いてください。",
              file=sys.stderr)
        print("\n".join(sib), file=sys.stderr)
        return 2

    project_root = find_project_root(rules_path, config)
    log_path = log_path or (rules_path.parent / ".harness_log.jsonl")

    if args.all:
        global LOG_SOURCE
        if LOG_SOURCE == "hook":
            LOG_SOURCE = "scan"
        return run_all(config, rules_path, project_root, hooks, log_path)

    payload = None
    if not sys.stdin.isatty():
        try:
            payload = json.load(sys.stdin)
        except (json.JSONDecodeError, ValueError):
            payload = None
    tool_input = (payload or {}).get("tool_input", {})
    file_path = tool_input.get("file_path", "")
    command = tool_input.get("command", "")

    if not file_path and command:
        # Bash 経由の編集: 対象ファイルを確実には特定できないので、
        # 書き込みの気配があれば全走査に倒す（2026-08-28）
        if not WRITE_HINTS.search(command):
            return 0
        return run_all(config, rules_path, project_root, hooks, log_path)
    if not file_path:
        # 入力が無い手動実行は全走査と同じ扱い（stdin 待ちで固まらせない）
        return run_all(config, rules_path, project_root, hooks, log_path)

    return run_single(file_path, config, rules_path, project_root, hooks, log_path)


if __name__ == "__main__":
    sys.exit(main())
