"""Чтение прежнего реестра без копирования и изменения его базы."""
import os
import sqlite3
from pathlib import Path


def records(query=''):
    configured = os.environ.get('TO_LEGACY_DB')
    path = Path(configured) if configured else Path(__file__).resolve().parents[1] / 'dist/database/database.sqlite'
    if not path.exists() and not configured:
        return []
    # mode=ro исключает создание пустой БД или изменение таблицы buses.
    with sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=5) as connection:
        connection.row_factory = sqlite3.Row
        rows = [dict(r) for r in connection.execute('SELECT id,model,category,datetime,owner,reg_number FROM buses ORDER BY datetime DESC')]
    term = query.strip().casefold()
    return [dict(r, source='legacy') for r in rows if not term or any(term in str(r[k] or '').casefold() for k in ('model', 'category', 'owner', 'reg_number'))][:200]


def vehicles(query=''):
    result = {}
    for r in records(query):
        result.setdefault(r['reg_number'].replace(' ', '').upper(), {
            'id': 'legacy-' + str(r['id']), 'reg_number': r['reg_number'], 'brand': '', 'model': r['model'],
            'owner': r['owner'], 'category': r['category'], 'vin': None, 'source': 'legacy',
        })
    return list(result.values())


def inspections(query=''):
    return [dict(r, id='legacy-' + str(r['id']), brand='', document_id=None, mileage=None,
                 result=None, conclusion=None, mechanic=None, status='legacy') for r in records(query)]
