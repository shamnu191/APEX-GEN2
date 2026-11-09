"""Existing Healthcare application commands with an explicit, fixed target.

Database upgrade/stamp/downgrade are deliberately not exposed here; use database.py.
"""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from apex_runtime.application import create_application
def main():
    if len(sys.argv)<2 or sys.argv[1] not in {'create-admin','delivery-request-expire-holds','email-outbox-dispatch','routes'}:
        print('Allowed: create-admin, delivery-request-expire-holds, email-outbox-dispatch, routes. Use tools/database.py for reviewed migrations.')
        return 2
    application=create_application()
    app=application.applications['healthcare']
    with app.app_context():app.cli.main(args=sys.argv[1:],prog_name='healthcare',standalone_mode=True)
    return 0
if __name__=='__main__':raise SystemExit(main())
