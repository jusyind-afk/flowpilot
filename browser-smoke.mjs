import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {chromium} from 'playwright-core';

const browser=await chromium.launch({channel:'chrome'});
try {
  const page=await browser.newPage();
  const errors=[];
  page.on('pageerror',e=>errors.push(e.message));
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
  }
  assert.deepEqual(errors,[]);
} finally {await browser.close()}
