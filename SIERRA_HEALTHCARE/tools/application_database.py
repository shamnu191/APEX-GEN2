"""Read-only identity and own-lineage migration check."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from SIERRA_HEALTHCARE.app import create_app
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.federation import WORKSPACE
from SIERRA_HEALTHCARE.app.independent.database import local_status
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text
app=create_app()
try:
    with app.app_context():
        info=local_status();directory=Path(__file__).resolve().parents[1]/('migrations_life' if WORKSPACE=='life' else 'migrations')
        cfg=Config();cfg.set_main_option('script_location',str(directory));heads=ScriptDirectory.from_config(cfg).get_heads()
        current=list(db.session.scalars(text('select version_num from '+('alembic_version_life' if WORKSPACE=='life' else 'alembic_version'))))
        print(WORKSPACE,info['database'],'| database:',','.join(current),'| source:',','.join(heads))
        if set(current)!=set(heads):
            print('Pending migrations: run MIGRATE_LOCAL.bat in this application folder, then retry.');raise SystemExit(3)
        print('Database target and migration head verified. No records changed.')
except SystemExit:raise
except Exception as exc:
    print('Database setup check stopped:',type(exc).__name__)
    print('Verify this application owns the configured database and run its migrations. Credentials were not printed.')
    raise SystemExit(1)
