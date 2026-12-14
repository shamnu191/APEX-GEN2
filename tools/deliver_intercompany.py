"""Explicit bounded recovery worker. Does not create orders or bypass validation."""
import argparse,importlib,json,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from apex_runtime.application import create_application,PACKAGES
def main():
    p=argparse.ArgumentParser();p.add_argument('source',choices=['healthcare','life'])
    p.add_argument('--limit',type=int,default=50);a=p.parse_args()
    if not 1<=a.limit<=200:p.error('--limit must be between 1 and 200')
    app=create_application({w:{'INTERCOMPANY_AUTODELIVER':False} for w in ('healthcare','life')})
    with app.applications[a.source].app_context():
        result=importlib.import_module(PACKAGES[a.source]+'.independent.integration').dispatch_pending(limit=a.limit, manual=True)
    print(json.dumps(result));return 1 if result['failed'] else 0
if __name__=='__main__':raise SystemExit(main())
