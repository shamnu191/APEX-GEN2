"""Explicit administrator full-backup verification. Never executes a reset."""
from __future__ import annotations
import argparse
from getpass import getpass
import json
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def main(argv=None):
    parser = argparse.ArgumentParser(description='Create and restore-verify one complete Healthcare backup for an explicitly reviewed reset mode. This command never resets source data.')
    parser.add_argument('--mode', required=True, choices=['INVENTORY_ONLY', 'COMPLETE_OPERATIONS'])
    parser.add_argument('--admin-id', required=True, type=int)
    parser.add_argument('--snapshot-digest', required=True)
    parser.add_argument('--confirm-restore-database', required=True,
        help='Exact empty loopback apex_restore_* database configured in INVENTORY_RESET_RESTORE_DATABASE_URL.')
    parser.add_argument('--pg-bin', help='Directory containing compatible pg_dump and pg_restore executables.')
    args = parser.parse_args(argv)
    try:
        from apex_runtime.database import workspace_app
        app = workspace_app('healthcare')
        from SIERRA_HEALTHCARE.app.modules.inventory_reset.backup_verification import create_verified_backup
        from SIERRA_HEALTHCARE.app.modules.inventory_reset.backup import BackupVerificationError
        password = getpass('Current central administrator password (not stored): ')
        with app.app_context():
            result = create_verified_backup(mode=args.mode, actor_id=args.admin_id, password=password,
                expected_digest=args.snapshot_digest,
                restore_database_url=os.getenv('INVENTORY_RESET_RESTORE_DATABASE_URL', ''),
                expected_restore_database=args.confirm_restore_database, pg_bin=args.pg_bin,
                progress=lambda value: print(value, flush=True))
        print(json.dumps(result, indent=2))
        return 0
    except KeyboardInterrupt:
        print('STOP: Verification cancelled. No reset was executed.', file=sys.stderr)
        return 130
    except Exception as exc:
        message = str(exc) if type(exc).__name__ == 'BackupVerificationError' else 'Backup configuration or verification failed. Credentials and driver details were not printed. No reset was executed.'
        print('STOP: ' + message, file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
