import importlib
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

from autokond_to.tests.test_workflow import authenticate
from fastapi.testclient import TestClient
import pytest
from autokond_to.app import app
from autokond_to.db import db
from autokond_to import scheduling


@pytest.fixture(autouse=True)
def isolated_schedule(tmp_path,monkeypatch):
    modules=[importlib.import_module(name) for name in ('autokond_to.db','autokond_to.app','autokond_to.ocr','autokond_to.vehicle_cards','autokond_to.maintenance')]
    for module in modules:monkeypatch.setattr(module,'DATA',tmp_path/'data')
    old=tmp_path/'legacy.sqlite'
    with sqlite3.connect(old) as c:c.execute('CREATE TABLE buses(id INTEGER PRIMARY KEY,model TEXT,category TEXT,datetime TEXT,owner TEXT,reg_number TEXT)')
    monkeypatch.setenv('TO_LEGACY_DB',str(old))
    monkeypatch.setattr(scheduling,'now',lambda:datetime(2026,12,15,12,0,tzinfo=scheduling.ZONE))
    return tmp_path/'data',old


def booking(slot, key='schedule-booking-test-12345',plate='А123ВС186'):
    return {'request_key':key,'datetime':slot,'values':{'reg_number':plate,'brand':'ПАЗ','model':'4234-05','category':'D/M3','owner':'ООО Пример'}}


def native_slots(c,dates):
    c.execute("INSERT OR IGNORE INTO vehicles(id,reg_number,brand,model,category,owner) VALUES(1,'А111ВС186','ПАЗ','4234-05','D/M3','ООО Пример')")
    user=c.execute('SELECT id FROM users LIMIT 1').fetchone()[0]
    for index,value in enumerate(dates):
        c.execute('INSERT INTO inspections(vehicle_id,mechanic_id,datetime,remarks,status,request_key,request_hash) VALUES(1,?,?,?,\'scheduled\',?,?)',(user,value,'','seed-'+str(index),'seed'))


def test_first_and_next_slot_optional_fields_and_idempotence(isolated_schedule):
    with TestClient(app) as c:
        authenticate(c)
        suggestion=c.get('/api/schedule').json()
        assert suggestion['datetime']=='2026-12-17T08:00' and suggestion['capacity']==18
        body=booking(suggestion['datetime'])
        response=c.post('/api/inspections/manual',json=body);assert response.status_code==200,response.text
        assert c.get('/api/schedule').json()['datetime']=='2026-12-17T08:30'
        assert c.post('/api/inspections/manual',json=body).json()['duplicate'] is True
        with db() as connection:
            record=connection.execute('SELECT * FROM inspections').fetchone()
            assert record['mileage'] is None and record['result'] is None and record['conclusion'] is None
            assert record['confirmed_at'] is None and record['status']=='scheduled'
        rows=c.get('/api/inspections').json();assert rows[0]['result'] is None


def test_respects_both_registries_and_rolls_over_at_1630(isolated_schedule):
    _,old=isolated_schedule
    with sqlite3.connect(old) as connection:
        connection.execute("INSERT INTO buses VALUES(1,'ПАЗ','D/M3','2026-12-17T08:00','ООО Пример','А111ВС186')")
    with TestClient(app) as c:
        authenticate(c)
        with db() as connection:native_slots(connection,['2026-12-17T'+value.strftime('%H:%M') for value in scheduling.TIMES[1:-1]])
        info=c.get('/api/schedule').json();assert info['datetime']=='2026-12-17T16:30' and info['free_slots']==1
        response=c.post('/api/inspections/manual',json=booking(info['datetime']));assert response.status_code==200,response.text
        next_day=c.get('/api/schedule',params={'date':'2026-12-17'}).json()
        assert next_day['datetime']=='2026-12-24T08:00' and next_day['moved'] is True


def test_rejects_closed_days_outside_hours_and_skipped_queue():
    with TestClient(app) as c:
        authenticate(c)
        for value in ('2026-12-18T08:00','2026-12-17T17:00','2026-12-17T07:30','2026-12-17T08:15','2026-12-10T08:00'):
            result=c.post('/api/inspections/manual',json=booking(value));assert result.status_code==422,(value,result.text)
        conflict=c.post('/api/inspections/manual',json=booking('2026-12-17T09:00'))
        assert conflict.status_code==409
        assert conflict.json()['detail']['appointment']['datetime']=='2026-12-17T08:00'
        assert c.get('/api/schedule',params={'date':'2026-12-18'}).status_code==422
        assert c.get('/api/inspections').json()==[]


def test_two_simultaneous_requests_cannot_book_same_slot():
    with TestClient(app) as first,TestClient(app) as second:
        authenticate(first);authenticate(second)
        submissions=[(first,booking('2026-12-17T08:00','concurrent-first-key-12345','А123ВС186')),(second,booking('2026-12-17T08:00','concurrent-second-key-12345','А124ВС186'))]
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(lambda item:item[0].post('/api/inspections/manual',json=item[1]),submissions))
        assert sorted(r.status_code for r in results)==[200,409],[r.text for r in results]
        assert first.get('/api/schedule').json()['time']=='08:30'
        assert len(first.get('/api/inspections').json())==1


def test_month_rollover_and_current_thursday(monkeypatch):
    with TestClient(app) as c:
        authenticate(c)
        with db() as connection:native_slots(connection,['2026-12-31T'+value.strftime('%H:%M') for value in scheduling.TIMES])
        info=c.get('/api/schedule',params={'date':'2026-12-31'}).json()
        assert info['datetime']=='2027-01-07T08:00'
        monkeypatch.setattr(scheduling,'now',lambda:datetime(2026,12,17,16,31,tzinfo=scheduling.ZONE))
        assert c.get('/api/schedule').json()['datetime']=='2026-12-24T08:00'


def test_optional_fields_migration_preserves_existing_inspections(isolated_schedule):
    data,_=isolated_schedule
    with TestClient(app) as c:
        authenticate(c)
        with db() as connection:
            native_slots(connection,[])
            connection.execute('DROP TABLE inspections')
            connection.execute('''CREATE TABLE inspections(id INTEGER PRIMARY KEY,vehicle_id INTEGER NOT NULL REFERENCES vehicles(id),
              document_id INTEGER UNIQUE REFERENCES documents(id),mechanic_id INTEGER NOT NULL REFERENCES users(id),
              datetime TEXT NOT NULL,mileage INTEGER NOT NULL,result TEXT NOT NULL,remarks TEXT NOT NULL,
              conclusion TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'confirmed',confirmed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
              request_key TEXT NOT NULL UNIQUE,request_hash TEXT NOT NULL)''')
            connection.execute("INSERT INTO inspections(vehicle_id,mechanic_id,datetime,mileage,result,remarks,conclusion,request_key,request_hash) VALUES(1,1,'2026-12-03T08:00',12345,'passed','Прежние замечания','Прежнее заключение','existing-key-1234567','existing')")
    with TestClient(app) as c:
        authenticate(c)
        with db() as connection:
            row=connection.execute('SELECT * FROM inspections').fetchone()
            assert row['mileage']==12345 and row['result']=='passed' and row['conclusion']=='Прежнее заключение'
            assert all(not column['notnull'] for column in connection.execute('PRAGMA table_info(inspections)') if column['name'] in ('mileage','result','conclusion','confirmed_at'))
            assert connection.execute('PRAGMA foreign_key_check').fetchall()==[]
        assert (data/'before-optional-inspections.sqlite').exists()
