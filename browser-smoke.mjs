import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {chromium} from 'playwright-core';

const browser=await chromium.launch({channel:'chrome'});
try {
  const page=await browser.newPage();
  const errors=[];
  page.on('pageerror',e=>{console.error(e);errors.push(e.message)});
  const jobRequests=[];
  page.on('request',req=>{if(new URL(req.url()).pathname.startsWith('/api/jobs'))jobRequests.push(req.url())});
  page.setDefaultTimeout(10000);
  for(const mode of ['browser','server']) {
    const server=mode==='server';
    await page.setViewportSize({width:1360,height:850});
    await page.goto(`http://127.0.0.1:${server?8100:8101}/`);
    await page.getByText(server?'Local · mock':'Browser mock',{exact:true}).waitFor();
    await page.locator('.react-flow__node[data-id=priority]').waitFor();
    assert.equal(await page.locator('.react-flow__node').count(),5);
    await page.click('button.run');
    const output=page.getByTestId('output');
    await output.filter({hasText:'[mock] Alert on-call:'}).waitFor();
    assert.equal(await page.locator('aside summary.skipped').count(),1);
    if(!server) {
      for(const width of [1360,375]) {
        await page.setViewportSize({width,height:850});
        await page.waitForFunction(()=>{
          const frame=document.querySelector('main section').getBoundingClientRect();
          return [...document.querySelectorAll('.react-flow__node')].every(el=>{
            const r=el.getBoundingClientRect();
            return r.width>0 && r.left>=frame.left && r.right<=frame.right && r.top>=frame.top && r.bottom<=frame.bottom;
          });
        });
        await page.screenshot({path:`preview-${width}.png`,fullPage:true});
        assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
      }
    }
    await page.fill('aside textarea','Routine');
    await page.click('button.run');
    await output.filter({hasText:'Standard queue: Routine'}).waitFor();
    const download=page.waitForEvent('download');
    await page.click('[title="Export JSON"]');
    const json=await readFile(await (await download).path());
    assert.equal(JSON.parse(json).nodes.length,5);
    await page.selectOption('[aria-label=Examples]','parallel');
    await page.click('button.run');
    await output.filter({hasText:'Next actions: Routine'}).waitFor();
    assert.equal(await output.textContent(),'[mock] Find risks: Routine\n[mock] Next actions: Routine');
    await page.setInputFiles('input[type=file]',{name:'route.json',mimeType:'application/json',buffer:json});
    await page.locator('.react-flow__node[data-id=priority]').waitFor();
    {
      await page.click('[title="Save revision"]');
      await page.getByText(/Saved version/).waitFor();
      await page.selectOption('[aria-label=Examples]','retrieve');
      await page.locator('.card.retrieve').waitFor();
      await page.click('button.run');
      await output.filter({hasText:'[1] reset.md:1-3'}).waitFor();
      assert.match(await output.textContent(), /15 minutes/);
      await page.locator('aside summary.done time').first().waitFor();
      await page.click('[title="Dark theme"]');
      await page.click('[title="中文"]');
      await page.locator('.app.night[lang="zh-CN"]').waitFor();
      await page.click('[title="English"]');
      await page.click('[title="Versions and runs"]');
      await page.locator('aside details').first().waitFor();
      await page.click('[title="Compare with editor"]');
      await page.getByTestId('diff').filter({hasText:'Support triage'}).waitFor();
      await page.getByRole('button',{name:/Support triage · v/}).first().click();
      await output.waitFor();
    }
    await page.setViewportSize({width:375,height:850});
    const button=name=>page.getByRole('button',{name,exact:true});
    await button('Jobs').click();
    await page.click('[title="中文"]');
    await page.getByRole('heading',{name:/任务队列/}).waitFor();
    if(!server) {
      await page.getByTestId('job-setup').filter({hasText:'python worker.py'}).waitFor();
      await page.getByTestId('job-setup').locator('a[href$="README.zh-CN.md#postgresql"]').waitFor();
      assert.equal(await page.locator('.enqueue').count(),0);
      assert.deepEqual(jobRequests,[]);
    } else {
      await page.getByTestId('queue-backend').filter({hasText:'SQLite'}).waitFor();
      await button('暂停更新').click();
      const contrast=await page.locator('.enqueue').evaluate(el=>{
        const luminance=rgb=>rgb.match(/[\d.]+/g).slice(0,3).reduce((sum,v,i)=>{
          const c=Number(v)/255;
          return sum+[.2126,.7152,.0722][i]*(c<=.04045?c/12.92:((c+.055)/1.055)**2.4);
        },0);
        const style=getComputedStyle(el);
        const a=luminance(style.backgroundColor), b=luminance(style.color);
        return (Math.max(a,b)+.05)/(Math.min(a,b)+.05);
      });
      assert.ok(contrast>=4.5,`Dark enqueue contrast: ${contrast}`);
      await page.click('[title="English"]');
      const refreshed=page.waitForResponse(r=>r.url().endsWith('/api/jobs')&&r.request().method()==='GET');
      await button('Refresh').click();
      assert.ok((await refreshed).ok());
      await button('Resume updates').click();
      await page.fill('.jobs textarea','Routine');
      await page.fill('input[name=priority]','17');
      const nextPost=()=>page.waitForResponse(r=>r.url().endsWith('/api/jobs')&&r.request().method()==='POST');
      const key=request=>request.headers()['idempotency-key'];
      async function enqueue(delay,previous) {
        await page.fill('input[name=delay]',String(delay));
        const posted=nextPost();
        await button('Enqueue').click();
        const response=await posted;
        assert.ok(response.ok());
        assert.equal(response.headers()['idempotency-replayed'],'false');
        const job=await response.json();
        assert.equal(job.priority,17);
        if(previous){
          assert.equal(response.request().postData(),previous.body);
          assert.notEqual(key(response.request()),previous.key);
          assert.notEqual(job.id,previous.job.id);
        }
        return page.locator(`article[data-job="${job.id}"]`);
      }
      // Let the real API commit, then drop the receipt before the editor sees it.
      let lost;
      const disconnect=async route=>{
        const request=route.request();
        if(request.method()!=='POST')return route.continue();
        const response=await route.fetch();
        lost={body:request.postData(),key:key(request),job:await response.json(),replay:response.headers()['idempotency-replayed']};
        await route.abort('failed');
      };
      await page.route('**/api/jobs',disconnect);
      await page.fill('input[name=delay]','120');
      await button('Enqueue').click();
      await button('Retry original submission').waitFor();
      await page.unroute('**/api/jobs',disconnect);
      assert.equal(lost.replay,'false');
      assert.match(lost.key,/^[0-9a-f-]{36}$/);
      await page.fill('.jobs textarea','Changed after losing the response');
      await page.locator('.jobs h3 button').click();
      await button('Jobs').click();
      await page.click('[title="中文"]');
      await button('重试原提交').waitFor();
      assert.ok(await button('加入队列').isDisabled());
      assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
      await page.screenshot({path:'preview-jobs-retry.png',fullPage:true});
      const replay=nextPost();
      await button('重试原提交').click();
      const response=await replay;
      assert.equal(key(response.request()),lost.key);
      assert.equal(response.request().postData(),lost.body);
      assert.equal(response.headers()['idempotency-replayed'],'true');
      assert.equal((await response.json()).id,lost.job.id);
      await page.click('[title="English"]');
      await page.getByText(`Already submitted · #${lost.job.id}`,{exact:true}).waitFor();
      assert.equal(await page.inputValue('.jobs textarea'),'Changed after losing the response');
      await page.fill('.jobs textarea','Routine');
      await page.fill('input[name=priority]','17');
      const delayed=await enqueue(120,lost);
      const original=page.locator(`article[data-job="${lost.job.id}"]`);
      await original.getByRole('button',{name:/Cancel job/}).click();
      await original.getByText('Cancelled',{exact:true}).waitFor();
      await delayed.getByRole('button',{name:/Cancel job/}).click();
      await delayed.getByText('Cancelled',{exact:true}).waitFor();
      const complete=await enqueue(0);
      await complete.getByText('Done',{exact:true}).waitFor({timeout:20000});
      await complete.getByText(/Result & timeline/).click();
      await complete.getByTestId('job-output').filter({hasText:'Standard queue: Routine'}).waitFor();
      await complete.locator('.trace summary.done time').first().waitFor();
      assert.equal(await delayed.getAttribute('data-state'),'cancelled');
    }
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    await page.screenshot({path:`preview-jobs-${mode}.png`,fullPage:true});
    await page.locator('.jobs h3 button').click();
    await page.locator('.jobs').waitFor({state:'detached'});
    await output.waitFor();
  }
  assert.deepEqual(errors,[]);
} finally {await browser.close()}
