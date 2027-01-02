"""An ephemeral planning index. Item and source keys in snapshots remain intact."""
def pool(row):
    return str(row.get('stock_pool_id') or row['item_id'])


def budgets(sources):
    return {str(k):pool(src) for src in sources for k in src.get('eligible_item_ids', [src['item_id']])}


def attach(lines, sources):
    owners = budgets(sources)
    return [dict(line, stock_pool_id=owners.get(str(line.get('item_id')),str(line.get('item_id'))))
            for line in lines]
