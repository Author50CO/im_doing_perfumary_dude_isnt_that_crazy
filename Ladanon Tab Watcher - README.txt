START / UPDATE
1. Close the old watcher and double-click Watch Ladanon Tabs.cmd.
2. First use: Chrome -> chrome://extensions -> Developer mode -> Load unpacked
   -> choose ladanon_chrome_helper. The GUI displays its full path.
   Already installed? Reload that helper once after this update.
3. Leave Python running. Existing and new material AND formula tabs are saved.

CLICKABLE QUEUE
Double-click a row or choose Open selected. Open next needed opens the next
unopened pending page. Opened does not mean saved: capture must succeed first.
Priority: no usage data, partial usage data, other uncaptured materials, then
uncaptured formulas. Only known Ladanon detail links appear. Saved pages sort last.
Search material/CAS/URL, filter the queue, resize columns, or Refresh queue.

PROGRESS
Bars track needed usage pages, all known material pages, and all known detail
pages (materials + formulas). Existing valid saved pages count. New discoveries
can expand the denominator. Research/search links never inflate page coverage.
DB complete-usage coverage is separate: saving does not import/verify statistics.

CONSOLIDATED ARCHIVE
Output: tmp\ladanon_archive\ladanon_archive
Readable per-page folders: formulas__material__... / formulas__formula__...
Latest capture: capture.html, capture.txt, capture_tables.json, snapshot.json.
Original page_0001 snapshots, done.json and downloaded response JSON are kept.
The existing manifest is extended without discarding old entries or fields.
New folders also get page_0001.html/.txt, tables.json and done.json.
Root files: capture_log.jsonl, watcher_queue.csv, watcher_progress.json.
watcher_manual_links.json remembers manually assigned URLs.
Old captures from tmp\ladanon_material_pages are copied in on startup; their
original files are retained. Unchanged pages are skipped across restarts.

Helper scans on page load and every 30 seconds. Click its toolbar icon for an
immediate sweep. Badge shows saved count; OFF means Python is unavailable.
Challenge/empty pages are rejected. Only loaded page content is saved; no extra
remote pages or hidden API requests. Completed tabs close after Python confirms
their local files are saved; loading/failed pages stay open. The DB is unchanged.
No browser debugging mode or pip install is needed.

Close the watcher to stop.
Console: python watch_ladanon_tabs.py --console
Queue/progress report only: python watch_ladanon_tabs.py --report
