// Linux の Chromium は、開いた画面の左上（0, 0）に始めからマウスが載っているとして :hover を当てる（Mac では載らない）。
// Mac でも同じ形で確かめられるよう、画面を開くたびに左上へマウスを載せる。
// - hold: 画面が描かれるまで左上に載せたままにする時間（載っていた状態から始めて、消えていく途中を読まないかを見る）
// - again: 外へ動かしても、少しあとに左上へ載り直す回数（2026-12-25 に、外へ1回動かすだけでは GitHub の Linux で足りなかった）
//   after はそれまでの時間。0 なら、外へ動かした呼び出しが戻る前に載り直す（開いてすぐ読む検査のため）
// - shot: 絵を撮る直前に、左上へ載り直す回数
// - stuck: 外へ動かしても載ったまま。開いた直後に1回動かすだけでは、遅い機械で「載った」にならないことがある
//   （2026-12-25 に GitHub の Mac で落ちた。画面がまだ描かれていない）。**載ったのを確かめてから**、検査に画面を渡す
// - log を渡すと、この見本が動かした回数を書く（見本が何もしていないのに通るのを防ぐ）
import { chromium } from 'playwright';

export async function atCorner(run, {stuck = false, hold = 0, again = 0, shot = 0, after = 150, log = {}} = {}) {
  const launch = chromium.launch;
  log.back = 0;
  const done = new WeakSet();              // newPage は中で newContext も呼ぶので、同じ画面に2度は掛けない
  const put = page => {
    if (done.has(page)) return;
    done.add(page);
    const go = page.goto, move = page.mouse.move, corner = () => move.call(page.mouse, 0, 0);
    let left = again, shots = shot;
    const snap = page.screenshot, loaded = page.waitForLoadState;
    if (stuck) page.waitForLoadState = async function (...a) {
      await loaded.apply(this, a);
      const end = Date.now() + 20000;
      for (let i = 0; !await page.evaluate(() => !!document.querySelector(':hover')); i++) {
        if (Date.now() > end) throw new Error('見本が、マウスを画面の左上に載せられません');
        await move.call(page.mouse, i % 2, 0);       // 同じ位置だと、動いたことにならない
        await new Promise(done => setTimeout(done, 20));
      }
    };
    page.screenshot = async function (...a) { if (shots > 0) { shots--; await corner(); log.back++; } return snap.apply(this, a); };
    page.goto = async function (...a) { const r = await go.apply(this, a); await corner(); if (hold) { await new Promise(done => setTimeout(done, hold)); await corner(); } return r; };
    page.mouse.move = async (...a) => {
      if (stuck) return corner();
      await move.apply(page.mouse, a);
      if (left > 0 && (a[0] < 0 || a[1] < 0 || a[0] > 9999)) {
        left--;
        const back = () => corner().then(() => { log.back++; }, () => {});
        if (after) setTimeout(back, after); else await back();
      }
    };
  };
  chromium.launch = async function (...a) {
    const browser = await launch.apply(this, a), context = browser.newContext, single = browser.newPage;
    browser.newContext = async function (...a) { const made = await context.apply(this, a); made.on('page', put); return made; };
    browser.newPage = async function (...a) { const page = await single.apply(this, a); put(page); return page; };
    return browser;
  };
  try { return await run(); } finally { chromium.launch = launch; }
}

// 素のままと、左上から始まる形を全部回す。どの形で落ちたかが分かるよう、名前を付けて返す
export const CORNERS = {'素のまま': null, '左上に載って始まる': {}, '描かれるまで左上に載っている': {hold: 200}, '外へ出しても1回載り直す': {again: 1}, '外へ出しても2回載り直す': {again: 2}};
export async function everyCorner(run, look, more = {}) {
  const bad = [];
  for (const [name, how] of Object.entries(CORNERS)) {
    const log = {};
    try {
      look(how ? await atCorner(run, {...how, ...more, log}) : await run());
      if (how?.again && !log.back) throw new Error('見本が、マウスを左上へ戻していません');
    } catch (e) { bad.push(`【${name}】 ${e.message}`); }
  }
  if (bad.length) throw new Error(`${bad.length} 通りで落ちました\n${bad.join('\n')}`);
}
