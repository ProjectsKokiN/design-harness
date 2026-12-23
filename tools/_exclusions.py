"""検査から除外した物に、**代わりの検査があるか**を確かめる部品（`stage_check.py --stages` が呼ぶ・#238・2026-12-23）。

実害（文科省の案件）: 画面のコードが入ったフォルダを丸ごと `exclude_paths` に入れていて、禁止パターンの検査は
「違反 0 件」と言い続けた。別の検査で見ていたが、それを消しても誰も気づけない形だった。

`design/rules.json` の `exclude_paths`・`exclude_files` と、ファイル全体の除外（`ignore_for_file:`）が、
**git で追跡している・検査の対象の拡張子のファイル**を実際に隠しているときだけ、`design/stages.json` に
宣言を求める。node_modules や組み立ての出力のように、git に入っていない物は要らない。

    "検査から除外": {
      "web":         {"why": "別の仕組みの画面", "かわりの道具": "web/scripts/check-raw-values.mjs", "reviewBy": "2027-03-31"},
      "lib/legacy/": {"why": "…", "かわりの段": "旧画面の点検", "reviewBy": "2027-03-31"},
      "lib/theme/":  {"why": "…", "かわりが要らない理由": "Figma から生成した物。生成器の段が見る", "reviewBy": "2027-03-31"}
    }

鍵は、除外に書いた文字のまま（`ignore_for_file` は、そのファイルの相対パス）。

**限界**: 代わりの検査が「回っていて、落ちたら検査全体が落ちる」ことまでを見る。隠したファイルの中身を本当に
見ているかは、その検査の自己試験の仕事。
"""
import importlib.util
import json
import re
import shlex
import subprocess
from datetime import date
from pathlib import Path

from _gitenv import other_repo

ENGINE = Path(__file__).resolve().parent.parent / 'engine' / 'design_check.py'
KEY = '検査から除外'
WAYS = ('かわりの段', 'かわりの道具', 'かわりが要らない理由')
#: 終了コードを消す書き方。**`|| exit 1` のように落とす物は当たらない**
SWALLOW = re.compile(r'\|\|\s*(?:true|:|echo|printf)(?:\s|$)|;\s*(?:true|:)\s*$|\|\|\s*exit\s+0\b')
SHELL_NOTE = re.compile(r'^\s*(?:note|echo|printf|needs|after)(?:\s|$)')
#: 1つの行の中で、道具を**回していない**部分（在るかを見るだけ・文を出すだけ）
LOOKS = re.compile(r'^\s*(?:(?:if|elif|then|else)\s+)*!?\s*(?:\[|test|echo|printf)(?:\s|$)')
STEP = re.compile(r'^\s*(step|note)\s+"([^"]+)"\s+(.*)$')


class CannotTell(Exception):
    """確かめられない（終了コード 2）。"""


def engine():
    spec = importlib.util.spec_from_file_location('_excl_design_check', ENGINE)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def tracked(root):
    try:
        r = subprocess.run(['git', '-C', str(root), 'ls-files', '-z'], capture_output=True, env=other_repo())
    except OSError as e:
        raise CannotTell(f'git を起こせません（{type(e).__name__}）') from e
    if r.returncode != 0:
        raise CannotTell('git で追跡しているファイルの一覧を読めません（除外が何を隠しているか分かりません）')
    return [p.decode('utf-8', 'replace') for p in r.stdout.split(b'\0') if p]


def hidden(rules_path):
    """除外が隠しているファイル。({除外の書き方: [相対パス]}, {相対パス: [無効にしたルールの id]}, 案件の場所)。"""
    dc = engine()
    config = dc.load_rules(rules_path)
    if config is None:
        raise CannotTell(f'{rules_path.name} が読めません（何を除外しているか分かりません）')
    if config.get(dc.UNRESOLVED):
        raise CannotTell(f'{rules_path.name} の extends を解決できません（何を除外しているか分かりません）')
    root = dc.find_project_root(rules_path, config)
    exts = dc.target_suffixes(config)
    by_entry, by_file = {}, {}
    for rel in tracked(root):
        path = root / rel
        if path.suffix not in exts or set(Path(rel).parts) & dc.SKIP_DIRS or not path.is_file():
            continue
        entries = [e for e in config.get('exclude_paths', []) if '/' + e.strip('/') + '/' in f'/{rel}/']
        entries += [e for e in config.get('exclude_files', []) if dc.excluded_file(path.name, [e])]
        for e in dict.fromkeys(entries):
            by_entry.setdefault(e, []).append(rel)
        if entries:
            continue
        text = path.read_text(encoding='utf-8', errors='replace')
        if 'ignore_for_file:' not in text:
            continue
        off = dc.ignored_rule_ids(text)
        ids = [r['id'] for r in config.get('rules', []) if r.get('id') in off
               and path.suffix in (r.get('extensions') or config.get('file_extensions') or [path.suffix])]
        if ids:
            by_file[rel] = ids
    return by_entry, by_file, root


def calls(verify, ci_dir, logical_lines):
    """**落ちたら全体が落ちる行**と、段の見出し。([行], {見出し: (関門か, その段の行)})。"""
    lines, stages = [], {}

    def gates(line):
        return not (line.lstrip().startswith('#') or SHELL_NOTE.match(line) or SWALLOW.search(line))
    if verify.exists():
        for line in logical_lines(verify.read_text(encoding='utf-8', errors='replace')):
            m = STEP.match(line)
            if m:
                stages[m.group(2)] = (m.group(1) == 'step' and gates(line), m.group(3))
            if gates(line):
                lines.append(line)
    for y in sorted([*ci_dir.glob('*.yml'), *ci_dir.glob('*.yaml')]) if ci_dir and ci_dir.exists() else []:
        # 1つの手順（`- name:`・`- run:` から次の `- ` まで）ごとに見る。落ちても続ける手順は代わりにならない
        for block in re.split(r'(?m)^(?=\s*-\s)', y.read_text(encoding='utf-8', errors='replace')):
            soft = re.search(r'(?m)^\s*-?\s*continue-on-error:\s*(?!false\b)\S', block)
            body = [re.sub(r'^\s*-?\s*run:\s*[|>]?[-+]?\s*', '', x) for x in logical_lines(block)
                    if not re.match(r'^\s*-?\s*(?:name|uses|if|with|env|id):', x)]
            good = [x for x in body if x.strip() and gates(x)] if not soft else []
            lines += good
            name = re.search(r'(?m)^\s*-?\s*name:\s*(.+?)\s*$', block)
            if name and body:
                stages.setdefault(name.group(1).strip('"\''), (bool(good), '\n'.join(good)))
    return lines, stages


def runs_tool(line, tool):
    """その行が `tool`（案件からの相対パス）を呼んでいるか。`cd` した先からの短い書き方も受け取る。"""
    for part in re.split(r'&&|\|\||;', line):
        if LOOKS.match(part):
            continue
        try:
            words = shlex.split(part, comments=True)
        except ValueError:
            words = part.split()
        for w in words:
            w = re.sub(r'^(?:\$\{?\w+\}?/|\./)+', '', w.strip('();&|'))
            if w and (w == tool or tool.endswith('/' + w)):
                return True
    return False


def check(rules_path, verify, ci_dir, decls, stages_name, logical_lines, norm):
    """(落とす文の一覧, 通ったときに見せる文の一覧)。"""
    if not rules_path.is_file():
        return [], []
    by_entry, by_file, root = hidden(rules_path)
    if not isinstance(decls, dict):
        return [f'  `{KEY}` は、除外の書き方を鍵にした辞書で書いてください'], []
    errs, said = [], []
    lines, stages = calls(verify, ci_dir, logical_lines)
    labels = {norm(k): v for k, v in stages.items()}
    for name, files in [*by_entry.items(), *((f, [f]) for f in by_file)]:
        what = (f'「{name}」の除外（検査の対象のファイル {len(files)} 件。例: {files[0]}）' if name in by_entry else
                f'「{name}」の中の ignore_for_file（{"・".join(by_file[name])}）')
        d = decls.get(name)
        if not isinstance(d, dict):
            errs.append(f'  {what}に、**代わりの検査の宣言がありません**。\n'
                        f'    除外を外すか、{stages_name} に書いてください（かわりの段・かわりの道具・かわりが要らない理由 の'
                        f'どれか1つ）:\n      "{KEY}": {{{json.dumps(name, ensure_ascii=False)}: '
                        '{"why": "外した理由", "かわりの道具": "代わりに見る検査のパス", "reviewBy": "YYYY-MM-DD"}}')
            continue
        ways = [w for w in WAYS if str(d.get(w, '')).strip()]
        lack = [k for k in ('why', 'reviewBy') if not str(d.get(k, '')).strip()]
        if lack or len(ways) != 1:
            errs.append(f'  {what}の宣言に {" / ".join(lack or WAYS)} が'
                        + ('ありません。' if lack else f'{"2つ以上あります" if ways else "ありません"}（どれか1つを書く）。'))
            continue
        try:
            late = date.fromisoformat(str(d['reviewBy'])) < date.today()
        except ValueError:
            errs.append(f'  {what}の宣言の reviewBy が日付ではありません: {d["reviewBy"]}')
            continue
        if late:
            errs.append(f'  {what}の宣言は棚卸しの期限（{d["reviewBy"]}）を過ぎています。まだ除外が要るか確かめてください。')
            continue
        way, value = ways[0], str(d[ways[0]]).strip()
        if way == 'かわりの段':
            gate, body = labels.get(norm(value), (None, ''))
            if gate is None:
                errs.append(f'  {what}の代わりの段「{value}」が、{verify.name} にも CI にもありません。')
            elif not gate:
                errs.append(f'  {what}の代わりの段「{value}」は、**落ちても検査が落ちません**（note か、終了コードを消しています）。')
            elif 'design_check.py' in body and '--rules' not in body:
                errs.append(f'  {what}の代わりが、除外している検査そのものです（「{value}」）。除外したファイルは見ていません。')
            else:
                said.append(f'{what} → 段「{value}」')
        elif way == 'かわりの道具':
            tool = value.removeprefix('./')
            if Path(tool).name == 'design_check.py':
                errs.append(f'  {what}の代わりが、除外している検査そのものです（{tool}）。別のルールで回しているなら、かわりの段 に書いてください。')
            elif Path(tool).is_absolute() or '..' in Path(tool).parts or not (root / tool).is_file():
                errs.append(f'  {what}の代わりの道具 {tool} がありません。')
            elif not any(runs_tool(x, tool) for x in lines):
                errs.append(f'  {what}の代わりの道具 {tool} を、**{verify.name} も CI も回していません**'
                            '（コメント・note・終了コードを消した行は数えません）。')
            else:
                said.append(f'{what} → {tool}')
        else:
            said.append(f'{what} → 代わりは要らない: {value}')
    for name in decls:
        if name not in by_entry and name not in by_file:
            errs.append(f'  `{KEY}` の「{name}」は、もう何も隠していません。宣言のほうが古くなっています。消してください。')
    return errs, said
