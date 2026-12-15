import io
import os
import tempfile

os.environ['TO_DATA_DIR'] = tempfile.mkdtemp(prefix='autokond-test-')
os.environ['TO_ADMIN_USER'] = 'manager'
os.environ['TO_ADMIN_PASSWORD'] = 'test-password-12345'

from fastapi.testclient import TestClient
from PIL import Image
from autokond_to.app import app
from autokond_to.db import db
from autokond_to.ocr import extract, run_one


def authenticate(client, username='manager', password='test-password-12345'):
    assert client.post('/api/login', json={'username': username, 'password': password}).status_code == 200
    client.headers['x-csrf-token'] = client.get('/api/me').json()['csrf']


def upload(client):
    stream = io.BytesIO()
    Image.new('RGB', (40, 40), 'white').save(stream, format='PNG')
    return client.post('/api/documents', files={'file': ('test.png', stream.getvalue(), 'image/png')})


def test_full_workflow_and_permissions():
    with TestClient(app) as c:
        assert c.get('/api/documents').status_code == 401
        authenticate(c)
        csrf = c.headers.pop('x-csrf-token')
        assert upload(c).status_code == 403
        c.headers['x-csrf-token'] = csrf
        assert c.post('/api/documents', files={'file': ('bad.png', b'not-image', 'image/png')}).status_code == 400
        result = upload(c)
        assert result.status_code == 200, result.text
        identity = result.json()['id']
        assert upload(c).json() == {'id': identity, 'duplicate': True}
        assert c.get(f'/api/documents/{identity}/original').status_code == 200
        # Эмуляция сбоя OCR; ручное подтверждение должно оставаться работоспособным.
        with db() as connection:
            connection.execute("UPDATE recognition_jobs SET status='failed',error='test' WHERE document_id=?", (identity,))
        data = {'request_key': 'test-confirm-key-123456', 'values': {'brand': 'ГАЗ', 'model': '322132', 'category': 'B/M2', 'reg_number': 'А709УР86', 'owner': 'МКУ Служба'}, 'datetime': '2026-12-03T09:00', 'mileage': 100000, 'result': 'passed', 'remarks': '', 'conclusion': 'Проверено механиком'}
        r = c.post(f'/api/documents/{identity}/confirm', json=data)
        assert r.status_code == 200, r.text
        assert c.post(f'/api/documents/{identity}/confirm', json=data).json()['duplicate'] is True
        data['mileage'] = 99999
        assert c.post(f'/api/documents/{identity}/confirm', json=data).status_code == 409
        assert len(c.get('/api/inspections').json()) == 1
        assert c.get('/api/vehicles?q=А709УР86').json()[0]['model'] == '322132'
        assert c.post('/api/users', json={'username': 'office', 'password': 'office-password-1234', 'roles': ['manager']}).status_code == 200
        assert c.post('/api/users', json={'username': 'mechanic', 'password': 'mechanic-pass-12345', 'roles': ['mechanic']}).status_code == 200
        authenticate(c, 'office', 'office-password-1234')
        assert upload(c).status_code == 403
        assert c.post(f'/api/documents/{identity}/confirm', json=data).status_code == 403
        authenticate(c, 'mechanic', 'mechanic-pass-12345')
        assert c.get('/api/users').status_code == 403
        assert c.get(f'/api/documents/{identity}/original').status_code == 404


def test_field_extraction_does_not_invent():
    fields = extract('Марка модель ГАЗ 322132\nА709УР86\nB/M2\nX96322132B0703581\nГод выпуска 2011')
    assert fields['vin'] == 'X96322132B0703581'
    assert fields['reg_number'] == 'А709УР86'
    assert fields['category'] == 'B/M2'
    assert fields['model'] == '322132'
    assert fields['year'] == '2011'
    assert fields['owner'] == ''


def test_legacy_database_is_visible_and_unchanged(tmp_path, monkeypatch):
    import sqlite3
    import hashlib
    path = tmp_path / 'old.sqlite'
    with sqlite3.connect(path) as old:
        old.execute('CREATE TABLE buses(id INTEGER PRIMARY KEY,model TEXT,category TEXT,datetime TEXT,owner TEXT,reg_number TEXT)')
        old.execute('INSERT INTO buses VALUES(1,?,?,?,?,?)', ('ПАЗ 32054','D/M3','2026-11-25T08:00','ООО «АВТОКОНД»','В309МУ186'))
    checksum = hashlib.sha256(path.read_bytes()).digest()
    monkeypatch.setenv('TO_LEGACY_DB', str(path))
    with TestClient(app) as c:
        authenticate(c)
        v = c.get('/api/vehicles', params={'q':'в309'}).json()
        assert len(v) == 1 and v[0]['model'] == 'ПАЗ 32054'
        assert v[0]['source'] == 'legacy' and v[0]['vin'] is None
        i = c.get('/api/inspections', params={'q':'автоконд'}).json()
        assert len(i) == 1 and i[0]['datetime'] == '2026-11-25T08:00'
        assert i[0]['result'] is None and i[0]['document_id'] is None
        assert c.get('/api/inspections', params={'q':'нет такого'}).json() == []
    assert hashlib.sha256(path.read_bytes()).digest() == checksum


def test_worker_missing_engine(monkeypatch):
    monkeypatch.setattr('autokond_to.ocr.shutil.which', lambda _: None)
    with TestClient(app) as c:
        authenticate(c)
        with db() as connection:
            connection.execute("UPDATE recognition_jobs SET status='queued'")
        assert run_one()
        with db() as connection:
            job = connection.execute('SELECT * FROM recognition_jobs LIMIT 1').fetchone()
            assert job['status'] == 'failed'
            assert 'Tesseract' in job['error']


def test_real_ocr_and_backup(tmp_path):
    import shutil
    import sqlite3
    import tarfile
    from PIL import ImageDraw, ImageFont
    from autokond_to.maintenance import backup
    if not shutil.which('tesseract'):
        import pytest
        pytest.skip('Tesseract not installed')
    picture = Image.new('RGB', (1600, 400), 'white')
    font = ImageFont.truetype('/System/Library/Fonts/Supplemental/Arial.ttf', 48) if os.path.exists('/System/Library/Fonts/Supplemental/Arial.ttf') else ImageFont.truetype('DejaVuSans.ttf', 48)
    ImageDraw.Draw(picture).multiline_text((30, 30), 'VIN X96322132B0703581\nCategory B/M2\nYear 2011', fill='black', font=font, spacing=20)
    stream = io.BytesIO()
    picture.save(stream, format='PNG')
    with TestClient(app) as c:
        authenticate(c)
        doc_id = c.post('/api/documents', files={'file': ('synthetic.png', stream.getvalue(), 'image/png')}).json()['id']
        assert run_one()
        result = c.get(f'/api/documents/{doc_id}/recognition').json()
        assert result['job']['status'] == 'completed', result
        values = {r['name']: r['original_value'] for r in result['fields']}
        assert values['vin'] == 'X96322132B0703581', result['job']['raw_text']
        archive = backup(tmp_path/'backups')
        with tarfile.open(archive) as source:
            assert 'database.sqlite' in source.getnames()
            assert any(n.startswith('originals/') for n in source.getnames())
            source.extract('database.sqlite', tmp_path/'restored', filter='data')
        with sqlite3.connect(tmp_path/'restored'/'database.sqlite') as restored:
            assert restored.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
            assert restored.execute('SELECT count(*) FROM inspections').fetchone()[0] == 1


def test_manual_inspection_without_document():
    with TestClient(app) as c:
        authenticate(c)
        before = len(c.get('/api/documents').json())
        data = {'request_key': 'manual-inspection-key-123456', 'values': {'brand': 'ПАЗ', 'model': '32054', 'category': 'D/M3', 'reg_number': 'А123ВС72', 'owner': 'ООО Пример'}, 'datetime': '2026-12-06T09:00', 'mileage': 12500, 'result': 'passed', 'remarks': '', 'conclusion': 'Проверено'}
        response = c.post('/api/inspections/manual', json=data)
        assert response.status_code == 200, response.text
        assert c.post('/api/inspections/manual', json=data).json()['duplicate'] is True
        assert len(c.get('/api/documents').json()) == before
        records = c.get('/api/inspections', params={'q':'А123ВС72'}).json()
        assert len(records) == 1 and records[0]['document_id'] is None
        authenticate(c, 'office', 'office-password-1234')
        assert c.post('/api/inspections/manual', json=data).status_code == 403


def test_sts_owner_category_and_zero_in_plate_are_extracted():
    fields = extract(
        'Регистрационный знак M5530Y702\n'
        'Марка, модель ПАЗ 4234-05\nКатегория ТС D/M3\n'
        'СОБСТВЕННИК (владелец)\nКАРДАКОВ\nKARDAKOV\nВАЛЕРИЙ\nVALERIY\nПЕТРОВИЧ\n'
        'Республика, край, область\nХанты-Мансийский округ'
    )
    assert fields['reg_number'] == 'М553ОУ702'
    assert fields['owner'] == 'КАРДАКОВ ВАЛЕРИЙ ПЕТРОВИЧ'
    assert fields['category'] == 'D/M3'
    assert fields['brand'] == 'ПАЗ'
    assert fields['model'] == '4234-05'


def test_sts_organisation_without_quotes_and_single_category():
    fields = extract(
        'Категория ТС (ABCD, прицеп) D\n'
        'СОБСТВЕННИК (владелец)\n'
        'КОМИТЕТ ПО УПРАВЛЕНИЮ\nМУНИЦИПАЛЬНЫМ ИМУЩЕСТВОМ\n'
        'АДМИНИСТРАЦИИ КОНДИНСКОГО\nРАЙОНА\n'
        'Республика, край, область\nХанты-Мансийский автономный округ'
    )
    assert fields['category'] == 'D'
    assert fields['owner'].endswith('КОНДИНСКОГО РАЙОНА')
    assert fields['vin'] == ''
