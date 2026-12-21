"""Local page receiver and GUI for the bundled Ladanon-only Chrome helper.

Double-click Watch Ladanon Tabs.cmd. No Python packages required.
Chrome extension captures rendered pages; Python never requests Ladanon itself.
"""
import argparse
import hashlib
import hmac
import json
import os
import queue
import re
import secrets
import shutil
import threading
import tkinter as tk
import webbrowser
import subprocess
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tkinter import ttk
from urllib.parse import quote, unquote, urlsplit, urlunsplit
from ladanon_archive_queue import CaptureQueue, read_links, BatchCycle
from scrape_paths import ROOT, LADANON_ARCHIVE, CHROME_HELPER
from capture_readiness import inspect_capture

OUTPUT = LADANON_ARCHIVE
LEGACY_OUTPUT = ROOT / 'tmp/ladanon_material_pages'
HELPER = CHROME_HELPER
PORT = 18766
MAX_BYTES = 32 * 1024 * 1024


def material_url(value):
    p = urlsplit(value)
    if p.scheme != 'https' or p.netloc not in ('ladanon.com', 'www.ladanon.com'):
        raise ValueError('Only HTTPS Ladanon detail pages are accepted.')
    if not re.fullmatch(r'/formulas/(?:material|formula)/[^/]+/?', p.path):
        raise ValueError('Not a material or formula detail page.')
    if any(c in unquote(p.path) for c in ('\x00', '\\')):
        raise ValueError('Invalid material URL.')
    section,slug=p.path.rstrip('/').rsplit('/',1)
    return urlunsplit(('https', 'ladanon.com', section+'/'+quote(unquote(slug),safe='-._~'), '', ''))


def atomic_write(path, value):
    temp = path.with_suffix(path.suffix + '.writing')
    temp.write_text(value, encoding='utf8')
    os.replace(temp, path)


class Archive:
    def __init__(self, folder, messages=None):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.messages = messages or queue.Queue()
        self.index = {}
        self.manifest_path=self.folder/'manifest.json'
        if self.manifest_path.exists():
            # A corrupt existing manifest is an error, never an empty replacement.
            self.manifest=json.loads(self.manifest_path.read_text(encoding='utf8'))
        else:self.manifest=dict(pages=[])
        for item in self.manifest.get('pages',[]):
            try:
                url=material_url(item.get('url',''))
                path=(self.folder/item['folder']).resolve()
                if not path.is_relative_to(self.folder.resolve()):continue
                html_file=path/'page_0001.html'
                if not html_file.is_file() or html_file.stat().st_size<80:continue
                text_file=path/'page_0001.txt'
                if text_file.is_file():
                    text=text_file.read_text(encoding='utf8',errors='replace')
                    if re.search(r'verify (?:that )?you are human|checking your browser|just a moment|access denied',text[:2000],re.I):continue
                snapshot=path/'snapshot.json'
                record=json.loads(snapshot.read_text(encoding='utf8')) if snapshot.exists() else None
                if record and inspect_capture(record)['ready']:self.index[url]=record
                else:
                    fallback=dict(url=url,title=item.get('page_title',''),links=item.get('links',[]),folder=item['folder'],html=html_file.read_text(encoding='utf8',errors='replace'),text=text_file.read_text(encoding='utf8',errors='replace') if text_file.exists() else '',capture_revision=record.get('capture_revision',0) if record else 0)
                    if inspect_capture(fallback)['ready']:self.index[url]=fallback
            except (ValueError,KeyError,OSError):continue
        for file in self.folder.glob('*.json'):
            try:
                data = json.loads(file.read_text(encoding='utf8'))
                if inspect_capture(data)['ready']:self.index[material_url(data['url'])] = data
            except (OSError, ValueError, KeyError):
                pass

    def save(self, item):
        url = material_url(item['url'])
        body, text = item.get('html', ''), item.get('text', '')
        if not isinstance(body, str) or not isinstance(text, str) or len(text.strip()) < 80:
            raise ValueError('Page is still empty/loading; will retry.')
        if re.search(r'verify (?:that )?you are human|checking your browser|just a moment|access denied|enable javascript and cookies to continue', text[:2000], re.I):
            self.messages.put(('blocked','Access denied/challenge detected. Automatic batches paused.'))
            raise ValueError('Challenge/access-denied page was not saved. Automatic batches paused.')
        readiness=inspect_capture(dict(item,url=url))
        if not readiness['ready']:raise ValueError('Not saved: '+readiness['reason']+'. Will retry when loaded.')
        fingerprint = hashlib.sha256(json.dumps([text, item.get('tables', [])], sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        key = hashlib.sha256(url.encode()).hexdigest()
        with self.lock:
            old = self.index.get(url, {})
            if old.get('content_sha256') == fingerprint and old.get('folder'):
                saved_folder=self.folder/old['folder']
                stored=saved_folder/'snapshot.json'
                if stored.is_file() and (saved_folder/'capture.html').is_file() and (saved_folder/'capture.txt').is_file():
                    try:
                        disk=json.loads(stored.read_text(encoding='utf8'))
                        if disk.get('content_sha256')==fingerprint and inspect_capture(disk)['ready']:
                            return dict(saved=False,complete=True,url=url,content_sha256=fingerprint,total=len(self.index),message='Already saved and verified')
                    except (OSError,ValueError):pass
            record = dict(url=url, title=item.get('title', ''), status=200, html=body,
                          text=text, tables=item.get('tables', []), captured_at=datetime.now(timezone.utc).isoformat(),
                          method='Rendered DOM from user-opened Chrome tab', content_sha256=fingerprint,
                          capture_revision=old.get('capture_revision', 0)+1)
            record.update(capture_readiness=readiness,readiness=item.get('readiness',{}),content_text=item.get('content_text',''))
            kind='material' if '/material/' in url else 'formula'
            slug=re.sub(r'[^A-Za-z0-9._-]+','_',unquote(url.rsplit('/',1)[-1]))[:90]
            existing=next((x for x in self.manifest['pages'] if x.get('url')==url),{})
            name=old.get('folder') or existing.get('folder') or f'formulas__{kind}__{slug}_{key[:10]}'
            destination=(self.folder/name).resolve()
            if not destination.is_relative_to(self.folder.resolve()):raise ValueError('Invalid archive destination')
            destination.mkdir(exist_ok=True)
            record.update(folder=name,links=sorted(read_links(body)))
            atomic_write(destination/'capture.html', body)
            atomic_write(destination/'capture.txt', text)
            atomic_write(destination/'capture_tables.json', json.dumps(item.get('tables',[]),ensure_ascii=False,indent=2))
            # Retain the old archive's original snapshots and response JSON.
            original=destination/'page_0001.html'
            invalid_original=False
            if original.exists():
                original_text=destination/'page_0001.txt'
                invalid_original=not inspect_capture(dict(url=url,html=original.read_text(encoding='utf8',errors='replace'),text=original_text.read_text(encoding='utf8',errors='replace') if original_text.exists() else ''))['ready']
                if invalid_original:
                    rejected=destination/'_incomplete'/datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ');rejected.mkdir(parents=True)
                    for filename in ['page_0001.html','page_0001.txt','tables.json']:
                        path=destination/filename
                        if path.exists():shutil.copy2(path,rejected/filename)
            if not original.exists() or invalid_original:atomic_write(original,body)
            if not (destination/'page_0001.txt').exists() or invalid_original:atomic_write(destination/'page_0001.txt',text)
            if not (destination/'tables.json').exists() or invalid_original:atomic_write(destination/'tables.json',json.dumps(item.get('tables',[]),ensure_ascii=False,indent=2))
            atomic_write(destination/'snapshot.json', json.dumps(record, ensure_ascii=False, indent=2))
            if not (destination/'done.json').exists():atomic_write(destination/'done.json',json.dumps(dict(url=url,snapshots=1,captured_at=record['captured_at']),indent=2))
            manifest_item=next((x for x in self.manifest['pages'] if x.get('folder')==name),None)
            if manifest_item is None:
                manifest_item={};self.manifest['pages'].append(manifest_item)
            manifest_item.update(url=url,browser_url=url,page_title=record['title'],folder=name,
                                 snapshots=max(1,manifest_item.get('snapshots',1)),links=sorted(set(manifest_item.get('links',[]))|set(record['links'])),watcher_captured_at=record['captured_at'],capture_status='complete')
            atomic_write(self.manifest_path,json.dumps(self.manifest,ensure_ascii=False,indent=2))
            self.index[url] = record
            with (self.folder / 'capture_log.jsonl').open('a', encoding='utf8') as log:
                log.write(json.dumps({k: record[k] for k in ('url','title','captured_at','capture_revision','content_sha256')}, ensure_ascii=False)+'\n')
            self.messages.put(('saved', f"Saved: {record['title'] or url} (revision {record['capture_revision']})"))
            return dict(saved=True,complete=True,url=url,content_sha256=fingerprint,total=len(self.index),message='Saved locally')


def make_server(archive, token, port=PORT):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def reply(self, status, data):
            body = json.dumps(data).encode()
            self.send_response(status)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            try:
                size = int(self.headers.get('Content-Length', '0'))
                if not 0 < size <= MAX_BYTES:
                    return self.reply(413, dict(error='Invalid capture size'))
                self.connection.settimeout(15)
                payload = self.rfile.read(size)
                if not hmac.compare_digest(self.headers.get('Authorization', ''), 'Bearer '+token):
                    return self.reply(403, dict(error='Invalid receiver token'))
                item = json.loads(payload)
                if self.path == '/status':
                    archive.messages.put(('blocked' if item.get('blocked') else 'status', item.get('message', 'Chrome helper connected')))
                    return self.reply(200, dict(total=len(archive.index)))
                if self.path != '/capture':
                    return self.reply(404, dict(error='Not found'))
                self.reply(200, archive.save(item))
            except (ValueError, KeyError, TypeError) as error:
                self.reply(400, dict(error=str(error)))
            except OSError as error:
                archive.messages.put(('error', str(error)))
                self.reply(500, dict(error=str(error)))
    return ThreadingHTTPServer(('127.0.0.1', port), Handler)


def setup_helper():
    HELPER.mkdir(exist_ok=True)
    config_file = HELPER / 'receiver_config.json'
    if config_file.exists():
        token = json.loads(config_file.read_text(encoding='utf8'))['token']
    else:
        token = secrets.token_urlsafe(32)
        config_file.write_text(json.dumps(dict(token=token)), encoding='utf8')
    (HELPER / 'config.js').write_text('const RECEIVER = '+json.dumps(f'http://127.0.0.1:{PORT}')+';\nconst TOKEN = '+json.dumps(token)+';\n', encoding='utf8')
    return token


def open_chrome(url):
    for base in ('ProgramFiles','ProgramFiles(x86)','LOCALAPPDATA'):
        executable=Path(os.environ.get(base,''))/'Google/Chrome/Application/chrome.exe'
        if executable.is_file():
            subprocess.Popen([str(executable),'--incognito',url]);return
    executable=shutil.which('chrome') or shutil.which('chrome.exe')
    if executable:
        subprocess.Popen([executable,'--incognito',url]);return
    raise RuntimeError('Chrome was not found. Install Chrome to open private tabs.')


def migrate_legacy(archive):
    if LEGACY_OUTPUT.resolve()==archive.folder.resolve():return
    for file in LEGACY_OUTPUT.glob('*.json'):
        try:
            item=json.loads(file.read_text(encoding='utf8'))
            if item.get('url') and item.get('html'):archive.save(item)
        except (OSError,ValueError,KeyError):continue


def dashboard(window, archive, model, server):
    window.title('Ladanon archive — capture queue');window.geometry('1180x850');window.minsize(900,650)
    frame=ttk.Frame(window,padding=14);frame.pack(fill='both',expand=True)
    ttk.Label(frame,text='Ladanon archive',font=('Segoe UI',17,'bold')).pack(anchor='w')
    ttk.Label(frame,text=str(archive.folder),wraplength=1100).pack(anchor='w',pady=(2,8))
    progress_frame=ttk.Frame(frame);progress_frame.pack(fill='x')
    bars={};labels={}
    for key,title in [('priority','Needed usage pages'),('materials','Material pages'),('formulas','Formula pages'),('all','All known material + formula pages')]:
        line=ttk.Frame(progress_frame);line.pack(fill='x',pady=2)
        label=ttk.Label(line,width=47);label.pack(side='left');labels[key]=(label,title)
        bar=ttk.Progressbar(line,maximum=100);bar.pack(side='left',fill='x',expand=True);bars[key]=bar
    coverage=tk.StringVar();ttk.Label(frame,textvariable=coverage,wraplength=1100).pack(anchor='w',pady=7)
    controls=ttk.Frame(frame);controls.pack(fill='x',pady=5)
    search=tk.StringVar();mode=tk.StringVar(value='Pending')
    ttk.Label(controls,text='Find:').pack(side='left')
    entry=ttk.Entry(controls,textvariable=search,width=30);entry.pack(side='left',padx=6)
    combo=ttk.Combobox(controls,textvariable=mode,state='readonly',width=20,values=['Pending','Priority materials','Saved','All']);combo.pack(side='left')
    ttk.Label(controls,text='Tabs per click:').pack(side='left',padx=(12,4))
    batch_size=tk.StringVar(value='10');ttk.Spinbox(controls,from_=1,to=1000,textvariable=batch_size,width=5).pack(side='left')
    auto_next=tk.BooleanVar(value=True);batch_delay=tk.StringVar(value='10');cycle=BatchCycle();scheduled=[None]
    def pause_auto(message='Automatic batches paused.'):
        auto_next.set(False);cycle.pause()
        if scheduled[0] is not None:window.after_cancel(scheduled[0]);scheduled[0]=None
        status.set(message)
    def toggle_auto():
        if not auto_next.get():pause_auto()
    ttk.Checkbutton(controls,text='Auto next batch',variable=auto_next,command=toggle_auto).pack(side='left',padx=(12,4))
    ttk.Label(controls,text='Delay (s):').pack(side='left')
    ttk.Spinbox(controls,from_=10,to=600,textvariable=batch_delay,width=4).pack(side='left')
    ttk.Label(frame,text='Links open in Chrome Incognito. Materials: most-used first. Shift-click selects a range; Ctrl-click adds rows.').pack(anchor='w',pady=(0,4))
    notebook=ttk.Notebook(frame);notebook.pack(fill='both',expand=True)
    columns=('priority','name','uses','state','cas','match','url')
    trees={}
    for tab_name in ('Materials','Formulas'):
        table_frame=ttk.Frame(notebook);notebook.add(table_frame,text=tab_name)
        table=ttk.Treeview(table_frame,columns=columns,show='headings',selectmode='extended');trees[tab_name]=table
        for key,title,width in [('priority','Priority',165),('name',tab_name,235),('uses','Formula uses',100),('state','Capture',95),('cas','Target CAS',130),('match','Identity match',210),('url','Ladanon link',330)]:
            table.heading(key,text=title);table.column(key,width=width,minwidth=60,stretch=True)
        vertical=ttk.Scrollbar(table_frame,orient='vertical',command=table.yview)
        horizontal=ttk.Scrollbar(table_frame,orient='horizontal',command=table.xview)
        table.configure(yscrollcommand=vertical.set,xscrollcommand=horizontal.set)
        table.grid(row=0,column=0,sticky='nsew');vertical.grid(row=0,column=1,sticky='ns');horizontal.grid(row=1,column=0,sticky='ew')
        table_frame.rowconfigure(0,weight=1);table_frame.columnconfigure(0,weight=1)
    def active_name():return notebook.tab(notebook.select(),'text')
    def active_table():return trees[active_name()]
    def in_tab(row,name):return (row['kind']=='formula')==(name=='Formulas')
    opened=set();shown={};status=tk.StringVar(value='Waiting for Chrome helper. Double-click any link row to open it.')
    def render(*_):
        shown.clear()
        rows=model.ordered(search.get(),mode.get())
        for tab_name,table in trees.items():
            selected=table.selection();position=table.yview()[0]
            desired=[r for r in rows if in_tab(r,tab_name)]
            ids={hashlib.sha256(r['url'].encode()).hexdigest() for r in desired}
            removed=[i for i in table.get_children() if i not in ids]
            if removed:table.delete(*removed)
            for index,row in enumerate(desired):
                iid=hashlib.sha256(row['url'].encode()).hexdigest();shown[iid]=row
                state='Saved' if row['saved'] else 'Opened' if row['url'] in opened else 'Pending'
                values=(row['reason'],row['name'],f"{row['formula_count']:,}" if row.get('formula_count') is not None else '',state,'; '.join(sorted(row['cas'])),'; '.join(sorted(row['match'])),row['url'])
                if table.exists(iid):table.item(iid,values=values);table.move(iid,'',index)
                else:table.insert('','end',iid=iid,values=values)
            table.selection_set([i for i in selected if i in ids]);table.yview_moveto(position)
        for key,stats in model.progress().items():
            label,title=labels[key];label.configure(text=f"{title}: {stats['saved']:,}/{stats['total']:,} ({stats['percent']:.1f}%)")
            bars[key]['value']=stats['percent']
        counts=model.usage_counts;total=sum(counts.values());complete=counts.get('complete',0)
        coverage.set(f"Database usage: {complete:,}/{total:,} CAS complete ({100*complete/total if total else 0:.1f}%). "
                     'Capturing a page does not mark its data as imported.')
    def open_selected(_=None):
        selected=active_table().selection()
        if not selected:return
        candidates=[shown[i] for i in selected if shown[i]['url'] not in opened]
        if not candidates:candidates=[shown[i] for i in selected]
        open_batch(candidates,selected=True)
    def open_batch(rows,selected=False,continuing=False):
        try:limit=max(1,min(1000,int(batch_size.get())))
        except ValueError:status.set('Tabs per click must be a number from 1 to 1000.');return
        if not continuing:
            if scheduled[0] is not None:window.after_cancel(scheduled[0]);scheduled[0]=None
            cycle.pause()
        batch=rows[:limit];launched=[]
        for row in batch:
            try:open_chrome(row['url'])
            except (OSError,RuntimeError) as error:
                pause_auto(str(error));render();return
            opened.add(row['url']);launched.append(row['url'])
        if auto_next.get() and launched:
            target=cycle.tab if continuing else active_name()
            remaining=[r['url'] for r in rows[limit:]] if selected or (continuing and cycle.remaining is not None) else None
            cycle.begin(launched,target,remaining)
        render();status.set(f'Opened {len(batch)} tab(s); {max(0,len(rows)-len(batch))} remaining in this batch selection. Capture starts when pages load.')
    def next_page():
        rows=[r for r in model.ordered(mode='Pending') if in_tab(r,active_name()) and r['url'] not in opened]
        if not rows:
            status.set('All pending links have been opened. Wait for captures, or select a row to retry.');return
        open_batch(rows)
    def continue_batch():
        scheduled[0]=None
        if not auto_next.get() or not cycle.ready(archive.index):return
        if cycle.remaining is not None:
            rows=[model.pages[url] for url in cycle.remaining if url in model.pages and url not in archive.index]
        else:rows=[r for r in model.ordered(mode='Pending') if in_tab(r,cycle.tab) and r['url'] not in opened]
        if not rows:cycle.pause();status.set('Automatic queue complete.');return
        open_batch(rows,continuing=True)

    def maybe_next_batch():
        if auto_next.get() and scheduled[0] is None and cycle.ready(archive.index):
            try:delay=max(10,min(600,int(batch_delay.get())))
            except ValueError:pause_auto('Delay must be a number from 10 to 600 seconds.');return
            scheduled[0]=window.after(delay*1000,continue_batch)
            status.set(f'Current batch verified saved. Next batch in {delay} seconds.')

    def refresh():
        model.refresh();model.export();render();status.set('Queue refreshed from the archive and current DB usage data.')
    actions=ttk.Frame(frame);actions.pack(fill='x',pady=8)
    for text,command in [('Open selected batch',open_selected),('Open next batch',next_page),('Pause auto',pause_auto),('Refresh queue',refresh),('Open archive',lambda:os.startfile(archive.folder))]:
        ttk.Button(actions,text=text,command=command).pack(side='left',padx=(0,6))
    setup=ttk.LabelFrame(frame,text='Chrome helper — one-time setup',padding=7);setup.pack(fill='x')
    ttk.Label(setup,text='chrome://extensions → Developer mode → Load unpacked → select the helper folder.\nIn the extension Details, enable Allow in Incognito so private tabs can be saved. Existing tabs are scanned; no page refresh needed.',wraplength=1050).pack(anchor='w')
    helper_line=ttk.Frame(setup);helper_line.pack(fill='x',pady=(4,0))
    path=ttk.Entry(helper_line);path.insert(0,str(HELPER));path.configure(state='readonly');path.pack(side='left',fill='x',expand=True)
    ttk.Button(helper_line,text='Open helper folder',command=lambda:os.startfile(HELPER)).pack(side='left',padx=5)
    ttk.Label(frame,textvariable=status,wraplength=1100).pack(anchor='w',pady=5)
    log=tk.Text(frame,height=4,wrap='word');log.pack(fill='x')
    search.trace_add('write',render);combo.bind('<<ComboboxSelected>>',render)
    for table in trees.values():table.bind('<Double-1>',open_selected)
    def tab_changed(_):
        if cycle.active and cycle.tab!=active_name():pause_auto('Tab changed; automatic batches paused.')
        if active_name()=='Formulas' and mode.get()=='Priority materials':mode.set('Pending')
        render()
    notebook.bind('<<NotebookTabChanged>>',tab_changed)
    def poll():
        changed=False
        while True:
            try:kind,message=archive.messages.get_nowait()
            except queue.Empty:break
            if kind=='blocked' or re.search(r'access.denied|rate.limit|too many requests|\b429\b|verify.*human|captcha',message,re.I):
                pause_auto('Access denied/rate limit: automatic batches paused. Resolve access manually before restarting.')
            elif auto_next.get() and cycle.active:status.set(message)
            else:status.set(message)
            log.insert('end',message+'\n');log.see('end');changed |= kind=='saved'
        if changed:
            for url,item in list(archive.index.items()):
                model.add(url,item.get('title',''))
                for link in item.get('links',[]):model.add(link)
            try:model.export()
            except OSError as error:status.set('Progress export failed: '+str(error))
            render()
        maybe_next_batch()
        window.after(500,poll)
    def close():server.shutdown();server.server_close();window.destroy()
    window.protocol('WM_DELETE_WINDOW',close);model.export();render();poll()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--console', action='store_true')
    parser.add_argument('--setup-only', action='store_true')
    parser.add_argument('--report', action='store_true',help='Refresh archive queue/progress and exit')
    args = parser.parse_args()
    token = setup_helper()
    if args.setup_only:
        print('Helper ready:', HELPER)
        return
    archive = Archive(OUTPUT)
    migrate_legacy(archive)
    model=CaptureQueue(ROOT,archive,material_url)
    if args.report:
        print(json.dumps(model.export(),indent=2));return
    try:
        server = make_server(archive, token)
    except OSError as error:
        if args.console:
            raise SystemExit(f'Cannot start receiver: {error}. Another watcher may already be running.')
        from tkinter.messagebox import showerror
        showerror('Ladanon watcher', f'Cannot start local receiver: {error}\nAnother watcher may already be running.')
        return
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    if args.console:
        print('Watching with Chrome helper. Output:', OUTPUT, flush=True)
        model.export()
        try:
            while True:
                kind, message = archive.messages.get()
                if kind=='saved':model.refresh();model.export()
                print(message, flush=True)
        except KeyboardInterrupt:
            server.shutdown(); server.server_close()
        return
    window = tk.Tk();dashboard(window,archive,model,server);window.mainloop()


if __name__ == '__main__':
    main()
