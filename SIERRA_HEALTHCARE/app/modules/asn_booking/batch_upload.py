"""Resolve Excel lots against live FEFO positions. Only confirmation creates allocations."""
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
    from ..items.stock_match import resolve
    from ..transfer_out.queries import product_source_scope
    matching = resolve(ids, lock=lock)
    physical = sorted({pk for members in matching.values() for pk in members})
    if lock:
        lock_fefo_sources(None, physical, ())
    stock = defaultdict(dict)
    # Temporary quantity buckets only. Instructions retain the exact PO ID
    # and every deduction retains the exact source position.
    pool = {i:min(members) if members else i for i,members in matching.items()}
    source_pool = {pk:pool[i] for i,members in matching.items() for pk in members}
    if not physical:
        return stock, pool
    source = product_source_scope(eligible_sources(None, physical), user).subquery()
    for row in db.session.execute(select(source).order_by(*source_order(source.c))).mappings():
        key = (source_pool[row['item_id']], row['batch'], str(row['mfg_date'] or ''), str(row['exp_date'] or ''))
        stock[key][int(row['allocation_id'])] = int(row['available_qty'])
    return stock, pool


def label(raw):
    return str(raw.get('batch') if raw.get('batch') is not None else '').strip()


def validate(user,groups,pending,by_id,errors,lock):
    if not pending:
        return
    stock, pool = _sources(user,{by_id[i].item_id for _,_,i in pending}, lock)
    batches = defaultdict(list)
    for key in stock:
        batches[key[:2]].append(key)
    demand = defaultdict(list)
    for raw,r,i in pending:
        asn=r['asn_number']
        line=by_id[i]
        try:
            dates = [parse(raw.get(k), k.upper(), True) for k in ('mfg','exp')]
            keys = [key for key in batches[(pool.get(line.item_id,line.item_id),r['batch'])] if all(
                d is None or key[pos]==d.isoformat() for pos,d in enumerate(dates,2))]
            if len(keys)>1:
                raise ValueError('Ambiguous batch. Specify MFG and EXP to identify one lot.')
            if not keys:
                if batches[(pool.get(line.item_id,line.item_id),r['batch'])]:
                    raise ValueError('MFG or EXP does not match eligible inventory.')
                keys=[(pool.get(line.item_id,line.item_id),r['batch'],*(str(v or '') for v in dates))]
            key=keys[0]
            if raw.get('_lot') and raw['_lot']!=[line.item_id,*key[1:]]:
                raise ValueError('The batch identity changed since preview.')
            raw['_lot']=[line.item_id,*key[1:]]
            if key[3] and groups[asn]['delivery_date'] and key[3]<groups[asn]['delivery_date']:
                raise ValueError('The batch expires before the delivery date.')
            r.update(mfg=key[2],exp=key[3])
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
        import hashlib
        # Use a fixed size snapshot even when many ASNs draw on the same lot.
        fingerprint=hashlib.sha256(json.dumps(list(stock[key].items())).encode()).hexdigest()
        for (name,i),q in totals.items():
            groups[name].setdefault('_plan',[]).append(dict(line=i,lot=[by_id[i].item_id,*key[1:]],qty=q))
            groups[name].setdefault('_available',[]).append(fingerprint)
            if lock:
                # This dictionary is created only during the locked server
                # validation. Share its remaining quantities across all ASNs
                # in this transaction. Never sign or return it to a browser.
                groups[name]['_locked_sources'] = (stock, pool)


def reserve(user,asn,bookings,*,plan=None,locked_sources=None):
    # Legacy New imports carried intentions. Never count a live allocation twice.
    if plan is None:
        if asn.status!='Approved' or not asn.batch_instructions:
            return
        from .editor import sources
        plan=outstanding(json.loads(asn.batch_instructions), bookings, sources)
    instructions=plan
    if not instructions:
        return
    stock,pool=locked_sources if locked_sources is not None else _sources(user,{p['lot'][0] for p in instructions},True)
    by_line={b.operations_entry_id:b for b in bookings}
    selected=defaultdict(Counter)
    for p in instructions:
        key=tuple(p['lot'])
        b=by_line.get(p['line'])
        if not b or b.item_id!=key[0] or (b.delivery_date and key[3]<str(b.delivery_date)):
            raise ValueError('Batch details changed or expired. Check the imported lines.')
        key=(pool.get(b.item_id,b.item_id),*key[1:])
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
            _reservation_capability=booking_services._EXCEL_RESERVATION,
            lines=[dict(allocation_id=aid,quantity=q) for aid,q in sorted(splits.items())])


def outstanding(plan, bookings, sources):
    """Subtract physical reservations from old, non-binding instructions."""
    left = Counter()
    for part in plan:
        left[(part['line'], tuple(part['lot']))] += int(part['qty'])
    for booking in bookings:
        for source in sources(booking):
            if source['status'] not in ('ACTIVE', 'CONSUMED'):
                continue
            key = (booking.operations_entry_id, (int(source['item_id']), source['batch'],
                   source['mfg'] or '', source['exp'] or ''))
            left[key] -= source['original_quantity']
            if left[key] < 0:
                raise ValueError('Saved reservations differ from the imported batches. Review the ASN before approval.')
    return [dict(line=line, lot=list(lot), qty=qty) for (line,lot),qty in left.items() if qty]


def compare_split(rows, actual, *, allow_extra=False):
    """A saved reservation is checked by identity, never against free stock."""
    wanted = Counter()
    for raw in rows:
        if not label(raw):
            continue
        mfg, exp = (parse(raw.get(k), k.upper(), True) for k in ('mfg','exp'))
        matches = [lot for lot in actual if lot[1] == label(raw) and
                   (not mfg or str(mfg)==lot[2]) and (not exp or str(exp)==lot[3])]
        if allow_extra and not matches and all(lot[1]!=label(raw) for lot in actual):
            raw['_append_lot']=True
            continue
        if len(matches)!=1:
            raise ValueError('The saved batch split differs or is ambiguous. Check Batch Number, MFG and EXP.')
        lot = matches[0]
        raw['mfg'], raw['exp'] = lot[2:]
        wanted[lot] += raw['_qty']
    if wanted!=actual:
        raise ValueError('The supplied split does not match the saved batch quantities. Use the ASN editor.')

