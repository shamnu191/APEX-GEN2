"""Physical stock uses the receipt's flavour. Commercial balances keep the parent ID."""
from sqlalchemy import func
from ..items.models import Item, ItemFlavour
from ..inventory.models import InventoryReceipt

FLAVOUR_ON = ItemFlavour.id == InventoryReceipt.flavour_id
STOCK_NAME = (Item.item_name + func.coalesce(' — ' + ItemFlavour.name, '')).label('item_name')
STOCK_CODE = func.coalesce(ItemFlavour.code, Item.item_code).label('item_code')
