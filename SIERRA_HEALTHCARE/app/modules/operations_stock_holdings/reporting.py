"""Operations export, sharing canonical preaggregated Holding accounting."""
from sqlalchemy import select
from SIERRA_HEALTHCARE.app.core.excel import xlsx_multi_sheet_response_bytes
from SIERRA_HEALTHCARE.app.core.report_snapshot import report_snapshot
from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings import reporting as shared
from .models import OperationsStockHoldingOrigin as Origin


def workbook(filters):
    summary = shared.holding_summary_statement(filters).where(
        shared.Holding.id.in_(select(Origin.holding_id)))
    details = shared.holding_items_statement(filters).join(Origin, Origin.holding_id == shared.Line.holding_id)
    details = details.add_columns(Origin.required_items)
    headers = shared.ITEM_HEADERS + ["CREATED BY", "REQUIRED ITEM QUANTITY", "SOURCE LOCATION"]
    def values(row):
        original = shared.format_location_display(row["warehouse_code"], row["original_rack"], row["original_level"],
            location_kind=row["original_kind"], aisle_name=row["original_aisle_name"])
        return shared.item_values(row) + (row["created_by"], int(row["required_items"][str(row["item_id"])]), original)
    with report_snapshot() as connection:
        # Avoid PostgreSQL compilation overhead on the filtered workbook query only.
        connection.exec_driver_sql("SET LOCAL jit = off")
        def rows(stmt, serializer):
            for row in connection.execute(stmt.execution_options(stream_results=True)).mappings().yield_per(1000):
                yield serializer(row)
        return xlsx_multi_sheet_response_bytes([
            {"name": "Holding Summary", "headers": shared.SUMMARY_HEADERS, "rows": rows(summary, shared.summary_values)},
            {"name": "Holding Items", "headers": headers, "rows": rows(details, values)},
        ], report_name="Operations Stock Holding", filters={
            **{k.replace('_',' ').title(): str(v or 'All') for k, v in filters.items()},
            "Quantity basis": "Whole stock units per Item. Required Item Quantity repeats for that Item; do not sum it across batches.",
            "Origin": "Operations; canonical Warehouse Holding ledger"})
