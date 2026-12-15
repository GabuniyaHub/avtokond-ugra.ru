"""Карточки транспорта: проверенные связи с документами и редактирование с аудитом."""
import hashlib
import json
import re
import sqlite3

from fastapi import HTTPException
from pydantic import BaseModel, Field

from . import legacy
from .db import DATA, audit, db
from .document_images import image_rows, public_images

EDITABLE = ('reg_number', 'brand', 'model', 'category', 'owner', 'vin')


class VehicleUpdate(BaseModel):
    version: str = Field(min_length=64, max_length=64)
    values: dict[str, str]


def version(record):
    values = {k: record.get(k) or '' for k in EDITABLE}
    return hashlib.sha256(json.dumps(values, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def read_vehicle(identity, c):
    if re.fullmatch(r'legacy-[1-9]\d*', identity):
        rows = legacy.records(limit=None)
        found = next((r for r in rows if r['id'] == int(identity[7:])), None)
        if found:
            return dict(found, id=identity, brand=found.get('brand', ''), vin=found.get('vin'))
    elif re.fullmatch(r'[1-9]\d*', identity):
        found = c.execute('SELECT * FROM vehicles WHERE id=?', (int(identity),)).fetchone()
        if found:
            return dict(found, source='current')
    raise HTTPException(404, 'Карточка транспорта не найдена')


def get_card(identity, u):
    with db() as c:
        vehicle = read_vehicle(identity, c)
        if vehicle['source'] == 'legacy':
            same = lambda r: r['reg_number'].replace(' ', '').upper() == vehicle['reg_number'].replace(' ', '').upper()
            history = [dict(r, document_id=None, result=None, mileage=None, conclusion=None)
                       for r in legacy.records(limit=None) if same(r)][:200]
            docs = []
        else:
            history = [dict(r) for r in c.execute('SELECT id,datetime,mileage,result,conclusion,document_id FROM inspections WHERE vehicle_id=? ORDER BY datetime DESC LIMIT 200', (vehicle['id'],))]
            history += [dict(r, document_id=None, result=None, mileage=None, conclusion=None)
                        for r in legacy.records(limit=None)
                        if r['reg_number'].replace(' ', '').upper() == vehicle['reg_number'].replace(' ', '').upper()]
            history = sorted(history, key=lambda r: r['datetime'], reverse=True)[:200]
            docs = c.execute('SELECT * FROM documents WHERE vehicle_id=? AND (uploaded_by=? OR ?) ORDER BY id DESC',
                             (vehicle['id'], u['id'], int('manager' in u['roles'].split(',')))).fetchall()
        photos = [photo for d in docs for photo in public_images([r for r in image_rows(c,d) if (DATA/r['path']).is_file()])]
        # Не раскрываем пути к оригиналам и не связываем документы по догадке или OCR.
        public = {k: vehicle.get(k) or '' for k in EDITABLE}
        public.update(id=vehicle['id'], source=vehicle['source'])
        return {'vehicle': public, 'version': version(vehicle), 'photos': photos,
                'photo_state': 'available' if photos else ('legacy' if vehicle['source'] == 'legacy' else 'missing'),
                'inspections': history}


def validate(values):
    if set(values) - set(EDITABLE) - {'body_number','chassis_number'}:
        raise HTTPException(422, 'В форме есть неизвестное поле')
    result = {k: values.get(k, '').strip() for k in EDITABLE}
    for key in ('reg_number', 'model', 'category', 'owner'):
        if not result[key]:
            raise HTTPException(422, 'Заполните поле: ' + key)
    if any(len(v) > (400 if k == 'owner' else 200) for k, v in result.items()):
        raise HTTPException(422, 'Слишком длинное значение поля')
    result['reg_number'] = result['reg_number'].upper().replace(' ', '')
    if not re.fullmatch(r'[АВЕКМНОРСТУХ]\d{3}[АВЕКМНОРСТУХ]{2}\d{2,3}', result['reg_number']):
        raise HTTPException(422, 'Госномер: например А123ВС72, кириллицей')
    result['vin'] = result['vin'].upper()
    if result['vin'] and not re.fullmatch(r'[A-HJ-NPR-Z0-9]{17}', result['vin']):
        raise HTTPException(422, 'VIN должен содержать 17 латинских букв и цифр')
    if not re.fullmatch(r'(?:[ABCDE](?:/M[123])?|M[123])', result['category']):
        raise HTTPException(422, 'Категория: например D или D/M3')
    return result


def save_card(identity, data, u):
    values = validate(data.values)
    with db() as c:
        is_legacy = identity.startswith('legacy-')
        if is_legacy:
            # mode=rw не создаст пустую прежнюю базу при неверном пути.
            try:
                c.execute('ATTACH DATABASE ? AS registry', (legacy.database_path().resolve().as_uri() + '?mode=rw',))
            except sqlite3.OperationalError:
                raise HTTPException(503, 'Прежний реестр недоступен. Изменения не сохранены')
        c.execute('BEGIN IMMEDIATE')
        before = read_vehicle(identity, c)
        if version(before) != data.version:
            raise HTTPException(409, 'Карточку уже изменили. Откройте её заново и проверьте актуальные данные')
        normalized = values['reg_number']
        old_number = before['reg_number'].replace(' ', '').upper()
        if normalized != old_number:
            current_duplicate = c.execute("SELECT 1 FROM vehicles WHERE replace(upper(reg_number),' ','')=?", (normalized,)).fetchone()
            legacy_duplicate = any(r['reg_number'].replace(' ', '').upper() == normalized for r in legacy.records(limit=None))
            if current_duplicate or legacy_duplicate:
                raise HTTPException(409, 'Транспорт с таким госномером уже есть. Проверьте карточку')
        if is_legacy:
            # Один автомобиль мог иметь несколько осмотров в прежнем реестре.
            # Реквизиты меняем у всех записей этого номера; даты осмотров сохраняются.
            ids = [r['id'] for r in legacy.records(limit=None) if r['reg_number'].replace(' ', '').upper() == old_number]
            for bus_id in ids:
                c.execute('UPDATE registry.buses SET model=?,category=?,owner=?,reg_number=? WHERE id=?',
                          (values['model'], values['category'], values['owner'], normalized, bus_id))
                extra = {k: values[k] for k in ('brand','vin')}
                extra.update({k:before.get(k,'') for k in ('body_number','chassis_number')})
                c.execute('INSERT INTO legacy_vehicle_details VALUES(?,?) ON CONFLICT(legacy_id) DO UPDATE SET values_json=excluded.values_json',
                          (bus_id, json.dumps(extra, ensure_ascii=False)))
            audit(c, u['id'], 'legacy_vehicles', int(identity[7:]), 'update', {k: before.get(k) for k in EDITABLE}, values)
        else:
            c.execute('UPDATE vehicles SET ' + ','.join(k+'=?' for k in EDITABLE) + ' WHERE id=?',
                      tuple(values[k] for k in EDITABLE) + (int(identity),))
            audit(c, u['id'], 'vehicles', int(identity), 'update', {k: before.get(k) for k in EDITABLE}, values)
    return get_card(identity, u)


class VehicleDelete(BaseModel):
    version: str = Field(min_length=64, max_length=64)


def delete_card(identity, data, u):
    """Удаляем карточку и её записи атомарно; документы и аудит сохраняются."""
    with db() as c:
        attached = legacy.database_path().exists()
        if attached:
            try:
                c.execute('ATTACH DATABASE ? AS registry', (legacy.database_path().resolve().as_uri() + '?mode=rw',))
            except sqlite3.OperationalError:
                raise HTTPException(503, 'Прежний реестр недоступен. Запись не удалена')
        c.execute('BEGIN IMMEDIATE')
        before = read_vehicle(identity, c)
        if version(before) != data.version:
            raise HTTPException(409, 'Карточку уже изменили. Откройте её заново перед удалением')
        number = before['reg_number'].replace(' ', '').upper()
        legacy_rows = [dict(r) for r in c.execute('SELECT * FROM registry.buses')] if attached else []
        legacy_rows = [r for r in legacy_rows if r['reg_number'].replace(' ', '').upper() == number]
        native = [dict(r) for r in c.execute('SELECT * FROM vehicles') if r['reg_number'].replace(' ', '').upper() == number]
        for vehicle in native:
            vid = vehicle['id']
            history = [dict(r) for r in c.execute('SELECT * FROM inspections WHERE vehicle_id=?', (vid,))]
            documents = [r['id'] for r in c.execute('SELECT id FROM documents WHERE vehicle_id=?', (vid,))]
            audit(c, u['id'], 'vehicles', vid, 'delete', {'vehicle': vehicle, 'inspections': history, 'document_ids': documents})
            c.execute('DELETE FROM inspections WHERE vehicle_id=?', (vid,))
            c.execute('UPDATE documents SET vehicle_id=NULL WHERE vehicle_id=?', (vid,))
            c.execute('DELETE FROM vehicles WHERE id=?', (vid,))
        for row in legacy_rows:
            extra = c.execute('SELECT values_json FROM legacy_vehicle_details WHERE legacy_id=?', (row['id'],)).fetchone()
            audit(c, u['id'], 'legacy_vehicles', row['id'], 'delete', {'record': row, 'details': json.loads(extra[0]) if extra else {}})
            c.execute('DELETE FROM legacy_vehicle_details WHERE legacy_id=?', (row['id'],))
            c.execute('DELETE FROM registry.buses WHERE id=?', (row['id'],))
    return {'deleted': True}
