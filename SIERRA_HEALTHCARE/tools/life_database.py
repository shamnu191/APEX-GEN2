"""Compatibility entry point; each independent application migrates its own database."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from SIERRA_HEALTHCARE.app import create_app
from SIERRA_HEALTHCARE.app.federation import WORKSPACE
from SIERRA_HEALTHCARE.app.independent.database import local_status,verify_pair
import argparse
parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('command',choices=['migrate','verify','deliver']);parser.add_argument('--limit',type=int,default=50)
a=parser.parse_args();app=create_app()
with app.app_context():
    if a.command=='migrate':
        if WORKSPACE!='life':raise SystemExit('Use SIERRA_LIFE to migrate Life; use flask db upgrade here for Healthcare.')
        from flask_migrate import upgrade
        upgrade(directory='migrations_life');print('Life migrations applied to its verified target.')
    elif a.command=='verify':print(verify_pair())
    else:
        from SIERRA_HEALTHCARE.app.independent.integration import dispatch_pending
        print(dispatch_pending(max(1,min(a.limit,200))))
