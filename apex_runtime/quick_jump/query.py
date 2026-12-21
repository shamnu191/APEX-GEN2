"""Two bounded projections: indexed key probes, then permission-scoped identity sets.

Each edge starts at a permanent key. The direction matters: finding the parent
of a matched line must never bring in the parent's unrelated children.
"""
from collections import defaultdict
import re
from flask import has_request_context, request
from sqlalchemy import text
from apex_runtime.submodule_access import endpoint_context
from .catalog import sources
from .targets import targets, DETAIL_FIELDS
from .scope import Scope
from . import links


class Query:
    def __init__(self,w,user,needle):
        self.w=w
        self.life=w=='life'
        if not self.life and has_request_context():
            # Native register scopes may consult the same supervisor's team
            # repeatedly. Share that membership only inside this HTTP request.
            request.environ.setdefault('apex.quick_jump.sales_reports', {})
        self.scope=Scope(w,user)
        self.db=self.scope.db
        self.params={'needle':needle}
        self.targets=targets(w)
        self.parts={}
        self.scopes={}
        self.joins={}
        self.filters={}
        self.direct={}
        self.results=defaultdict(list)
        self.hit={}

    def cte(self,sql):
        if sql not in self.parts:
            self.parts[sql]='j'+str(len(self.parts))
        return self.parts[sql]

    def combine(self,*sets):
        unique=list(dict.fromkeys(x for x in sets if x))
        if len(unique)<2:
            return next(iter(unique),None)
        return self.cte(' UNION '.join('SELECT id FROM '+x for x in unique))

    def via(self,src,table,fk,out='id',where=''):
        if not src:
            return None
        self.joins[table,fk]=True
        return self.cte(f'SELECT DISTINCT t.{out} AS id FROM {table} t JOIN {src} s '
                        f'ON s.id=t.{fk} WHERE t.{out} IS NOT NULL'+(' AND '+where if where else ''))

    def allow(self,key,src):
        if not src:
            return None
        tag=(key,src)
        if tag in self.filters:
            return self.filters[tag]
        if key not in self.scopes:
            dest=self.targets[key]
            if not self.scope.allowed(dest.endpoint):
                self.scopes[key]=False
            else:
                with endpoint_context(self.w,dest.endpoint):
                    gate=self.scope.predicate(key,dest.table)
                    # SQL projections do not inherit ORM loader criteria. Repeat
                    # Life's customer-order boundary for every purchasing target.
                    if self.life and not dest.endpoint.startswith(('factory.','flow.')):
                        table=self.scope.tables.get(dest.table)
                        field=('id' if dest.table=='purchase_orders' else
                               'purchase_order_id' if table is not None and 'purchase_order_id' in table.c else None)
                        if field:
                            owned=(f'SELECT a.id FROM {dest.table} a WHERE NOT EXISTS '
                                f'(SELECT 1 FROM life_customer_orders c WHERE c.purchase_order_id=a.{field})')
                            gate=owned+(' AND a.id IN ('+gate+')' if gate else '')
                    self.scopes[key]=gate
        gate=self.scopes[key]
        if key=='shipping' and gate:
            gate=gate.replace('jump_batch_candidates',src)
        value=(None if gate is False else src if gate is None else
               self.cte(f'SELECT id FROM {src} WHERE id IN ({gate})'))
        self.filters[tag]=value
        return value

    def lines(self,source,asn=False):
        if not source:
            return None
        role='asn_line' if asn else 'line'
        if role not in self.scopes:
            with endpoint_context(self.w,'asn_booking.index' if asn else 'operations.order_tracking'):
                self.scopes[role]=self.scope.predicate(role,'operations_order_lines')
        guard=self.scopes[role]
        return self.cte(f'SELECT id FROM {source} WHERE id IN ({guard})') if guard else source

    def add(self,key,*sets):
        self.results[key].extend(s for s in sets if s)

    def probe(self):
        specs=sources(self.w)
        sql=' UNION ALL '.join(f"SELECT '{s.key}' WHERE EXISTS (SELECT 1 FROM {s.table} WHERE {s.match()})"
                               for s in specs)
        hits=set(self.db.session.scalars(text(sql),self.params))
        incoming=defaultdict(list)
        # Item-level suffixes take precedence over legacy child labels. A
        # child can represent more than one current commercial line.
        if self.life and 'line_ref' in hits:
            hits.discard('child')
        for s in specs:
            if s.key not in hits:
                continue
            source=self.cte(f'SELECT DISTINCT {s.owner} AS id FROM {s.table} WHERE {s.match()} AND {s.owner} IS NOT NULL')
            if s.bridge:
                source=self.via(source,*s.bridge)
            incoming[s.kind].append(source)
        if self.life:
            for prefix,node,table in [('PRD-D','direct','flow_direct_order'),('PRD-','prod','flow_production_order'),('FW-','work','flow_work')]:
                match=re.fullmatch(prefix+'([1-9][0-9]{0,18})',self.params['needle'].upper())
                if match and int(match[1])<2**63:
                    self.params['virtual']=int(match[1])
                    incoming[node].append(self.cte(f'SELECT id FROM {table} WHERE id=:virtual'))
        self.hit={k:self.combine(*parts) for k,parts in incoming.items()}
        if not self.hit:
            return
        for dest in self.targets.values():
            src=self.hit.get(dest.node)
            if src:
                self.direct[dest.key]=src
                self.add(dest.key,src)
        links.expand(self)

    def records(self,endpoint=None):
        output=[]
        for k,parts in self.results.items():
            dest=self.targets[k]
            if endpoint and dest.endpoint!=endpoint:
                continue
            source=self.allow(k,self.combine(*parts))
            if not source:
                continue
            direct=self.direct.get(k)
            exact=f's.id IN (SELECT id FROM {direct})' if direct else 'false'
            output.append(f"SELECT '{dest.endpoint}' dest,'{k}' kind,s.id,{exact} direct FROM {source} s")
        if not output:
            return None
        # Discard unreferenced branches, including denied destination sets.
        body=' UNION ALL '.join(output)
        used=set(re.findall(r'\bj[0-9]+\b',body))
        ctes=[]
        for sql,alias in reversed(list(self.parts.items())):
            if alias in used:
                ctes.append(f'{alias} AS MATERIALIZED ({sql})')
                used.update(re.findall(r'\bj[0-9]+\b',sql))
        return 'WITH '+',\n'.join(reversed(ctes))+', matches AS ('+body+') '

    def summary(self):
        sql=self.records()
        if sql:
            return self.db.session.execute(text(sql+
                'SELECT dest, min(kind), count(*), bool_or(direct) FROM matches GROUP BY dest'),self.params).all()
        return []

    def page(self,endpoint,page,chosen=None):
        sql=self.records(endpoint)
        if not sql:
            return [],0
        branches=[]
        for k,dest in self.targets.items():
            if dest.endpoint!=endpoint or not self.results.get(k):
                continue
            label=dest.label if '(' in dest.label or '||' in dest.label else 't.'+dest.label
            status='t.'+dest.status+'::text' if dest.status else "''"
            fields=DETAIL_FIELDS.get(k,'').split()
            details=','.join(f"'{name}',t.{name}" for name in fields)
            branches.append(f"""SELECT p.*,jsonb_build_object({details}) AS attributes, coalesce(nullif(({label})::text,''),'#'||t.id) AS ref,
                {status} AS state FROM picked p JOIN {dest.table} t ON t.id=p.id WHERE p.kind='{k}'""")
        order=' ORDER BY direct DESC,kind,id DESC'
        params=dict(self.params,offset=(page-1)*10)
        where=''
        if chosen:
            where=' WHERE kind=:pick_kind AND id=:pick_id'
            params.update(pick_kind=chosen[0],pick_id=chosen[1])
        sql+=', picked AS (SELECT *, count(*) OVER() AS total FROM matches'+where+order+' LIMIT 10 OFFSET :offset) '
        sql+=' UNION ALL '.join(branches)+order
        rows=self.db.session.execute(text(sql),params).mappings().all()
        return rows,rows[0]['total'] if rows else 0
