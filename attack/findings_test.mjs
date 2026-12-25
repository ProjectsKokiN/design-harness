// 画面の検査が、指摘を1件ずつ控えに書くか（#208）。ブラウザは要らない。書き方は tools/_findings.py と同じ
import assert from 'node:assert/strict';
import { readdirSync, readFileSync, rmSync, mkdtempSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { findings, tell } from '../engine/web_findings.mjs';

const at = {browser: 'chromium', name: 'トップ', url: 'http://127.0.0.1:4001/a'};
const key = row => findings([row])[0].split('\t')[1];
const one = {...at, status: 'failed', check: 'layout', target: 'h1', detail: '横の位置 10 / 12'};
assert.equal(key(one), key({...one, url: 'http://localhost:5002/a', detail: '横の位置 10 / 15'}), 'ポートか値が変わっただけで、別の指摘になる');
assert.notEqual(key(one), key({...one, target: 'h2'}), '別の所が同じ指摘になる');
assert.notEqual(key(one), key({...one, url: 'http://127.0.0.1:4001/b'}), '別の画面が同じ指摘になる');
assert.notEqual(key(one), key({...one, browser: 'webkit'}), '別のブラウザが同じ指摘になる');
assert.deepEqual(findings([one])[0].split('\t').slice(0, 1).concat(findings([one])[0].split('\t')[2]), ['finding', '横の位置 10 / 12\n']);
const tint = {status: 'failed', check: 'contrast', browser: 'chromium', kind: '枠', count: 3, detail: '#ccc と #fff'};
assert.equal(findings([tint]).length, 3, '件数を数えていない');
assert.notEqual(key(tint), key({...tint, detail: '#ddd と #fff'}), '色の組が違うのに同じ指摘になる');
assert.deepEqual(findings([{status: 'checked'}]), []);
assert.match(findings([{status: 'checked'}, {status: 'unverified', why: '時間切れ'}]).join(''), /^partial\t.*時間切れ\n$/, '測れなかった物を言っていない');
assert.match(findings([]).join(''), /^partial\t/, '0 件を、全部の一覧として書いた');
assert.equal(findings([{...one, detail: 'a\n\tb'}])[0].split('\n').length, 2, '改行が残り、行が割れる');

const dir = mkdtempSync(join(tmpdir(), 'findings-'));
try {
  delete process.env.HARNESS_STAGE_FINDINGS;
  delete process.env.HARNESS_STAGE_PARENT;
  tell([one]);
  process.env.HARNESS_STAGE_FINDINGS = join(dir, 'f.txt');
  tell([one]);
  assert.match(readFileSync(join(dir, 'f.txt'), 'utf8'), /^finding\t[^\t]+\t[^\t]+\n$/);
  // 段が直に起こしたときだけ書く。試験が自分の控えに差し替えていれば書く
  const count = parent => { process.env.HARNESS_STAGE_PARENT = parent; tell([one]); return readFileSync(join(dir, 'f.txt'), 'utf8').split('\n').length - 1; };
  assert.deepEqual([`1 ${join(dir, 'f.txt')}`, `${process.ppid} ${join(dir, 'f.txt')}`, '1 /other/f.txt'].map(count), [1, 2, 3], '見本に当てた道具の指摘を、段の指摘に書いた');
  delete process.env.HARNESS_STAGE_PARENT;
} finally { rmSync(dir, {recursive: true, force: true}); }
// 画面の検査の入口が、書かずに終わっていないか
const engine = new URL('../engine/', import.meta.url);
const checks = readdirSync(engine).filter(f => /^web_\w+_check\.mjs$/.test(f));
assert.ok(checks.length >= 5, `画面の検査が ${checks.length} 本しか見つからない`);
for (const f of checks) assert.match(readFileSync(new URL(f, engine), 'utf8'), /\n\s*tell\(result\.results\);\n/, `${f} が指摘の一覧を書いていない`);
console.log(`findings_test: OK（画面の検査 ${checks.length} 本）`);
