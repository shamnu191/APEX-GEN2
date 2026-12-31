"""Create a complete MDOR distribution only from a checked, clean source tree."""
import argparse
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from zipfile import ZipFile, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[1]
REQUIRED = {
    'SIERRA_HEALTHCARE/migrations/versions/20261231_0396_asn_letters.py',
    'SIERRA_HEALTHCARE/migrations_cloud/versions/20261231_0396_asn_letters.py',
    'SIERRA_HEALTHCARE/app/modules/delivery_requests/coordinator_downloads.py',
    'SIERRA_HEALTHCARE/app/modules/delivery_requests/assets/ASN_Template(1).xlsx',
    'SIERRA_HEALTHCARE/app/static/js/panel_resize.js',
    'SIERRA_LIFE/app/static/js/panel_resize.js',
    'SIERRA_HEALTHCARE/app/static/css/panel_resize.css',
    'SIERRA_LIFE/app/static/css/panel_resize.css',
    'docs/RELEASE_0396.md','docs/RELEASE_0397.md',
    'SIERRA_HEALTHCARE/migrations/versions/20261231_0397_asn_evidence.py',
    'SIERRA_HEALTHCARE/migrations_cloud/versions/20261231_0397_asn_evidence.py',
    'SIERRA_HEALTHCARE/app/modules/customer_delivery/batch_sources.py',
    'SIERRA_HEALTHCARE/app/modules/delivery_requests/templates/delivery_requests/_warehouse_delivery_confirmation.html',
    'SIERRA_HEALTHCARE/app/static/css/warehouse_request_reject.css',
    'SIERRA_HEALTHCARE/migrations/versions/20261230_0395_delivery.py',
    'SIERRA_HEALTHCARE/migrations_cloud/versions/20261230_0395_delivery.py',
    'SIERRA_HEALTHCARE/app/modules/delivery_notes/permanent_uploads.py',
    'SIERRA_HEALTHCARE/app/static/js/delivery_note_proof.js',
    'SIERRA_HEALTHCARE/app/static/js/customer_delivery_0264.js',
    'SIERRA_HEALTHCARE/app/static/js/warehouse_request_reject.js',
    'docs/RELEASE_0395.md',
    'SIERRA_HEALTHCARE/migrations/versions/20261230_0394_task_files.py',
    'SIERRA_HEALTHCARE/migrations_cloud/versions/20261230_0394_task_files.py',
    'SIERRA_LIFE/migrations_life/versions/life_0056_task_files.py',
    'SIERRA_HEALTHCARE/app/modules/tasks/permanent_uploads.py',
    'SIERRA_HEALTHCARE/app/static/js/task_attachments.js',
    'SIERRA_HEALTHCARE/app/static/css/task_attachments.css',
    'SIERRA_HEALTHCARE/app/static/js/aurora_navigation.js',
    'SIERRA_LIFE/app/modules/tasks/permanent_uploads.py',
    'SIERRA_LIFE/app/static/js/task_attachments.js',
    'SIERRA_LIFE/app/static/css/task_attachments.css',
    'SIERRA_LIFE/app/static/js/aurora_navigation.js',
    'SIERRA_LIFE/app/static/css/document_drop.css',
    'SIERRA_LIFE/app/static/js/document_drop.js',
    'docs/RELEASE_0394.md',
    'apex_runtime/documents/task_files.py',
    'docs/RELEASE_0393.md',
    'docs/RELEASE_0392.md',
    'SIERRA_HEALTHCARE/app/modules/delivery_requests/templates/delivery_requests/_coordinator_requested.html',
    'SIERRA_HEALTHCARE/app/modules/delivery_requests/templates/delivery_requests/_requested_delivery_timing.html',
    'SIERRA_HEALTHCARE/app/modules/delivery_requests/templates/delivery_requests/request.html',
    'SIERRA_HEALTHCARE/app/static/js/delivery_requests.js',
    'SIERRA_HEALTHCARE/app/static/js/delivery_request_timing.js',
    'SIERRA_HEALTHCARE/app/static/js/business_date_ranges.js',
    'SIERRA_HEALTHCARE/app/modules/delivery_requests/po_submission.py',
    'SIERRA_HEALTHCARE/migrations/versions/20261230_0392_reopen.py',
    'SIERRA_HEALTHCARE/migrations_cloud/versions/20261230_0392_reopen.py',
    'docs/RELEASE_0391.md',
    'SIERRA_HEALTHCARE/app/modules/delivery_requests/asn_intake.py',
    'SIERRA_HEALTHCARE/app/modules/delivery_requests/coordinator.py',
    'SIERRA_HEALTHCARE/app/modules/delivery_requests/coordinator_booking.py',
    'SIERRA_HEALTHCARE/app/modules/delivery_requests/coordinator_models.py',
    'SIERRA_HEALTHCARE/app/modules/delivery_requests/templates/delivery_requests/_coordinator_response.html',
    'SIERRA_HEALTHCARE/app/modules/delivery_requests/templates/delivery_requests/asn_direct.html',
    'SIERRA_HEALTHCARE/app/modules/delivery_requests/templates/delivery_requests/asn_intake.html',
    'SIERRA_HEALTHCARE/app/modules/delivery_requests/templates/delivery_requests/coordinator.html',
    'SIERRA_HEALTHCARE/app/static/css/asn_coordinator.css',
    'SIERRA_HEALTHCARE/app/static/css/asn_intake.css',
    'SIERRA_HEALTHCARE/app/static/js/asn_coordinator.js',
    'SIERRA_HEALTHCARE/app/static/js/asn_direct.js',
    'SIERRA_HEALTHCARE/app/static/js/asn_intake.js',
    'SIERRA_HEALTHCARE/migrations/versions/20261230_0391_asn.py',
    'SIERRA_HEALTHCARE/migrations_cloud/versions/20261230_0391_asn.py',
    'docs/RELEASE_0387.md',
    'docs/RELEASE_0390.md',
    'SIERRA_HEALTHCARE/app/modules/delivery_requests/register_page.py',
    'docs/RELEASE_0389.md',
    'docs/RELEASE_0388.md',
    'SIERRA_HEALTHCARE/app/modules/asn_booking/access.py',
    'SIERRA_HEALTHCARE/app/modules/asn_booking/clear_allocation.py',
    'SIERRA_HEALTHCARE/app/modules/asn_booking/templates/asn_booking/_clear_allocation.html',
    'SIERRA_HEALTHCARE/app/static/js/asn_clear.js',
    'SIERRA_HEALTHCARE/app/static/css/asn_clear.css',
    'SIERRA_HEALTHCARE/app/static/css/summary_qty.css',
    'SIERRA_HEALTHCARE/app/static/css/expired_actions.css',
    'SIERRA_HEALTHCARE/migrations/versions/20261229_0387_returns.py',
    'SIERRA_HEALTHCARE/migrations_cloud/versions/20261229_0387_returns.py',
    'SIERRA_HEALTHCARE/app/modules/hospital_return/__init__.py',
    'SIERRA_HEALTHCARE/app/modules/hospital_return/models.py',
    'SIERRA_HEALTHCARE/app/modules/hospital_return/services.py',
    'SIERRA_HEALTHCARE/app/modules/hospital_return/routes.py',
    'SIERRA_HEALTHCARE/app/modules/hospital_return/templates/hospital_return/index.html',
    'SIERRA_HEALTHCARE/app/modules/hospital_return/templates/hospital_return/detail.html',
    'SIERRA_HEALTHCARE/app/modules/hospital_return/templates/hospital_return/new.html',
    'SIERRA_HEALTHCARE/app/modules/expired_stock/classify.py',
    'SIERRA_HEALTHCARE/app/modules/expired_stock/templates/expired_stock/add.html',
    'SIERRA_HEALTHCARE/app/modules/delivery_requests/stages.py',
    'SIERRA_HEALTHCARE/app/static/js/document_drop.js',
    'SIERRA_HEALTHCARE/app/static/css/document_drop.css',
    'SIERRA_HEALTHCARE/app/static/js/receiving0387.js',
    'SIERRA_HEALTHCARE/app/static/css/receiving0387.css',
    'docs/RELEASE_0386.md',
    'SIERRA_HEALTHCARE/app/modules/asn_booking/excel_import.py',
    'SIERRA_HEALTHCARE/app/modules/asn_booking/assets/ASN_Booking_Template_0386.xlsx',
    'docs/RELEASE_0382.md', 'docs/RELEASE_0383.md', 'docs/RELEASE_0384.md', 'docs/RELEASE_0385.md',
    'apex_runtime/mobile_documents.py','apex_runtime/mobile_stock.py',
    'SIERRA_HEALTHCARE/migrations/versions/20261227_0382_adjust_zero.py',
    'SIERRA_HEALTHCARE/migrations_cloud/versions/20261227_0382_adjust_zero.py',
    'SIERRA_LIFE/migrations_life/versions/life_0055_adjust_zero.py',
    'SIERRA_HEALTHCARE/app/modules/delivery_requests/templates/delivery_requests/_facility.html',
    'docs/RELEASE_0381.md', 'docs/QA_0381.md',
    'SIERRA_HEALTHCARE/app/static/css/my_profile.css', 'SIERRA_LIFE/app/static/css/my_profile.css',
    'apex_runtime/receipt_splits.py', 'docs/RELEASE_0380.md',
    'SIERRA_HEALTHCARE/migrations/versions/20261227_0380_batches.py',
    'SIERRA_HEALTHCARE/migrations_cloud/versions/20261227_0380_batches.py',
    'SIERRA_LIFE/migrations_life/versions/life_0054_batches.py',
    'apex_runtime/source_validation.py',
    'SIERRA_HEALTHCARE/app/modules/asn_booking/permanent_uploads.py',
    'SIERRA_HEALTHCARE/app/modules/delivery_requests/permanent_uploads.py',
    'SIERRA_HEALTHCARE/app/modules/guarantee_letters/permanent_uploads.py',
    'SIERRA_HEALTHCARE/app/modules/invoices/permanent_uploads.py',
    'SIERRA_HEALTHCARE/app/modules/operations/permanent_uploads.py',
    'SIERRA_HEALTHCARE/app/modules/procurement/permanent_uploads.py',
    'SIERRA_HEALTHCARE/app/modules/shipments/permanent_uploads.py',
    'SIERRA_HEALTHCARE/app/modules/warehouse_receipts/permanent_uploads.py',
    'SIERRA_LIFE/app/modules/flow/permanent_uploads.py',
    'SIERRA_LIFE/app/modules/invoices/permanent_uploads.py',
    'SIERRA_LIFE/app/static/js/invoice_documents.js',
    'apex_runtime/documents/__init__.py',
    'apex_runtime/documents/graph.py',
    'apex_runtime/documents/registry.py',
    'apex_runtime/documents/service.py',
    'apex_runtime/documents/settings.py',
    'apex_runtime/documents/static/documents.css',
    'apex_runtime/documents/static/documents.js',
    'apex_runtime/documents/templates/documents/settings.html',
    'apex_runtime/documents/web.py',
    'docs/RELEASE_0378.md', 'docs/RELEASE_0379.md','docs/QA_0379.md',
    'SIERRA_HEALTHCARE/app/static/apex.webmanifest',
    'SIERRA_HEALTHCARE/app/modules/transfer_out/verification.py',
    'SIERRA_HEALTHCARE/app/modules/transfer_out/verification_pdf.py',
    'SIERRA_HEALTHCARE/app/modules/transfer_out/permanent_uploads.py',
    'SIERRA_HEALTHCARE/app/static/js/transfer_verification.js',
    'SIERRA_HEALTHCARE/migrations/versions/20261226_0378_checks.py',
    'SIERRA_HEALTHCARE/migrations_cloud/versions/20261226_0378_checks.py',
    'docs/RELEASE_0377.md','docs/LAUNCHER_LICENSES.txt',
    'SIERRA_HEALTHCARE/app/modules/expired_stock/templates/expired_stock/index.html',
    'docs/RELEASE_0376.md',
    'SIERRA_HEALTHCARE/migrations/versions/20261226_0376_asn.py',
    'SIERRA_HEALTHCARE/migrations_cloud/versions/20261226_0376_asn.py',
    'SIERRA_HEALTHCARE/app/modules/invoices/asn_links.py',
    'SIERRA_HEALTHCARE/app/modules/invoices/asn_recovery.py',
    'SIERRA_HEALTHCARE/app/modules/delivery_requests/shared_asn.py',
    'docs/RELEASE_0375.md',
    'apex_runtime/adjustment_export.py',
    'docs/RELEASE_0374.md',
    'SIERRA_HEALTHCARE/migrations/versions/20261225_0374_warehouse.py',
    'SIERRA_HEALTHCARE/migrations_cloud/versions/20261225_0374_warehouse.py',
    'SIERRA_HEALTHCARE/app/modules/delivery_requests/warehouse_reads.py',
    'SIERRA_HEALTHCARE/app/static/js/warehouse_reads.js',
    'SIERRA_HEALTHCARE/app/static/css/warehouse_unread.css',
    'SIERRA_HEALTHCARE/app/static/css/adjustment_bulk.css',
    'SIERRA_LIFE/app/static/css/adjustment_bulk.css',
    'SIERRA_HEALTHCARE/app/static/js/adjustment_bulk.js',
    'SIERRA_LIFE/app/static/js/adjustment_bulk.js',
    'apex_runtime/adjustment_bulk.py',
    'docs/RELEASE_0373.md',
    'SIERRA_HEALTHCARE/migrations/versions/20261224_0373_evidence.py',
    'SIERRA_HEALTHCARE/migrations_cloud/versions/20261224_0373_evidence.py',
    'SIERRA_HEALTHCARE/app/modules/warehouse_receipts/evidence.py',
    'SIERRA_HEALTHCARE/app/modules/warehouse_receipts/templates/warehouse_receipts/history.html',
    'SIERRA_HEALTHCARE/app/modules/items/permanent_uploads.py',
    'SIERRA_HEALTHCARE/app/modules/items/attributes.py',
    'SIERRA_HEALTHCARE/app/modules/items/templates/items/mapping.html',
    'SIERRA_HEALTHCARE/app/modules/items/templates/items/_attributes.html',
    'SIERRA_HEALTHCARE/app/static/js/item_attachments.js',
    'SIERRA_HEALTHCARE/app/static/js/evidence.js',
    'SIERRA_HEALTHCARE/app/static/css/evidence.css',
    'docs/RELEASE_0372.md',
    'docs/RELEASE_0371.md',
    'SIERRA_HEALTHCARE/app/static/js/invoice_documents.js',
    'docs/RELEASE_0370.md',
    'docs/RELEASE_0369.md',
    'SIERRA_HEALTHCARE/app/core/register_choices.py',
    'SIERRA_HEALTHCARE/app/modules/delivery_requests/facilities.py',
    'SIERRA_HEALTHCARE/app/templates/components/register_choices.html',
    'SIERRA_HEALTHCARE/app/static/js/register_choices.js',
    'SIERRA_HEALTHCARE/app/static/css/register_choices.css',
    'SIERRA_HEALTHCARE/app/static/css/asn_choices.css',
    'docs/RELEASE_0368.md',
    'SIERRA_HEALTHCARE/migrations/versions/20261224_0368_documents.py',
    'SIERRA_HEALTHCARE/migrations_cloud/versions/20261224_0368_documents.py',
    'SIERRA_LIFE/migrations_life/versions/life_0053_documents.py',

    'docs/RELEASE_0367.md',
    'docs/RELEASE_0366.md',
    'SIERRA_HEALTHCARE/app/modules/invoices/destination.py',
    'SIERRA_HEALTHCARE/app/static/js/apex_dates_0367.js',
    'SIERRA_HEALTHCARE/app/static/css/apex_dates_0367.css',
    'SIERRA_LIFE/app/static/js/apex_dates_0367.js',
    'SIERRA_LIFE/app/static/css/apex_dates_0367.css',
    'SIERRA_HEALTHCARE/migrations/versions/20261223_0367_gl_delete.py',
    'SIERRA_HEALTHCARE/migrations_cloud/versions/20261223_0367_gl_delete.py',
    'SIERRA_HEALTHCARE/app/modules/operations/templates/operations/_record_doe.html',
    'SIERRA_HEALTHCARE/app/static/js/sales_po_fulfillment_0204.js',
    'SIERRA_HEALTHCARE/app/static/css/sales_po_fulfillment_0204.css',
    'docs/RELEASE_0365.md',
    'docs/RELEASE_0364.md',
    'SIERRA_HEALTHCARE/app/modules/auto_allocation/assets/PO_Requirements.xlsx',
    'SIERRA_HEALTHCARE/app/modules/auto_allocation/assets/Available_Stock.xlsx',
    'SIERRA_HEALTHCARE/app/modules/auto_allocation/asn_plan.py',
    'SIERRA_HEALTHCARE/app/modules/auto_allocation/asn_upload.py',
    'SIERRA_HEALTHCARE/app/modules/auto_allocation/workspace_routes.py',
    'SIERRA_HEALTHCARE/app/modules/auto_allocation/templates/auto_allocation/planner.html',
    'SIERRA_HEALTHCARE/app/static/js/auto_allocation_0298.js',
    'SIERRA_HEALTHCARE/app/static/css/auto_allocation_0298.css',
    'docs/RELEASE_0363.md',
    'SIERRA_HEALTHCARE/app/modules/items/unit_review.py',
    'SIERRA_HEALTHCARE/app/modules/items/templates/items/list.html',
    'SIERRA_HEALTHCARE/app/modules/items/templates/items/_stock.html',
    'SIERRA_HEALTHCARE/app/static/js/stock_units.js',
    'SIERRA_HEALTHCARE/app/static/js/app.js',
    'SIERRA_HEALTHCARE/app/independent/catalog.py',
    'SIERRA_LIFE/app/modules/flow/catalog.py',
    'apex_runtime/raw_transfer/stock.py',
    'apex_runtime/raw_transfer/documents.py',
    'docs/RELEASE_0362.md',
    'SIERRA_HEALTHCARE/migrations/versions/20261222_0362_units.py',
    'SIERRA_HEALTHCARE/migrations_cloud/versions/20261222_0362_units.py',
    'SIERRA_HEALTHCARE/app/modules/items/excel_import.py',
    'SIERRA_HEALTHCARE/app/modules/items/excel_units.py',
    'SIERRA_HEALTHCARE/app/modules/items/services.py',
    'SIERRA_HEALTHCARE/app/modules/items/routes.py',
    'SIERRA_HEALTHCARE/app/modules/items/templates/items/upload.html',
    'SIERRA_HEALTHCARE/app/modules/items/templates/items/preview.html',
    'SIERRA_HEALTHCARE/app/core/excel.py',
    'docs/RELEASE_0361.md',
    'SIERRA_LIFE/app/modules/flow/bom_excel.py',
    'SIERRA_LIFE/app/modules/flow/bom_sheet.py',
    'SIERRA_LIFE/app/modules/flow/bom_units.py',
    'SIERRA_LIFE/app/modules/flow/templates/flow/bom_excel.html',
    'SIERRA_LIFE/app/static/css/flow_bom_excel.css',
    'SIERRA_LIFE/app/static/js/flow_bom_excel.js',
    'docs/RELEASE_0360.md',
    'SIERRA_HEALTHCARE/app/modules/operations/line_documents.py',
    'SIERRA_HEALTHCARE/app/modules/operations/templates/operations/_line_popup.html',
    'SIERRA_HEALTHCARE/app/modules/operations/templates/operations/order_tracking.html',
    'SIERRA_HEALTHCARE/app/static/css/ops_line_popup.css',
    'SIERRA_HEALTHCARE/app/static/js/ops_line_popup.js',
    'SIERRA_HEALTHCARE/app/static/js/operations_order_tracking.js',
    'docs/RELEASE_0359.md',
    'docs/RELEASE_0358.md',
    'SIERRA_HEALTHCARE/app/modules/tasks/templates/tasks/list.html',
    'SIERRA_HEALTHCARE/app/modules/asn_booking/choices.py',
    'SIERRA_HEALTHCARE/app/modules/asn_booking/services.py',
    'SIERRA_HEALTHCARE/app/static/js/workflow0216.js',
    'SIERRA_HEALTHCARE/app/static/js/asn_preview_0235.js',
    'SIERRA_LIFE/app/modules/tasks/templates/tasks/list.html',
    'docs/RELEASE_0357.md',
    'SIERRA_HEALTHCARE/app/modules/asn_booking/templates/asn_booking/_card.html',
    'SIERRA_HEALTHCARE/app/modules/operations/booking_services.py',
    'SIERRA_HEALTHCARE/app/static/js/enter_search.js',
    'SIERRA_HEALTHCARE/app/static/css/enter_search.css',
    'SIERRA_LIFE/app/static/js/enter_search.js',
    'SIERRA_LIFE/app/static/css/enter_search.css',
    'docs/RELEASE_0356.md',
    'SIERRA_HEALTHCARE/app/modules/asn_booking/editor.py',
    'SIERRA_HEALTHCARE/app/modules/asn_booking/history.py',
    'SIERRA_HEALTHCARE/app/modules/asn_booking/lifecycle.py',
    'SIERRA_HEALTHCARE/app/modules/asn_booking/remarks.py',
    'SIERRA_HEALTHCARE/app/modules/asn_booking/templates/asn_booking/_editor.html',
    'SIERRA_HEALTHCARE/app/modules/asn_booking/templates/asn_booking/_line_rows.html',
    'SIERRA_HEALTHCARE/app/static/css/asn_detail_0228.css',
    'SIERRA_HEALTHCARE/app/static/js/asn_detail_0228.js',
    'SIERRA_HEALTHCARE/app/static/css/quick_jump.css',
    'SIERRA_HEALTHCARE/app/static/js/quick_jump.js',
    'SIERRA_HEALTHCARE/app/templates/components/quick_results.html',
    'SIERRA_LIFE/app/static/css/quick_jump.css',
    'SIERRA_LIFE/app/static/js/quick_jump.js',
    'SIERRA_LIFE/app/templates/components/quick_results.html',
    'apex_runtime/quick_jump/__init__.py',
    'apex_runtime/quick_jump/catalog.py',
    'apex_runtime/quick_jump/links.py',
    'apex_runtime/quick_jump/query.py',
    'apex_runtime/quick_jump/scope.py',
    'apex_runtime/quick_jump/targets.py',
    'deploy/reference_indexes.py',
    'docs/RELEASE_0355.md',
    'SIERRA_HEALTHCARE/app/modules/delivery_requests/templates/delivery_requests/_booking_reviews.html',
    'SIERRA_HEALTHCARE/app/modules/operations/booking_amendments.py',
    'SIERRA_HEALTHCARE/app/modules/tasks/cards.py',
    'SIERRA_HEALTHCARE/app/static/css/asn_choices.css',
    'SIERRA_HEALTHCARE/app/static/css/booking_quantity.css',
    'SIERRA_HEALTHCARE/app/static/css/commitment_lines.css',
    'SIERRA_HEALTHCARE/app/static/css/task_cards.css',
    'SIERRA_HEALTHCARE/app/static/css/task_font.css',
    'SIERRA_HEALTHCARE/app/static/css/task_inbox.css',
    'SIERRA_HEALTHCARE/app/static/js/asn_choices.js',
    'SIERRA_HEALTHCARE/app/static/js/booking_quantity.js',
    'SIERRA_HEALTHCARE/app/static/js/task_cards.js',
    'SIERRA_HEALTHCARE/app/static/js/task_inbox.js',
    'SIERRA_HEALTHCARE/migrations/versions/20261220_0354_qty.py',
    'SIERRA_HEALTHCARE/migrations_cloud/versions/20261220_0354_qty.py',
    'SIERRA_LIFE/app/modules/flow/direct.py',
    'SIERRA_LIFE/app/modules/flow/direct_models.py',
    'SIERRA_LIFE/app/modules/flow/templates/flow/direct.html',
    'SIERRA_LIFE/app/modules/tasks/cards.py',
    'SIERRA_LIFE/app/static/css/task_cards.css',
    'SIERRA_LIFE/app/static/css/task_font.css',
    'SIERRA_LIFE/app/static/css/task_inbox.css',
    'SIERRA_LIFE/app/static/js/task_cards.js',
    'SIERRA_LIFE/app/static/js/task_inbox.js',
    'SIERRA_LIFE/migrations_life/versions/life_0052_direct.py',
    'apex_runtime/task_inbox.py',
    'docs/RELEASE_0354.md',
    'docs/RELEASE_0353.md',
    'SIERRA_HEALTHCARE/app/modules/asn_booking/export.py',
    'SIERRA_HEALTHCARE/app/modules/asn_booking/routes.py',
    'docs/RELEASE_0352.md',
    'SIERRA_LIFE/app/static/js/invoices_list.js',
    'docs/RELEASE_0351.md',
    'SIERRA_LIFE/app/static/js/factory_workspace_controls.js',
    'SIERRA_LIFE/app/static/css/factoryflow.css',
    'SIERRA_LIFE/app/static/css/production_quality_workspace.css',
    'SIERRA_LIFE/app/static/css/delivery_schedule.css',
    'SIERRA_LIFE/app/static/css/delivery_comparison_0195.css',
    'SIERRA_LIFE/app/static/css/delivery_previews_0202.css',
    'SIERRA_LIFE/app/static/css/delivery_views_0206.css',
    'docs/RELEASE_0350.md',
    'SIERRA_HEALTHCARE/app/modules/delivery_requests/hospital_master.py',
    'SIERRA_HEALTHCARE/app/modules/delivery_requests/templates/delivery_requests/celiac_hospitals.html',
    'SIERRA_HEALTHCARE/app/modules/customer_delivery/templates/customer_delivery/prepare.html',
    'SIERRA_HEALTHCARE/app/modules/transfer_out/templates/transfer_out/new.html',
    'SIERRA_HEALTHCARE/app/static/css/celiac_delivery.css',
    'SIERRA_HEALTHCARE/app/static/css/transfer_locations_0350.css',
    'SIERRA_HEALTHCARE/app/static/js/celiac_hospital_areas.js',
    'SIERRA_HEALTHCARE/app/static/js/stock_response_0260.js',
    'docs/RELEASE_0347.md','docs/RELEASE_0348.md','docs/RELEASE_0349.md',
    'SIERRA_HEALTHCARE/app/static/js/phase6.js','SIERRA_HEALTHCARE/app/static/js/aurora_records.js',
    'SIERRA_HEALTHCARE/app/modules/transfer_out/templates/transfer_out/list.html',
    'SIERRA_HEALTHCARE/migrations/versions/20261219_0348_delivery.py',
    'SIERRA_HEALTHCARE/migrations_cloud/versions/20261219_0348_delivery.py',
    'SIERRA_HEALTHCARE/app/modules/asn_booking/batch_upload.py',
    'SIERRA_HEALTHCARE/app/modules/celiac_notes/values.py',
    'SIERRA_HEALTHCARE/app/modules/celiac_notes/fulfillment.py',
    'SIERRA_HEALTHCARE/app/modules/celiac_notes/assignment.py',
    'SIERRA_HEALTHCARE/app/modules/delivery_requests/templates/delivery_requests/note_assignment.html',
    'SIERRA_HEALTHCARE/app/modules/delivery_requests/templates/delivery_requests/assigned_note.html',
    'SIERRA_HEALTHCARE/app/static/js/celiac_assignment.js',
    'SIERRA_LIFE/app/modules/flow/studio.py','SIERRA_LIFE/app/modules/flow/templates/flow/studio.html',
    'SIERRA_LIFE/app/static/css/life_studio.css','SIERRA_LIFE/app/static/js/life_studio.js',
    'SIERRA_LIFE/app/static/css/StudioInter-OFL.txt','SIERRA_LIFE/migrations_life/versions/life_0051_studio.py',
    'SIERRA_HEALTHCARE/app/modules/asn_booking/corrections.py','SIERRA_HEALTHCARE/app/static/js/asn_corrections.js',
    'SIERRA_HEALTHCARE/migrations/versions/20261219_0347_gl_archive.py',
    'SIERRA_HEALTHCARE/migrations_cloud/versions/20261219_0347_gl_archive.py',
    'docs/RELEASE_0346.md',
    'apex_runtime/evolution.py','apex_runtime/proof.py','apex_runtime/release.py',
    'apex_runtime/database.py','apex_runtime/migration_integrity.py','apex_runtime/readiness.py',
    'apex_runtime/configuration.py','apex_runtime/application.py','apex_runtime/intercompany_signal.py',
    '.gitattributes','README.md','START_HERE.md',
    'docs/RELEASE_0345.md',
    'SIERRA_HEALTHCARE/app/static/css/celiac_notes.css',
    'SIERRA_HEALTHCARE/app/static/js/celiac_notes.js',
    'SIERRA_HEALTHCARE/app/modules/delivery_requests/templates/delivery_requests/_note_refs_0345.html',
    'SIERRA_HEALTHCARE/app/templates/components/aurora_dialog.html',
    'SIERRA_HEALTHCARE/app/templates/components/loading_theme.html',
    'SIERRA_LIFE/app/templates/components/aurora_dialog.html',
    'SIERRA_LIFE/app/templates/components/loading_theme.html',
    'SIERRA_HEALTHCARE/app/modules/celiac_notes/__init__.py',
    'SIERRA_HEALTHCARE/app/modules/celiac_notes/intake.py',
    'SIERRA_HEALTHCARE/app/modules/celiac_notes/ledger.py',
    'SIERRA_HEALTHCARE/app/modules/celiac_notes/models.py',
    'SIERRA_HEALTHCARE/app/modules/celiac_notes/routes.py',
    'SIERRA_HEALTHCARE/app/modules/celiac_notes/source.py',
    'SIERRA_HEALTHCARE/app/modules/celiac_notes/templates/celiac_notes/index.html',
    'SIERRA_HEALTHCARE/migrations/versions/20261217_0345_notes.py',
    'SIERRA_HEALTHCARE/migrations_cloud/versions/20261217_0345_notes.py',
    'deploy/app.yaml','deploy/app_spec.py','deploy/app_spec.schema.json','deploy/predeploy_gate.py',
    'DIGITALOCEAN_DEPLOY.md','docs/RELEASE_0337.md','docs/RELEASE_0338.md','docs/RELEASE_0339.md','docs/RELEASE_0340.md','docs/RELEASE_0341.md',
    'docs/RELEASE_0342.md','docs/RELEASE_0343.md','docs/RELEASE_0344.md',
    'SIERRA_HEALTHCARE/app/modules/delivery_requests/hospital_master.py',
    'SIERRA_HEALTHCARE/app/modules/delivery_requests/celiac_selection.py',
    'SIERRA_HEALTHCARE/app/modules/delivery_requests/templates/delivery_requests/celiac_hospitals.html',
    'SIERRA_HEALTHCARE/app/modules/damage_samples/models.py',
    'SIERRA_HEALTHCARE/app/modules/damage_samples/routes.py',
    'SIERRA_HEALTHCARE/app/modules/damage_samples/services.py',
    'SIERRA_HEALTHCARE/app/modules/damage_samples/templates/damage_samples/index.html',
    'SIERRA_HEALTHCARE/app/static/js/damage_samples.js',
    'SIERRA_HEALTHCARE/app/static/js/celiac_delivery.js',
    'SIERRA_HEALTHCARE/app/static/js/warehouse_celiac_holding_0290.js',
    'SIERRA_HEALTHCARE/app/static/js/operations_holdings.js',
    'SIERRA_HEALTHCARE/app/modules/asn_booking/templates/asn_booking/index.html',
    'SIERRA_HEALTHCARE/migrations/versions/20261217_0344_inventory.py',
    'SIERRA_HEALTHCARE/migrations_cloud/versions/20261217_0344_inventory.py',
    'SIERRA_LIFE/migrations_life/versions/life_0050_remarks.py',
    'SIERRA_HEALTHCARE/app/modules/warehouse_stock_holdings/picking_pdf.py',
    'SIERRA_HEALTHCARE/app/modules/delivery_requests/warehouse_queue.py',
    'SIERRA_HEALTHCARE/app/modules/delivery_requests/pending_celiac_excel.py',
    'SIERRA_HEALTHCARE/app/modules/delivery_requests/templates/delivery_requests/_rejection_source.html',
    'SIERRA_HEALTHCARE/app/static/js/warehouse_delivery_filters.js',
    'SIERRA_HEALTHCARE/app/static/js/warehouse_holdings.js',
    'SIERRA_HEALTHCARE/app/static/css/warehouse_holdings.css',
    'apex_runtime/notification_register.py','apex_runtime/notification_state.py','run.py','gunicorn.conf.py','Dockerfile',
    '.dockerignore','Procfile','launch_apex.py','MIGRATION_FILES_SHA256.json',
    'MIGRATION_CLOUD_FILES_SHA256.json','SIERRA_LIFE/app/data/uom_catalog_0292.json',
    'SIERRA_LIFE/app/modules/flow/live.py','apex_runtime/overlap.py','apex_runtime/gunicorn_worker.py','apex_runtime/notification_transport.py',
}
REQUIRED.update(f'{workspace}/app/{asset}' for workspace in ('SIERRA_HEALTHCARE','SIERRA_LIFE') for asset in (
    'static/js/warehouse_batch_split.js','static/css/warehouse_batch_split.css','static/js/phase5.js',
    'modules/warehouse_receipts/routes.py','modules/warehouse_receipts/services.py',
    'static/mobile/shell.css','static/mobile/shell.js','static/mobile/pocket.css',
    'static/mobile/pocket.js','static/mobile/workflows.css','static/mobile/workflows.js',
    'static/mobile/folio.js','static/mobile/folio.css','static/mobile/folio_panel.css',
    'static/mobile/preferences.js','static/brand/apex-app-icon-512.png',
    'templates/components/display.html','templates/components/web.html',
    'templates/components/outer.html','templates/components/auth.html',
    'templates/components/topbar.html','static/js/aurora_navigation.js','static/css/aurora_navigation.css',
    'static/css/launcher_customization.css','core/navigation.py',
    'static/css/page_info.css','static/js/page_info.js','templates/components/page_info_bootstrap.html',
    'static/css/appearance_0347.css','static/js/appearance_0347.js',
    'static/brand/favicon.svg', 'static/brand/apex-app-icon-192.png',
    'templates/components/workspace_host.html', 'templates/components/app_icons.html',
    'templates/components/module_loading.html', 'templates/components/loading_start.html',
    'templates/components/module_loading_bootstrap.html', 'static/css/module_loading.css',
    'static/js/module_loading.js', 'static/js/workspace_tabs.js', 'static/js/workspace_host.js',
    'static/js/workspace_switch.js','static/js/stock_adjustment.js','static/js/tab_activity.js', 'static/js/workspace_storage.js', 'static/js/internal_views.js',
    'static/js/explicit_results.js', 'templates/layouts/base.html', 'core/quick_modules.py',
    'static/js/initial_render.js', 'templates/components/activity_panels.html',
    'static/js/notifications.js', 'modules/notifications/templates/notifications/list.html',
    'modules/notifications/routes.py','modules/notifications/templates/notifications/plain.html','templates/errors/module_load.html',
))
SKIP = {'.git','.idea','.vscode','.venv','venv','__pycache__','.pytest_cache','node_modules','instance',
        'tests','verification','backups','.ruff_cache','.mypy_cache','coverage','__MACOSX','.github'}
EXT = {'.pyc','.pyo','.pem','.pfx','.crt','.key','.zip','.log','.bak','.tmp','.sqlite','.sqlite3',
       '.db','.dump','.backup','.swp','.tar','.gz','.orig','.patch','.diff'}


def files():
    for path in sorted(ROOT.rglob('*')):
        rel = path.relative_to(ROOT)
        if set(rel.parts) & SKIP or path.is_dir():
            continue
        name = path.name.lower()
        if (name in ('.ds_store','thumbs.db') or (name.startswith('.env') and name!='.env.example')
                or name.startswith(('test_', 'identity-review', 'admin-review', 'pairing-review','factory-review',
                                    'credentials','secret.', 'private.', 'live.yaml','live.json','merged.yaml'))
                or '-schema-review' in name or name.endswith('_test.py') or path.suffix.lower() in EXT):
            continue
        if path.is_symlink() or not path.is_file():
            raise ValueError('Refusing nonregular release input.')
        if path.suffix.lower() in ('.yaml','.yml') and rel.as_posix() not in ('deploy/app.yaml','compose.local.yaml'):
            raise ValueError('Keep private App Specs outside the source tree.')
        yield rel


def verify(folder):
    import hashlib
    master = folder / 'SIERRA_HEALTHCARE/app/modules/delivery_requests/assets/ASN_Template(1).xlsx'
    if hashlib.sha256(master.read_bytes()).hexdigest() != '72f2571a57fab4290862f407d8e7cf743542331d7fecc34e9cd6cbbf3e0a23a5':
        raise ValueError('The original ASN Batches workbook is missing or changed.')
    for asset in ('js/panel_resize.js', 'css/panel_resize.css','js/enter_search.js','css/enter_search.css'):
        if (folder/'SIERRA_HEALTHCARE/app/static'/asset).read_bytes() != (folder/'SIERRA_LIFE/app/static'/asset).read_bytes():
            raise ValueError('Inconsistent workspace control assets.')

    import json
    import struct
    base = folder / 'SIERRA_HEALTHCARE/app/static'
    secondary = folder / 'SIERRA_LIFE/app/static'
    for asset in ('js/invoice_documents.js', 'js/warehouse_batch_split.js', 'css/warehouse_batch_split.css'):
        if not (base/asset).read_bytes() or (base/asset).read_bytes() != (secondary/asset).read_bytes():
            raise ValueError('Both receipt editors must use the same split controls.')
    for asset in ('pocket.js', 'pocket.css', 'shell.js', 'shell.css', 'preferences.js',
                  'workflows.js', 'workflows.css', 'folio.js', 'folio.css', 'folio_panel.css'):
        data = (base / 'mobile' / asset).read_bytes()
        if not data.strip() or data != (secondary / 'mobile' / asset).read_bytes():
            raise ValueError('Mobile component missing or inconsistent in packaged workspaces.')
    manifest = json.loads((base / 'apex.webmanifest').read_text(encoding='utf-8'))
    for key, expected in {'name':'APEX GEN2', 'short_name':'APEX', 'id':'/',
                          'scope':'/', 'start_url':'/', 'display':'standalone'}.items():
        if manifest.get(key) != expected:
            raise ValueError('Review the installed app identity and launch path.')
    for size in (192, 512):
        file = f'brand/apex-app-icon-{size}.png'
        raw = (base / file).read_bytes()
        if raw[:8].hex() != '89504e470d0a1a0a' or struct.unpack('>II', raw[16:24]) != (size,size):
            raise ValueError('Invalid application icon.')
        if not any(x.get('src') == '/static/'+file and x.get('sizes') == f'{size}x{size}'
                   and x.get('type') == 'image/png' for x in manifest['icons']):
            raise ValueError('Missing web manifest icon.')
    for asset in ('js/apex_dates_0367.js', 'css/apex_dates_0367.css'):
        if (folder/'SIERRA_HEALTHCARE/app/static'/asset).read_bytes() != (folder/'SIERRA_LIFE/app/static'/asset).read_bytes():
            raise ValueError('Both workspaces must ship the same date controls.')
    for asset in ('js/adjustment_bulk.js', 'css/adjustment_bulk.css'):
        if (folder/'SIERRA_HEALTHCARE/app/static'/asset).read_bytes() != (folder/'SIERRA_LIFE/app/static'/asset).read_bytes():
            raise ValueError('Both workspaces must ship the same bulk review controls.')
    env = {**os.environ,'PYTHONDONTWRITEBYTECODE':'1','PYTHONPATH':str(folder),'APEX_ENV':'development'}
    for profile in ('local','cloud'):
        subprocess.run([sys.executable,'-m','deploy.predeploy_gate','--source-only'],
                       check=True,cwd=folder,env={**env,'HEALTHCARE_MIGRATION_PROFILE':profile})
    subprocess.run([sys.executable,'-m','deploy.app_spec','check'],check=True,cwd=folder,env=env)


def create(output):
    if (output.is_relative_to(ROOT) or not re.fullmatch(r'APEX_0397_[A-Za-z_0-9]+[.]zip',output.name)
            or output.exists()):
        raise ValueError('Choose a new APEX_0397_*.zip path outside the application directory.')
    manifest = list(files())
    if not REQUIRED.issubset({p.as_posix() for p in manifest}):
        raise ValueError('Missing a required MDOR file.')
    with tempfile.TemporaryDirectory(dir=output.parent) as work:
        target = Path(work)/'release.zip'
        extracted = Path(work)/'unpacked'
        with ZipFile(target,'w',ZIP_DEFLATED,compresslevel=9) as bundle:
            for path in manifest:
                bundle.write(ROOT/path, path.as_posix())
        with ZipFile(target) as bundle:
            if bundle.testzip():
                raise ValueError('Release CRC check failed.')
            bundle.extractall(extracted)
        verify(extracted)
        os.link(target,output)
    print('Verified',len(manifest),'files in',output.name)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output',type=Path)
    create(parser.parse_args().output.resolve())

