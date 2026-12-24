// Linux の Chromium は、開いた画面の左上（0, 0）に始めからマウスが載っているとして :hover を当てる（Mac では載らない）。
// Mac でも同じ形で確かめられるよう、画面を開くたびに左上へマウスを載せる。stuck は、外へ動かしても載ったままの画面
import { chromium } from 'playwright';

export async function atCorner(run, {stuck = false} = {}) {
  const launch = chromium.launch;
  const put = page => {
    const go = page.goto, move = page.mouse.move;
    page.goto = async function (...a) { const r = await go.apply(this, a); await move.call(page.mouse, 0, 0); return r; };
    if (stuck) page.mouse.move = async () => {};
  };
  chromium.launch = async function (...a) {
    const browser = await launch.apply(this, a), context = browser.newContext, single = browser.newPage;
    browser.newContext = async function (...a) { const made = await context.apply(this, a); made.on('page', put); return made; };
    browser.newPage = async function (...a) { const page = await single.apply(this, a); put(page); return page; };
    return browser;
  };
  try { return await run(); } finally { chromium.launch = launch; }
}
