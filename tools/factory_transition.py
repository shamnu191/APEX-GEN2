"""Run from the application root; preview is read-only and apply is explicit."""
import argparse,json,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from apex_runtime.application import create_application
from apex_runtime.configuration import database_url
from apex_runtime.transition_support import coordinator

def main():
    p=argparse.ArgumentParser(description='Reviewed, non-destructive Factory transition between the two configured databases.')
    p.add_argument('command',choices=['audit','plan','validate','apply','retry','verify'])
    p.add_argument('--file');p.add_argument('--confirm');p.add_argument('--allow-remote',action='store_true')
    a=p.parse_args()
    try:
        application=create_application({w:{'INTERCOMPANY_AUTODELIVER':False} for w in ('healthcare','life')})
        with coordinator(application):
            from apex_runtime.transition import build_plan,apply_plan,verify_and_finish,_validate_manifest
            from apex_runtime.transition_support import preserve_history
            if a.command in {'audit','plan'}:
                result=build_plan()
                if a.command=='plan':
                    if not a.file:p.error('plan requires --file')
                    with Path(a.file).open('x',encoding='utf-8') as f:json.dump(result,f,indent=2)
                plan=result['plan']
                print(json.dumps({k:v for k,v in plan.items() if k not in {'orders','factory_identities','history'}},indent=2))
                print('History:',json.dumps(plan['history']['counts']))
                print('Review all records and dependencies in:',a.file or 'the plan file generated with plan --file')
            else:
                if not a.file:p.error('This command requires --file')
                result=json.loads(Path(a.file).read_text(encoding='utf-8'));plan=_validate_manifest(result)
                if a.command in {'apply','retry','verify'}:
                    if any(database_url(w).host not in {'localhost','127.0.0.1','::1'} for w in ('healthcare','life')) and not a.allow_remote:
                        raise ValueError('Remote writes disabled; use --allow-remote only during separately authorized maintenance.')
                    if a.confirm!=plan['digest']:raise ValueError('Explicit --confirm must match the reviewed plan digest.')
                if a.command=='apply':result=apply_plan(result,a.confirm)
                elif a.command=='retry':
                    from SIERRA_HEALTHCARE.app.independent.integration import dispatch_pending
                    for _ in range(max(1,(len(plan['orders'])+199)//200)):
                        outcome=dispatch_pending(limit=200)
                        if outcome['failed']:raise ValueError('Delivery still failed; inspect Intercompany Delivery and correct the reported cause.')
                    preserve_history(plan);result=verify_and_finish(result)
                elif a.command=='verify':result=verify_and_finish(result)
                else:
                    fresh=build_plan()
                    if fresh['plan']['digest']!=plan['digest']:raise ValueError('Plan is stale; create and review a new plan before apply.')
                    result={'valid':True,'digest':plan['digest'],'writes':False}
                print(json.dumps(result,indent=2))
        return 0
    except Exception as exc:
        from sqlalchemy.exc import SQLAlchemyError
        print('STOP:',('Database check failed ('+type(exc).__name__+'); inspect configuration without resetting data.') if isinstance(exc,SQLAlchemyError) else str(exc),file=sys.stderr)
        return 1
if __name__=='__main__':raise SystemExit(main())
