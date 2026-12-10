"""Read-only command-line search: python tools/query_ingredient_catalogue.py Hedione."""
import argparse
import json
import sqlite3
import sys
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from perfume_studio.services.ingredient_catalogue import search_catalogue


class ReadOnlyCatalogue:
    def __init__(self,path):
        self.conn=sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True)
        self.conn.row_factory=sqlite3.Row
    def query(self,sql,args=()):return self.conn.execute(sql,args).fetchall()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('name',nargs='?',default='')
    parser.add_argument('--cas',default='')
    parser.add_argument('--limit',type=int,default=20)
    parser.add_argument('--products',action='store_true',help='Show source-specific product details instead of the unified CAS view')
    args=parser.parse_args()
    db=ReadOnlyCatalogue(ROOT/'data/ingredient_catalogue.sqlite')
    try:
        if args.products:
            rows=search_catalogue(db,args.name,args.cas,args.limit)
        elif args.cas:
            rows=[dict(r) for r in db.query('SELECT CAS,IFRA,NAMES,Source FROM ingredients WHERE CAS=? LIMIT ?',(args.cas,args.limit))]
        elif args.name:
            term='%'+args.name+'%'
            rows=[dict(r) for r in db.query('SELECT CAS,IFRA,NAMES,Source FROM ingredients WHERE NAMES LIKE ? OR CAS LIKE ? ORDER BY CAS LIMIT ?',(term,term,args.limit))]
        else:
            rows=[dict(r) for r in db.query('SELECT CAS,IFRA,NAMES,Source FROM ingredients ORDER BY CAS LIMIT ?',(args.limit,))]
        print(json.dumps(rows,ensure_ascii=False,indent=2))
    finally:db.conn.close()


if __name__=='__main__':main()
