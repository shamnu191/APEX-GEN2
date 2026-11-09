#!/usr/bin/env python3
"""Read-only 0098 schema/quantity check using the configured canonical app engine.

Does not migrate, reconcile, repair or export business rows. This is not a full
acceptance/concurrency test. Never prints a database URL or exception message.
"""
from __future__ import annotations
import argparse,json,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,help='Optional local JSON report path; no business records are exported.')
    args=parser.parse_args()
    report={'mode':'READ ONLY','acceptance':'NOT A FULL ACCEPTANCE TEST','checks':{}}
    code=2
    try:
        from SIERRA_HEALTHCARE.app import create_app
        from SIERRA_HEALTHCARE.app.extensions import db
        from sqlalchemy import select,func,text
        from SIERRA_HEALTHCARE.app.modules.historical_openings.models import HistoricalOpening,OpeningInvoiceMatch
        from SIERRA_HEALTHCARE.app.modules.invoices.models import Invoice,InvoiceLine,INVOICE_STATUS_ACTIVE
        from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrderLine
        from SIERRA_HEALTHCARE.app.modules.invoices.aggregates import effective_invoiced_qty_subquery
        from SIERRA_HEALTHCARE.app.modules.operations.tracking_quantities import active_booked_qty_subquery,active_on_hold_qty_subquery
        app=create_app()
        with app.app_context():
            if db.engine.dialect.name!='postgresql':raise RuntimeError('PostgreSQL required')
            with db.engine.connect().execution_options(isolation_level='REPEATABLE READ') as conn:
                with conn.begin():
                    conn.exec_driver_sql('SET TRANSACTION READ ONLY')
                    report['transaction_read_only']=conn.exec_driver_sql('SHOW transaction_read_only').scalar_one()
                    if report['transaction_read_only']!='on':raise RuntimeError('Read-only transaction required')
                    revisions=list(conn.execute(text('SELECT version_num FROM alembic_version')).scalars())
                    report['alembic_revisions']=revisions
                    if revisions!=['20261025_0098']:
                        report['status']='BLOCKED: expected reviewed schema revision 20261025_0098';raise ValueError('Unexpected schema revision')
                    names=['operations_opening_import_batches','operations_opening_import_rows',
                           'operations_historical_openings','operations_opening_invoice_matches',
                           'operations_opening_corrections','operations_opening_import_invoice_selections']
                    missing=[name for name in names if conn.scalar(text('SELECT to_regclass(:name)'),{'name':name}) is None]
                    report['checks']['missing_tables']=missing
                    if missing:raise ValueError('Missing required tables')
                    wrong_types=conn.execute(text("""SELECT table_name,column_name,data_type FROM information_schema.columns
                        WHERE table_schema=current_schema() AND table_name = ANY(:names)
                          AND (column_name='id' OR column_name LIKE '%\\_id' ESCAPE '\\'
                               OR column_name IN ('created_by','updated_by','committed_by'))
                          AND data_type <> 'bigint'"""),{'names':names}).mappings().all()
                    report['checks']['non_bigint_identity_relationship_columns']=[dict(r) for r in wrong_types]
                    matched=(select(OpeningInvoiceMatch.opening_id,func.sum(OpeningInvoiceMatch.matched_qty).label('qty'))
                        .join(InvoiceLine,InvoiceLine.id==OpeningInvoiceMatch.invoice_line_id)
                        .join(Invoice,Invoice.id==InvoiceLine.invoice_id).where(Invoice.status==INVOICE_STATUS_ACTIVE)
                        .group_by(OpeningInvoiceMatch.opening_id).subquery())
                    invalid=(select(func.count()).select_from(HistoricalOpening).outerjoin(matched,matched.c.opening_id==HistoricalOpening.id)
                        .where((func.coalesce(matched.c.qty,0)>HistoricalOpening.historical_invoiced_qty)
                        | (HistoricalOpening.historical_invoiced_qty!=HistoricalOpening.original_po_qty-HistoricalOpening.imported_remaining_qty)))
                    report['checks']['invalid_opening_or_active_overmatch_count']=int(conn.scalar(invalid))
                    cross=(select(func.count()).select_from(OpeningInvoiceMatch)
                        .join(HistoricalOpening,HistoricalOpening.id==OpeningInvoiceMatch.opening_id)
                        .join(InvoiceLine,InvoiceLine.id==OpeningInvoiceMatch.invoice_line_id)
                        .where((InvoiceLine.operations_order_line_id!=HistoricalOpening.operations_line_id)
                            | (OpeningInvoiceMatch.matched_qty>InvoiceLine.invoice_qty)))
                    report['checks']['cross_line_or_oversized_match_count']=int(conn.scalar(cross))
                    inv=effective_invoiced_qty_subquery('check0098_invoices');book=active_booked_qty_subquery('check0098_booked');hold=active_on_hold_qty_subquery('check0098_holds')
                    negative=(select(func.count()).select_from(OperationsOrderLine)
                        .outerjoin(inv,inv.c.operations_order_line_id==OperationsOrderLine.id)
                        .outerjoin(book,book.c.operations_order_line_id==OperationsOrderLine.id)
                        .outerjoin(hold,hold.c.operations_order_line_id==OperationsOrderLine.id)
                        .where(OperationsOrderLine.is_active.is_(True),func.coalesce(OperationsOrderLine.quantity,0)
                            -func.coalesce(inv.c.invoiced_qty,0)-func.coalesce(book.c.booked_qty,0)-func.coalesce(hold.c.on_hold_qty,0)<0))
                    report['checks']['active_lines_with_negative_remaining_count']=int(conn.scalar(negative))
                    report['checks']['opening_count']=int(conn.scalar(select(func.count()).select_from(HistoricalOpening)))
            bad=any(report['checks'][key] for key in ('missing_tables','non_bigint_identity_relationship_columns',
                'invalid_opening_or_active_overmatch_count','cross_line_or_oversized_match_count','active_lines_with_negative_remaining_count'))
            report['status']='REVIEW REQUIRED' if bad else 'CHECKS CLEAN (full acceptance still required)';code=1 if bad else 0
    except Exception as exc:
        report.setdefault('status','BLOCKED: dependencies, connection or schema unavailable')
        report['error_type']=type(exc).__name__
        report['detail']='No repairs or business mutations were attempted. Credentials and raw SQL errors are withheld.'
    output=json.dumps(report,indent=2,default=str)
    print(output)
    if args.output:args.output.write_text(output+'\n',encoding='utf-8')
    return code

if __name__=='__main__':raise SystemExit(main())
