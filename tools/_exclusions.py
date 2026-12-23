"""検査から除外した物に、**代わりの検査があるか**を確かめる部品（`stage_check.py --stages` が呼ぶ・#238・2026-12-23）。

実害（文科省の案件）: 画面のコードが入ったフォルダを丸ごと `exclude_paths` に入れていて、禁止パターンの検査は
「違反 0 件」と言い続けた。別の検査で見ていたが、それを消しても誰も気づけない形だった。

`design/rules.json` の `exclude_paths`・`exclude_files` と、ファイル全体の除外（`ignore_for_file:`）が、
**git で追跡している・検査の対象の拡張子のファイル**を実際に隠しているときだけ、`design/stages.json` に
宣言を求める。node_modules や組み立ての出力のように、git に入っていない物は要らない。

    "検査から除外": {
      "web":         {"why": "別の仕組みの画面", "かわりの道具": "node design/web/check-raw-values.mjs", "reviewBy": "2027-03-31"},
      "lib/legacy/": {"why": "…", "かわりの道具": "python3 design/design_check.py --rules design/legacy.json --all", "reviewBy": "2027-03-31"},
      "lib/theme/":  {"why": "…", "かわりが要らない理由": "Figma から生成した物。生成器の段が見る", "reviewBy": "2027-03-31"}
    }

鍵は、除外に書いた文字のまま（`ignore_for_file` は、そのファイルの相対パス）。

**`かわりの道具` は、ここで実際に回す。**`stage_run.py` に渡し、結果の控えが「通過」のときだけ認める。違反なら
この段が落ち、回せない・時間切れ・「確かめていない」の申告なら 2 になる。verify.sh や CI の書き方は読まない。
2026-12-23 の監査で、行の文字から「回っていて、落ちたら全体が落ちる」を読む形は、落ちない書き方 24 通りを
全部通していたため（`if` で受ける・`; echo` で終わる・呼ばれない関数の中 など）。`かわりの段` は同じ理由でやめた。

**限界**: 隠したファイルの中身を本当に見ているかは、その検査の自己試験の仕事。0 件を見て 0 で終わる検査は、
ここでは見分けられない。同じ検査が verify.sh の段にもあれば、2 回走る。
"""
import importlib.util
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
from datetime import date
from pathlib import Path

import stage_run
from _gitenv import other_repo

ENGINE = Path(__file__).resolve().parent.parent / 'engine' / 'design_check.py'
KEY = '検査から除外'
WAYS = ('かわりの道具', 'かわりが要らない理由')
OLD_WAY = 'かわりの段'
#: 道具の前に書いてよい、動かす物。拡張子から選ぶこともできる（道具のパスだけを書いたとき）
RUNNERS = {'node', 'python', 'python3', 'bash', 'sh', 'ruby'}
BY_SUFFIX = {'.mjs': 'node', '.js': 'node', '.cjs': 'node', '.py': sys.executable, '.sh': 'bash', '.rb': 'ruby'}
#: 検査をしないで終わる引数
NOT_A_CHECK = re.compile(r'^(?:-h|(?i:--?(?:list|(?:self[-_]?test|help|version|dry[-_]?run)(?:=.*)?)))$')
#: shell の書き方。道具は shell を通さずに起こすので、書いても効かずに道具の引数になる
SHELL_WORDS = re.compile(r'[|&;<>`]|\$\(')
#: 代わりの検査の中から、もう一度ここへ来たか（verify.sh を代わりに書いた など）
INSIDE = 'HARNESS_EXCLUSION_RUN'
TIMEOUT = 300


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


def command_of(value, root, rules_path):
    """宣言の文字を、回すコマンドにする。([引数], 断る理由)。**検査を回さない書き方は断る。**"""
    try:
        words = shlex.split(value)
    except ValueError:
        return None, '引用符が閉じていません'
    if SHELL_WORDS.search(re.sub(r"'[^']*'|\"(?:[^\"\\]|\\.)*\"", '', value)):
        return None, 'shell の書き方（|| true・パイプ・> など）は効きません。道具をそのまま回すので、道具のパスと引数だけを書いてください（引数の文字なら引用符で囲む）'
    runner = words.pop(0) if words and words[0] in RUNNERS else None
    if not words:
        return None, '道具のパスがありません'
    tool, args = words[0].removeprefix('./'), words[1:]
    if tool.startswith('-') or Path(tool).is_absolute() or '..' in Path(tool).parts or not (root / tool).is_file():
        return None, (f'道具 {tool} がありません（書けるのは「案件からの相対パス 引数…」か、'
                      f'その前に {"・".join(sorted(RUNNERS))} を付けた形だけです）')
    idle = [a for a in args if NOT_A_CHECK.match(a)]
    if idle:
        return None, f'{" ".join(idle)} は、検査をしないで終わる引数です'
    if Path(tool).name == 'design_check.py':
        given = [b for a, b in zip(args, args[1:]) if a == '--rules'] + [a[len('--rules='):] for a in args if a.startswith('--rules=')]
        if not given or any((root / g).resolve() == rules_path.resolve() for g in given):
            return None, '除外している検査そのものです。別のルールで回すなら --rules を付けてください'
    if runner in ('python', 'python3'):
        runner = sys.executable
    runner = runner or BY_SUFFIX.get(Path(tool).suffix)
    return [*([runner] if runner else []), tool if runner else str(root / tool), *args], None


def run_tool(command, root):
    """代わりの検査を回し、結果の控えを返す。(控え, 出した文の終わり)。控えが無ければ CannotTell。

    出力はファイルに受ける。パイプで受けると、検査が切り離して残した子が閉じるまで待ち、上限の時間が効かない。
    """
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        log, said = Path(td) / 'result.jsonl', Path(td) / 'said.txt'
        env = {k: v for k, v in os.environ.items() if k != stage_run.RESULT_ENV}
        env[INSIDE] = '1'
        with open(said, 'wb') as out:
            subprocess.run([sys.executable, str(Path(stage_run.__file__).resolve()), '--name', '代わりの検査', '--timeout', str(TIMEOUT),
                            '--result-file', str(log), '--', *command], cwd=root, env=env, stdin=subprocess.DEVNULL,
                           stdout=out, stderr=subprocess.STDOUT)
        rows = stage_run.read_results(log) if log.is_file() else []
        text = said.read_text(encoding='utf-8', errors='replace')
    if len(rows) != 1:
        raise CannotTell(f'代わりの検査（{shlex.join(command)}）の結果の控えがありません')
    return rows[0], '\n'.join(f'      {x}' for x in text.strip().splitlines()[-6:])


def check(rules_path, decls, stages_name):
    """(落とす文の一覧, 通ったときに見せる文の一覧, 確かめられなかった文の一覧)。**代わりの検査を実際に回す。**"""
    if not rules_path.is_file():
        return [], [], []
    by_entry, by_file, root = hidden(rules_path)
    if not isinstance(decls, dict):
        return [f'  `{KEY}` は、除外の書き方を鍵にした辞書で書いてください'], [], []
    errs, said, unsure, ran = [], [], [], {}
    for name, files in [*by_entry.items(), *((f, [f]) for f in by_file)]:
        what = (f'「{name}」の除外（検査の対象のファイル {len(files)} 件。例: {files[0]}）' if name in by_entry else
                f'「{name}」の中の ignore_for_file（{"・".join(by_file[name])}）')
        d = decls.get(name)
        if not isinstance(d, dict):
            errs.append(f'  {what}に、**代わりの検査の宣言がありません**。\n'
                        f'    除外を外すか、{stages_name} に書いてください（かわりの道具・かわりが要らない理由 の'
                        f'どれか1つ）:\n      "{KEY}": {{{json.dumps(name, ensure_ascii=False)}: '
                        '{"why": "外した理由", "かわりの道具": "代わりに見る検査のコマンド", "reviewBy": "YYYY-MM-DD"}}')
            continue
        if str(d.get(OLD_WAY, '')).strip():
            errs.append(f'  {what}の宣言の「{OLD_WAY}」は使えません。段の名前だけでは、回って落ちるかを確かめられないためです。'
                        'かわりの道具 に、その段が回しているコマンドを書いてください。')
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
        if way == 'かわりの道具':
            if os.environ.get(INSIDE):
                raise CannotTell(f'代わりの検査の中から、同じ確かめがもう一度始まりました（{value}）')
            command, why = command_of(value, root, rules_path)
            if why:
                errs.append(f'  {what}の代わりの検査「{value}」は使えません: {why}')
                continue
            key = tuple(command)
            if key not in ran:
                ran[key] = run_tool(command, root)
            rec, tail = ran[key]
            if rec.get('status') == 'pass':
                said.append(f'{what} → {value}（回して、通りました）')
            elif rec.get('status') == 'fail':
                errs.append(f'  {what}の代わりの検査「{value}」が、**落ちました**（終了コード {rec.get("exit_code")}）:\n{tail}')
            else:
                unsure.append(f'  {what}の代わりの検査「{value}」で、**確かめられませんでした**'
                              f'（{stage_run.REASON_JA.get(rec.get("reason"), rec.get("reason"))}）:\n{tail}')
        else:
            said.append(f'{what} → 代わりは要らない: {value}')
    for name in decls:
        if name not in by_entry and name not in by_file:
            errs.append(f'  `{KEY}` の「{name}」は、もう何も隠していません。宣言のほうが古くなっています。消してください。')
    return errs, said, unsure
