"""Reactの入口と運用修正を本物のコマンドで確かめる。"""
import contextlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'tools'))
import inbox_tool
import figma_freshness
import frame_io


class Improvements(unittest.TestCase):
    def test_joint_request(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            f, archive = root / 'tasks.md', root / 'archive.md'
            header = '## 2026-10-13 宛先: Mac mini / Windows [Mac mini:未対応 / Windows:未対応] — build'
            text = header + '\n\n本文\n\n## 未対応の依頼（索引）\n- 2026-10-13 宛先: Mac mini / Windows — **build**\n'
            f.write_text(text, encoding='utf-8')
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(inbox_tool.do_complete(f, archive, 'build'), 2)
                self.assertEqual(f.read_text(encoding='utf-8'), text)
                self.assertEqual(inbox_tool.do_complete(f, archive, 'build', 'Windows'), 0)
                self.assertFalse(archive.exists())
                current = f.read_text(encoding='utf-8')
                self.assertIn('Windows:完了', current)
                self.assertIn('**build**', current)
                self.assertFalse(inbox_tool.malformed_heads(current))
                self.assertEqual(inbox_tool.sections(current)[0][4], '未対応')
                self.assertEqual(inbox_tool.do_complete(f, archive, 'build', 'Mac mini'), 0)
                self.assertNotIn('build', f.read_text(encoding='utf-8'))
                self.assertIn('Windows:完了', archive.read_text(encoding='utf-8'))
            self.assertTrue(inbox_tool.malformed_heads(header.replace('Windows:未対応','Unknown:未対応')))

    def test_stroke_changes_digest(self):
        original = {'type': 'RECTANGLE', 'name': 'A', 'strokeWeight': 4}
        self.assertNotEqual(figma_freshness.node_digest(original), figma_freshness.node_digest({**original, 'strokeWeight': 8}))
        self.assertNotEqual(figma_freshness.node_digest(original), figma_freshness.node_digest({**original, 'strokeTopWeight': 2}))

    def test_react_entry_and_gaps(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / 'design').mkdir()
            rules = root / 'design/rules.json'
            # 共通の Web ルールの本数は手で書かない（2026-11-03 に 13 → 20 本になり、ここが落ちた）
            web_rules = len(json.loads((ROOT / 'rules/web.json').read_text(encoding='utf-8'))['rules'])
            rules.write_text(json.dumps({'extends': [str(ROOT / 'rules/web.json')],
                'file_extensions': ['.css'], 'expected_rules': web_rules, 'expected_targets': 1,
                'project_root': '..', 'rules': []}), encoding='utf-8')
            source = root / 'view.tsx'
            def run(code, argv=None):
                source.write_text(code, encoding='utf-8')
                return subprocess.run([sys.executable, str(ROOT / 'engine/design_check.py'), '--rules', str(rules), *(argv or [])],
                    input=json.dumps({'tool_input': {'file_path': str(source)}}), capture_output=True,
                    text=True, encoding='utf-8', env={**os.environ, 'HARNESS_SOURCE':'test'})
            r = run('const A=()=> <div style={{padding:16}}/>;')
            self.assertEqual(r.returncode, 2)
            self.assertIn('no-react-raw-values', r.stderr)
            self.assertIn('解析できた 1件', r.stdout)
            r = run('const A=()=> <div style={{padding:"var(--gap-xs)"}}/>;', ['--all'])
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn('未検証範囲', r.stdout)
            r = run('const A=()=> <div style={importedStyles}/>;')
            self.assertEqual(r.returncode, 2)
            self.assertIn('解析できなかった 1件', r.stdout)
            cfg = root / 'design/gaps.json'
            cfg.write_text(json.dumps({'rules':'design/rules.json'}),encoding='utf-8')
            r = subprocess.run([sys.executable,str(ROOT/'tools/gap_report.py'),'--config',str(cfg),'--no-write'],
                capture_output=True,text=True,encoding='utf-8')
            self.assertEqual(r.returncode,2,r.stderr)
            self.assertIn('解析できなかった 1件',r.stdout)
            self.assertNotIn('コードが綺麗という意味',r.stdout)

    def test_css_modules_are_checked_somewhere(self):
        """className の CSS Modules を通すのは、**その CSS がこの検査の対象に入っているときだけ**（#238）。"""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            (root / 'design').mkdir()
            (root / 'web/parts').mkdir(parents=True)
            rules = root / 'design/rules.json'
            base = {'extends': [str(ROOT / 'rules/web.json')], 'file_extensions': ['.css', '.tsx'],
                    'project_root': '..', 'rules': []}
            css = root / 'web/parts/a.module.css'
            source = root / 'web/parts/view.tsx'
            def run(spec='./a.module.css', body='className={styles.card}', argv=(), **over):
                rules.write_text(json.dumps({**base, **over}), encoding='utf-8')
                source.write_text(f'import styles from "{spec}";\nexport const A=()=> <div {body}/>;\n', encoding='utf-8')
                return subprocess.run([sys.executable, str(ROOT / 'engine/design_check.py'), '--rules', str(rules), *argv],
                    input=json.dumps({'tool_input': {'file_path': str(source)}}), capture_output=True,
                    text=True, encoding='utf-8', env={**os.environ, 'HARNESS_SOURCE': 'test'})
            css.write_text('.card { color: var(--text); }\n', encoding='utf-8')
            for spec in ('./a.module.css', '@/parts/a.module.css'):
                r = run(spec)
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            # 同じファイルの直値は、今までどおり止まる
            r = run(body='className={styles.card} style={{padding:16}}')
            self.assertEqual(r.returncode, 2)
            self.assertIn('no-react-raw-values', r.stderr)
            # CSS の側の直値は、CSS の側で止まる（TSX で通した分の代わりがある）
            css.write_text('.card { color: #ff0000; }\n', encoding='utf-8')
            r = run(argv=['--all'])
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
            self.assertIn('a.module.css', r.stderr)
            # CSS が対象の外なら、直値を誰も見ない → 通さない
            for over in ({'exclude_paths': ['web/parts/a.module.css']}, {'exclude_files': ['a.module.css']}):
                r = run(**over)
                self.assertEqual(r.returncode, 2, (over, r.stdout))
                self.assertIn('検査の対象に入っていません', r.stderr)
            # `.css` を対象に書いていなければ、CSS を名指しするルールがほかにあっても通さない（余白と角丸を誰も見ない）
            css.write_text('.card { padding: 16px; border-radius: 8px; }\n', encoding='utf-8')
            for argv in ([], ['--all']):
                r = run(argv=argv, file_extensions=['.tsx'])
                self.assertEqual(r.returncode, 2, (argv, r.stdout))
                self.assertIn('余白・角丸の直値を書いても止まりません', r.stderr)
            r = run('./b.module.css')
            self.assertEqual(r.returncode, 2)
            self.assertIn('が見つかりません', r.stderr)
            # 全体の検査がいつも読み飛ばすフォルダの CSS は、直値を誰も見ない → 通さない
            for folder in ('build', 'dist', 'archive'):
                (root / 'web/parts' / folder).mkdir()
                (root / 'web/parts' / folder / 'c.module.css').write_text('.card { padding: 16px; }\n', encoding='utf-8')
                for argv in ([], ['--all']):
                    r = run(f'./{folder}/c.module.css', argv=argv)
                    self.assertEqual(r.returncode, 2, (folder, argv, r.stdout))
                    self.assertIn(f'いつも読み飛ばすフォルダ（{folder}）', r.stderr)
            # CSS の中で検査を切っていれば、TSX の側も通さない（切った CSS を「見ている」と数えない）
            for name in ('no-raw-hex, no-non-token-color', 'avoid_raw_hex, avoid_non_token_color', 'no-raw-spacing'):
                css.write_text(f'/* ignore_for_file: {name} */\n.card {{ color: var(--text); }}\n', encoding='utf-8')
                r = run()
                self.assertEqual(r.returncode, 2, (name, r.stdout + r.stderr))
                self.assertIn('ignore_for_file で', r.stderr)
            # 切っても、ほかのルールが同じ直値を止めるなら通す
            for name in ('no-such-rule', 'no-raw-hex'):
                css.write_text(f'/* ignore_for_file: {name} */\n.card {{ color: var(--text); }}\n', encoding='utf-8')
                r = run()
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            # 行の除外は、理由があれば通す。無ければ（空白や記号だけでも）通さない
            css.write_text('.card {\n  color: #ff0000; /* harness-ignore: 外部の埋め込みの指定色 */\n}\n', encoding='utf-8')
            r = run()
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            for mark in ('/* harness-ignore */', '/* harness-ignore: */', '/* harness-ignore -- */'):
                css.write_text(f'.card {{\n  color: #ff0000; {mark}\n}}\n', encoding='utf-8')
                r = run()
                self.assertEqual(r.returncode, 2, (mark, r.stdout + r.stderr))
                self.assertIn('の 2 行目は、理由の無い harness-ignore', r.stderr)

    def test_directory_input(self):
        with tempfile.TemporaryDirectory() as td:
            r=subprocess.run([sys.executable,str(ROOT/'tools/design_md_check.py'),'--project',td,'--harness',td],
                capture_output=True,text=True,encoding='utf-8')
            self.assertEqual(r.returncode,2)
            self.assertNotIn('Traceback',r.stderr)

    def test_missing_node(self):
        from unittest.mock import patch
        sys.path.insert(0,str(ROOT/'engine'))
        import react_web_check
        with patch.object(react_web_check.shutil,'which',return_value=None):
            r=react_web_check.analyze('<div/>','a.tsx')
            self.assertEqual(r['parsed'],0)
            self.assertEqual(r['unparsed'],1)


if __name__ == '__main__':
    unittest.main()
