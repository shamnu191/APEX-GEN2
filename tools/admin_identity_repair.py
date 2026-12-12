"""Explicit same-person Administrator binding review. Trusted console operators only."""
import argparse
import json
import os
from pathlib import Path
import sys


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest='command',required=True)
    status=sub.add_parser('status'); status.add_argument('--admin-id',required=True)
    scope=status.add_mutually_exclusive_group(required=True)
    scope.add_argument('--all',action='store_true'); scope.add_argument('--user-id',action='append')
    plan=sub.add_parser('plan'); plan.add_argument('--admin-id',required=True)
    plan.add_argument('--binding',action='append',required=True,help='Exact shared:Life actor ID pair; repeat for each independently verified administrator.')
    plan.add_argument('--reason',required=True); plan.add_argument('--file',required=True)
    apply=sub.add_parser('apply'); apply.add_argument('--file',required=True); apply.add_argument('--confirm',required=True)
    apply.add_argument('--approve-same-person',action='store_true',required=True,
        help='Confirm independent evidence that every selected older Life actor and current shared Administrator are the same person.')
    args=parser.parse_args()
    try:
        from apex_runtime.application import create_application
        from apex_runtime import admin_identity_repair as repair
        app=create_application({name:{'INTERCOMPANY_AUTODELIVER':False} for name in ('healthcare','life')})
        with app.applications['healthcare'].app_context():
            if args.command=='status':
                selected=repair.active_admin_ids(args.admin_id) if args.all else args.user_id
                _,value=repair.inspect_status(args.admin_id,selected)
                result={'accounts':value['accounts'],'message':'Read-only review. Matching IDs and contact do not establish historical ownership. No accounts or grants changed.'}
            elif args.command=='plan':
                bundle=repair.create_plan(args.admin_id,args.binding,args.reason)
                path=Path(args.file).resolve()
                if any(part.lower() in ('static','templates','resources','uploads') for part in path.parts):
                    raise repair.IdentityConflict('Save the private review outside web-accessible assets.')
                fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
                with os.fdopen(fd,'w',encoding='utf-8') as f:
                    json.dump(bundle,f,indent=2);f.write('\n')
                result={'review_file':str(path),'sha256':bundle['sha256'],'operation_key':bundle['plan']['operation_key'],
                    'changes':bundle['plan']['changes'],'message':'No repair applied. Apply only after independently verifying each same-person Administrator binding. Existing accounts, grants and historical records will not be moved.'}
            else:
                path=Path(args.file)
                if path.stat().st_size>1024*1024: raise repair.IdentityConflict('Review file is too large.')
                result=repair.apply_plan(json.loads(path.read_text(encoding='utf-8-sig')),args.confirm,approve_same_person=args.approve_same_person)
        print(json.dumps(result,indent=2)); return 0
    except Exception as exc:
        from apex_runtime.identity_binding import IdentityConflict
        safe=isinstance(exc,(IdentityConflict,FileNotFoundError,FileExistsError)) or type(exc).__name__ in ('RemoteError','PairingError')
        print(json.dumps({'ok':False,'message':str(exc)[:1000] if safe else 'Administrator identity review could not complete. Inspect the application log. If apply was interrupted, retry the same private review file and digest.'},indent=2),file=sys.stderr)
        return 2


if __name__=='__main__':
    raise SystemExit(main())
