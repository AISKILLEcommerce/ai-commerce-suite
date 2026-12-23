"""Local Stage 7 intake. Explicit work links and metric definitions are preserved."""
from contextlib import closing
from datetime import date
from decimal import Decimal
from pathlib import Path
import csv
import hashlib
import re
import sqlite3

from release5 import LAB, pack

METRICS = ('views','likes','comments','video_ctr','product_ctr','conversion','spend','gmv','orders',
           'roi','cpa','production_cost','cost_per_eligible_video','content_cost_per_order')

def input_rows(path):
    if path.suffix.lower()=='.csv':
        with path.open(newline='',encoding='utf-8-sig') as file:
            yield from csv.DictReader(file)
    elif path.suffix.lower()=='.xlsx':
        from openpyxl import load_workbook
        book = load_workbook(path,read_only=True,data_only=True)
        try:
            rows = iter(book.active.values)
            headers = next(rows)
            if not all(isinstance(x,str) for x in headers) or len(set(headers))!=len(headers):
                raise ValueError('表头不明确')
            for row in rows:
                yield dict(zip(headers,row))
        finally:
            book.close()
    else:
        raise ValueError('仅支持 CSV 或 XLSX')

def import_report(path, source, denominator, currency, target=LAB/'analytics.sqlite3'):
    if not source.strip() or not denominator.strip() or not re.fullmatch('[A-Z]{3}',currency):
        raise ValueError('缺少数据来源、指标口径或币种')
    parsed = []
    for row in input_rows(Path(path)):
        work = row['work_id']
        if not isinstance(work,str) or not re.fullmatch('[0-9]+',work):
            raise ValueError('作品ID必须为字符串')
        observed = date.fromisoformat(str(row['date'])[:10]).isoformat()
        metrics = {}
        for metric in METRICS:
            raw = row.get(metric)
            if raw in ('',None):
                metrics[metric] = None
                continue
            value = Decimal(str(raw))
            if not value.is_finite():
                raise ValueError('无效指标数值')
            metrics[metric] = str(value)
        parsed.append((work,observed,pack(metrics)))
    with closing(sqlite3.connect(target)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        db.execute('CREATE TABLE IF NOT EXISTS analytics_version(version INTEGER PRIMARY KEY)')
        db.execute('INSERT OR IGNORE INTO analytics_version VALUES(1)')
        db.execute("""CREATE TABLE IF NOT EXISTS observation(
            key TEXT PRIMARY KEY, work TEXT, day TEXT, source TEXT, denominator TEXT, currency TEXT, metrics TEXT)""")
        db.execute("""CREATE TABLE IF NOT EXISTS work_link(
            work TEXT PRIMARY KEY, task TEXT, asset TEXT, sku TEXT, creative TEXT, subject TEXT, plan TEXT, evidence TEXT)""")
        for work,observed,metrics in parsed:
            values = (work,observed,source,denominator,currency,metrics)
            key = hashlib.sha256(pack(values).encode()).hexdigest()
            db.execute('INSERT OR IGNORE INTO observation VALUES(?,?,?,?,?,?,?)',(key,*values))
    return len(parsed)
