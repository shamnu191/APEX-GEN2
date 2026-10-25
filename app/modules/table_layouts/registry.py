"""Build-time registry of actual ERP table/column keys. Never inferred from row data.

Keys are embedded in source templates and remain stable across sort, pagination,
column visibility and translated/customized display labels.
"""
import json
from pathlib import Path
TABLE_REGISTRY=json.loads(Path(__file__).with_name('table_registry.json').read_text(encoding='utf-8'))
