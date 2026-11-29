"""Regenerate the optional blank Sales PO asset from the runtime contract."""
from pathlib import Path
import runpy

def refresh():
    root=Path(__file__).resolve().parents[1]
    contract=runpy.run_path(str(root/'SIERRA_HEALTHCARE/app/modules/operations/sales_po_template_contract.py'))
    path=contract['template_path']();path.parent.mkdir(parents=True,exist_ok=True)
    path.write_bytes(contract['template_bytes']().getvalue())
    print(path.name)

if __name__=='__main__':refresh()
