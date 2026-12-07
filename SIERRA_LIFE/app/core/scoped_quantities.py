"""SQL-selected scopes for the unchanged canonical Invoice quantity ledger.

The installed Life Invoice service accepts concrete line-ID collections. List
pages select their IDs in PostgreSQL instead; keep that selection in SQL and
apply it independently to the service's existing UNION ALL legs. The opening,
actual-Invoice and explicit-match expressions remain owned by that service.
"""

from apex_runtime.sql_cte import materialized_cte
from sqlalchemy import func, select, union_all
from sqlalchemy.sql.selectable import SelectBase

from SIERRA_LIFE.app.modules.invoices.aggregates import effective_invoiced_qty_subquery as _canonical_effective_invoiced


def effective_invoiced_qty_subquery(name='effective_invoice_qty', *, line_ids=None):
    if not isinstance(line_ids, SelectBase):
        return _canonical_effective_invoiced(name, line_ids=line_ids)
    canonical = _canonical_effective_invoiced(name)
    legs = canonical.element.get_final_froms()[0].element.selects
    scope = materialized_cte(line_ids.cte())
    identities = select(next(iter(scope.c)))
    scoped_legs = union_all(*[
        leg.where(leg.selected_columns.line_id.in_(identities)) for leg in legs
    ]).subquery(name + '_legs')
    return (select(scoped_legs.c.line_id.label('operations_order_line_id'),
                   func.sum(scoped_legs.c.qty).label('invoiced_qty'))
            .group_by(scoped_legs.c.line_id).subquery(name))
