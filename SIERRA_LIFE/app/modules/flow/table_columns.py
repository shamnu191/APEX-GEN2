"""Stable stock-table identities shared by compact and historical preparations.

The live table renders only its applicable headers. The central layout registry
retains the complete approved identity set so an older preparation template
cannot overwrite the new selection control or discard saved column settings.
"""

SHIP_STOCK_COLUMNS = (
    dict(key='selection', label='Select', default_width=46, min_width=36, max_width=90,
         required=True, fixed_position=True, wrap_allowed=False, default_alignment='center'),
    dict(key='child_order_line', label='Reference', default_width=208, required=True),
    dict(key='product', label='Item Name', default_width=208, required=False),
    dict(key='schedule', label='Approved schedule', default_width=108, required=False),
    dict(key='batch', label='Batch', default_width=108, required=True),
    dict(key='mfg', label='MFG', default_width=108, required=True),
    dict(key='exp', label='EXP', default_width=108, required=True),
    dict(key='available', label='Ready Qty', default_width=108, required=False,
         default_alignment='right', wrap_allowed=False, format='number'),
    dict(key='pick_quantity', label='Dispatch Qty', default_width=155, required=True,
         wrap_allowed=False, default_alignment='right', format='number'),
)
