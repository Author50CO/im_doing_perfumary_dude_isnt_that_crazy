"""Render the read-only matching export as a searchable local review page."""
import csv
import html
import json
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'output/ladanon_usage_review'

def main():
    rows=list(csv.DictReader((OUT/'missing_complete_usage.csv').open(encoding='utf-8-sig',newline='')))
    payload=json.dumps(rows,ensure_ascii=True).replace('<','\\u003c')
    page='''<!doctype html><meta charset="utf-8"><title>Ladanon usage review</title>
<style>body{font:15px system-ui;background:#171b20;color:#e9edf2;margin:24px}input,select,button{font:inherit;padding:8px;background:#252d36;color:inherit;border:1px solid #58616d;border-radius:5px}input{width:340px}a{color:#86c6ff}table{border-collapse:collapse;width:100%;margin-top:18px}td,th{padding:12px;border-bottom:1px solid #46515e;text-align:left;vertical-align:top}td small{display:block;color:#bdc6d0;margin:5px 0}td input{width:110px;display:block;margin:5px 0}.url{width:240px}th{position:sticky;top:0;background:#171b20}.warn{color:#ffd48b}</style>
<h1>Missing complete usage — Ladanon review</h1>
<p>Every current CAS usage gap is listed. Links come from downloaded category pages. Name, grade and approximate matches need identity confirmation; different CAS numbers are shown. No dosage values are inferred.</p>
<input id="q" placeholder="Search material, CAS or synonym"><select id="filter"><option value="">All matches</option><option>CAS printed on saved page</option><option>name/product candidate; verify CAS</option><option>approximate name candidate; verify identity</option><option>not found in saved category pages</option></select> <button id="download">Export my entries as CSV</button><p id="count"></p><table><thead><tr><th>Material / CAS</th><th>Ladanon links / identity</th><th>Existing sources</th><th>Manual entry</th></tr></thead><tbody id="body"></tbody></table>
<script>const rows=PAYLOAD; const esc=s=>String(s||'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
let edits={};try{edits=JSON.parse(localStorage.getItem('ladanon-usage-review-v1')||'{}')}catch(e){}
const keys=['manual_ladanon_url','manual_minimum','manual_maximum','manual_median_or_average'];
function links(s){return (s||'').split('\\n').filter(Boolean).map(u=>/^https?:\\/\\//.test(u)?`<a href="${esc(u)}" target="_blank" rel="noopener">${esc(u)}</a>`:'').join('<br>')}
function render(){const q=document.querySelector('#q').value.toLowerCase(),f=document.querySelector('#filter').value;const filtered=rows.filter(r=>(!f||r.match_status===f)&&JSON.stringify(r).toLowerCase().includes(q));document.querySelector('#count').textContent=filtered.length+' / '+rows.length+' materials';document.querySelector('#body').innerHTML=filtered.map(r=>`<tr><td><b>${esc(r.material)}</b><small>${esc(r.cas)} · ${esc(r.current_usage)} usage</small><small>${esc(r.matched_synonyms)}</small></td><td>${links(r.ladanon_material_urls)||'<span class="warn">No defensible match in downloaded category</span>'}<small>${esc(r.match_status)}</small><small>Ladanon CAS: ${esc(r.CAS_printed_on_matching_pages)||'not printed'}</small><small>${esc(r.ladanon_materials)}</small></td><td>${links(r.source_urls)}</td><td>${keys.map((k,i)=>`<input ${i===0?'class="url"':''} data-cas="${esc(r.cas)}" data-key="${k}" placeholder="${['Manual Ladanon URL','Minimum (%)','Maximum (%)','Median / average (%)'][i]}" value="${esc((edits[r.cas]||{})[k]||'')}">`).join('')}</td></tr>`).join('')}
document.querySelector('#q').oninput=render;document.querySelector('#filter').onchange=render;
document.querySelector('#body').oninput=e=>{const t=e.target;if(!t.dataset.cas)return;(edits[t.dataset.cas]||={})[t.dataset.key]=t.value;localStorage.setItem('ladanon-usage-review-v1',JSON.stringify(edits))};
document.querySelector('#download').onclick=()=>{const cols=Object.keys(rows[0]);const quote=v=>'"'+String(v||'').replace(/"/g,'""')+'"';const csv='\\ufeff'+[cols,...rows.map(r=>cols.map(k=>(edits[r.cas]||{})[k]??r[k]))].map(row=>row.map(quote).join(',')).join('\\r\\n');const a=document.createElement('a');a.href=URL.createObjectURL(new Blob([csv],{type:'text/csv;charset=utf-8'}));a.download='ladanon_usage_with_manual_entries.csv';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1000)};render();</script>'''.replace('PAYLOAD',payload)
    (OUT/'OPEN_ME.html').write_text(page,encoding='utf8')
    print(f'Rendered {len(rows)} materials: {OUT / "OPEN_ME.html"}')

if __name__=='__main__':main()
