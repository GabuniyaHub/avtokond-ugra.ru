"""Совместимое чтение прежнего реестра и дополнительных реквизитов карточки."""
import json
from .db import db
import os
import sqlite3
from pathlib import Path


def database_path():
    configured = os.environ.get('TO_LEGACY_DB')
    path = Path(configured) if configured else Path(__file__).resolve().parents[1] / 'dist/database/database.sqlite'
    return path


def records(query='', limit=200):
    path = database_path()
    if not path.exists() and not os.environ.get('TO_LEGACY_DB'):
        return []
    # mode=ro исключает создание пустой БД или изменение таблицы buses.
    with sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=5) as connection:
        connection.row_factory = sqlite3.Row
        rows = [dict(r) for r in connection.execute('SELECT id,model,category,datetime,owner,reg_number FROM buses ORDER BY datetime DESC')]
    with db() as c:
        extra = {r['legacy_id']: json.loads(r['values_json']) for r in c.execute('SELECT * FROM legacy_vehicle_details')}
    rows = [dict(r, **extra.get(r['id'], {})) for r in rows]
    term = query.strip().casefold()
    return [dict(r, source='legacy') for r in rows if not term or any(term in str(r[k] or '').casefold() for k in ('model', 'category', 'owner', 'reg_number', 'vin', 'brand') if k in r)][:limit]


def vehicles(query=''):
    result = {}
    for r in records(query):
        result.setdefault(r['reg_number'].replace(' ', '').upper(), {
            'id': 'legacy-' + str(r['id']), 'reg_number': r['reg_number'], 'model': r['model'],
            'owner': r['owner'], 'category': r['category'], 'vin': r.get('vin'), 'brand': r.get('brand', ''),
            'body_number': r.get('body_number', ''), 'chassis_number': r.get('chassis_number', ''), 'source': 'legacy',
        })
    return list(result.values())


def inspections(query=''):
    return [dict(r, id='legacy-' + str(r['id']), vehicle_id='legacy-' + str(r['id']), brand=r.get('brand', ''), document_id=None, mileage=None,
                 result=None, conclusion=None, mechanic=None, status='legacy') for r in records(query)]
