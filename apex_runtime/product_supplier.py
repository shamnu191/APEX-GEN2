"""Healthcare finished-product catalog only. PO and raw routing are separate.

Bind this value to a PostgreSQL ILIKE expression on the current supplier name.
No supplier information needs to cross the signed catalog boundary.
"""
CATALOG_NAME = 'Sierra Life'
CATALOG_SUPPLIER_PATTERN = f'%{CATALOG_NAME}%'


def matches_catalog(name):
    """Equivalent item editor check. The publisher always uses PostgreSQL."""
    return CATALOG_NAME.casefold() in str(name or '').casefold()
