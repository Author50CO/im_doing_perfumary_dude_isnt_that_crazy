import assert from 'node:assert/strict';
await import('../ladanon_chrome_helper/tab_completion.js');
const close=globalThis.closeSavedTab;
const page={url:'https://ladanon.com/formulas/material/farnesol#usage'};
const receipt={complete:true,saved:true,url:'https://ladanon.com/formulas/material/farnesol',content_sha256:'a'.repeat(64)};
async function run(change={}) {
  const removed=[];
  const api={tabs:{get:async()=>({url:page.url,status:'complete',...change.tab}),remove:async id=>removed.push(id)},
    scripting:{executeScript:async()=>[{documentId:change.documentId||'original',result:page.url}]}};
  const didClose=await close(api,{id:42},page,{...receipt,...change.receipt},'original');
  return {didClose,removed};
}
assert.deepEqual(await run(),{didClose:true,removed:[42]});
assert.equal((await run({receipt:{saved:false}})).didClose,true); // identical page already on disk
assert.equal((await run({receipt:{complete:false}})).didClose,false);
assert.equal((await run({receipt:{content_sha256:''}})).didClose,false);
assert.equal((await run({receipt:{url:'https://ladanon.com/formulas/material/other'}})).didClose,false);
assert.equal((await run({tab:{url:'https://example.com/'}})).didClose,false);
assert.equal((await run({tab:{status:'loading'}})).didClose,false);
assert.equal((await run({tab:{pendingUrl:'https://example.com/'}})).didClose,false);
assert.equal((await run({documentId:'reloaded-document'})).didClose,false);
export const result={checks:9,status:'passed'};
