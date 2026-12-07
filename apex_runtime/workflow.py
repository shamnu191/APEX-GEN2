"""Read-only workflow presentation. Every stage has independent evidence.

No status is inferred from its position, and no business records are written.
Line identifiers, not item names, define the completion denominator.
"""
from collections import defaultdict
from decimal import Decimal

STATES = {'completed','current','partial','pending','review','rejected','cancelled','returned','reopened','not_applicable'}


def number(value):
    result = Decimal(str(value or 0))
    return int(result) if result == int(result) else float(result)


def line(identity, label, required=0, completed=0, *, unit='PCS', applicable=True, **evidence):
    required, completed = max(0, number(required)), max(0, number(completed))
    return dict(id=str(identity), label=str(label), required=required, completed=completed,
                remaining=max(0, required-completed), unit=str(unit or 'PCS'), applicable=bool(applicable),
                state=('not_applicable' if not applicable else 'completed' if required > 0 and completed >= required else 'partial' if completed > 0 else 'pending'),
                **{k:str(v) if v is not None else None for k,v in evidence.items()})


def stage(key, label, rows=(), *, state=None, note=None, quantities=True, **evidence):
    rows = list(rows)
    # Duplicate physical sources must be aggregated by the provider, never count
    # the same logical PO line twice or conflate equal names on different lines.
    if len({r['id'] for r in rows}) != len(rows):
        raise ValueError('Workflow line identities must be unique within a stage.')
    active = [r for r in rows if r['applicable']]
    complete = sum(r['state'] == 'completed' for r in active)
    partial = sum(r['state'] == 'partial' for r in active)
    derived = 'not_applicable' if rows and not active else 'completed' if active and complete == len(active) else 'partial' if complete or partial else 'pending'
    state = state or derived
    if state not in STATES: raise ValueError('Unknown workflow display state.')
    groups = defaultdict(lambda: {'completed':0,'required':0,'remaining':0})
    if quantities:
        for row in active:
            for key_ in ('completed','required','remaining'): groups[row['unit']][key_] += row[key_]
    return dict(key=key, label=label, state=state, completed_lines=complete, total_lines=len(active),
                excluded_lines=len(rows)-len(active), partial_lines=partial,
                quantities=[dict(unit=u, **v) for u,v in sorted(groups.items())],
                note=note, show_quantities=bool(quantities), rows=rows, evidence={k:str(v) for k,v in evidence.items() if v is not None})



class StageAccumulator:
    """Exact stage totals with only one requested detail window kept in memory.

    Providers must feed each permanent line ID once, in deterministic order.
    This is a presentation projection; it never changes authoritative quantities.
    """
    def __init__(self, key, label, *, detail=False, page=1, page_size=40, state=None, **evidence):
        self.key, self.label, self.state, self.evidence = key, label, state, evidence
        self.page = max(1, int(page))
        self.start, self.end = (self.page-1)*page_size, self.page*page_size
        self.detail = detail
        self.rows = []
        self.total = self.active = self.completed = self.partial = 0
        self.groups = defaultdict(lambda: {'completed':0, 'required':0, 'remaining':0})

    def add(self, row):
        if self.detail and self.start <= self.total < self.end:
            self.rows.append(row)
        self.total += 1
        if not row['applicable']:
            return
        self.active += 1
        self.completed += row['state'] == 'completed'
        self.partial += row['state'] == 'partial'
        for key in ('completed','required','remaining'):
            self.groups[row['unit']][key] += row[key]

    def result(self):
        derived = ('not_applicable' if self.total and not self.active else
            'completed' if self.active and self.completed == self.active else
            'partial' if self.completed or self.partial else 'pending')
        result = stage(self.key, self.label, (), state=self.state or derived, **self.evidence)
        result.update(completed_lines=self.completed, total_lines=self.active,
            excluded_lines=self.total-self.active, partial_lines=self.partial,
            quantities=[dict(unit=unit, **values) for unit,values in sorted(self.groups.items())],
            rows=self.rows, _row_total=self.total, _row_page=self.page)
        return result


def workflow(kind, identity, reference, stages, *, note=None):
    return dict(schema=1, kind=kind, id=str(identity), reference=str(reference or identity),
                stages=stages, note=note)


def safe_output(value):
    """Keep BIGINT quantities exact when JSON is consumed by browser JavaScript."""
    if isinstance(value,dict):return {k:safe_output(v) for k,v in value.items()}
    if isinstance(value,list):return [safe_output(v) for v in value]
    if type(value) is int and abs(value)>9007199254740991:return str(value)
    return value


def public_view(value, *, detail_key=None, page=1, page_size=40):
    if detail_key:
        selected = next((s for s in value['stages'] if s['key'] == detail_key), None)
        if selected is None: return None
        page=max(1,int(page)); start=(page-1)*page_size
        total=selected.get('_row_total',len(selected['rows']))
        rows=selected['rows'] if selected.get('_row_page') == page else selected['rows'][start:start+page_size]
        return safe_output(dict(id=value['id'], kind=value['kind'], stage={k:v for k,v in selected.items() if k!='rows' and not k.startswith('_')},
                    rows=rows, page=page, total=total, pages=max(1,(total+page_size-1)//page_size)))
    return safe_output(dict(value, stages=[{k:v for k,v in s.items() if k!='rows' and not k.startswith('_')} for s in value['stages']]))
