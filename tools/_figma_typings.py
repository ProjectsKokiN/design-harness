"""Figma の公式の型定義（`plugin-api.d.ts`）から、ノードのプロパティ名と取りうる値を読む部品（import するだけ）。

`vocab/figma-properties.json` の分母を**記憶でも目視でもなく公式の一覧から**作るためにあります（2026-12-23）。
それまでの一覧は、案件のファイルを実測した手書きでした。使っていないプロパティは実測に出ないので、
グリッドの配置・文字の飾り・切り抜きの種類などが載っておらず、「読めていない」の数にも入りませんでした。

型定義の取り方と照合は `figma_freshness.py --vocab-check --typings <ファイル>`（外への通信はしません）。
"""
import re

#: 画面と部品に現れるノード。FigJam・Slides だけの物（付箋・表・スライドなど）は見ない
NODES = ("FrameNode", "GroupNode", "ComponentNode", "ComponentSetNode", "InstanceNode", "SlotNode", "TextNode",
         "TextPathNode", "RectangleNode", "LineNode", "EllipseNode", "PolygonNode", "StarNode", "VectorNode",
         "BooleanOperationNode", "TransformGroupNode", "SectionNode")

_INTERFACE = re.compile(r"^(?:export )?(?:declare )?interface (\w+)(?:<[^>\n]*>)?\s*(?:extends\s+([^{]+?))?\s*\{(\s*\}|.*?^\})", re.S | re.M)
_ALIAS = re.compile(r"^(?:export )?(?:declare )?type (\w+)(?:<[^>\n]*>)?\s*=\s*((?:[^\n]*\n)(?:[ \t]+[^\n]*\n)*)", re.M)
_MEMBER = re.compile(r"^  (?:readonly )?(\w+)\??\s*:\s*(.*(?:\n {4,}.*)*)", re.M)
#: 言語に元からある型。値の種類は持たない
_BUILTIN = {"string", "number", "boolean", "undefined", "unknown", "any", "void", "never", "object", "symbol",
            "true", "false", "Uint8Array", "ArrayBuffer", "Date"}


def _literals(expr, alias, unread, depth=0):
    """型の式から、大文字の文字列の値を全部集める。文字列でない型（数・配列・入れ子）が主なら空。

    **定義が見つからない型の名前は `unread` に入れる。**「値の決まりが無い」と「読めなかった」を同じ空にしない
    （2026-12-23 の監査。`declare type` を読んでおらず、3つの欄の控えが空のまま「すべて合っている」と出ていた）。
    """
    expr = re.sub(r"\|\s*(?:PluginAPI\['mixed'\]|null)", "", expr)       # 混在・無しは値の種類ではない
    expr = expr.strip().rstrip(";").strip()
    if any(c in expr for c in "{[<("):
        return set()
    out = set()
    for part in (p.strip() for p in expr.split("|")):
        if re.fullmatch(r"'[A-Z][A-Z0-9_]*'", part):
            out.add(part.strip("'"))
        elif part in alias and depth < 8:
            out |= _literals(alias[part], alias, unread, depth + 1)
        elif re.fullmatch(r"[A-Za-z_]\w*", part) and part not in _BUILTIN:
            unread.add(part)
    return out


def node_properties(text) -> dict:
    """`{プロパティ名: [取りうる値]}`。値が決まった文字列でなければ空の一覧。**メソッドは含めない。**

    読めない型定義（ノードか、その継ぐ先か、使っている型の定義が見つからない）は `ValueError`。**欠けたまま返さない。**
    """
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    text = re.sub(r"//[^\n]*", "", text)
    alias = dict(_ALIAS.findall(text))
    body = {n: ([x.strip().split("<")[0] for x in (ext or "").split(",") if x.strip()], b)
            for n, ext, b in _INTERFACE.findall(text)}
    out, seen, missing, unread = {}, set(), [], set()

    def walk(name):
        if name in seen:
            return
        seen.add(name)
        if name not in body:
            missing.append(name)
            return
        parents, b = body[name]
        for prop, typ in _MEMBER.findall(b):
            if prop == "type":          # ノードの種類。値はノードごとに1つなので集めない
                out.setdefault(prop, set())
                continue
            out.setdefault(prop, set()).update(_literals(typ, alias, unread))
        for p in parents:
            walk(p)
    for n in NODES:
        walk(n)
    missing += unread - set(body)       # interface は値の決まった文字列ではないので、空でよい
    if missing:
        raise ValueError("型定義に見つからない物: " + " / ".join(sorted(missing)))
    return {k: sorted(v) for k, v in sorted(out.items())}
