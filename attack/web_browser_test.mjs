import test from 'node:test';
import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { check } from '../engine/web_browser_check.mjs';
import { atCorner, everyCorner } from './mouse_corner.mjs';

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

test('対象が遅れて出ても待ってから見て、いつまでも1件にならなければ件数つきで落ちる',{timeout:240000},async()=>{
  const late=(ms,body)=>`<p>読み込み中</p><script>setTimeout(()=>{document.body.insertAdjacentHTML('beforeend',${JSON.stringify(body)})},${ms})</script>`;
  const box=(id='scroll',inner='<div style="height:2000px">中身</div>')=>`<div id="${id}" style="height:150px;overflow:auto">${inner}</div>`,svg='<svg id="vector" width="32" height="32"><path d="M0 16H32" stroke="black" stroke-width="4"/></svg>';
  const pages={
    '/late':late(1500,box()+svg),
    // 枠は先に出て、スクロールする中身が後から入る
    '/empty':box('scroll','')+svg+`<script>setTimeout(()=>{document.querySelector('#scroll').innerHTML='<div style="height:2000px">中身</div>'},1500)</script>`,
    '/none':'<p>何も出ない</p>','/two':box()+box()+svg+svg,
  };
  const server=createServer((req,res)=>{res.setHeader('content-type','text/html; charset=utf-8');res.end(`<!doctype html><html><body>${pages[req.url]??''}</body></html>`);});
  await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
  try{
    const run=async path=>(await check({chromiumChannel:process.env.HARNESS_TEST_CHROME_CHANNEL,pages:[{url:`http://127.0.0.1:${server.address().port}${path}`,scroll:['#scroll'],vectors:['#vector']}]})).results;
    for(const path of ['/late','/empty']) {
      const rows=await run(path);
      assert.deepEqual(rows.map(r=>r.status),Array(4).fill('checked'),`${path} ${JSON.stringify(rows)}`);
    }
    for(const [path,n] of [['/none',0],['/two',2]]) {
      const rows=await run(path);
      assert.deepEqual(rows.map(r=>r.status),['failed','failed'],JSON.stringify(rows));
      assert.ok(rows.every(r=>JSON.stringify(r).includes(`5 秒待って ${n} 件`)),JSON.stringify(rows));
    }
  }finally{server.closeAllConnections();await new Promise(resolve=>server.close(resolve));}
});

test('404と復旧の案内を、番号・最初のHTML・JavaScriptの有効と無効で確かめる（#217）',{timeout:360000},async()=>{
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

test('JavaScript が無効のとき、案内が透明・画面の外・幕の下・枠の中で切れていれば読めないとする（#217 の監査）',{timeout:540000},async()=>{
  const guide='<h1>ページが見つかりません</h1><a href="/">最初の<b>画面</b>へ</a>',fix=js=>`<script>{const d=document.querySelector('div');${js}}</script>`;
  // [中身, 無効のときの理由（null は合格）]。どれも、有効なら読める
  const pages={
    '/ok':[`<div>${guide}</div>`,null],
    '/low':[`<div style="padding-top:1500px">${guide}</div>`,null],
    '/css-motion':[`<style>@keyframes i{from{opacity:0;transform:translateY(40px)}}div{animation:i .4s both}</style><div>${guide}</div>`,null],
    '/twice':[`<div style="opacity:0">${guide}</div>${guide}`,null],
    '/upper':['<div style="text-transform:uppercase">page not found</div>',null,['PAGE NOT FOUND']],
    '/style':[`<div style="opacity:0">${guide}</div>${fix('d.style.opacity=1')}`,/不透明度/],
    '/class':[`<style>.r{opacity:0}.on{opacity:1}</style><div class=r>${guide}</div>${fix("d.classList.add('on')")}`,/不透明度/],
    '/late':[`<div style="opacity:0;transition:opacity .5s">${guide}</div>${fix('setTimeout(()=>{d.style.opacity=1},700)')}`,/不透明度/],
    '/off':[`<div style="transform:translateY(200vh)">${guide}</div>${fix("d.style.transform='none'")}`,/画面の外/],
    '/left':[`<div style="position:absolute;left:-9999px">${guide}</div>${fix("d.style.left=0")}`,/画面の左/],
    '/h0':[`<div style="height:0;overflow:hidden">${guide}</div>${fix("d.style.height='auto'")}`,/見える範囲の下|読める文字がありません/],
    '/veil':[`<div style="position:fixed;inset:0;background:#fff">読み込み中</div>${guide}${fix('d.remove()')}`,/の下になっています/],
    '/clear':[`<div style="color:transparent">${guide}</div>${fix("d.style.color='#000'")}`,/字の色が透明/],
  };
  const server=createServer((req,res)=>{res.statusCode=404;res.setHeader('content-type','text/html; charset=utf-8');res.end(`<!doctype html><title>題名</title><body>${pages[req.url]?.[0]??''}</body>`);});
  await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
  const base=`http://127.0.0.1:${server.address().port}`,text=['ページが見つかりません','最初の画面へ'],mask='-webkit-mask-image:linear-gradient(#000,transparent);mask-image:linear-gradient(#000,transparent)';
  pages['/mask']=[`<div style="${mask}">${guide}</div>`,'unsure'];
  try{
    const paths=Object.keys(pages),report=await check({chromiumChannel:process.env.HARNESS_TEST_CHROME_CHANNEL,responses:paths.map(p=>({url:base+p,status:404,text:pages[p][2]??text}))});
    for(const browser of ['chromium','webkit']) for(const path of paths) {
      const [on,off]=report.results.filter(r=>r.browser===browser&&r.url===base+path),want=pages[path][1];
      if(want==='unsure') {for(const row of [on,off]) assert.ok(row.status==='unverified'&&row.why.includes('mask'),JSON.stringify(row));continue;}
      assert.equal(on.status,'checked',JSON.stringify(on));
      if(want===null) assert.equal(off.status,'checked',JSON.stringify(off));
      else {assert.equal(off.status,'failed',JSON.stringify(off));assert.match(off.why,want);}
    }
  }finally{server.closeAllConnections();await new Promise(resolve=>server.close(resolve));}
});

test('マウスが左上に載って始まっても、あとから載り直しても、重ねていないときの字と絵を見る（GitHub の Linux で見つかった件）',{timeout:720000},async()=>{
  // html だけに当たる形（body の余白の上）と、body にも当たる形
  const pages={
    '/html':'<!doctype html><style>html{height:100%}html:hover .x{display:none}</style><body><h1 class="x">最初の画面</h1></body>',
    '/body':'<!doctype html><style>body{margin:0}body:hover .x{display:none}</style><body><h1 class="x" style="margin:0">最初の画面</h1></body>',
    '/fade':'<!doctype html><style>.x{transition:opacity .3s}html:hover .x{opacity:0}</style><body><h1 class="x">最初の画面</h1></body>',
    '/only':'<!doctype html><style>.x{opacity:0}html:hover .x{opacity:1}</style><body><h1 class="x">最初の画面</h1></body>',
    '/svg':'<!doctype html><style>svg{visibility:hidden}html:hover svg{visibility:visible}</style><body><div id="s" style="margin-top:80px;height:50px;width:90px;overflow:auto"><p style="height:900px">字</p></div><svg id="v" width="32" height="32"><path d="M0 16H32" stroke="black"/></svg></body>',
  };
  const server=createServer((req,res)=>{res.setHeader('content-type','text/html; charset=utf-8');res.end(pages[req.url]);});
  await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
  const base=`http://127.0.0.1:${server.address().port}`,chromiumChannel=process.env.HARNESS_TEST_CHROME_CHANNEL;
  const conf=paths=>({chromiumChannel,responses:paths.map(p=>({url:base+p,status:200,text:['最初の画面']}))});
  const say=rows=>'\n  '+rows.map(r=>`${r.browser} ${r.mode??r.kind??''} ${r.url?.slice(base.length)} ${r.status} ${r.why??''}`).join('\n  ');
  try{
    await everyCorner(()=>check(conf(['/html','/body','/fade','/only'])),({results})=>{
      assert.equal(results.length,16,say(results));
      const wrong=results.filter(r=>r.url.endsWith('/only')?r.status!=='failed'||!r.why.includes('不透明度'):r.status!=='checked');
      assert.equal(wrong.length,0,say(wrong));
    });
    // マウスが載っている間だけ出る絵を「描けている」としない
    await everyCorner(()=>check({chromiumChannel,pages:[{url:base+'/svg',scroll:['#s'],vectors:['#v']}]}),({results})=>{
      assert.ok(results.filter(r=>r.kind==='scroll'&&r.status==='checked').length===2&&results.filter(r=>r.status==='failed'&&r.why.includes('画素が変わりません')).length===2,say(results));
    });
    const log={},shot=await atCorner(()=>check({chromiumChannel,pages:[{url:base+'/svg',scroll:['#s'],vectors:['#v']}]}),{shot:1,log});
    assert.ok(log.back===1&&shot.results.filter(r=>r.status==='failed'&&r.why.includes('画素が変わりません')).length===2,say(shot.results));
    // どうしても外へ出せなければ、合格にも違反にもせず、載っている要素の名前を言う
    const {results}=await atCorner(()=>check(conf(['/html','/only'])),{stuck:true}),mine=results.filter(r=>r.browser==='chromium');
    assert.ok(mine.length===4&&mine.every(r=>r.status==='unverified'&&/マウスが画面の上に載ったまま.*html/.test(r.why)),say(mine));
  }finally{server.closeAllConnections();await new Promise(resolve=>server.close(resolve));}
});
