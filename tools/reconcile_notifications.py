"""Resume existing notification action state after a reviewed schema upgrade.

This maintenance command writes only the selected workspace's Notification
state and existing User checkpoint. It never runs from a web request, copies
business transactions, or sends historical emails.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('workspace', choices=('healthcare', 'life'))
    parser.add_argument('--batch-size', type=int, default=100,
                        help='Maximum source IDs per committed batch (1–500).')
    args = parser.parse_args(argv)
    if not 1 <= args.batch_size <= 500:
        parser.error('--batch-size must be between 1 and 500.')
    try:
        from apex_runtime.database import status
        from apex_runtime.application import create_application
        from apex_runtime.notification_state import reconcile_pending_batch

        # Identity/authorization reconciliation must use the same signed,
        # in-process Healthcare <-> Life transport as the web runtime.
        # A standalone workspace_app has APEX_COMBINED enabled but no
        # transport, so Life's central identity lookup fails offline.
        combined = create_application(overrides={
            'healthcare': {'INTERCOMPANY_AUTODELIVER': False},
            'life': {'INTERCOMPANY_AUTODELIVER': False},
        })
        app = combined.applications[args.workspace]
        report = status(args.workspace, app=app)
        if not report.get('schema_ready'):
            raise RuntimeError('The selected workspace must pass its schema check before notification reconciliation.')
        totals = {'workspace': args.workspace, 'batches': 0, 'sources': 0,
                  'changes': 0, 'completed_users': 0, 'complete': False}
        stalled = 0
        with app.app_context():
            while True:
                result = reconcile_pending_batch(workspace=args.workspace,
                    source_limit=args.batch_size, user_limit=1, include_dates=False)
                totals['batches'] += 1
                for key in ('sources', 'changes', 'completed_users'):
                    totals[key] += int(result[key])
                if result['complete']:
                    totals['complete'] = True
                    break
                if not result['users']:
                    stalled += 1
                    if stalled >= 20:
                        raise RuntimeError('Notification reconciliation is locked by another transaction. Its committed checkpoint is preserved; rerun after that transaction finishes.')
                    time.sleep(0.5)
                else:
                    stalled = 0
        print(json.dumps(totals, indent=2))
        return 0
    except Exception as exc:
        # Driver errors can contain connection strings or business parameters.
        # Keep deployment output useful without disclosing either.
        message = str(exc) if type(exc) is RuntimeError and '://' not in str(exc) else type(exc).__name__
        print(f'STOP: {args.workspace} notification reconciliation stopped ({message}). '
              'Committed checkpoints are preserved; no historical email was sent.', file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
