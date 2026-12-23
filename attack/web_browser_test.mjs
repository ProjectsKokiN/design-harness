import test from 'node:test';
import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { check } from '../engine/web_browser_check.mjs';

test('両ブラウザでスクロールと描画を確認し、破壊すると落ちる',async()=>{
  let broken=null;
  const server=createServer((req,res)=>{
    res.setHeader('content-type','text/html');
    res.end(`<html><body><div id="scroll" style="height:150px;overflow:${broken==='scroll'?'hidden':'auto'}"><div style="height:2000px">content</div></div><svg id="vector" width="32" height="32"><path d="M0 16H32" stroke="black" stroke-width="1" ${broken==='vector'?'visibility="hidden"':''}/></svg></body></html>`);
  });
  await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
  try{
    const config={chromiumChannel:process.env.HARNESS_TEST_CHROME_CHANNEL,pages:[{url:`http://127.0.0.1:${server.address().port}`,scroll:['#scroll'],vectors:['#vector']}]};
    const good=await check(config);
    assert.ok(!good.results.some(r=>r.status!=='checked'),JSON.stringify(good));
    assert.equal(good.results.length,4);
    for(const failure of ['scroll','vector']) {
      broken=failure;
      const bad=await check(config);
      assert.ok(bad.results.filter(r=>r.status==='failed').length===2,JSON.stringify(bad));
      if(failure==='vector')assert.equal(bad.results.filter(r=>r.kind==='scroll'&&r.status==='checked').length,2);
      assert.ok(bad.limits.some(s=>s.includes('実機')));
    }
  }finally{await new Promise(resolve=>server.close(resolve));}
});

test('404と復旧の案内を、番号・最初のHTML・JavaScriptの有効と無効で確かめる（#217）',{timeout:120000},async()=>{
  const guide='<h1>ページが見つかりません</h1><a href="/">最初の画面へ</a>';
  const late="<div id=r></div><script>document.getElementById('r').innerHTML='<h1>ページが見つかりません</h1><a>最初の画面へ</a>'</script>";
  const pages={
    '/good':[404,guide],'/soft':[200,guide],'/empty':[404,late],
    '/hidden':[404,`<div style="display:none">${guide}</div>`+late],
    '/noscript':[404,`<noscript>${guide}</noscript>`+late],
    '/wipe':[404,guide+'<script>document.body.innerHTML=""</script>'],
    '/top':[200,'<h1>最初の画面</h1>'],'/broken-top':[404,'<h1>最初の画面</h1>'],
    '/app':[200,"<div id=r></div><script>document.getElementById('r').textContent='最初の画面'</script>"],
  };
  const server=createServer((req,res)=>{const [code,body]=pages[req.url]??[404,''];res.statusCode=code;res.setHeader('content-type','text/html; charset=utf-8');res.end(`<!doctype html><title>題名</title><body>${body}</body>`);});
  await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
  const base=`http://127.0.0.1:${server.address().port}`,chromiumChannel=process.env.HARNESS_TEST_CHROME_CHANNEL;
  const nf=path=>({url:base+path,status:404,text:['ページが見つかりません','最初の画面へ']});
  const top=path=>({url:base+path,status:200,text:['最初の画面'],notText:['見つかりません']});
  try{
    const list=[nf('/good'),nf('/noscript'),top('/top'),{...top('/app'),scriptOnly:'ログインの後にだけ使う画面'},
      nf('/soft'),nf('/empty'),nf('/hidden'),nf('/wipe'),top('/broken-top'),top('/app'),{...top('/soft'),text:['最初の画面へ']}];
    const report=await check({chromiumChannel,responses:list});
    assert.equal(report.results.length,list.length*4,JSON.stringify(report.results));
    // [JavaScript 有効のときの理由, 無効のときの理由]。null は合格
    const want=[[null,null],[null,null],[null,null],[null,null],[/宣言は 404/,/宣言は 404/],[null,/本文に、読める文字がありません/],
      [null,/読める文字がありません/],[/本文に読める文字がありません/,null],[/宣言は 200/,/宣言は 200/],[null,/本文に、読める文字がありません/],[/出てはいけない/,/出てはいけない/]];
    for(const browser of ['chromium','webkit']) {
      const rows=report.results.filter(r=>r.browser===browser);
      want.forEach((pair,i)=>pair.forEach((reason,k)=>{
        const row=rows[i*2+k];
        assert.equal(row.mode,k?'JavaScript無効':'JavaScript有効');
        if(reason===null) assert.equal(row.status,'checked',JSON.stringify(row));
        else {assert.equal(row.status,'failed',JSON.stringify(row));assert.match(row.why,reason);}
      }));
    }
    assert.ok(!report.limits.some(s=>s.includes('responses')));
    for(const [bad,why] of [[[],/対象0件/],[[{url:base,text:['a']}],/status/],[[{url:base,status:404,text:[]}],/text/],[[{url:base,status:404,text:[' ']}],/text/],
      [[{...nf('/good'),notText:'x'}],/notText/],[[{...nf('/good'),scriptOnly:' '}],/scriptOnly/]])
      await assert.rejects(check({chromiumChannel,responses:bad}),why);
    await assert.rejects(check({chromiumChannel}),/対象0件/);
    const page=await check({chromiumChannel,pages:[{url:base+'/good',scroll:['h1'],vectors:['h1']}]});
    assert.ok(page.results.length===2&&page.results.every(r=>r.status==='failed'&&r.why.includes('HTTP 404')),JSON.stringify(page.results));
    assert.ok(page.limits.some(s=>s.includes('responses')));
  }finally{server.closeAllConnections();await new Promise(resolve=>server.close(resolve));}
});
