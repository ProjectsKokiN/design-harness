// WebKitとChromiumで実際のスクロールとSVG描画を試す（#168）。
// #217: `responses` に、URL ごとの HTTP の番号と、読めなければならない文字を書く。同じ URL を、JavaScript を
// 有効にしたブラウザと無効にしたブラウザの両方で開き、番号・最初の HTML・見えている文字を確かめる
import { readFile } from 'node:fs/promises';
import { pathToFileURL } from 'node:url';
import { chromium, webkit } from 'playwright';

// 見えている文字だけを集める。白い字・枠の外までは見ない（それは描画の点検の仕事）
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

// 1つの URL を、JavaScript の有効・無効のどちらかで開いて確かめる
async function respond(browser,name,entry,script,viewport) {
  const context=await browser.newContext({viewport,javaScriptEnabled:script});
  const mode=script?'JavaScript有効':'JavaScript無効',row={browser:name,url:entry.url,kind:'response',mode};
  try {
    const page=await context.newPage();
    const response=await page.goto(entry.url,{waitUntil:script?'networkidle':'load'});
    const why=[],code=response?response.status():null;
    if(code!==entry.status) why.push(`HTTP ${code} が返りました（宣言は ${entry.status}）`);
    const body=page.locator('body'),visible=squeeze(await body.innerText());
    // 無効のときの DOM は、サーバーが返した最初の HTML そのもの（書き換えるスクリプトが動かないため）
    const markup=script?null:squeeze(await body.evaluate(n=>{const c=n.cloneNode(true);c.querySelectorAll('script,style,template').forEach(x=>x.remove());return c.textContent;}));
    if(script||!entry.scriptOnly) {
      if(!visible) why.push(script?'本文に読める文字がありません':'最初のHTMLの本文に、読める文字がありません');
      else for(const t of entry.text) if(!visible.includes(squeeze(t)))
        why.push(markup!==null&&markup.includes(squeeze(t))?`「${t}」は最初のHTMLにありますが、見えていません`:`「${t}」が読めません`);
    }
    for(const t of entry.notText??[]) if(visible.includes(squeeze(t))) why.push(`出てはいけない「${t}」が出ています`);
    const moved=response&&response.url().split('#')[0]!==new URL(entry.url).href.split('#')[0]?{movedTo:response.url()}:{};
    return why.length?{...row,...moved,status:'failed',why:why.join(' / ')}:{...row,...moved,status:'checked',http:code,...(!script&&entry.scriptOnly?{note:`文字は見ていません（${entry.scriptOnly}）`}:{})};
  } catch(e) {return {...row,status:'failed',why:String(e)};}
  finally {await context.close();}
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
          const response=await page.goto(entry.url,{waitUntil:'networkidle'});
          if(response&&response.status()>=400) throw new Error(`HTTP ${response.status()} が返りました（この画面は測れません）`);
          if(!Array.isArray(entry.scroll)||!entry.scroll.length||!Array.isArray(entry.vectors)||!entry.vectors.length)
            throw new Error('scrollとvectorsの対象が必要です（宣言が空なら未検証）');
          for(const selector of entry.scroll) {
            const node=page.locator(selector);
            if(await node.count()!==1) throw new Error(`スクロール対象が1件ではありません: ${selector}`);
            await node.hover();
            const before=await node.evaluate(n=>({y:n.scrollTop,overflow:n.scrollHeight>n.clientHeight}));
            if(!before.overflow) throw new Error(`スクロールする中身がありません: ${selector}`);
            await page.mouse.wheel(0,400);
            await page.waitForFunction(({selector,y})=>document.querySelector(selector).scrollTop!==y,{selector,y:before.y},{timeout:3000});
            results.push({browser:name,channel:name==='chromium'?(config.chromiumChannel??'bundled'): 'bundled',url:entry.url,selector,kind:'scroll',status:'checked'});
          }
          for(const selector of entry.vectors) {
            const node=page.locator(selector);
            if(await node.count()!==1) throw new Error(`VECTOR対象が1件ではありません: ${selector}`);
            await node.scrollIntoViewIfNeeded();
            const box=await node.boundingBox();
            if(!box||box.width<=0||box.height<=0) throw new Error(`VECTORの領域がありません: ${selector}`);
            const before=await page.screenshot({clip:box,animations:'disabled'});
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
          results.push({browser:name,url:entry.url,status:'failed',why:String(e)});
        } finally {await page.close();}
      }
    } catch(e) {
      results.push({browser:name,status:'unverified',why:String(e)});
    } finally {if(browser)await browser.close();}
  }
  return {results,limits:['Safariの操作バー・iOS実機・ネイティブSafariは未検証です','指定した画面・スクロール対象・VECTOR以外は未検証です',...(config.responses?[]:['HTTPの番号とJavaScript無効のときの案内は見ていません（responsesの宣言がありません）'])]};
}

if(process.argv[1]&&import.meta.url===pathToFileURL(process.argv[1]).href) {
  try {
    const result=await check(JSON.parse(await readFile(process.argv[2],'utf8')));
    process.stdout.write(JSON.stringify(result,null,2)+'\n');
    process.exitCode=result.results.some(r=>r.status==='unverified')?2:result.results.some(r=>r.status==='failed')?1:0;
  } catch(e) {process.stderr.write(String(e)+'\n');process.exitCode=2;}
}
