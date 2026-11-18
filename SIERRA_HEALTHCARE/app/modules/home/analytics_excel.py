from __future__ import annotations

"""Professional Excel reporting for APEX Home Analytics.

Every export is rebuilt server-side from the validated widget specification.
No browser values are trusted, and no analytics facts are persisted.
"""

from datetime import date, datetime
from decimal import Decimal
from io import BytesIO
from tempfile import SpooledTemporaryFile
from typing import Iterable, Mapping

from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.chart import BarChart, DoughnutChart, LineChart, PieChart, Reference
from openpyxl.chart.marker import DataPoint
from openpyxl.chart.shapes import GraphicalProperties
from openpyxl.styles import Alignment, Font, PatternFill, Border, Side
from openpyxl.utils import get_column_letter

from SIERRA_HEALTHCARE.app.core.excel import (
    NAVY, NAVY_DARK, BLUE, BLUE_PALE, WHITE, TEXT, MUTED, BORDER,
    SUCCESS_FILL, WARNING_FILL, ERROR_FILL, INFO_FILL,
    excel_report_filename, configure_report_calculation,
)
from SIERRA_HEALTHCARE.app.core.timezone import business_now
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.home.metric_selection import SERIES_FIELDS
from SIERRA_HEALTHCARE.app.modules.home.metric_registry import stable_color
from SIERRA_HEALTHCARE.app.modules.home.mnc_analytics import (
    MNC_ANALYTIC_KEYS, analytics_detail_bundle, expiry_batch_detail_statement,
    expiry_item_statement, requirement_detail_statement, expiry_bounds,
    item_requirement_detail_statement, invoice_detail_statement, delivered_detail_statement, shipment_eta_detail_statement,
)


from SIERRA_HEALTHCARE.app.modules.home.planning_analytics import (
    PLANNING_KEYS, planning_detail_bundle, allocation_report_rows,
    procurement_pipeline_statement, ordered_not_dispatched_detail_statement,
    waiting_arrival_detail_statement, planning_open_requirement_detail_statement,
)

_HEADER_FILL = PatternFill("solid", fgColor=NAVY)
_SUB_FILL = PatternFill("solid", fgColor=BLUE_PALE)
_BLUE_FILL = PatternFill("solid", fgColor=BLUE)
_THIN = Side(style="thin", color=BORDER)
_CELL_BORDER = Border(bottom=_THIN, right=_THIN)


def _safe_sheet(name: str) -> str:
    for ch in "\\/*?:[]":
        name = name.replace(ch, " ")
    return (name.strip() or "Analytics")[:31]


def _cell(ws, value, *, font=None, fill=None, alignment=None, border=None, number_format=None):
    c = WriteOnlyCell(ws, value=value)
    if font: c.font = font
    if fill: c.fill = fill
    if alignment: c.alignment = alignment
    if border: c.border = border
    if number_format: c.number_format = number_format
    return c


def _append_title(ws, title: str, subtitle: str | None = None):
    ws.append([_cell(ws, "APEX GEN2", font=Font(name="Aptos Display", size=17, bold=True, color=WHITE), fill=_HEADER_FILL)] + [""] * 7)
    ws.append([_cell(ws, title.upper(), font=Font(name="Aptos Display", size=14, bold=True, color=NAVY_DARK), fill=_SUB_FILL)] + [""] * 7)
    if subtitle:
        ws.append([_cell(ws, subtitle, font=Font(name="Aptos", size=9, color=MUTED))] + [""] * 7)
    else:
        ws.append([""] * 8)


def _filter_text(spec: Mapping) -> str:
    cfg = spec.get("config") or {}
    parts = []
    if spec.get('widget_key') == 'item_requirement_vs_available':
        from SIERRA_HEALTHCARE.app.modules.home.mnc_analytics import schedule_bounds
        parts.append('Requirement Schedule Date: ' + schedule_bounds(spec)[2])
        if (spec.get('config') or {}).get('item_ids'): parts.append('Items: ' + ', '.join(spec['config']['item_ids']))
    if spec.get("date_range_key"): parts.append(f"Period: {str(spec['date_range_key']).replace('_',' ').title()}")
    if cfg.get("expiry_range_key"): parts.append(f"Expiry: {str(cfg['expiry_range_key']).replace('_',' ').title()}")
    for key, label in (("warehouse_id","Warehouse"),("supplier_id","Supplier"),("item_type_id","Item Type"),("item_id","Item"),("sales_rep_user_id","Sales Rep")):
        if spec.get(key): parts.append(f"{label} ID: {spec[key]}")
    if cfg.get("stock_basis"): parts.append(f"Stock Basis: {str(cfg['stock_basis']).replace('_',' ').title()}")
    if spec.get("top_n"): parts.append(f"Top: {spec['top_n']}")
    if "selected_metrics" in cfg:
        parts.append("Selected parameters: " + (", ".join(cfg["selected_metrics"]) or "None"))
    return " · ".join(parts) if parts else "Authorized scope · All applicable records"


def _chart_fields(payload: dict):
    points = payload.get("points") or []
    labels = list(payload.get("series_labels") or ["Value"])
    keys = SERIES_FIELDS[:max(1, min(len(SERIES_FIELDS), len(labels)))]
    if not points:
        return labels, keys
    # Only keep series that actually appear in at least one point.
    actual = []
    for idx, key in enumerate(keys):
        if idx == 0 or any(key in p for p in points):
            actual.append((labels[idx] if idx < len(labels) else f"Series {idx+1}", key))
    return [x[0] for x in actual], [x[1] for x in actual]


def _apply_chart_colors(chart, payload, chart_type):
    """Use the same canonical metric colors as Home, including single-series bars."""
    labels, fields = _chart_fields(payload)
    colors = payload.get("series_colors") or []
    identities = payload.get("series_keys") or []
    points = payload.get("points") or []
    for index, series in enumerate(chart.series):
        source_index = SERIES_FIELDS.index(fields[index]) if index < len(fields) else index
        color = colors[source_index] if source_index < len(colors) else stable_color(identities[source_index] if source_index < len(identities) else labels[index])
        color = str(color).lstrip("#")
        series.graphicalProperties = GraphicalProperties(solidFill=color)
        series.graphicalProperties.line.solidFill = color
        if chart_type in {"LINE", "MULTI_LINE"}:
            series.marker.symbol = "circle"
            series.marker.size = 5
            series.marker.graphicalProperties = GraphicalProperties(solidFill=color)
            series.marker.graphicalProperties.line.solidFill = color
        elif len(chart.series) == 1:
            series.data_points = [DataPoint(idx=i, spPr=GraphicalProperties(solidFill=str(point.get("color") or stable_color(str(point.get("metric_key") or point.get("label") or "value"))).lstrip("#")))
                                  for i, point in enumerate(points)]


def _result_text(payload):
    """Describe results without inventing totals from overlapping comparison metrics."""
    points = payload.get("points") or []
    if not points:
        return "No selected data"
    labels, fields = _chart_fields(payload)
    if all(point.get("metric_key") for point in points):
        return " · ".join(f"{point.get('label')}: {float(point.get('primary') or 0):,.2f}" for point in points)
    if payload.get("chart_type") in {"LINE", "MULTI_LINE"}:
        point = points[-1]
        return f"Latest {point.get('label')}: " + " · ".join(f"{label}: {float(point.get(field) or 0):,.2f}" for label, field in zip(labels, fields))
    return " · ".join(f"{point.get('label')}: " + ", ".join(f"{label} {float(point.get(field) or 0):,.2f}" for label, field in zip(labels, fields)) for point in points[:3]) + (" · See chart data for remaining categories" if len(points) > 3 else "")


def _append_summary_sheet(wb: Workbook, *, title: str, spec: dict, payload: dict, generated_by: str):
    ws = wb.create_sheet(_safe_sheet("Executive Summary"))
    ws.sheet_view.showGridLines = False
    ws.freeze_panes = "A8"
    for col, width in {"A":28,"B":18,"C":18,"D":18,"E":18,"F":18,"G":18,"H":18}.items(): ws.column_dimensions[col].width = width
    _append_title(ws, title, payload.get("subtitle"))
    now = business_now()
    ws.append([_cell(ws,"Generated",font=Font(bold=True,color=MUTED)), now.replace(tzinfo=None), _cell(ws,"Generated By",font=Font(bold=True,color=MUTED)), generated_by])
    ws.append([_cell(ws,"Filters",font=Font(bold=True,color=MUTED)), _filter_text(spec), "", ""])
    ws.append([])
    kpis = payload.get("kpis") or []
    if kpis:
        ws.append([_cell(ws,"KEY BUSINESS METRICS",font=Font(bold=True,color=NAVY_DARK),fill=_SUB_FILL)] + [""]*7)
        for idx in range(0, len(kpis), 4):
            chunk=kpis[idx:idx+4]
            ws.append([_cell(ws,str(k.get("label") or "Metric"),font=Font(size=8,bold=True,color=MUTED),fill=PatternFill("solid",fgColor="F5F9FC"),alignment=Alignment(horizontal="center")) for k in chunk])
            ws.append([_cell(ws,float(k.get("value") or 0),font=Font(name="Aptos Display",size=13,bold=True,color=NAVY_DARK),fill=PatternFill("solid",fgColor="F5F9FC"),alignment=Alignment(horizontal="center"),number_format='#,##0.00') for k in chunk])
        ws.append([])
    points = payload.get("points") or []
    series_labels, series_keys = _chart_fields(payload)
    for col in range(2, len(series_keys) + 2):
        ws.column_dimensions[get_column_letter(col)].width = 20
    # Title (3) + generated/filter/blank (3), then optional KPI block.
    # Keep exact row coordinates because native Excel charts reference these cells.
    kpi_chunks = (len(kpis) + 3) // 4 if kpis else 0
    header_row = (10 + 2 * kpi_chunks) if kpis else 8
    # Write a compact chart-data table; it doubles as a human-readable reconciliation table.
    ws.append([_cell(ws,"CHART DATA",font=Font(bold=True,color=NAVY_DARK),fill=_SUB_FILL)] + [""]*7)
    headers=["Category"]+series_labels
    ws.append([_cell(ws,h,font=Font(bold=True,color=WHITE),fill=_BLUE_FILL,alignment=Alignment(horizontal="center"),border=_CELL_BORDER) for h in headers])
    first_data_row = header_row + 1
    for point in points:
        row=[point.get("label")]
        for key in series_keys:
            value = point.get(key)
            row.append('Not Set' if value is None and spec.get('widget_key') == 'item_requirement_vs_available' else float(value or 0))
        ws.append([_cell(ws,v,border=_CELL_BORDER,number_format='#,##0.00' if i else None) for i,v in enumerate(row)])
    last_data_row = first_data_row + max(0, len(points)-1)
    if points:
        chart_type = str(payload.get("chart_type") or spec.get("chart_type") or "BAR").upper()
        if chart_type in {"DONUT","PIE"}:
            chart = DoughnutChart() if chart_type == "DONUT" else PieChart()
            data = Reference(ws, min_col=2, min_row=header_row, max_row=last_data_row)
            cats = Reference(ws, min_col=1, min_row=first_data_row, max_row=last_data_row)
            chart.add_data(data, titles_from_data=True); chart.set_categories(cats)
            if chart_type == "DONUT": chart.holeSize = 55
        elif chart_type in {"LINE","MULTI_LINE"}:
            chart = LineChart(); data=Reference(ws,min_col=2,max_col=1+len(series_keys),min_row=header_row,max_row=last_data_row); cats=Reference(ws,min_col=1,min_row=first_data_row,max_row=last_data_row); chart.add_data(data,titles_from_data=True); chart.set_categories(cats); chart.y_axis.title=payload.get("unit") or "Value"
        else:
            chart=BarChart(); chart.type="bar" if chart_type in {"HORIZONTAL_BAR","RANKING"} else "col"
            if chart_type == "STACKED_BAR": chart.grouping="stacked"; chart.overlap=100
            elif chart_type == "PERCENT_STACKED_BAR": chart.grouping="percentStacked"; chart.overlap=100
            else: chart.grouping="clustered"
            data=Reference(ws,min_col=2,max_col=1+len(series_keys),min_row=header_row,max_row=last_data_row); cats=Reference(ws,min_col=1,min_row=first_data_row,max_row=last_data_row); chart.add_data(data,titles_from_data=True); chart.set_categories(cats); chart.y_axis.title=payload.get("unit") or "Value"
        chart.title = title; chart.height=9; chart.width=18; chart.legend.position="b"
        _apply_chart_colors(chart, payload, chart_type)
        ws.add_chart(chart, f"{get_column_letter(max(6, len(series_keys) + 3))}7")
    # Compact deterministic management commentary below the visual data;
    # actual Item/PO categories remain visible in the data table above.
    ws.append([])
    ws.append([_cell(ws, "MANAGEMENT SUMMARY", font=Font(bold=True, color=NAVY_DARK), fill=_SUB_FILL)])
    ws.append(["Scope", _filter_text(spec)])
    for metric in kpis[:8]:
        ws.append([str(metric.get("label") or "Metric"), float(metric.get("value") or 0)])
    if points and all(point.get("metric_key") for point in points):
        for point in points:
            ws.append([str(point.get("label") or "Metric"), float(point.get("primary") or 0)])
    elif points:
        priority = max(points, key=lambda item: float(item.get("unfulfilled", item.get("primary", 0)) or 0))
        ws.append(["Priority Item / Category", str(priority.get("label") or "—")])
        ws.append(["Unfulfilled Quantity" if "unfulfilled" in priority else series_labels[0], float(priority.get("unfulfilled", priority.get("primary", 0)) or 0)])
    else:
        ws.append(["Business Status", "No authorized data for these filters."])
    ws.append(["Interpretation", "Based on the selected authorized records; planning outputs do not create stock transactions."])
    return ws



def _unique_sheet_name(wb: Workbook, desired: str) -> str:
    base = _safe_sheet(desired)
    existing = {ws.title for ws in wb.worksheets}
    if base not in existing:
        return base
    n = 2
    while True:
        suffix = f" {n}"
        candidate = _safe_sheet(base[:31-len(suffix)] + suffix)
        if candidate not in existing:
            return candidate
        n += 1

def _append_rows_sheet(wb: Workbook, name: str, rows: Iterable[Mapping], *, title: str | None = None):
    ws=wb.create_sheet(_unique_sheet_name(wb,name)); ws.sheet_view.showGridLines=False; ws.freeze_panes="A6"
    iterator=iter(rows)
    try: first=next(iterator)
    except StopIteration:
        _append_title(ws,title or name); ws.append(["No authorized data for the selected configuration."]); return ws
    first=dict(first)
    procurement_rows = 'PO LINE ID' in first or 'SHIPMENT LINE ID' in first
    if procurement_rows:
        from itertools import chain
        from SIERRA_HEALTHCARE.app.modules.procurement.reporting import ProcurementReportSupplement, enrich_analytics_rows
        supplement = getattr(wb, '_procurement_supplement', None)
        if supplement is None:
            supplement = ProcurementReportSupplement()
            wb._procurement_supplement = supplement
        iterator = iter(enrich_analytics_rows(chain([first], iterator), supplement))
        first = next(iterator)
    keys=list(first.keys())
    headers=[str(k).replace('_',' ').title() for k in keys]
    if procurement_rows:
        from itertools import chain
        from SIERRA_HEALTHCARE.app.modules.procurement.reporting import (
            unified_rows, REPORT_TEXT_COLUMNS, REPORT_WRAP_COLUMNS, REPORT_WIDTHS,
        )
        # Preserve each existing analytics dataset and its own columns. Only the
        # canonical PO detail rows acquire the unified same-sheet report fields.
        headers = [k if k in REPORT_TEXT_COLUMNS | REPORT_WRAP_COLUMNS else h for k,h in zip(keys,headers)]
        source_rows = ([dict(row).get(k) for k in keys] for row in chain([first], iterator))
        export_rows = unified_rows(keys, source_rows, list(range(len(keys))))
        headers.append('Report Row')
        row_keys = [*keys, 'Report Row']
    else:
        from itertools import chain
        export_rows = ([dict(row).get(k) for k in keys] for row in chain([first], iterator))
        row_keys = keys
    for idx,h in enumerate(headers,1):
        width = REPORT_WIDTHS.get(row_keys[idx-1], min(34,max(12,len(h)+3))) if procurement_rows else min(34,max(12,len(h)+3))
        ws.column_dimensions[get_column_letter(idx)].width=width
    _append_title(ws,title or name)
    ws.append([])
    ws.append([_cell(ws,h,font=Font(bold=True,color=WHITE),fill=_BLUE_FILL,border=_CELL_BORDER,alignment=Alignment(horizontal="center",wrap_text=True)) for h in headers])
    count=0
    for row in export_rows:
        count+=1;cells=[]
        for k,v in zip(row_keys,row):
            fmt=None
            if k in {'PO Line', 'PO', 'ITEM CODE', 'NUPCO'} or (procurement_rows and k in REPORT_TEXT_COLUMNS):
                v = str(v) if v is not None else ''
                fmt = '@'
            if procurement_rows and (k in REPORT_WRAP_COLUMNS or k == 'Report Row'):
                from SIERRA_HEALTHCARE.app.core.excel import _safe
                v = _safe(v)
                cells.append(_cell(ws,v,border=_CELL_BORDER,alignment=Alignment(wrap_text=True,vertical='top')))
                continue
            if isinstance(v, date) and not isinstance(v, datetime): fmt="dd-mmm-yyyy"
            elif isinstance(v,(int,float,Decimal)): fmt='#,##0.00'
            cells.append(_cell(ws,v,border=_CELL_BORDER,number_format=fmt))
        if procurement_rows:
            ws.row_dimensions[5+count].height=getattr(row,'excel_row_height',30)
        ws.append(cells)
    ws.auto_filter.ref=f"A5:{get_column_letter(len(headers))}{5+count if procurement_rows else 5}"
    return ws


def _finish_procurement_supplement(workbook):
    supplement = getattr(workbook, '_procurement_supplement', None)
    if supplement is not None:
        try:
            supplement.append_to(workbook)
        finally:
            supplement.close()
        del workbook._procurement_supplement


def _stream_mapping(stmt):
    result=db.session.execute(stmt.execution_options(stream_results=True))
    for row in result.yield_per(1000):
        yield row._mapping


def _expiry_item_rows(user, spec):
    for r in db.session.execute(expiry_item_statement(user,spec,mode="RISK",limit=0).execution_options(stream_results=True)).yield_per(1000):
        yield {
            "ITEM CODE":r.item_code,"NUPCO":r.nupco_code,"ITEM NAME":r.item_name,"ITEM TYPE":r.item_type,"SUPPLIER":r.supplier,
            "NEAREST EXPIRY":r.nearest_expiry,"NEAR-EXPIRY ON HAND":r.on_hand_qty,"NEAR-EXPIRY AVAILABLE":r.available_qty,
            "OPEN REQUIREMENT":r.requirement,"POTENTIAL UTILIZATION":r.potential,"EXPIRY RISK":r.risk,"REQUIREMENT AFTER":r.requirement_after,"UTILIZATION %":r.coverage,
        }


def build_widget_workbook(user, spec: dict, widget: dict):
    definition=widget["definition"]; payload=widget["data"]; title=str(payload.get("title_override") or definition.get("title") or "APEX Analytics")
    wb=Workbook(write_only=True); configure_report_calculation(wb); wb.remove(wb.active) if wb.worksheets else None
    _append_summary_sheet(wb,title=title,spec=spec,payload=payload,generated_by=str(getattr(user,"username",None) or getattr(user,"email",None) or f"User {user.id}"))
    key=str(spec.get("widget_key") or "")
    if key in {"stock_coverage_allocation", "expiry_allocation_opportunity"}:
        expiry = key == "expiry_allocation_opportunity"
        for sheet_name, target in (("Item Coverage Summary", "items"),
                                   ("Suggested Allocation Plan", "allocations"),
                                   ("Unfulfilled Orders", "unfulfilled"),
                                   ("Surplus Stock", "surplus")):
            _append_rows_sheet(wb, sheet_name, allocation_report_rows(user,spec,target,expiry_only=expiry), title=sheet_name + " · Simulation Only")
    elif key in {"procurement_pipeline", "procurement_gap_items", "ordered_not_dispatched", "waiting_arrival", "projected_supply"}:
        _append_rows_sheet(wb,"Item Pipeline",_stream_mapping(procurement_pipeline_statement(user,spec)),title="Procurement Item Pipeline")
        _append_rows_sheet(wb,"Open Requirement",_stream_mapping(planning_open_requirement_detail_statement(user,spec)),title="Authorized Open Operations Lines")
        _append_rows_sheet(wb,"PO Not Dispatched",_stream_mapping(ordered_not_dispatched_detail_statement(spec)),title="PO Ordered Not Dispatched")
        _append_rows_sheet(wb,"Waiting Warehouse Receipt",_stream_mapping(waiting_arrival_detail_statement(spec)),title="Unreceived Shipment Detail")
    elif key == "unallocated_warehouse_stock":
        _append_rows_sheet(wb,"Unallocated Inventory",planning_detail_bundle(user,spec,limit=5000)["sheets"]["Stock Positions"],title="System Unallocated Inventory Detail")
    elif key.startswith("expiry_") or key=="expired_stock":
        export_spec=spec if key!="expired_stock" else {**spec,"config":{**(spec.get("config") or {}),"expiry_range_key":"EXPIRED"}}
        if key!="expired_stock":
            _append_rows_sheet(wb,"Item Expiry Analysis",_expiry_item_rows(user,export_spec),title="Item Expiry Analysis")
        _append_rows_sheet(wb,"Batch Location Detail",_stream_mapping(expiry_batch_detail_statement(export_spec)),title="Batch / Location Detail")
        if key!="expired_stock":
            _append_rows_sheet(wb,"Open Requirement Detail",_stream_mapping(requirement_detail_statement(user,export_spec)),title="Open Requirement Detail")
    elif key in {"item_requirement_vs_available","high_requirement_low_stock","high_stock_low_requirement"}:
        _append_rows_sheet(wb,"Item Requirement Analysis",_stream_mapping(item_requirement_detail_statement(user,spec)),title="Item Requirement Analysis")
        _append_rows_sheet(wb,"Open Requirement Detail",_stream_mapping(requirement_detail_statement(user,spec)),title="Open Requirement Detail")
    elif key == "invoice_business_summary":
        _append_rows_sheet(wb,"Invoice Detail",_stream_mapping(invoice_detail_statement(user,spec)),title="Invoice Detail")
    elif key == "top_delivered_items":
        _append_rows_sheet(wb,"Delivery Detail",_stream_mapping(delivered_detail_statement(user,spec)),title="Delivery Detail")
    elif key == "shipment_eta_risk":
        _append_rows_sheet(wb,"Shipment Detail",_stream_mapping(shipment_eta_detail_statement(spec)),title="Shipment ETA Risk Detail")
    elif key in MNC_ANALYTIC_KEYS:
        _append_rows_sheet(wb,"Detailed Data",_stream_mapping(requirement_detail_statement(user,spec)),title="Supporting Operations Detail")
    else:
        points=payload.get("points") or []
        labels, fields = _chart_fields(payload)
        rows=[]
        for point in points:
            rows.append({"Category":point.get("label"), **{label: point.get(field, 0) for label, field in zip(labels, fields)}})
        _append_rows_sheet(wb,"Supporting Data",rows,title="Supporting Aggregate Data")
    out=SpooledTemporaryFile(max_size=2*1024*1024,mode="w+b"); _finish_procurement_supplement(wb); wb.save(out); out.seek(0)
    return out, excel_report_filename(title)


def build_home_workbook(user, widgets: list[dict]):
    wb=Workbook(write_only=True); configure_report_calculation(wb); wb.remove(wb.active) if wb.worksheets else None
    # Executive dashboard is deliberately compact: one row per selected business widget.
    exec_ws=wb.create_sheet("Executive Dashboard"); exec_ws.sheet_view.showGridLines=False
    _append_title(exec_ws,"APEX Analytics Workspace","User-selected authorized Home analytics")
    exec_ws.append([_cell(exec_ws,"Widget",font=Font(bold=True,color=WHITE),fill=_BLUE_FILL),_cell(exec_ws,"Selected Results",font=Font(bold=True,color=WHITE),fill=_BLUE_FILL),_cell(exec_ws,"Scope / Period",font=Font(bold=True,color=WHITE),fill=_BLUE_FILL)])
    for widget in widgets:
        data=widget.get("data") or {}; definition=widget.get("definition") or {}; spec=widget.get("spec") or {}
        if data.get("kind") not in {"chart","kpi"}: continue
        title=str(data.get("title_override") or definition.get("title") or spec.get("widget_key"))
        if data.get("kind")=="kpi": primary=data.get("display")
        else: primary=_result_text(data)
        exec_ws.append([title,primary,_filter_text(spec)])
    # One professional chart sheet per selected analytic; avoids 12 giant charts on the executive page.
    used=set()
    for widget in widgets:
        data=widget.get("data") or {}; definition=widget.get("definition") or {}; spec=widget.get("spec") or {}
        if data.get("kind") not in {"chart","kpi"}: continue
        title=str(data.get("title_override") or definition.get("title") or "Analytics")
        base=_safe_sheet(title); name=base; n=2
        while name in used: name=_safe_sheet(f"{base[:26]} {n}"); n+=1
        used.add(name)
        ws=wb.create_sheet(name); ws.sheet_view.showGridLines=False
        _append_title(ws,title,data.get("subtitle")); ws.append(["Filters",_filter_text(spec)]); ws.append([])
        if data.get("kind")=="kpi": ws.append(["Metric","Value"]); ws.append([title,data.get("value",data.get("display"))]); continue
        labels,keys=_chart_fields(data); header_row=6; ws.append(["Category"]+labels)
        for p in data.get("points") or []: ws.append([p.get("label")]+[float(p.get(k) or 0) for k in keys])
        points=data.get("points") or []
        if points:
            chart_type=str(data.get("chart_type") or spec.get("chart_type") or "BAR").upper(); first=header_row+1; last=first+len(points)-1
            if chart_type in {"DONUT","PIE"}: chart=DoughnutChart() if chart_type=="DONUT" else PieChart(); chart.add_data(Reference(ws,min_col=2,min_row=header_row,max_row=last),titles_from_data=True); chart.set_categories(Reference(ws,min_col=1,min_row=first,max_row=last))
            elif chart_type in {"LINE","MULTI_LINE"}: chart=LineChart(); chart.add_data(Reference(ws,min_col=2,max_col=1+len(keys),min_row=header_row,max_row=last),titles_from_data=True); chart.set_categories(Reference(ws,min_col=1,min_row=first,max_row=last))
            else: chart=BarChart(); chart.type="bar" if chart_type in {"HORIZONTAL_BAR","RANKING"} else "col"; chart.grouping="stacked" if chart_type=="STACKED_BAR" else ("percentStacked" if chart_type=="PERCENT_STACKED_BAR" else "clustered"); chart.add_data(Reference(ws,min_col=2,max_col=1+len(keys),min_row=header_row,max_row=last),titles_from_data=True); chart.set_categories(Reference(ws,min_col=1,min_row=first,max_row=last))
            if chart_type in {"STACKED_BAR", "PERCENT_STACKED_BAR"}: chart.overlap=100
            chart.title=title; chart.height=8; chart.width=15
            _apply_chart_colors(chart, data, chart_type)
            ws.add_chart(chart,f"{get_column_letter(max(6, len(keys) + 3))}4")

    # Supporting detail is generated only for selected user analytics and is
    # streamed from PostgreSQL.  This keeps the Executive Dashboard readable
    # while still making every major management number reconcilable.
    for widget in widgets:
        data=widget.get("data") or {}; spec=widget.get("spec") or {}; key=str(spec.get("widget_key") or "")
        if data.get("kind") not in {"chart","kpi"}:
            continue
        short=str(data.get("title_override") or key or "Analytics")[:18]
        if key in {"stock_coverage_allocation", "expiry_allocation_opportunity"}:
            expiry = key == "expiry_allocation_opportunity"
            for name, target in (("Items", "items"), ("Allocation Plan", "allocations"),
                                 ("Unfulfilled", "unfulfilled"), ("Surplus", "surplus")):
                _append_rows_sheet(wb,f"{short} {name}",allocation_report_rows(user,spec,target,expiry_only=expiry),title=f"{short} · {name} · Planning Only")
        elif key in {"procurement_pipeline","procurement_gap_items","ordered_not_dispatched","waiting_arrival","projected_supply"}:
            _append_rows_sheet(wb,f"{short} Pipeline",_stream_mapping(procurement_pipeline_statement(user,spec)),title=f"{short} · Item Supply Pipeline")
            _append_rows_sheet(wb,f"{short} Undispatched",_stream_mapping(ordered_not_dispatched_detail_statement(spec)),title=f"{short} · PO Not Dispatched")
            _append_rows_sheet(wb,f"{short} Waiting",_stream_mapping(waiting_arrival_detail_statement(spec)),title=f"{short} · Waiting Receipt")
        elif key == "unallocated_warehouse_stock":
            _append_rows_sheet(wb,f"{short} Detail",planning_detail_bundle(user,spec,limit=5000)["sheets"]["Stock Positions"],title=f"{short} · Stock Detail")
        elif key.startswith("expiry_") or key=="expired_stock":
            export_spec=spec if key!="expired_stock" else {**spec,"config":{**(spec.get("config") or {}),"expiry_range_key":"EXPIRED"}}
            if key!="expired_stock":
                _append_rows_sheet(wb,f"{short} Items",_expiry_item_rows(user,export_spec),title=f"{short} · Item Analysis")
            _append_rows_sheet(wb,f"{short} Batches",_stream_mapping(expiry_batch_detail_statement(export_spec)),title=f"{short} · Batch / Location Detail")
            if key!="expired_stock":
                _append_rows_sheet(wb,f"{short} Requirement",_stream_mapping(requirement_detail_statement(user,export_spec)),title=f"{short} · Open Requirement Detail")
        elif key in {"item_requirement_vs_available","high_requirement_low_stock","high_stock_low_requirement"}:
            _append_rows_sheet(wb,f"{short} Items",_stream_mapping(item_requirement_detail_statement(user,spec)),title=f"{short} · Item Detail")
            _append_rows_sheet(wb,f"{short} Lines",_stream_mapping(requirement_detail_statement(user,spec)),title=f"{short} · Requirement Lines")
        elif key=="invoice_business_summary":
            _append_rows_sheet(wb,f"{short} Detail",_stream_mapping(invoice_detail_statement(user,spec)),title=f"{short} · Invoice Detail")
        elif key=="top_delivered_items":
            _append_rows_sheet(wb,f"{short} Detail",_stream_mapping(delivered_detail_statement(user,spec)),title=f"{short} · Delivery Detail")
        elif key=="shipment_eta_risk":
            _append_rows_sheet(wb,f"{short} Detail",_stream_mapping(shipment_eta_detail_statement(spec)),title=f"{short} · Shipment Detail")
        elif key in {"po_quantity_status","top_due_pos","due_by_supplier","due_by_item"}:
            _append_rows_sheet(wb,f"{short} Lines",_stream_mapping(requirement_detail_statement(user,spec)),title=f"{short} · Contributing Operations Lines")

    out=SpooledTemporaryFile(max_size=2*1024*1024,mode="w+b"); _finish_procurement_supplement(wb); wb.save(out); out.seek(0)
    return out, excel_report_filename("APEX_GEN2_Analytics_Workspace")


def build_procurement_workbook(user, spec: dict):
    """Standalone Procurement Analysis management workbook, read-only."""
    from SIERRA_HEALTHCARE.app.modules.home.planning_analytics import procurement_payload
    data = procurement_payload(user,spec)
    wb = Workbook(write_only=True)
    configure_report_calculation(wb)
    if wb.worksheets: wb.remove(wb.active)
    _append_summary_sheet(wb,title="Procurement Supply & Demand Pipeline",spec=spec,
                          payload=data,generated_by=str(getattr(user,"username",None) or user.id))
    for title,stmt in (("Item Pipeline",procurement_pipeline_statement(user,spec)),
                       ("Open Requirement Detail",planning_open_requirement_detail_statement(user,spec)),
                       ("Ordered Not Dispatched",ordered_not_dispatched_detail_statement(spec)),
                       ("Waiting for WH Receipt",waiting_arrival_detail_statement(spec))):
        _append_rows_sheet(wb,title,_stream_mapping(stmt),title=title)
    out=SpooledTemporaryFile(max_size=2*1024*1024,mode="w+b")
    _finish_procurement_supplement(wb); wb.save(out);out.seek(0)
    return out, excel_report_filename("APEX_GEN2_Procurement_Pipeline")
