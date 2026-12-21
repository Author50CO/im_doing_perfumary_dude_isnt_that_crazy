importScripts('config.js','tab_completion.js');
let sweeping = false;
let accessPaused = false;
async function post(path, data) {
  const response = await fetch(RECEIVER + path, {method:'POST', headers:{'Content-Type':'application/json', 'Authorization':'Bearer '+TOKEN}, body:JSON.stringify(data), signal:AbortSignal.timeout(15000)});
  const result = await response.json();
  if (!response.ok) {
    const error=new Error(result.error || response.statusText);error.status=response.status;throw error;
  }
  return result;
}
async function capture(tab) {
  if (accessPaused || !tab.id || tab.status !== 'complete') return;
  const results = await chrome.scripting.executeScript({target:{tabId:tab.id}, func:async () => {
    if (!/^https:\/\/(www\.)?ladanon\.com\/formulas\/(material|formula)\/[^/?#]+\/?(?:[?#].*)?$/.test(location.href)) return null;
    const initialURL=location.href,started=Date.now();let signature='',stableSince=0,reason='Waiting for application data';
    while (Date.now()-started<20000) {
      if (location.href!==initialURL) return {pending:true,reason:'Tab navigated; retry the new page'};
      const visible=(document.body?.innerText||'').slice(0,2500);
      if (/access.denied|too many requests|rate.limit|verify (?:that )?you are human|checking your browser|just a moment|captcha|\b429\b/i.test(visible))return {blocked:true,url:location.href,reason:'Access denied or challenge page'};
      const material=location.pathname.includes('/material/');
      const scope=document.querySelector(material?'app-material-page':'app-formula-page') || document.querySelector('main') || document.body;
      const text=scope?.innerText||'';
      const tables=[...scope.querySelectorAll('table')].map(table=>[...table.rows].map(row=>[...row.cells].map(cell=>cell.innerText.trim())));
      const loading=/^\s*(loading(?:[.\u2026\s].*)?|please wait\b.*|calculating\b.*)\s*$/im.test(text);
      const busy=[...scope.querySelectorAll('[aria-busy="true"],.skeleton,.loading')].some(node=>node.getClientRects().length>0);
      let ready=document.readyState==='complete' && !!scope.querySelector('h1') && !loading && !busy;
      if (ready && material) {
        const noStats=/FUNCTIONAL MATERIAL|no dose statistics|not used in any formulas|no formulas (found|yet|use)|not (yet )?used in (the |any )?(formula|perfume)/i.test(text);
        ready=noStats || (/TYPICAL\s*\(MEDIAN\)\s*[\d.,]+\s*%/i.test(text) && /AVERAGE\s*\(MEAN\)\s*[\d.,]+\s*%/i.test(text) && /FULL SPAN\s*\(MIN\s*[-\u2013\u2014]\s*MAX\)\s*[\d.,]+\s*%\s*[-\u2013\u2014]\s*[\d.,]+\s*%/i.test(text));
        reason='Waiting for material heading and usage statistics';
      } else if (ready) {
        ready=tables.some(table=>{
          if(table.length<2 || !table[0].some(x=>/material|ingredient/i.test(x)))return false;
          const columns=table[0].map((x,i)=>/parts|weight|amount|quantity|ppt|dose/i.test(x)?i:-1).filter(i=>i>=0);
          const rows=table.slice(1).filter(row=>row[0] && !/^(?:(formula|grand)\s+)?(totals?|sum)\b/i.test(row[0]));
          return columns.length>0 && rows.length>0 && rows.every(row=>columns.some(i=>/\d|\btr(ace)?\b/i.test(row[i]||'')));
        });reason='Waiting for formula ingredient quantities';
      } else reason=loading||busy?'Loading placeholder still visible':'Waiting for page content';
      if(ready) {
        const current=JSON.stringify([text,tables]);
        if(current!==signature){signature=current;stableSince=Date.now();}
        else if(Date.now()-stableSince>=2500) return {url:location.href,title:document.title,html:'<!doctype html>\n'+document.documentElement.outerHTML,text:document.body.innerText,content_text:text,tables,
          readiness:{ready:true,stable_for_ms:Date.now()-stableSince,checked_at:new Date().toISOString()}};
      } else {signature='';stableSince=0;}
      await new Promise(resolve=>setTimeout(resolve,500));
    }
    return {pending:true,reason};
  }});
  const page = results[0]?.result;
  if (!page) return;
  if (page.blocked) {
    accessPaused=true;
    await post('/status',{blocked:true,message:`Access denied: ${page.url}. Automatic batches paused; resolve access manually.`});
    await chrome.action.setBadgeText({text:'PAUSE'});
    await chrome.action.setBadgeBackgroundColor({color:'#a44a36'});
    await chrome.action.setTitle({title:'Access denied/challenge: paused. Resolve access manually, then click to scan again.'});return;
  }
  if (page.pending) {await post('/status',{message:`Waiting, not saved: ${tab.url} - ${page.reason}`});return;}
  const result = await post('/capture', page);
  await chrome.action.setBadgeText({text:String(result.total)});
  await chrome.action.setBadgeBackgroundColor({color:'#337958'});
  if(await closeSavedTab(chrome,tab,page,result,results[0]?.documentId)) {
    await post('/status',{message:`Saved and closed: ${page.title || page.url}`}).catch(()=>{});
  }
}
async function sweep() {
  if (sweeping || accessPaused) return;
  sweeping = true;
  try {
    const tabs = await chrome.tabs.query({url:['https://ladanon.com/formulas/material/*','https://www.ladanon.com/formulas/material/*','https://ladanon.com/formulas/formula/*','https://www.ladanon.com/formulas/formula/*']});
    const connected=await post('/status', {message:`Chrome connected: ${tabs.length} material/formula tabs open.`});
    await chrome.action.setBadgeText({text:String(connected.total)});
    await chrome.action.setBadgeBackgroundColor({color:'#337958'});
    await chrome.action.setTitle({title:`Connected: ${connected.total} pages saved; ${tabs.length} material/formula tabs open. Click to scan.`});
    let cursor=0;
    await Promise.all(Array.from({length:Math.min(4,tabs.length)},async()=>{
      while(cursor<tabs.length){const tab=tabs[cursor++];
        try {await capture(tab);} catch(error) {await post('/status', {message:`Retry pending: ${tab.url} — ${error.message}`}).catch(()=>{});}
      }
    }));
  } catch(error) {
    await chrome.action.setBadgeText({text:error.status===403?'AUTH':'OFF'});
    await chrome.action.setBadgeBackgroundColor({color:'#a44a36'});
    await chrome.action.setTitle({title:error.status===403?'Wrong helper copy: load scrapers/chrome_extension from the same portable folder as the running watcher.':'Watcher unavailable: start scrapers/Watch Ladanon Tabs.cmd, then click here to retry.'});
    console.warn('Start the Python Ladanon watcher:',error.message);
  } finally {sweeping=false;}
}
chrome.tabs.onUpdated.addListener((id,change,tab)=>{if(change.status==='complete' && /^https:\/\/(www\.)?ladanon\.com\/formulas\/(material|formula)\//.test(tab.url||'')) sweep();});
chrome.alarms.onAlarm.addListener(alarm=>{if(alarm.name==='ladanon-local-save') sweep();});
chrome.action.onClicked.addListener(()=>{accessPaused=false;sweep();});
chrome.runtime.onInstalled.addListener(sweep);
chrome.runtime.onStartup.addListener(sweep);
chrome.alarms.create('ladanon-local-save',{periodInMinutes:0.5});
sweep();
