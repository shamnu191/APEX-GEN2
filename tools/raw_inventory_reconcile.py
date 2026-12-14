"""Review canonical Sierra Life raw Inventory trace identities; never stock quantities."""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command',choices=('status','apply'))
    parser.add_argument('--admin-id',type=int,required=True,
        help='Permanent Sierra Life actor ID mapped to a currently authorized shared Administrator')
    parser.add_argument('--position-id',type=int,action='append')
    parser.add_argument('--after-id',type=int,default=0)
    parser.add_argument('--limit',type=int,default=200)
    parser.add_argument('--confirm',help='Exact SHA256 returned by status for the selected position IDs')
    parser.add_argument('--reason')
    args=parser.parse_args()
    from apex_runtime.application import create_application
    from SIERRA_LIFE.app.extensions import db
    from SIERRA_LIFE.app.core.models import User
    from SIERRA_LIFE.app.modules.flow.raw_inventory_reconcile import inspect_positions,decision,snapshot,apply_rows
    from sqlalchemy import text
    app=create_application({name:{'INTERCOMPANY_AUTODELIVER':False} for name in ('healthcare','life')}).applications['life']
    with app.app_context():
        user=db.session.get(User,args.admin_id)
        from SIERRA_LIFE.app.federation.identity import canonical_access_state
        access=canonical_access_state(user) if user and user.is_active and user.access_status=='ACTIVE' else {}
        if not (access.get('active') and access.get('admin') and access.get('life')):
            raise ValueError('A currently authorized shared Administrator with Sierra Life access is required for this review.')
        if args.command=='apply':
            if not args.position_id or len(args.position_id)>1000 or not args.reason or not args.reason.strip() or len(args.reason)>2000:
                raise ValueError('Apply requires exact reviewed --position-id values and a meaningful --reason (up to 2000 characters).')
            db.session.execute(text('SELECT pg_advisory_xact_lock(309110)'))
            # Same permanent rows are locked before repeating the evidence check.
            db.session.execute(text('SELECT id FROM inventory_receipt_locations WHERE id=ANY(CAST(:ids AS bigint[])) ORDER BY id FOR UPDATE'),{'ids':sorted(set(args.position_id))})
        rows=inspect_positions(db.session.connection(),ids=args.position_id,
            after_id=0 if args.position_id else args.after_id,limit=1000 if args.position_id else args.limit)
        digest=snapshot(rows)
        if args.command=='apply':
            if len(rows)!=len(set(args.position_id)) or args.confirm!=digest:
                raise ValueError('The reviewed Inventory evidence changed or the selected IDs differ. Run status for these exact position IDs again; no change was applied.')
            result=apply_rows(db.session.connection(),rows,actor_id=user.id,reason=args.reason.strip())
            if result['affected_item_ids']:
                from SIERRA_LIFE.app.modules.flow.materials import reconcile
                reconcile(material_ids=result['affected_item_ids'])
            db.session.commit()
            result.update(message='Safe trace corrections applied. Quantities, ownership, genuine holds and audit history preserved.')
        else:
            result=dict(sha256=digest,next_after_id=str(rows[-1]['allocation_id']) if rows else None,
                positions=[dict(position_id=str(r['allocation_id']),receipt_id=str(r['receipt_id']),
                    trace_id=str(r['lot_id']) if r['lot_id'] else None,item_id=str(r['item_id']),
                    inventory_ref=r['inventory_ref'],current_status=r['status'],owner=r['owner'],
                    current_flag=r['stock_issue_status'],decision=decision(r)) for r in rows],
                message='Read-only review. Apply only exact reviewed permanent position IDs; this tool cannot override ownership, Quality restrictions or real flags.')
            db.session.rollback()
        print(json.dumps(result,indent=2,default=str))
    return 0


if __name__=='__main__':
    try:
        raise SystemExit(main())
    except ValueError as exc:
        print(json.dumps({'ok':False,'message':str(exc)},indent=2),file=sys.stderr)
        raise SystemExit(2)
