// ブラウザで画面を1件ずつ測る検査の、共通の回し方（#232・#234）。
// web_render_check.mjs と web_layout_check.mjs が使う。単体では動かない
//
// - 予定の全件を先に決め、束に分けて並べて測る。束ごとに自分のブラウザを起こすので、1つが落ちてもほかは続く
// - 予定と、測り終えた件を突き合わせる。**欠けがあれば確かめられなかった（2）**
// - 途中経過を $HARNESS_STAGE_PROGRESS に書く。段の実行役（stage_run.py）が、時間切れのときに読む
import { appendFileSync } from 'node:fs';
import { chromium, webkit } from 'playwright';

// 結果の limits に、どの検査も入れる
export const LINUX = 'Linux のブラウザでは未検証です（この検査の試験は Mac だけで回しています）。Linux で回すと、書体とマウスの扱いの違いで、結果が変わることがあります';

const TYPES = {chromium, webkit};

function progress(kind, id) {
  if (process.env.HARNESS_STAGE_PROGRESS) appendFileSync(process.env.HARNESS_STAGE_PROGRESS, `${kind}\t${id}\n`);
}

// マウスを画面の外に出す。**Linux の Chromium は、動かさなくてもマウスが左上（0, 0）に載っているとして :hover を当てる。**
// 左上にある物の「重ねると出る」が出たまま測られ、隠れた字を見逃した（2026-12-25 に GitHub の検査で見つかった。Mac では載らない）
export const mouseAway = page => page.mouse.move(-1, -1);

// **外へ1回動かすだけでは足りない。**実物の Linux では、少しあとに :hover が当たり直した（2026-12-25 に GitHub の検査で落ちた）。
// そこで、画面を読む関数は必ず read を通す。**読むのと同じ1回の実行の中で** :hover を確かめるので、確かめた後に載ることが無い。
// 載っていれば読まずに、出し直して待つ。それでも載るなら OnTop を投げ、呼ぶ側は「確かめられなかった」にする
export class OnTop extends Error {}
const AWAY = [[-1, -1], [-200, -200], [99999, 99999]], TRIES = 8;

// 宣言した click・hover のあとは、操作した所にマウスがあるのが正しいので、確かめない
export const touched = new WeakSet();

// 出したあとの、消えていく動きが終わるまで待つ（JavaScript が無効の画面でも使える）
async function calm(page) {
  await page.waitForTimeout(50);
  for (let i = 0; i < 30 && await page.evaluate(() => document.getAnimations().some(a => a.playState === 'running' && a.effect?.getComputedTiming().endTime !== Infinity)); i++) await page.waitForTimeout(100);
}

const guard = fn => new Function('arg', `
  const name = el => el.tagName.toLowerCase() + (el.id ? '#' + el.id : '') + [...el.classList].slice(0, 2).map(c => '.' + c).join('');
  const over = () => [...document.querySelectorAll(':hover')].map(name);
  const on = over();
  if (on.length) return {on};
  const got = (${fn})(arg);
  return got instanceof Promise ? got.then(got => { const on = over(); return on.length ? {on} : {got}; }) : {got};`);

// 画面の中で fn(arg) を読む。rest は、出し直したあとに落ち着くのを待つ関数
export async function read(page, fn, arg, rest = calm) {
  if (touched.has(page)) return page.evaluate(fn, arg);
  const run = guard(fn);
  let on;
  for (let i = 0; i < TRIES; i++) {
    const r = await page.evaluate(run, arg);
    if (!r.on) return r.got;
    on = r.on;
    await page.mouse.move(...AWAY[i % AWAY.length]);
    await page.waitForTimeout(50 * i);
    await rest(page);
  }
  throw new OnTop(`マウスが画面の上に載ったままで、重ねていないときの見え方を測れません（載っている要素: ${on.join(' > ')}）`);
}

// 画面を開く。中身が届いたらすぐマウスを外に出し、それから読み込みの終わりを待つ
export async function visit(page, url, until = 'load') {
  const response = await page.goto(url, {waitUntil: 'commit'});
  await mouseAway(page);
  if (until) await page.waitForLoadState(until);
  else await page.waitForLoadState('load', {timeout: 5000}).catch(() => {});     // 返さない通信があると、読み込みの終わりが来ないことがある
  await calm(page);                 // 始めに載っていた分が消えていく途中を、読まない
  return response;
}

export function pickBrowsers(config, fallback) {
  const wanted = config.browsers ?? fallback;
  const browsers = Object.keys(TYPES).filter(n => Array.isArray(wanted) && wanted.includes(n));
  if (!browsers.length) throw new Error('測るブラウザがありません（対象0件）');
  return browsers;
}

// 測る件に、1件ずつ違う名前を付ける。units は {browser, label, …}
export function named(units) {
  const used = new Map();
  return units.map(u => {
    const base = `${u.browser} ${u.label}`.replace(/\s+/g, ' '), n = (used.get(base) ?? 0) + 1;
    used.set(base, n);
    return {...u, id: n > 1 ? `${base}（${n}つ目）` : base};
  });
}

// 画面を開いて、宣言した操作までを行う（配置・文字スタイル・対比の段が使う）
const STEPS = ['click', 'fill', 'press', 'hover', 'waitFor'];
export function checkSteps(s) {
  for (const st of s.steps ?? []) if (!isMap(st) || STEPS.filter(k => typeof st[k] === 'string' && st[k].trim()).length !== 1) throw new Error(`画面「${s.name}」の steps が読めません: ${JSON.stringify(st)}`);
  if (s.routes !== undefined && !Array.isArray(s.routes)) throw new Error(`画面「${s.name}」の routes は配列で書きます`);
  for (const r of s.routes ?? []) {
    if (!isMap(r) || typeof r.url !== 'string' || !r.url.trim() || Object.keys(r).some(k => !['url', 'status', 'body', 'contentType', 'hang'].includes(k)) || (r.hang !== undefined && typeof r.hang !== 'boolean')
        || (r.status !== undefined && !(Number.isInteger(r.status) && r.status >= 200 && r.status < 600)) || ['body', 'contentType'].some(k => r[k] !== undefined && typeof r[k] !== 'string'))
      throw new Error(`画面「${s.name}」の routes が読めません（url と、status・body・contentType か hang: true）: ${JSON.stringify(r)}`);
    if (r.hang && ['status', 'body', 'contentType'].some(k => r[k] !== undefined)) throw new Error(`画面「${s.name}」の routes の ${r.url} は、hang（返さない）と、返す中身の両方が書かれています`);
  }
}
const isMap = v => v !== null && typeof v === 'object' && !Array.isArray(v);

const routed = new WeakMap();
export async function open(browser, s) {
  const context = await browser.newContext({viewport: s.viewport, reducedMotion: 'reduce'});
  const page = await context.newPage();
  if (isMap(s.storage)) await page.addInitScript(items => {
    for (const [k, v] of Object.entries(items)) if (localStorage.getItem(k) === null) localStorage.setItem(k, typeof v === 'string' ? v : JSON.stringify(v));
  }, s.storage);
  // 開く前に通信を差し替える（読み込み中・失敗した状態を作る。#256）。hang は返さない
  const hits = (s.routes ?? []).map(() => 0);
  for (const [i, r] of (s.routes ?? []).entries()) await page.route(r.url, route => {
    hits[i]++;
    return r.hang ? undefined : route.fulfill({status: r.status ?? 200, contentType: r.contentType ?? 'application/json', body: r.body ?? ''});
  });
  routed.set(page, hits);
  return {context, page};
}

export async function arrive(page, s) {
  const response = await visit(page, s.url, s.routes?.some(r => r.hang) ? null : 'load');
  const code = response && /^https?:/.test(s.url) ? response.status() : null;
  if (code !== null && (s.status !== undefined ? code !== s.status : code >= 400)) return `HTTP ${code} が返りました`;
  for (const st of s.steps ?? []) {
    try {
      const t = {timeout: 5000};
      if (st.click || st.hover) touched.add(page);
      if (st.click) await page.click(st.click, t);
      else if (st.fill) await page.fill(st.fill, String(st.value ?? ''), t);
      else if (st.press) await page.keyboard.press(st.press);
      else if (st.hover) await page.hover(st.hover, t);
      else await page.waitForSelector(st.waitFor, t);
    } catch (e) { return `操作できません: ${JSON.stringify(st)}（${String(e.message).split('\n')[0]}）`; }
  }
  // 1回も当たらない差し替えは、作りたい状態になっていない（ふつうの画面を測って合格に見える）
  const hits = routed.get(page) ?? [], end = Date.now() + 5000;
  while (hits.includes(0) && Date.now() < end) await page.waitForTimeout(50);
  const idle = (s.routes ?? []).filter((_, i) => hits[i] === 0).map(r => r.url);
  if (idle.length) return `routes に書いた通信が、1回も起きていません: ${idle.join('、')}`;
  return null;
}

// plan を全部測り、{results, plan} を返す。measure(browser, unit, rows) が rows に {status} の行を足す
export async function runPlan(config, plan, measure) {
  const jobs = config.jobs ?? 1;
  if (!Number.isInteger(jobs) || jobs < 1) throw new Error(`jobs は 1 以上の整数で書きます: ${jobs}`);
  const results = [], done = new Set();
  for (const u of plan) progress('plan', u.id);
  const bundle = async (name, units) => {
    let browser;
    try {
      browser = await TYPES[name].launch({headless: true, ...(name === 'chromium' && config.chromiumChannel ? {channel: config.chromiumChannel} : {})});
      for (const u of units) {
        const own = [];
        await measure(browser, u, own);
        results.push(...own);
        if (own.some(r => r.status === 'unverified')) continue;      // 測れなかった件は「測った」に入れない
        done.add(u.id);
        progress(own.some(r => r.status === 'failed') ? 'failed' : 'done', u.id);
      }
    } catch (e) {
      results.push({browser: name, status: 'unverified', why: String(e)});
    } finally { if (browser) await browser.close().catch(() => {}); }
  };
  for (const name of new Set(plan.map(u => u.browser))) {
    const units = plan.filter(u => u.browser === name), n = Math.min(jobs, units.length);
    await Promise.all(Array.from({length: n}, (_, k) => bundle(name, units.filter((_, i) => i % n === k))));
  }
  const left = plan.filter(u => !done.has(u.id)).map(u => u.id);
  if (left.length) results.push({status: 'unverified', why: `${plan.length} 件のうち ${left.length} 件を測っていません`, left});
  return {results, plan: {total: plan.length, measured: done.size, left}};
}

// **違反が最初。**測れなかった件が混ざっても、見つけた違反を「確かめられなかった（2）」に紛れさせない
export const exitCode = results => !results.length ? 2 : results.some(r => r.status === 'failed') ? 1 : results.some(r => r.status !== 'checked') ? 2 : 0;
