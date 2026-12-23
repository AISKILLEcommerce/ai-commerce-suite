"""Compute per-row metrics only. Monetary fields must already share scope and currency."""
import argparse
import json
import math
from pathlib import Path


def measure(row):
    scope = row['scope']
    if scope not in ('organic','paid','mixed'):
        raise ValueError('scope must be organic, paid or mixed')
    names = ['impressions','product_clicks','click_orders','orders','spend','revenue']
    for name in names:
        x = row.get(name)
        if x is not None and (type(x) not in (int,float) or not math.isfinite(x) or x < 0):
            raise ValueError('Invalid ' + name)
    def ratio(a,b,factor=1):
        x,y = row.get(a),row.get(b)
        return None if x is None or not y else round(x/y*factor, 8)
    imp, clicks, click_orders, orders = (row.get(k) for k in names[:4])
    if scope != 'mixed':
        if (imp == 0 and (clicks or orders or click_orders)) or (clicks == 0 and click_orders):
            raise ValueError('Check windows: positive numerator with zero denominator')
        if orders is not None and click_orders is not None and click_orders > orders:
            raise ValueError('Click orders exceed all orders in this cohort')
    out = dict(id=row['id'], scope=scope, spend=row.get('spend'), orders=row.get('orders'))
    out['product_ctr'] = ratio('product_clicks','impressions') if scope != 'mixed' else None
    out['click_order_rate'] = ratio('click_orders','product_clicks') if scope != 'mixed' else None
    out['orders_per_1000'] = ratio('orders','impressions',1000) if scope != 'mixed' else None
    out['cpa'] = ratio('spend','orders') if scope == 'paid' else None
    currency = row.get('spend_currency')
    out['roas'] = ratio('revenue','spend') if scope == 'paid' and currency and currency == row.get('revenue_currency') else None
    return out


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('file', type=Path)
    args = parser.parse_args()
    records = json.loads(args.file.read_text(encoding='utf-8-sig'))
    print(json.dumps([measure(row) for row in records], ensure_ascii=False, indent=2))
