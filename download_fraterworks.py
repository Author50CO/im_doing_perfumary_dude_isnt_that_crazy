"""Double-click to resume downloading missing Fraterworks catalogue pages."""
import hashlib
import json
import queue
import sqlite3
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import ttk
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from urllib.parse import urlsplit, urlunsplit, quote

from scrape_paths import ROOT, DATABASE, FRATER_CACHE
CACHE = FRATER_CACHE


def request_url(url):
    parts = urlsplit(url)
    host = parts.netloc.encode('idna').decode('ascii')
    # Keep existing percent escapes to avoid encoding %C2%AE a second time.
    path = quote(parts.path, safe="/%:@!$&'()*+,;=-._~")
    query = quote(parts.query, safe="%=&/?@:!$'()*+,;~-._")
    return urlunsplit((parts.scheme, host, path, query, ''))


def cached_path(url):
    return CACHE / (hashlib.sha256(url.encode()).hexdigest() + '.json')


def is_downloaded(url):
    path = cached_path(url)
    try:
        item = json.loads(path.read_bytes())
        return item.get('status') == 200 and bool(item.get('html')) and not item.get('error')
    except (OSError, ValueError):
        return False


class Downloader:
    def __init__(self, window):
        self.window = window
        window.title('Download missing Fraterworks pages')
        window.geometry('660x280')
        self.messages = queue.Queue()
        self.stop = threading.Event()
        self.running = False
        self.status = tk.StringVar(value='Ready. Previously downloaded pages are skipped.')
        self.current = tk.StringVar()
        self.delay = tk.StringVar(value='10')
        frame = ttk.Frame(window, padding=20)
        frame.pack(fill='both', expand=True)
        ttk.Label(frame, textvariable=self.status, wraplength=610).pack(anchor='w', pady=8)
        ttk.Label(frame, textvariable=self.current, wraplength=610).pack(anchor='w', pady=8)
        controls = ttk.Frame(frame)
        controls.pack(fill='x', pady=10)
        ttk.Label(controls, text='Seconds between pages').pack(side='left')
        self.interval = ttk.Spinbox(controls, from_=5, to=300, textvariable=self.delay, width=6)
        self.interval.pack(side='left', padx=8)
        self.start_button = ttk.Button(controls, text='Start / Resume', command=self.start)
        self.start_button.pack(side='left', padx=8)
        ttk.Button(controls, text='Pause', command=self.stop.set).pack(side='left')
        self.progress = ttk.Progressbar(frame)
        self.progress.pack(fill='x', pady=10)
        ttk.Label(frame, text='A rate-limit or access-denied response pauses the run. Resume later.', wraplength=610).pack(anchor='w')
        window.protocol('WM_DELETE_WINDOW', self.close)
        window.after(150, self.poll)

    def start(self):
        if self.running:
            return
        try:
            delay = float(self.delay.get())
            if not 5 <= delay <= 300:
                raise ValueError()
        except ValueError:
            self.status.set('Choose an interval between 5 and 300 seconds.')
            return
        self.running = True
        self.stop.clear()
        self.start_button.state(['disabled'])
        self.interval.state(['disabled'])
        threading.Thread(target=self.run, args=(delay,), daemon=True).start()

    def run(self, delay):
        try:
            CACHE.mkdir(parents=True, exist_ok=True)
            with sqlite3.connect(DATABASE.as_uri() + '?mode=ro', uri=True) as db:
                urls = [r[0] for r in db.execute("SELECT DISTINCT url FROM catalogue_products WHERE source='Fraterworks' ORDER BY url")]
            missing = [url for url in urls if not is_downloaded(url)]
            self.messages.put(('total', len(missing)))
            completed = 0
            for url in missing:
                if self.stop.is_set():
                    break
                self.messages.put(('url', url))
                try:
                    request = Request(request_url(url), headers={'User-Agent': 'FragranceCatalogueDownloader/1.0'})
                    with urlopen(request, timeout=40) as response:
                        body = response.read().decode(response.headers.get_content_charset() or 'utf-8', errors='replace')
                    if 'cf-chl-' in body or 'captchaPage' in body:
                        self.messages.put(('status', 'Verification required. Run paused; this page remains pending.'))
                        return
                    data = dict(url=url, status=200, html=body, error='')
                    target = cached_path(url)
                    temporary = target.with_suffix('.part')
                    temporary.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
                    temporary.replace(target)
                    completed += 1
                    self.messages.put(('progress', completed))
                except HTTPError as error:
                    if error.code in (403, 429):
                        retry = error.headers.get('Retry-After', 'not supplied')
                        self.messages.put(('status', f'HTTP {error.code}. Paused. Retry-After: {retry}. Resume later; downloaded pages are saved.'))
                        return
                    self.messages.put(('status', f'HTTP {error.code} for {url}. Paused; page remains pending.'))
                    return
                except (OSError, URLError) as error:
                    self.messages.put(('status', f'Network error. Paused; resume later. {error}'))
                    return
                if self.stop.wait(delay):
                    break
            self.messages.put(('status', f'Paused. Saved {completed} pages this run.' if self.stop.is_set() else f'Finished. Saved {completed} missing pages.'))
        except Exception as error:
            self.messages.put(('status', str(error)))
        finally:
            self.messages.put(('done', None))

    def poll(self):
        try:
            while True:
                kind, value = self.messages.get_nowait()
                if kind == 'status':
                    self.status.set(value)
                elif kind == 'url':
                    self.current.set(value)
                elif kind == 'total':
                    self.total = value
                    self.progress.configure(maximum=max(1, value), value=0)
                    self.status.set(f'{value} missing pages. Downloading...')
                elif kind == 'progress':
                    self.progress.configure(value=value)
                    self.status.set(f'Saved {value} of {self.total} missing pages.')
                elif kind == 'done':
                    self.running = False
                    self.start_button.state(['!disabled'])
                    self.interval.state(['!disabled'])
        except queue.Empty:
            pass
        self.window.after(150, self.poll)

    def close(self):
        self.stop.set()
        self.window.destroy()


if __name__ == '__main__':
    window = tk.Tk()
    Downloader(window)
    window.mainloop()
