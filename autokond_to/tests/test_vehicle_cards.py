import hashlib
import sqlite3

# Existing workflow module configures its isolated DB before application imports.
from autokond_to.tests.test_workflow import authenticate
from fastapi.testclient import TestClient
from autokond_to.app import app
from autokond_to.db import db
import pytest
import importlib


@pytest.fixture(autouse=True)
def isolated_card_database(tmp_path, monkeypatch):
    directory = tmp_path/'cards'
    modules = [importlib.import_module(name) for name in ('autokond_to.db', 'autokond_to.app', 'autokond_to.vehicle_cards', 'autokond_to.maintenance')]
    for module in modules:
        monkeypatch.setattr(module, 'DATA', directory)
    yield directory


def test_current_vehicle_edit_photo_access_and_conflict(isolated_card_database):
    with TestClient(app) as client:
        authenticate(client)
        with db() as c:
            admin = c.execute("SELECT id FROM users WHERE username='manager'").fetchone()[0]
            c.execute("INSERT INTO vehicles(reg_number,brand,model,category,owner,year) VALUES('Е111РН186','ПАЗ','4234','D/M3','Владелец',2022)")
            identity = c.execute("SELECT id FROM vehicles WHERE reg_number='Е111РН186'").fetchone()[0]
            path = isolated_card_database/'card-test.png'
            path.write_bytes(b'photo-for-access-check')
            doc = c.execute('INSERT INTO documents(vehicle_id,uploaded_by,sha256,path,media_type) VALUES(?,?,?,?,?)', (identity, admin, 'card-test', 'card-test.png', 'image/png')).lastrowid
        url = f'/api/vehicles/{identity}'
        card = client.get(url).json()
        assert 'year' not in card['vehicle']
        assert len(card['photos']) == 1 and card['photos'][0]['url'] == f'/api/documents/{doc}/original'
        assert client.get(card['photos'][0]['url']).content == b'photo-for-access-check'
        values = dict(card['vehicle'])
        for k in ('id', 'source'):
            values.pop(k)
        values.update(owner='Новый собственник', vin='X0000000000000001')
        body = {'version': card['version'], 'values': values}
        csrf = client.headers.pop('x-csrf-token')
        assert client.put(url, json=body).status_code == 403
        client.headers['x-csrf-token'] = csrf
        response = client.put(url, json=body)
        assert response.status_code == 200, response.text
        assert response.json()['vehicle']['owner'] == 'Новый собственник'
        assert client.put(url, json=body).status_code == 409
        with db() as c:
            assert c.execute('SELECT year FROM vehicles WHERE id=?', (identity,)).fetchone()[0] == 2022
            assert c.execute("SELECT count(*) FROM audit_log WHERE entity='vehicles' AND entity_id=? AND action='update'", (identity,)).fetchone()[0] == 1
        # Другой механик видит реквизиты, но не чужой закрытый оригинал.
        client.post('/api/users', json={'username': 'cardmechanic', 'password': 'card-mechanic-pass-12345', 'roles': ['mechanic']})
        authenticate(client, 'cardmechanic', 'card-mechanic-pass-12345')
        assert client.get(url).json()['photos'] == []
        assert client.get(f'/api/documents/{doc}/original').status_code == 404
        authenticate(client)
        path.unlink()
        assert client.get(url).json()['photos'] == []
        assert client.get('/api/vehicles/no-such-record').status_code == 404


def test_legacy_edit_updates_registry_and_keeps_dates(tmp_path, monkeypatch):
    path = tmp_path/'legacy.sqlite'
    with sqlite3.connect(path) as old:
        old.execute('CREATE TABLE buses(id INTEGER PRIMARY KEY,model TEXT,category TEXT,datetime TEXT,owner TEXT,reg_number TEXT)')
        old.executemany('INSERT INTO buses VALUES(?,?,?,?,?,?)', [(91,'ГАЗ А64R42','D','2026-12-17T08:30','Иванов','А115ВС186'),(92,'ГАЗ А64R42','D','2026-12-10T09:00','Иванов','А115ВС186')])
    monkeypatch.setenv('TO_LEGACY_DB', str(path))
    checksum = hashlib.sha256(path.read_bytes()).digest()
    with TestClient(app) as client:
        authenticate(client)
        url = '/api/vehicles/legacy-91'
        card = client.get(url).json()
        assert card['photo_state'] == 'legacy' and card['photos'] == []
        assert len(card['inspections']) == 2
        assert hashlib.sha256(path.read_bytes()).digest() == checksum
        values = {k:v for k,v in card['vehicle'].items() if k not in ('id', 'source')}
        values.update(owner='Иванов Иван Иванович', vin='X0000000000000002', reg_number='А116ВС186')
        response = client.put(url, json={'version': card['version'], 'values': values})
        assert response.status_code == 200, response.text
        updated = response.json()
        assert updated['vehicle']['vin'] == values['vin']
        assert len(updated['inspections']) == 2
        assert client.get('/api/vehicles/legacy-92').json()['vehicle']['owner'] == values['owner']
        assert client.get('/api/vehicles', params={'q':values['vin']}).json()[0]['vin'] == values['vin']
        with sqlite3.connect(path) as old:
            assert old.execute('SELECT reg_number,owner,datetime FROM buses ORDER BY id').fetchall() == [(values['reg_number'], values['owner'], '2026-12-17T08:30'), (values['reg_number'], values['owner'], '2026-12-10T09:00')]
        from autokond_to.maintenance import backup
        import tarfile
        archive = backup(tmp_path/'backups')
        with tarfile.open(archive) as source:
            source.extractall(tmp_path/'restore', filter='data')
        with sqlite3.connect(tmp_path/'restore'/'legacy-database.sqlite') as restored:
            assert restored.execute('SELECT owner FROM buses WHERE id=91').fetchone()[0] == values['owner']
        with sqlite3.connect(tmp_path/'restore'/'database.sqlite') as restored:
            assert restored.execute('SELECT count(*) FROM legacy_vehicle_details').fetchone()[0] == 2
        values['category'] = 'M2'  # Такая категория есть в прежнем реестре.
        changed = client.put(url, json={'version': updated['version'], 'values': values})
        assert changed.status_code == 200, changed.text
        updated = changed.json()
        assert updated['vehicle']['category'] == 'M2'
        # Конфликт номера не должен частично записать данные.
        with db() as c:
            c.execute("INSERT INTO vehicles(reg_number,brand,model,category,owner) VALUES('Е111РН186','ПАЗ','4234','D/M3','Владелец')")
        values['reg_number'] = 'Е111РН186'
        assert client.put(url, json={'version': updated['version'], 'values': values}).status_code == 409
        assert client.get(url).json()['vehicle']['reg_number'] == 'А116ВС186'
        values['reg_number']='А116ВС186'
        values['vin']='плохой VIN'
        assert client.put(url, json={'version': updated['version'], 'values': values}).status_code == 422


def test_delete_card_removes_both_registries_preserves_documents_and_releases_slot(tmp_path, monkeypatch, isolated_card_database):
    from datetime import datetime
    from autokond_to import scheduling
    monkeypatch.setattr(scheduling, 'now', lambda: datetime(2026,12,16,12,tzinfo=scheduling.ZONE))
    path=tmp_path/'delete-legacy.sqlite'
    with sqlite3.connect(path) as old:
        old.execute('CREATE TABLE buses(id INTEGER PRIMARY KEY,model TEXT,category TEXT,datetime TEXT,owner TEXT,reg_number TEXT)')
        old.executemany('INSERT INTO buses VALUES(?,?,?,?,?,?)', [(91,'ПАЗ','D','2026-12-17T08:00','Владелец','Е111РН186'),(92,'ПАЗ','D','2026-12-10T08:00','Владелец','Е111РН186'),(93,'ГАЗ','D','2026-12-17T08:30','Другой','А115ВС186')])
    monkeypatch.setenv('TO_LEGACY_DB',str(path))
    with TestClient(app) as client:
        authenticate(client)
        with db() as c:
            admin=c.execute("SELECT id FROM users WHERE username='manager'").fetchone()[0]
            vid=c.execute("INSERT INTO vehicles(reg_number,brand,model,category,owner) VALUES('Е111РН186','ПАЗ','4234','D','Владелец')").lastrowid
            doc=c.execute('INSERT INTO documents(vehicle_id,uploaded_by,sha256,path,media_type) VALUES(?,?,?,?,?)',(vid,admin,'delete-test','keep.png','image/png')).lastrowid
            c.execute("INSERT INTO inspections(vehicle_id,document_id,mechanic_id,datetime,remarks,request_key,request_hash) VALUES(?,?,?,'2026-12-17T08:00','','delete-test','hash')",(vid,doc,admin))
        url=f'/api/vehicles/{vid}';card=client.get(url).json();body={'version':card['version']}
        assert client.get('/api/schedule').json()['time']=='09:00'
        csrf=client.headers.pop('x-csrf-token')
        assert client.request('DELETE',url,json=body).status_code==403
        client.headers['x-csrf-token']=csrf
        assert client.request('DELETE',url,json={'version':'0'*64}).status_code==409
        assert client.get(url).status_code==200
        assert client.request('DELETE',url,json=body).status_code==200
        assert client.get(url).status_code==404
        assert client.get('/api/vehicles/legacy-91').status_code==404
        assert client.get('/api/schedule').json()['time']=='08:00'
        assert client.request('DELETE',url,json=body).status_code==404
        with db() as c:
            assert c.execute('SELECT vehicle_id FROM documents WHERE id=?',(doc,)).fetchone()[0] is None
            assert not c.execute('SELECT 1 FROM inspections WHERE vehicle_id=?',(vid,)).fetchone()
            assert c.execute("SELECT count(*) FROM audit_log WHERE action='delete'").fetchone()[0]==3
            assert not c.execute('PRAGMA foreign_key_check').fetchall()
        # Карточку только из старого реестра тоже можно удалить.
        url='/api/vehicles/legacy-93';body={'version':client.get(url).json()['version']}
        assert client.request('DELETE',url,json=body).status_code==200
        assert client.get('/api/vehicles').json()==[]
        with sqlite3.connect(path) as old:assert old.execute('SELECT count(*) FROM buses').fetchone()[0]==0
