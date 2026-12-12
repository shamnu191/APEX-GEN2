"""Review or repair reciprocal pairing without transferring Factory history."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    status = commands.add_parser('status', help='Authenticated metadata diagnostics; no business or peer changes.')
    status.add_argument('--json', action='store_true', help='JSON is always emitted; retained for automation.')
    plan = commands.add_parser('plan', help='Create a signed, reviewable plan; do not apply it.')
    plan.add_argument('--admin-id', required=True, help='Permanent ID of the reviewing active Healthcare Administrator.')
    plan.add_argument('--reason', required=True)
    plan.add_argument('--file', required=True)
    apply = commands.add_parser('apply', help='Apply only the exact reviewed peer corrections, with durable audit.')
    apply.add_argument('--file', required=True)
    apply.add_argument('--confirm', required=True, help='SHA256 printed by plan after reviewing the complete file.')
    apply.add_argument('--approve-conflicts', action='store_true', help='Explicitly approve the old/new UUID changes in a conflicting-peer plan.')
    recover = commands.add_parser('recover-access', help='Retry existing pending access events, preserving event identities.')
    recover.add_argument('--limit', type=int, default=25)
    args = parser.parse_args()
    try:
        from apex_runtime.application import create_application
        from apex_runtime.pairing import PairingError, diagnose, create_plan, apply_plan, recover_access
        app = create_application({name: {'INTERCOMPANY_AUTODELIVER': False} for name in ('healthcare','life')})
        with app.applications['healthcare'].app_context():
            if args.command == 'status':
                result = diagnose()
                code = 0 if result['reciprocal'] else 2
            elif args.command == 'plan':
                result = create_plan(admin_id=args.admin_id, reason=args.reason)
                destination = Path(args.file).resolve()
                # Review files contain identities and an authenticated proof.
                # Never overwrite another review or place them in web assets.
                import os
                descriptor = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(descriptor, 'w', encoding='utf-8') as output:
                    json.dump(result, output, indent=2)
                    output.write('\n')
                result = {'review_file': str(destination), 'sha256': result['sha256'],
                          'operation_key': result['plan']['operation_key'], 'changes': result['plan']['changes'],
                          'conflicts_require_approval': result['conflicts_require_approval'],
                          'message': 'Review both database identities, peer changes and reason before apply. No peer was changed.'}
                code = 0
            elif args.command == 'apply':
                path = Path(args.file)
                if path.stat().st_size > 128 * 1024:
                    raise PairingError('The review file is too large.', 'review_invalid', 400)
                value = json.loads(path.read_text(encoding='utf-8-sig'))
                result = apply_plan(value, confirm=args.confirm, approve_conflicts=args.approve_conflicts)
                code = 0
            else:
                result = recover_access(limit=args.limit)
                code = 2 if result['pending'] or result['rejected'] else 0
        print(json.dumps(result, indent=2))
        return code
    except Exception as exc:
        # Never print SQL driver exceptions, database URLs, passwords or keys.
        safe = isinstance(exc, (ValueError, FileNotFoundError, FileExistsError))
        message = str(exc) if safe else ('Pairing diagnostics could not start. Check the configured connections, current migrations and application logs; no automatic repair was performed.')
        result = {'ok': False, 'code': getattr(exc, 'code', 'pairing_tool_failed'), 'message': message,
                  'details': getattr(exc, 'details', {})}
        print(json.dumps(result, indent=2), file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
