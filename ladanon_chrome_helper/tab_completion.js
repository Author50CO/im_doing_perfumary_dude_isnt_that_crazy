// Close only a verified saved document, never a newly navigated/reloaded tab.
async function closeSavedTab(api, tab, page, receipt, documentId) {
  function canonical(value) {
    let url;try{url=new URL(value);}catch(_){return null;}
    if(url.protocol!=='https:' || !['ladanon.com','www.ladanon.com'].includes(url.hostname))return null;
    return decodeURIComponent(url.pathname).replace(/\/$/,'');
  }
  const expected=canonical(page.url);
  if(receipt?.complete!==true || !/^[a-f0-9]{64}$/i.test(receipt.content_sha256||'') || !documentId || !expected || canonical(receipt.url)!==expected)return false;
  let current;
  try {current=await api.tabs.get(tab.id);} catch (_) {return false;}
  if(current.status!=='complete' || current.pendingUrl || current.url!==page.url)return false;
  let confirmed;
  try {confirmed=await api.scripting.executeScript({target:{tabId:tab.id},func:()=>location.href});} catch (_) {return false;}
  if(confirmed[0]?.documentId!==documentId || confirmed[0]?.result!==page.url)return false;
  try {await api.tabs.remove(tab.id);return true;} catch (_) {return false;}
}
if(typeof module!=='undefined')module.exports={closeSavedTab};
globalThis.closeSavedTab=closeSavedTab;
