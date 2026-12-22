"""Batch intentions are not reservations. Resolve against the live FEFO source projection."""
from collections import defaultdict, Counter
import json
from apex_runtime.business_dates import parse
from ..operations import booking_services
from sqlalchemy import select
from ...extensions import db
from ...core.delivery_cost_access import item_cost_visibility_predicate
from ..items.models import Item
from ..inventory.models import InventoryReceipt
from ..operations_stock_holdings.queries import lock_fefo_sources, eligible_sources, source_order
from .access import require_action


def _sources(user, ids, lock):
    require_action(user, 'allocate')
    if lock:
        lock_fefo_sources(None, sorted(ids), ())
    stock = defaultdict(dict)
    # Operations ASN allocators use all active Healthcare warehouses. Respect narrower
    # assignments as well on profiles carrying an explicit warehouse list.
    allowed = getattr(user,'warehouse_ids',None)
    source=eligible_sources(None,sorted(ids)).where(item_cost_visibility_predicate(user)).add_columns(
        InventoryReceipt.stock_uom.label('receipt_unit'),Item.stock_uom.label('item_unit')).subquery()
    from ..items.excel_units import valid_labels
    rows = db.session.execute(select(source).order_by(*source_order(source.c))).mappings().all()
    aliases = valid_labels({(r['item_id'], r['receipt_unit'], r['item_unit']) for r in rows})
    for row in rows:
        if ((row['receipt_unit'] or row['item_unit'] or 'H87') != (row['item_unit'] or 'H87')
                and (row['item_id'], row['receipt_unit'], row['item_unit']) not in aliases):
            continue
        if allowed is not None and row['warehouse_id'] not in allowed:
            continue
        key = (row['item_id'], row['batch'], str(row['mfg_date'] or ''), str(row['exp_date'] or ''))
        stock[key][int(row['allocation_id'])] = int(row['available_qty'])
    return stock


def label(raw):
    return str(raw.get('batch') if raw.get('batch') is not None else '').strip()


def validate(user,groups,results,lines,errors,lock):
    pending = []
    for (raw,line),r in zip(lines,results):
        if not r['ok']:
            continue
        batch = label(raw)
        r.update(batch=batch,mfg=raw.get('mfg'),exp=raw.get('exp'))
        if not batch:
            if any(raw.get(k) is not None and str(raw[k]).strip() for k in ('mfg','exp')):
                errors[r['asn_number']].append(f"Row {r['row']} needs a Batch Number for MFG or EXP.")
            continue
        if not getattr(line,'item_id',None):
            errors[r['asn_number']].append('The PO item is unavailable.')
            continue
        if groups[r['asn_number']].get('_existing_id') is None:
            pending.append((raw,r,r['_line_id']))
    if not pending:
        return
    by_id = {line.id:line for _,line in lines if hasattr(line,'id')}
    stock = _sources(user,{by_id[i].item_id for _,_,i in pending}, lock)
    batches = defaultdict(list)
    for key in stock:
        batches[key[:2]].append(key)
    demand = defaultdict(list)
    for raw,r,i in pending:
        asn=r['asn_number']
        line=by_id[i]
        try:
            dates = [parse(raw.get(k), k.upper(), True) for k in ('mfg','exp')]
            keys = [key for key in batches[(line.item_id,r['batch'])] if all(
                d is None or key[pos]==d.isoformat() for pos,d in enumerate(dates,2))]
            if len(keys)>1:
                raise ValueError('Ambiguous batch. Specify MFG and EXP to identify one lot.')
            if not keys:
                if batches[(line.item_id,r['batch'])]:
                    raise ValueError('MFG or EXP does not match eligible inventory.')
                keys=[(line.item_id,r['batch'],*(str(v or '') for v in dates))]
            key=keys[0]
            if raw.get('_lot') and raw['_lot']!=list(key):
                raise ValueError('The batch identity changed since preview.')
            raw['_lot']=list(key)
            if key[3] and groups[asn]['delivery_date'] and key[3]<groups[asn]['delivery_date']:
                raise ValueError('The batch expires before the delivery date.')
            r.update(mfg=key[2],exp=key[3],message='Selected · unreserved until approval' if groups[asn]['status']=='New' else 'Reserve on import')
            demand[key].append(r)
        except ValueError as exc:
            errors[asn].append(f"Row {r['row']} · {asn} · {r['batch']} · {exc}")
    for key,entries in demand.items():
        available=sum(stock[key].values())
        requested=sum(r['quantity'] for r in entries)
        if requested>available:
            details=', '.join(f"{r['row']} ({r['asn_number']}, {r['po_number']}/{r['line_number']})" for r in entries)
            msg=(f"Excel rows {details} · {entries[0]['item']} · batch {key[1]} · combined requested {requested}, "
                 f"available {available}, shortage {requested-available}.")
            for asn in {r['asn_number'] for r in entries}:
                errors[asn].append(msg)
            continue
        totals=Counter()
        for r in entries:
            totals[r['asn_number'],r['_line_id']]+=r['quantity']
        for (name,i),q in totals.items():
            groups[name].setdefault('_plan',[]).append(dict(line=i,lot=list(key),qty=q))


def check_existing(existing,rows,bookings):
    if not any(label(raw) for raw in rows):
        return
    plan=json.loads(existing.batch_instructions or '[]')
    actual=Counter()
    for part in plan:
        actual[part['line'],*part['lot'][1:]]+=part['qty']
    if not plan:
        from .editor import sources
        for b in bookings:
            for s in sources(b):
                if s['status'] in ('ACTIVE','CONSUMED'):
                    actual[b.operations_entry_id,s['batch'],s['mfg'] or '',s['exp'] or '']+=s['original_quantity']
    wanted=Counter()
    for raw in rows:
        if label(raw):
            m,e=[parse(raw.get(k),k.upper(),True) for k in ('mfg','exp')]
            matches=[k for k in actual if k[:2]==(raw['_po_line'],label(raw)) and
                     (not m or k[2]==str(m)) and (not e or k[3]==str(e))]
            if len(matches)!=1:
                raise ValueError('The existing batch split differs or needs MFG and EXP. Use the ASN editor.')
            raw['mfg'],raw['exp']=matches[0][2:]
            wanted[matches[0]]+=int(raw['_qty'])
    if wanted!=actual:
        raise ValueError('Batch quantities cannot be changed by re-upload.')


def reserve(user,asn,bookings):
    if asn.status!='Approved' or not asn.batch_instructions:
        return
    instructions=json.loads(asn.batch_instructions)
    stock=_sources(user,{p['lot'][0] for p in instructions},True)
    by_line={b.operations_entry_id:b for b in bookings}
    selected=defaultdict(Counter)
    for p in instructions:
        key=tuple(p['lot'])
        b=by_line.get(p['line'])
        if not b or b.item_id!=key[0] or (b.delivery_date and key[3]<str(b.delivery_date)):
            raise ValueError('Batch details changed or expired. Check the imported lines.')
        needed=p['qty']
        for aid,available in stock[key].items():
            take=min(needed,available)
            if take:
                selected[b.id][aid]+=take
                stock[key][aid]-=take
                needed-=take
            if not needed:break
        if needed:
            raise ValueError(f'{asn.asn_number} · batch {key[1]} · requested {p["qty"]}, available {p["qty"]-needed}, shortage {needed}.')
    for bid,splits in sorted(selected.items()):
        booking_services.allocate_booking_stock(booking_id=bid,actor_id=user.id,allow_partial=True,
            lines=[dict(allocation_id=aid,quantity=q) for aid,q in sorted(splits.items())])

