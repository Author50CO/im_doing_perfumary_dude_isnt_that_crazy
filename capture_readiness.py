"""Validate rendered Ladanon content, independently of browser load events."""
import re
from html.parser import HTMLParser

LOADING=re.compile(r'(?im)^\s*(?:loading(?:[.\u2026\s].*)?|please wait\b.*|calculating\b.*)\s*$')
BLOCKED=re.compile(r'verify (?:that )?you are human|checking your browser|just a moment|access denied|enable javascript and cookies to continue|page not found|material not found|formula not found',re.I)


class Content(HTMLParser):
    def __init__(self):
        super().__init__();self.headings=[];self.heading=None;self.tables=[];self.table=None;self.row=None;self.cell=None;self.skip=0;self.text=[]
    def handle_starttag(self,tag,attrs):
        if tag in ('script','style'):self.skip+=1
        if self.skip:return
        if tag=='h1':self.heading=[]
        elif tag=='table':self.table=[]
        elif tag=='tr' and self.table is not None:self.row=[]
        elif tag in ('td','th') and self.row is not None:self.cell=[]
    def handle_data(self,data):
        if self.skip:return
        self.text.append(data)
        if self.heading is not None:self.heading.append(data)
        if self.cell is not None:self.cell.append(data)
    def handle_endtag(self,tag):
        if tag in ('script','style'):self.skip=max(0,self.skip-1);return
        if self.skip:return
        if tag=='h1' and self.heading is not None:self.headings.append(' '.join(''.join(self.heading).split()));self.heading=None
        elif tag in ('td','th') and self.cell is not None:self.row.append(' '.join(''.join(self.cell).split()));self.cell=None
        elif tag=='tr' and self.row is not None:self.table.append(self.row);self.row=None
        elif tag=='table' and self.table is not None:self.tables.append(self.table);self.table=None


def inspect_capture(item):
    parser=Content();parser.feed(item.get('html',''))
    text=item.get('content_text') or item.get('text') or '\n'.join(parser.text)
    main=re.split(r'(?m)^ABOUT\s*$',text,1)[0]
    result=dict(ready=False,reason='',kind='material' if '/material/' in item.get('url','') else 'formula')
    if BLOCKED.search(main[:2500]):result['reason']='Challenge, access error or missing page';return result
    if LOADING.search(main):result['reason']='Loading placeholder is still visible';return result
    if not any(h.strip() for h in parser.headings):result['reason']='Material/formula heading has not rendered';return result
    if item.get('readiness',{}).get('ready') is False:result['reason']='Browser reports content still loading';return result
    if result['kind']=='material':
        if re.search(r'FUNCTIONAL MATERIAL|no dose statistics',main,re.I):
            result.update(ready=True,reason='Loaded functional material; dose statistics are not applicable',statistics='not applicable');return result
        if re.search(r'not used in any formulas|no formulas (?:found|yet|use)|not (?:yet )?used in (?:the |any )?(?:formula|perfume)',main,re.I):
            result.update(ready=True,reason='Loaded material explicitly reports no formula data',statistics='explicitly absent');return result
        median=re.search(r'TYPICAL\s*\(MEDIAN\)\s*([\d.,]+)\s*%',main,re.I)
        mean=re.search(r'AVERAGE\s*\(MEAN\)\s*([\d.,]+)\s*%',main,re.I)
        span=re.search(r'FULL SPAN\s*\(MIN\s*[-\u2013\u2014]\s*MAX\)\s*([\d.,]+)\s*%\s*[-\u2013\u2014]\s*([\d.,]+)\s*%',main,re.I)
        if not (median and mean and span):result['reason']='Waiting for median, average and min/max values';return result
        result.update(ready=True,reason='Rendered usage statistics present',statistics='present');return result
    tables=item.get('tables') or parser.tables
    for table in tables:
        if not isinstance(table,list) or len(table)<2:continue
        header=[str(x).strip().lower() for x in table[0]]
        if not any('material' in x or 'ingredient' in x for x in header):continue
        amounts=[i for i,h in enumerate(header) if re.search(r'parts|weight|amount|quantity|ppt|dose',h)]
        if not amounts:continue
        rows=[r for r in table[1:] if isinstance(r,list) and r and str(r[0]).strip() and not re.match(r'^(?:(?:formula|grand)\s+)?(?:totals?|sum)\b',str(r[0]),re.I)]
        if rows and all(any(i<len(row) and re.search(r'\d|\btr(?:ace)?\b',str(row[i]),re.I) for i in amounts) for row in rows):
            result.update(ready=True,reason='Rendered ingredient table has quantities',ingredient_rows=len(rows));return result
    result['reason']='Formula ingredient rows/quantities have not rendered';return result
