// WebKitとChromiumで実際のスクロールとSVG描画を試す（#168）。
// #217: `responses` に、URL ごとの HTTP の番号と、読めなければならない文字を書く。同じ URL を、JavaScript を
// 有効にしたブラウザと無効にしたブラウザの両方で開き、番号・最初の HTML・見えている文字を確かめる
import { realpathSync } from 'node:fs';
import { readFile } from 'node:fs/promises';
import { pathToFileURL } from 'node:url';
import { chromium, webkit } from 'playwright';
import { exitCode, LINUX, mouseAway, OnTop, read, visit } from './web_run.mjs';
import { INIT } from './web_render_check.mjs';
import { tell } from './web_findings.mjs';

// 見えている文字だけを集める。集めた文字が本当に読める所にあるか（透明・画面の外・幕の下・枠の中で切れている）は、
// 描画の点検と同じ測り方（INIT の S.unread）で見る。**描画の点検は JavaScript を有効にして測るので、
// 無効のときの見え方はここでしか見られない**
const squeeze=s=>s.replace(/\s+/g,'');

function validateResponses(list) {
  if(!Array.isArray(list)||!list.length) throw new Error('responsesが空です（対象0件）');
  for(const r of list) {
    if(!r||!r.url||!Number.isInteger(r.status)) throw new Error(`responsesにはurlとstatus（番号）が要ります: ${JSON.stringify(r)}`);
    if(!Array.isArray(r.text)||!r.text.length||r.text.some(t=>typeof t!=='string'||!squeeze(t)))
      throw new Error(`responsesには、読めなければならない文字（text）が1つ以上要ります: ${r.url}`);
    if(r.notText!==undefined&&(!Array.isArray(r.notText)||r.notText.some(t=>typeof t!=='string'||!squeeze(t))))
      throw new Error(`notTextは文字の一覧で書きます: ${r.url}`);
    if(r.scriptOnly!==undefined&&(typeof r.scriptOnly!=='string'||!r.scriptOnly.trim()))
      throw new Error(`scriptOnlyには、JavaScriptが無効だと読めなくてよい理由を書きます: ${r.url}`);
  }
}

// 宣言した文字のそれぞれが、読める所にあるか。同じ文字が何か所かにあれば、1か所で読めればよい
function readable({texts,script}) {
  const S=window.__hr,flat=s=>s.replace(/\s+/g,'').toLowerCase();
  let all='';const at=[];
  const walker=document.createTreeWalker(document.body,NodeFilter.SHOW_TEXT);
  for(let n=walker.nextNode();n;n=walker.nextNode()) {
    const el=n.parentElement;
    if(el.closest('script,style,template')||(script&&el.closest('noscript'))||!S.rendered(el)) continue;
    for(let i=0;i<n.data.length;i++) {const c=n.data[i];if(!/\s/.test(c)&&c.toLowerCase().length===1) {all+=c.toLowerCase();at.push([n,i]);}}
  }
  const out=[];
  for(const text of texts) {
    const word=flat(text);let why=null,ok=false;
    for(let i=all.indexOf(word);i>=0&&!ok;i=all.indexOf(word,i+1)) {
      // 続いた字の範囲を、字の節ごとに分けて測る
      const parts=[];
      for(const [n,k] of at.slice(i,i+word.length)) {const last=parts.at(-1);if(last&&last[0]===n) last[2]=k+1;else parts.push([n,k,k+1]);}
      const lines=()=>parts.flatMap(([n,a,b])=>{
        const range=document.createRange();range.setStart(n,a);range.setEnd(n,b);
        const rects=[...range.getClientRects()],real=rects.filter(q=>q.width>0);
        return (real.length?real:[rects[0]??new DOMRect()]).map(q=>[n.parentElement,q,n]);
      });
      // 動きの始めの位置のまま画面の外にある物は、スクロールで届いても「読める」としない
      let moved=null;
      for(const [n,q] of lines()) if(q.bottom<=0||q.top>=innerHeight||q.right<=0||q.left>=innerWidth)
        for(let p=n;p&&!moved;p=p.parentElement) {
          const cs=getComputedStyle(p);
          if((cs.transform!=='none'&&!new DOMMatrixReadOnly(cs.transform).isIdentity)||(cs.translate&&cs.translate!=='none')) moved=`${S.desc(p)} の transform で画面の外にあります`;
        }
      const bad=moved?{why:moved,sure:true}:S.unread(document.body,lines,'scroll',()=>false);
      if(!bad) ok=true;else why??=bad;
    }
    if(!ok) out.push({text,...(why??{why:'文字の位置を測れません',sure:false})});
  }
  return out;
}

// マウスを外へ出せなかったときは、違反ではなく「確かめられなかった」
const failure=e=>e instanceof OnTop?{status:'unverified',why:e.message}:{status:'failed',why:String(e)};

// 絵の見え方に効くスタイル。撮る前（マウスは外）と、撮った後で比べる。**撮ること自体でマウスが載り直すことがあるので、
// 載ったかどうかではなく、絵が変わったかどうかで決める**
function looks(n) {
  const list=[...n.querySelectorAll('*')];
  for(let p=n;p;p=p.parentElement) list.push(p);
  return JSON.stringify([n.getBoundingClientRect(),list.map(el=>{const cs=getComputedStyle(el);return [...cs].map(k=>cs.getPropertyValue(k)).join();})]);
}

// 1つの URL を、JavaScript の有効・無効のどちらかで開いて確かめる
async function respond(browser,name,entry,script,viewport) {
  const context=await browser.newContext({viewport,javaScriptEnabled:script});
  const mode=script?'JavaScript有効':'JavaScript無効',row={browser:name,url:entry.url,kind:'response',mode};
  try {
    const page=await context.newPage();
    const response=await visit(page,entry.url,script?'networkidle':'load');
    const why=[],unsure=[],code=response?response.status():null;
    if(code!==entry.status) why.push(`HTTP ${code} が返りました（宣言は ${entry.status}）`);
    const visible=squeeze(await read(page,()=>document.body.innerText));
    // 無効のときの DOM は、サーバーが返した最初の HTML そのもの（書き換えるスクリプトが動かないため）
    const markup=script?null:squeeze(await page.evaluate(()=>{const c=document.body.cloneNode(true);c.querySelectorAll('script,style,template').forEach(x=>x.remove());return c.textContent;}));
    if(script||!entry.scriptOnly) {
      if(!visible) why.push(script?'本文に読める文字がありません':'最初のHTMLの本文に、読める文字がありません');
      else for(const t of entry.text) if(!visible.includes(squeeze(t)))
        why.push(markup!==null&&markup.includes(squeeze(t))?`「${t}」は最初のHTMLにありますが、見えていません`:`「${t}」が読めません`);
      const found=entry.text.filter(t=>visible.includes(squeeze(t)));
      if(found.length) {
        // 動きで現れる案内は、終わるのを待ってから測る（CSS の動きは、JavaScript が無効でも動く）
        const moving=()=>page.evaluate(()=>document.getAnimations().some(a=>a.playState==='running'&&a.effect?.getComputedTiming().endTime!==Infinity));
        for(let i=0;i<50&&await moving();i++) await page.waitForTimeout(100);
        await page.evaluate(INIT);
        let bad=await read(page,readable,{texts:found,script});
        for(let i=0;script&&bad.length&&i<8;i++) {await page.waitForTimeout(250);bad=await read(page,readable,{texts:found,script});}
        for(const b of bad) (b.sure?why:unsure).push(`「${b.text}」${b.sure?'が読めません':'が読めるかを確かめられません'}: ${b.why}`);
      }
    }
    for(const t of entry.notText??[]) if(visible.includes(squeeze(t))) why.push(`出てはいけない「${t}」が出ています`);
    const moved=response&&response.url().split('#')[0]!==new URL(entry.url).href.split('#')[0]?{movedTo:response.url()}:{};
    if(!why.length&&unsure.length) return {...row,...moved,status:'unverified',why:unsure.join(' / ')};
    return why.length?{...row,...moved,status:'failed',why:why.join(' / ')}:{...row,...moved,status:'checked',http:code,...(!script&&entry.scriptOnly?{note:`文字は見ていません（${entry.scriptOnly}）`}:{})};
  } catch(e) {return {...row,...failure(e)};}
  finally {await context.close();}
}

// 通信が止まってから描く画面がある（通信の少しの切れ目で「読み終えた」と出る）。対象がちょうど1件になるまで待ち、ならなければ不合格
const APPEAR_MS=5000;
async function one(page,node,what,selector) {
  let n=await node.count();
  for(let i=0;i<APPEAR_MS/100&&n!==1;i++) {await page.waitForTimeout(100);n=await node.count();}
  if(n!==1) throw new Error(`${what}が1件ではありません（${APPEAR_MS/1000} 秒待って ${n} 件）: ${selector}`);
}

export async function check(config) {
  const results=[];
  const pages=config.pages??[];
  if(config.responses!==undefined) validateResponses(config.responses);
  if(!Array.isArray(pages)||(!pages.length&&config.responses===undefined)) throw new Error('pagesがありません（対象0件）');
  for(const [name,type] of [['chromium',chromium],['webkit',webkit]]) {
    let browser;
    try {
      browser=await type.launch({headless:true,...(name==='chromium'&&config.chromiumChannel?{channel:config.chromiumChannel}:{})});
      for(const entry of config.responses??[]) for(const script of [true,false])
        results.push(await respond(browser,name,entry,script,config.viewport??{width:1280,height:900}));
      for(const entry of pages) {
        const page=await browser.newPage({viewport:config.viewport??{width:1280,height:900}});
        try {
          const response=await visit(page,entry.url,'networkidle');
          if(response&&response.status()>=400) throw new Error(`HTTP ${response.status()} が返りました（この画面は測れません）`);
          if(!Array.isArray(entry.scroll)||!entry.scroll.length||!Array.isArray(entry.vectors)||!entry.vectors.length)
            throw new Error('scrollとvectorsの対象が必要です（宣言が空なら未検証）');
          for(const selector of entry.scroll) {
            const node=page.locator(selector);
            await one(page,node,'スクロール対象',selector);
            await node.hover();
            const size=()=>node.evaluate(n=>({y:n.scrollTop,overflow:n.scrollHeight>n.clientHeight}));
            let before=await size();
            for(let i=0;i<APPEAR_MS/100&&!before.overflow;i++) {await page.waitForTimeout(100);before=await size();}
            if(!before.overflow) throw new Error(`スクロールする中身がありません: ${selector}`);
            await page.mouse.wheel(0,400);
            await page.waitForFunction(({selector,y})=>document.querySelector(selector).scrollTop!==y,{selector,y:before.y},{timeout:3000});
            results.push({browser:name,channel:name==='chromium'?(config.chromiumChannel??'bundled'): 'bundled',url:entry.url,selector,kind:'scroll',status:'checked'});
          }
          for(const selector of entry.vectors) {
            const node=page.locator(selector);
            await one(page,node,'VECTOR対象',selector);
            await node.scrollIntoViewIfNeeded();
            const box=await node.boundingBox();
            if(!box||box.width<=0||box.height<=0) throw new Error(`VECTORの領域がありません: ${selector}`);
            const drawn=await node.elementHandle();
            let before,changed=true;
            for(let i=0;i<5&&changed;i++) {
              await mouseAway(page);
              const still=await read(page,looks,drawn);
              before=await page.screenshot({clip:box,animations:'disabled'});
              changed=await page.evaluate(()=>!!document.querySelector(':hover'))&&still!==await page.evaluate(looks,drawn);
            }
            if(changed) throw new OnTop(`マウスが画面の上に載り直して、重ねていないときの絵を撮れません: ${selector}`);
            const original=await node.evaluate(n=>({value:n.style.getPropertyValue('visibility'),priority:n.style.getPropertyPriority('visibility')}));
            let after;
            try {
              await node.evaluate(n=>n.style.setProperty('visibility','hidden','important'));
              after=await page.screenshot({clip:box,animations:'disabled'});
            } finally {
              await node.evaluate((n,o)=>{if(o.value)n.style.setProperty('visibility',o.value,o.priority);else n.style.removeProperty('visibility');},original);
            }
            const pixels=await page.evaluate(async({a,b})=>{
              const load=s=>new Promise((resolve,reject)=>{const im=new Image();im.onload=()=>resolve(im);im.onerror=reject;im.src='data:image/png;base64,'+s;});
              const [x,y]=await Promise.all([load(a),load(b)]);
              const c=document.createElement('canvas');c.width=x.width;c.height=x.height;
              const ctx=c.getContext('2d');ctx.drawImage(x,0,0);const d=ctx.getImageData(0,0,c.width,c.height).data;
              ctx.clearRect(0,0,c.width,c.height);ctx.drawImage(y,0,0);const e=ctx.getImageData(0,0,c.width,c.height).data;
              let changed=0;for(let i=0;i<d.length;i+=4)if(d[i]!==e[i]||d[i+1]!==e[i+1]||d[i+2]!==e[i+2]||d[i+3]!==e[i+3])changed++;
              return changed;
            },{a:before.toString('base64'),b:after.toString('base64')});
            if(!pixels) throw new Error(`VECTORを隠しても画素が変わりません（描画を確認できません）: ${selector}`);
            results.push({browser:name,url:entry.url,selector,kind:'vector',status:'checked',changedPixels:pixels});
          }
        } catch(e) {
          results.push({browser:name,url:entry.url,...failure(e)});
        } finally {await page.close();}
      }
    } catch(e) {
      results.push({browser:name,status:'unverified',why:String(e)});
    } finally {if(browser)await browser.close();}
  }
  return {results,limits:[LINUX,'Safariの操作バー・iOS実機・ネイティブSafariは未検証です','指定した画面・スクロール対象・VECTOR以外は未検証です',...(config.responses?['案内の文字と背景の色の差（白い背景の白い字など）は見ていません']:['HTTPの番号とJavaScript無効のときの案内は見ていません（responsesの宣言がありません）'])]};
}

if(process.argv[1]&&import.meta.url===pathToFileURL(realpathSync(process.argv[1])).href) {
  try {
    const result=await check(JSON.parse(await readFile(process.argv[2],'utf8')));
    process.stdout.write(JSON.stringify(result,null,2)+'\n');
    tell(result.results);
    process.exitCode=exitCode(result.results);
  } catch(e) {process.stderr.write(String(e)+'\n');process.exitCode=2;}
}
